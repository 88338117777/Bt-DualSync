import unittest

from dualsync.records import Record
from dualsync.rotation import rotations


def keyboard(time=0):
    return Record('MX KEYS S', {'LTK': 'fake', 'AddressType': 1}, last_used=time)


class RotationTests(unittest.TestCase):
    def test_nonfixed_increment(self):
        prefix = 'DD:11:22:33:44:'
        old, mid, new = [('adapter', prefix + suffix) for suffix in ('10', '14', '15')]
        history, proposals = rotations({old: keyboard(), mid: keyboard()}, {new: keyboard()})
        self.assertEqual(history, {old: new[1], mid: new[1]})
        self.assertEqual(proposals, {new: mid[1]})

    def test_ambiguous(self):
        old = ('adapter', 'DD:11:22:33:44:01')
        new = ('adapter', 'DD:11:22:33:44:02')
        for other in (('other', new[1]), ('adapter', 'DD:11:22:33:44:FF'),
                      ('adapter', 'DD:11:22:33:45:02')):
            self.assertEqual(rotations({old: keyboard()}, {other: keyboard()}), ({}, {}))
        self.assertEqual(rotations({old: keyboard()}, {old: keyboard(20), new: keyboard(10)}),
                         ({}, {}))
