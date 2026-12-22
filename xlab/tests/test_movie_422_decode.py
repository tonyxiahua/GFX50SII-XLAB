"""Require independent decoders to agree on every measured component."""
import hashlib
from io import BytesIO
import json
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import verify_422


class CrossDecode(unittest.TestCase):
    def test_missing_duplicate_or_changed_digests_fail_even_with_correct_metadata(self):
        tile = hashlib.sha256(b'rows').hexdigest()
        grain = hashlib.sha256(b'color').hexdigest()
        msg = f'v210 planar SHA-256 {tile} {grain}\n'
        probes = {'tile': tile, 'grain': grain}
        verify_422.compare_samples(msg, probes)
        verify_422.compare_samples(msg.replace(grain, '-'), {'tile': tile})
        for bad in ['', 'AVFoundation OK', msg * 2, msg[:-2], msg.replace(grain, '-'),
                    msg.replace(tile, grain), msg.replace(grain, tile), 'extra '+msg, msg + 'v210 planar SHA-256 broken\n']:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                verify_422.compare_samples(bad, probes)
        with self.assertRaises(ValueError):
            verify_422.compare_samples(msg, {'tile': tile})

    def test_one_changed_low_bit_in_last_cr_is_detected(self):
        raw = bytearray(180 * 180 * 4)
        raw[-2] = 96
        tile = hashlib.sha256(b'rows').hexdigest()
        ffmpeg = {'tile': tile, 'grain': hashlib.sha256(raw).hexdigest()}
        raw[-2] ^= 1
        with self.assertRaisesRegex(ValueError, 'disagree'):
            verify_422.compare_samples(f'v210 planar SHA-256 {tile} {hashlib.sha256(raw).hexdigest()}',
                                       ffmpeg)

    def test_recorded_samples_must_also_match_the_original_run(self):
        tile = hashlib.sha256(b'tile').hexdigest()
        probes = {'tile': tile}
        msg = f'v210 planar SHA-256 {tile} -'
        verify_422.compare_samples(msg, probes, probes.copy())
        with self.assertRaisesRegex(ValueError, 'recorded'):
            verify_422.compare_samples(msg, probes, {'tile': '0' * 64})

    def test_full_frame_input_must_have_exact_byte_length(self):
        pixels = bytes(range(256)) * 4105
        reference = hashlib.sha256(pixels).hexdigest()
        self.assertEqual(verify_422.stream_digest(BytesIO(pixels), len(pixels)), reference)
        for bad in [pixels[:-2], pixels + b'00', b'']:
            with self.assertRaisesRegex(ValueError, 'length'):
                verify_422.stream_digest(BytesIO(bad), len(pixels))

    def test_full_frame_detects_an_error_outside_the_probes(self):
        raw = bytearray(2048 * 1080 * 4)
        digest = hashlib.sha256(raw).hexdigest()
        output = f'v210 full SHA-256 {digest}\n'
        verify_422.compare_full_frames(output, digest, digest)
        raw[-2] ^= 1
        different = hashlib.sha256(raw).hexdigest()
        for native, ffmpeg, previous in ((output, different, None), ('', digest, None),
                                         (output + output, digest, None), (output, digest, different)):
            with self.assertRaisesRegex(ValueError, 'full-frame'):
                verify_422.compare_full_frames(native, ffmpeg, previous)

    def test_published_probe_scope_and_counts(self):
        proof = json.loads((verify_422.HERE / 'examples/movie-422.json').read_bytes())
        result = proof['validation']['dual_decode']
        clips = proof['recordings']
        marker_samples = grain_samples = 0
        distinct = {}
        for name, clip in clips.items():
            with self.subTest(name=name):
                probes = clip['probe_sha256']
                _, job = verify_422.identify(proof, clip['sha256'])
                self.assertEqual(job['recorded'], probes)
                self.assertEqual(set(probes), {'tile', 'grain'} if 'color_grain' in clip else {'tile'})
                self.assertEqual(distinct.setdefault(clip['sha256'], probes), probes)
                for digest in probes.values():
                    self.assertRegex(digest, r'^[a-f0-9]{64}$')
                marker_samples += clip['frames'] * 96 * 4 * 2
                grain_samples += clip.get('color_grain', {}).get('components', 0)
        self.assertEqual(result['takes'], len(clips))
        self.assertEqual(result['unique_mov'], len(distinct))
        self.assertEqual(result['marker_components'], marker_samples)
        self.assertEqual(result['grain_components'], grain_samples)
        self.assertEqual(result['color_takes'], sum('color_grain' in clip for clip in clips.values()))
        self.assertGreater(grain_samples, 0)


if __name__ == '__main__':
    unittest.main()
