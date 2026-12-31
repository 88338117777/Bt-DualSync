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
    p.add_argument('target', nargs='?', help='设备 MAC 或备份目录名')
    p.add_argument('--win-mount', type=Path, help='Windows 系统分区挂载点，默认自动查找')
    p.add_argument('--adapter', type=mac)
    p.add_argument('--all', action='store_true')
    direction = p.add_mutually_exclusive_group()
    direction.add_argument('--to', choices=['linux', 'windows'])
    direction.add_argument('--prefer', choices=['linux', 'windows'])
    p.add_argument('--dry-run', action='store_true')
    p.add_argument('--no-restart', action='store_true', help='写入后自行重启蓝牙服务')
    p.add_argument('--non-interactive', action='store_true', help='禁用交互界面和询问')
    p.add_argument('-v', '--verbose', action='store_true', help='显示挂载点和设备详细信息')
    p.add_argument('--from-mac', type=mac, help='Linux 旧地址，目标为 Windows 当前地址')
    p.add_argument('--reverse-irk', action='store_true')
    p.add_argument('--csrk', choices=['local', 'remote'])
    p.add_argument('--link-type', type=int, help='新建 Classic 记录时明确指定 BlueZ Type (0-8)')
    p.add_argument('--create-ble', action='store_true', help='实验性新建 Windows BLE 子键')
    args = p.parse_intermixed_args(argv)
    if args.command == 'sync':
        if bool(args.target) == args.all:
            p.error('请选择 MAC 或 --all')
        if args.link_type is not None and (args.all or args.to != 'linux' or not 0 <= args.link_type <= 8):
            p.error('--link-type 需要 --to linux、单一 MAC 和 0–8 的类型')
        if args.from_mac and (args.to != 'linux' or args.all):
            p.error('--from-mac 要求 --to linux 和目标 MAC')
        if args.create_ble and (args.to != 'windows' or args.all):
            p.error('--create-ble 要求 --to windows 和目标 MAC')
        if args.all and (args.reverse_irk or args.csrk):
            p.error('profile 参数仅限单设备')
    elif args.link_type is not None or args.all or args.to or args.prefer or args.from_mac or args.create_ble:
        p.error('同步选项仅适用于 sync')
    if args.command == 'cleanup' and not args.target:
        p.error('cleanup 需要指定旧 MAC')
    if args.command == 'restore' and not args.target:
        p.error('需要备份目录名')
    if args.command == 'backup' and args.target:
        p.error('backup 备份全部设备')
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
        return 'Linux 只有设备信息，没有配对密钥'
    if l.bad or w.bad:
        return '字段缺失、格式异常或角色密钥不一致'
    if 'LTK' not in (l.fields | w.fields):
        return ''
    models = {r.model() for r in (l, w) if r.name}
    if len(models) != 1 or not all(models):
        return '未知 BLE profile'
    if not l.groups:
        return '需要已有 Linux 角色模板，可用 --from-mac 指定旧地址'
    if w.fields and set(l.fields) != set(w.fields):
        return '两侧密钥组不一致，请核对角色和 CSRK'
    if any(g in l.fields and g != signature for g in SIGN):
        return '无法确定签名密钥角色'
    if signature in l.fields and not args.csrk:
        return '请显式选择 --csrk local 或 remote'
    if l.fields['Authenticated'] == 4:
        return '不自动转换调试密钥'
    if not w.fields and not args.create_ble:
        return '新建 Windows BLE 子键需要 --create-ble'
    return ''


def choose(args, st):
    if args.to:
        return 'windows' if args.to == 'linux' else 'linux'
    if st in ('unbased', 'conflict'):
        if args.prefer:
            return args.prefer
        if sys.stdin.isatty() and not args.non_interactive:
            answer = input('请按最近配对的系统选择来源 linux/windows，回车取消整批操作 > ')
            if answer in ('linux', 'windows'):
                return answer
        raise Error('方向未确认，整批取消。请指定 --prefer 或 --to')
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
            '状态文件异常')
    target = mac(args.target) if args.target else None
    selected = sorted((a, d) for a, d in local.keys() | win.keys()
                      if (not args.adapter or a == args.adapter) and (not target or d == target))
    if target:
        require(selected, '找不到指定设备')
        require(len(selected) == 1, '多个适配器匹配，请指定 --adapter')
    changes, edits, moves = {}, {}, []
    dirty = False
    skipped = 0
    for a, d in selected:
        residual = (a, d) in local and local[a, d].metadata_only and (a, d) not in win
        if residual and not target and not args.verbose:
            continue
        candidate = proposals.get((a, d))
        if args.from_mac:
            require(candidate == args.from_mac, '旧地址与最新 MAC 序列不匹配，取消迁移')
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
            why = 'Windows 记录已删除，请确认后指定 --to windows'
        if previous and previous.get('profile', {}) != profile and not args.to:
            why = 'profile 已变化，请沿用原参数或明确指定 --to'
        if a not in adapters or a not in store.adapters:
            why = '缺少对应适配器'
        if not l.fields and 'LinkKey' in w.fields:
            if args.link_type is None:
                why = '缺少 Linux LinkKey 类型模板，请确认后指定 --link-type'
            elif not why:
                require(not store.path(ident + '/info').parent.exists(), '目标目录已存在')
                l.config = configparser.ConfigParser(interpolation=None)
                l.config.optionxform = str
                l.config['General'] = {'SupportedTechnologies': 'BR/EDR;'}
                if w.name and w.name.isprintable():
                    l.config['General']['Name'] = w.name
                l.config['LinkKey'] = {'Type': str(args.link_type), 'PINLength': '0'}
        if args.create_ble and not w.fields and any(
                other == a and address[:-3] == d[:-3] for other, address in win):
            why = 'Windows 已有相同地址前缀，拒绝重复创建'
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
                why = '保留已同步地址  ' + new
            else:
                why = '请先同步新地址  ' + new
        if candidate:
            st = 'rotation'
            if args.command == 'sync' and not args.from_mac:
                why = why or f'地址变化，请用 --to linux --from-mac {candidate} 确认'
        row = ui.Device(a, d, l, w, st, why, (candidate,) if candidate else (), base == l.digest())
        if replacement:
            row.replacement = replacement
            row.identity += (replacement, newer.digest())
        if rows is not None:
            rows.append(row)
            continue
        if getattr(args, 'reviewed', None) is not None:
            require(args.reviewed == row.identity, '配对信息已变化，请刷新后重试')
        if args.command == 'cleanup':
            require(replacement, why if st == 'history' else '仅允许清理已被替代的旧地址')
            print('清理', d, '保留', replacement)
            if (a, d) in local:
                changes[ident + '/info'] = None
            if (a, d) in win:
                require(w.path == prefix + '\\keys\\' + compact(a) + '\\' + compact(d),
                        '子键与地址不一致，拒绝删除')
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
            print(row.name, '记录基准')
        else:
            if st in ('unbased', 'conflict') and not (args.to or args.prefer or args.verbose):
                print(row.name, d, st, w.seen)
            side = choose(args, st)
            source = l if side == 'linux' else w
            if not source.fields:
                require(args.all, '来源没有密钥')
                skipped += 1
                if args.verbose:
                    print('skip', row.name, '来源没有密钥')
                continue
            if candidate:
                print('Linux 地址迁移', candidate, '→', d)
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
        print(f'skip {skipped} 台（-v 查看原因）')
    if not dirty:
        if not skipped:
            print('无变更')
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
                print('已写入，请手动重启蓝牙服务')
                return False
            if expected:
                service.restart(store, expected)
                print('蓝牙服务已重启')
                return True
            return False
        finally:
            os.close(fd)


def main(argv=None):
    args = arguments(argv)
    os.umask(0o077)
    try:
        require(os.geteuid() == 0, '请使用 sudo 运行')
        mount = windows_mount(args.win_mount)
        if args.verbose and args.win_mount is None:
            print('自动识别 Windows 挂载点', repr(str(mount)), file=sys.stderr)
        home = Path('/var/lib/bt-dualsync')
        if home.exists():
            require(not home.is_symlink() and home.stat().st_uid == 0
                    and not home.stat().st_mode & 0o077, '状态目录必须由 root 所有，权限 0700')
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
                    print('缺少 Python curses，使用只读文本列表', file=sys.stderr)
                args.command = 'list'
            execute(args, mount, blue, home)
    except KeyboardInterrupt:
        return 130
    except (Error, OSError, ValueError, KeyError, TypeError, OverflowError, EOFError) as exc:
        print('错误', exc if isinstance(exc, Error) else
              (exc.strerror if isinstance(exc, OSError) else '输入、状态或备份格式异常'),
              file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
