import unittest
from unittest.mock import patch

from dualsync import ui
from dualsync.__main__ import arguments
from dualsync.records import Record


class Terminal:
    def __init__(self, keys):
        self.keys = iter(keys)
        self.text = []

    def getmaxyx(self):
        return 16, 54

    def getch(self):
        return ord(next(self.keys))

    def addstr(self, y, x, text, style):
        self.text.append(text)

    def erase(self):
        pass

    def refresh(self):
        pass


class ScreenTests(unittest.TestCase):
    def interact(self, keys, *argv):
        args = arguments(list(argv))
        calls = []
        win = Terminal(keys)
        device = ui.Device('11:22:33:44:55:66', 'CC:AA:BB:00:00:22',
                           Record('测试鼠标', {'LTK': 'secret-key'}),
                           Record('MX Anywhere 3', {'LTK': 'secret-other'}),
                           'unbased', '', (), False)

        def execute(opts, rows=None):
            if rows is not None:
                rows.append(device)
            else:
                self.assertEqual(opts.reviewed, device.identity)
                self.assertEqual(opts.adapter, device.adapter)
                self.assertEqual(opts.target, device.address)
                calls.append((opts.to, opts.dry_run))

        with patch.object(ui, 'colors', return_value=range(5)), \
                patch.object(ui.curses, 'set_escdelay'), patch.object(ui.curses, 'curs_set'):
            ui.screen(win, args, execute)
        self.assertNotIn('secret', ''.join(win.text))
        for label in ('Device', 'Status', 'Choose'):
            self.assertIn(label, win.text)
        self.assertIn('Linux', win.text)
        self.assertIn('Windows', win.text)
        self.assertIn('✓', win.text)
        return calls

    def test_preview_and_confirm(self):
        self.assertEqual(self.interact('\nl\nyq'), [('windows', True), ('windows', False)])

    def test_cancel(self):
        self.assertEqual(self.interact('\n\n\x1byq'), [('linux', True)])

    def test_readonly(self):
        for command in ('list', 'diff'):
            self.assertEqual(self.interact('\n\nyq', command), [])
        self.assertEqual(self.interact('\n\nyq', '--dry-run'), [('linux', True)])

    def test_width(self):
        self.assertEqual(ui.fit('蓝牙鼠标', 5), '蓝牙…')
