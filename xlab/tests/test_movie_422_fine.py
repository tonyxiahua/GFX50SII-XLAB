"""A separate, explicitly requested high-rate experiment with tighter sample limits."""
import json
from pathlib import Path
import sys
import shlex
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import movie_checks
import verify_422


class Fine422(unittest.TestCase):
    def test_only_short_color_charts_can_opt_into_the_fine_budget(self):
        for n, fps in [(384, '60'), (264, '120'), (180, '240'), (180, '250')]:
            for size in ('3840x2160', '4032x2268', '4032x3024'):
                count = int(fps) * 6
                movie_checks.validate_grain(n, size, fps, count, True, '422', fine=True)
                with self.assertRaises(ValueError):
                    movie_checks.validate_grain(n, size, fps, count+1, True, '422', fine=True)
                with self.assertRaises(ValueError):
                    movie_checks.validate_grain(n, size, fps, count, True, '420', fine=True)
        for side in [0, 512, 768, 848]:
            with self.assertRaises(ValueError):
                movie_checks.validate_grain(side, '3840x2160', '60', 120, True, '422', fine=True)

    def test_high_rate_requires_stricter_decoded_precision(self):
        good = dict(worst=[1, 1, 1], peak_plane_mae=0.04)
        movie_checks.check_grain_budget(240000000, False, good)
        movie_checks.check_grain_budget(320000000, True, good)
        for bps, fine, sample in [(240000001, False, good), (320000001, True, good),
                                  (300000000, True, None),
                                  (300000000, True, dict(good, worst=[1,1,3])),
                                  (300000000, True, dict(good, peak_plane_mae=0.101))]:
            with self.assertRaises(ValueError):
                movie_checks.check_grain_budget(bps, fine, sample)

    def test_measured_fine_control_keeps_the_same_input(self):
        proof = json.loads((verify_422.HERE / 'examples/movie-422.json').read_bytes())
        controls = proof['validation']['fine_control']
        metadata = proof['sessions']
        self.assertTrue({'fine120','fine250'} <= controls.keys())
        self.assertIn('precision', proof['validation']['negative_controls']['color120_as_fine'])
        self.assertIn('240 Mbps', proof['validation']['negative_controls']['fine120_as_regular'])
        self.assertEqual(set(controls), {k for k, s in metadata.items() if s.get('fine_422')})
        for key, original in controls.items():
            s, b = metadata[key], metadata[original]
            for field in ['size', 'requested_fps', 'seconds', 'source', 'grain_side', 'buffers']:
                self.assertEqual(s[field], b[field])
            self.assertEqual((s['requested_qp'], b['requested_qp']), (3, 14))
            a, ctrl = (proof['recordings'][k] for k in (key, original))
            self.assertEqual(a['dma_ids'], ctrl['dma_ids'])
            self.assertGreater(a['video_bps'], ctrl['video_bps'])
            self.assertLess(a['max_grain_mae'], ctrl['max_grain_mae'])
            movie_checks.check_grain_budget(a['peak_one_second_bps'], True, a['color_grain'])

    def test_all_published_files_have_consistent_replay_parameters(self):
        proof = json.loads((verify_422.HERE / 'examples/movie-422.json').read_bytes())
        for key, session in proof['sessions'].items():
            argv = shlex.split(verify_422.record_command(key, session))
            self.assertEqual(argv[argv.index('--chroma')+1], '422')
            self.assertEqual('--fine-422' in argv, session.get('fine_422', False))
            self.assertEqual('--packed-422' in argv, 'packed_readback' in session)
            self.assertEqual('--takes' in argv, len(session['files']) == 2)
            self.assertEqual('--film-800t' in argv, session['source'] == 'R23 8T')
            self.assertEqual('--r23' in argv, session['source'].startswith('R23 '))
            self.assertEqual(argv[-1], 'runs/replay-'+key)
            for name in session['files']:
                clip = proof['recordings'][name]
                names, spec = verify_422.identify(proof, clip['sha256'])
                self.assertIn(name, names)
                self.assertEqual(spec['count'], clip['frames'])
                self.assertEqual(spec['label'], clip['first_tmcd'])
                self.assertEqual(spec['fine'], session.get('fine_422', False))
                self.assertEqual(spec['payload'], clip['video_payload_sha256'])

    def test_explicit_profile_in_a_replay_command(self):
        proof = json.loads((verify_422.HERE / 'examples/movie-422.json').read_bytes())
        regular = proof['sessions']['color250']
        cmd = verify_422.record_command('abc', regular)
        self.assertNotIn('--fine-422', cmd)
        self.assertNotIn('--packed-422', cmd)
        requested = dict(regular, fine_422=True, packed_readback=dict(rows=2268000))
        cmd = verify_422.record_command('xyz', requested)
        self.assertIn('--fine-422', cmd)
        self.assertIn('--packed-422', cmd)


if __name__ == '__main__':
    unittest.main()
