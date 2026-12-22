"""The 4:2:2 path must survive a real independent decode, not only a tag check."""
from pathlib import Path
from fractions import Fraction
import json
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import movie_checks
import movie_geometry as g
import movie_422
import movie_profile
import record
import run


class RecordingDefaults(unittest.TestCase):
    def test_quantization_budget_is_per_take_and_opt_in_for_noise(self):
        self.assertEqual(movie_422.texture_offset(0, '250', 15000), 0)
        for side, fps, n, offset in [(512, '60', 300, 0), (512, '60', 1200, 18),
                                     (512, '64', 960, 14), (768, '60', 300, 15),
                                     (768, '60', 600, 20), (848, '60', 480, 20)]:
            self.assertEqual(movie_422.texture_offset(side, fps, n), offset)
        for bad in [(768, '64', 960), (848, '60', 600), (256, '60', 300)]:
            with self.assertRaises(ValueError):
                movie_422.texture_offset(*bad)

    def test_large_trace_survives_a_pipe_without_leaving_a_dump(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            cli = [sys.executable, '-IB', '-c',
                   'print(" " * (2**21) + \'{"summary": "a  b", "state": [42]}\')']
            self.assertEqual(run.replay(cli, d, run.session_env('record'), 10),
                             {'summary': 'a  b', 'state': [42]})
            self.assertEqual(list(d.iterdir()), [])
            with self.assertRaises(subprocess.CalledProcessError):
                run.replay([sys.executable, '-IB', '-c', 'exit(3)'], d, {}, 10)
            with self.assertRaises(json.JSONDecodeError):
                run.replay([sys.executable, '-IB', '-c', 'print("{")'], d, {}, 10)
            self.assertEqual(list(d.iterdir()), [])

    def test_staging_removes_private_files_and_never_replaces_an_output(self):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'result'
            with self.assertRaisesRegex(OSError, 'simulated failure'):
                with record.staging(dest) as stage:
                    (stage / 'card.img').write_bytes(b'mock private input')
                    raise OSError('simulated failure')
            self.assertFalse(dest.exists())
            self.assertFalse(stage.exists())
            with record.staging(dest) as stage:
                (stage / 'card.img').write_bytes(b'mock private input')
                (stage / 'deliver').mkdir()
                (stage / 'deliver/report.json').write_text('{}')
            self.assertEqual(list(dest.iterdir()), [dest / 'report.json'])
            with self.assertRaises(ValueError):
                with record.staging(dest):
                    self.fail('entered an existing output')
            self.assertEqual((dest / 'report.json').read_text(), '{}')

    def test_default_recording_and_legacy_diagnostics(self):
        self.assertEqual(record.recording_chroma(None, None), '422')
        self.assertEqual(record.recording_chroma('422', None), '422')
        self.assertEqual(record.recording_chroma('420', None), '420')
        self.assertIsNone(record.recording_chroma(None, 120))
        for chroma in ['422', '420']:
            with self.assertRaises(ValueError):
                record.recording_chroma(chroma, 60)

    def test_limits_build_cannot_offer_422(self):
        pin = json.loads((run.HERE / 'pin.json').read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / 'fujimod-emulator').write_bytes(b'demo')
            for key in ['limits_patch_sha256', 'intra_patch_sha256', 'patch_sha256']:
                receipt = dict(patch=pin[key], executable=run.sha(b'demo'), commit=pin['commit'])
                (d / 'build.json').write_text(json.dumps(receipt))
                run.check_build(d, 'extended')
                if key == 'patch_sha256':
                    run.check_build(d, 'extended422')
                else:
                    with self.assertRaisesRegex(ValueError, '4:2:2'):
                        run.check_build(d, 'extended422')
                if key != 'limits_patch_sha256':
                    run.check_build(d, '422')
                else:
                    with self.assertRaisesRegex(ValueError, '4:2:2'):
                        run.check_build(d, '422')

    def test_encoding_zero_frames_never_falls_back_to_an_old_encoder(self):
        import movie_422
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(movie_422, 'compile_encoder', return_value='/usr/bin/true'), \
                    patch.object(run, 'replay', return_value={'old': True}):
                with self.assertRaisesRegex(ValueError, 'Expected 90'):
                    movie_422.replay([], Path(tmp), {}, 1, '1920x1080', '29.97', 90)


class IntraSizes(unittest.TestCase):
    def test_large_frames_extend_the_host_timeout_only(self):
        self.assertEqual(record.host_limit(3, '1920x1080', '60', 1), 420)
        self.assertEqual(record.host_limit(60, '3840x2160', '60', 1), 1920)
        self.assertEqual(record.host_limit(120, '1920x1080', '120', 1), 2280)
        self.assertGreater(record.host_limit(60, '3840x2160', '120', 1), 2400)
        limit = record.host_limit(60, '4032x3024', '250', 1)
        self.assertGreater(limit, 7200)
        self.assertEqual(record.host_limit(60, '4032x3024', '250', 2), 2 * limit)

    def test_new_slots(self):
        for size, dma, slots in [('4032x2268', 4032, 4), ('4032x3024', 4032, None),
                                 ('3840x2880', 3840, None)]:
            w, h = g.SIZES[size]
            packed, y0l2 = g.strides(w)
            self.assertEqual(packed, dma*8//3)
            layout = g.buffer_layout(size)
            self.assertLessEqual(layout['total_bytes'], 1 << 30)
            self.assertLessEqual(packed*g.aligned(h, 16), layout['slot_bytes'][0])
            self.assertLessEqual(y0l2*g.aligned(h, 16)//2, layout['slot_bytes'][1])
            self.assertTrue(g.geometry_rows(size))
            if slots is None:
                with self.assertRaises(ValueError):
                    g.geometry_rows(size, True)
            else:
                self.assertEqual(g.buffer_layout(size, True)['slots'], slots)

    def test_levels_422_use_coded_dimensions(self):
        for size, fps, level in [('3840x2160', '120', 60), ('3840x2160', '240', 61),
                               ('3840x2160', '250', 61), ('2560x1440', '250', 60),
                               ('4032x2268', '29.97', 52), ('4032x2268', '120', 61),
                               ('4032x2268', '250', 62), ('4032x3024', '29.97', 60),
                               ('4032x3024', '250', 62), ('3840x2880', '60', 60)]:
            self.assertEqual(g.level_for(size, fps, '422'), level)
            with self.assertRaises(ValueError):
                g.level_for(size, fps, '420')
            self.assertIsNotNone(record.recording_actions(6, False, 0, fps, size, '422'))
        for size, fps in [('4032x2268', '144'), ('3840x2160', '59.94'), ('4096x2160', '120')]:
            with self.assertRaises(ValueError):
                g.level_for(size, fps, '422')


class PublishedResults(unittest.TestCase):
    def test_long_recordings_pairs_film_control_and_bitrate(self):
        proof = json.loads((run.HERE / 'examples/movie-422.json').read_bytes())
        clips, sessions = proof['recordings'], proof['sessions']
        self.assertEqual(clips['limit250']['frames'], 15000)
        self.assertEqual(clips['latest64']['frames'], 3840)
        self.assertEqual(sessions['latest64']['delay_ms'], 2000)
        self.assertEqual(clips['r238T']['dma_ids'], clips['r23std']['dma_ids'])
        self.assertEqual(clips['r238T']['video_payload_sha256'],
                         clips['r23std']['video_payload_sha256'])
        self.assertGreater(clips['g848']['video_bps'], 230000000)
        pairs = [s for s in sessions.values() if len(s['files']) == 2]
        self.assertGreaterEqual(len(pairs), 10)
        self.assertEqual(len(pairs), proof['totals']['two_take_sessions'])
        self.assertEqual(len(sessions), proof['totals']['sessions'])
        pin = json.loads((run.HERE / 'pin.json').read_bytes())
        # This archived set was produced by the host-codec builds.
        self.assertEqual(proof['current_build'], pin['packed_patch_sha256'][:10])
        self.assertEqual({row['patch'] for row in proof['builds'].values()},
                         {pin['intra_patch_sha256'], pin['studio_patch_sha256'],
                          pin['color_patch_sha256'], pin['packed_patch_sha256']})
        for s in sessions.values():
            w, h = g.SIZES[s['size']]
            self.assertEqual(s['host_chroma_bytes_per_frame'], 0 if 'packed_readback' in s else w*h)
            rate = movie_profile.RATES[s['requested_fps']]
            self.assertEqual(s['active_10bit_422_Bps'], round(w*h*5*rate/2))
            src, dst = g.strides(w)
            self.assertEqual(s['two_buffer_rw_Bps'], round((2*src+dst)*h*rate))
            if s['grain_side']:
                for key in s['files']:
                    c = clips[key]
                    self.assertLessEqual(c['peak_one_second_bps'], 320000000 if s.get('fine_422') else 240000000)
                    self.assertLessEqual(c['max_grain_mae'], 12)
                    self.assertEqual(s['texture_qp_offset'], movie_422.texture_offset(
                        s['grain_side'], s['requested_fps'], c['frames']))

    def test_accepted_files_have_independent_chroma_and_exact_clocks(self):
        proof = json.loads((run.HERE / 'examples/movie-422.json').read_bytes())
        expected = {'stock': 90, 'f60': 300, 'f120': 600, 'window': 150, 'u60': 300,
                    'u120': 360, 'u240': 720, 'u250': 1500, 'wide250': 1500, 'four43': 90,
                    'u120long': 7200, 'peak250': 1500, 'two60': 7200, 'color60': 300,
                    'original2k60': 1800, 'two120': 14400, 'color240': 720, 'ucolor250': 1500,
                    'u250long': 15000, 'fine250': 1500}
        clips = proof['recordings']
        for name, n in expected.items():
            self.assertEqual(clips[name]['frames'], n)
        names = []
        for key, session in proof['sessions'].items():
            rate = session['requested_fps']
            hz = movie_profile.RATES[rate]
            count = session['seconds'] * round(hz)
            self.assertEqual(session['receiver_period_ticks'] * hz, 54000000)
            self.assertEqual(session['resz_jobs'], count * len(session['files']))
            self.assertEqual(session['instructions_per_tick'], movie_profile.CPU_BUDGET.get(rate, 1))
            self.assertEqual(proof['builds'][session['build']]['commit'], proof['upstream'])
            previous = -1
            for i, name in enumerate(session['files']):
                names.append(name)
                c = clips[name]
                self.assertEqual(c['profile'], 'High 4:2:2 Intra')
                self.assertEqual(c['pixel_format'], 'yuv422p10le')
                self.assertEqual(c['bits_per_component'], 10)
                self.assertEqual(c['level'], g.level_for(session['size'], rate, '422'))
                self.assertLessEqual(c['max_chroma_error'], 4)
                self.assertTrue(c['avfoundation_v210_verified'])
                self.assertTrue(c['avcc_matches_sps'])
                self.assertEqual(c['idr_frames'], count)
                self.assertGreater(c['exact_seeks'], 0)
                for field in ['frames', 'unique_frames', 'chroma_frames', 'luma_step_frames',
                              'timecode_samples']:
                    self.assertEqual(c[field], count, name)
                self.assertEqual(c['motion_steps'], count - 1)
                self.assertEqual(c['first_tmcd'], i * count // (2 if rate == '59.94' else 1))
                self.assertEqual(Fraction(c['fps']), hz)
                self.assertEqual(c['pcm_per_channel'] * hz, count * 48000)
                self.assertAlmostEqual(c['seconds'], float(count / hz), places=5)
                self.assertAlmostEqual(c['queue_hz'], 1000 * (count-1) / c['input_span_ms'],
                                       delta=0.002)
                first, last = c['dma_ids']
                self.assertGreater(first, previous)
                self.assertEqual(last-first+1, count)
                previous = last
                for field in ['sha256', 'video_payload_sha256']:
                    self.assertRegex(c[field], r'^[0-9a-f]{64}$')
        self.assertCountEqual(names, list(clips))
        self.assertEqual(proof['totals']['files'], len(names))
        for total, prop in [('decoded_frames', 'frames'), ('exact_seeks', 'exact_seeks')]:
            self.assertEqual(proof['totals'][total], sum(c[prop] for c in clips.values()))


class ChromaTests(unittest.TestCase):
    def test_avcc_and_422_sps_must_agree_including_level_and_bit_depth(self):
        avcc = bytes.fromhex('01 7a 10 3c ff e1 00 06 67 7a 10 3c b6 cb 01 00 02 68 ee')
        movie_checks.check_avcc_422(avcc, 60)
        for offset in [0, 1, 2, 3, 4, 5, 7, 8, 9, 10, 11, 12, 13, 14, 16, 17]:
            with self.subTest(offset=offset), self.assertRaises(ValueError):
                bad = bytearray(avcc)
                bad[offset] ^= 0x40
                movie_checks.check_avcc_422(bad, 60)
        for n in range(len(avcc)):
            with self.assertRaises(ValueError):
                movie_checks.check_avcc_422(avcc[:n], 60)
        with self.assertRaises(ValueError):
            movie_checks.check_avcc_422(avcc, 52)

    def test_only_one_length_prefixed_idr_can_fill_a_video_sample(self):
        pic = bytes.fromhex('00 00 00 03 65 88 84')
        packet = dict(stream_index=0, size='7', pos='0')
        audio = dict(stream_index=1)
        movie_checks.check_idrs(pic*2, 0, [packet, audio, dict(packet, pos=7)], 2)
        for data, packets in [(pic, [packet]*2), (pic*2, [packet]),
                              (pic*2, [packet, dict(packet, pos=8)]),
                              (pic*2, [packet, dict(packet, pos=7, size=6)]),
                              (pic*2, [dict(packet, pos=-1), dict(packet, pos=7)]),
                              (pic.replace(b'\x65', b'\x41')*2, [packet, dict(packet, pos=7)])]:
            with self.assertRaises(ValueError):
                movie_checks.check_idrs(data, 0, packets, 2)

    def test_tags_alone_do_not_prove_independent_chroma_or_ten_bits(self):
        def tile(sequence, collapse=False, rounded=False):
            y = [448 if rounded else 448 + x // 24 for x in range(96)] * 4
            def channel(a, b):
                return [v for j in range(4)
                        for v in [b if (sequence + (0 if collapse else j)) % 2 else a] * 48]
            return struct.pack('<768H', *y, *channel(257, 766), *channel(769, 254))
        a, b = tile(658), tile(659)
        self.assertEqual(movie_checks.check_422_tile(a+b, 2, 658), 0)
        for bad in [a+a, b+a, a+tile(659, True), tile(658, rounded=True)+b, a+b[:-2]]:
            with self.assertRaises(ValueError):
                movie_checks.check_422_tile(bad, 2, 658)

    def test_420_and_8bit_streams_are_rejected_by_default(self):
        base = dict(codec_name='h264', profile='High 4:2:2 Intra', pix_fmt='yuv422p10le',
                    bits_per_raw_sample='10', width=1920, height=1080)
        movie_checks.check_format(base, 1920, 1080)
        for invalid in [dict(profile='High'), dict(bits_per_raw_sample='8'), dict(width=2048),
                        dict(pix_fmt='yuv420p'), dict(pix_fmt='yuv422p'), dict(codec_name='hevc')]:
            with self.assertRaises(ValueError):
                movie_checks.check_format(dict(base, **invalid), 1920, 1080)
        movie_checks.check_format(dict(base, pix_fmt='yuv420p', bits_per_raw_sample='8'),
                                  1920, 1080, '420')


def codec_available():
    return all(shutil.which(t) for t in ('cc', 'pkg-config', 'ffmpeg', 'ffprobe')) and not (
        subprocess.call(['pkg-config', '--exists', 'x264']))


@unittest.skipUnless(codec_available(), 'Requires libx264 headers, FFmpeg, pkg-config and cc')
class EncoderTests(unittest.TestCase):
    def test_texture_budget_uses_the_input_not_a_marker_address(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            c = d / 'test.c'
            c.write_text('#define main worker_main\n#include "x264_422.c"\n#undef main\n' + r'''
int main(void) {
    uint16_t rows[16][24] = {{0}};
    for (int y = 0; y < 16; y++)
        for (int x = 8; x < 16; x++)
            rows[y][x] = 940;
    if (busy_luma(rows[0], 24)) return 1;  /* single bar edge */
    for (int y = 0; y < 16; y++)
        for (int x = 0; x < 16; x++)
            rows[y][x] = (x * 379 + y * 109) % 880;
    if (!busy_luma(rows[0], 24)) return 2;
    return 0;
}
''')
            flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'x264'], text=True)
            import shlex
            subprocess.run(['cc', '-std=c11', '-I', run.HERE, c, '-o', d/'test',
                            *shlex.split(flags)], check=True)
            subprocess.run([d/'test'], check=True)

    def test_odd_chroma_is_independent_of_the_upper_row(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe = movie_422.compile_encoder(Path(tmp))
            w, h = 1920, 1080
            pitch = 8192
            block = sum(n << p for n, p in zip([411, 411, 633, 633, 257, 769],
                                                 [0, 20, 32, 52, 10, 42]))
            row = (struct.pack('<Q', block) * (w // 2)).ljust(pitch, b'\0')
            y0l2 = row * (h // 2)
            odd = struct.pack('<HH', 766, 254) * (w * h // 4)
            cmd = [exe, str(w), str(h), '60', '1', '42']
            result = subprocess.run(cmd, input=y0l2 + odd, capture_output=True, check=True)
            data = result.stdout
            nals = []
            for kind in (7, 8, 5):
                n, = struct.unpack_from('<I', data)
                nal, data = data[4:4+n], data[4+n:]
                self.assertEqual(len(nal), n)
                self.assertEqual(nal[:4], b'\0\0\0\1')
                self.assertEqual(nal[4] & 31, kind)
                nals.append(nal)
            self.assertEqual(data, b'')
            stream = b''.join(nals)
            metadata = json.loads(subprocess.check_output([
                'ffprobe', '-v', 'error', '-f', 'h264', '-show_streams', '-of', 'json', '-'],
                input=stream))['streams'][0]
            self.assertEqual((metadata['pix_fmt'], metadata['level']), ('yuv422p10le', 42))
            raw = subprocess.check_output(['ffmpeg', '-v', 'error', '-xerror', '-f', 'h264',
                     '-i', '-', '-vf', 'crop=16:16:96:16', '-f', 'rawvideo', '-'], input=stream)
            yuv = struct.unpack('<512H', raw)
            for plane, width, even, lower in [(0, 16, 411, 633), (256, 8, 257, 766),
                                              (384, 8, 769, 254)]:
                for y in range(16):
                    i = plane + width * y
                    for value in yuv[i:i+width]:
                        self.assertAlmostEqual(value, lower if y % 2 else even, delta=2)
            for damaged in (b'', y0l2 + odd[:-2], y0l2 + b'\xff\xff' + odd[2:]):
                bad = subprocess.run(cmd, input=damaged, capture_output=True)
                self.assertNotEqual(bad.returncode, 0)
                self.assertFalse(bad.stdout)


if __name__ == '__main__':
    unittest.main()
