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
    flags = []
    dimensions = (2656, 1494)

    @classmethod
    def setUpClass(cls):
        cls._temp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._temp.cleanup)
        cls.exe = Path(cls._temp.name) / 'video-test'
        subprocess.run(['clang', '-O3', '-Wall', '-Werror', '-std=c11',
                        *cls.flags, str(VIDEO / 'test_vectors.c'), '-o', cls.exe], check=True)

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
        self.assertEqual(len(raw), self.dimensions[0]*self.dimensions[1]*4)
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


class SingleSliceTest(CameraCodecTest):
    flags = ['-DXLAB_VIDEO_SINGLE']

    def test_player_can_take_one_slice_and_detect_the_mode(self):
        for mode, pattern, label in ((0, 'flat', 'EX'), (2, 'tiles', 'DC'), (0, 'random', 'DC')):
            for rate, side in ((80, '160'), (120, '256'), (160, '320')):
                for seq in (2, 3):
                    with self.subTest(mode=mode, rate=rate, seq=seq):
                        raw = subprocess.check_output([self.exe, str(rate), str(mode),
                                                       str(seq), pattern])
                        units = raw.split(b'\0\0\0\1')[1:]
                        self.assertEqual([part[0] & 31 for part in units], [7, 8, 5])
                        data = len(units[2]).to_bytes(4, 'big') + units[2]
                        fhd = self.dimensions[0] == 1920
                        self.assertEqual(checker.packet_type(data, seq, fhd),
                                         label + side if label == 'DC' else label)
                        with self.assertRaises(ValueError):
                            checker.packet_type(data, seq+1, fhd)


class FullHDCodecTest(SingleSliceTest):
    flags = ['-DXLAB_VIDEO_FHD', '-DXLAB_VIDEO_SINGLE']
    dimensions = (1920, 1080)
