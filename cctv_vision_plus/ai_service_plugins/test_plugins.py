import unittest

import iso6346
from container_recognizer import ContainerVoter
from meter_reader import DrumVoter
from parking_occupancy import occupancy
from red_light import RedLightMonitor


class T(unittest.TestCase):
    def test_check_digit(self):
        self.assertTrue(iso6346.is_valid('EITU0509780'))   # numbers shown in the reel
        self.assertTrue(iso6346.is_valid('TCNU8796754'))
        self.assertFalse(iso6346.is_valid('EITU0509781'))
        self.assertTrue(iso6346.is_valid('CSQU3054383'))   # ISO 6346 reference example

    def test_repair(self):
        self.assertEqual(iso6346.repair('EITU O5O978 O'), ('EITU0509780', 'repaired'))
        self.assertEqual(iso6346.repair('EITU0509780')[1], 'valid')
        self.assertEqual(iso6346.repair('EITU0509781')[1], 'invalid')

    def test_size(self):
        self.assertEqual(iso6346.decode_size_type('22G1')['length_ft'], 20)
        self.assertEqual(iso6346.decode_size_type('45G1')['length_ft'], 40)   # 45G1 = 40 ft high cube
        self.assertIn('high cube', iso6346.decode_size_type('45G1')['height'])

    def test_voter(self):
        v = ContainerVoter(min_votes=3)
        res = None
        for raw in ['EITU0509780', 'EITU O5O978O', 'EITU0509780']:
            res = v.add(1, raw, '22G1') or res
        self.assertEqual(res[0], 'EITU0509780')
        self.assertEqual(res[1], '22G1')

    def test_red_light(self):
        m = RedLightMonitor([(0, 100), (200, 100)], grace_seconds=1.0)
        m.update('red', {7: (50, 120)}, now=0)
        self.assertEqual(m.update('red', {7: (50, 90)}, now=3), [(7, 3)])
        m2 = RedLightMonitor([(0, 100), (200, 100)])
        m2.update('green', {7: (50, 120)}, now=0)
        self.assertEqual(m2.update('green', {7: (50, 90)}, now=3), [])

    def test_parking(self):
        slots = [[(0, 0), (10, 0), (10, 10), (0, 10)], [(20, 0), (30, 0), (30, 10), (20, 10)]]
        self.assertEqual(occupancy(slots, [(1, 1, 9, 9)])[:2], (2, 1))

    def test_meter(self):
        d = DrumVoter(drums=8, decimals=3)
        for _ in range(5):
            d.add([0, 0, 2, 7, 0, 0, 7, 9])
        d.add([0, 0, 2, 7, 0, 0, 7, 8])
        self.assertEqual(d.result()[0], 270.079)


class LiveTests(unittest.TestCase):
    def test_speed(self):
        import numpy as np
        from speed_estimator import SpeedEstimator, apply_h, band, homography
        src = [(300, 200), (420, 200), (600, 340), (100, 340)]
        est = SpeedEstimator(src, 7.5, 40.0, lanes=2)
        inv = np.linalg.inv(est.m)
        last = None
        for i in range(12):                     # 20 m/s = 72 km/h, 10 fps, lane 2, moving towards the camera
            t = i / 10.0
            px = apply_h(inv, (5.5, 5.0 + 20.0 * t))
            last = est.update(1, px, t) or last
        self.assertAlmostEqual(last['speed_kph'], 72.0, delta=1.0)
        self.assertEqual((last['lane'], last['direction']), (2, 'towards'))
        self.assertEqual((band(40), band(72), band(130)), ('green', 'yellow', 'red'))

    def test_tables(self):
        from table_monitor import TableDebouncer, count_people
        tables = [{'code': 'T01', 'polygon': [(0, 0), (10, 0), (10, 10), (0, 10)]}]
        self.assertEqual(count_people(tables, [(5, 5), (50, 50)]), {'T01': 1})
        d = TableDebouncer(occupied_after=20, free_after=45)
        self.assertFalse(d.update('T01', 2, 0))
        self.assertFalse(d.update('T01', 2, 10))
        self.assertTrue(d.update('T01', 2, 21))
        self.assertTrue(d.update('T01', 0, 30))        # waiter walked by / guest stood up briefly
        self.assertTrue(d.update('T01', 0, 60))
        self.assertFalse(d.update('T01', 0, 80))

    def test_desk(self):
        from workstation_status import DeskTracker
        d = DeskTracker(absent_after=30, phone_after=5, idle_after=120, warmup=5)
        self.assertEqual(d.update(0, True), 'detecting')
        self.assertEqual(d.update(10, True), 'working')
        self.assertEqual(d.update(12, True, phone_in_hand=True), 'working')
        self.assertEqual(d.update(18, True, phone_in_hand=True), 'phone')
        self.assertEqual(d.update(19, False), 'working')
        self.assertEqual(d.update(60, False), 'absent')


class ClipTest(unittest.TestCase):
    def test_clip_roundtrip(self):
        import shutil
        try:
            import cv2
            import numpy as np
        except ImportError:
            self.skipTest('opencv not installed')
        if not shutil.which('ffmpeg'):
            self.skipTest('ffmpeg missing')
        import base64
        import time
        from clip_buffer import ClipBuffer
        b = ClipBuffer(pre_seconds=2, fps=10)
        for i in range(25):
            b.push(np.full((240, 321, 3), i * 9, np.uint8))     # odd width on purpose
            time.sleep(0.11)
        out = b.make_clip(post_seconds=0)
        self.assertIsNotNone(out)
        self.assertEqual(base64.b64decode(out)[4:8], b'ftyp')


if __name__ == '__main__':
    unittest.main()
