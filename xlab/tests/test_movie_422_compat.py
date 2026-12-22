"""Playback compatibility on 10-bit streams with high-contrast detail."""
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import movie_422
import verify_422


class Presets(unittest.TestCase):
    def test_use_the_compatible_preset_for_the_four_affected_sizes(self):
        for size in ('1920x1080', '2048x1080', '2656x1494', '2688x1512'):
            self.assertEqual(movie_422.preset_for(size, None), 'superfast')
            self.assertEqual(movie_422.preset_for(size, 'ultrafast'), 'ultrafast')
        for size in ('1920x1440', '3840x2160', '4032x2268', '4032x3024'):
            self.assertEqual(movie_422.preset_for(size, None), 'ultrafast')
            with self.assertRaises(ValueError):
                movie_422.preset_for(size, 'superfast')
        with self.assertRaises(ValueError):
            movie_422.preset_for('1920x1080', 'unknown')

    def test_historical_and_current_replays_pin_their_own_preset(self):
        options = dict(source='2.12 STD', size='1920x1080', requested_fps='60',
                       seconds=5, buffers='original', delay_ms=0, grain_side=0,
                       files=['sample'])
        for preset in ('superfast', 'ultrafast'):
            options['x264_preset'] = preset
            command = verify_422.record_command('sample', options)
            self.assertIn('--x264-preset ' + preset, command)

    def test_full_frame_comparisons_use_the_same_numbered_input(self):
        proof = json.loads((verify_422.HERE / 'examples/movie-422.json').read_bytes())
        full = proof['validation']['full_frame']
        samples = full['samples']
        self.assertEqual(full['takes'], len(samples))
        self.assertEqual(full['frames'], sum(m['frames'] for m in samples.values()))
        self.assertEqual(full['components'], sum(m['components'] for m in samples.values()))
        self.assertEqual(full['host_default_matches'],
                         sum(m.get('host_default_matches', False) for m in samples.values()))
        self.assertEqual(full['host_default_differs'],
                         [k for k, m in samples.items() if m.get('host_default_matches') is False])
        for name, sample in samples.items():
            with self.subTest(name=name):
                clip = proof['recordings'][name]
                width, height = map(int, proof['sessions'][name]['size'].split('x'))
                self.assertEqual(clip['frames'], sample['frames'])
                self.assertEqual(2*width*height*clip['frames'], sample['components'])
                _, job = verify_422.identify(proof, clip['sha256'])
                self.assertEqual(job['full_reference'], sample['sha256'])
                self.assertRegex(sample['sha256'], r'^[a-f0-9]{64}$')
                if 'host_default_sha256' in sample:
                    self.assertEqual(sample['host_default_matches'],
                                     sample['host_default_sha256'] == sample['sha256'])
        pairs = full['same_input_different_preset']
        self.assertTrue({'simdStock', 'simd60', 'simd120', 'simdWindow'} <= pairs.keys())
        for new, old in pairs.items():
            a, b = (proof['sessions'][k] for k in (new, old))
            self.assertEqual((a['x264_preset'], b['x264_preset']), ('superfast', 'ultrafast'))
            for key in ('size', 'requested_fps', 'seconds', 'delay_ms', 'source', 'buffers'):
                self.assertEqual(a[key], b[key])
            self.assertEqual(proof['recordings'][new]['dma_ids'], proof['recordings'][old]['dma_ids'])
            self.assertTrue(samples[new]['host_default_matches'])
        for result in full['first_frame'].values():
            self.assertEqual(result['apple'], result['scalar'])
            self.assertEqual(result['no_neon'], result['scalar'])
            self.assertEqual(result['bitexact'], result['default'])
            self.assertEqual((result['Cb']['n'], result['Cr']['n']), (0, 0))


def shifted_digit():
    """A white six on black, offset by half a macroblock in both axes."""
    black = struct.pack('<Q', 64 | 512<<10 | 64<<20 | 64<<32 | 512<<42 | 64<<52)
    white = struct.pack('<Q', 940 | 512<<10 | 940<<20 | 940<<32 | 512<<42 | 940<<52)
    data = bytearray((black * 960).ljust(8192, b'\0') * 540)
    for row, mask in enumerate((7, 4, 7, 5, 7)):
        for col in range(3):
            if mask & (4 >> col):
                for dy in range(8):
                    i = (468 + 8*row + dy)*8192 + (1640 + 16*col)*4
                    data[i:i+64] = white * 8
    return data + struct.pack('<HH', 512, 512)*(1920*1080//4)


def codec_available():
    return (all(shutil.which(exe) for exe in ('cc', 'ffmpeg', 'pkg-config')) and
            subprocess.call(['pkg-config', '--exists', 'x264']) == 0)


@unittest.skipUnless(codec_available(), 'Needs FFmpeg and libx264 development files')
class DecodeCompatibility(unittest.TestCase):
    def test_optimized_and_reference_decodes_agree_outside_the_marker(self):
        with TemporaryDirectory() as tmp:
            exe = movie_422.compile_encoder(Path(tmp))
            cmd = [exe, '1920', '1080', '60', '1', '42', 'superfast']
            out = subprocess.run(cmd, input=shifted_digit(), capture_output=True, check=True)
            data, stream = out.stdout, bytearray()
            for kind in (7, 8, 5):
                n, = struct.unpack_from('<I', data)
                unit, data = data[4:4+n], data[4+n:]
                self.assertEqual(len(unit), n)
                self.assertEqual(unit[4] & 31, kind)
                stream += unit
            self.assertFalse(data)

        def decode(flags):
            return subprocess.check_output([
                'ffmpeg', '-v', 'error', '-xerror', '-threads', '1', *flags, '-f', 'h264',
                '-i', '-', '-pix_fmt', '+yuv422p10le', '-f', 'rawvideo', '-'], input=stream)

        regular = decode([])
        self.assertEqual(len(regular), 1920*1080*4)
        self.assertTrue(regular == decode(['-cpuflags', '0']), '10-bit decoders disagree')
        for x, y, expected in [(1648, 944, 940), (1664, 960, 64), (1680, 992, 940)]:
            code, = struct.unpack_from('<H', regular, (y*1920+x)*2)
            self.assertAlmostEqual(code, expected, delta=2)


if __name__ == '__main__':
    unittest.main()
