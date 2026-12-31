import contextlib
import io
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from dualsync import registry, storage
from dualsync.__main__ import arguments, run, status
from dualsync.records import compact, linux
from dualsync.registry import Error, encode
from tests.hive import empty

A = '11:22:33:44:55:66'
D = 'CC:AA:BB:00:00:22'
OLD = D[:-2] + '1C'
ONE = 'AB' * 16
TWO = 'CD' * 16
THREE = 'EF' * 16
ROOT = registry.ROOT
BASE = ROOT + r'\ControlSet002\Services\BTHPORT\Parameters'
ADAPTER = BASE + '\\Keys\\' + compact(A)
CLASSIC = f'[General]\nName=EDIFIER W820NB\n[LinkKey]\nKey={ONE}\nType=4\nPINLength=0\n'
BLE = f"""[General]
Name=MX Anywhere 3
AddressType=static
[SlaveLongTermKey]
Key=0x{ONE}
Authenticated=2
EncSize=16
Rand=0x0102
EDiv=5
[IdentityResolvingKey]
Key={THREE}
"""


class Parsing(unittest.TestCase):
    def test_legacy(self):
        rec = linux(BLE.encode())
        self.assertFalse(rec.bad)
        self.assertEqual(rec.fields['Rand'], 258)
        self.assertEqual(rec.fields['LTK'], ONE)
        self.assertTrue(linux(b'[General]\nName=test').bad)
        self.assertTrue(linux(BLE.replace('=2\n', '=5\n').encode()).bad)
        self.assertTrue(linux(CLASSIC.replace(ONE, 'ab').encode()).bad)

    def test_threeway(self):
        l, w = [linux(CLASSIC.replace(ONE, v).encode()) for v in (ONE, TWO)]
        self.assertEqual(status(l, w, None), 'unbased')
        self.assertEqual(status(l, w, l.digest()), 'windows -> linux')
        self.assertEqual(status(l, w, w.digest()), 'linux -> windows')
        self.assertEqual(status(l, w, 'other'), 'conflict')

    def test_unicode(self):
        data = '[abc]\r\n"test"=hex(b):01,\\\r\n  02\r\n'
        self.assertEqual(registry.number(registry.parse(data.encode('utf-16'))['abc']['test']), 513)


@unittest.skipUnless(registry.find_reged(), 'reged required')
class Integration(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.blue = self.root / 'blue'
        self.home = self.root / 'home'
        self.mount = self.root / 'win'
        self.hive = self.mount / 'Windows/System32/config/SYSTEM'
        self.hive.parent.mkdir(parents=True)
        self.info = self.blue / A / D / 'info'
        self.info.parent.mkdir(parents=True)
        self.info.write_text(CLASSIC)
        self.seed(f'"{compact(D)}"={encode(bytes.fromhex(TWO))}')

    def seed(self, extra):
        (self.root / 'SYSTEM').write_bytes(empty())
        data = f"""Windows Registry Editor Version 5.00

[{ROOT}\\Select]
"Current"=dword:00000002

[{ADAPTER}]
{extra}

"""
        (self.root / 'init.reg').write_bytes(data.replace('\n', '\r\n').encode())
        registry.invoke(self.root, '-E', '-C', '-I', 'SYSTEM', ROOT, 'init.reg', importing=True)
        self.hive.write_bytes((self.root / 'SYSTEM').read_bytes())

    def cli(self, *argv):
        args = arguments([*argv, '--win-mount', str(self.mount), '--non-interactive'])
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            run(args, storage.Store(self.mount, self.blue, self.home), self.root)
        return out.getvalue()

    def test_classic(self):
        self.assertNotIn(TWO, self.cli('diff'))
        with self.assertRaises(Error):
            self.cli('sync', '--all')
        self.cli('sync', '--to', 'windows', D, '--dry-run')
        self.assertFalse(self.home.exists())
        original = self.hive.read_bytes()
        self.cli('sync', '--prefer', 'linux', D)
        self.assertIn('synced', self.cli('list'))
        backup = next((self.home / 'backups').iterdir())
        self.assertNotIn(ONE, (self.home / 'state.json').read_text())
        self.cli('restore', backup.name)
        self.assertEqual(original, self.hive.read_bytes())
        self.cli('sync', D, '--to', 'linux')
        self.assertIn(TWO, self.info.read_text())
        self.info.write_text(CLASSIC)
        self.cli('sync', '--all')
        self.assertIn('synced', self.cli('list'))

    def test_ble_create_drift_restore(self):
        self.info.write_text(BLE)
        self.seed(f'\n[{BASE}\\Devices\\{compact(D)}]\n"Name"={encode(b"MX Anywhere 3")}')
        self.cli('sync', D, '--to', 'windows', '--create-ble')
        self.assertIn('synced', self.cli('list'))
        old = self.info.parent.with_name(OLD)
        self.info.parent.rename(old)
        (old / 'info').write_text(BLE.replace(ONE, TWO))
        prior = set((self.home / 'backups').iterdir())
        self.cli('sync', D, '--to', 'linux', '--from-mac', OLD)
        self.assertIn('Rand=258', self.info.read_text())
        self.assertIn(ONE, self.info.read_text())
        self.assertFalse(old.exists())
        backup, = set((self.home / 'backups').iterdir()) - prior
        self.cli('restore', backup.name)
        self.assertFalse(self.info.exists())
        self.assertIn(TWO, (old / 'info').read_text())

    def test_guards(self):
        (self.mount / 'hiberfil.sys').write_bytes(b'hibr' + bytes(4092))
        original = self.hive.read_bytes()
        with self.assertRaisesRegex(Error, 'hibernation'):
            self.cli('sync', D, '--to', 'windows')
        self.cli('sync', D, '--to', 'linux', '--dry-run')
        self.assertFalse(self.home.exists())
        self.cli('sync', D, '--to', 'linux')
        self.assertIn(TWO, self.info.read_text())
        backup, = (self.home / 'backups').iterdir()
        self.cli('restore', backup.name)
        self.assertEqual(self.info.read_text(), CLASSIC)
        self.assertEqual(self.hive.read_bytes(), original)
        raw = bytearray(self.hive.read_bytes())
        raw[4] ^= 1
        self.hive.write_bytes(raw)
        with self.assertRaises(Error):
            self.cli('list')

    def test_hibernation_blocks_system_restore(self):
        self.cli('sync', D, '--to', 'windows')
        backup, = (self.home / 'backups').iterdir()
        before = self.hive.read_bytes()
        (self.mount / 'hiberfil.sys').write_bytes(b'hibr' + bytes(4092))
        with self.assertRaisesRegex(Error, 'hibernation'):
            self.cli('restore', backup.name)
        self.assertEqual(before, self.hive.read_bytes())

    def test_rollback(self):
        real = storage.atomic
        def fail(path, data):
            if path == self.home / 'state.json' and data:
                raise OSError
            real(path, data)
        with patch.object(storage, 'atomic', fail), self.assertRaises(OSError):
            self.cli('sync', D, '--to', 'linux')
        self.assertEqual(CLASSIC, self.info.read_text())

    def test_classic_only_windows(self):
        self.info.unlink()
        self.info.parent.rmdir()
        with self.assertRaises(Error):
            self.cli('sync', D, '--to', 'linux')
        self.cli('sync', D, '--to', 'linux', '--link-type', '4')
        self.assertIn(TWO, self.info.read_text())
        self.assertIn('Type=4', self.info.read_text())
        backup, = (self.home / 'backups').iterdir()
        self.cli('restore', backup.name)
        self.assertFalse(self.info.exists())

    def test_unknown_and_malformed(self):
        self.info.write_text(BLE.replace('MX Anywhere 3', 'Unknown Mouse'))
        self.assertIn('skip', self.cli('sync', '--all'))
        self.info.write_text('[General]\nName=No key')
        self.assertIn('unsupported', self.cli('list'))
        self.assertFalse(self.home.exists())

    def test_manual_backup(self):
        self.cli('backup')
        backup, = (self.home / 'backups').iterdir()
        self.info.write_text(BLE)
        self.cli('restore', backup.name)
        self.assertEqual(self.info.read_text(), CLASSIC)
        (backup / 'SYSTEM').write_bytes(b'broken')
        with self.assertRaises(Error):
            self.cli('restore', backup.name)

    def test_multiple_adapters(self):
        adapter2 = '22:33:44:55:66:77'
        second = self.blue / adapter2 / D / 'info'
        second.parent.mkdir(parents=True)
        second.write_text(CLASSIC)
        with self.assertRaises(Error):
            self.cli('sync', D, '--to', 'linux')
        self.cli('sync', D, '--adapter', A, '--to', 'linux')
        self.assertEqual(second.read_text(), CLASSIC)

    def test_ble_conversion(self):
        irk = bytes(range(16))
        values = f"""
[{ADAPTER}\\{compact(OLD)}]
"Address"={encode(int(compact(D), 16).to_bytes(8, 'little'), 'hex(b)')}
"AddressType"=dword:00000001
"AuthReq"=dword:0000000d
"LTK"={encode(bytes.fromhex(TWO))}
"IRK"={encode(irk)}
"CSRK"={encode(bytes.fromhex(ONE))}
"KeyLength"=dword:00000010
"EDIV"=dword:0000001a
"ERand"=hex(b):01,02,03,04,05,06,07,08
"""
        self.seed(values)
        self.info.write_text(BLE + f'[LocalSignatureKey]\nKey={THREE}\nCounter=13\n')
        options = ('--csrk', 'local', '--reverse-irk')
        self.cli('sync', D, '--to', 'linux', *options)
        r = linux(self.info.read_bytes())
        self.assertEqual(r.fields['IRK'], irk[::-1].hex().upper())
        self.assertEqual(r.fields['Rand'], 0x0807060504030201)
        self.assertEqual(r.fields['Authenticated'], 3)
        self.assertEqual(r.fields['EDiv'], 26)
        self.assertEqual(r.config['LocalSignatureKey']['Counter'], '0')
        self.info.write_text(self.info.read_text().replace(TWO, THREE))
        self.cli('sync', D, *options)
        self.assertIn('synced', self.cli('list', D, *options))

    def test_batch_conflict_is_atomic(self):
        second = self.info.parent.with_name(OLD) / 'info'
        second.parent.mkdir()
        second.write_text(CLASSIC)
        initial = self.hive.read_bytes()
        with self.assertRaises(Error):
            self.cli('sync', '--all')
        self.assertEqual(initial, self.hive.read_bytes())
        self.assertFalse(self.home.exists())

    def test_failed_readback(self):
        original = self.hive.read_bytes()
        real = registry.invoke
        def discard_import(folder, *args, importing=False):
            if not importing:
                real(folder, *args)
        with patch.object(registry, 'invoke', discard_import), self.assertRaisesRegex(Error, 'verification'):
            self.cli('sync', D, '--to', 'windows')
        self.assertEqual(original, self.hive.read_bytes())
        self.assertFalse(self.home.exists())

    def test_keyboard_rotation_old_still_in_windows(self):
        from dualsync.ui import sync_options

        def keyboard(addr, value):
            return f"""
[{ADAPTER}\\{compact(addr)}]
"AddressType"=dword:00000001
"AuthReq"=dword:0000000d
"LTK"={encode(bytes.fromhex(value))}
"IRK"={encode(bytes.fromhex(THREE))}
"KeyLength"=dword:00000010
"EDIV"=dword:00000000
"ERand"=hex(b):00,00,00,00,00,00,00,00

[{BASE}\\Devices\\{compact(addr)}]
"Name"={encode(b"MX KEYS S")}
"""
        old, new = D[:-2] + 'C7', D[:-2] + 'CD'
        other = 'CC:AA:BB:11:22:28'
        self.seed(keyboard(old, ONE) + keyboard(new, TWO))
        self.info.parent.rename(self.info.parent.with_name(old))
        first = self.blue / A / old / 'info'
        second = self.blue / A / other / 'info'
        second.parent.mkdir()
        sample = BLE.replace('MX Anywhere 3', 'MX KEYS S')
        sample += sample[sample.index('[SlaveLongTermKey]'):sample.index('[IdentityResolvingKey]')].replace(
            'SlaveLongTermKey', 'PeripheralLongTermKey')
        first.write_text(sample)
        second.write_text(sample)
        rows = []
        opts = arguments([])
        run(opts, storage.Store(self.mount, self.blue, self.home), self.root, rows)
        devices = {row.address: row for row in rows}
        self.assertEqual(devices[old].status, 'history')
        with self.assertRaisesRegex(Error, 'Sync the new'):
            self.cli('cleanup', old)
        self.assertEqual(devices[other].status, 'linux-only')
        row = devices[new]
        self.assertEqual(row.targets, ['linux'])
        self.assertEqual(row.bindings, ('—', '✓'))
        self.assertEqual(devices[old].bindings, ('✓', '✓'))
        self.assertEqual(devices[other].bindings, ('✓', '—'))
        self.assertIn('+0x06', row.migration())
        with self.assertRaises(Error):
            self.cli('sync', new, '--to', 'linux', '--from-mac', other)
        self.cli('sync', '--all', '--to', 'linux')
        self.assertFalse(self.home.exists())
        (self.mount / 'hiberfil.sys').write_bytes(b'hibr' + bytes(4092))
        before = self.hive.read_bytes()
        with contextlib.redirect_stdout(io.StringIO()):
            for dry in (True, False):
                run(sync_options(opts, row, 'linux', dry),
                    storage.Store(self.mount, self.blue, self.home), self.root)
                self.assertEqual(first.exists(), dry)
        self.assertEqual(self.hive.read_bytes(), before)
        self.assertEqual((self.blue / A / new / 'info').read_text().count(TWO), 2)
        self.assertEqual(second.read_text(), sample)
        self.assertIn('synced', self.cli('list', new))
        backup, = (self.home / 'backups').iterdir()
        with self.assertRaisesRegex(Error, 'hibernation'):
            self.cli('cleanup', old)
        (self.mount / 'hiberfil.sys').unlink()
        self.cli('cleanup', old, '--dry-run')
        self.assertEqual(self.hive.read_bytes(), before)
        self.cli('cleanup', old)
        self.assertNotIn(old, self.cli('list'))
        self.assertIn('synced', self.cli('list', new))
        cleanup_backup, = set((self.home / 'backups').iterdir()) - {backup}
        self.cli('restore', cleanup_backup.name)
        self.assertEqual(self.hive.read_bytes(), before)
        self.cli('restore', backup.name)
        self.assertEqual(first.read_text(), sample)
        self.assertEqual(second.read_text(), sample)

    def execute_cli(self, *argv):
        from dualsync.__main__ import execute
        args = arguments([*argv, '--win-mount', str(self.mount), '--non-interactive'])
        factory = tempfile.TemporaryDirectory
        with patch('dualsync.__main__.tempfile.TemporaryDirectory',
                   side_effect=lambda **kw: factory(dir=self.root)), contextlib.redirect_stdout(io.StringIO()):
            return execute(args, self.mount, self.blue, self.home)

    @patch('dualsync.service.run')
    def test_restart_after_commit_only(self, systemctl):
        def restart(cmd, **kwargs):
            self.assertEqual(cmd, ['systemctl', 'restart', 'bluetooth.service'])
            self.assertIn(TWO, self.info.read_text())
            self.assertTrue((self.home / 'state.json').exists())
        systemctl.side_effect = restart
        self.execute_cli('sync', D, '--to', 'linux', '--dry-run')
        systemctl.assert_not_called()
        self.assertTrue(self.execute_cli('sync', D, '--to', 'linux'))
        self.execute_cli('sync', '--all')
        systemctl.assert_called_once()
        systemctl.side_effect = None
        backup, = (self.home / 'backups').iterdir()
        self.execute_cli('restore', backup.name)
        self.assertEqual(systemctl.call_count, 2)
        self.execute_cli('sync', D, '--to', 'windows')
        self.assertEqual(systemctl.call_count, 2)

    @patch('dualsync.service.run', side_effect=FileNotFoundError)
    def test_restart_failure_preserves_commit(self, systemctl):
        with self.assertRaisesRegex(Error, 'Restart failed'):
            self.execute_cli('sync', D, '--to', 'linux')
        self.assertIn(TWO, self.info.read_text())

    @patch('dualsync.service.run')
    def test_restart_detects_cached_keys(self, systemctl):
        systemctl.side_effect = lambda *a, **kw: self.info.write_text(CLASSIC)
        with self.assertRaisesRegex(Error, 'Pairing changed after restart'):
            self.execute_cli('sync', D, '--to', 'linux')

    def test_cleanup_linux_only(self):
        from dualsync.ui import cleanup_options

        self.info.write_text(BLE)
        self.seed(f'\n[{BASE}\\Devices\\{compact(D)}]\n"Name"={encode(b"MX Anywhere 3")}')
        self.cli('sync', D, '--to', 'windows', '--create-ble')
        hive = self.hive.read_bytes()
        (self.mount / 'hiberfil.sys').write_bytes(b'hibr' + bytes(4092))
        old = self.info.parent.with_name(OLD) / 'info'
        old.parent.mkdir()
        old.write_text(BLE.replace(ONE, TWO))
        prior = set((self.home / 'backups').iterdir())
        rows = []
        opts = arguments([])
        run(opts, storage.Store(self.mount, self.blue, self.home), self.root, rows)
        row = next(r for r in rows if r.address == OLD)
        self.assertEqual(row.replacement, D)
        with self.assertRaises(Error):
            self.cli('cleanup', D)
        self.cli('cleanup', OLD, '--dry-run')
        self.assertTrue(old.exists())
        self.assertEqual(prior, set((self.home / 'backups').iterdir()))
        self.info.write_text(BLE.replace(ONE, THREE))
        with self.assertRaises(Error):
            self.cli('cleanup', OLD)
        self.info.write_text(BLE)
        with contextlib.redirect_stdout(io.StringIO()):
            expected = run(cleanup_options(opts, row, False),
                           storage.Store(self.mount, self.blue, self.home), self.root)
        self.assertEqual(expected, {f'{A}/{OLD}/info': None})
        self.assertFalse(old.exists())
        self.assertEqual(self.info.read_text(), BLE)
        self.assertEqual(self.hive.read_bytes(), hive)
        backup, = set((self.home / 'backups').iterdir()) - prior
        self.cli('restore', backup.name)
        self.assertEqual(old.read_text(), BLE.replace(ONE, TWO))
        old.write_text('[ConnectionParameters]\nMinInterval=6\n')
        self.assertNotIn(OLD, self.cli('list'))
        self.cli('cleanup', OLD)
        self.assertFalse(old.exists())
        self.assertEqual(self.info.read_text(), BLE)
        self.assertEqual(self.hive.read_bytes(), hive)

    def test_unpaired_metadata_after_restart(self):
        from dualsync import service

        old = self.info.parent.with_name(OLD) / 'info'
        old.parent.mkdir()
        for raw in (b'', b'[ConnectionParameters]\nMinInterval=6\n', b'[General]\nTrusted=true\n'):
            old.write_bytes(raw)
            self.assertNotIn(OLD, self.cli('list'))
            self.assertIn('no pairing key', self.cli('list', OLD, '-v'))
            with patch('dualsync.service.run'):
                service.restart(storage.Store(self.mount, self.blue, self.home), {f'{A}/{OLD}/info': None})
        for raw in (b'[LinkKey]\nKey=broken', b'[LongTermKey]', b'[UnknownKey]', b'bad ini'):
            old.write_bytes(raw)
            self.assertIn(OLD, self.cli('list'))
            with self.assertRaises(Error):
                self.cli('cleanup', OLD)
            with patch('dualsync.service.run'), self.assertRaises(service.ApplyError):
                service.restart(storage.Store(self.mount, self.blue, self.home), {f'{A}/{OLD}/info': None})

    @patch('dualsync.service.run')
    def test_manual_restart(self, systemctl):
        self.execute_cli('sync', D, '--to', 'linux', '--no-restart')
        systemctl.assert_not_called()
        self.assertIn(TWO, self.info.read_text())
