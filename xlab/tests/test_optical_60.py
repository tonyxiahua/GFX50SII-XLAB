"""Decode the local clock target without camera files or a display."""
import io
from pathlib import Path
import random
import sys
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import check_optical_60 as target


def word(t):
    return (t % 32768) | 0x8000


def fixture(value, noise=0, changed=-1, width=630):
    # An independent polynomial division for the check byte.
    data = value << 8
    crc = data
    for i in range(23, 7, -1):
        if crc & (1 << i):
            crc ^= 0x107 << (i-8)
    bits = '111010'+''.join('10' if b == '1' else '01' for b in f'{data | crc:024b}')+'011001'
    left = (960-width)//2 - 24
    rnd = random.Random(17)
    def pixel(i):
        j = (i-left)*60//width
        light = 0 <= j < len(bits) and (int(bits[j]) ^ (j == changed))
        return (194 if light else 35) + (rnd.randint(-noise, noise) if noise else 0)
    return bytes(pixel(i) for i in range(960))


class ClockTarget(unittest.TestCase):
    def test_line_under_zoom_and_noise(self):
        for n, width in ((0, 480), (481, 749), (65535, 840), (0x8000, 580), (58627, 681)):
            self.assertEqual(target.read_row(fixture(n, 16, width=width)), n)
        self.assertIsNone(target.read_row(fixture(word(1572), changed=13)))
        self.assertIsNone(target.read_row(fixture(word(1572))[::-1]))
        self.assertIsNone(target.read_row(bytes([55])*960))
        self.assertIsNone(target.read_row(fixture(word(1572), width=180)))
        broken = bytearray(fixture(word(51), width=600))
        a = 156+100
        broken[a:a+20] = broken[a+10:a+20]+broken[a:a+10]
        self.assertIsNone(target.read_row(broken))

    def test_optical_time_and_tolerance(self):
        # Independent 120 Hz clock, including a wrap about halfway through.
        values = [word(31779+round((2*i+(i % 5 == 0))*1000/120)) for i in range(120)]
        good = target.timing(values)
        self.assertTrue(good['consistent'])
        self.assertTrue(1970 <= good['observed_span_ms'] <= 1998)
        self.assertFalse(good['hardware_verified'])
        for seq in (values[1:], [x & 32767 for x in values],
                    [word(round(1000*i/30)) for i in range(120)],
                    [word(round(1000*(i//2)/30)) for i in range(120)]):
            self.assertFalse(target.timing(seq)['consistent'])
        for v in (None, values[57], values[59], values[58] & 32767):
            seq = list(values)
            seq[58] = v
            self.assertFalse(target.timing(seq)['consistent'])

    def test_a_local_speed_change_between_whole_seconds_fails(self):
        for n in (120, 300, 600):
            values = [word(31017+round(i*1000/60)) for i in range(n)]
            good = target.timing(values)
            self.assertTrue(good['consistent'])
            # Whole-second boundaries and overall duration remain exact,
            # but two measurements in between show a 978 ms window.
            values[15] += 11
            values[75] -= 11
            measured = target.timing(values)
            self.assertFalse(measured['consistent'])
            self.assertEqual(measured['window_60_ms'], [1000]*(n//60-1))
            self.assertEqual(measured['rolling_windows'], n-60)
            self.assertEqual(measured['shortest_60_ms'], 978)
            self.assertEqual(measured['bad_window_starts'], [16])

    def test_all_three_durations_need_a_continuous_independent_clock(self):
        for seconds in (2, 5, 10):
            n = 60*seconds
            values = [word(30456+round(i*1000/60)) for i in range(n)]
            sample = target.timing(values)
            self.assertTrue(sample['consistent'])
            self.assertEqual(sample['intervals'], n-1)
            self.assertEqual(sample['window_60_ms'], [1000]*(seconds-1))
            self.assertEqual(sample['unique_times'], n)
            self.assertEqual(sample['max_gap_ms'], 17)
            self.assertFalse(sample['hardware_verified'])
            last = list(values)
            last[-1] = last[-2]
            result = target.timing(last)
            self.assertFalse(result['consistent'])
            self.assertEqual(result['nonincreasing_frames'], [n])
            last[-1] = None
            self.assertEqual(target.timing(last)['unreadable_frames'], [n])
        self.assertFalse(target.timing(values[:180])['consistent'])
        # Independent clocks can be non-repeating and roughly correct over
        # the entire file, yet slip over one of its 60-picture intervals.
        transient = [word(2000+round(i*1000/60) + (10 if i==60 else -10 if i==120 else 0))
                     for i in range(300)]
        self.assertFalse(target.timing(transient)['consistent'])

    def test_only_one_stable_scanline_location(self):
        blank = bytes([35])*960

        def image(n, top):
            return blank*top + fixture(n)*25 + blank*(120-25-top)
        data = image(word(94), 26)+image(word(110), 26)+image(word(127), 59)
        self.assertEqual(target.read_frames(io.BytesIO(data), 3), [word(94), word(110), None])
        with self.assertRaises(ValueError):
            target.read_frames(io.BytesIO(data[:-1]), 3)
        with self.assertRaises(ValueError):
            target.read_frames(io.BytesIO(data), 2)

    def test_no_camera_claim_from_simulator_or_wrong_rate(self):
        with patch.object(target.r23, 'inspect') as media:
            path = Path(__file__).resolve()
            for fps, source, num in [('60', 'known_simulator', 120), ('60', 'generated_pattern', 120),
                                     ('60000/1001', 'unverified', 120), ('60', 'unverified', 60)]:
                media.return_value = dict(fps=fps, source=source, frames=num, fhd_422=True, seconds=2,
                                          slices={'EX': num}, picture_check=dict(unique=num, repeated=[]))
                with self.assertRaises(ValueError):
                    target.verify(path, set())
