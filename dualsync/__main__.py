import argparse
import configparser
import fcntl
import json
import os
import sys
import tempfile
from pathlib import Path

from . import registry, service, ui
from .mounts import windows_mount
from .registry import Error, require
from .records import Record, SIGN, compact, mac, windows, bluewrite, winwrite
from .storage import Store, now
from .rotation import rotations


def arguments(argv):
    p = argparse.ArgumentParser(prog='bt-dualsync')
    p.add_argument('command', nargs='?', default='ui', choices=['ui', 'list', 'diff', 'sync', 'cleanup', 'backup', 'restore'])
    p.add_argument('target', nargs='?', help='device MAC address or backup directory name')
    p.add_argument('--win-mount', type=Path, help='Windows system volume (auto-detected by default)')
    p.add_argument('--adapter', type=mac)
    p.add_argument('--all', action='store_true')
    direction = p.add_mutually_exclusive_group()
    direction.add_argument('--to', choices=['linux', 'windows'])
    direction.add_argument('--prefer', choices=['linux', 'windows'])
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--no-restart', action='store_true', help='restart Bluetooth manually after writing')
    p.add_argument('--non-interactive', action='store_true', help='disable prompts and the terminal interface')
    p.add_argument('-v', '--verbose', action='store_true', help='show mount and device details')
    p.add_argument('--from-mac', type=mac, help='previous Linux MAC when migrating to the current Windows address')
    p.add_argument('--reverse-irk', action='store_true')
    p.add_argument('--csrk', choices=['local', 'remote'])
    p.add_argument('--link-type', type=int, help='BlueZ key type (0–8) for a new Classic record')
    p.add_argument('--create-ble', action='store_true', help='create a Windows BLE key (experimental)')
    args = p.parse_intermixed_args(argv)
    if args.command == 'sync':
        if bool(args.target) == args.all:
            p.error('select a MAC address or --all')
        if args.link_type is not None and (args.all or args.to != 'linux' or not 0 <= args.link_type <= 8):
            p.error('--link-type requires --to linux, one MAC address and a type from 0 to 8')
        if args.from_mac and (args.to != 'linux' or args.all):
            p.error('--from-mac requires --to linux and a target MAC')
        if args.create_ble and (args.to != 'windows' or args.all):
            p.error('--create-ble requires --to windows and a target MAC')
        if args.all and (args.reverse_irk or args.csrk):
            p.error('profile options apply to a single device only')
    elif args.link_type is not None or args.all or args.to or args.prefer or args.from_mac or args.create_ble:
        p.error('these options require sync')
    if args.command == 'cleanup' and not args.target:
        p.error('cleanup requires the old MAC address')
    if args.command == 'restore' and not args.target:
        p.error('specify a backup directory name')
    if args.command == 'backup' and args.target:
        p.error('backup includes all devices')
    return args


def status(l, w, base):
    if l.bad or w.bad:
        return 'unsupported'
    if not l.fields:
        return 'windows-only'
    if not w.fields:
        return 'linux-only'
    if l.fields == w.fields:
        return 'synced'
    if base:
        if l.digest() == base:
            return 'windows -> linux'
        if w.digest() == base:
            return 'linux -> windows'
        return 'conflict'
    return 'unbased'


def reason(l, w, args, signature):
    if l.metadata_only:
        return 'Linux has metadata but no pairing key'
    if l.bad or w.bad:
        return 'Missing or invalid fields, or inconsistent role keys'
    if 'LTK' not in (l.fields | w.fields):
        return ''
    models = {r.model() for r in (l, w) if r.name}
    if len(models) != 1 or not all(models):
        return 'Unknown BLE profile'
    if not l.groups:
        return 'Missing Linux key role. Specify the old address with --from-mac'
    if w.fields and set(l.fields) != set(w.fields):
        return 'Key sets differ. Check roles and CSRK'
    if any(g in l.fields and g != signature for g in SIGN):
        return 'Cannot determine the signing key role'
    if signature in l.fields and not args.csrk:
        return 'Specify --csrk local or --csrk remote'
    if l.fields['Authenticated'] == 4:
        return 'Debug keys cannot be converted automatically'
    if not w.fields and not args.create_ble:
        return 'Creating a Windows BLE key requires --create-ble'
    return ''


def choose(args, st):
    if args.to:
        return 'windows' if args.to == 'linux' else 'linux'
    if st in ('unbased', 'conflict'):
        if args.prefer:
            return args.prefer
        if sys.stdin.isatty() and not args.non_interactive:
            answer = input('Which OS paired last? linux/windows (Enter cancels the batch) > ')
            if answer in ('linux', 'windows'):
                return answer
        raise Error('Batch canceled. Choose a source with --prefer or a target with --to')
    return st.split('-')[0].strip()


def run(args, store, folder, rows=None):
    if args.command == 'backup':
        if args.dry_run:
            print('dry-run SYSTEM + info + state')
        else:
            store.snapshot(store.original)
        return
    if args.command == 'restore':
        changes, moves = store.restore(args.target)
        return store.commit(changes, moves, args.dry_run)
    (folder / 'SYSTEM').write_bytes(store.original['SYSTEM'])
    prefix, keys, devices = registry.read(folder)
    signature = SIGN[0 if args.csrk == 'local' else 1]
    adapters, win = windows(prefix, keys, devices, args.reverse_irk, signature)
    local = store.devices
    history, proposals = rotations(local, win)
    state = json.loads(store.original['state'] or b'{}')
    require(isinstance(state, dict) and all(isinstance(item, dict) for item in state.values()),
            'Invalid state file')
    target = mac(args.target) if args.target else None
    selected = sorted((a, d) for a, d in local.keys() | win.keys()
                      if (not args.adapter or a == args.adapter) and (not target or d == target))
    if target:
        require(selected, 'Device not found')
        require(len(selected) == 1, 'Multiple adapters match. Specify --adapter')
    changes, edits, moves = {}, {}, []
    dirty = False
    skipped = 0
    for a, d in selected:
        residual = (a, d) in local and local[a, d].metadata_only and (a, d) not in win
        if residual and not target and not args.verbose:
            continue
        candidate = proposals.get((a, d))
        if args.from_mac:
            require(candidate == args.from_mac, 'Old address does not match the latest MAC sequence')
        old = candidate or d
        l = local.get((a, old), Record())
        w = win.get((a, d), Record())
        ident = a + '/' + d
        previous = state.get(ident, {})
        profile = dict(reverse_irk=args.reverse_irk, csrk=args.csrk) if 'LTK' in (l.fields | w.fields) else {}
        base = previous.get('fingerprint') if previous.get('profile', {}) == profile else None
        st = status(l, w, base)
        why = reason(l, w, args, signature)
        if previous and not w.fields and not args.to:
            why = 'Windows record removed. Use --to windows to recreate it'
        if previous and previous.get('profile', {}) != profile and not args.to:
            why = 'Profile changed. Use the original settings or specify --to'
        if a not in adapters or a not in store.adapters:
            why = 'No matching adapter'
        if not l.fields and 'LinkKey' in w.fields:
            if args.link_type is None:
                why = 'Missing Linux key type. Verify and specify --link-type'
            elif not why:
                require(not store.path(ident + '/info').parent.exists(), 'Destination directory already exists')
                l.config = configparser.ConfigParser(interpolation=None)
                l.config.optionxform = str
                l.config['General'] = {'SupportedTechnologies': 'BR/EDR;'}
                if w.name and w.name.isprintable():
                    l.config['General']['Name'] = w.name
                l.config['LinkKey'] = {'Type': str(args.link_type), 'PINLength': '0'}
        if args.create_ble and not w.fields and any(
                other == a and address[:-3] == d[:-3] for other, address in win):
            why = 'Windows already has a record with this MAC prefix'
        replacement = None
        new = history.get((a, d))
        if residual and args.command == 'cleanup':
            # Only an explicitly named old MAC can remove unpaired metadata.
            possible = [addr for (adapter, addr), record in local.items()
                        if adapter == a and addr[:-3] == d[:-3] and record.model()
                        and (not l.name or l.model() == record.model())
                        and 0 < int(addr[-2:], 16) - int(d[-2:], 16) < 128
                        and not record.bad and 'LTK' in record.fields
                        and record.fields.get('AddressType') == 1]
            new = max(possible, default=None)
        if new:
            st = 'history'
            newer = local.get((a, new))
            peer = win.get((a, new))
            if (newer and peer and not newer.bad and not peer.bad and newer.fields == peer.fields
                    and newer.model() and newer.model() == peer.model()):
                replacement = new
                why = 'Keep synced address  ' + new
            else:
                why = 'Sync the new address first  ' + new
        if candidate:
            st = 'rotation'
            if args.command == 'sync' and not args.from_mac:
                why = why or f'Address changed. Confirm with --to linux --from-mac {candidate}'
        row = ui.Device(a, d, l, w, st, why, (candidate,) if candidate else (), base == l.digest())
        if replacement:
            row.replacement = replacement
            row.identity += (replacement, newer.digest())
        if rows is not None:
            rows.append(row)
            continue
        if getattr(args, 'reviewed', None) is not None:
            require(args.reviewed == row.identity, 'Pairing changed. Refresh and try again')
        if args.command == 'cleanup':
            require(replacement, why if st == 'history' else 'Only superseded addresses can be removed')
            print('Remove', d, 'Keep', replacement)
            if (a, d) in local:
                changes[ident + '/info'] = None
            if (a, d) in win:
                require(w.path == prefix + '\\keys\\' + compact(a) + '\\' + compact(d),
                        'Registry key does not match the address. Removal canceled')
                store.guard(writing_windows=True)
                if not args.dry_run:
                    registry.remove_ble(folder, w.path, prefix, keys, devices)
                changes['SYSTEM'] = (folder / 'SYSTEM').read_bytes()
            if state.pop(ident, None) is not None:
                changes['state'] = json.dumps(state, sort_keys=True, indent=2).encode()
            return store.commit(changes, [], args.dry_run, verify=[f'{a}/{replacement}/info'])
        if args.command != 'sync' or args.verbose:
            row.report(args, len(store.adapters | adapters) > 1)
        if args.command != 'sync':
            continue
        if why:
            require(args.all, why)
            skipped += 1
            continue
        if st == 'synced' and not args.from_mac:
            if base == l.digest():
                continue
            source = l
            print(row.name, 'Save baseline')
        else:
            if st in ('unbased', 'conflict') and not (args.to or args.prefer or args.verbose):
                print(row.name, d, st, w.seen)
            side = choose(args, st)
            source = l if side == 'linux' else w
            if not source.fields:
                require(args.all, 'No key on source')
                skipped += 1
                if args.verbose:
                    print('skip', row.name, 'No key on source')
                continue
            if candidate:
                print('Move Linux record', candidate, '→', d)
            print(row.name, 'Linux → Windows' if side == 'linux' else 'Windows → Linux')
            if side == 'linux':
                winwrite(edits, prefix, keys, a, d, l, w, args.reverse_irk, signature)
            else:
                changes[ident + '/info'] = bluewrite(w, l, signature)
                if args.from_mac:
                    moves.append((f'{a}/{old}/info', ident + '/info'))
                    state.pop(f'{a}/{old}', None)
        state[ident] = dict(fingerprint=source.digest(), time=now(), profile=profile)
        dirty = True
    if args.command != 'sync':
        return
    if skipped:
        print(f'skip {skipped} (use -v for details)')
    if not dirty:
        if not skipped:
            print('No changes')
        return
    if edits and args.dry_run and args.verbose:
        print('dry-run SYSTEM', *edits)
    if edits and not args.dry_run:
        store.guard(writing_windows=True)
        registry.patch(folder, edits, keys)
        changes['SYSTEM'] = (folder / 'SYSTEM').read_bytes()
    changes['state'] = json.dumps(state, sort_keys=True, indent=2).encode()
    return store.commit(changes, moves, args.dry_run, verbose=args.verbose)


def execute(args, mount, blue, home, rows=None):
    with tempfile.TemporaryDirectory(dir='/run') as tmp:
        fd = os.open(blue, os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            store = Store(mount, blue, home)
            expected = run(args, store, Path(tmp), rows)
            if expected and args.no_restart:
                print('Changes saved. Restart Bluetooth manually')
                return False
            if expected:
                service.restart(store, expected)
                print('Bluetooth restarted')
                return True
            return False
        finally:
            os.close(fd)


def main(argv=None):
    args = arguments(argv)
    os.umask(0o077)
    try:
        require(os.geteuid() == 0, 'Run with sudo')
        mount = windows_mount(args.win_mount)
        if args.verbose and args.win_mount is None:
            print('Windows volume', repr(str(mount)), file=sys.stderr)
        home = Path('/var/lib/bt-dualsync')
        if home.exists():
            require(not home.is_symlink() and home.stat().st_uid == 0
                    and not home.stat().st_mode & 0o077, 'State directory must be owned by root with mode 0700')
        blue = Path('/var/lib/bluetooth')
        interactive = (ui.curses is not None and not args.non_interactive and not args.verbose
                       and sys.stdin.isatty() and sys.stdout.isatty()
                       and os.getenv('TERM', 'dumb') != 'dumb')
        if args.command in ('ui', 'list', 'diff') and interactive:
            args.win_mount = mount
            ui.open_screen(args, lambda opts, rows=None: execute(opts, mount, blue, home, rows))
        else:
            if args.command == 'ui':
                if ui.curses is None and not args.non_interactive and not args.verbose:
                    print('Python curses unavailable. Showing a read-only list', file=sys.stderr)
                args.command = 'list'
            execute(args, mount, blue, home)
    except KeyboardInterrupt:
        return 130
    except (Error, OSError, ValueError, KeyError, TypeError, OverflowError, EOFError) as exc:
        print('Error', exc if isinstance(exc, Error) else
              (exc.strerror if isinstance(exc, OSError) else 'Invalid input, state or backup'),
              file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
