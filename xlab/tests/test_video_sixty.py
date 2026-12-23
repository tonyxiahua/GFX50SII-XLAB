"""Integer 60p must mean 120 successive pictures in 2.000 seconds."""
from pathlib import Path
import json
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_video_uhd as base
import replay

video = base.video


class Movie60(unittest.TestCase):
    def test_integer_60_is_an_extra_mode_and_fhd_remains(self):
        app = base.MovieMenu()
        video.menu_records(app, sixty=True)
        blob = app.out[video.TEXT]

        def get(addr, count):
            return struct.unpack_from('<%dI' % count, blob, addr-video.TEXT)

        items, = struct.unpack('<I', app.out[0x1519088])
        key, ptr = get(items, 2)
        self.assertEqual(key, 7)
        style, setting, stride, zero, owner, values, labels, tag = get(ptr, 8)
        self.assertEqual((style, setting, stride, zero, owner, tag), (0x65, 0x407, 8, 0, 0x1519074, 0x1ba))
        ids = (14,) + base.UHD + (50,) + base.FHD + (0x7ffffffe,)
        self.assertEqual(get(values, 2*len(ids)), tuple(v for n in ids for v in (n, 0)))
        self.assertEqual(video.words(*get(labels+6*48, 48)), app.fhd)
        self.assertIn((video.FHD_BADGE+' 1080/60P').encode('utf-16le'), blob)
        self.assertIn((video.UHD_BADGE+' 2160/60P').encode('utf-16le'), blob)
        self.assertEqual(app.out[video.PREFS], video.words(0, 2, 0, 0, 0))

    def test_ten_native_options_keep_original_starting_row(self):
        initial, _ = replay.run.movie_ready(setup_delay=2700)
        up = replay.run.buttons('u', 0)[0]['adc']
        for label, moves in zip(('60', '29.97', '25', '24', '23.98', None), (6, 5, 4, 3, 2, 1)):
            acts, at, _ = replay.schedule(160, 2, 'ex', False, False, False,
                                          uhd=label, sixty=True, fhd60=label is None)
            self.assertEqual(acts[:len(initial)], initial)
            self.assertEqual(sum(e.get('adc') == up for e in acts[len(initial):] if e['at_ms'] < at), moves)

    def test_read_last_take_only_after_recording_and_returning_to_menu(self):
        previous, at, end = replay.schedule(160, 2, 'ex', False, True, False, uhd='60', sixty=True)
        actions, ready, stop = replay.schedule(160, 2, 'ex', False, True, False, uhd='60', sixty=True,
                                               last_take=True)
        self.assertEqual(at, ready)
        self.assertEqual(actions[:len(previous)], previous)
        self.assertEqual(actions[len(previous):], replay.run.buttons('d'*18 + '...', end, 1250))
        self.assertGreater(stop, actions[-1]['at_ms'])

    def test_combined_replay_allows_the_emulator_to_flush_its_card(self):
        import playback
        from unittest.mock import patch
        with patch.object(playback.subprocess, 'Popen') as popen, patch.object(playback.run, 'replay') as guest:
            worker = popen.return_value.__enter__.return_value
            worker.wait.return_value = 0
            for seconds in (600, 1200):
                cmd = ['boot', '--seconds', '226.1', '--wall-seconds', str(seconds)]
                playback.run_guest(cmd, None, {}, 'decoder')
                self.assertEqual(guest.call_args.kwargs['timeout'], seconds + 30)
                self.assertEqual(guest.call_args.args[0], cmd)
                self.assertEqual(cmd[2], '226.1')

    def test_per_picture_budget_and_declared_cadence(self):
        inspector = base.card.inspect
        self.assertIn(60, inspector.movie.UHD_RATES)
        self.assertIn(60, inspector.UHD_AVCC)
        for limit, expected in ((80, 166666), (120, 250000), (160, 333333)):
            self.assertEqual(inspector.packet_budget(60, limit), expected)
            self.assertEqual(inspector.packet_budget(inspector.movie.RATE, limit),
                             limit * 1000000 * 1001 // 240000)
        self.assertEqual(inspector.packet_budget(60, None), 333333)


@unittest.skipUnless(base.card.Uc, 'requires Unicorn and LLVM')
class FastCodec(unittest.TestCase):
    setUp = base.UHDCodec.setUp
    call = base.UHDCodec.call
    read = base.UHDCodec.read
    write = base.UHDCodec.write
    encode = base.UHDCodec.encode
    ui = base.UHDCodec.ui
    size, source, output = base.UHDCodec.size, base.UHDCodec.source, base.UHDCodec.output

    @classmethod
    def setUpClass(cls):
        tmp = base.tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.code, cls.symbols = video.compile_code(Path(tmp.name), sixty=True)
        cls.host = Path(tmp.name) / 'host'
        base.subprocess.run([video.utility('clang'), '-O3', '-std=c11', '-Wall', '-Werror',
                             '-DXLAB_VIDEO_SIXTY', video.HERE/'test_uhd.c', '-o', cls.host], check=True)

    def test_fhd_last_band_padding_and_repeated_rows_with_escapes(self):
        # 1080 ends halfway through a coded band. Extra page guards
        # catch reads from the nominal 2160p surface on this path.
        u = self.uc
        src, out = self.source, self.output
        field = bytearray(b'\x00\x02\x08\x20'*(6144*1080//4))
        field[:1024] = bytes(1024)
        field[6144*16+128:6144*16+192] = bytes(64)
        field[1079*6144+5119] ^= 7
        u.mem_map(src, len(field))
        u.mem_map(out, 0xb0000)
        packet = b'\x55'*0xb0000
        u.mem_write(out, packet)
        u.mem_write(src, bytes(field))
        self.write(video.STATE+56, 6, 2)
        n = self.call('xlab_encode', src, out, 333333, 0, 0, out+0xa5000, count=16000000)
        self.assertTrue(64 < n <= 333333)
        actual = bytes(u.mem_read(out, n))
        self.assertEqual(u.mem_read(out+333333, 0xa5000-333333), packet[333333:0xa5000])
        expected = base.subprocess.check_output([self.host, '0', '333333', '6', '1920'], input=field)
        self.assertEqual(actual, expected)
        self.assertEqual(sum(struct.unpack_from('<III', actual, 20)), 120*68)
        start = 32+sum(struct.unpack_from('<II', actual, 8))
        self.assertEqual(int.from_bytes(actual[start:start+4], 'big'), len(actual)-start-4)
        if base.shutil.which('ffmpeg'):
            stream = actual[32:start]+b'\0\0\0\1'+actual[start+4:]
            decoded = base.subprocess.check_output(['ffmpeg', '-v', 'error', '-xerror',
                '-f', 'h264', '-i', 'pipe:0', '-pix_fmt', '+yuv422p10le',
                '-c:v', 'rawvideo', '-threads', '1', '-f', 'rawvideo', 'pipe:1'], input=stream)
            self.assertEqual(len(decoded), 1920*1080*4)
            # Keep zeros. A v210 re-encode would clamp them to code 4.
            planes = [bytearray(b'\0\x02'*(stride*1080)) for stride in (1920, 960, 960)]
            for row, start_word, stop in ((0, 0, 256), (16, 32, 48), (1079, 1279, 1280)):
                for word in range(start_word, stop):
                    value, = struct.unpack_from('<I', field, row*6144 + 4*word)
                    for k in range(3):
                        i = word*3+k
                        plane = 0 if i % 2 else 1 + (i % 4)//2
                        index = row*1920+i//2 if not plane else row*960+i//4
                        struct.pack_into('<H', planes[plane], 2*index, (value >> (10*k)) & 1023)
            self.assertEqual(decoded, b''.join(planes))

    def test_packed_band_stops_on_every_row_and_preserves_arm_state(self):
        # Place the final group at a guard page boundary. Changing only
        # the predictor or last row must also break the closed cycle.
        u, reg = self.uc, base.reg
        u.mem_map(self.source, 17*4096)
        start = self.source + 4096 - 3*128
        kept = [reg.UC_ARM_REG_R4+i for i in range(8)] + [reg.UC_ARM_REG_D8+i for i in range(8)]
        for i, r in enumerate(kept):
            u.reg_write(r, 0x12450000+i)
        for qc in (0, 1 << 27):
            u.reg_write(reg.UC_ARM_REG_FPSCR, qc)
            self.assertEqual(self.call('match_bands', start, 4096, 3), 9)
            for row in range(17):
                for group in range(3):
                    for offset in (0, 15, 16, 63, 64, 127):
                        pos = start + row*4096 + group*128 + offset
                        u.mem_write(pos, b'\x01')
                        self.assertEqual(self.call('match_bands', start, 4096, 3), group*3)
                        u.mem_write(pos, b'\x00')
                        self.assertEqual(u.reg_read(reg.UC_ARM_REG_FPSCR), qc)
        for i, r in enumerate(kept):
            self.assertEqual(u.reg_read(r), 0x12450000+i)

    def test_long_predictor_runs_match_scalar(self):
        import unicorn
        instructions = [0]

        def block(_engine, _pc, size, _opaque):
            instructions[0] += size//4

        hook = self.uc.hook_add(unicorn.UC_HOOK_BLOCK, block)
        field = bytearray(b'\x00\x02\x08\x20' * (self.size//4))
        raw = self.encode(field, 0, 333333, clock=6, qc=1 << 27)
        self.assertEqual(raw[:4], b'G422')
        self.uc.hook_del(hook)
        self.assertLess(instructions[0], 2000000)
        for line, word in ((0, 31), (15, 32), (16, 2351), (49, 1599), (1551, 0), (2159, 2559)):
            field[line * 10240 + word * 4 + 1] ^= 0x04
        self.assertTrue(self.encode(field, 0, 250000, clock=6))
        self.assertFalse(self.encode(field, 1, 333333, clock=6))


class CaptureClock(unittest.TestCase):
    def fixture(self, count=120):
        ids = range(count)
        ticks = [5400000000 + i*900000 for i in ids]
        dma = [[450+i, t, 0x705a3000+(i%4)*0x1600000] for i, t in enumerate(ticks)]
        reads = [[t+500000, a, a+0x5800000] for _, t, a in dma]
        submits = [t+550000 for t in ticks]
        irqs = [dict(pc=0x11bd2a0, tick=t+120) for t in ticks]
        return dict(capture60=dma, read60=reads, watch_pcs=irqs), submits

    def test_cannot_pass_by_retiming_a_slower_sensor(self):
        trace, submits = self.fixture()
        proof = replay.capture_clock(trace, submits, 450, 569)
        self.assertEqual(proof['source_period_ticks'], 900000)
        self.assertEqual(proof['capture_seconds'], 2)
        self.assertEqual(proof['unique_sources'], 120)
        for key, n, field, delta in (('capture60', 80, 0, 1), ('capture60', 40, 1, 900),
                                     ('read60', 80, 1, 1), ('read60', 4, 2, 1),
                                     ('read60', 40, 0, 4*900000)):
            trace, submits = self.fixture()
            trace[key][n][field] += delta
            with self.assertRaises(ValueError):
                replay.capture_clock(trace, submits, 450, 569)
        with self.assertRaises(ValueError):
            replay.capture_clock(self.fixture()[0], submits, 450, 509)

    def test_fractional_input_must_drift_before_the_rejection(self):
        captures = [[512+i, 93000+900900*i, 0x705a3000+(i%4)*0x1600000] for i in range(64)]
        reads = [[tick+9000, p, p+0x5800000] for _, tick, p in captures]
        trace = dict(drift60=captures, read60=reads[:63],
                     watch_pcs=[dict(pc=0x11bd2a0, tick=tick+100) for _, tick, _ in captures])
        submits = [t+12000 for t, _, _ in reads[:62]]
        self.assertEqual(replay.drift_clock(trace, submits)['drift_ticks'], 54900)
        # A queued encoder request may encounter the sticky fault on
        # picture 60 when the *61st* capture has just crossed 1 ms.
        queued = dict(trace, read60=reads[:61], watch_pcs=[i.copy() for i in trace['watch_pcs']])
        queued['watch_pcs'][60]['tick'] += 190
        early = submits[:59]+[submits[60]]
        self.assertEqual(replay.drift_clock(queued, early)['measured_transfers'], 61)
        queued['watch_pcs'][60]['tick'] -= 190
        with self.assertRaises(ValueError):
            replay.drift_clock(queued, early)
        for bad in (submits[:2], submits[:60], submits+[submits[-1]]*2):
            with self.assertRaises(ValueError):
                replay.drift_clock(trace, bad)
        for tag, i, j, value in [('drift60', 0, 1, 92999), ('drift60', 10, 0, 521),
                                 ('read60', 2, 1, 0), ('read60', 7, 0, submits[7]+1)]:
            bad = {k: [r.copy() for r in v] for k, v in trace.items()}
            bad[tag][i][j] = value
            with self.assertRaises(ValueError):
                replay.drift_clock(bad, submits)

    def test_uhd_must_never_read_returned_standby_frames(self):
        start, end = 123, 1000
        events = [dict(tick=start, pc=0x2341040), dict(tick=end, pc=0x233e0a4)]
        stock = 0x705a3000
        previous = stock + 3*0x1600000
        self.assertEqual(replay.check_standby([], events), {})
        valid = [[102, 1100, previous, stock], [103, 901100, stock, stock+0x72c000]]
        self.assertEqual(replay.check_standby(valid, events)['standby_frames'], 2)
        transition = [valid[0], [103, 901100, stock, stock+0x1600000],
                      [104, 1801100, stock+0x1600000, stock+2*0x1600000]]
        self.assertEqual(replay.check_standby(transition, events)['standby_frames'], 3)
        for row, field, value in [(1, 2, previous), (1, 3, stock+4*0x1600000),
                                  (2, 2, stock+8), (2, 1, 1801101), (2, 0, 106)]:
            bad = [r.copy() for r in transition]
            bad[row][field] = value
            with self.assertRaises(ValueError):
                replay.check_standby(bad, events)
        for i, j, v in [(0, 1, 122), (0, 1, 456), (0, 1, end), (1, 1, 1100),
                        (0, 2, previous+8), (0, 3, stock+8), (0, 3, 0x77863000),
                        (1, 0, 101)]:
            bad = [r.copy() for r in valid]
            bad[i][j] = v
            with self.assertRaises(ValueError):
                replay.check_standby(bad, events)
        pair = events + [dict(tick=901099, pc=0x2341040), dict(tick=902000, pc=0x233e0a4)]
        with self.assertRaises(ValueError):
            replay.check_standby(valid, pair)
        self.assertEqual(replay.check_standby(valid[:1], pair)['standby_frames'], 1)

    def test_one_pending_resize_has_to_follow_the_last_picture(self):
        trace, submits = self.fixture(121)
        self.assertEqual(replay.capture_clock(trace, submits[:120], 450, 569,
                                              trailing=1)['movdc_interrupts'], 120)
        for key, i, field, change in (('capture60', 120, 1, -1), ('read60', 120, 2, 64),
                                      ('read60', 120, 0, -900000), ('read60', 120, 1, 64)):
            trace, submits = self.fixture(121)
            trace[key][i][field] += change
            with self.assertRaises(ValueError):
                replay.capture_clock(trace, submits[:120], 450, 569, trailing=1)
        trace, submits = self.fixture()
        trace['watch_pcs'][77]['tick'] += 900000
        with self.assertRaises(ValueError):
            replay.capture_clock(trace, submits, 450, 569)

    def test_close_keeps_the_next_take_out_of_a_draining_queue(self):
        trace, submits = self.fixture(122)
        start = trace['capture60'][0][1]-1000
        finish = submits[-1] + 1000
        events = [dict(pc=0x2341040, tick=start), dict(pc=0x233e0a4, tick=finish)]
        submitted = [dict(tick=t) for t in submits[:121]]
        reads = trace['read60']
        shifts = 400000000
        windows = replay.capture_windows(
            events + [dict(e, tick=e['tick']+shifts) for e in events],
            submitted + [dict(tick=e['tick']+shifts) for e in submitted[:120]],
            reads + [[t+shifts, src, dst] for t, src, dst in reads[:120]], 120, 2)
        self.assertEqual(windows[1]['first_resize'], 122)
        self.assertEqual(windows[1]['first_submit'], 121)
        for arrivals, attempts in ((reads, submitted[:119]), (reads[:120], submitted),
                                   (reads, submitted + [submitted[-1]] * 4), (reads, submitted[1:])):
            with self.assertRaises(ValueError):
                replay.capture_windows(events, attempts, arrivals, 120, 1)

    def test_early_close_is_not_a_draining_queue(self):
        trace, ticks = self.fixture(364)
        events = [dict(pc=0x2341040, tick=trace['capture60'][0][1]-1000),
                  dict(pc=0x233e0a4, tick=ticks[-1]+1000)]
        submitted = [dict(tick=t) for t in ticks[:363]]
        with self.assertRaisesRegex(ValueError, 'closed early: 363 submissions, 364 resizes, 600'):
            replay.capture_windows(events, submitted, trace['read60'], 600, 1)
        with self.assertRaisesRegex(ValueError, 'Invalid number of trailing jobs'):
            replay.capture_windows(events, submitted, trace['read60'], 360, 1)

    def test_non_contiguous_sources_or_late_overwrite(self):
        trace, submits = self.fixture()
        trace['capture60'][22][2] = trace['capture60'][21][2]
        with self.assertRaises(ValueError):
            replay.capture_clock(trace, submits, 450, 569)
        trace, submits = self.fixture()
        trace['read60'][30][0] += 150000
        with self.assertRaises(ValueError):
            replay.capture_clock(trace, submits, 450, 569)


@unittest.skipUnless(base.card.Uc, 'requires Unicorn and LLVM')
class GuestClock(unittest.TestCase):
    setUp = base.UHDMachine.setUp
    call = base.UHDMachine.call
    read = base.UHDMachine.read
    write = base.UHDMachine.write

    @classmethod
    def setUpClass(cls):
        tmp = base.tempfile.TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.code, cls.symbols = video.compile_code(Path(tmp.name), sixty=True)
        cls.ui, symbols = video.compile_code(Path(tmp.name), True, sixty=True)
        cls.symbols.update(symbols)

    def test_final_timecode_conversion_uses_recorded_row_after_close(self):
        # The stock switch subtracts one from the incoming timing ID before
        # dispatch. Row 06 still owns the last REC RUN conversion after the
        # live selection has returned to 04. 120 pictures must mean 2 seconds.
        self.uc.mem_map(0x2331000, 4096)
        for active in (0, 1, 2):
            self.write(video.STATE+60, active)
            for row, labels in ((6, 60), (4, 30)):
                rate = self.call('clock_counter', row-1, stop=0x2331858)
                self.assertEqual(rate, labels)
                self.assertEqual(120 // rate, 2 if row == 6 else 4)

    def test_only_one_queued_uhd_job_is_excluded_from_rec_run(self):
        # The native counter supplies the next label and the last label of
        # the 24-hour clock. Compensate at most once, even at midnight.
        self.uc.mem_map(0x2336000, 4096)
        ctx = 0x870000
        last = 24 * 3600 * 60 - 1
        for row, drained, label, wanted in ((6, 1, 121, 120), (6, 0, 120, 120),
                                            (6, 1, 0, last), (4, 1, 60, 60)):
            self.write(video.STATE+88, drained)
            self.uc.mem_write(ctx+0xfa6, bytes([row]))
            self.assertEqual(self.call('close_label', label, 0, ctx, last, stop=0x23364d8), wanted)
            self.assertEqual(self.read(ctx+0xf98), wanted)
            self.assertEqual(self.read(video.STATE+88), 0)
            self.assertEqual(self.call('close_label', 240, 0, ctx, last, stop=0x23364d8), 240)

    def test_uhd_cache_lines_fit_after_both_rings(self):
        start = 0x705a3000 + 8 * 0x1600000
        count = 10240 * 2160 // 64
        size = count * 4
        self.assertLessEqual(start + 4 * size, 0x7bc63000)
        self.uc.mem_map(start, size * 4)
        for i in range(4):
            source = 0x75da3000 + i * 0x1600000
            addr = start + i * size
            self.call('line_map', addr, source, count=620000)
            actual = bytes(self.uc.mem_read(addr, size))
            self.assertEqual(actual, struct.pack('<%dI' % count, *range(source, source+64*count, 64)))
            # The fourth list ends at an unmapped page to catch a stray LDM.
            self.assertEqual(self.call('line_read', addr, count=400000), addr + size)

    def test_sixty_lifecycle_switches_sizes_and_restores_rate_on_abort(self):
        base.card.SessionMachine.stock(self)
        for page in (0x2894000, 0x1b19000, 0x12d1000, 0x2341000):
            self.uc.mem_map(page, 4096)
        # Stub the native rate getter and the inactive close callback.
        self.write(0x12d1578, 0xe59f3004, 0xe5d30000, 0xe12fff1e, 0x1b19aa2)
        self.write(0x2341288, 0xe3a0002a, 0xe12fff1e)
        self.write(0x1b19aa0, 0x0404abcd)
        row = 0x2894aac
        self.write(row, 0x6020700, 6000 << 16)
        self.write(row+44, 60000, 1000, 60, 48000)
        self.uc.mem_map(0x7b5a3000, 4 * 345600 * 4)
        for choice, w, h, pitch, col in ((50, 1920, 1080, 6144, 1278), (14, 3840, 2160, 10240, 2558)):
            for i in range(8):
                for y in (0, 1, 743, h-2, h-1):
                    a = (0x705a3000+0x1600000*i+y*pitch+col*4) & ~4095
                    if not any(lo <= a <= hi for lo, hi, _ in self.uc.mem_regions()):
                        self.uc.mem_map(a, 4096)
            for k, seconds in enumerate((2, 5, 10)):
                self.write(video.PREFS, choice, k, k, 0)
                self.assertEqual(self.call('enter_sixty'), 6)
                self.assertEqual(self.read(0x1b19aa0), 0x0606abcd)
                self.assertEqual(self.read(video.STATE+60), 1 + int(choice == 50))
                self.assertEqual(self.call('prepare', 7, 2, 0, row, count=2300000), w)
                self.assertEqual(self.call('height', 7, 2), h)
                self.assertEqual(self.read(video.STATE+68), seconds*60)
                self.assertEqual(self.read(video.STATE+36), (166666, 250000, 333333)[k])
                for i in range(8):
                    addr = video.UHD_POOLS + 0x210 + i*48 + 28
                    self.assertEqual([self.read(addr+j) for j in (0, 4, 8)], [pitch, pitch, (h+15)&~15])
                self.assertEqual(self.call('finish', 0, 1), 0)
                self.assertEqual(self.read(video.STATE+60), 0)
                self.assertEqual(self.read(0x1b19aa0), 0x0404abcd)
                self.assertEqual(self.read(0x30f3ee8), 16)
            self.assertEqual(self.call('enter_sixty'), 6)
            self.assertEqual(self.call('finish', 0, 1), 42)
            self.assertEqual(self.read(0x1b19aa0), 0x0404abcd)
            self.assertEqual(self.read(video.STATE+60), 0)
            self.assertEqual(self.call('enter_sixty'), 6)
            self.assertEqual(self.call('prepare', 7, 2, 0, row+192), 1920)
            self.assertEqual(self.read(0x1b19aa0), 0x0404abcd)
            self.assertEqual(self.read(video.STATE+64), 0)
        self.write(video.PREFS, 0)
        self.assertEqual(self.call('enter_sixty'), 4)
        self.assertEqual(self.read(0x1b19aa0), 0x0404abcd)

    def test_live_badge_and_player_rate_have_separate_scopes(self):
        self.uc.mem_map(0x382e000, 4096)
        self.uc.mem_map(0x3f18000, 4096)
        # Stand-in for the original predicate on the unmodified branch.
        self.write(0x382e258, 0xe3a0002a, 0xe49db004, 0xe12fff1e)
        self.write(0x3f180f8, 0x03a00001, 0x13a00000, 0xe12fff1e)
        for choice in (14, 50, 56, 65, 0):
            self.write(video.PREFS, choice)
            for key in (6000, 5994, 5000, 2997, 2400):
                expected = int(key == 6000) if choice in (14, 50) else 42
                self.assertEqual(self.call('live_rate', key), expected)
                self.assertEqual(self.call('player_rate', key), int(key in (5994, 6000)))

    def test_capture_clock_follows_movdc0_even_when_the_encoder_is_queued(self):
        for page in (0xfff3c000, 0xfff72000, 0x11bd000):
            self.uc.mem_map(page, 4096)
        timer = 0xfff3c300
        self.write(timer, 0x82)
        self.write(video.STATE+56, 6, 1, 1, 120)
        def stamp(ticks, fmt=0x101):
            self.write(0xfff72008, fmt)
            self.write(timer+0x18, (1250-ticks) % 900900, 900899)
            self.write(timer+0x48, (470000-ticks) % 540000, 539999)
            self.call('capture_irq', 0, stop=0x11bd2a4)
            return (self.read(video.STATE+80), self.read(video.STATE+84))

        self.assertEqual(stamp(0, 0x100), (0, 0))
        for i in range(120):
            self.assertEqual(stamp(i*900000+17*(i%5)), (i+1, 0))
        self.assertEqual(stamp(120*900000), (121, 0))
        self.assertEqual(stamp(121*900000), (121, 0))
        # A new FHD take has no UHD queue allowance.
        self.write(video.STATE+60, 2)
        self.write(video.STATE+80, 120, 0)
        self.assertEqual(stamp(120*900000), (120, 0))
        self.write(video.STATE+80, 0, 0)
        self.assertEqual(stamp(0), (1, 0))
        self.assertEqual(stamp(1801800), (1, 1))
        self.assertEqual(stamp(2700000), (1, 1))

        # A 60000/1001 source slips 900 ticks per picture. It is inside
        # the phase tolerance at index 60, then falls outside at index 61.
        # Simulate all 120 IRQs, including the ones after the latched error.
        self.write(video.STATE+80, 0, 0)
        for i in range(120):
            self.assertEqual(stamp(i*900900), (i+1, 0) if i <= 60 else (61, 1))
        for row, active in ((4, 1), (6, 0)):
            self.write(video.STATE+56, row, 1, active)
            self.write(video.STATE+80, 0, 0)
            self.assertEqual(stamp(0), (0, 0))

    def test_elapsed_time_not_only_muxed_duration(self):
        timer = 0xfff3c300
        self.uc.mem_map(0xfff3c000, 4096)
        self.write(timer, 0x82)

        def stamp(i, ticks):
            self.write(timer+0x18, (1250-ticks) % 900900, 900899)
            self.write(timer+0x48, (470000-ticks) % 540000, 539999)
            return self.call('on_time', i)

        for i in range(600):
            self.assertEqual(stamp(i, i*900000+(i%4)*1000), 1)
        for bad in (450000, 1801800, 1800000, 3600000):
            self.assertEqual(stamp(0, 0), 1)
            self.assertEqual(stamp(1, bad), 0)
        self.assertEqual(stamp(0, 0), 1)
        self.assertEqual(stamp(115, 115*900900), 0)
        self.write(timer, 0x80)
        self.assertEqual(stamp(0, 0), 0)
        self.write(timer, 0x82)
        self.write(timer+0x1c, 900000)
        self.assertEqual(self.call('on_time', 0), 0)

    def test_integer_options_use_a_volatile_flag(self):
        u, r = self.uc, base.reg
        for page in (0x215a000, 0x2165000, 0x216d000):
            u.mem_map(page, 4096)
        # Get returns 56. Set and validation return the translated R1.
        self.write(0x2165ccc, 0xe3a00038, 0xe12fff1e)
        for addr in (0x215a348, 0x216d50c):
            self.write(addr, 0xe1a00001, 0xe12fff1e)
        for choice in (14, 50):
            self.assertEqual(self.call('set_mode', 0x407, choice), 56)
            self.assertEqual(self.call('valid_mode', 0x407, choice), 56)
            self.assertEqual(self.read(video.PREFS), choice)
            self.assertEqual(self.call('get_mode', 0x407), choice)
            u.reg_write(r.UC_ARM_REG_R5, 0x16)
            self.call('transaction', 0x407)
            self.call('set_mode', 0x407, 56)
            self.assertEqual(self.read(video.PREFS), 0)
            u.reg_write(r.UC_ARM_REG_R5, 0x17)
            self.assertEqual(self.call('transaction', 0x407), choice)


class FieldAcceptance(unittest.TestCase):
    def test_repeat_check_uses_decoded_pixels(self):
        from unittest.mock import patch
        inspector = base.card.inspect
        rows = ['#tb 0: 1/60'] + [f'0,{i},{i},1,8294400,{letter*64}' for i, letter in enumerate('abcb')]
        with patch.object(inspector.subprocess, 'check_output', return_value='\n'.join(rows).encode()) as decoder:
            out = inspector.picture_check(Path('test.mov'), dict(frames=4, width=1920, height=1080))
        command = decoder.call_args[0][0]
        self.assertIn('+yuv422p10le', command)
        self.assertIn('passthrough', command)
        self.assertIn('framehash', command)
        self.assertEqual(out, dict(unique=3, repeated=[4]))
        for broken in (rows[:-1], rows + rows[-1:], rows[:2]+rows[2:3]*3):
            with patch.object(inspector.subprocess, 'check_output', return_value='\n'.join(broken).encode()):
                with self.assertRaises(ValueError):
                    inspector.picture_check(Path('test.mov'), dict(frames=4, width=1920, height=1080))

    def test_rejected_card_cannot_be_counted_as_a_recording(self):
        from tempfile import TemporaryDirectory
        from unittest.mock import patch
        with TemporaryDirectory() as d:
            where = Path(d)
            card = where/'private.img'
            card.write_bytes(b'test')
            with patch.object(replay.movie_card, 'movies_from_card') as movies:
                movies.return_value = [('DCIM/100_FUJI/DSCF0001.MOV', b'partial')]
                result = replay.rejected_card(card, where, 1)
                self.assertEqual(result, {'saved': [dict(sha256=video.sha(b'partial'), bytes=7)]})
                self.assertEqual((where/'stopped-DSCF0001.MOV').read_bytes(), b'partial')
                self.assertFalse((where/'DSCF0001.MOV').exists())
                self.assertNotIn('recordings', result)
                self.assertFalse((where/'report.json').exists())
                movies.side_effect = ValueError('Empty or oversized MOV')
                self.assertEqual(replay.rejected_card(card, where, 1),
                                 {'saved': [], 'error': 'Empty or oversized MOV'})
                self.assertEqual(card.read_bytes(), b'test')

    def test_short_mov_is_not_a_complete_sixty_trial(self):
        inspector = base.card.inspect
        for n in (60, 61, 62, 119, 120, 121, 300, 599, 600):
            data = dict(fps='60', frames=n, seconds=round(n/60, 6), pcm_samples=n*800, timecodes=n,
                        slices={'EX': n}, picture_check=dict(unique=n, repeated=[]), fhd_422=True)
            self.assertEqual(inspector.sixty_duration(data)['complete'], n in (120, 300, 600))
            self.assertEqual(inspector.sixty_duration(data, 2)['complete'], n == 120)
            self.assertEqual(inspector.sixty_duration(data, 5)['complete'], n == 300)
            self.assertEqual(inspector.sixty_duration(data, 10)['complete'], n == 600)
        for change in (dict(fps='60000/1001'), dict(pcm_samples=0), dict(timecodes=599),
                       dict(seconds=10.01), dict(slices={'EX': 599}), dict(fhd_422=False)):
            self.assertFalse(inspector.sixty_duration(dict(data, **change))['complete'])

    def test_only_two_seconds_at_sixty_is_a_sixty_trial(self):
        inspector = base.card.inspect
        off = dict(source='unverified', sha256='a', fhd_baseline=True)
        for fhd in (True, False):
            original = dict(source='unverified', sha256='b', fhd_baseline=False, uhd_422=not fhd,
                            fhd_422=fhd, frames=120, fps='60', slices={'EX': 120}, peak_video_bytes=200000,
                            pcm_samples=96000, timecodes=120, seconds=2.0,
                            picture_check=dict(unique=120, repeated=[]))
            def check(**diff):
                return inspector.first_trial([off, dict(original, **diff)], fhd=fhd, uhd=not fhd,
                                             sixty=True)['files_match']
            self.assertTrue(check())
            self.assertFalse(check(fps='30000/1001', frames=60, slices={'EX': 60}))
            self.assertFalse(check(fps='60000/1001'))
            self.assertFalse(check(frames=60, seconds=1.0))
            self.assertFalse(check(slices={'DC160': 120}))
            self.assertFalse(check(peak_video_bytes=333300))
            self.assertFalse(check(pcm_samples=96001))
            self.assertFalse(check(timecodes=119))
            self.assertFalse(check(picture_check=None))
            self.assertFalse(check(picture_check=dict(unique=60, repeated=[2, 4, 6])))
            self.assertFalse(check(source='known_simulator'))


class SimulationProof(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        ref = base.check_menu.SIXTY_REFERENCE
        cls.proof = json.loads(ref.read_bytes())
        cls.initial = json.loads(ref.with_name('movie-r23-sixty-initial.json').read_bytes())

    def test_menu_is_bound_to_the_actual_build(self):
        p = self.proof
        self.assertIs(p['hardware_verified'], False)
        self.assertEqual(p['zip_sha256'], base.card.check_card.VIDEO_SIXTY_ZIP_SHA)
        self.assertEqual(p['build']['files'], {k: v[1] for k, v in base.card.check_card.VIDEO_SIXTY_FILES.items()})
        self.assertLessEqual(p['build']['packed_bytes'], p['build']['capacity'])
        self.assertLessEqual(p['build']['pool_bytes'], 337756)
        root = base.card.ROOT/'mac-emulator'
        pins = json.loads((root/'pin.json').read_bytes())
        self.assertEqual(p['emulator']['patch'], pins['sixty_patch_sha256'])
        self.assertEqual(video.sha((root/'patches/gfx50s2-sixty.patch').read_bytes()), p['emulator']['patch'])
        screens = p['menu_screens']
        for prefix in ('fhd', 'uhd'):
            for rate in ('60', '30', '25', '24', '2398'):
                view = screens[prefix+rate]
                self.assertEqual(len(view['choices']), 8)
                self.assertEqual(sum(n > 400 for n in view['option_pixels']), 8)
        self.assertEqual(screens['canceltohd']['screen_sha256'], screens['fhd30']['screen_sha256'])
        self.assertEqual(len(screens['format']['choices']), 1)
        self.assertEqual(len(screens['duration']['choices']), 3)

    def test_sixty_from_source_through_full_precision_decode(self):
        known = base.card.inspect.movie.simulator_hashes()
        p = self.proof
        self.assertTrue(set(p['other_simulator_sha256']) <= known)
        for item in p['recordings'].values():
            self.assertIn(item['sha256'], known)
            if item['fps'] != '60':
                continue
            with self.subTest(width=item['width'], n=item['frames']):
                n = item['frames']
                cap = item['capture']
                self.assertEqual(n, item['seconds'] * 60)
                self.assertEqual(cap['source_period_ticks'] * 60, cap['source_hz'])
                self.assertEqual(cap['last_capture_tick'] - cap['first_capture_tick'], (n-1)*900000)
                for k in ('movdc_interrupts', 'unique_sources'):
                    self.assertEqual(cap[k], n)
                self.assertEqual(item['last_dma_id'] - item['first_dma_id'] + 1, n)
                self.assertEqual(item['unique_pictures'], n)
                self.assertEqual(item['source_samples_checked'], n * item['width'] * item['height'] * 2)
                self.assertTrue(item['all_pixels_exact'])
                self.assertEqual(item['pixel_format'], 'yuv422p10le')
                self.assertEqual(item['slices'], {'EX': n})
                self.assertEqual(item['timecodes'], n)
                self.assertEqual(item['pcm_samples'], n*800)
                self.assertEqual(item['signal']['cpu_budget'], 4)
                self.assertEqual(item['signal']['runtime_patches'], 0)
                self.assertEqual(item['mac']['avfoundation_frames'], n)
                self.assertTrue(item['mac']['avplayer']['reached_end'])
        for prefix in ('fhd', 'uhd'):
            clip = p['recordings'][prefix+'60']
            self.assertEqual(clip['frames'], 120)
            for which in ('same_session', 'reopened_card'):
                self.assertEqual(clip[which]['panel_frames'], 120)
                self.assertEqual(clip[which]['compressed_packets_matched'], 120)
        for i in (1, 2):
            self.assertEqual(p['recordings'][f'fhd60-pair-{i}']['first_timecode'], 120*(i-1))
        upair = p['failures']['uhd60-pair-take1-e1']
        self.assertFalse(upair['passed'])
        self.assertEqual(upair['close_status'], [1, 0])
        self.assertIn('frame[1]', upair['root_cause'])
        silent10 = p['failures']['uhd60-10s-1500ms-leading-silence']
        self.assertFalse(silent10['passed'])
        self.assertEqual(silent10['stereo']['leading_zero_samples'], 160)

    def test_cpu_comparison_keeps_diagnostic_successes_separate(self):
        p = self.initial
        runs = p['cpu_comparison']
        normal, fast = runs['normal-10s'], runs['fast-10s']
        for trial in (normal, fast):
            self.assertEqual(trial['native_limits'], [600])
            self.assertEqual(trial['zip_sha256'], p['zip_sha256'])
            self.assertEqual(trial['close_status'], [0])
        self.assertEqual((normal['cpu_budget'], normal['decoded_or_reported_frames']), (4, 360))
        self.assertFalse(normal['passed'])
        self.assertEqual((fast['cpu_budget'], fast['decoded_or_reported_frames']), (8, 600))
        self.assertTrue(fast['passed'])
        silent = runs['fast-5s-leading-silence']
        self.assertEqual(silent['panel_frames'], 300)
        self.assertEqual(silent['leading_zeros_per_channel'], 160)
        self.assertFalse(silent['passed'])
        for seconds in (5, 10):
            label = f'uhd60-{seconds}s'
            self.assertNotIn(label, p['recordings'])
            item = p['diagnostic_recordings'][label]
            self.assertEqual(item['signal']['cpu_budget'], 8)
            self.assertTrue(item['signal']['doubled_cpu_budget'])
            self.assertEqual(item['sha256'], runs[f'fast-{seconds}s']['movie_sha256'])
            self.assertIn(item['sha256'], base.card.inspect.movie.simulator_hashes())
            self.assertEqual(item['capture']['unique_sources'], seconds * 60)
            self.assertEqual(item['same_session']['panel_frames'], seconds * 60)
            self.assertEqual(item['mac']['avfoundation_frames'], seconds * 60)
            self.assertTrue(item['mac']['avplayer']['reached_end'])
            self.assertEqual(item['stereo']['leading_zero_samples'], 0)
            self.assertEqual(item['stereo']['matched_mic_samples'], seconds * 48000)

    def test_separate_playback_cannot_hide_a_short_or_unplayable_take(self):
        p = self.initial
        short = p['failures']['uhd60-10s-isolated']
        self.assertFalse(short['passed'])
        self.assertEqual(short['requested_frames'], 600)
        self.assertEqual((short['decoded_us'], short['decoded_frames']), (6000000, 360))
        wait = p['failures']['uhd60-5s-wait']
        self.assertFalse(wait['passed'])
        self.assertEqual(wait['stage'], 'same_session')
        self.assertEqual(wait['decoded_frames'], 300)
        self.assertEqual(wait['movie']['sha256'], wait['movie_sha256'])
        clip = p['recordings']['uhd60-5s-isolated']
        replayed = clip['separate_card_replay']
        self.assertNotIn('same_session', clip)
        self.assertEqual(replayed['movie_sha256'], clip['sha256'])
        self.assertEqual(replayed['panel_frames'], 300)
        self.assertTrue(replayed['returned_to_cover'])
        self.assertTrue(p['recordings']['fhd60']['separate_card_replay']['pause_resume'])
        for key, files in [('fhd-5994', 1), ('uhd-5994', 0)]:
            reject = p['rejections'][key]
            self.assertEqual((reject['code'], reject['movies']), ('E0', files))
            self.assertEqual(reject['signal']['timing_control'], '59.94')
        partial = p['rejections']['fhd-5994']['signal']['stopped_movie']
        self.assertEqual((partial['frames'], partial['fps']), (60, '60'))
        self.assertFalse(base.card.inspect.sixty_duration(partial, 2)['complete'])

    def test_rejection_and_panel_misses_stay_visible(self):
        p = self.proof
        for mode in ('fhd', 'uhd'):
            for reason, code in (('timing', 'E0'), ('overflow', 'E2')):
                control = p['rejections'][mode+'-'+reason]
                self.assertEqual(control['code'], code)
                self.assertEqual(control['movies'], 0)
                self.assertEqual(control['signal']['aborted'], 1)
                self.assertEqual(control['signal']['submitted'], 2 if code == 'E0' else 1)
        attempts = self.initial['cold_playback']['uhd60']['attempts']
        self.assertTrue(any(a['passed'] for a in attempts))
        self.assertTrue(any(not a['passed'] and a['decoded'] == 120 and a['panel'] < 120 for a in attempts))
