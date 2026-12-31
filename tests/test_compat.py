import subprocess
import sys
import unittest
from unittest.mock import patch

from dualsync import registry


class Compatibility(unittest.TestCase):
    def test_sbin_outside_path(self):
        with patch('dualsync.registry.shutil.which') as which:
            which.side_effect = lambda exe, path='': '/usr/sbin/reged' if '/usr/sbin' in path.split(':') else None
            self.assertEqual(registry.find_reged(), '/usr/sbin/reged')

    def test_missing_curses(self):
        script = """
import sys
sys.modules['curses'] = None
from dualsync.__main__ import arguments, ui
assert ui.curses is None
assert arguments(['list', '--non-interactive']).command == 'list'
"""
        subprocess.run([sys.executable, '-B', '-c', script], check=True)
