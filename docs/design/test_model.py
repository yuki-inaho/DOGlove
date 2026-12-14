import unittest
from math import nan
from model import Drive, select, wall, remote, reduce_xml, FINGERS


class Design(unittest.TestCase):
    def test_channels(self):
        self.assertEqual(sum(len(a)+1 for a, _ in select(FINGERS).values()), 21)
        self.assertEqual(select(['thumb', 'ring'])['ring'], ((10, 11, 12), 3))
        for bad in ([], ['index']*2, ['little']):
            with self.assertRaises(ValueError):
                select(bad)

    def test_geometry(self):
        tree = reduce_xml(['thumb', 'ring'])
        axes = {j.get('name') for j in tree.findall('.//worldbody//joint')}
        self.assertEqual(len(axes), 9)
        self.assertEqual(axes, {a.get('joint') for a in tree.find('actuator')})
        self.assertEqual({s.get('name') for s in tree.findall('.//site')},
                         {'thumb_tip_site', 'ring_tip_site'})

    def test_wall(self):
        d = Drive()
        self.assertEqual(wall(d, 0, 1), 0)
        self.assertEqual(wall(d, .002, -1), 0)
        self.assertEqual(wall(d, .002, .1, False), 0)
        self.assertAlmostEqual(wall(d, .002, .1), 1.2)
        self.assertAlmostEqual(wall(d, .1, .1), 1.6)
        self.assertAlmostEqual(wall(Drive(limit=.05), .002, .1), .8)
        for v in (0, -1, nan):
            with self.assertRaises(ValueError):
                Drive(radius=v)

    def test_remote(self):
        self.assertEqual([remote(s)[:2] for s in (10, 11, 50, 51, 100)],
                         [(False, False), (True, False), (True, False),
                          (True, True), (False, True)])
        self.assertEqual(remote(4000)[2], 1)


if __name__ == '__main__':
    unittest.main()
