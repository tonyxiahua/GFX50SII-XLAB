"""Exercise the camera encoder without a camera, firmware blobs or card."""
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

VIDEO = Path(__file__).resolve().parents[1] / 'video'
sys.path.insert(0, str(VIDEO.parents[1] / 'tools'))
import check_r23_video as checker


@unittest.skipUnless(shutil.which('clang') and shutil.which('ffmpeg'), 'requires clang & ffmpeg')
class CameraCodecTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._temp.cleanup)
        cls.exe = Path(cls._temp.name) / 'video-test'
        subprocess.run(['clang', '-O3', '-Wall', '-Werror', '-std=c11',
                        str(VIDEO / 'test_vectors.c'), '-o', cls.exe], check=True)

    def test_escaping(self):
        subprocess.run([self.exe, 'codes'], check=True)

    def test_invalid_and_strict_do_not_fall_back(self):
        for rate, mode in ((0, 0), (80, 1), (160, 1), (120, 3)):
            result = subprocess.check_output([self.exe, str(rate), str(mode), '0', 'random'])
            self.assertEqual(result, b'')

    def roundtrip(self, rate, mode, sequence, pattern, area):
        args = [self.exe, str(rate), str(mode), str(sequence), pattern]
        data = subprocess.check_output(args)
        self.assertGreater(len(data), 1024)
        self.assertLessEqual(len(data)+32, rate*1_000_000*1001//240000)
        raw = subprocess.check_output([
            'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
            '-f', 'h264', '-i', 'pipe:0', '-pix_fmt', '+yuv422p10le',
            '-c:v', 'rawvideo', '-threads', '1', '-f', 'rawvideo', '-'], input=data)
        self.assertEqual(len(raw), 2656*1494*4)
        subprocess.run([*args, area], input=raw, check=True)

    def test_adversarial_input_fits_and_preserves_center(self):
        for rate in (80, 120, 160):
            for seq in (0, 1):
                with self.subTest(rate=rate, seq=seq):
                    self.roundtrip(rate, 0, seq, 'random', 'center')

    def test_dc_all_planes_and_escaped_pcm(self):
        for pattern in ('tiles', 'zeros'):
            self.roundtrip(80, 2, 1, pattern, 'all')
        self.roundtrip(120, 2, 0, 'ramps', 'center')

    def test_real_decoder_signal_probe(self):
        # Exercise the read-only Mac inspection on a center that actually
        # contains texture. The simulated colour bars are flat at the center.
        for kind in ('flat', 'random'):
            dest = Path(self._temp.name)/(kind + '.MOV')
            raw = subprocess.check_output([self.exe, '80', '2', '0', kind])
            subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-f', 'h264',
                            '-i', 'pipe:0', '-c:v', 'copy', dest], input=raw, check=True)
            result = checker.measure_center(dest, 1)
            for bins in result['low_bits'].values():
                self.assertEqual(sum(n > 0 for n in bins), 1 if kind == 'flat' else 4)
            self.assertEqual(list(result['changed_pairs'].values()), [0, 0] if kind == 'flat' else [80, 80])

    def test_exact_auto_and_strict(self):
        for mode in (0, 1):
            self.roundtrip(80, mode, 0, 'flat', 'all')
