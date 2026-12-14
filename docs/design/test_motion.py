"""Independent checks of trajectory, mechanical port and encoded artifact."""
import csv
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import numpy as np
from mirror import verify
from demo import CONTACT, FINGERS, Fixture, HERE, SECONDS, profiles, select


class Motion(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.drives = profiles(HERE/'profiles.json')

    def test_geometry_and_sign(self):
        for finger in FINGERS:
            fixture = Fixture([finger], finger)
            self.assertAlmostEqual(fixture.radius, dict(thumb=.14, index=.175,
                middle=.188, ring=.178, pinky=.165)[finger], places=6)
            for angle in (0, CONTACT, CONTACT+.01):
                plus, _ = fixture.move(angle-1e-6, False)
                minus, _ = fixture.move(angle+1e-6, False)
                _, tangent = fixture.move(angle, False)
                np.testing.assert_allclose((plus-minus)/2e-6, tangent, atol=1e-8, rtol=0)
                self.assertLess(tangent @ fixture.normal, 0)

    def test_subset_and_exchange(self):
        fixture = Fixture(['thumb', 'ring'], 'ring')
        self.assertEqual(select(fixture.names)['ring'][1], 3)
        a, b = [list(fixture.samples(self.drives[key], 12))[105] for key in ('index','ring')]
        self.assertEqual(a['phase'], 'hold')
        self.assertAlmostEqual(a['force_N'], 2*b['force_N'])
        self.assertAlmostEqual(b['torque_Nm'], .04)
        self.assertAlmostEqual(b['x_m'], .004)

    def test_invalid(self):
        with self.assertRaises(ValueError):
            Fixture(['thumb'], 'ring')
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)/'case.json'
            for unknown in (True, False):
                data = json.loads((HERE/'profiles.json').read_text())
                if unknown:
                    data['fingers']['index'] = 'unknown'
                else:
                    data['motors']['A']['radius'] = 0
                path.write_text(json.dumps(data))
                with self.assertRaises(ValueError):
                    profiles(path)

    def test_reflection(self):
        for name in FINGERS:
            original = Fixture([name], name)
            mirror = Fixture([name], name, True)
            np.testing.assert_allclose(mirror.normal, original.normal*[1,-1,1], atol=1e-10)
            for a, b in zip(original.samples(self.drives[name], 24),
                            mirror.samples(self.drives[name], 24), strict=True):
                verify(a, b)
            # A wrongly mirrored axis must be observable, even if the point is unchanged.
            with self.assertRaises(AssertionError):
                verify(a, dict(b, h_m=-b['h_m']))

    def test_encoded(self):
        for folder in FOLDERS:
            movie = folder/'demo.mp4'
            info = json.loads(subprocess.check_output(['ffprobe', '-v', 'error',
                '-count_frames', '-show_streams', '-of', 'json', movie]))['streams'][0]
            self.assertEqual((info['width'],info['height'],info['codec_name']), (1280,720,'h264'))
            with (folder/'demo.csv').open() as stream:
                rows = list(csv.DictReader(stream))
            self.assertEqual(len(rows), int(info['nb_read_frames']))
            self.assertAlmostEqual(float(info['duration']), SECONDS)
            self.assertEqual({r['phase'] for r in rows},
                             {'curl','approach','push','hold','unload','release'})
            fps = len(rows)/SECONDS
            for i, row in enumerate(rows):
                self.assertEqual(int(row['frame']), i)
                self.assertAlmostEqual(float(row['time_s']), i/fps)
                if row['phase'] == 'curl':
                    self.assertEqual(row['force_N'], '')
                    continue
                x, v, h, cap, f, half, tau = [float(row[key]) for key in
                    ('x_m','speed_m_s','h_m','cap_N','force_N','half_N','torque_Nm')]
                self.assertAlmostEqual(tau, -h*f)
                self.assertAlmostEqual(f, min(cap, max(0,500*x+2*v)) if x>0 else 0)
                self.assertAlmostEqual(half, min(f,cap/2))
            subprocess.run(['ffmpeg','-v','error','-xerror','-i',movie,'-f','null','-'],check=True)


FOLDERS = [HERE]
if __name__ == '__main__':
    if len(sys.argv)>1:
        FOLDERS = list(map(Path, sys.argv[1:]))
    unittest.main(argv=sys.argv[:1])
