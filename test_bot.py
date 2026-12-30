import unittest
from bot import D,plan,setup

class Tests(unittest.TestCase):
    def test_size(self):
        self.assertEqual(plan(D(100),D(103),D(".1"),D(".01"),D(1000)),(D(".75"),103,94))
    def test_stop(self):
        for h in (99,101,106):
            self.assertIsNone(plan(D(100),D(h),D(".1"),D(".01"),D(1000)))
    def test_entry(self):
        a=[(0,101,102,100,101,10)]*25+[(900000,101,102,98,99,15)]
        b=[(1800000,100,101,98,99,10),(2100000,99,99,96,97,10)]
        self.assertTrue(setup(a,b))
        self.assertIsNone(setup(a,b[:1]))
        self.assertIsNone(setup(a,b[:1]+[(2100000,99,101,96,100,10)]))
