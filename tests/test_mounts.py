import tempfile
import unittest
from pathlib import Path

from dualsync.__main__ import arguments
from dualsync.mounts import SYSTEM, windows_mount
from dualsync.registry import Error


class WindowsMount(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.table = self.root / 'mountinfo'

    def add(self, name, fs='ntfs3', system=True):
        path = self.root / name
        path.mkdir(exist_ok=True)
        if system:
            (path / SYSTEM).parent.mkdir(parents=True, exist_ok=True)
            (path / SYSTEM).touch()
        encoded = str(path).replace('\\', r'\134').replace(' ', r'\040')
        with self.table.open('a') as stream:
            stream.write(f'27 1 8:1 / {encoded} ro shared:4 - {fs} /dev/sda1 ro\n')
        return path

    def test_unique(self):
        self.add('data', system=False)
        self.add('network', 'cifs')
        expected = self.add(r'Windows 11\系统', 'fuseblk')
        self.assertEqual(windows_mount(mountinfo=self.table), expected)

    def test_multiple(self):
        self.add('first')
        self.add('second', 'ntfs')
        with self.assertRaisesRegex(Error, '--win-mount.*first.*second'):
            windows_mount(mountinfo=self.table)

    def test_no_match(self):
        path = self.add('data', system=False)
        (path / SYSTEM).parent.mkdir(parents=True)
        (path / SYSTEM).symlink_to(self.table)
        with self.assertRaisesRegex(Error, 'No mounted'):
            windows_mount(mountinfo=self.table)

    def test_manual_override(self):
        args = arguments(['list', '--win-mount', str(self.root)])
        self.assertEqual(windows_mount(args.win_mount, mountinfo=self.table), self.root)
        with self.assertRaisesRegex(Error, '--win-mount'):
            windows_mount(mountinfo=self.table)

    def test_optional_for_every_command(self):
        for argv in (['list'], ['diff'], ['sync', '--all'], ['backup'], ['restore', 'id']):
            self.assertIsNone(arguments(argv).win_mount)

    def test_kernel_ntfs3_and_legacy_ntfs(self):
        for fs in ('ntfs3', 'ntfs', 'fuse.ntfs-3g'):
            with self.subTest(fs=fs):
                self.table.write_text('')
                expected = self.add(fs, fs)
                self.assertEqual(windows_mount(mountinfo=self.table), expected)
