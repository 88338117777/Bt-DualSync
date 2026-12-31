import re
import shutil
import subprocess


ROOT = r'HKEY_LOCAL_MACHINE\SYSTEM'


class Error(Exception):
    pass


def require(ok, message):
    if not ok:
        raise Error(message)


class Section(dict):
    def __init__(self, path):
        super().__init__()
        self.path = path
        self.names = {}


def parse(raw):
    data = raw.decode('utf-16' if raw.startswith(b'\xff\xfe') else 'latin1')
    result = {}
    section = None
    for line in re.sub(r'\\\r?\n[ \t]*', '', data).splitlines():
        line = line.strip()
        if line.startswith('[') and line.endswith(']'):
            section = line[1:-1].lower()
            require(section not in result, 'Duplicate registry section')
            result[section] = Section(line[1:-1])
        elif section and line.startswith('"'):
            name, sep, value = line[1:].partition('"=')
            require(sep and name.lower() not in result[section], 'Invalid registry value')
            result[section].names[name.lower()] = name
            result[section][name.lower()] = value
    return result


def binary(value):
    kind, _, payload = value.lower().partition(':')
    if kind not in ('hex', 'hex(b)', 'hex(3)', 'hex(1)'):
        raise ValueError
    return bytes.fromhex(payload.replace(',', ' '))


def number(value):
    if value.lower().startswith('dword:'):
        return int(value[6:], 16)
    raw = binary(value)
    if len(raw) not in (1, 2, 4, 6, 8):
        raise ValueError
    return int.from_bytes(raw, 'little')


def encode(raw, kind='hex'):
    return kind + ':' + raw.hex(',')


def integer(n, old='dword:'):
    kind = old.split(':')[0].lower()
    if kind == 'dword':
        require(0 <= n <= 0xffffffff, 'DWORD out of range')
        return f'dword:{n:08x}'
    return encode(n.to_bytes(len(binary(old)), 'little'), kind)


def find_reged():
    # Debian/Ubuntu install in sbin, Fedora and Arch in bin.
    return shutil.which('reged', path='/usr/sbin:/usr/bin:/sbin:/bin') or shutil.which('reged')


def invoke(folder, *args, importing=False, commands=None):
    executable = find_reged()
    require(executable, 'reged not found. Install chntpw')
    try:
        p = subprocess.run([executable, *args], cwd=folder, input=commands,
                           stdin=subprocess.DEVNULL if commands is None else None,
                           stdout=subprocess.PIPE, stderr=subprocess.STDOUT, timeout=90)
    except (FileNotFoundError, subprocess.TimeoutExpired):
        raise Error('reged unavailable or timed out') from None
    ok = p.returncode == 0
    if commands is not None:
        ok = p.returncode in (0, 2) and b'<SYSTEM> - OK' in p.stdout
    if importing:
        ok = p.returncode in (0, 2) and b'operation SUCCEEDED' in p.stdout
    require(ok, f'reged failed (code {p.returncode})')


def export(folder, path, optional=False):
    out = folder / 'out.reg'
    out.unlink(missing_ok=True)
    invoke(folder, '-x', 'SYSTEM', ROOT, path, out.name)
    result = parse(out.read_bytes())
    require((ROOT + path).lower() in result or (optional and not result),
            'Cannot export ' + path)
    return result


def read(folder):
    select = (ROOT + r'\Select').lower()
    idx = number(export(folder, r'\Select')[select]['current'])
    require(1 <= idx <= 999, 'Invalid ControlSet number')
    path = rf'\ControlSet{idx:03}\Services\BTHPORT\Parameters'
    prefix = (ROOT + path).lower()
    keys = export(folder, path + r'\Keys')
    devices = export(folder, path + r'\Devices', optional=True)
    return prefix, keys, devices


def patch(folder, changes, before):
    lines = ['Windows Registry Editor Version 5.00', '']
    allocate = False
    for section, values in changes.items():
        require(section.startswith(ROOT.lower() + '\\'), 'Invalid registry path')
        parent = section.rsplit('\\', 1)[0]
        actual = before[section].path if section in before else before[parent].path + section[len(parent):]
        lines.append('[' + actual + ']')
        for name, value in values.items():
            allocate |= name not in before.get(section, {})
            if section in before:
                name = before[section].names.get(name, name)
            lines.append(f'"{name}"={value}')
        lines.append('')
    (folder / 'edit.reg').write_bytes(('\r\n'.join(lines)+'\r\n').encode('ascii'))
    flags = [] if allocate else ['-N']
    invoke(folder, '-C', '-E', *flags, '-I', 'SYSTEM', ROOT, 'edit.reg', importing=True)
    expected = {k: v.copy() for k, v in before.items()}
    for section, values in changes.items():
        expected.setdefault(section, {}).update(values)
    require(read(folder)[1] == expected, 'Registry verification failed. Changes canceled')


def remove_ble(folder, section, prefix, keys, devices):
    """Only remove one leaf in the staged hive. Keep shared Devices metadata."""
    parent, leaf = section.rsplit('\\', 1)
    actual = keys[parent].path[len(ROOT):]
    require(re.fullmatch(r'\\ControlSet\d{3}\\Services\\BTHPORT\\Parameters\\Keys\\[0-9a-f]{12}',
                         actual, re.I) and re.fullmatch('[0-9a-f]{12}', leaf)
            and not any(k.startswith(section + '\\') for k in keys), 'Unexpected BLE subkey. Cleanup canceled')
    commands = f'cd {actual}\nrdel {leaf}\nq\n'.encode('ascii')
    invoke(folder, '-C', '-E', '-e', 'SYSTEM', commands=commands)
    expected = keys.copy()
    del expected[section]
    require(read(folder) == (prefix, expected, devices), 'Cleanup verification failed. Changes canceled')
