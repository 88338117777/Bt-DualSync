"""Terminal view. Keep key material out of the display model."""
import contextlib
import copy
import io
import unicodedata

from .registry import Error
from .service import ApplyError

try:
    import curses
except ImportError:
    curses = None


LABELS = {
    'rotation': 'New MAC', 'history': 'Old MAC',
    'synced': 'Synced', 'unbased': 'Choose', 'conflict': 'Conflict',
    'windows-only': 'Windows only', 'linux-only': 'Linux only',
    'unsupported': 'Unsupported', 'linux -> windows': '→ Windows',
    'windows -> linux': '→ Linux',
}


def clean(text):
    return ''.join(c for c in text if c.isprintable())


def fit(text, width):
    used = 0
    for index, c in enumerate(text):
        used += 0 if unicodedata.combining(c) else 1 + (unicodedata.east_asian_width(c) in 'WF')
        if used > width:
            return fit(text[:index], width - 1) + '…' if width > 0 else ''
    return text


def binding(record):
    if record.metadata_only:
        return '—'
    if record.bad:
        return '?'
    return '✓' if 'LinkKey' in record.fields or 'LTK' in record.fields else '—'


class Device:
    def __init__(self, adapter, address, linux, windows, status, why, candidates, recorded):
        self.adapter, self.address = adapter, address
        self.name = clean(linux.name or windows.name) or address
        self.status, self.why, self.seen = status, why, windows.seen.strip()
        self.candidates = candidates
        self.replacement = None
        # During rotation linux is the old address template, not a new bond.
        self.bindings = ('—' if candidates else binding(linux), binding(windows))
        self.identity = (adapter, address, linux.digest(), windows.digest(), status, candidates)
        self.recorded = recorded and status == 'synced'
        fields = linux.fields.keys() | windows.fields.keys()
        self.diff = ', '.join(sorted(k for k in fields if linux.fields.get(k) != windows.fields.get(k)))
        self.kind = 'Dual' if {'LinkKey', 'LTK'} <= fields else (
            'BLE' if 'LTK' in fields else 'Classic' if 'LinkKey' in fields else '—')
        self.targets = []
        if not why and not self.recorded:
            if status == 'rotation':
                self.targets = ['linux']
            elif status == 'synced':
                self.targets = [None]
            else:
                if windows.fields:
                    self.targets.append('linux')
                if linux.fields:
                    self.targets.append('windows')
                if status == 'linux -> windows':
                    self.targets.reverse()

    def migration(self):
        old = self.candidates[0]
        delta = int(self.address[-2:], 16) - int(old[-2:], 16)
        return f'{old} → {self.address}  (+0x{delta:02X})'

    def report(self, args, multi):
        prefix = self.adapter + '  ' if multi or args.verbose else ''
        print(f'{prefix}{self.address}  {self.name}  {self.kind}  {self.status}  Linux {self.bindings[0]}  Windows {self.bindings[1]}')
        if self.candidates:
            print(' ', self.migration())
        if args.command == 'diff' and self.diff:
            print('  Δ', self.diff)
        if args.verbose:
            for item in (self.seen, self.why):
                if item:
                    print(' ', item)
            for address in self.candidates:
                print('  Linux candidate --from-mac', address)


def cleanup_options(args, row, dry):
    opts = copy.copy(args)
    opts.command, opts.target, opts.adapter = 'cleanup', row.address, row.adapter
    opts.reviewed, opts.dry_run = row.identity, dry
    return opts


def action(target):
    return {None: 'Save baseline', 'windows': 'Linux → Windows', 'linux': 'Windows → Linux'}[target]


def sync_options(args, row, target, dry):
    opts = copy.copy(args)
    opts.command, opts.target, opts.adapter = 'sync', row.address, row.adapter
    opts.to, opts.dry_run, opts.non_interactive = target, dry, True
    opts.from_mac = row.candidates[0] if row.candidates else None
    opts.reviewed = row.identity
    return opts


def colors():
    if not curses.has_colors() or curses.COLORS < 8 or curses.COLOR_PAIRS < 5:
        return (0, curses.A_BOLD, 0, curses.A_BOLD, curses.A_REVERSE)
    bg = curses.COLOR_BLACK
    with contextlib.suppress(curses.error):
        curses.use_default_colors()
        bg = -1
    for i, fg in enumerate((curses.COLOR_CYAN, curses.COLOR_GREEN, curses.COLOR_YELLOW), 1):
        curses.init_pair(i, fg, bg)
    curses.init_pair(4, curses.COLOR_BLACK, curses.COLOR_CYAN)
    return (0, *(curses.color_pair(i) for i in range(1, 5)))


def screen(win, args, execute):
    with contextlib.suppress(curses.error):
        curses.curs_set(0)
    if hasattr(curses, 'set_escdelay'):
        curses.set_escdelay(30)
    normal, accent, ok, warn, active = colors()
    bold, dim = curses.A_BOLD, curses.A_DIM
    editable = args.command == 'ui'
    index = choice = 0
    phase = 'browse'
    notice = ''
    detail = args.command == 'diff'
    rows = []

    def load():
        fresh = []
        execute(args, fresh)
        rows[:] = fresh

    def draw(y, x, text, style=0, size=None):
        space = min(width-x-1, size if size is not None else width)
        if space > 0:
            win.addstr(y, x, fit(clean(text), space), style)

    if win.getmaxyx()[0] >= 3 and win.getmaxyx()[1] >= 32:
        win.addstr(1, 2, '◆  Bt-DualSync   Loading…', accent)
        win.refresh()
    load()
    while True:
        win.erase()
        height, cols = win.getmaxyx()
        width = min(cols, 112)
        if height < 16 or width < 54:
            draw(0, 0, 'Resize to 54 × 16   q Quit', warn)
            if win.getch() == ord('q'):
                return
            continue
        index = min(index, max(0, len(rows)-1))
        row = rows[index] if rows else None
        synced = sum(r.status == 'synced' for r in rows)
        draw(1, 2, '◆  Bt-DualSync', accent | bold)
        draw(1, 19, 'Pairing' if editable else 'Read only', dim)
        draw(1, width-22, f'{synced} / {len(rows)} synced', ok)
        draw(2, 2, '─' * (width-5), accent)
        draw(3, 5, 'Device', dim)
        wide = width >= 70
        status_x = width - (34 if wide else 30)
        name_width = status_x - (17 if wide else 7)
        if wide:
            draw(3, status_x-10, 'Type', dim)
        draw(3, status_x, 'Status', dim)
        draw(3, width-18, 'Linux', dim)
        draw(3, width-10, 'Windows', dim)
        count = height - 12
        start = max(0, min(index-count//2, len(rows)-count))
        for i, item in enumerate(rows[start:start+count], start):
            y = 4+i-start
            style = active if i == index else normal
            if i == index:
                draw(y, 2, ' ' * (width-5), active)
                draw(y, 2, ' ›', active | bold)
            label = item.name
            if item.kind == 'BLE' and label != item.address:
                label = fit(label, name_width-10) + '  ' + item.address[-8:]
            draw(y, 5, label, style | bold, name_width)
            if wide:
                draw(y, status_x-10, item.kind, style)
            for x, mark in zip((width-16, width-7), item.bindings):
                draw(y, x, mark, style or {'✓': ok, '—': dim, '?': warn}[mark])
            tone = ok if item.status == 'synced' else dim if item.why else warn
            draw(y, status_x, LABELS[item.status], style or tone)
        if not row:
            draw(5, 5, 'No paired devices found', dim)
        panel = min(height-8, 5+len(rows))
        draw(panel, 2, '─' * (width-5), dim)
        hints = '↑↓ Select   i Details   r Refresh   q Quit'
        if row:
            show_adapter = detail or phase != 'browse'
            draw(panel+1, 3, row.address + ('  ·  Adapter ' + row.adapter if show_adapter else ''), dim)
            if phase == 'browse':
                if editable and row.replacement:
                    hints = '↑↓ Select   d Clean up   i Details   q Quit'
                if editable and row.targets:
                    hints = '↑↓ Select  ↵ Preview  i Info  r Refresh  q Quit'
                if detail:
                    draw(panel+2, 3, 'Changes   ' + (row.diff or 'None'), accent)
                    draw(panel+3, 3, row.why or row.seen, warn if row.why else dim)
                    if row.candidates:
                        draw(panel+4, 3, '--from-mac  ' + '  '.join(row.candidates), dim)
                    elif args.win_mount:
                        draw(panel+4, 3, f'Windows  {args.win_mount}', dim)
                else:
                    summary = row.why or ('Changes   ' + row.diff if row.diff else 'Pairing records match')
                    if row.candidates and not row.why:
                        summary = row.migration()
                    draw(panel+2, 3, summary, warn if row.why else normal)
            elif phase == 'cleanup':
                sides = ' + '.join(s for s, mark in zip(('Linux', 'Windows'), row.bindings) if mark == '✓')
                draw(panel+2, 3, f'Remove {sides} pairing  {row.address}', warn)
                draw(panel+3, 3, 'Keep   ' + row.replacement, ok)
                note = 'Back up before writing SYSTEM'
                if row.bindings[0] == '✓':
                    note = 'Back up, remove, then restart Bluetooth manually' if args.no_restart else 'Back up, remove and restart Bluetooth'
                draw(panel+4, 3, note, dim)
                hints = 'Preview only   Esc Back' if args.dry_run else 'y Delete   Esc Cancel'
            elif phase == 'choose':
                draw(panel+2, 3, 'Choose the OS you paired with most recently', warn)
                for i, target in enumerate(row.targets):
                    draw(panel+3, 3+i*23, '  '+action(target)+'  ', active if choice == i else normal)
                hints = '← → Direction   ↵ Preview   Esc Back'
            else:
                if row.candidates:
                    draw(panel+1, 3, row.migration(), warn)
                draw(panel+2, 3, 'Preview   ' + action(row.targets[choice]), accent | bold)
                message = 'Backups contain sensitive keys'
                if row.targets[choice] == 'linux':
                    message = ('Back up and save. Restart Bluetooth manually' if args.no_restart else
                               'Bluetooth will disconnect briefly after backup')
                draw(panel+3, 3, 'Preview only. No changes' if args.dry_run else message, warn)
                if args.win_mount:
                    draw(panel+4, 3, f'Windows  {args.win_mount}', dim)
                hints = 'Esc Back' if args.dry_run else 'y Confirm   Esc Cancel'
        draw(panel+5, 3, notice, warn)
        draw(panel+6, 3, hints, accent)
        key = win.getch()
        if key == curses.KEY_RESIZE:
            continue
        if key == ord('q'):
            return
        notice = ''
        enter = key in (10, 13, curses.KEY_ENTER)
        try:
            if key == 27:
                phase = 'browse'
            elif phase == 'browse':
                if key in (curses.KEY_UP, ord('k')):
                    index = max(0, index-1)
                elif key in (curses.KEY_DOWN, ord('j')):
                    index += 1
                elif key == ord('d') and editable and row and row.replacement:
                    with contextlib.redirect_stdout(io.StringIO()):
                        execute(cleanup_options(args, row, True))
                    phase = 'cleanup'
                elif key == ord('r'):
                    load()
                elif key == ord('i') or (enter and row and not (editable and row.targets)):
                    detail = not detail
                elif enter and row and row.targets and editable:
                    choice = 0
                    phase = 'choose'
                    if len(row.targets) > 1:
                        continue
                else:
                    continue
            elif phase == 'choose' and key in (curses.KEY_LEFT, curses.KEY_RIGHT, ord('h'), ord('l')):
                choice = (choice+1) % len(row.targets)
            if phase == 'choose' and enter:
                with contextlib.redirect_stdout(io.StringIO()):
                    execute(sync_options(args, row, row.targets[choice], True))
                phase = 'preview'
            elif phase in ('preview', 'cleanup') and key == ord('y') and not args.dry_run:
                cleaning = phase == 'cleanup'
                opts = (cleanup_options(args, row, False) if cleaning else
                        sync_options(args, row, row.targets[choice], False))
                phase = 'browse'
                draw(panel+5, 3, 'Backing up and saving…', warn)
                win.refresh()
                with contextlib.redirect_stdout(io.StringIO()):
                    restarted = execute(opts)
                notice = 'Old pairing removed' if cleaning else 'Done'
                if restarted:
                    notice += '. Bluetooth restarted'
                elif args.no_restart and (opts.to == 'linux' or cleaning and row.bindings[0] == '✓'):
                    notice += '. Restart Bluetooth manually'
                load()
        except (Error, OSError) as exc:
            if isinstance(exc, ApplyError):
                load()
            if isinstance(exc, Error) and 'Rollback incomplete' in str(exc):
                raise
            notice = str(exc) if isinstance(exc, Error) else exc.strerror or 'Read or write failed'
            phase = 'browse'


def open_screen(args, execute):
    try:
        curses.wrapper(screen, args, execute)
    except curses.error:
        raise Error('Unsupported terminal. Try --non-interactive') from None
