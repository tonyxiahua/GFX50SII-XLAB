"""The diagnostic tile must cover every visible Y/Cb/Cr site and never its padding."""
from pathlib import Path
import json
import sys
import unittest
from unittest.mock import patch, Mock

EMU = Path(__file__).resolve().parents[2] / 'mac-emulator'
sys.path.insert(0, str(EMU))
import movie_arm422 as arm
import verify_422 as verify


class Sweep(unittest.TestCase):
    def test_reject_inflated_report_even_when_full_frame_digest_matches(self):
        recorded = dict(exact_idr_frames=150, exact_samples=150*2656*1494*2,
                        full_frame_sha256='a'*64, sweep_frames=150, sweep_full_picture=True,
                        sweep_checked_sites=2656*1494)
        actual = dict(recorded, sweep_full_picture=False, sweep_checked_sites=arm.coverage(658, 150))
        with patch.object(verify, 'inspect_clip', return_value=dict(arm422=actual)):
            with self.assertRaisesRegex(ValueError, 'ARM.*report'):
                verify.verify(Mock(), Path('file.MOV'), arm.SIZE, '29.97', 150, 0, 0, 'b'*64,
                              arm=True, arm_units=[{}]*150, arm_record=recorded,
                              full_reference='a'*64, sweep=True)

    def test_published_arm_sessions_bind_both_encodings_and_all_frame_counts(self):
        proof = json.loads((EMU/'examples/movie-arm422.json').read_bytes())
        merged = verify.examples()
        pin = json.loads((EMU/'pin.json').read_bytes())
        seen = []
        for name, s in proof['sessions'].items():
            self.assertTrue(s['arm422'])
            sweep = s.get('arm_sweep', False)
            grain = s.get('arm_grain', 0)
            allowed = [pin['patch_sha256']]
            if not grain:
                allowed.append(pin['sweep_patch_sha256'])
                if not sweep:
                    allowed.append(pin['arm_patch_sha256'])
            self.assertIn(s['build'], allowed)
            self.assertEqual((s['size'], s['requested_fps'], s['instructions_per_tick']),
                             (arm.SIZE, '29.97', arm.BUDGET))
            self.assertEqual(s['arm']['frames'], len(s['files'])*s['seconds']*30)
            command = verify.record_command(name, s)
            self.assertIn('--arm-422', command)
            self.assertEqual('--arm-sweep' in command, sweep)
            self.assertEqual('--arm-grain' in command, bool(grain))
            for i, key in enumerate(s['files']):
                seen.append(key)
                r = proof['recordings'][key]
                a = r['arm']
                names, job = verify.identify(merged, r['sha256'])
                self.assertIn(key, names)
                self.assertTrue(job['arm'])
                self.assertEqual(job['full_reference'], a['full_frame_sha256'])
                n = s['seconds']*30
                self.assertEqual((r['frames'], r['first_tmcd'], r['pcm_each'], r['max_chroma_error']),
                                 (n, i*n, s['seconds']*48048, 0))
                self.assertEqual((a['exact_source_frames'], a['exact_idr_frames'], a['exact_samples']),
                                 (n, n, n*2656*1494*2))
                self.assertEqual(sum(a[k+'_macroblocks'] for k in ('pcm', 'vertical', 'horizontal')),
                                 n*166*94)
                self.assertEqual(r['dma'][1] - r['dma'][0], n-1)
                self.assertEqual('sweep_frames' in a, sweep)
                if grain:
                    self.assertIn('--arm-grain '+str(grain), command)
                    self.assertEqual(a['grain_exact_samples'], grain*grain*n*2)
                if sweep:
                    self.assertEqual(a['sweep_frames'], n)
                    self.assertEqual(a['sweep_checked_sites'], arm.coverage(r['dma'][0], n))
                    self.assertEqual(a['sweep_full_picture'], n >= arm.SWEEP_SLOTS)
        self.assertCountEqual(seen, proof['recordings'])
        self.assertEqual(proof['total_frames'], sum(r['frames'] for r in proof['recordings'].values()))
        self.assertEqual(proof['total_samples'], proof['total_frames']*arm.WIDTH*arm.HEIGHT*2)
        samples = proof['validation']['full_frame']['samples']
        self.assertCountEqual(samples, seen)
        self.assertTrue(all(r['avfoundation_exact_seeks'] > 0 for r in samples.values()))
        self.assertEqual(proof['total_exact_seeks'], sum(r['avfoundation_exact_seeks'] for r in samples.values()))

    def test_native_grid_covers_all_pixels_even_from_a_partial_start_row(self):
        for start in (0, 658, 1791, 9843):
            self.assertEqual(arm.coverage(start, 1792), 2656*1494)
            self.assertEqual(arm.coverage(start, 1800), 2656*1494)
        self.assertEqual(arm.coverage(1791, 1), 16*6 + 96*32)
        self.assertEqual(arm.coverage(2, 1), 48*16 + 96*32)
        self.assertEqual(arm.coverage(0, 1791), 2656*1494 - 16*6)

    def test_check_all_chroma_samples_including_the_bottom_right_and_reserved_target(self):
        s = 1791
        w, h = 2656, 1494
        raw = bytearray(w*h*4)
        for y in range(1488, h):
            for plane, stride, base in ((0, w, 0), (1, w//2, 2*w*h), (2, w//2, 3*w*h)):
                scale = 2 if plane else 1
                for x in range(2640//scale, stride):
                    raw[base+2*(y*stride+x)] = 1 + (x + 2*y + plane + s) % 3
        for y in range(16, 48):
            for x in range(96, 192):
                i = 2*(y*w+x)
                raw[i:i+2] = (448 + (x-96)//24).to_bytes(2, 'little')
            for x in range(48, 96):
                for pos, value in ((2*w*h, 766 if y % 2 == 0 else 257),
                                   (3*w*h, 254 if y % 2 == 0 else 769)):
                    i = pos + y*w + 2*x
                    raw[i:i+2] = value.to_bytes(2, 'little')
        arm.check_sweep(raw, s)
        for i in (2*w*h-2, 3*w*h-2, 4*w*h-2, 16*2*w+192, 2*w*h+47*w+96, 3*w*h+17*w+96):
            raw[i] ^= 1
            with self.assertRaises(ValueError):
                arm.check_sweep(raw, s)
            raw[i] ^= 1
        with self.assertRaises(ValueError):
            arm.check_sweep(raw, s-1)


if __name__ == '__main__':
    unittest.main()
