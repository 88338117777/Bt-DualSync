import configparser
import hashlib
import io
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone

from .registry import binary, number, integer, encode, require

GROUPS = ('LongTermKey', 'PeripheralLongTermKey', 'SlaveLongTermKey')
SIGN = ('LocalSignatureKey', 'RemoteSignatureKey')
MAC = re.compile(r'(?:[a-fA-F0-9]{2}:){5}[a-fA-F0-9]{2}|[a-fA-F0-9]{12}')


def mac(s):
    if not MAC.fullmatch(s):
        raise ValueError
    return bytes.fromhex(s.replace(':', '')).hex(':').upper()


def compact(s):
    return s.replace(':', '').lower()


def bounded(n, hi, lo=0):
    if not lo <= n <= hi:
        raise ValueError
    return n


def num(s):
    return int(s, 16 if re.search('[a-fA-FxX]', s) else 10)


def key(raw):
    if len(raw) != 16:
        raise ValueError
    return raw.hex().upper()


def bluekey(c, section):
    return key(bytes.fromhex(re.sub('^0[xX]', '', c[section]['Key'])))


@dataclass
class Record:
    name: str = ''
    fields: dict = field(default_factory=dict, repr=False)
    config: object = field(default=None, repr=False)
    path: str = ''
    seen: str = ''
    bad: bool = False
    groups: tuple = ()
    last_used: int = 0
    metadata_only: bool = False

    def digest(self):
        return hashlib.sha256(json.dumps(self.fields, sort_keys=True).encode()).hexdigest()

    def model(self):
        name = self.name.strip().lower().removeprefix('logitech ')
        if name in ('mx anywhere 3', 'mx anywhere 3 mouse'):
            return 'mx anywhere 3'
        if name == 'mx keys s':
            return name
        return ''


def linux(raw):
    c = configparser.ConfigParser(interpolation=None, delimiters=('=',))
    c.optionxform = str
    r = Record(config=c)
    try:
        c.read_string(raw.decode())
        if c.defaults():
            raise ValueError
        r.name = c.get('General', 'Name', fallback='')
        f = r.fields
        if 'LinkKey' in c:
            f['LinkKey'] = bluekey(c, 'LinkKey')
            for name, hi in [('Type', 255), ('PINLength', 16)]:
                bounded(num(c['LinkKey'][name]), hi)
        r.groups = tuple(g for g in GROUPS if g in c)
        for group in r.groups:
            s = c[group]
            values = dict(LTK=bluekey(c, group), Authenticated=bounded(num(s['Authenticated']), 4),
                          EncSize=bounded(num(s['EncSize']), 16, 7),
                          EDiv=bounded(num(s['EDiv']), 65535), Rand=bounded(num(s['Rand']), 2**64-1))
            if 'LTK' in f and any(f[k] != v for k, v in values.items()):
                raise ValueError
            f.update(values)
            addr = c.get('General', 'AddressType', fallback='public').lower()
            f['AddressType'] = {'public': 0, 'static': 1, 'random': 1}[addr]
        if 'IdentityResolvingKey' in c:
            f['IRK'] = bluekey(c, 'IdentityResolvingKey')
        for g in SIGN:
            if g in c:
                f[g] = bluekey(c, g)
        if not f:
            # A BlueZ service restart can recreate just connection parameters.
            known = {'General', 'DeviceID', 'ConnectionParameters', 'ServiceChanged'}
            r.metadata_only = set(c.sections()) <= known and not any(
                'key' in field.lower() for section in c.sections() for field in c[section])
        if not f or ('LTK' not in f and set(f) != {'LinkKey'}):
            raise ValueError
    except (ValueError, KeyError, configparser.Error):
        r.bad = True
    return r


def metadata(r, values):
    try:
        name = values.get('name', '""')
        if name.startswith('"'):
            r.name = name.strip('"')
        else:
            b = binary(name)
            r.name = b.decode('utf-16le' if b[1:2] == b'\0' else 'utf8').rstrip('\0')
    except ValueError:
        pass
    for label in ('lastconnected', 'lastseen'):
        try:
            when = datetime(1601, 1, 1, tzinfo=timezone.utc) + timedelta(
                microseconds=number(values[label]) // 10)
            if not r.last_used:
                r.last_used = number(values[label])
            r.seen += f' {label}={when.isoformat(timespec="seconds")}'
        except (OverflowError, ValueError, KeyError):
            pass


def windows(prefix, keys, devices, reverse=False, signature='RemoteSignatureKey'):
    result = {}
    adapters = set()
    base = prefix + '\\keys\\'
    for section, values in keys.items():
        if not section.startswith(base):
            continue
        parts = section[len(base):].split('\\')
        if not re.fullmatch('[a-f0-9]{12}', parts[0]):
            continue
        a = mac(parts[0])
        adapters.add(a)
        if len(parts) == 1:
            for device, value in values.items():
                if not re.fullmatch('[a-f0-9]{12}', device):
                    continue
                r = result.setdefault((a, mac(device)), Record())
                try:
                    r.fields['LinkKey'] = key(binary(value))
                except ValueError:
                    r.bad = True
        elif len(parts) == 2 and MAC.fullmatch(parts[1]):
            d = mac(parts[1])
            invalid = False
            try:
                if 'address' in values:
                    d = mac(f"{bounded(number(values['address']), 2**48-1, 1):012x}")
            except ValueError:
                invalid = True
            r = result.setdefault((a, d), Record())
            r.bad |= bool(r.path) or invalid
            r.path = section
            try:
                auth = bounded(number(values['authreq']), 255)
                f = r.fields
                f.update(LTK=key(binary(values['ltk'])),
                         Authenticated=(auth & 12) >> 2,
                         EDiv=bounded(number(values['ediv']), 65535),
                         Rand=number(values['erand']),
                         EncSize=bounded(number(values['keylength']), 16, 7),
                         AddressType=bounded(number(values['addresstype']), 1))
                if 'irk' in values:
                    raw = binary(values['irk'])
                    f['IRK'] = key(raw[::-1] if reverse else raw)
                if 'csrk' in values:
                    f[signature] = key(binary(values['csrk']))
            except (KeyError, ValueError):
                r.bad = True
    for (_, d), r in result.items():
        for addr in (compact(d), r.path.split('\\')[-1]):
            info = devices.get(prefix + '\\devices\\' + addr)
            if info:
                metadata(r, info)
                break
    return adapters, result


def bluewrite(src, dst, signature):
    c = dst.config
    f = src.fields

    def update(section, **values):
        if section not in c:
            c.add_section(section)
        c[section].update({k: str(v) for k, v in values.items()})

    if 'LinkKey' in f:
        require('LinkKey' in c, 'Missing BlueZ key type. Pair in Linux first')
        update('LinkKey', Key=f['LinkKey'])
    if 'LTK' in f:
        update('General', AddressType=('public', 'static')[f['AddressType']])
        for group in dst.groups:
            update(group, Key=f['LTK'], **{k: f[k] for k in ('Authenticated', 'Rand', 'EDiv', 'EncSize')})
        if 'IRK' in f:
            update('IdentityResolvingKey', Key=f['IRK'])
        if signature in f and dst.fields.get(signature) != f[signature]:
            update(signature, Key=f[signature], Counter=0, Authenticated=f['Authenticated'] & 1)
    buf = io.StringIO()
    c.write(buf, space_around_delimiters=False)
    raw = buf.getvalue().encode()
    check = linux(raw)
    require(not check.bad and check.fields == f, 'BlueZ verification failed')
    return raw


def winwrite(changes, prefix, keys, a, d, src, dst, reverse, signature):
    base = prefix + '\\keys\\' + compact(a)
    f = src.fields
    if 'LinkKey' in f:
        changes.setdefault(base, {})[compact(d)] = encode(bytes.fromhex(f['LinkKey']))
    if 'LTK' not in f:
        return
    path = dst.path or base + '\\' + compact(d)
    require(dst.path or path not in keys, 'Windows address already in use by another BLE record')
    old = keys.get(path, {})
    auth = number(old.get('authreq', 'dword:00000001'))
    values = {'ltk': encode(bytes.fromhex(f['LTK']))}
    for name, n in [('authreq', (auth & ~12) | (f['Authenticated'] << 2)),
                    ('keylength', f['EncSize']), ('ediv', f['EDiv']),
                    ('addresstype', f['AddressType']), ('erand', f['Rand']),
                    ('address', int(compact(d), 16))]:
        if name == 'address' and old and name not in old:
            continue
        default = 'hex(b):00,00,00,00,00,00,00,00' if name in ('address', 'erand') else 'dword:'
        values[name] = integer(n, old.get(name, default))
    if 'IRK' in f:
        raw = bytes.fromhex(f['IRK'])
        values['irk'] = encode(raw[::-1] if reverse else raw)
    if signature in f:
        values['csrk'] = encode(bytes.fromhex(f[signature]))
    changes[path] = values
