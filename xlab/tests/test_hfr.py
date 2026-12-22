"""Simulator-only high frame rate acceptance tests without a camera image."""
from fractions import Fraction
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import movie_checks
import movie_profile
import record
import run


def sweep(markers):
    """A single joined probe from the lower ramp and upper bars."""
    data = bytearray()
    for tick in markers:
        top = bytearray([218] * 240 + [197] * 1680)
        ramp = bytearray([16 + x * 200 // 1920 for x in range(1920)])
        if tick is not None:
            for x in range(max(0, tick * 8 - 7), min(1920, tick * 8 + 8)):
                top[x] = ramp[x] = 218
        data.extend(ramp[:240] + top[240:])
    return bytes(data)


class MotionTests(unittest.TestCase):
    def test_wrap_and_white_bar_boundary(self):
        for frames in ([238, 239, 0, 1], [28, 29, 30, 31]):
            self.assertEqual(movie_checks.check_motion(sweep(frames), len(frames)), len(frames) - 1)

    def test_reject_duplicates_skips_and_blank_frames(self):
        with self.assertRaises(ValueError):
            movie_checks.check_motion(sweep([11, 12])[:-1], 2)
        for markers in ([11, 11], [100, 102], [None, 15], [2, 1], [7, None]):
            with self.subTest(markers=markers), self.assertRaises(ValueError):
                movie_checks.check_motion(sweep(markers), 2)

    def test_read_frame_ids_after_a_stripe_wrap(self):
        def tile(text):
            rows = {'0': [7, 5, 5, 5, 7], '1': [2, 6, 2, 2, 7],
                    '2': [7, 1, 7, 4, 7], '3': [7, 1, 7, 1, 7],
                    '4': [5, 5, 7, 1, 1], '9': [7, 5, 7, 1, 7]}
            return bytes(235 if rows[d][r] & mask else 16
                         for r in range(5) for d in text for mask in (4, 2, 1, 0))
        a, b, c = map(tile, ['00239', '00240', '00241'])
        self.assertEqual(movie_checks.check_frame_ids(a+b+c, 3), (239, 241))
        self.assertEqual(movie_checks.check_motion(sweep([239, 0, 1]), 3, 239), 2)
        with self.assertRaises(ValueError):
            movie_checks.check_motion(sweep([239, 0, 1]), 3, 240)
        for data in [a+a, a+c, b+a, a+b[:-1], bytes(200), a+bytes([124])*100]:
            with self.assertRaises(ValueError):
                movie_checks.check_frame_ids(data, 2)


class TimingTests(unittest.TestCase):
    def setUp(self):
        self.video = dict(index=0, time_base='1/60000', duration_ts=3000, nb_frames='3')
        self.audio = dict(index=1, time_base='1/48000', duration_ts=2400, nb_frames='2400')
        self.packets = [dict(stream_index=0, pts=p, dts=p, duration=1000)
                        for p in (0, 1000, 2000)]
        self.packets += [dict(stream_index=1, pts=p, dts=p, duration=800)
                         for p in (0, 800, 1600)]

    def check(self):
        movie_checks.check_packets(self.video, self.audio, self.packets, Fraction(60), 3)

    def test_exact_timing_and_sample_counts(self):
        self.check()
        # An edit list can conceal extra audio samples from a normal decode.
        self.audio['nb_frames'] = '2402'
        with self.assertRaisesRegex(ValueError, 'sample count'):
            self.check()

    def test_real_packet_timestamps_must_match_the_frame_clock(self):
        for i, key in [(0, 'pts'), (1, 'dts'), (2, 'duration'), (5, 'pts')]:
            with self.subTest(i=i, key=key):
                self.packets[i][key] += 1
                with self.assertRaises(ValueError):
                    self.check()
                self.packets[i][key] -= 1

    def test_profile_change_after_movie_setup_before_shutter(self):
        for film in [False, True]:
            actions, _ = record.recording_actions(3, film)
            at = movie_profile.profile_time(actions)
            self.assertLess(actions[-9]['at_ms'], at)
            self.assertLess(at, actions[-8]['at_ms'])
            self.assertEqual(at, run.movie_ready()[1] + 100 + 34000 * int(film))
            later, _ = record.recording_actions(3, film, 2000, '120')
            self.assertEqual(movie_profile.profile_time(later, 2000), at)
            self.assertEqual(later[-8]['at_ms'] - at, 2600)

    def test_long_take_is_only_accepted_for_verified_clocks(self):
        for fps in ('60', '120'):
            for seconds in (2, 60, 61, 120):
                actions, _ = record.recording_actions(seconds, False, fps=fps)
                self.assertEqual(actions[-4]['at_ms'] - actions[-8]['at_ms'], seconds * 1000)
        for fps, limit in [('60', 120), ('120', 120), ('29.97', 12), ('59.94', 12)]:
            with self.assertRaises(ValueError):
                record.recording_actions(limit+1, False, fps=fps)

    def test_integer_and_fractional_clocks_are_distinct(self):
        rows = movie_profile.profile_rows('59.94')
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0][1:3], (b'\x04\x04', b'\x06\x06'))
        rows = movie_profile.profile_rows('60')
        self.assertTrue(any(new == struct.pack('<5I', 60000, 60000, 1000, 60, 48000)
                            for _, _, new, _ in rows))
        for _, before, after, reason in rows:
            self.assertEqual(len(before), len(after))
            self.assertNotEqual(before, after)
            self.assertTrue(reason)
        with self.assertRaises(ValueError):
            movie_profile.profile_rows('999')

    def test_120_uses_two_half_second_chunks_and_120_q16(self):
        rows = movie_profile.profile_rows('120')
        words = {a: new for a, _, new, _ in rows}
        self.assertEqual(struct.unpack('<5I', words[0x2894aac + 40]),
                         (120000, 120000, 1000, 60, 24000))
        self.assertEqual(words[0x233f3f0], bytes.fromhex('001000e3781040e3'))
        self.assertEqual(movie_profile.RATES['120'], 120)

    def test_240_captures_four_groups_of_sixty_per_second(self):
        self.assertIn('240', movie_profile.RATES)
        for delay in (0, 2000):
            actions, _ = record.recording_actions(3, False, delay, '240')
            # First and last frame delivery differ by a quarter second.
            self.assertEqual(actions[-4]['at_ms'] - actions[-8]['at_ms'], 3250)
            self.assertEqual(movie_profile.profile_time(actions, delay), run.movie_ready()[1]+100)
        words = {a: new for a, _, new, _ in movie_profile.profile_rows('240')}
        self.assertEqual(struct.unpack('<5I', words[0x2894aac + 40]),
                         (240000, 240000, 1000, 60, 12000))
        self.assertEqual(movie_checks.timecode_format('240'), (2, 240000, 1000, 240))
        state = dict(frames_seen=720, encoded=720, movie_stop_tick=162500000,
                     movie_params={'9': [15728640]}, movie_timing=[500000, 162275000, 215000, 245000])
        counts = dict(resz_jobs=720, receiver_period_ticks=225000)
        metrics = movie_profile.check_capture(state, counts, [8, 1], '240', 3)
        self.assertEqual(metrics['measured_full_hz'], 240)
        with self.assertRaises(ValueError):
            movie_profile.check_capture(dict(state, frames_seen=660, encoded=660),
                                        dict(counts, resz_jobs=660), [8, 1], '240', 3)
        with self.assertRaises(ValueError):
            movie_profile.check_capture(state, counts, [4, 1], '240', 3)

    def test_integer_clocks_use_a_timecode_label_per_picture(self):
        for hz in (60, 120, 240):
            words = {a: new for a, _, new, _ in movie_profile.profile_rows(str(hz))}
            self.assertEqual(words[0x2343678], struct.pack('<I', 0xe3a02000 | hz))
            self.assertEqual(words[0x2331854], struct.pack('<I', 0xe3a00000 | hz))
            self.assertEqual(words[0x2336a30], bytes.fromhex('003003e2'))
            self.assertEqual(words[0x2343000], bytes.fromhex('0130a0e3'))

    def test_timecode_samples_not_just_the_header(self):
        packets = [dict(stream_index=2, pts=n*1000, dts=n*1000, duration=1000,
                        size='4', pos=str(n*4)) for n in range(4)]
        def labels(values, rate='120'):
            media = b''.join(struct.pack('>I', v) for v in values)
            ticks = 1001 if rate == '59.94' else 1000
            stream = dict(index=2, time_base='1/' + str(round(movie_profile.RATES[rate])*1000),
                          avg_frame_rate=str(movie_profile.RATES[rate]), nb_frames=4,
                          duration_ts=4*ticks)
            sample = [dict(p, pts=i*ticks, dts=p['dts'] + i*(ticks-1000), duration=ticks)
                      for i, p in enumerate(packets)]
            return movie_checks.check_timecode(media, stream, sample, rate, 4)
        self.assertEqual(labels([0, 1, 2, 3]), 120)
        self.assertEqual(labels([0, 1, 2, 3], '60'), 60)
        self.assertEqual(labels([0, 0, 1, 1], '59.94'), 30)
        for wrong in [[0, 0, 1, 1], [0, 1, 1, 3], [0, 1, 2], [1, 2, 3, 4]]:
            with self.assertRaises(ValueError):
                labels(wrong)
        packets[3]['dts'] += 1
        with self.assertRaises(ValueError):
            labels([0, 1, 2, 3])

    def test_whole_take_and_final_gap_are_checked(self):
        state = dict(frames_seen=360, encoded=360, movie_stop_tick=163000000,
                     movie_params={'9': [120 << 16]}, history=[(500000, 2, 3001)],
                     movie_timing=[500000, 162050000, 447000, 458000])
        counters = dict(resz_jobs=360, receiver_period_ticks=450000)
        metrics = movie_profile.check_capture(state, counters, [4, 1], '120', 3)
        self.assertEqual(metrics['measured_full_hz'], 120)
        for change in [dict(movie_timing=[500000, 162050000, 447000, 1500000]),
                       dict(movie_timing=[500000, 330000000, 447000, 458000]),
                       dict(movie_params={'9': [60 << 16]}),
                       dict(frames_seen=19, encoded=19), dict(movie_stop_tick=160000000),
                       dict(pending=True), dict(outbox=[1])]:
            with self.subTest(change=change), self.assertRaises(ValueError):
                movie_profile.check_capture(dict(state, **change), counters, [4, 1], '120', 3)
        for ratio, seconds in [([2, 1], 3), ([4, 1], 5)]:
            with self.assertRaises(ValueError):
                movie_profile.check_capture(state, counters, ratio, '120', seconds)

    def test_movie_header_is_checked_separately_from_decoded_length(self):
        def atom(tag, payload):
            return struct.pack('>I4s', len(payload) + 8, tag) + payload
        def movie(total, media):
            mvhd = atom(b'mvhd', struct.pack('>5I', 0, 0, 0, 120000, total))
            tkhd = atom(b'tkhd', struct.pack('>6I', 0, 0, 0, 1, 0, total))
            mdhd = atom(b'mdhd', struct.pack('>5I', 0, 0, 0, 120000, media))
            track = atom(b'trak', tkhd + atom(b'mdia', mdhd))
            return atom(b'moov', mvhd + 3 * track)
        movie_checks.check_headers(movie(360000, 360000), Fraction(3))
        for bad in [movie(720720, 360000), movie(360000, 720720), b'', b'\0' * 32]:
            with self.assertRaises(ValueError):
                movie_checks.check_headers(bad, Fraction(3))

    def test_timecode_base_and_drop_frame_flag_are_independent_of_sample_duration(self):
        def atom(tag, body):
            return struct.pack('>I4s', len(body)+8, tag) + body

        duration = struct.pack('>5I', 0, 0, 0, 120000, 360000)
        tkhd = atom(b'tkhd', struct.pack('>6I', 0, 0, 0, 1, 0, 360000))
        def track(tag, payload=b''):
            entry = atom(tag, b'\0'*7 + b'\1' + payload)
            stsd = atom(b'stsd', struct.pack('>II', 0, 1) + entry)
            media = atom(b'mdhd', duration) + atom(b'minf', atom(b'stbl', stsd))
            return atom(b'trak', tkhd + atom(b'mdia', media))

        def check(flags, base, ticks):
            code = track(b'tmcd', struct.pack('>4IBB', 0, flags, 120000, ticks, base, 0))
            data = atom(b'moov', atom(b'mvhd', duration) + track(b'avc1') + track(b'lpcm') + code)
            movie_checks.check_headers(data, Fraction(3), '120')

        check(2, 120, 1000)
        for broken in [(3, 120, 1000), (2, 30, 1000), (2, 120, 1001)]:
            with self.assertRaisesRegex(ValueError, 'timecode description'):
                check(*broken)


if __name__ == '__main__':
    unittest.main()
