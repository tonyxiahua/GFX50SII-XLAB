"""Local GFX50S II movie tests without a firmware image."""
from io import BytesIO
import os
from pathlib import Path
import struct
import sys
import unittest
from unittest.mock import patch

EMU = Path(__file__).resolve().parents[2] / 'mac-emulator'
sys.path.insert(0, str(EMU))
import record
import run
from movie_card import movie_from_card


def virtual_card():
    data = bytearray(12 * 512)
    def put(pos, value):
        struct.pack_into('<I', data, pos, value)
    put(454, 1)
    data[510:512] = data[1022:1024] = b'\x55\xaa'
    data[523:529] = b'\0\2\1\1\0\1'
    data[594:602] = b'FAT32   '
    put(544, 11)
    put(548, 1)
    put(556, 2)
    for n in (2, 3, 4, 8):
        put(1024 + n * 4, 0x0fffffff)
    put(1024 + 5 * 4, 8)
    for i, (name, cluster) in enumerate([(b'DCIM       ', 3), (b'100_FUJI   ', 4),
                                         (b'DSCF0001MOV', 5)]):
        p = (3 + i) * 512
        data[p:p+11] = name
        data[p+11] = 16 if i < 2 else 32
        put(p+26, cluster)
        if i == 2:
            put(p+28, 516)
    data[3072:3584] = b'A' * 512
    data[4608:4612] = b'last'
    return data


class RecordTests(unittest.TestCase):
    def test_two_takes_require_two_separate_fat_chains(self):
        import movie_card
        card = virtual_card()
        pos = 5 * 512 + 32
        card[pos:pos+11] = b'DSCF0002MOV'
        card[pos+11] = 32
        struct.pack_into('<HI', card, pos+26, 6, 4)
        struct.pack_into('<I', card, 1024 + 6*4, 0x0fffffff)
        card[3584:3588] = b'next'
        self.assertEqual(list(movie_card.movies_from_card(BytesIO(card), 2)), [
            ('DCIM/100_FUJI/DSCF0001.MOV', b'A'*512 + b'last'),
            ('DCIM/100_FUJI/DSCF0002.MOV', b'next')])
        with self.assertRaises(ValueError):
            movie_from_card(BytesIO(card))
        with self.assertRaises(ValueError):
            list(movie_card.movies_from_card(BytesIO(virtual_card()), 2))
        for cluster in (5, 8):
            struct.pack_into('<H', card, pos+26, cluster)
            with self.assertRaises(ValueError):
                list(movie_card.movies_from_card(BytesIO(card), 2))

    def test_negative_arm_run_requires_an_empty_dcim(self):
        import movie_card
        card = virtual_card()
        with self.assertRaises(ValueError):
            list(movie_card.movies_from_card(BytesIO(card), 0, True))
        # Even an empty file counts as an unclosed take.
        struct.pack_into('<I', card, 5*512+28, 0)
        with self.assertRaises(ValueError):
            list(movie_card.movies_from_card(BytesIO(card), 0, True))
        card[5*512] = 0
        self.assertEqual(list(movie_card.movies_from_card(BytesIO(card), 0, True)), [])
        with self.assertRaises(ValueError):
            list(movie_card.movies_from_card(BytesIO(card), 0))
        with self.assertRaises(ValueError):
            movie_from_card(BytesIO(card))

    def test_only_drift_diagnostics_allow_one_stopped_take_or_none(self):
        card = virtual_card()
        from movie_card import movies_from_card as files
        self.assertEqual(list(files(BytesIO(card), 1, True, optional=True)),
                         list(files(BytesIO(card), 1, True)))
        for n, arm in [(1, False), (2, True), (0, True)]:
            with self.assertRaises(ValueError):
                list(files(BytesIO(card), n, arm, optional=True))
        pos = 5*512
        card[pos+32:pos+64] = card[pos:pos+32]
        card[pos+32:pos+43] = b'DSCF0002MOV'
        with self.assertRaises(ValueError):
            list(files(BytesIO(card), 1, True, optional=True))
        card[pos+32] = 0
        struct.pack_into('<I', card, pos+28, 0)
        with self.assertRaises(ValueError):
            list(files(BytesIO(card), 1, True, optional=True))
        card[pos] = 0
        self.assertEqual(list(files(BytesIO(card), 1, True, optional=True)), [])
        with self.assertRaises(ValueError):
            list(files(BytesIO(card), 1, True))

    def test_fragmented_clip_exact_size(self):
        path, data = movie_from_card(BytesIO(virtual_card()))
        self.assertEqual(path, 'DCIM/100_FUJI/DSCF0001.MOV')
        self.assertEqual(data, b'A' * 512 + b'last')

    def test_damaged_card_is_not_salvaged(self):
        for offset, value in [(454, 0xffffffff), (1044, 5), (1044, 0xfffffff),
                              (1044, 200), (2588, 0), (2588, 1 << 30), (2588, 256)]:
            with self.subTest(offset=offset, value=value):
                data = virtual_card()
                struct.pack_into('<I', data, offset, value)
                with self.assertRaises(ValueError):
                    movie_from_card(BytesIO(data))

    def test_distinct_start_and_stop(self):
        probe, _ = run.timeline('movie-probe', '')
        for film in (False, True):
            actions, ms = record.recording_actions(5, film)
            if not film:
                self.assertEqual(actions[:-4], probe)
            self.assertEqual(sorted(actions, key=lambda x: x['at_ms']), actions)
            presses = [a['at_ms'] for a in actions
                       if a.get('gpio') == dict(port=0, pin=1, high=False)]
            self.assertEqual(len(presses), 2)
            self.assertEqual(presses[1] - presses[0], 5000)
            self.assertGreater(ms - presses[1], 4000)
        for seconds in [1, 13]:
            with self.assertRaises(ValueError):
                record.recording_actions(seconds, False)

    def test_stress_delay_keeps_interval_and_menu_timing(self):
        original, end = record.recording_actions(3, False)
        delayed, later = record.recording_actions(3, False, 2000)
        self.assertEqual(later - end, 2000)
        for action in original[-8:]:
            action['at_ms'] += 2000
        self.assertEqual(original, delayed)

    def test_recording_cannot_leak_into_probe_or_photos(self):
        with patch.dict(os.environ, GFX50S2_RECORD='1', GFX50S2_STRESS_HZ='120',
                        GFX50S2_STRESS_SENSOR='1'):
            for scene in run.SCENES:
                self.assertNotIn('GFX50S2_RECORD', run.session_env(scene))
                self.assertNotIn('GFX50S2_STRESS_HZ', run.session_env(scene))
                self.assertNotIn('GFX50S2_STRESS_SENSOR', run.session_env(scene))

    def test_first_frame_has_real_colour_bars(self):
        frame = bytearray(32 * 18 * 3)
        for x, ch in [(13, 1), (21, 0), (25, 2)]:
            frame[96 + 3 * x + ch] = 220
        record.check_bars(frame * 2, 2)
        green = bytes([0, 136, 0]) * 32 * 18
        with self.assertRaisesRegex(ValueError, 'frame 1'):
            record.check_bars(green + frame, 2)
        with self.assertRaisesRegex(ValueError, 'frame 2'):
            record.check_bars(frame + green, 2)

    def test_queue_arrival_is_independent_of_requested_rate(self):
        vpu = dict(frames_seen=2, encoded=2, movie_input=[1920, 1080, 0x121, 8192],
                   history=[(10, 0, 1001), (54010, 2, 0x480bb9), (954010, 2, 0x480bb9)])
        with self.assertRaises(ValueError):
            record.queue_report(vpu)
        self.assertEqual(record.stress_report(vpu, 120)['status'], 'no_stop')
        vpu['movie_stop_tick'] = 2000000
        self.assertEqual(record.queue_report(vpu)['go_to_first_ms'], 1)
        self.assertEqual(record.stress_report(vpu, 120)['measured_queue_hz'], 60)
        self.assertEqual(record.stress_report(vpu, 120)['sensor_period_ticks'], 1801800)
        self.assertEqual(record.stress_report(vpu, 120, True)['sensor_period_ticks'], 450000)
        self.assertEqual(record.stress_report(vpu, 60, True)['sensor_period_ticks'], 900000)
        vpu['encoded'] = 1
        with self.assertRaises(ValueError):
            record.queue_report(vpu)

    def test_no_frames_is_a_measurement_only_in_stress_mode(self):
        missing = record.stress_report({}, 60, True)
        self.assertEqual(missing['status'], 'no_go')
        self.assertIsNone(missing['measured_queue_hz'])
        vpu = dict(history=[(10, 0, 1001)])
        self.assertEqual(record.stress_report(vpu, 60, True)['status'], 'no_frames')
        with self.assertRaises(ValueError):
            record.queue_report(vpu)


if __name__ == '__main__':
    unittest.main()
