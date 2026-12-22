"""Limits of the extended, simulated movie charts, with no firmware inputs."""
from fractions import Fraction
import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import movie_checks
import movie_profile
import record


class LimitTests(unittest.TestCase):
    def test_large_charts_can_run_a_minute_without_speeding_up_the_clock(self):
        for size in ('1920x1440', '2560x1440', '2656x1494'):
            a, _ = record.recording_actions(60, False, fps='29.97', size=size)
            self.assertEqual(a[-4]['at_ms'] - a[-8]['at_ms'], 60000)
            self.assertEqual(movie_profile.max_seconds('29.97', size), 60)
            for fps in ('29.97', '60', '120'):
                with self.assertRaises(ValueError):
                    record.recording_actions(61, False, fps=fps, size=size)
        self.assertEqual(movie_profile.max_seconds('29.97', '1920x1080'), 12)
        self.assertEqual(movie_profile.max_seconds('120', '1920x1080'), 120)

    def test_original_clock_requires_all_frames_and_consistent_3003_option(self):
        period = 1801800
        end = 100 + period * 1799
        vpu = dict(frames_seen=1800, encoded=1800, movie_stop_tick=end + 100,
                   movie_input=[2656, 1494, 0x121, 11264], history=[(90, 0, 1001), (100, 2, 3001)],
                   movie_params={'9': [1964113]}, movie_timing=[100, end, period, period])
        counters = dict(receiver_period_ticks=period, resz_jobs=1800)
        queue, = record.recording_queues(vpu, counters, [1, 1], '29.97', 60, 1, True)
        self.assertEqual(queue['measured_full_hz'], 29.97)
        for bad in [dict(movie_params={'9': [3928227]}), dict(encoded=1799, frames_seen=1799),
                    dict(pending=True), dict(movie_timing=[100, end, period, period*2])]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                record.recording_queues(dict(vpu, **bad), counters, [1, 1], '29.97', 60, 1, True)

    def test_failed_stop_reports_last_frame_and_elapsed_input_time(self):
        state = dict(frames_seen=2326, encoded=2326, history=[(100, 0, 1001),
                     (5313226336, 2, 3001)], movie_timing=[5313226336, 7274889890, 782807, 903377])
        with self.assertRaisesRegex(ValueError, 'Missing STOP after 2326 frames.*36327.103 ms'):
            record.queue_report(state)
        del state['movie_timing']
        with self.assertRaisesRegex(ValueError, 'Missing STOP after 2326 frames'):
            record.queue_report(state)
        state['movie_stop_tick'] = 500
        with self.assertRaisesRegex(ValueError, 'out-of-order'):
            record.queue_report(state)

    def test_restart_only_reselects_the_rate_and_reloads_standby_slots(self):
        first, end = record.recording_actions(3, True, 2000, '120')
        actions, finish, offset = record.two_takes(first, end)
        self.assertEqual(actions[:-8], first)
        self.assertEqual(finish, end + offset)
        self.assertEqual(actions[-8]['at_ms'] - first[-4]['at_ms'], 8300)
        self.assertEqual(actions[-4]['at_ms'] - actions[-8]['at_ms'], 3000)
        at = movie_profile.profile_time(first, 2000)
        profile = movie_profile.movie_profile('120', at, '2656x1494', True, restart=at+offset)
        self.assertEqual(profile.count('address = 28416674\n'), 2)
        self.assertEqual(profile.count(f'at_ms = {at+offset}\n'), 17)
        self.assertEqual(profile.count(f'address = {0x1756a3c}\n'), 1)
        self.assertEqual(profile.count(f'address = {0x26f27dc}\n'), 1)
        self.assertEqual(profile.count(f'address = {0x30f3ce8}\n'), 2)
        normal = movie_profile.movie_profile('29.97', at, '2656x1494', restart=at+offset)
        self.assertEqual(normal.count(f'at_ms = {at+offset}\n'), 16)
        self.assertNotIn('address = 28416674\n', normal)
        fhd = movie_profile.movie_profile('120', at, restart=at+offset)
        self.assertEqual(fhd.count(f'at_ms = {at+offset}\n'), 1)
        small = movie_profile.movie_profile('29.97', at, '2048x1080', True, restart=at+offset)
        self.assertNotIn(f'at_ms = {at+offset}\n', small)

    def test_second_movie_timecode_continues_from_previous_take(self):
        stream = dict(index=2, nb_frames=3, time_base='1/120000',
                      duration_ts=3000, avg_frame_rate='120/1')
        packets = [dict(stream_index=2, pos=i*4, size=4, pts=1000*i, dts=1000*i,
                        duration=1000) for i in range(3)]
        data = struct.pack('>III', 360, 361, 362)
        self.assertEqual(movie_checks.check_timecode(data, stream, packets, '120', 3, 360), 120)
        for offset in (0, 359, 361):
            with self.assertRaises(ValueError):
                movie_checks.check_timecode(data, stream, packets, '120', 3, offset)

    def test_compact_layout_stays_within_both_original_pools(self):
        import movie_geometry as g
        for size, slots, total in [('2048x1080', 16, 191627264), ('2656x1494', 8, 154664960),
                                  ('3840x2160', 4, 184549376)]:
            info = g.buffer_layout(size, compact=True)
            self.assertEqual((info['slots'], info['total_bytes']), (slots, total))
            self.assertEqual(info['shared_slots'], slots != 16)
        for size in g.SIZES:
            if size == g.FHD:
                continue
            if size in ('3840x2880', '4032x3024'):
                with self.assertRaisesRegex(ValueError, 'four separate frame pairs'):
                    g.buffer_layout(size, compact=True)
                continue
            layout = g.buffer_layout(size, compact=True)
            rows = g.geometry_rows(size, compact=True)
            data = {a: new for a, _, new, _ in rows}
            if size == '2048x1080':
                self.assertTrue(all(a < 0x26f27dc for a in data))
                continue
            slots = layout['slots']
            intervals = set()
            for stage in range(2):
                addresses = []
                for i in range(16):
                    desc = data[0x26f27dc + stage * 0x300 + 48 * i]
                    addr, copy, high, other, zero, length, pitch, step, lines = struct.unpack('<9I', desc)
                    self.assertEqual((addr, copy, high, step), (other, addr, zero, pitch))
                    self.assertLessEqual(pitch * lines, length)
                    self.assertTrue(0x705a3000 <= addr < addr + length <= 0x7bc63000)
                    intervals.add((addr, addr+length))
                    addresses.append(addr)
                    if not stage:
                        raw = data.get(0x30f3ce8 + 16*i)
                        self.assertEqual(raw, struct.pack('<III', addr, 0, length))
                self.assertEqual(addresses, addresses[:slots] * (16 // slots))
            self.assertEqual(len(intervals), 2 * slots)
            intervals = sorted(intervals)
            self.assertTrue(all(a[1] <= b[0] for a, b in zip(intervals, intervals[1:])))
        with self.assertRaises(ValueError):
            g.geometry_rows(g.FHD, compact=True)

    def test_uhd_reuses_four_full_sized_slots_inside_the_original_pool(self):
        import movie_geometry as g
        full = g.buffer_layout('3840x2160')
        compact = g.buffer_layout('3840x2160', True)
        self.assertEqual(compact['slot_bytes'], full['slot_bytes'])
        self.assertEqual(compact['slots'], 4)
        self.assertEqual(list(g.pools(compact)),
                         [(0x705a3000, 24 << 20), (0x765a3000, 20 << 20)])
        self.assertLessEqual(compact['total_bytes'], g.POOL_BYTES)
        g.check_slot_pointers('3840x2160', 0x705a3000, 0x74da3000, 0x7a1a3000)
        with self.assertRaises(ValueError):
            g.check_slot_pointers('3840x2160', 0x705a3000, 0x71ac3000, 0x76a03000)

    def test_compact_final_addresses_must_be_real_slot_starts(self):
        import movie_geometry as g
        source, output = 0x70ff3000, 0x76043000
        for ok in [(0x72493000, source, output), (0x705a3000, 0x705a3000, 0x75823000)]:
            g.check_slot_pointers('2656x1494', *ok)
        for bad in [(0x80000000, source, output), (source, source+8, output),
                    (source, source, 0x7bc63000), (source, output, source)]:
            with self.assertRaises(ValueError):
                g.check_slot_pointers('2656x1494', *bad)

    def test_grain_fits_movie_reader_and_requires_a_numbered_uhd_chart(self):
        for side, fps, frames in [(512, '64', 960), (768, '60', 600), (848, '60', 480)]:
            movie_checks.validate_grain(side, '3840x2160', fps, frames, True)
        for case in [(512, '3840x2160', '64', 1920, True), (768, '3840x2160', '64', 960, True),
                     (848, '3840x2160', '60', 540, True), (512, '2560x1440', '60', 120, True),
                     (848, '3840x2160', '60', 120, False), (896, '3840x2160', '60', 120, True),
                     (512, '3840x2160', '29.97', 90, True)]:
            with self.subTest(case=case), self.assertRaises(ValueError):
                movie_checks.validate_grain(*case)

    def test_decoded_grain_must_match_the_number_on_every_frame(self):
        # First two luminance values from an independent xorshift32 reference.
        first = movie_checks.grain_row(658)
        self.assertEqual(len(first), 64)
        self.assertEqual(first[:2], bytes([70, 143]))
        second = movie_checks.grain_row(659)
        self.assertNotEqual(first, second)
        self.assertEqual(movie_checks.check_grain(first + second, 2, 658), 0)
        self.assertEqual(movie_checks.check_grain(bytes(x + 4 for x in first) + second, 2, 658), 4)
        for bad in (first + first, second + first, first, bytes(128)):
            with self.assertRaises(ValueError):
                movie_checks.check_grain(bad, 2, 658)

    def test_250_groups_use_240_ms_and_keep_all_pictures(self):
        self.assertEqual(movie_profile.RATES['250'], Fraction(250))
        self.assertEqual(movie_checks.timecode_format('250'), (2, 250000, 1000, 250))
        rows = {a: new for a, _, new, _ in movie_profile.profile_rows('250')}
        self.assertEqual(struct.unpack('<5I', rows[0x2894aac + 40]),
                         (250000, 250000, 1000, 60, 11520))
        # Reconstruct the two halfwords of the Q32 reciprocal from MOVW/MOVT.
        lo, hi = struct.unpack('<II', rows[0x2343d90])
        imm = lambda op: (op >> 4 & 0xf000) | (op & 4095)
        factor = (imm(hi) << 16) | imm(lo)
        self.assertEqual([v * factor >> 32 for v in (250000, 48000)], [60000, 11520])
        for n in (6, 12, 60):
            a, _ = record.recording_actions(n, False, fps='250')
            self.assertEqual(a[-4]['at_ms'] - a[-8]['at_ms'], 1000 * n + 240)
        for n in (2, 5, 7, 59, 66):
            with self.assertRaises(ValueError):
                record.recording_actions(n, False, fps='250')

    def test_level_and_codec_boundaries(self):
        import movie_geometry as g
        for size, fps, level in [('3840x2160', '29.97', 51), ('3840x2160', '60', 52),
                                 ('2688x1512', '60', 51), ('2688x1512', '120', 52),
                                 ('2880x1536', '120', 52), ('1920x1152', '240', 52),
                                 ('1920x1080', '250', 52), ('1920x1080', '120', 51)]:
            self.assertEqual(g.level_for(size, fps), level)
        for size, fps in [('4096x2160', '60'), ('3840x2304', '60'), ('3840x2160', '120'),
                          ('1920x1152', '250'), ('2880x2160', '120'), ('2688x1512', '240'),
                          ('3840x2160', '59.94'), ('1920x1080', '500')]:
            with self.subTest(size=size, fps=fps), self.assertRaises(ValueError):
                g.level_for(size, fps)

    def test_exact_level_52_frontier_and_group_periods(self):
        import movie_geometry as g
        for size, hz, duration in [('3840x2160', 64, 15), ('2560x1440', 144, 5)]:
            w, h = g.SIZES[size]
            self.assertEqual((w // 16) * (h // 16) * hz, 2073600)
            self.assertEqual(g.level_for(size, str(hz)), 52)
            rows = {a: new for a, _, new, _ in movie_profile.profile_rows(str(hz))}
            samples = 48000 * 60 // hz
            self.assertEqual(struct.unpack('<5I', rows[0x2894aac + 40]),
                             (hz*1000, hz*1000, 1000, 60, samples))
            with self.assertRaises(ValueError):
                record.recording_actions(duration - 1, False, fps=str(hz), size=size)
            a, _ = record.recording_actions(duration, False, fps=str(hz), size=size)
            if hz == 144:
                self.assertEqual(a[-4]['at_ms'] - a[-8]['at_ms'], 5417)
        for size, fps in [('3840x2160', '144'), ('2656x1494', '144'), ('1920x1080', '64')]:
            with self.assertRaises(ValueError):
                g.level_for(size, fps)

    def test_padded_dma_active_window_and_height_are_independent(self):
        import movie_geometry as g
        regs = [0] * 60
        regs[2], regs[6], regs[52] = 0x101, 0x5f90b3f, 7680
        regs[3], regs[5], regs[7], regs[8] = 0x5fd0aff, 0x5fe0aad, 0xf9f, 0xfa5
        words = {'12': 0x5f90aa3, '20': 0x5f90a9f, '24': 0x5fb0a9f,
                 '28': 4096, '32': 4096, '208': 7680, '228': 11264}
        frame = [2720, 1530, 0x121, 11264]
        devices = {'xp4-movdc0': dict(regs=regs), 'xp4-still-resz': dict(words=words, jobs=90),
                   'xp4-mali-v61': dict(movie_input=frame, encoded=90, frames_seen=90)}
        result = g.check_geometry(devices, '2720x1530')
        self.assertEqual(result['dma_width'], 2880)
        self.assertEqual(result['scaler_input_width'], 2724)
        self.assertEqual(result['scaler_output_height'], 1532)
        self.assertEqual(result['movdc_step_words'], [0xf9f, 0xfa5])
        for key in ('12', '20', '24', '28', '32'):
            words[key] -= 1
            with self.assertRaises(ValueError):
                g.check_geometry(devices, '2720x1530')
            words[key] += 1

    def test_relocated_input_and_output_are_disjoint_and_sized(self):
        import movie_geometry as g
        self.assertEqual(g.geometry_rows(g.FHD), [])
        for size, (w, h) in g.SIZES.items():
            if size == g.FHD:
                continue
            rows = g.geometry_rows(size)
            data = {a: new for a, old, new, _ in rows}
            self.assertEqual(len(data), len(rows))
            self.assertTrue(all(len(old) == len(new) > 0 for _, old, new, _ in rows))
            self.assertEqual(0x11bd528 in data, w > 1920 or h > 2048)
            intervals = []
            for slot in range(16):
                for stage in range(2):
                    table = 0x26f27dc + 0x300 * stage + slot * 48
                    p, q, zero, r, high, length, pitch, step, lines = struct.unpack('<9I', data[table])
                    self.assertEqual((p, q, 0, 0), (r, p, zero, high))
                    self.assertEqual(step, pitch)
                    self.assertGreaterEqual(pitch, 2 * w if stage else w * 8 // 3)
                    self.assertGreaterEqual(length, pitch * lines)
                    self.assertGreaterEqual(lines, h)
                    self.assertTrue(0x80000000 <= p < p + length <= 0xf0000000)
                    intervals.append((p, p + length))
                    if not stage:
                        self.assertEqual(data[0x30f3ce8 + slot * 16], struct.pack('<III', p, 0, length))
            intervals.sort()
            self.assertTrue(all(left[1] <= right[0] for left, right in zip(intervals, intervals[1:])))

    def test_different_dma_and_encoder_extents_are_rejected(self):
        import movie_geometry as g
        packed = (2159 << 16) | 3839
        regs = [0] * 60
        regs[2], regs[6], regs[52] = 0x101, packed, 10240
        words = {'12': packed, '20': packed, '24': packed, '28': 4096, '32': 4096,
                 '208': 10240, '228': 15360}
        frame = [3840, 2160, 0x121, 15360]
        devices = {'xp4-movdc0': dict(regs=regs), 'xp4-still-resz': dict(words=words, jobs=180),
                   'xp4-mali-v61': dict(movie_input=frame, encoded=180, frames_seen=180)}
        result = g.check_geometry(devices, '3840x2160')
        self.assertEqual(result['packed_stride'], 10240)
        for target, key in [(regs, 6), (regs, 52), (words, '12'), (words, '24'), (words, '228'),
                            (frame, 0), (frame, 3)]:
            target[key] -= 1
            with self.assertRaises(ValueError):
                g.check_geometry(devices, '3840x2160')
            target[key] += 1

    def test_native_line_pairs_and_bad_upscale(self):
        tile = b''.join(bytes([16, 235] * 8 + [235 if y % 2 else 16] * 16) for y in range(32))
        movie_checks.check_detail(tile * 2, 2)
        for bad in (tile[:-1], bytes(1024), bytes(x for x in tile[::2] for _ in range(2)),
                    tile[:32] * 32, tile[:512] + bytes(512)):
            with self.assertRaises(ValueError):
                movie_checks.check_detail(bad, 1)

    def test_4k_stripe_wrap_is_480_frames_not_240(self):
        def sweep(ids):
            raw = bytearray()
            for i in ids:
                row = bytearray(3840)
                x = (i % 480) * 8
                row[x:x+8] = bytes([234]) * 8
                raw.extend(row)
            return raw
        self.assertEqual(movie_checks.check_motion(sweep([479, 480, 481]), 3, 479, 3840), 2)
        with self.assertRaises(ValueError):
            movie_checks.check_motion(sweep([479, 240]), 2, 479, 3840)

    def test_silent_tail_is_explicit_and_64_only(self):
        counters = dict(audio_converted=3633, audio_skipped=0, audio_silent_tail=33)
        record.check_audio(counters, '64')
        for modified, fps in [(dict(audio_skipped=1), '64'), (dict(audio_converted=0), '64'),
                              (dict(audio_silent_tail=0), '64'), ({}, '60'),
                              (dict(audio_silent_tail=3634), '64')]:
            with self.assertRaises(ValueError):
                record.check_audio(dict(counters, **modified), fps)

    def test_mov_dimensions_are_checked_independently_of_the_picture(self):
        def atom(tag, body):
            return struct.pack('>I4s', len(body) + 8, tag) + body

        timing = struct.pack('>5I', 0, 0, 0, 64000, 960000)
        def track(tag, payload, w=0, h=0):
            header = struct.pack('>6I', 0, 0, 0, 1, 0, 960000) + bytes(52)
            tkhd = atom(b'tkhd', header + struct.pack('>II', w << 16, h << 16))
            stsd = atom(b'stsd', struct.pack('>II', 0, 1) + atom(tag, bytes(8) + payload))
            mdia = atom(b'mdhd', timing) + atom(b'minf', atom(b'stbl', stsd))
            return atom(b'trak', tkhd + atom(b'mdia', mdia))

        def check(display, coded):
            video = track(b'avc1', bytes(16) + struct.pack('>HH', *coded), *display)
            sound = track(b'lpcm', b'')
            code = track(b'tmcd', struct.pack('>4IBB', 0, 2, 64000, 1000, 64, 0))
            data = atom(b'moov', atom(b'mvhd', timing) + video + sound + code)
            movie_checks.check_headers(data, Fraction(15), '64', (3840, 2160))

        check((3840, 2160), (3840, 2160))
        with self.assertRaisesRegex(ValueError, 'display size'):
            check((1920, 1080), (3840, 2160))
        with self.assertRaisesRegex(ValueError, 'sample dimensions'):
            check((3840, 2160), (1920, 1080))


class MeasurementTests(unittest.TestCase):
    """Check the compact evidence without access to the private input images."""

    @classmethod
    def setUpClass(cls):
        examples = Path(movie_profile.__file__).parent / 'examples'
        cls.data = json.loads((examples / 'movie-limits.json').read_bytes())

    def test_recordings_have_one_session_and_consistent_timelines(self):
        import movie_geometry as g
        summary = self.data
        clips = summary['recordings']
        owners = []
        current = []
        for session in summary['sessions'].values():
            rate, size = session['requested_fps'], session['size']
            names = session['files']
            self.assertIn(len(names), [1, 2])
            owners += names
            if session['build'] == summary['current_build']:
                current += names
            build = summary['builds'][session['build']]
            self.assertEqual(build['commit'], summary['upstream'])
            self.assertTrue(build['patch'].startswith(session['build']))
            hz = movie_profile.RATES[rate]
            count = session['seconds'] * round(hz)
            self.assertEqual(session['resz_jobs'], count * len(names))
            self.assertEqual(session['receiver_period_ticks'] * hz, 54000000)
            self.assertEqual(session['instructions_per_tick'], movie_profile.CPU_BUDGET.get(rate, 1))
            previous = -1
            for i, name in enumerate(names):
                clip = clips[name]
                self.assertEqual(Fraction(clip['fps']), hz)
                self.assertEqual(clip['level'], g.level_for(size, rate))
                self.assertEqual(clip['frames'], count)
                self.assertEqual(clip['first_tmcd'], i * count // (2 if rate == '59.94' else 1))
                self.assertEqual(clip['pcm_per_channel'], 48000 * count / hz)
                self.assertAlmostEqual(clip['seconds'], float(count / hz), places=5)
                lo, hi = clip['dma_ids']
                self.assertGreater(lo, previous)
                self.assertEqual(hi - lo + 1, count)
                previous = hi
                self.assertRegex(clip['sha256'], r'^[a-f0-9]{64}$')
                self.assertGreater(clip['exact_seeks'], 0)
                if clip['queue_hz'] is not None:
                    self.assertAlmostEqual(clip['queue_hz'], 1000 * (count - 1) / clip['input_span_ms'],
                                           delta=0.002)
        self.assertCountEqual(owners, list(clips))
        totals = summary['totals']
        self.assertEqual(totals['sessions'], len(summary['sessions']))
        self.assertEqual(totals['two_take_sessions'], len(clips) - totals['sessions'])
        for names, counts in [(owners, totals), (current, totals['current'])]:
            self.assertEqual(counts['files'], len(names))
            self.assertEqual(counts['decoded_frames'], sum(clips[n]['frames'] for n in names))
            self.assertEqual(counts['exact_seeks'], sum(clips[n]['exact_seeks'] for n in names))

    def test_peak_duration_and_controls_are_reported_separately(self):
        clips = self.data['recordings']
        for name, count in [('latest64', 3840), ('limit144', 8640), ('limit250', 15000)]:
            self.assertEqual((clips[name]['frames'], clips[name]['seconds']), (count, 60))
            self.assertEqual(clips[name]['pcm_per_channel'], 2880000)
        for name in ['ortho60', 'safe60', 'window60', 'hass60']:
            self.assertEqual((clips[name]['frames'], clips[name]['seconds']), (1800, 60.06))
        for pair in self.data['diagnostics']['r23_pair']:
            left, right = clips[pair['standard']], clips[pair['film_8T']]
            self.assertEqual(left['dma_ids'], right['dma_ids'])
            self.assertEqual(left['video_payload_sha256'], right['video_payload_sha256'])
        high = self.data['diagnostics']['over_budget']
        self.assertFalse(high['accepted'])
        self.assertGreater(high['video_bps'], high['ceiling_bps'])
        self.assertNotIn(high['sha256'], {m['sha256'] for m in clips.values()})
        self.assertLessEqual(clips['g848']['peak_one_second_bps'], high['ceiling_bps'])


if __name__ == '__main__':
    unittest.main()
