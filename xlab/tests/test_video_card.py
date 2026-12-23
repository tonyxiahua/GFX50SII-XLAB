"""Card V1 through V1.2F layout and ARM checks. These need neither a DAT nor R23 binaries."""
from importlib.util import module_from_spec, spec_from_file_location
import hashlib
import io
import json
from pathlib import Path
import struct
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
spec = spec_from_file_location('video_build', ROOT/'xlab/video/build.py')
video = module_from_spec(spec)
spec.loader.exec_module(video)
sys.path.insert(0, str(ROOT / 'tools'))
import check_r23_video as inspect
import check_card

try:
    from unicorn import Uc, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_CODE, arm_const as reg
    for tool in ('clang', 'ld.lld', 'llvm-nm', 'llvm-objcopy'):
        video.utility(tool)
except (ImportError, ValueError):
    Uc = None


class CardLayout(unittest.TestCase):
    def test_receipts_identify_only_the_candidate_and_all_simulations(self):
        proof = json.loads((ROOT/'mac-emulator/examples/movie-r23-video.json').read_bytes())
        self.assertIs(proof['hardware_verified'], False)
        self.assertEqual(proof['zip_sha256'], check_card.VIDEO_ZIP_SHA)
        self.assertNotEqual(check_card.ZIP_SHA, check_card.VIDEO_ZIP_SHA)
        self.assertEqual(proof['build']['files'], {k: v[1] for k, v in check_card.VIDEO_FILES.items()})
        clips = list(proof['recordings'].values())
        targets = [x for x in clips if x['target_format']]
        self.assertTrue({r['sha256'] for r in clips} <= inspect.movie.simulator_hashes())
        self.assertEqual(len({r['sha256'] for r in clips}), len(clips))
        self.assertEqual(proof['overflow']['movies_in_dcim'], 0)
        self.assertEqual(proof['overflow']['observed'], 'E2 000F')
        recovery = proof['overflow']['recovery']['movie']
        self.assertEqual(recovery['first_timecode'], 1)
        self.assertEqual(recovery['slices'], {'DC160': 60})
        self.assertIn(recovery['sha256'], inspect.movie.simulator_hashes())
        self.assertEqual(len(targets), 8)
        self.assertEqual(sum(t['frames'] for t in targets), 810)
        self.assertEqual(sum(t['frames'] for t in clips if t['fhd_baseline']), 120)
        self.assertEqual(sum(t['source_samples_checked'] for t in targets), 570*2656*1494*2)
        self.assertEqual(sum(t['apple_exact_seeks'] for t in targets), 86)
        for t in targets:
            signal = proof['sessions'][t['session']]['signal']
            self.assertEqual((signal['runtime_patches'], signal['vpu_commands']), (0, 0))
            self.assertEqual(t['source'], 'known_simulator')
            self.assertEqual(t['unique_pictures'], t['frames'])
            self.assertEqual(t['first_timecode'], (t['take']-1)*t['frames'])
            self.assertTrue(t['avfoundation_matches_ffmpeg'])
            self.assertEqual(sum(t['slices'].values()), t['frames'])
            if 'EX' not in t['slices']:
                self.assertEqual(t['source_samples_checked'], 0)
                self.assertEqual(t['matched_center_vs_ex_160']['aligned_side'],
                                 int(next(iter(t['slices']))[2:]))
        self.assertEqual({k for t in targets for k in t['slices']}, set(inspect.SHAPES.values()))

    def test_menu_receipt_matches_card_and_original_recorder(self):
        folder = ROOT/'mac-emulator/examples'
        ref = json.loads((folder/'movie-r23-menu.json').read_bytes())
        old = json.loads((folder/'movie-r23-video.json').read_bytes())
        self.assertIs(ref['hardware_verified'], False)
        self.assertEqual(ref['zip_sha256'], check_card.VIDEO_11_ZIP_SHA)
        self.assertEqual(len({check_card.ZIP_SHA, check_card.VIDEO_ZIP_SHA, ref['zip_sha256']}), 3)
        self.assertEqual(ref['build']['files'], {k: v[1] for k, v in check_card.VIDEO_11_FILES.items()})
        self.assertEqual(ref['build']['code_sha256'], old['build']['code_sha256'])
        self.assertEqual(ref['old_popup_control']['zip_sha256'], old['zip_sha256'])
        self.assertEqual(ref['old_popup_control']['option_pixels'], [0]*7)
        cases = ref['menu_screens']
        self.assertEqual(set(cases), {'default', 'format', 'bitrate', 'duration',
                                      'detail-80', 'detail-120', 'detail-160'})
        self.assertEqual(len({c['screen_sha256'] for c in cases.values()}), len(cases))
        self.assertEqual([val for _, val in cases['default']['rows']], ['关', '80Mbps', '2 秒', '自动', '未录制'])
        for key, case in cases.items():
            self.assertTrue(case['keys'].startswith('....'+'d'*16))
            if key == 'default':
                continue
            n = 2 if key == 'format' else 3
            self.assertEqual(len(case['choices']), n)
            self.assertEqual([i for i, count in enumerate(case['option_pixels']) if count > 400],
                             list(range(5-n, 5)))

    def test_menu_clips_match_the_independent_v1_runs(self):
        folder = ROOT/'mac-emulator/examples'
        ref = json.loads((folder/'movie-r23-menu.json').read_bytes())
        old = json.loads((folder/'movie-r23-video.json').read_bytes())
        self.assertEqual(ref['same_keys_after']['keys'], ref['old_popup_control']['keys'])
        self.assertEqual(sum(n > 400 for n in ref['same_keys_after']['option_pixels']), 3)
        self.assertEqual(ref['independent_menu_runs_per_screen'], 2)
        self.assertEqual(set(ref['unchanged_rc1_flat_screens']), {'film', 'movie-film'})
        previous = {**old['recordings'], 'recovery-1': old['overflow']['recovery']['movie']}
        actual = ref['recordings']
        self.assertEqual(set(previous), set(actual))
        known = inspect.movie.simulator_hashes()
        targets = [clip for clip in actual.values() if clip['target_format']]
        self.assertEqual(len(targets), 9)
        self.assertEqual(sum(clip['frames'] for clip in targets), 870)
        self.assertEqual(sum(clip['apple_exact_seeks'] for clip in targets), 95)
        self.assertEqual(sum(clip['source_samples_checked'] for clip in targets), 570*2656*1494*2)
        for key, clip in actual.items():
            self.assertEqual(clip['sha256'], previous[key]['sha256'])
            self.assertIn(clip['sha256'], known)
            self.assertEqual(clip['source'], 'known_simulator')
            session = ref['sessions'][clip['session']]
            if clip['target_format']:
                self.assertTrue(clip['avfoundation_matches_ffmpeg'])
                self.assertEqual(clip['planar_sha256'], previous[key]['planar_sha256'])
                self.assertEqual(session['observed'][1], f"{clip['frames']} 帧")
                expected = '全画面' if set(clip['slices']) == {'EX'} else '中心预览'
                self.assertIn(expected, session['observed'][0])
                if expected == '中心预览':
                    side = clip['center_vs_ex_160']['aligned_side']
                    self.assertEqual(clip['slices'], {f'DC{side}': 60})
                signal = session['signal']
                self.assertEqual((signal['runtime_patches'], signal['vpu_commands']), (0, 0))
        self.assertEqual(ref['sessions']['overflow']['movies_in_dcim'], 0)
        self.assertEqual(ref['sessions']['overflow']['observed'], ['编码失败  E2', '0 帧'])
        self.assertEqual(ref['sessions']['recovery']['signal']['recovered'], 60)
        self.assertEqual(actual['recovery-1']['first_timecode'], 1)

    def test_startup_and_overflow_receipts(self):
        proof = json.loads((ROOT/'mac-emulator/examples/movie-r23-video.json').read_bytes())
        start = proof['startup_menu']
        self.assertEqual(start['options'], ['OFF', '80M', '2s', 'AUTO'])
        self.assertEqual(start['last_take'], '-- 000F')
        self.assertEqual(start['page'], '3/3')
        overflow = proof['overflow']
        self.assertEqual(overflow['identical_runs'], 2)
        self.assertEqual(overflow['recovery']['identical_runs'], 2)
        for row, frames in ((overflow, 0), (overflow['recovery'], 60)):
            self.assertEqual(row['signal'], dict(aborted=1, recovered=frames, rejected=1,
                             resize_jobs=frames+1, submitted=frames+1, runtime_patches=0, vpu_commands=0))

    def test_mac_results_use_the_same_names_as_the_camera(self):
        examples = json.loads((ROOT/'mac-emulator/examples/movie-r23-video.json').read_bytes())
        full = inspect.summary(examples['recordings']['auto-80-1'])
        self.assertIn('全画面 60 帧', full)
        self.assertNotIn('中心预览', full)
        for key, side in [('auto-80-manual-1', 160), ('dc-120-1', 256), ('dc-160-1', 320)]:
            message = inspect.summary(examples['recordings'][key])
            self.assertIn(f'中心预览 {side}×{side} 60 帧', message)
            self.assertIn('外围', message)
            self.assertNotIn(f'DC{side}', message)

    def test_first_trial_counts_and_source_are_independent(self):
        records = json.loads((ROOT/'mac-emulator/examples/movie-r23-video.json').read_bytes())['recordings']
        off, video = records['off-1'], records['auto-80-1']
        for trial in (video, records['auto-80-manual-1']):
            result = inspect.first_trial([off, trial])
            # A file can be 60 frames without having stopped automatically.
            self.assertTrue(result['files_match'])
            self.assertTrue(result['contains_known_simulator'])
            self.assertIn('已知模拟片', inspect.trial_summary(result))
        result = inspect.first_trial([dict(off, source='unverified'), dict(video, source='unverified')])
        self.assertTrue(result['files_match'])
        self.assertFalse(result['contains_known_simulator'])
        self.assertIn('来源未核实', inspect.trial_summary(result))
        edge = dict(video, peak_video_bytes=333666-inspect.PACKET_OVERHEAD)
        self.assertTrue(inspect.first_trial([off, edge])['files_match'])
        for pair in ([off, off], [video, off], [off, records['off-2']],
                     [off, records['dc-120-1']], [off, dict(video, frames=59)],
                     [off, dict(edge, peak_video_bytes=edge['peak_video_bytes']+1)]):
            result = inspect.first_trial(pair)
            self.assertFalse(result['files_match'])
            self.assertTrue(result['findings'])
        with self.assertRaises(ValueError):
            inspect.first_trial([off])

    def test_overlay_preserves_partial_record(self):
        base = [(20, b'ab'), (24, b'efg'), (100, b'tail')]
        self.assertEqual(video.overlay(base, [(21, b'BCD'), (28, b'z')]),
                         [(20, b'aBCDefg'), (28, b'z'), (100, b'tail')])
        with self.assertRaises(ValueError):
            video.overlay(base, [(15, b'ABCD'), (18, b'D')])

    def test_branches(self):
        u32 = lambda op: struct.unpack('<I', op)[0]
        self.assertEqual(u32(video.branch(0x1000, 0x1010, 0xeb000000)), 0xeb000002)
        self.assertEqual(u32(video.branch(0x1000, 0x1010, 0x13a03d1e)), 0x1a000002)
        for loc in (0x1001, 0x4000000):
            with self.assertRaises(ValueError):
                video.branch(0x1000, loc, 0xea000000)

    def test_idr_lengths_are_constrained(self):
        nal = bytes.fromhex('00000004658884a0')
        self.assertEqual(inspect.packet_type(nal, 0), 'EX')
        with self.assertRaises(ValueError):
            inspect.packet_type(nal, 1)
        for count, code in inspect.SHAPES.items():
            for parity in (0, 1):
                samples = []
                for bits, value in inspect.slice_prefixes(count, parity):
                    n = (bits+8)//8
                    prefix = ((2*value+1) << (8*n-bits-1)).to_bytes(n, 'big')
                    samples.append((n+1).to_bytes(4, 'big')+b'\x65'+prefix)
                self.assertEqual(len(samples), count)
                self.assertEqual(inspect.packet_type(b''.join(samples), parity), code)
                if count > 1:
                    samples[2] = samples[1]
                    with self.assertRaises(ValueError):
                        inspect.packet_type(b''.join(samples), parity)
        for broken in (b'', nal*3, nal[:-1], nal + b'\0', nal[:4]+b'\x61\x80', b'\xff'*6):
            with self.assertRaises(ValueError):
                inspect.packet_type(broken, 0)

    def test_center_counts_true_low_bits_and_chroma_line_pairs(self):
        # A deliberately mixed frame. Y has every residue, Cb rows are
        # duplicated, and Cr values differ only in their low two bits.
        y = [448, 449, 450, 451]*4
        cb = [512]*8
        cr = [500, 501, 502, 503]*2
        raw = struct.pack('<32H', *(y+cb+cr))
        stats = inspect.center_stats(io.BytesIO(raw*2), 2, 4)
        self.assertEqual(stats['low_bits'], dict(Y=[8]*4, Cb=[16, 0, 0, 0], Cr=[4]*4))
        self.assertEqual(stats['changed_pairs'], dict(Cb=0, Cr=4))
        self.assertEqual(stats['pairs_per_plane'], 4)
        for broken in (raw[:-1], raw+b'\x01', b'\x00\x04'+raw[2:]):
            with self.assertRaises(ValueError):
                inspect.center_stats(io.BytesIO(broken), 1, 4)

    def test_refuse_media_and_existing_outputs(self):
        for name in ('/Volumes/NO-CARD/new.zip', '/dev/null', __file__):
            with self.assertRaises(ValueError):
                video.build(Path('bad'), Path('bad'), ROOT, Path(name))
        with tempfile.TemporaryDirectory() as folder:
            base = Path(folder)/'old.zip'
            base.write_bytes(b'original')
            with self.assertRaises(ValueError):
                video.build(Path('bad'), base, ROOT, base)
            self.assertEqual(base.read_bytes(), b'original')


class MenuTables(unittest.TestCase):
    """Read the generated native records back without a copy of the ROM."""

    class MovieMenu:
        # An opaque 48-byte OFF option to check that R23 translations survive.
        off = bytes(range(48))
        style = 0x65

        def __init__(self):
            self.out = {}

        def word(self, address):
            if address == 0x1518b68:
                return 0x154bd9c
            if address == 0x154bd9c:
                return self.style
            if 0x862300 <= address < 0x862b60:
                return 0xe3530027 if address < 0x862300 + 4*29 else 0
            if address == 0x863020 or 0x863404 <= address < 0x86348c:
                return (0x8910d0, 0x891260, 0x8913f0)[((address - 0x863404)//4) % 3]
            raise AssertionError(hex(address))

        def read(self, address, size):
            return self.off if address == 0x88ce98 else bytes(size)

        def add(self, address, data, previous=None):
            assert address not in self.out
            self.out[address] = data

    def test_photo_overlay_does_not_masquerade_as_movie_list(self):
        app = self.MovieMenu()
        app.style = 0x8008f
        with self.assertRaisesRegex(ValueError, 'movie list'):
            video.menu_records(app)
        self.assertFalse(app.out)

    def test_every_choice_has_a_summary_and_a_visible_popup(self):
        app = self.MovieMenu()
        video.menu_records(app)
        data = app.out

        def pointer(address):
            return struct.unpack('<I', data[address])[0]

        def unpack(address, n=1):
            index = address - video.TEXT
            self.assertGreaterEqual(index, 0)
            return struct.unpack_from(f'<{n}I', data[video.TEXT], index)

        def labels(key):
            self.assertGreaterEqual(key, 0x2028)
            result = []
            for lang in range(3):
                table = pointer(0x863404 + lang*4)
                width, descriptor = unpack(table + 8*(key-0x2000), 2)
                self.assertGreater(width, 0x10000)
                start, scale, flags = unpack(descriptor, 3)
                self.assertEqual((scale, flags), (0x640064, 0))
                base = video.DISPLAY if start >= video.DISPLAY else video.TEXT
                if base == video.DISPLAY:
                    self.assertEqual((start-base)//128, lang)
                raw = data[base][start-base:start-base+64]
                end = next(k for k in range(0, len(raw), 2) if raw[k:k+2] == b'\0\0')
                text = raw[:end].decode('utf-16le')
                self.assertTrue(text)
                self.assertNotRegex(text, r'XLAB|\b(?:EX|DC)\b|000F')
                result.append(text)
            return result

        expected = [
            ('视频内录 2656×1494', [None, ('29.97P', '2656×1494  29.97P')]),
            ('10-bit 4:2:2 码率上限', [('80Mbps', '80 Mbps  10 MB/s'), ('120Mbps', '120 Mbps  15 MB/s'),
                                  ('160Mbps', '160 Mbps  20 MB/s')]),
            ('自动停止录制', [('2 秒', '2 秒  60 帧'), ('5 秒', '5 秒  150 帧'), ('10 秒', '10 秒  300 帧')]),
            ('细节保留范围', [('自动', '自动（全画面优先）'), ('全画面', '全画面（超限停录）'),
                          ('仅中心', '仅中心  160×160')]),
            ('上次录制', [('未录制', '未录制')]),
        ]
        items = pointer(0x1519088) + 16*8
        captions = pointer(0x151908c) + 16*48
        for i, (title, choices) in enumerate(expected):
            row, desc = unpack(items + i*8, 2)
            self.assertEqual(row, 0x2f5+i)
            style, key, stride, _, _, values, options, label = unpack(desc, 8)
            self.assertEqual((style, key, stride, label), (0x65, 0x7f5+i, 8, 0x4b0+i))
            self.assertEqual(labels(unpack(captions + i*48 + 4)[0])[1], title)
            for j, pair in enumerate(choices):
                self.assertEqual(unpack(values + j*8, 2), (j, 0))
                words = unpack(options + j*48, 12)
                if pair is None:
                    self.assertEqual(video.words(*words), app.off)
                    continue
                self.assertEqual((words[0], *words[3:]), (0,)*10)
                self.assertEqual((labels(words[1])[1], labels(words[2])[1]), pair)
            self.assertEqual(unpack(values + len(choices)*8, 2), (0x7ffffffe, 0))
        self.assertEqual(unpack(items + len(expected)*8, 2), (0x7ffffffe, 0))


@unittest.skipUnless(Uc, 'needs Unicorn, Clang, LLD and LLVM')
class SessionMachine(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        cls.code, cls.symbols = video.compile_code(folder)
        cls.ui, ui_symbols = video.compile_code(folder, True)
        cls.symbols.update(ui_symbols)
        cls.ref = folder/'host'
        subprocess.run([video.utility('clang'), '-O3', '-std=c11',
                        ROOT/'xlab/video/test_vectors.c', '-o', cls.ref], check=True)

    def setUp(self):
        u = self.uc = Uc(UC_ARCH_ARM, UC_MODE_ARM)
        u.ctl_set_cpu_model(reg.UC_CPU_ARM_CORTEX_A7)
        u.mem_map(0x830000, 0x70000)
        u.mem_write(video.CODE, self.code)
        u.mem_write(video.UI, self.ui)
        u.mem_write(video.LAST, '-- 000F\0'.encode('utf-16le'))
        u.reg_write(reg.UC_ARM_REG_C1_C0_2, 0xf00000)
        u.reg_write(reg.UC_ARM_REG_FPEXC, 1 << 30)
        self.sp = 0x88f000
        self.stop = 0x88ffe0

    def write(self, a, *values):
        self.uc.mem_write(a, video.words(*values))

    def read(self, a):
        return struct.unpack('<I', self.uc.mem_read(a, 4))[0]

    def call(self, name, *args, stop=None, count=100000):
        for i, value in enumerate(args[:4]):
            self.uc.reg_write(reg.UC_ARM_REG_R0+i, value)
        if args[4:]:
            self.write(self.sp, *args[4:])
        end = stop or self.stop
        self.uc.reg_write(reg.UC_ARM_REG_SP, self.sp)
        self.uc.reg_write(reg.UC_ARM_REG_LR, self.stop)
        self.uc.emu_start(self.symbols[name], end, count=count)
        self.assertEqual(self.uc.reg_read(reg.UC_ARM_REG_PC), end)
        self.assertEqual(self.uc.reg_read(reg.UC_ARM_REG_SP), self.sp)
        return self.uc.reg_read(reg.UC_ARM_REG_R0)

    def test_menu_limits_and_read_only_row(self):
        for i, limit in enumerate([1, 2, 2, 2, 0]):
            key = 0x7f5 + i
            self.assertEqual(self.call('get_pref', key), 0)
            for value in range(limit+1):
                self.call('set_pref', key, value)
                self.assertEqual(self.call('get_pref', key), value)
            self.call('set_pref', key, limit+1)
            self.call('set_pref', key, 0xffffffff)
            self.assertEqual(self.call('get_pref', key), limit)
        self.assertEqual(self.call('get_pref', 0x7f4, stop=0x892050), 0x7f4)
        self.assertEqual(self.call('set_pref', 0x7f4, 2, stop=0x89207c), 0x7f4)

        for k in (1, 0x7f3, 0x7fa, 0x812, 0xffffffff):
            self.assertEqual(self.call('get_pref', k, stop=0x892048), k)
            self.assertEqual(self.call('set_pref', k, 1, stop=0x892074), k)

    def label(self, language, offset):
        # Three distinct fixed-size locale slots follow the original take counter.
        data = self.uc.mem_read(video.DISPLAY + 128*language + offset, 16 if offset==48 else 48)
        return data.decode('utf-16le').split(chr(0))[0]

    def test_menu_reports_current_values_in_each_language(self):
        # The menu must work even before video/NEON is available.
        self.uc.reg_write(reg.UC_ARM_REG_FPEXC, 0)
        self.uc.reg_write(reg.UC_ARM_REG_C1_C0_2, 0)
        tail = video.DISPLAY + 3*128
        self.uc.mem_write(tail, b'guard')
        self.assertEqual(self.call('get_pref', 0x7f9), 0)
        self.assertEqual(self.label(1, 0), '上次录制')
        self.assertEqual(self.label(1, 48), '未录制')
        self.assertEqual(self.label(2, 48), '未錄製')
        self.assertEqual(self.label(0, 48), 'NONE')
        for setting, side in enumerate(('160', '256', '320')):
            self.call('set_pref', 0x7f6, setting)
            self.assertEqual(self.call('get_pref', 0x7f6), setting)
            for lang in range(3):
                self.assertIn(side+'×'+side, self.label(lang, 64))
        self.call('set_pref', 0x7f6, 0xffffffff)
        self.assertIn('320×320', self.label(1, 64))
        for raw, title, frames in [('EX 060F', '全画面', '60 帧'), ('DC 300F', '中心预览', '300 帧'),
                                   ('E2 000F', '编码', '0 帧'), ('EX 002F', '全画面', '2 帧')]:
            original = (raw+chr(0)).encode('utf-16le')
            self.uc.mem_write(video.LAST, original)
            self.assertEqual(self.call('get_pref', 0x7f9), 0)
            self.assertEqual(self.uc.mem_read(video.LAST, 16), original)
            self.assertIn(title, self.label(1, 0))
            self.assertEqual(self.label(1, 48), frames)
            self.assertEqual(self.label(2, 48), frames.replace('帧', '幀'))
            self.assertEqual(self.label(0, 48), frames.replace(' 帧', 'F'))
        for n in range(1, 10):
            self.uc.mem_write(video.LAST, f'E{n} 000F\0'.encode('utf-16le'))
            self.assertEqual(self.call('get_pref', 0x7f9), 0)
            for language in range(3):
                self.assertIn(f'E{n}', self.label(language, 0))
        for bad in ('XX 000F', 'EX 30AF', 'E0 000F', 'DC 999F', 'E1 3!1F', '-- 000F'):
            self.uc.mem_write(video.LAST, (bad+chr(0)).encode('utf-16le'))
            self.assertEqual(self.call('get_pref', 0x7f9), 0)
            self.assertEqual(self.label(1, 48), '未录制')
        self.assertEqual(self.uc.mem_read(tail, 5), b'guard')

    def stock(self, full=False):
        u = self.uc
        for loc in (0x12dd000, 0x30f3000, 0x1fb28000, 0x2ea7000, 0x2340000):
            u.mem_map(loc, 4096)
        # Stand-in for the unmodified width function. Guard pages leave only
        # the declared edge markers writable in the image rings.
        self.write(0x12ddae0, 0xe59f0000, 0xe12fff1e, 1920)
        for i in range(16):
            self.write(0x30f3ce8 + i*16, 0x705a3000 + i*0x72c000, 0, 0x72c000, 0)
        for a in (0x1fb280e0, 0x1fb2820c, 0x30f3ee8):
            self.write(a, 16)
        for base, step in ((0x705a3000, 0xa50000), (0x75823000, 0xb50000)):
            for i in range(8):
                if full and base == 0x75823000 and i == 0:
                    u.mem_map(base, step)
                    continue
                for row in (0, 1, 743, 1492, 1493):
                    u.mem_map((base+i*step+row*7168+1768*4) & ~4095, 4096)

    def test_original_or_inconsistent_layout(self):
        self.stock()
        self.assertEqual(self.call('prepare', 7, 2, 0, 0x289492c), 1920)
        self.call('set_pref', 0x7f5, 1)
        for a, b, r in ((7, 3, 0x289492c), (6, 2, 0x289492c), (7, 2, 0)):
            self.assertEqual(self.call('prepare', a, b, 0, r), 1920)
            self.assertEqual(self.uc.mem_read(video.LAST, 14).decode('utf-16le'), 'E9 000F')
        self.write(0x30f3cf0, 0x800000)
        self.assertEqual(self.call('prepare', 7, 2, 0, 0x289492c), 1920)
        self.assertEqual(self.read(0x86fc40), 0)
        self.assertEqual(self.read(0x1fb280e0), 16)
        self.assertEqual(self.uc.mem_read(video.LAST, 14).decode('utf-16le'), 'E4 000F')

    def test_untouched_frame_and_recovery(self):
        self.stock()
        before = self.uc.mem_read(0x30f3ce8, 516)
        self.uc.mem_map(0x1fc2d000, 4096)
        self.uc.mem_map(0x2dfd000, 4096)
        self.write(0x1fc2d610, 0x2dfd438)
        self.write(0x2dfd478, 1)
        self.write(0x2dfd488, 0x43160000, 0)
        self.write(0x2dfd498, 0x2800000)
        self.write(0x88d000, 0x1fc26000, 0x1fc26128, 0x75823000, 0)
        self.call('set_pref', 0x7f5, 1)
        for i, frames in enumerate((60, 150, 300)):
            self.call('set_pref', 0x7f7, i)
            self.assertEqual(self.call('prepare', 7, 2, 0, 0x289492c), 2656)
            self.assertEqual(self.call('height', 7, 2), 1494)
            self.assertEqual(self.read(0x30f3ee8), 8)
            self.assertEqual(self.read(0x1fb2820c), 8)
            self.assertEqual(self.read(0x86fc44), frames)
            for limit in (1000, 29):
                self.write(0x88dac4, limit)
                self.call('clamp', 0, 0, 0, 0x88d000, stop=0x234099c)
                self.assertEqual(self.read(0x88dac4), min(limit, frames))
            self.assertEqual(self.call('submit', 0x88d000, 0x233ebc4), 0xffffffff)
            self.assertEqual(self.read(0x86fc0c), 6)
            self.call('finish', 0, 1)
            self.assertEqual(self.read(0x86fc40), 0)
            self.assertEqual(self.read(0x1fb280e0), 16)
            self.assertEqual(self.read(0x1fb2820c), 16)
            self.assertEqual(self.uc.mem_read(0x30f3ce8, 516), before)
            self.assertEqual(self.uc.mem_read(video.LAST, 14).decode('utf-16le'), 'E6 000F')

    def activate(self, handle=0, full=False):
        # In a bare Unicorn A7 instance CPACR as read by MRC still returns
        # zero for non-secure CP10/11 even when the register API reports
        # 0xf00000. Model an initialized CPU for the positive callback tests.
        # No guest code changes these permissions.
        self.uc.cpr_write(15, 0, 1, 1, 2, 1, False, 0xc00)
        self.stock(full=full)
        self.handle = 0x1fc26000 + (handle << 16)
        self.uc.mem_map(self.handle+0x7000, 4096)
        self.uc.mem_map(0x2dfd000, 4096)
        self.write(self.handle+0x7610, 0x2dfd438)
        self.write(0x2dfd478, 1)
        self.write(0x2dfd488, 0x43160000, 0)
        self.write(0x2dfd498, 0x2800000)
        self.write(0x88d000, self.handle, self.handle+0x128, 0x75823000, 0)
        self.call('set_pref', 0x7f5, 1)
        self.assertEqual(self.call('prepare', 7, 2, 0, 0x289492c), 2656)

    def test_callback_input_rejections_before_output_access(self):
        self.activate()
        for loc, bad, code in (
                (0x88d000, self.handle+1, 1), (0x88d008, 0x75823004, 1),
                (0x88d00c, 1, 1), (0x2ea724c, 2, 1),
                (0x2dfd478, 0, 3), (0x2dfd488, 0x43170000, 3),
                (0x2dfd498, 0x2400000, 3), (video.STATE, 60, 5),
                (video.STATE+36, 0xffffff, 5)):
            old = self.read(loc)
            self.write(loc, bad)
            self.assertEqual(self.call('wrap', 0x88d000, 0x233ebc4), 0xffffffff)
            self.assertEqual(self.read(video.STATE+12), code)
            self.assertEqual(self.read(video.STATE+44), 0)
            self.write(loc, old)
            self.write(video.STATE+12, 0)
        self.uc.reg_write(reg.UC_ARM_REG_C1_C0_2, 0)
        self.assertEqual(self.call('wrap', 0x88d000, 0x233ebc4), 0xffffffff)
        self.assertEqual(self.read(video.STATE+12), 7)
        self.assertEqual(self.read(video.STATE), 0)
        self.call('finish', 0, 1)
        self.assertEqual(self.uc.mem_read(video.LAST, 14).decode('utf-16le'), 'E7 000F')

    def test_abort_without_packets(self):
        self.activate()
        self.assertEqual(self.call('finish', 0, 0), 0)
        self.assertEqual(self.uc.mem_read(video.LAST, 14).decode('utf-16le'), 'E8 000F')
        self.assertEqual(self.read(0x30f3ee8), 16)

    def test_strict_overflow_then_restart(self):
        self.call('set_pref', 0x7f8, 1)
        self.activate(full=True)
        self.uc.mem_map(0x43160000, 0xb0000)
        for row in (0, 1, 743, 1492, 1493):
            self.write(0x705a3000+row*7168+1768*4, 0x20080200, 0x20080200)
        self.uc.mem_write(0x75823000, subprocess.check_output(
            [self.ref, '80', '1', '0', 'random', 'packed']))
        # No callback page is mapped. An attempted implicit DC fallback
        # would therefore fail the test even if it returned an error later.
        self.assertEqual(self.call('wrap', 0x88d000, 0x233ebc4, count=30000000), 0xffffffff)
        self.assertEqual(self.read(video.STATE+12), 2)
        self.assertEqual(self.read(video.STATE), 0)
        self.call('finish', 0, 1)
        self.assertEqual(self.uc.mem_read(video.LAST, 14).decode('utf-16le'), 'E2 000F')
        self.assertEqual(self.read(0x30f3ee8), 16)
        self.call('set_pref', 0x7f8, 0)
        self.assertEqual(self.call('prepare', 7, 2, 0, 0x289492c), 2656)
        self.assertEqual(self.read(video.STATE+12), 0)
        self.assertEqual(self.read(video.STATE+52), 0)

    def test_last_handle_two_packet_callback_and_registers(self):
        # Map only the last 704 KiB slot. The first packet is EX, then use
        # noise to force AUTO to switch to DC with the same track headers.
        self.activate(handle=57, full=True)
        u = self.uc
        storage = 0x43160000+57*0xb0000
        u.mem_map(storage, 0xb0000)
        u.mem_map(0x233e000, 4096)
        self.write(0x233ebc4, 0xe12fff1e)
        for row in (0, 1, 743, 1492, 1493):
            self.write(0x705a3000+row*7168+1768*4, 0x20080200, 0x20080200)
        packets = []

        def capture(machine, pc, size, opaque):
            regs = [machine.reg_read(reg.UC_ARM_REG_R0+i) for i in range(4)]
            self.assertEqual(regs[:2], [0, 0])
            stack = machine.reg_read(reg.UC_ARM_REG_SP)
            self.assertEqual(stack % 8, 0)
            packets.append(regs[2:] + list(struct.unpack('<14I', machine.mem_read(stack, 56))))

        u.hook_add(UC_HOOK_CODE, capture, begin=0x233ebc4, end=0x233ebc4)
        dregs = {reg.UC_ARM_REG_D0+i: (1 << 62)+i for i in range(32)}
        for key, value in dregs.items():
            u.reg_write(key, value)
        headers = None
        for seq, kind in enumerate(('flat', 'random')):
            packed = subprocess.check_output([self.ref, '80', '0', str(seq), kind, 'packed'])
            u.mem_write(0x75823000, packed)
            self.assertEqual(self.call('wrap', 0x88d000, 0x233ebc4, count=30000000), 0)
            self.assertEqual(len(packets), seq+1)
            self.assertEqual({k: u.reg_read(k) for k in dregs}, dregs)
            entry = packets[-1]
            self.assertEqual(entry[:2], [self.handle, 0])
            self.assertEqual(entry[3], 0)
            self.assertEqual(entry[5], 0)
            self.assertEqual(entry[15], 0 if seq else 2)
            self.assertEqual(entry[6], storage+32)
            self.assertEqual(entry[8], entry[6]+entry[12])
            self.assertEqual(entry[2], entry[8]+entry[13])
            self.assertEqual(entry[4], self.read(storage+16))
            self.assertLessEqual(entry[2]+entry[4]-storage, 333666)
            pair = bytes(u.mem_read(entry[6], entry[12]+entry[13]))
            if headers is None:
                headers = pair
            self.assertEqual(pair, headers)
            self.assertEqual((entry[12], entry[13]), (27, 8))
            self.assertEqual(entry[2] - storage, inspect.PACKET_OVERHEAD)
            # Rebuild avcC from the actual guest SPS and PPS, stripping start codes.
            avcc = b'\x01'+pair[5:8]+b'\xff\xe1\x00\x17'+pair[4:27]+b'\x01\x00\x04'+pair[31:]
            self.assertEqual('SHA256:'+hashlib.sha256(avcc).hexdigest(), inspect.AVCC_HASH)
            self.assertEqual(inspect.packet_type(u.mem_read(entry[2], entry[4]), seq),
                             'DC160' if seq else 'EX')
        self.assertEqual(self.read(video.STATE), 2)
        self.assertEqual(self.read(video.STATE+48), 1)
        self.call('finish', 0, 0)
        self.assertEqual(self.uc.mem_read(video.LAST, 14).decode('utf-16le'), 'DC 002F')

    def test_neon_and_scalar_bitstreams(self):
        src, dst = 0x2000000, 0x3000000
        self.uc.mem_map(src, 0xa50000)
        self.uc.mem_map(dst, 0xb0000)
        for kind in ('random', 'zeros', 'ramps'):
            data = subprocess.check_output([self.ref, '80', '2', '0', kind, 'packed'])
            self.assertEqual(len(data), getattr(self, 'frame_bytes', 7168*1494))
            self.uc.mem_write(src, data)
            for rate in ((80, 120, 160) if kind == 'random' else (160,)):
                with self.subTest(pattern=kind, limit=rate):
                    cap = rate*1000000*1001//240000
                    n = self.call('xlab_encode', src, dst, cap, 1, 2, dst+0xa5000, count=10000000)
                    self.assertTrue(64 < n <= cap)
                    data = self.uc.mem_read(dst, n)
                    pos = 32+self.read(dst+8)+self.read(dst+12)
                    while pos < n:
                        size = int.from_bytes(data[pos:pos+4], 'big')
                        self.assertGreaterEqual(size, 2)
                        data[pos:pos+4] = b'\x00\x00\x00\x01'
                        pos += 4+size
                    self.assertEqual(pos, n)
                    reference = subprocess.check_output([self.ref, str(rate), '2', '1', kind])
                    self.assertTrue(data[32:] == reference, 'ARM and scalar bitstreams differ')


class PlayerTable(unittest.TestCase):
    def setUp(self):
        self.raw = b''.join(struct.pack('<HHH', *x) for x in
                           ((640, 480, 0), (320, 240, 1), (1280, 720, 6), (1920, 1080, 7),
                            (2048, 1080, 8), (3840, 2160, 9), (4096, 2160, 10), (65535, 65535, 255)))
        self.address = 0x040bcbc0
        self.dest = video.DISPLAY + 3 * 128

    def test_distinct_size_with_bidirectional_lookup_and_checked_instructions(self):
        # Verify actual preimages, including the conditional MOVW/MOVT, independently.
        app = video.Application.__new__(video.Application)
        app.blocks = {self.address: self.raw, self.dest: bytes(54),
                      0x03f1815c: video.words(0xe30c2bc0, 0xe340240b),
                      0x03f1819c: video.words(0xe30c3bc0, 0xe340340b),
                      0x03f18c64: video.words(0x130c3bc0, 0x1340340b),
                      0x03f18c94: video.words(0xe30c3bc0, 0xe340340b),
                      0x03f1f8e0: video.words(0xe212301f, 0x13a03001, 0xe08332a2, 0xe1a03283),
                      0x03f4699c: video.words(0xe210301f, 0x13a03001, 0xe08332a0, 0xe1a03283),
                      0x01293138: video.words(0xebfd9fd9)}
        originals = app.blocks.copy()
        app.changes = []
        video.player_tables(app, video.CODE)
        modified = dict(app.changes)
        self.assertEqual(len(modified), 18)
        self.assertEqual(modified[self.dest], self.raw[:-6] + struct.pack('<HHH', 2656, 1494, 11)
                         + self.raw[-6:])
        self.assertEqual(modified[0x03f18c64][-1] >> 4, 1)
        self.assertEqual(modified[0x03f18c68][-1] >> 4, 1)
        for key, orig in originals.items():
            with self.subTest(address=hex(key)), self.assertRaises(ValueError):
                app.changes = []
                app.blocks = dict(originals)
                app.blocks[key] = orig[:-1] + bytes([orig[-1] ^ 1])
                video.player_tables(app, video.CODE)


class SingleSlice:
    setUp = SessionMachine.setUp
    call = SessionMachine.call
    write = SessionMachine.write
    read = SessionMachine.read
    test_neon_and_scalar_bitstreams = SessionMachine.test_neon_and_scalar_bitstreams

    @classmethod
    def setUpClass(cls):
        tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        folder = Path(tmp.name)
        cls.code, cls.symbols = video.compile_code(folder, fhd=cls.fhd, playback=not cls.fhd)
        cls.ui, _ = video.compile_code(folder, True, fhd=cls.fhd)
        cls.ref = folder/'host'
        flags = ['-DXLAB_VIDEO_SINGLE']
        if cls.fhd:
            flags.append('-DXLAB_VIDEO_FHD')
        subprocess.run([video.utility('clang'), '-O3', '-std=c11', *flags,
                        ROOT/'xlab/video/test_vectors.c', '-o', cls.ref], check=True)


@unittest.skipUnless(Uc, 'needs Unicorn, Clang, LLD and LLVM')
class FHDMachine(SingleSlice, unittest.TestCase):
    fhd = True
    frame_bytes = 6144 * 1080

    def test_no_large_picture_readback(self):
        self.assertNotIn('playback_pitch', self.symbols)


@unittest.skipUnless(Uc, 'needs Unicorn, Clang, LLD and LLVM')
class V12Machine(SingleSlice, unittest.TestCase):
    fhd = False

    def test_pitch_guard(self):
        address = 0x885000
        descriptor = [3, 2655, 1495, 10624]
        for replace in (None, 0, 1, 2, 3):
            with self.subTest(replace=replace):
                values = descriptor.copy()
                if replace is not None:
                    values[replace] += 1
                self.write(address + 0x10, *values[:3])
                self.write(address + 0xf0, values[3])
                old = self.uc.mem_read(address, 0x100)
                self.assertEqual(self.call('playback_pitch', address, stop=0x011fb0a4), address)
                if replace is None:
                    old[0xf0:0xf4] = video.words(10752)
                self.assertEqual(self.uc.mem_read(address, 0x100), old)

    def test_pitch_in_both_decoded_surfaces(self):
        # Isolate the two four-instruction width calculations in Unicorn.
        class Collect:
            def __init__(self):
                self.words = {}

            def add(self, address, blob, previous=None):
                self.words[address] = blob

            def read(self, address, size):
                return table.raw
        table = PlayerTable()
        table.setUp()
        edits = Collect()
        video.player_tables(edits, video.CODE)
        for site, source in ((0x03f1f8e0, reg.UC_ARM_REG_R2), (0x03f4699c, reg.UC_ARM_REG_R0)):
            self.uc.mem_map(site & ~4095, 4096)
            self.uc.mem_write(site, b''.join(edits.words[site + n*4] for n in range(4)))
            for width in (320, 640, 1280, 1920, 2048, 2655, 2656, 2657, 3840, 4096):
                with self.subTest(site=hex(site), width=width):
                    self.uc.reg_write(source, width)
                    self.uc.emu_start(site, site+16)
                    pitch = 2688 if width == 2656 else (width+31) & ~31
                    self.assertEqual(self.uc.reg_read(reg.UC_ARM_REG_R3), pitch)
