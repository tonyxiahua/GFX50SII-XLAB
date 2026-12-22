"""Validate both native chroma planes under moving 10-bit noise."""
import json
from pathlib import Path
import shutil
import struct
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import movie_checks
import movie_422
import run
import verify_422


class ColorLimits(unittest.TestCase):
    def test_clock_and_size_bound_the_full_color_tests(self):
        for n, fps, frames in [(384, '60', 480), (264, '120', 960),
                               (180, '240', 1920), (180, '250', 1500)]:
            for size in ('3840x2160', '4032x2268', '4032x3024'):
                movie_checks.validate_grain(n, size, fps, frames, True, '422')
                self.assertEqual(movie_422.texture_offset(n, fps, frames), 0)
                with self.assertRaises(ValueError):
                    movie_checks.validate_grain(n, size, fps, frames, True, '420')
                with self.assertRaises(ValueError):
                    movie_checks.validate_grain(n, size, fps, frames, False, '422')
                with self.assertRaises(ValueError):
                    movie_checks.validate_grain(n, size, fps, frames+int(fps), True, '422')
            with self.assertRaises(ValueError):
                movie_checks.validate_grain(n, '2560x1440', fps, frames, True, '422')
        for n, fps in [(384, '120'), (264, '250'), (180, '60'), (192, '250')]:
            with self.assertRaises(ValueError):
                movie_checks.validate_grain(n, '3840x2160', fps, 300, True, '422')

    def test_published_motion_covers_both_planes_and_odd_rows(self):
        proof = json.loads((run.HERE / 'examples/movie-422.json').read_bytes())
        colors = {k: s for k, s in proof['sessions'].items()
                  if s['grain_side'] in movie_checks.COLOR_GRAIN}
        self.assertTrue({'color60', 'color120', 'color250', 'wcolor250'} <= colors.keys())
        self.assertEqual(colors['wcolor250']['size'], '4032x2268')
        self.assertEqual(colors['color250']['size'], '4032x3024')
        for key, session in colors.items():
            side = session['grain_side']
            self.assertEqual(session['grain_kind'], '10-bit Y/Cb/Cr')
            self.assertIn(session['requested_fps'], movie_checks.COLOR_GRAIN[side])
            self.assertEqual(session['texture_qp_offset'], 0)
            pin = json.loads((run.HERE / 'pin.json').read_bytes())
            self.assertIn(session['build'], (pin['color_patch_sha256'][:10], proof['current_build']))
            for name in session['files']:
                clip = proof['recordings'][name]
                color = clip['color_grain']
                self.assertEqual(color['components'], 2 * side * side * clip['frames'])
                self.assertEqual(len(color['worst']), 3)
                self.assertEqual(len(color['mean_absolute']), 3)
                self.assertLessEqual(max(color['worst']), 8)
                self.assertLessEqual(max(color['mean_absolute']), color['peak_plane_mae'])
                self.assertLessEqual(color['peak_plane_mae'], 2)
                self.assertEqual(color['peak_plane_mae'], clip['max_grain_mae'])
                self.assertGreater(clip['video_bps'], 200000000)
                self.assertLessEqual(clip['video_bps'], clip['peak_one_second_bps'])
        fields = proof['validation']['isolated_field']
        for size, height in [('4032x2268', 2268), ('4032x3024', 3024)]:
            for plane in ('Y', 'Cb', 'Cr'):
                result = fields[size][plane]
                count = 4032 * height // (1 if plane == 'Y' else 2)
                self.assertEqual(result['samples'], count)
                self.assertLessEqual(result['worst'], 0 if plane == 'Y' else 1)
                self.assertEqual(result['exact'] + result['abs_error'], count)

    def test_marker_report_preserves_row_order_and_adjacent_steps(self):
        y = [code for code in range(448, 452) for _ in range(24)] * 4
        cb = [code for code in (257, 766, 257, 766) for _ in range(48)]
        cr = [code for code in (769, 254, 769, 254) for _ in range(48)]
        raw = struct.pack('<1536H', *y, *cb, *cr, *y, *cb[::-1], *cr[::-1])
        stats = verify_422.marker_means(raw)
        self.assertEqual(stats[0]['Y_first_row'], [448, 449, 450, 451])
        self.assertEqual(stats[0]['Cb_rows'], [257, 766, 257, 766])
        self.assertEqual(stats[1]['Cr_rows'], [254, 769, 254, 769])
        with self.assertRaises(ValueError):
            verify_422.marker_means(raw[:-2])

    def test_previous_worker_cannot_silently_ignore_color(self):
        pin = json.loads((run.HERE / 'pin.json').read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / 'fujimod-emulator').write_bytes(b'demo')
            for key in ('studio_patch_sha256', 'patch_sha256'):
                meta = dict(patch=pin[key], executable=run.sha(b'demo'), commit=pin['commit'])
                (d / 'build.json').write_text(json.dumps(meta))
                run.check_build(d, 'extended422')
                if key == 'patch_sha256':
                    run.check_build(d, 'color422')
                else:
                    with self.assertRaisesRegex(ValueError, 'color'):
                        run.check_build(d, 'color422')


def reference_frame(side, dma):
    """Generate independent planar reference pixels for a small negative control."""
    y, cb, cr = [], [], []
    for row in range(side):
        x = (((dma+1)*2654435761) ^ ((row+1)*2246822507)) & 0xffffffff
        for _ in range(side//2):
            for i in range(2):
                x = (x ^ (x << 13)) & 0xffffffff
                x ^= x >> 17
                x = (x ^ (x << 5)) & 0xffffffff
                if not i:
                    y.extend((64 + ((x & 65535)*877 >> 16), 64 + ((x >> 16)*877 >> 16)))
                else:
                    cb.append(64 + ((x & 65535)*897 >> 16))
                    cr.append(64 + ((x >> 16)*897 >> 16))
    return struct.pack('<'+str(2*side*side)+'H', *y, *cb, *cr)


@unittest.skipUnless(shutil.which('cc'), 'Requires a C compiler')
class FullColorTests(unittest.TestCase):
    def test_short_duplicated_shifted_and_one_bad_final_sample(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'grain'
            a, b = reference_frame(180, 658), reference_frame(180, 659)
            path.write_bytes(a+b)
            result = movie_checks.check_color(path, 180, 2, 658)
            self.assertEqual(result['components'], 2*180*180*2)
            self.assertEqual(result['worst'], [0, 0, 0])
            self.assertEqual(result['mean_absolute'], [0, 0, 0])
            expected = bytearray(b)
            expected[180*180*2+180:180*180*2+360] = expected[180*180*2:180*180*2+180]
            for bad in (a+a, b+a, a+b[:-2], a+b+b'X', a+expected, a+b[:-2]+b'\0\0'):
                with self.subTest(length=len(bad)), self.assertRaises(ValueError):
                    path.write_bytes(bad)
                    movie_checks.check_color(path, 180, 2, 658)


if __name__ == '__main__':
    unittest.main()
