"""UHD rows and the guarded ARM recording path. No camera files required."""
from pathlib import Path
import struct
import json
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
import zlib

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_video_card as card
sys.path.insert(0, str(card.ROOT/'xlab/video'))
import check_menu
video = card.video
reg = card.reg if card.Uc else None

FHD = (56, 59, 62, 65)
UHD = (20, 23, 26, 29)
ROWS = (0x289492c, 0x289486c, 0x28947ac, 0x28946ec)
RATES = ('29.97P', '25P', '24P', '23.98P')


class MovieMenu(card.MenuTables.MovieMenu):
    fhd = b''.join(video.words(0, 0xff000a88+i, 0x72d+i)+bytes(36) for i in range(4))
    values = b''.join(video.words(v, 0) for v in FHD+(0x7ffffffe,))

    def read(self, address, size):
        data = {
            0x1518b64: video.words(7, 0x154bd9c)+bytes(120),
            0x154bd9c: video.words(0x65, 0x407, 8, 0, 0x1519074, 0x154bc84, 0x154bcac, 0x1ba),
            0x154bc84: self.values,
            0x154bcac: self.fhd,
            0x3c8a250: video.words(0, 0x737, 0, 13, 0x1c2000b)+bytes(64),
        }.get(address, super().read(address, size))
        assert len(data) == size
        return data


class ModeList(unittest.TestCase):
    def test_all_eight_labels_must_be_visible(self):
        # Synthetic unfiltered RGBA. The old list checker stopped at row 7.
        def chunk(tag, data):
            return struct.pack('>I', len(data)) + tag + data + struct.pack('>I', zlib.crc32(tag+data))
        ihdr = chunk(b'IHDR', struct.pack('>2I5B', 1024, 768, 8, 6, 0, 0, 0))
        rows = (97, 174, 250, 326, 403, 480, 557, 634)
        plane = bytearray(4097*768)
        for i, y in enumerate(rows, 1):
            for j in range(y-5, y+5):
                start = j*4097 + 1 + 600*4
                plane[start:start+200] = bytes([255])*200
            if i in (7, 8):
                raw = (b'\x89PNG\r\n\x1a\n'+ihdr+chunk(b'IDAT', zlib.compress(plane))+chunk(b'IEND', b''))
                self.assertEqual(check_menu.option_pixels(raw), [500]*7)
                self.assertEqual(check_menu.option_pixels(raw, uhd=True), [500]*i+[0]*(8-i))

    def test_native_first_row_with_fhd_records_verbatim(self):
        app = MovieMenu()
        video.menu_records(app, uhd=True)
        buf = app.out[video.TEXT]
        def get(p, n=1):
            return struct.unpack_from(f'<{n}I', buf, p-video.TEXT)
        def text(key, lang):
            tab, = struct.unpack('<I', app.out[0x863404+4*lang])
            width, desc = get(tab+(key-0x2000)*8, 2)
            start = get(desc)[0]-video.TEXT
            self.assertGreater(width, 0x10000)
            end = next(i for i in range(start, len(buf), 2) if buf[i:i+2] == b'\0\0')
            return buf[start:end].decode('utf-16le')
        items, = struct.unpack('<I', app.out[0x1519088])
        key, ptr = get(items, 2)
        self.assertEqual(key, 7)
        style, setting, stride, zero, owner, values, labels, tag = get(ptr, 8)
        self.assertEqual((style, setting, stride, zero, owner, tag), (0x65, 0x407, 8, 0, 0x1519074, 0x1ba))
        self.assertEqual(get(values, 18), tuple(v for n in UHD+FHD+(0x7ffffffe,) for v in (n, 0)))
        self.assertEqual(video.words(*get(labels+192, 48)), app.fhd)
        for i, rate in enumerate(RATES):
            _, short, long = get(labels+i*48, 3)
            for lang in range(3):
                self.assertEqual(text(short, lang), '\uf305 '+rate)
                self.assertEqual(text(long, lang), '\uf305 2160/'+rate)
        for i, sec in enumerate((2, 5, 10)):
            foot = app.out[video.DISPLAY + 384]
            label, = struct.unpack_from('<I', foot, i*84+4)
            for lang in range(3):
                s = text(label, lang)
                for token in ('3840×2160', '10-bit', '4:2:2', str(sec)):
                    self.assertIn(token, s)
        diag, = struct.unpack_from('<I', foot, 3*84+4)
        for lang in range(3):
            self.assertIn('160×160', text(diag, lang))
        self.assertNotIn('2656'.encode('utf-16le'), buf)
        self.assertEqual(get(items+8*20, 2), (0x7ffffffe, 0))

    def test_full_detail_trial_excludes_diagnostic(self):
        off = dict(sha256='a', fhd_baseline=True, source='unverified')
        video = dict(sha256='b', uhd_422=True, fps='30000/1001', frames=60, source='unverified',
                     slices={'EX': 60}, peak_video_bytes=300000)
        self.assertTrue(card.inspect.first_trial([off, video], uhd=True)['files_match'])
        for modes in ({'DC160': 60}, {'DC160': 1, 'EX': 59}, {}, {'EX': 59}):
            item = dict(video, slices=modes)
            self.assertFalse(card.inspect.first_trial([off, item], uhd=True)['files_match'])

    def test_uhd_field_findings_follow_the_actual_menu(self):
        import check_playback as player
        clip = dict(source='unverified', fhd_baseline=True, frames=60,
                    playback=dict(passed=True, sampled_frames=60), pcm=dict(non_silent=True, active_channels=[1, 2]))
        off, take = dict(clip, sha256='a'), dict(clip, sha256='b')
        self.assertIn('摄像模式', player.field_pair([off, take], False, uhd=True)['findings'][0])
        take.update(fhd_baseline=False, uhd_422=True, fps='30000/1001', slices={'DC160': 60},
                    peak_video_bytes=300000)
        trial = player.field_pair([off, take], False, uhd=True)
        self.assertFalse(trial['files_ready'])
        self.assertEqual(sum('中心' in msg for msg in trial['findings']), 1)
        take.update(slices={'EX': 60})
        self.assertTrue(player.field_pair([off, take], False, uhd=True)['files_ready'])
        take.update(fps='25')
        self.assertFalse(player.field_pair([off, take], False, uhd=True)['files_ready'])

    def test_fixed_422_target_rejects_padded_luma_repeated_chroma_and_bad_phase(self):
        def frame(phase, padded=False, duplicate=False):
            y = [448 if padded else 448 + x//24 for x in range(96)] * 32
            c = [((row if not duplicate else 0) + phase) % 2 for row in range(32) for _ in range(48)]
            cb = [766 if high else 257 for high in c]
            cr = [254 if high else 769 for high in c]
            return struct.pack('<6144H', *(y + cb + cr))

        match = card.inspect.uhd_chart
        a, b = frame(0), frame(1)
        for data in (a+b, b+a):
            self.assertEqual(match(data, 2)['samples_checked'], 12288)
        for data in (a+a, frame(0, padded=True)+b, frame(0, duplicate=True)+b,
                     a+b[:-1]+bytes([b[-1]^1]), bytes(2*len(a))):
            self.assertIsNone(match(data, 2))
        for data in (a+b[:-1], a+b+b'!'):
            with self.assertRaises(ValueError):
                match(data, 2)

    def test_changed_stock_rows_rejected(self):
        app = MovieMenu()
        app.values = bytes(len(app.values))
        with self.assertRaisesRegex(ValueError, 'FHD'):
            video.menu_records(app, uhd=True)

    def test_variants_cannot_be_mixed(self):
        for flag in ('fhd', 'playback'):
            with self.assertRaisesRegex(ValueError, 'geometry'):
                video.assemble(None, None, None, uhd=True, **{flag: True})


@unittest.skipUnless(card.Uc, 'requires Unicorn and LLVM')
class UHDMachine(unittest.TestCase):
    setUp = card.SessionMachine.setUp
    call = card.SessionMachine.call
    write = card.SessionMachine.write
    read = card.SessionMachine.read

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.code, cls.symbols = video.compile_code(Path(tmp.name), uhd=True)
        cls.ui, symbols = video.compile_code(Path(tmp.name), True, uhd=True)
        cls.symbols.update(symbols)

    def test_diagnostic_requires_explicit_selection(self):
        self.write(video.PREFS, 56, 0, 0, 0)
        for value, expected in ((2, 0), (1, 1), (2, 1), (0, 0)):
            self.call('set_pref', 0x7f8, value)
            self.assertEqual(self.call('get_pref', 0x7f8), expected)
        self.call('set_pref', 0x7f5, 0)
        self.assertEqual(self.read(video.PREFS), 56)

    def test_footer_selects_duration_or_explicit_diagnostic(self):
        self.uc.reg_write(reg.UC_ARM_REG_R11, self.sp-0x80)
        for rate in UHD:
            self.write(self.sp-0x80-0x44, rate, 0)
            for i in range(3):
                for mode in (0, 1):
                    self.write(video.PREFS, 0, 0, i, mode)
                    footer = self.call('movie_info', stop=0x38dce80)
                    self.assertEqual(footer, video.DISPLAY+384+(3 if mode else i)*84)
        self.write(self.sp-0x80-0x44, 56, 0)
        self.assertEqual(self.call('movie_info', 27, stop=0x38e0150), 27)

    def test_packed_size_only_for_active_uhd(self):
        for active, x, y in ((1, 3839, 2159), (0, 3839, 2159), (1, 3839, 1079), (1, 1919, 2159)):
            self.write(video.STATE+64, active)
            self.uc.reg_write(reg.UC_ARM_REG_R12, x)
            self.call('bit_width', 123, 0xb000d000, 456, y, stop=0x11bd530)
            mask = 4095 if active and x == 3839 and y == 2159 else 2047
            self.assertEqual(self.uc.reg_read(reg.UC_ARM_REG_R1), 0xb000d000 | (x & mask) | ((y & mask) << 16))
            self.assertEqual(self.uc.reg_read(reg.UC_ARM_REG_R2), 456)

    def test_only_the_four_virtual_pairs_are_translated(self):
        for key in (0x406, 0x407, 0x408):
            for setting in (0, 19, 20, 21, 23, 24, 26, 29, 30, 55, 56, 59, 62, 65, 0x7ffffffe):
                for handler, dst in (('valid_mode', 0x216d50c), ('set_mode', 0x215a348)):
                    self.write(video.PREFS, 1234)
                    self.assertEqual(self.call(handler, key, setting, 7, 99, stop=dst), key)
                    change = key == 0x407 and setting in UHD
                    target = setting+36 if change else setting
                    self.assertEqual(self.uc.reg_read(reg.UC_ARM_REG_R1), target)
                    self.assertEqual(self.uc.reg_read(reg.UC_ARM_REG_R2), 7)
                    self.assertEqual(self.uc.reg_read(reg.UC_ARM_REG_R3), 99)
                    state = 1234
                    if handler == 'set_mode' and key == 0x407:
                        if change:
                            state = target
                        if setting in FHD:
                            state = 0
                    self.assertEqual(self.read(video.PREFS), state)

    def test_back_restores_both_directions_without_persisting_a_virtual_id(self):
        self.uc.mem_map(0x2165000, 4096)
        self.write(0x2165ccc, 0xe59f0000, 0xe12fff1e)
        for native, uhd in zip(FHD, UHD):
            self.write(0x2165cd4, native)
            for initial, preview in ((0, uhd), (native, native)):
                self.write(video.PREFS, initial)
                self.uc.reg_write(reg.UC_ARM_REG_R5, 0x16)
                self.assertEqual(self.call('transaction', 0x407), uhd if initial else native)
                self.call('set_mode', 0x407, preview, stop=0x215a348)
                self.assertEqual(self.call('get_mode', 0x407), preview)
                self.uc.reg_write(reg.UC_ARM_REG_R5, 0x17)
                self.assertEqual(self.call('transaction', 0x407), uhd if initial else native)
                self.assertEqual(self.read(video.PREFS), initial)
            self.write(video.PREFS, 62 if native != 62 else 56)
            self.assertEqual(self.call('get_mode', 0x407), native)

    def test_clock_and_ring_restore(self):
        card.SessionMachine.stock(self)
        self.uc.mem_map(0x2894000, 4096)
        # Only pages touched by the right-edge guards are writable.
        for base in (0x705a3000, 0x75da3000):
            for slot in range(4):
                for y in (0, 1, 743, 2158, 2159):
                    a = (base+0x1600000*slot+y*10240+2558*4) & ~4095
                    if not any(lo <= a <= hi for lo, hi, _ in self.uc.mem_regions()):
                        self.uc.mem_map(a, 4096)
        for i, row in enumerate(ROWS):
            fps = (30, 25, 24, 24)[i]
            self.write(row, ((4-i)<<24) | 0x20700)
            self.write(row+40, fps*1000, fps*1000, 1001 if i in (0, 3) else 1000, fps)
            self.write(video.PREFS, 0, 0, 0, 0)
            self.assertEqual(self.call('prepare', 7, 2, 0, row), 1920)
            self.write(video.PREFS, FHD[(i+1)%4])
            self.assertEqual(self.call('prepare', 7, 2, 0, row), 1920)
            for k, duration in enumerate((2, 5, 10)):
                self.write(video.PREFS, FHD[i], 0, k, 0)
                self.assertEqual(self.call('prepare', 7, 2, 0, row), 3840)
                self.assertEqual(self.call('height', 7, 2), 2160)
                self.assertEqual(self.read(video.STATE+68), fps*duration)
                self.assertEqual(self.read(0x30f3ee8), 4)
                self.assertEqual(self.read(0x30f3ce8+48), 0x705a3000+3*0x1600000)
                self.assertEqual(self.call('finish', 0, 1), 0)
                self.assertEqual(self.read(0x30f3ee8), 16)
                self.assertEqual(self.read(0x30f3ce8+240), 0x705a3000+15*0x72c000)


@unittest.skipUnless(card.Uc and shutil.which('ffmpeg'), 'requires Unicorn, LLVM and FFmpeg')
class UHDCodec(unittest.TestCase):
    """Exercise the linked NEON routine, its scalar equivalent and an independent decoder."""

    setUp = card.SessionMachine.setUp
    call = card.SessionMachine.call
    write = card.SessionMachine.write
    read = card.SessionMachine.read
    ui = b'\x00'*4
    size = 10240*2160
    source = 0x10000000
    output = 0x20000000

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.code, cls.symbols = video.compile_code(Path(tmp.name), uhd=True)
        cls.host = Path(tmp.name)/'host'
        subprocess.run([video.utility('clang'), '-O3', '-std=c11', '-Wall', '-Werror',
                        video.HERE/'test_uhd.c', '-o', cls.host], check=True)

    def encode(self, src, mode, cap, clock=4, qc=0):
        addr, out = self.source, self.output
        if not any(lo == addr for lo, hi, _ in self.uc.mem_regions()):
            self.uc.mem_map(addr, self.size)
            self.uc.mem_map(out, 0xb0000)
        self.uc.mem_write(addr, bytes(src))
        self.uc.mem_write(out, b'\x55'*0xb0000)
        self.uc.reg_write(reg.UC_ARM_REG_FPSCR, qc)
        self.write(video.STATE+56, clock)
        n = self.call('xlab_encode', addr, out, cap, 0, mode, out+0xa5000, count=16000000)
        self.assertEqual(self.uc.reg_read(reg.UC_ARM_REG_FPSCR), qc)
        self.assertLessEqual(n, cap)
        self.assertEqual(self.uc.mem_read(out+cap, 0xa5000-cap), b'\x55'*(0xa5000-cap))
        raw = subprocess.check_output([self.host, str(mode), str(cap), str(clock)], input=bytes(src))
        self.assertEqual(bytes(self.uc.mem_read(out, n)), raw)
        return raw

    def test_qc_and_last_word(self):
        src = bytearray(b'\x00\x02\x08\x20'*(self.size//4))
        for i, (line, word) in enumerate(((15, 0), (31, 31), (32, 32), (2159, 2559))):
            src[line*10240+word*4+2] ^= 4
            raw = self.encode(src, 0, 333666, clock=i+1, qc=(i&1)<<27)
            self.assertEqual(raw[:4], b'G422')
            self.assertEqual(struct.unpack_from('<I', raw, 28)[0] +
                             sum(struct.unpack_from('<II', raw, 20)), 240*135)

    def test_diagnostic_is_opt_in_and_bounded(self):
        src = bytearray(random.Random(41).randbytes(self.size))
        src[3::4] = src[3::4].translate(bytes(i&63 for i in range(256)))
        self.assertFalse(self.encode(src, 0, 667333))
        self.assertFalse(self.encode(src, 2, 667333))
        for cap in (333666, 500500, 667333):
            raw = self.encode(src, 1, cap)
            self.assertEqual(raw[:4], b'G422')
            self.assertEqual(struct.unpack_from('<I', raw, 20)[0], 110)
            start = 32+sum(struct.unpack_from('<II', raw, 8))
            self.assertEqual(int.from_bytes(raw[start:start+4], 'big'), len(raw)-start-4)
            self.assertEqual(card.inspect.packet_type(raw[start:], 0, uhd=True), 'DC160')
            for bad_parity, four_k in ((1, True), (0, False)):
                with self.assertRaises(ValueError):
                    card.inspect.packet_type(raw[start:], bad_parity, uhd=four_k)
            stream = raw[32:start]+b'\0\0\0\1'+raw[start+4:]
            decoded = subprocess.check_output(['ffmpeg', '-v', 'error', '-xerror', '-f', 'h264',
                                               '-i', 'pipe:0', '-pix_fmt', '+yuv422p10le',
                                               '-f', 'rawvideo', 'pipe:1'], input=stream)
            self.assertEqual(len(decoded), 4*3840*2160)
            self.check_planes(src, memoryview(decoded).cast('H'), cap)

    def check_planes(self, src, planes, cap):
        # Reconstruct the predicted samples independently from the input bytes.
        # The PCM window spans eleven bands, covering the central 160x160.
        packed = memoryview(src).cast('I')
        step = {333666: 5, 500500: 15, 667333: 56}[cap]
        for plane, (base, stride, component) in enumerate(
                ((0, 3840, 1), (3840*2160, 1920, 0), (3840*2160*3//2, 1920, 2))):
            pred = [512]*240
            scale = 18 if plane else 36
            for j in range(135):
                for i in range(240):
                    w = 8 if plane else 16
                    offset = base+16*j*stride+i*w
                    if 62 <= j < 73 and 115 <= i < 125:
                        for y in range(16):
                            for x in range(w):
                                k = (i*w+x)*(4 if plane else 2)+component
                                val = packed[(16*j+y)*2560+k//3] >> (10*(k%3)) & 1023
                                self.assertEqual(planes[offset+y*stride+x], val)
                        continue
                    p = j*16*2560+((i*8+3)//3)*4
                    values = [(packed[p+dy*2560+dx] >> (10*component)) & 1023
                              for dy, dx in ((3, 0), (6, 4), (9, 0), (14, 4))]
                    mean = sum(values)//4
                    target = 8+scale*((mean+scale//2-8)//scale)
                    prev = pred[i] if i == 0 or (i == 125 and 62 <= j < 73) else pred[i-1]
                    pred[i] = min(prev+scale*step, max(prev-scale*step, target))
                    if planes[offset] != pred[i]:
                        self.fail(f'Wrong {plane=} block at {i},{j}: {planes[offset]} vs {pred[i]}')


class Proof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.report = json.loads(check_menu.UHD_REFERENCE.read_bytes())

    def test_package_and_screens(self):
        p = self.report
        self.assertFalse(p['hardware_verified'])
        self.assertEqual(p['zip_sha256'], card.check_card.VIDEO_UHD_ZIP_SHA)
        self.assertEqual(p['build']['files'], {k: v[1] for k, v in card.check_card.VIDEO_UHD_FILES.items()})
        self.assertNotEqual(p['zip_sha256'], card.check_card.VIDEO_FHD_ZIP_SHA)
        self.assertNotEqual(p['zip_sha256'], card.check_card.VIDEO_12_ZIP_SHA)
        self.assertLessEqual(p['build']['packed_bytes'], p['build']['capacity'])
        self.assertLessEqual(p['build']['pool_bytes'], 337756)
        model = json.loads((card.ROOT/'mac-emulator/pin.json').read_bytes())
        patch = (card.ROOT/'mac-emulator/patches/gfx50s2-uhd.patch').read_bytes()
        self.assertEqual(p['emulator']['patch'], model['uhd_patch_sha256'])
        self.assertEqual(video.sha(patch), model['uhd_patch_sha256'])
        screens = p['menu_screens']
        for name in ('fhd30', 'fhd25', 'fhd24', 'fhd2398', 'uhd30', 'uhd25', 'uhd24', 'uhd2398',
                     'cancel-uhd', 'cancel-fhd', 'return-fhd', 'diagnostic-footer', 'stop5', 'stop10'):
            item = screens[name]
            self.assertEqual(len(item['choices']), 8)
            self.assertTrue(all(count > 400 for count in item['option_pixels']))
        for k in ('cancel-uhd', 'return-fhd'):
            self.assertEqual(screens[k]['screen_sha256'], screens['fhd30']['screen_sha256'])
        self.assertEqual(len({screens[i]['screen_sha256'] for i in
                              ('uhd30', 'stop5', 'stop10', 'diagnostic-footer')}), 4)

    def test_every_simulated_take_is_identified_and_replayed(self):
        known = card.inspect.movie.simulator_hashes()
        self.assertTrue(set(self.report['other_simulator_sha256']) <= known)
        clips = self.report['recordings']
        for key, take in clips.items():
            self.assertIn(take['sha256'], known)
            self.assertEqual(take['source'], 'known_simulator')
            n = take['frames']
            warm, cold = take['same_session'], take['reopened_card']
            self.assertEqual(take['sha256'], cold['preserved_movie_sha256'])
            self.assertTrue(cold['raw_card'])
            for play in (warm, cold):
                self.assertEqual(play['panel_frames'], n)
                self.assertEqual(play['scaler_matches'], n)
                self.assertTrue(play['returned_to_cover'])
            for field in ('sequence_sha256', 'display_sha256', 'panel_sha256'):
                self.assertEqual(warm[field], cold[field])
            for audio in (take['stereo'], cold['stereo']):
                self.assertEqual(audio['leading_zero_samples'], 0)
                self.assertEqual(audio['tx_sha256'], take['stereo']['pcm_sha256'])
            self.assertEqual(take['avfoundation']['frames'], n)
            self.assertGreater(take['avfoundation']['exact_seeks'], 0)
            if key == 'back-to-fhd':
                self.assertTrue(take['fhd_baseline'])
                self.assertTrue(take['experiment']['signal']['returned_to_fhd'])
                continue
            self.assertTrue(take['uhd_422'])
            self.assertEqual(take['avfoundation']['v210_planar_sha256'], take['planar_sha256'])
            self.assertEqual(take['unique_pictures'], n)
            diagnostic = key.startswith('diagnostic')
            self.assertEqual(take['all_pixels_exact'], not diagnostic)
            if diagnostic:
                self.assertNotIn('simulator_chart', take)
            else:
                marker = take['simulator_chart']
                self.assertEqual(marker['first_phase'], take['first_dma_id'] % 2)
                self.assertEqual(marker['samples_checked'], 2*n*96*32)
            self.assertEqual(take['slices'], {'DC160' if diagnostic else 'EX': n})
            self.assertEqual(take['center_samples_checked'] if diagnostic else take['source_samples_checked'],
                             2*n*(160*160 if diagnostic else 3840*2160))
        for label, n in zip(RATES, (60, 50, 48, 48)):
            name = 'uhd-'+label[:-1]
            self.assertEqual(clips[name]['frames'], n)
            pause = self.report['pause_resume'][name]
            self.assertEqual(pause['movie_sha256'], clips[name]['sha256'])
            self.assertEqual(pause['zip_sha256'], self.report['zip_sha256'])
            self.assertTrue(pause['pause_resume'] and pause['returned_to_cover'])
            self.assertEqual(pause['cpu_budget'], 1)
            self.assertEqual(pause['panel_frames'], n)
        self.assertEqual(self.report['overflow']['recordings'], [])
        self.assertEqual(self.report['overflow']['signal']['rejected'], 1)
        self.assertFalse(self.report['failures']['25-early-play']['passed'])

    def test_two_cold_starts_select_the_intended_title(self):
        pair = self.report['pair']
        self.assertFalse(pair['hardware_verified'])
        self.assertEqual(pair['zip_sha256'], self.report['zip_sha256'])
        movies = pair['recordings']
        hashes = [m['sha256'] for m in movies]
        self.assertEqual([m['first_timecode'] for m in movies], [0, 60])
        self.assertEqual(len(set(hashes)), 2)
        self.assertTrue(set(hashes) <= card.inspect.movie.simulator_hashes())
        for index, take in enumerate(movies):
            cold = take['reopened_card']
            self.assertEqual(cold['movies_preserved'], hashes)
            self.assertEqual(cold['preserved_movie_sha256'], hashes[index])
            self.assertEqual(cold['previous_selected'], index == 0)
            self.assertTrue(cold['raw_card'] and cold['returned_to_cover'])
            self.assertEqual(cold['panel_frames'], 60)
            self.assertEqual(cold['stereo']['leading_zero_samples'], 0)
            self.assertEqual(cold['stereo']['tx_sha256'], cold['stereo']['pcm_sha256'])
            self.assertEqual(take['avfoundation']['v210_planar_sha256'], take['planar_sha256'])
        self.assertEqual(movies[1]['same_session']['panel_sha256'], movies[1]['reopened_card']['panel_sha256'])

    def test_player_and_stop_conditions(self):
        clips = self.report['recordings']
        for name, n in [('uhd-5s', 150), ('uhd-10s', 300), ('manual-stop-slow', 60),
                        ('manual-stop-settled', 60)]:
            self.assertEqual(clips[name]['frames'], n)
            self.assertEqual(clips[name]['experiment']['manual'], name.startswith('manual'))
        for name, take in clips.items():
            with self.subTest(name=name):
                player = take['mac_player']
                self.assertTrue(player['passed'] and player['reached_end'] and player['seek_resumed'])
                self.assertEqual(player['sampled_frames'], take['frames'])

    def test_valid_mac_movie_does_not_override_failed_camera_session(self):
        bad = self.report['failures']
        self.assertEqual(bad['quick-confirm']['recording_rows'], 0)
        self.assertIn(1, bad['25-early-play']['observed']['panel_holds'])
        for name in ('5s-23.98', '5s-23.98-wait', '5s-23.98-500ms', '5s-23.98-2000ms'):
            self.assertEqual(bad[name]['movie']['sha256'], bad['5s-23.98']['movie']['sha256'])
            self.assertFalse(bad[name]['passed'])
            self.assertEqual(bad[name]['observed']['panel_unique'], 120)
            self.assertIn(4, bad[name]['observed']['panel_holds'])
        for name in ('stress-lead', 'stress-2', 'stress-default'):
            record = bad[name]
            self.assertFalse(record['passed'])
            self.assertEqual(record['movie']['frames'], 300)
            self.assertEqual(record['movie']['planar_sha256'], record['avfoundation']['v210_planar_sha256'])
            self.assertTrue(record['mac_player']['reached_end'] and record['mac_player']['seek_resumed'])
            if name == 'stress-default':
                self.assertLess(record['observed']['panel_unique'], 300)
            else:
                self.assertEqual(record['stereo']['leading_zero_samples'], 160)

    def test_playback_budget_controls_are_not_acceptance_results(self):
        imported = self.report['imported_movie_controls']
        for case, failed, frames in [('23.98', '5s-23.98', 120), ('10s', 'stress-default', 300)]:
            slow = imported[case+'-default']
            fast = imported[case+'-record']
            recorded = self.report['failures'][failed]
            self.assertEqual(slow['movie_sha256'], fast['movie_sha256'])
            self.assertEqual(slow['movie_sha256'], recorded['movie']['sha256'])
            self.assertEqual(slow['cpu_budget'], 1)
            self.assertEqual(fast['cpu_budget'], 4)
            self.assertEqual(fast['panel_frames'], frames)
            self.assertTrue(fast['returned_to_cover'])
            self.assertFalse(slow['passed'] or recorded['passed'])
            self.assertEqual(recorded['observed']['cpu_budget'], 1)
            self.assertEqual(recorded['same_session']['panel_frames'], frames)
