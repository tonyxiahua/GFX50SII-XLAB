"""Guest sends little-endian NAL sizes. Check both display planes against a real decoder."""
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
FF = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror']


@unittest.skipUnless(all(shutil.which(t) for t in ('ffmpeg', 'pkg-config', 'cc')) and
                     not subprocess.call(['pkg-config', '--exists', 'libavcodec', 'libavutil']),
                     'needs libavcodec, libavutil and a C compiler')
class PlaybackScreen(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.tool = Path(cls._tmp.name) / 'screen'
        flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'libavcodec',
                                         'libavutil'], text=True)
        subprocess.run(['cc', '-O2', '-std=c11', '-Wall', '-Werror', ROOT/'mac-emulator/screen_decode.c',
                        '-o', cls.tool, *shlex.split(flags)], check=True)

    def test_unsupported_size_and_incomplete_frame(self):
        for data in (b'\x11', struct.pack('<I', 1 << 24), struct.pack('<II', 5, 80)+b'\x65'):
            result = subprocess.run([self.tool], input=data, capture_output=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertFalse(result.stdout)

    def test_y0l2_pixels_came_from_the_packet(self):
        for fmt, width, height, stride in (('yuv420p', 1920, 1080, 7680),
                                          ('yuv422p10le', 1920, 1080, 7680),
                                          ('yuv422p10le', 2656, 1494, 10752),
                                          ('yuv422p10le', 3840, 2160, 15360)):
            with self.subTest(fmt=fmt, width=width):
                raw = subprocess.check_output([*FF, '-f', 'lavfi', '-i', f'testsrc2=s={width}x{height}',
                                               '-frames:v', '1', '-c:v', 'libx264', '-pix_fmt', fmt,
                                               '-g', '1', '-threads', '2', '-f', 'h264', '-'])
                parts = re.split(b'\x00\x00\x00?\x01', raw)
                packet = b''.join(struct.pack('<I', len(n)) + n for n in parts if n)
                header = struct.pack('<4I', len(packet), width, height, stride)
                actual = subprocess.check_output([self.tool], input=header+packet)
                self.assertEqual(len(actual), stride*height//2)
                for w, h, pitch in ((width, height, stride-4), (1920, 1081, 7680),
                                    (2656, 1494, 10752) if width == 1920 else (1920, 1080, 7680)):
                    bad = struct.pack('<4I', len(packet), w, h, pitch) + packet
                    result = subprocess.run([self.tool], input=bad, capture_output=True)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertFalse(result.stdout)
                reference = subprocess.check_output([*FF, '-f', 'h264', '-i', '-', '-pix_fmt', '+'+fmt,
                                                      '-threads', '1', '-f', 'rawvideo', '-'], input=raw)
                plane = width*height
                eight = fmt == 'yuv420p'

                def value(pos):
                    if eight:
                        return reference[pos] * 4
                    return struct.unpack_from('<H', reference, 2*pos)[0]

                for y in (0, 18, 540, height-2):
                    start = y//2*stride
                    self.assertEqual(actual[start+4*width:start+stride], bytes(stride-4*width))
                    for x in (0, 16, 224, 404, 1184, width-2):
                        k = y*width + x
                        uv = plane + (y//2 if eight else y)*width//2 + x//2
                        expected = [value(j) for j in (k, k+1, k+width, k+width+1, uv,
                                                      uv+plane//(4 if eight else 2))]
                        word = struct.unpack_from('<Q', actual, start + x*4)[0]
                        self.assertEqual([(word>>i) & 1023 for i in (0, 20, 32, 52, 10, 42)], expected)
