"""Field acceptance keeps displayed pictures, exact timestamps and recorded quality distinct."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

TOOLS = Path(__file__).resolve().parents[2] / 'tools'
sys.path.insert(0, str(TOOLS))


def fixture(dst, codec='prores', audio=True):
    args = ['ffmpeg', '-nostdin', '-v', 'error', '-f', 'lavfi', '-i',
            'testsrc2=size=640x360:rate=30000/1001:duration=2']
    if audio:
        args += ['-f', 'lavfi', '-i', 'sine=frequency=800:duration=2.002:sample_rate=48000',
                 '-c:a', 'pcm_s24le', '-ac', '2']
    if codec == 'prores':
        args += ['-c:v', 'prores_ks', '-profile:v', '2', '-pix_fmt', 'yuv422p10le']
    else:
        args += ['-c:v', 'libx264', '-pix_fmt', 'yuv420p']
    subprocess.run(args + ['-threads', '2', '-movflags', '+faststart', dst], check=True)


@unittest.skipUnless(sys.platform == 'darwin' and shutil.which('swiftc') and shutil.which('ffmpeg'),
                     'requires a Mac with AVFoundation and FFmpeg')
class TestTimedPlay(unittest.TestCase):
    def test_play_then_seek_and_fail_on_broken_input(self):
        with tempfile.TemporaryDirectory() as tmp:
            exe, path = Path(tmp)/'play', Path(tmp)/'anonymous.mov'
            fixture(path)
            subprocess.run(['swiftc', '-O', '-parse-as-library', TOOLS/'play_movie.swift',
                            '-o', exe], check=True, timeout=90)
            result = subprocess.run([exe, path], capture_output=True, text=True, timeout=25)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            receipt = json.loads(result.stdout)
            self.assertNotIn('anonymous', result.stdout)
            self.assertTrue(receipt['reached_end'])
            self.assertTrue(receipt['seek_resumed'])
            self.assertLess(receipt['first_pts'], 0.09)
            self.assertGreater(receipt['last_pts'], 1.9)
            self.assertGreater(receipt['sampled_frames'], 35)
            self.assertGreater(receipt['changed_samples'], 10)
            self.assertGreater(receipt['wall_seconds'], 1.75)
            self.assertLess(receipt['wall_seconds'], 3.5)
            path.write_bytes(b'invalid MOV')
            result = subprocess.run([exe, path], capture_output=True, text=True, timeout=25)
            self.assertNotEqual(result.returncode, 0)
            self.assertNotIn('anonymous', result.stdout)
            self.assertFalse(json.loads(result.stdout)['passed'])


class TestAcceptance(unittest.TestCase):
    def test_pcm_channel_peaks_and_partial_bytes(self):
        import check_playback as playback
        import io
        import struct
        pcm = struct.pack('<iiiiii', 0, 0, -(1 << 30), 0, (1 << 30)-1, 0)
        class Partial(io.BytesIO):
            def read(self, n=-1):
                return super().read(min(n, 7))
        info = playback.audio_stats(Partial(pcm), 2, 3)
        self.assertEqual(info['peaks_dbfs'], [-6.02, None])
        self.assertEqual(info['active_channels'], [1])
        self.assertTrue(info['non_silent'])
        self.assertFalse(playback.has_stereo(info))
        self.assertEqual(info['leading_zero_samples'], [1, 3])
        self.assertEqual(info['trailing_zero_samples'], [0, 3])
        runs = bytes(160*8)+struct.pack('<iiii', 0, 1, 256, 0)+bytes(5*8)
        both = playback.audio_stats(Partial(runs), 2, 167)
        self.assertTrue(playback.has_stereo(both))
        self.assertEqual(both['leading_zero_samples'], [161, 160])
        self.assertEqual(both['trailing_zero_samples'], [5, 6])
        self.assertFalse(playback.has_stereo(dict(active_channels=[1, 3])))
        self.assertTrue(playback.has_stereo(dict(active_channels=[1, 2, 4])))
        self.assertFalse(playback.audio_stats(Partial(bytes(24)), 2, 3)['non_silent'])
        for n in (19, 23, 25):
            with self.assertRaises(ValueError):
                playback.audio_stats(Partial(bytes(n)), 2, 3)

    def test_field_pair_separates_source_silence_center_and_display(self):
        import check_playback as playback
        def control():
            return dict(sha256='a', source='unverified', fhd_baseline=True, frames=60,
                        playback=dict(passed=True, sampled_frames=60), pcm=dict(non_silent=True, active_channels=[1, 2]))

        def take():
            return dict(sha256='b', source='unverified', fhd_baseline=False, fhd_422=True,
                        target_format=False, frames=60, playback=dict(passed=True, sampled_frames=60),
                        pcm=dict(non_silent=True, active_channels=[1, 2]), slices={'EX': 60}, peak_video_bytes=200000,
                        pixel_format='yuv422p10le', progressive=True,
                        constant_fps=True, first_keyframe=True)
        result = playback.field_pair([control(), take()], True)
        self.assertTrue(result['files_ready'])
        self.assertEqual(result['camera_playback'], 'unverified')
        self.assertFalse(playback.field_pair([control(), take()], False)['files_ready'])
        for edit in (dict(source='known_simulator'), dict(pcm=dict(non_silent=False)),
                     dict(pcm=dict(non_silent=True, active_channels=[1])),
                     dict(pcm=dict(non_silent=True)),
                     dict(pcm=dict(non_silent=True, active_channels=[1, 2],
                                   leading_zero_samples=[160, 160])),
                     dict(playback=dict(passed=False, sampled_frames=0)),
                     dict(playback=dict(passed=True, sampled_frames=59)),
                     dict(slices={'DC160': 1, 'EX': 59}), dict(frames=59), dict(sha256='a')):
            with self.subTest(edit=edit):
                target = take()
                target.update(edit)
                result = playback.field_pair([control(), target], True)
                self.assertFalse(result['files_ready'])
                self.assertTrue(result['findings'])
        target = take()
        del target['slices']
        with self.assertRaises(ValueError):
            playback.field_pair([control(), target], True)

    def test_dual_recording_checks_each_copy(self):
        import check_playback as playback
        common = dict(width=1920, height=1080, regular_2997=True, progressive=True, constant_fps=True,
                      first_keyframe=True, frames=150, source='unverified', seconds=5.005,
                      playback=dict(passed=True, sampled_frames=150, changed_samples=140),
                      pcm=dict(non_silent=True, active_channels=[1, 2]))
        sd = dict(common, fhd_baseline=True, codec='h264', pixel_format='yuv420p', sha256='sd')
        ext = dict(common, fhd_baseline=False, codec='prores', pixel_format='yuv422p10le', sha256='ext')
        result = playback.dual_pair([sd, ext])
        self.assertTrue(result['files_ready'])
        self.assertFalse(result['source_verified'])
        self.assertFalse(result['sync_verified'])
        for bad in (dict(width=1280), dict(regular_2997=False), dict(slices={'EX': 150}),
                    dict(codec='hevc'), dict(source='generated_pattern'), dict(sha256='sd'),
                    dict(pixel_format='yuv420p10le'), dict(pcm=dict(non_silent=True, active_channels=[1])),
                    dict(playback=dict(passed=True, sampled_frames=149, changed_samples=100))):
            with self.subTest(change=bad):
                self.assertFalse(playback.dual_pair([sd, dict(ext, **bad)])['files_ready'])
        for invalid in ([ext, sd], [sd, sd], [dict(sd, source='known_simulator'), ext],
                        [dict(sd, pcm=dict(non_silent=False)), ext]):
            self.assertFalse(playback.dual_pair(invalid)['files_ready'])

    def test_center_and_420_never_pass_full_422_even_when_playable(self):
        import check_playback as playback
        for fmt, slices, accepted in [
            ('yuv422p10le', {'EX': 60}, True),
            ('yuv422p10le', {'EX': 59, 'DC160': 1}, False),
            ('yuv422p10le', {'DC320': 60}, False),
            ('yuv420p10le', {}, False), ('yuv420p', {}, False),
            ('yuv422p', {}, False), ('yuv422p10le', {}, True)
        ]:
            with self.subTest(fmt=fmt, slices=slices):
                entry = dict(pixel_format=fmt, slices=slices, frames=60, source='unverified',
                             playback={'passed': True, 'sampled_frames': 60, 'changed_samples': 58},
                             pcm={'non_silent': True}, constant_fps=True, progressive=True,
                             first_keyframe=True, codec='h264')
                self.assertEqual(playback.full_422(entry), accepted)
                entry['playback']['sampled_frames'] = 59
                self.assertFalse(playback.full_422(entry))
                entry['playback']['sampled_frames'] = 60
                entry['playback']['passed'] = False
                self.assertFalse(playback.full_422(entry))

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg')
    def test_pcm_and_video_checked_before_mac_play(self):
        import check_playback as playback
        with tempfile.TemporaryDirectory() as tmp:
            clip = Path(tmp) / 'private.mov'
            fixture(clip)
            data = clip.read_bytes()
            result = playback.read_media(clip, set())
            self.assertEqual(result['codec'], 'prores')
            self.assertEqual(result['frames'], 60)
            self.assertEqual(result['pcm']['samples_per_channel'], 96096)
            self.assertTrue(result['pcm']['non_silent'])
            self.assertNotIn('private', json.dumps(result))
            self.assertEqual(data, clip.read_bytes())
            clip.write_bytes(data[:-120000])
            with self.assertRaises(ValueError):
                playback.read_media(clip, set())
            no_audio = Path(tmp) / 'mute.mov'
            fixture(no_audio, audio=False)
            with self.assertRaisesRegex(ValueError, '音'):
                playback.read_media(no_audio, set())
