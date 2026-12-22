"""Exercise the actual 10-bit worker across a whole synthetic picture.

Two isolated codec fixtures, never added to the guest MOV frame counts.
"""
from array import array
from collections import Counter
import json
from operator import sub
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import movie_422
from images import need


def tile_row(width, band):
    """Sixteen columns at a time. Keep the reference planes separate from the packing."""
    packed = bytearray()
    odd = bytearray()
    reference = [array('H') for _ in range(6)]
    for column in range(width // 16):
        y = 64 + (column * 29 + band * 97) % 876
        cb = 192 + (column * 7 + band * 11) % 128
        cr = 704 + (column * 17 + band * 23) % 128
        lower_cb, lower_cr = 1023 - cb, 1023 - cr
        # One Y0L2 word contains four luma samples and only the upper chroma pair.
        word = y | (cb << 10) | (y << 20) | (y << 32) | (cr << 42) | (y << 52)
        packed += struct.pack('<Q', word) * 8
        odd += struct.pack('<HH', lower_cb, lower_cr) * 8
        for i, value in enumerate((y, y, cb, lower_cb, cr, lower_cr)):
            reference[i].extend([value] * (16 if i < 2 else 8))
    # Fill inactive bytes so a stride error cannot accidentally read neutral padding.
    pitch = (width + 255) // 256 * 1024
    return packed.ljust(pitch, b'\xff'), odd, reference


def decode(encoder, rows, width, height):
    frame = b''.join(rows[(y//8) % 16][plane] for plane in range(2) for y in range(height//2))
    result = subprocess.run([encoder, str(width), str(height), '250', '1', '62'],
                            input=frame, capture_output=True, check=True)
    need(b'I422-10 encoded 1\n' in result.stderr, 'Expected one encoded picture')
    body, nals = result.stdout, []
    for kind in (7, 8, 5):
        length, = struct.unpack_from('<I', body)
        unit, body = body[4:4+length], body[4+length:]
        need(len(unit) == length and length >= 5 and unit[4] & 31 == kind,
             'Invalid SPS, PPS or IDR')
        nals.append(unit)
    need(not body, 'Trailing encoder bytes')
    # Keep the source format. An explicit output pixel format would allow conversion.
    stream = b''.join(nals)
    meta = json.loads(subprocess.check_output([
        'ffprobe', '-v', 'error', '-f', 'h264', '-show_streams', '-of', 'json', '-'],
        input=stream))['streams'][0]
    need((meta['width'], meta['height'], meta['level'], meta['pix_fmt'], meta['profile']) ==
         (width, height, 62, 'yuv422p10le', 'High 4:2:2 Intra'), 'Unexpected coded format')
    raw = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-f', 'h264', '-i', '-',
        '-f', 'rawvideo', '-'], input=stream)
    need(len(raw) == width * height * 4, 'Expected one I422 10-bit frame')
    return memoryview(raw).cast('H')


def compare(samples, rows, width, height):
    """Measure every active component, including the last line and right edge."""
    offset, stats = 0, {}
    for plane, (channel, n) in enumerate([('Y', width), ('Cb', width//2), ('Cr', width//2)]):
        deltas = Counter()
        for y in range(height):
            expected = rows[(y//16) % 16][2][2*plane + y%2]
            deltas.update(map(sub, samples[offset:offset+n], expected))
            offset += n
        count = sum(deltas.values())
        need(count == n * height, 'Wrong plane length')
        stats[channel] = dict(samples=count, exact=deltas[0], worst=max(map(abs, deltas)),
                              abs_error=sum(abs(k)*v for k, v in deltas.items()))
    need(offset == len(samples), 'Unconsumed decoded samples')
    return stats


def available():
    return (all(shutil.which(t) for t in ('cc', 'pkg-config', 'ffmpeg', 'ffprobe'))
            and subprocess.call(['pkg-config', '--exists', 'x264']) == 0)


@unittest.skipUnless(available(), 'Requires x264, FFmpeg, pkg-config and cc')
class FullPictureTests(unittest.TestCase):
    def test_whole_field_including_padding_and_last_incomplete_block(self):
        with TemporaryDirectory() as tmp:
            exe = movie_422.compile_encoder(Path(tmp))
            width = 4032
            rows = [tile_row(width, i) for i in range(16)]
            for height in (2268, 3024):
                with self.subTest(height=height):
                    result = compare(decode(exe, rows, width, height), rows, width, height)
                    for channel, measurement in result.items():
                        n = width * height // (1 if channel == 'Y' else 2)
                        self.assertEqual(measurement['samples'], n)
                        self.assertLessEqual(measurement['worst'], 2)
                        self.assertLessEqual(measurement['abs_error'] / n, 0.1)
                    if __name__ == '__main__':
                        print(f'{width}x{height}', json.dumps(result))

    def test_one_changed_chroma_sample_at_the_last_column_is_counted(self):
        rows = [tile_row(16, 0)]
        reference = rows[0][2]
        samples = array('H')
        for values in reference:
            samples.extend(values)
        samples[-1] += 7
        result = compare(samples, rows, 16, 2)
        self.assertEqual(result['Cr'], dict(samples=16, exact=15, worst=7, abs_error=7))
        self.assertEqual(result['Cb']['abs_error'], 0)


if __name__ == '__main__':
    unittest.main()
