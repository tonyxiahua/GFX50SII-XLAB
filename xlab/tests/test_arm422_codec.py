"""Run the actual freestanding entry, codec and output ABI on a standalone ARM core."""
import hashlib
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import movie_arm422 as guest

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, arm_const as reg
except ImportError:
    Uc = None


@unittest.skipUnless(Uc and shutil.which('clang') and shutil.which('ffmpeg'),
                     'needs Unicorn, Clang and FFmpeg')
class GuestCodec(unittest.TestCase):
    SRC, VA, DESC, END = 0x75823000, 0x50000000, 0x400000, 0x408000

    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as d:
            cls.code = guest.build(Path(d))

    def setUp(self):
        self.cpu = c = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        c.mem_map(guest.CODE, 65536)
        c.mem_map(self.DESC, 65536)
        c.mem_map(self.SRC, guest.SLOT + guest.PACKET)
        c.mem_write(guest.CODE, self.code)
        c.reg_write(reg.UC_ARM_REG_C1_C0_2, 0xf00000)
        c.reg_write(reg.UC_ARM_REG_FPEXC, 1 << 30)

    def submit(self, source=SRC, pitch=guest.PITCH, fmt=guest.FRAME):
        c = self.cpu
        c.mem_write(self.DESC + 0x18, struct.pack('<I', fmt))
        c.mem_write(self.DESC + 0x34, struct.pack('<I', pitch))
        c.reg_write(reg.UC_ARM_REG_LR, self.END)
        c.reg_write(reg.UC_ARM_REG_SP, self.DESC + 65536)
        c.reg_write(reg.UC_ARM_REG_R1, self.DESC)
        c.reg_write(reg.UC_ARM_REG_R2, source)
        c.reg_write(reg.UC_ARM_REG_R3, (self.VA - source) & 0xffffffff)
        c.emu_start(guest.CODE, self.END, count=50000000)
        self.assertEqual(c.reg_read(reg.UC_ARM_REG_PC), self.END)
        self.assertEqual(c.reg_read(reg.UC_ARM_REG_SP), self.DESC + 65536)
        return struct.unpack('<III', c.mem_read(self.DESC + 0x1c, 12))

    @staticmethod
    def row(j):
        # Deliberately unlike the in-camera chart. Exercise all-zero PCM
        # escapes, low bits, odd-row extremes and the final four pixels.
        y, cb, cr = [], [], []
        words = []
        for x in range(0, guest.WIDTH + 2, 2):
            i = x // 2
            if j == 0:
                pair, u, v = (0, 0), 0, 0
            elif 48 <= x < 112 or x >= 2640:
                pair = ((x*9 + j) % 1024, (x + j*3) % 1024)
                u, v = (i + j*211) % 1024, (1023 - j*37 - i) % 1024
            elif x < 640:
                pair, u, v = (444, 444), 3 + (j & 1), 1023 - (j & 1)
            else:
                pair, u, v = (x % 1024, (x+1) % 1024), 513, 255
            y.extend(pair)
            cb.append(u)
            cr.append(v)
            words.extend([u, pair[0], v, pair[1]])
        packed = [a | (b << 10) | (c << 20) for a, b, c in zip(words[::3], words[1::3], words[2::3])]
        def le(data):
            return struct.pack(f'<{len(data)}H', *data)
        return (struct.pack(f'<{len(packed)}I', *packed).ljust(guest.PITCH, b'\xa7'),
                le(y[:-2]), le(cb[:-1]), le(cr[:-1]))

    def test_exact_visible_pixels_and_reused_slot_sequence(self):
        rows = [self.row(j) for j in range(9)]
        indices = [0]*32 + [1]*1010 + [1, 2]*24 + [3]*398 + [4, 5, 6, 7, 8, 0]
        self.assertEqual(len(indices), guest.HEIGHT)
        self.cpu.mem_write(self.SRC, b''.join(rows[i][0] for i in indices))
        ref = hashlib.sha256()
        for plane in (1, 2, 3):
            for i in indices:
                ref.update(rows[i][plane])
        for seq in range(2):
            self.assertEqual(self.submit(), (self.VA, 0, self.VA + guest.SLOT))
            meta = struct.unpack('<8I', self.cpu.mem_read(self.SRC + guest.SLOT, 32))
            self.assertEqual(meta[:2], (0x32323447, seq))
            self.assertEqual(sum(meta[5:]), 166*94)
            self.assertTrue(all(meta[5:]))
            total = sum(meta[2:5])
            self.assertLessEqual(total + 32, guest.PACKET)
            annex = bytes(self.cpu.mem_read(self.SRC + guest.SLOT + 32, total))
            decoded = subprocess.check_output([
                'ffmpeg', '-v', 'error', '-xerror', '-f', 'h264', '-i', 'pipe:0',
                '-pix_fmt', '+yuv422p10le', '-c:v', 'rawvideo', '-f', 'rawvideo', '-'],
                input=annex)
            self.assertEqual(hashlib.sha256(decoded).digest(), ref.digest())

    def test_wrong_pointer_pitch_and_legacy_frame_cannot_reuse_a_packet(self):
        for opts in (dict(source=self.SRC + 16), dict(source=self.SRC + 8*0xb50000),
                     dict(pitch=11264), dict(fmt=0x121)):
            self.cpu.mem_write(self.DESC+0x1c, struct.pack('<III', self.VA, 0, self.VA + guest.SLOT))
            self.assertEqual(self.submit(**opts), (0, 0, 0))
            self.assertEqual(self.cpu.mem_read(guest.SEQ, 4), bytes(4))

    def test_incompressible_frame_fails_without_overflow(self):
        # Distinct rows force more PCM blocks than fit in the bounded lane.
        self.cpu.mem_write(self.SRC, hashlib.shake_128(b'noise').digest(guest.PITCH * 256))
        self.assertEqual(self.submit(), (0, 0, 0))
        self.assertEqual(self.cpu.mem_read(self.SRC + guest.SLOT, 4), bytes(4))


if __name__ == '__main__':
    unittest.main()
