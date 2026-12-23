"""Check the whole path from compressed packets to the 2.12 LCD, not just decode count."""
import copy
from fractions import Fraction
from pathlib import Path
import sys
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'xlab/video'))
import playback

RATE = Fraction(30000, 1001)
STEP = 1801800


class ScreenProof(unittest.TestCase):
    def setUp(self):
        dma = {'channels': [{}, {}, {}, {}, {}, {}, {}, {'completed': 11}]}
        devices = [{'kind': 'xp4-mali-v61', 'state': {'decoded': 8}},
                   {'kind': 'xp4-dma', 'state': dma},
                   {'kind': 'xp4-still-resz', 'state': {'jobs': 8}}]
        self.expected = [(100+i, f'sha{i}') for i in range(5)]
        self.data = d = dict(state=dict(failure=None, bus=dict(devices=devices)), play_writes=[],
                             discovery_callee_stubs=[], cpu_backend='dynarmic',
                             display=[], scaler=[], scaled=[], panel=[])
        for i, j in enumerate([0, 0, 0, 1, 2, 3, 4, 0]):
            t = STEP * (i+1)
            pixel, small, dest = f'raw{j}', f'lcd{j}', str(i % 3)
            d['display'].append([t, *self.expected[j], pixel])
            d['scaler'].append([t+100, pixel])
            d['scaled'].append([t+100, dest, small])
            for h in (0, STEP//2):
                d['panel'].append([t+200+h, dest, 96 if 2 <= i <= 6 else 0, small])

    def test_cold_play_lead_only_moves_the_down_press(self):
        normal, start, end = playback.buttons(2, False, False)
        later, at, stop = playback.buttons(2, False, False, lead_ms=1000)
        self.assertEqual((at, stop), (start+1000, end+1000))
        self.assertEqual([a for a in normal if a['at_ms'] < start],
                         [a for a in later if a['at_ms'] < at])
        for invalid in (-1, 3001):
            with self.assertRaises(ValueError):
                playback.buttons(2, False, False, lead_ms=invalid)

    def test_stock_row_navigation_for_each_uhd_clock(self):
        import replay
        up = replay.run.buttons('u', 0)[0]['adc']
        for i, label in enumerate(('29.97', '25', '24', '23.98')):
            acts, end = replay.run.movie_ready()
            full, at, _ = replay.schedule(80, 2, 'ex', False, False, False, uhd=label)
            self.assertEqual(full[:len(acts)], acts)
            events = [a for a in full[len(acts):] if a['at_ms'] < at]
            self.assertEqual([a.get('adc') for a in events].count(up), 4-i)
            self.assertNotIn(replay.run.buttons('d', 0)[0]['adc'], [a.get('adc') for a in events])

    def test_movie_mode_can_visit_page_three_and_return(self):
        import replay
        keys = 'uuuu..o........'+'d'*16+'..d..d..r..d..o........'+'u'*18+'..r..'
        actions, end = replay.run.timeline('movie-mode', keys)
        self.assertLess(actions[-1]['at_ms'], end)
        for scene, seq in (('movie-mode', '.'*81), ('menu', '.'*49), ('movie-mode', 'x')):
            with self.assertRaises(ValueError):
                replay.run.timeline(scene, seq)

    def test_uhd_diagnostic_has_no_implicit_selection(self):
        import replay
        a = replay.schedule(80, 2, 'dc', False, False, False, uhd='29.97')[0]
        b = replay.schedule(80, 2, 'ex', False, False, False, uhd='29.97')[0]
        self.assertGreater(len(a), len(b))

    def test_uhd_settle_before_confirmation_does_not_add_keypresses(self):
        import replay
        quick, start, _ = replay.schedule(160, 5, 'ex', False, False, False, uhd='29.97')
        held, later, _ = replay.schedule(160, 5, 'ex', False, False, False, uhd='29.97', settle=True)
        self.assertEqual(later-start, 5000)
        self.assertEqual(len(quick), len(held))
        shifts = []
        for a, b in zip(quick, held):
            self.assertEqual(set(a)-{'at_ms'}, set(b)-{'at_ms'})
            self.assertEqual(a.get('adc'), b.get('adc'))
            self.assertEqual(a.get('gpio'), b.get('gpio'))
            if a.get('adc') == {'channel': 3, 'sample': 2800} and a['at_ms'] < start:
                shifts.append(b['at_ms']-a['at_ms'])
        self.assertEqual(shifts[-3:], [0, 2500, 5000])

    def test_manual_uhd_stop_keeps_playback_validation(self):
        from unittest.mock import patch
        import replay
        argv = ['replay', '--package', 'trial.zip', '--build', 'uhd', '--out', 'take',
                '--uhd', '29.97', '--seconds', '5', '--manual', '--same-session', '--reboot', '--sound']
        with patch.object(sys, 'argv', argv), patch.object(replay, 'replay') as start:
            replay.main()
        args, = start.call_args.args
        self.assertTrue(args.manual and args.sound and args.same_session and args.reboot)
        self.assertEqual(args.seconds, 5)

    def test_uhd_panel_refresh_quantization(self):
        tick = 1001/60000
        for rate in (Fraction(25), Fraction(24), Fraction(24000, 1001)):
            steps = [round(i/float(rate)/tick)*tick for i in range(50)]
            gaps = [b-a for a, b in zip(steps, steps[1:])]
            playback.cadence(gaps, rate, panel=True)
            with self.assertRaises(ValueError):
                playback.cadence([2*tick]*len(gaps), rate, panel=True)
            with self.assertRaises(ValueError):
                playback.cadence([tick, 4*tick]+gaps[2:], rate, panel=True)

    def test_end_to_end_and_partial(self):
        proof = playback.check(self.data, self.expected, 90, RATE)
        self.assertEqual(proof['panel_frames'], 5)
        self.assertEqual(proof['median_panel_ms'], 33.367)
        self.assertTrue(proof['returned_to_cover'])
        d = copy.deepcopy(self.data)
        d['state']['bus']['devices'][0]['state']['decoded'] = 6
        d['display'] = d['display'][:6]
        d['scaler'], d['scaled'], d['panel'] = d['scaler'][:5], d['scaled'][:5], d['panel'][:8]
        with self.assertRaises(ValueError):
            playback.check(d, self.expected, 90, RATE)
        proof = playback.check(d, self.expected, 90, RATE, partial=True)
        self.assertEqual((proof['played'], proof['scaler_matches'], proof['panel_frames']), (4, 3, 2))
        self.assertFalse(proof['returned_to_cover'])

    def test_reject_each_broken_link(self):
        for key, ix, field, bad in [
            ('display', 3, 2, 'sha3'), ('display', 2, 1, 99), ('display', 0, 3, 'bad'),
            ('display', 3, 3, 'raw0'), ('display', 7, 2, 'bad'), ('display', 3, 0, 10),
            ('scaler', 3, -1, 'bad'), ('scaled', 4, 0, 100), ('scaled', 4, 2, 'lcd0'),
            ('panel', 6, 1, 'wrong buffer'), ('panel', 6, -1, 'bad'), ('panel', 6, 0, STEP*2),
        ]:
            with self.subTest(key=key, ix=ix, field=field), self.assertRaises(ValueError):
                d = copy.deepcopy(self.data)
                d[key][ix][field] = bad
                playback.check(d, self.expected, 90, RATE)
        for failure in ('dropped', 'short_audio', 'missing_cover', 'no_pause', 'injected', 'stall'):
            with self.subTest(failure=failure), self.assertRaises(ValueError):
                d = copy.deepcopy(self.data)
                if failure == 'dropped':
                    del d['panel'][6:8]
                elif failure == 'short_audio':
                    d['state']['bus']['devices'][1]['state']['channels'][7]['completed'] = 1
                elif failure == 'missing_cover':
                    d['panel'] = d['panel'][:-2]
                elif failure == 'injected':
                    d['play_writes'].append(1)
                elif failure == 'stall':
                    for row in d['panel'][8:]:
                        row[0] += playback.CLOCK
                playback.check(d, self.expected, 90, RATE, pause=(failure == 'no_pause'))

    def test_reopen_raw_card_does_not_import_files_or_reuse_state(self):
        camera = dict(body='gfx50s2', firmware='2.12', application_plan='startup',
                      sd_card=dict(present=True, write_protected=False,
                                   files={'FFMOD.CFG': {'source': 'config'}}))
        original = copy.deepcopy(camera)
        reopened = playback.reopen_config(camera, Path('capture.img'))
        self.assertEqual(camera, original)
        self.assertEqual(reopened['sd_card'], dict(present=True, write_protected=False, image='capture.img'))
        self.assertEqual(reopened['application_plan'], 'startup')
        with self.assertRaises(ValueError):
            playback.reopen_config(reopened, Path('other.img'))
        extra = copy.deepcopy(camera)
        extra['sd_card']['files']['DCIM/100_FUJI/DSCF0001.MOV'] = {'source': 'movie'}
        with self.assertRaises(ValueError):
            playback.reopen_config(extra, Path('capture.img'))

    def test_previous_clip_requires_both_covers_in_order(self):
        target, adjacent = self.expected[0], (999, 'last')
        a, b = (0, *target, 'A'), (1, *adjacent, 'B')
        selected, other = [a, b, b, a], [b, a, a, b]
        playback.check_covers(selected, selected, target, 'A', adjacent)
        playback.check_covers(other+selected, selected, target, 'A', adjacent, True)
        for before, after in [(other, selected), (selected, other),
                              (other+selected, other), (other+selected, selected[:-1]),
                              (other+[a, b, (2, *adjacent, 'C'), a], selected),
                              (other+selected, [a, b, (3, *target, 'A'), a]),
                              (other+selected, [a, b, b, (4, *target, 'C')])]:
            with self.assertRaises(ValueError):
                playback.check_covers(before, after, target, 'A', adjacent, True)
        with self.assertRaises(ValueError):
            playback.check_covers(selected, selected, target, 'A')

    def test_parameters_reject_partial_headers(self):
        extra = bytes.fromhex('01640028ffe100036711220100026833')
        self.assertEqual(playback.parameters(extra), bytes.fromhex('03000000671122020000006833'))
        for n in range(len(extra)):
            with self.subTest(n=n), self.assertRaises(ValueError):
                playback.parameters(extra[:n])


class TestStereo(unittest.TestCase):
    @staticmethod
    def signal(start, count):
        # Independent reference, expressed as signed samples in a 32-bit slot.
        out = bytearray()
        for i in range(start, start + count):
            left = (abs(60-i % 120)-30)*16384 + i % 256
            right = (abs(40-i % 80)-20)*24576 + i//256 % 256
            import struct
            out.extend(struct.pack('<ii', left*256, right*256))
        return bytes(out)

    def test_stereo_frame_id_and_padding(self):
        # Cross both the low-byte wrap and the 16-bit frame-number wrap.
        samples = self.signal(65519, 96096)
        self.assertEqual(playback.identify(samples), 65519)
        for ix in (0, 1, 4, 39875, len(samples) - 1):
            corrupt = bytearray(samples)
            corrupt[ix] ^= 1
            with self.subTest(ix=ix), self.assertRaises(ValueError):
                playback.identify(corrupt)
        for bad in (samples[:-2], samples[:100], bytes(len(samples)), samples[:8]+samples[:-8],
                    b''.join(samples[n+4:n+8]+samples[n:n+4] for n in range(0, len(samples), 8))):
            with self.assertRaises(ValueError):
                playback.identify(bad)

    def test_startup_padding_fails_even_if_copied_faithfully_to_player(self):
        samples = bytes(160*8) + self.signal(734920, 1280)
        rows = [[str(1440*1125), 'fff4f004', samples.hex()]]
        with self.assertRaises(playback.StartupSilence) as caught:
            playback.tx_signal(samples, rows)
        obs = caught.exception.proof
        self.assertEqual(obs['leading_zero_samples'], 160)
        self.assertEqual(obs['matched_mic_samples'], 1280)
        self.assertEqual(obs['mic_phase_mod_983040'], 734920)
        self.assertEqual(obs['pcm_sha256'], obs['tx_sha256'])
        with self.assertRaisesRegex(ValueError, 'serial output'):
            playback.tx_signal(samples, [[rows[0][0], rows[0][1], '00'*len(samples)]])

    def test_delay_only_moves_shutter_and_later_events(self):
        import replay
        baseline, at, length = replay.schedule(160, 10, 'ex', False, False, False)
        later, same, end = replay.schedule(160, 10, 'ex', False, False, False, 50)
        self.assertEqual((at, length + 50), (same, end))
        self.assertEqual([dict(e, at_ms=e['at_ms'] + (50 if e['at_ms'] > at else 0))
                          for e in baseline], later)
        for delay in (-1, 2001):
            with self.assertRaises(ValueError):
                replay.schedule(80, 2, 'auto', False, False, False, delay)

    def test_serial_blocks_use_real_lengths_and_do_not_consume_the_monitor_tail(self):
        samples = self.signal(61183, 720 + 1248)
        rows = [[str(720*1125), 'fff4f004', samples[:5760].hex()],
                [str(1968*1125), 'fff4f004', samples[5760:].hex()],
                [str(2688*1125), 'fff78004', '00'*5760]]
        verified = playback.tx_signal(samples, rows)
        self.assertEqual(verified['recorded_samples_per_channel'], 1968)
        self.assertEqual(verified['tx_samples_per_channel'], 1968)
        self.assertEqual(verified['monitor_silence_samples'], 720)
        self.assertEqual(verified['mic_phase_mod_983040'], 61183)
        self.assertEqual(verified['pcm_sha256'], verified['tx_sha256'])
        for i, field, bad in [(1, 2, '00'*9984), (1, 0, '441000'), (0, 1, 'deadbeef'),
                              (0, 2, rows[0][2][16:]), (2, 2, 'ff'*5760), (1, 1, 'fff78004')]:
            with self.subTest(i=i, field=field), self.assertRaises(ValueError):
                wrong = copy.deepcopy(rows)
                wrong[i][field] = bad
                playback.tx_signal(samples, wrong)


class CheckedInPlays(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        import json
        base = ROOT/'mac-emulator'
        cls.pins = json.loads((base/'pin.json').read_bytes())
        cls.receipt = json.loads((base/'examples/movie-r23-playback.json').read_bytes())
        cls.clips = cls.receipt['recordings']

    def test_package_and_playback_pins(self):
        import check_card as card
        from hashlib import sha256
        self.assertFalse(self.receipt['hardware_verified'])
        for key, opt, files in (('V1.2', card.VIDEO_12_ZIP_SHA, card.VIDEO_12_FILES),
                                ('V1.2F', card.VIDEO_FHD_ZIP_SHA, card.VIDEO_FHD_FILES)):
            pkg = self.receipt['packages'][key]
            self.assertFalse(pkg['hardware_verified'])
            self.assertLessEqual(pkg['packed_bytes'], pkg['capacity'])
            self.assertEqual(pkg['sha256'], opt)
            self.assertEqual(pkg['files'], {k: v[1] for k, v in files.items()})
            self.assertEqual(pkg['files']['FFMOD.CFG'], card.FILES['FFMOD.CFG'][1])
        for key in ('playback', 'sound'):
            model = self.receipt['models'][key]
            patch = ROOT/'mac-emulator'/'patches'/('gfx50s2-'+key+'.patch')
            self.assertEqual(model['commit'], self.pins['commit'])
            self.assertEqual(model['patch'], self.pins[key+'_patch_sha256'])
            self.assertEqual(model['patch'], sha256(patch.read_bytes()).hexdigest())
        self.assertNotEqual(card.VIDEO_FHD_ZIP_SHA, card.VIDEO_12_ZIP_SHA)

    def test_no_missing_frames_or_synthetic_field_passes(self):
        from collections import Counter
        known = playback.mac.movie.simulator_hashes()
        total = self.receipt['totals']
        self.assertEqual(total['movies'], len(self.clips))
        self.assertEqual(total['frames'], sum(m['frames'] for m in self.clips.values()))
        self.assertEqual(total['exact_seeks'], sum(m['avfoundation']['exact_seeks'] for m in self.clips.values()))
        self.assertEqual(len(self.clips), len({m['sha256'] for m in self.clips.values()}))
        counts = Counter()
        for key, clip in self.clips.items():
            with self.subTest(key=key):
                n = clip['frames']
                self.assertIn(clip['sha256'], known)
                self.assertEqual(clip['fps'], '30000/1001')
                self.assertEqual(clip['pcm']['samples_per_channel'] * 5, 8008 * n)
                self.assertEqual(clip['pcm']['channels'], 2)
                self.assertEqual(clip['pcm']['depth'], 24)
                self.assertTrue(clip['avplayer']['passed'] and clip['avplayer']['seek_resumed'])
                self.assertEqual(clip['avplayer']['sampled_frames'], n)
                self.assertEqual(clip['avplayer']['stalls'], 0)
                self.assertGreater(clip['avfoundation']['exact_seeks'], 0)
                screen = clip['panel']
                self.assertTrue(screen['returned_to_cover'])
                self.assertEqual(screen['audio_dma_blocks'], 66*(n//30)+1)
                for part in ('compressed_packets_matched', 'played', 'scaler_matches',
                             'panel_frames', 'distinct_surfaces'):
                    self.assertEqual(screen[part], n)
                self.assertAlmostEqual(screen['median_panel_ms'], 33.367, places=2)
                if clip['trial'] == 'cold':
                    self.assertTrue(clip['second_file_identical'] and clip['second_panel_identical'])
                if clip['settings']['stock']:
                    self.assertEqual(clip['pixel_format'], 'yuv420p')
                    self.assertEqual((clip['width'], clip['height']), (1920, 1080))
                    counts.update(stock=n)
                    continue
                counts.update(clip['slices'])
                self.assertEqual(sum(clip['slices'].values()), n)
                self.assertEqual(clip['avfoundation']['v210_planar_sha256'], clip['planar_sha256'])
                self.assertEqual(clip['pixel_format'], 'yuv422p10le')
                self.assertEqual(clip['width'], 1920 if clip['package'] == 'V1.2F' else 2656)
                self.assertEqual(clip['unique_pictures'], n)
                exact = clip['slices'].get('EX', 0)
                self.assertEqual(clip['all_pixels_exact'], exact == n)
                self.assertEqual(clip['source_samples_checked'], exact*clip['width']*clip['height']*2)
                centers = sum(2 * int(k[2:])**2 * v for k, v in clip['slices'].items() if k != 'EX')
                self.assertEqual(clip['center_samples_checked'], centers)
                self.assertEqual('stereo' in clip, clip['pcm']['non_silent'])
                if 'stereo' in clip:
                    tx = clip['stereo']
                    self.assertFalse(tx['speaker_verified'])
                    self.assertEqual(tx['tx_sha256'], tx['pcm_sha256'])
                    self.assertEqual(tx['tx_samples_per_channel'], clip['pcm']['samples_per_channel'])
                    self.assertEqual(clip['pcm']['active_channels'], [1, 2])
                    self.assertEqual(clip['cold_replay']['panel_sha256'], screen['panel_sha256'])
                    self.assertEqual(clip['cold_replay']['panel_frames'], n)
                    self.assertLess(abs(tx['tx_minus_first_scan_ms']), 34)
        self.assertEqual(total['frame_types'], dict(counts))
        self.assertEqual(set(counts), {'stock', 'EX', 'DC160', 'DC256', 'DC320'})
        self.assertGreaterEqual(total['sound_samples_per_channel'], 2*(96096+240240))

    def test_same_files_across_readers_and_raw_card_reboots(self):
        readers = self.receipt['reader_comparison']
        self.assertEqual(set(readers), {'R23 RC1', 'V1.1', 'V1.2F', 'V1.2'})
        for version, reader in readers.items():
            self.assertEqual(reader['cpu_budget'], 1)
            for size, package in (('1920', 'V1.2F'), ('2656', 'V1.2')):
                test = reader['tests'][size]
                self.assertEqual(test['movie_sha256'],
                                 self.clips[package+'-immediate-full-sound-2s']['sha256'])
                passed = size == '1920' or version == 'V1.2'
                self.assertIs(test['passed'], passed)
                self.assertEqual(test['panel_frames'], 60 if passed else 0)
        for version in ('V1.2F', 'V1.2'):
            for label in ('off-sound-2s', 'full-sound-2s', 'full-sound-5s', 'texture-sound-2s'):
                movie = self.clips[version+'-immediate-'+label]
                cold = movie['cold_replay']
                self.assertTrue(cold['raw_card'])
                self.assertEqual(cold['cpu_budget'], 1)
                self.assertEqual(cold['preserved_movie_sha256'], movie['sha256'])
                for field in ('panel_sha256', 'display_sha256', 'sequence_sha256'):
                    self.assertEqual(cold[field], movie['panel'][field])
                self.assertEqual(cold['stereo']['tx_sha256'], movie['stereo']['pcm_sha256'])
                for obs in (movie['stereo'], cold['stereo']):
                    self.assertFalse(obs['speaker_verified'])
                    self.assertEqual(obs['leading_zero_samples'], 0)
                    self.assertEqual(obs['matched_mic_samples'], movie['pcm']['samples_per_channel'])
                    self.assertLess(abs(obs['tx_minus_first_scan_ms']), 34)

    def test_mac_pass_does_not_clear_camera_or_audio_failures(self):
        stress = self.receipt['stress']
        known = playback.mac.movie.simulator_hashes()
        for clip in stress.values():
            self.assertIn(clip['sha256'], known)
            self.assertNotIn(clip['sha256'], {c['sha256'] for c in self.clips.values()})
        for key in ('F10', 'Qoffset'):
            item = stress[key]
            self.assertTrue(item['avplayer']['passed'])
            self.assertFalse(item['passed'])
            self.assertEqual(item['video_immediate']['panel_frames'], 300)
            self.assertEqual(item['raw_card']['preserved_movie_sha256'], item['sha256'])
            self.assertEqual(item['raw_card']['cpu_budget'], 1)
            self.assertLess(item['raw_card']['panel_unique'], 20)
            self.assertEqual(item['reimport']['cpu_budget'], 1)
            self.assertFalse(item['reimport']['passed'])
            self.assertEqual(item['diagnostic_only']['cpu_budget'], 4)
            self.assertEqual(item['diagnostic_only']['panel_frames'], 300)
        for key in ('Q2offset', 'Q10'):
            item = stress[key]
            self.assertFalse(item['passed'])
            self.assertEqual(item['pcm']['leading_zero_samples'], [160, 160])
            tx = item['stereo']
            self.assertEqual(tx['leading_zero_samples'], 160)
            self.assertEqual(tx['tx_sha256'], tx['pcm_sha256'])
            self.assertEqual(tx['matched_mic_samples']+160, item['pcm']['samples_per_channel'])

    def test_two_takes_preserve_both_files_and_reject_missing_mic_samples(self):
        known = playback.mac.movie.simulator_hashes()
        for version in ('V1.2F', 'V1.2'):
            trial = self.receipt['split_takes'][version]
            self.assertEqual(trial['passed'], version == 'V1.2F')
            self.assertEqual(trial['shutter_interval_ms'], 10300)
            self.assertGreater(trial['chart_id_gap'], 0)
            pair = trial['recordings']
            hashes = [item['sha256'] for item in pair]
            self.assertEqual(len(set(hashes)), 2)
            self.assertEqual(hashes[0], self.clips[version+'-immediate-full-dense-sound-5s']['sha256'])
            for n, take in enumerate(pair):
                self.assertIn(take['sha256'], known)
                self.assertEqual(take['slices'], {'EX': 150})
                self.assertEqual(take['first_timecode'], n*150)
                self.assertEqual(take['avfoundation']['v210_planar_sha256'], take['planar_sha256'])
                self.assertEqual(take['avplayer']['sampled_frames'], 150)
                self.assertTrue(take['avplayer']['passed'])
                cold = take['reopened_card']
                self.assertTrue(cold['raw_card'])
                self.assertIs(cold['previous_selected'], n == 0)
                self.assertEqual(cold['movies_preserved'], hashes)
                self.assertEqual(cold['preserved_movie_sha256'], hashes[n])
                self.assertEqual(cold['panel_frames'], 150)
                self.assertEqual(cold['compressed_packets_matched'], 150)
                self.assertTrue(cold['returned_to_cover'])
                if n:
                    self.assertEqual(cold['panel_sha256'], take['same_session']['panel_sha256'])
                    self.assertEqual(cold['stereo']['tx_sha256'], take['stereo']['tx_sha256'])
                audio = cold['stereo']
                self.assertEqual(audio['pcm_sha256'], audio['tx_sha256'])
                self.assertEqual(audio['leading_zero_samples'], 160 if n and not trial['passed'] else 0)
                self.assertEqual(audio['matched_mic_samples']+audio['leading_zero_samples'], 240240)

    def test_pause_and_controls_are_separate(self):
        for version, p in self.receipt['pause_resume'].items():
            clip = self.clips[version+'-auto-1']
            self.assertEqual((p['frames'], p['sha256']), (60, clip['sha256']))
            self.assertGreater(p['max_panel_gap_ms'], 500)
            self.assertEqual(p['panel_sha256'], clip['panel']['panel_sha256'])
        self.assertEqual(len(self.receipt['pause_resume']), 2)
        failed = self.receipt['high_frame_rate_controls']
        self.assertEqual(failed['60000/1001']['missing_scaled_indices'], [114])
        self.assertEqual(failed['60000/1001']['panel_unique'], 179)
        for key, control in failed.items():
            self.assertFalse(control['passed'])
            self.assertTrue(control['avplayer']['passed'])
            if key in ('60', '120'):
                self.assertEqual(control['decoded_for_play'], 0)
        pattern = self.receipt['generated_prores_422']
        self.assertEqual(pattern['sha256'], playback.mac.PRORES_PATTERN)
        self.assertTrue(pattern['pcm']['non_silent'])
