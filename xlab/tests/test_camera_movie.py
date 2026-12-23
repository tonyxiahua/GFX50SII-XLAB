"""Inspect real MOV files separately from the simulator's chart acceptance tests."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import check_camera_movie as movie


def report(size=(2656, 1494), fmt='yuv422p10le', bits=10, pts=(400, 1401, 2402)):
    shape = f'width={size[0]}|height={size[1]}|pix_fmt={fmt}'
    frames = [f'frame|stream_index=0|pts={p}|duration=1001|{shape}|interlaced_frame=0' for p in pts]
    stream = (f'stream|index=0|codec_name=h264|{shape}|field_order=progressive|time_base=1/30000'
              f'|avg_frame_rate=30000/1001|duration_ts=3003|nb_frames=3|bits_per_raw_sample={bits}')
    return '\n'.join([*frames, 'stream_group|'+stream, '', stream])


class CheckMovie(unittest.TestCase):
    def test_full_precision_never_proves_origin(self):
        s = movie.analyze(report())
        self.assertTrue(s['target_format'])
        self.assertEqual((s['frames'], s['fps'], s['pixel_format']), (3, '30000/1001', 'yuv422p10le'))
        self.assertEqual(s['source'], 'unverified')
        self.assertFalse(s['fhd_baseline'])
        self.assertEqual(s['seconds'], 0.1001)

    def test_fhd_and_target_have_separate_results(self):
        s = movie.analyze(report((1920, 1080), 'yuv420p', 8))
        self.assertTrue(s['fhd_baseline'])
        self.assertFalse(s['target_format'])
        for text in (report((1920, 1080)), report(fmt='yuv420p10le'),
                     report(fmt='yuv422p', bits=8), report().replace('30000/1001', '30/1'),
                     report(pts=(400, 1402, 2402)), report().replace('duration_ts=3003', 'duration_ts=3004'),
                     report().replace('interlaced_frame=0', 'interlaced_frame=1', 1)):
            with self.subTest(text=text[:50]):
                self.assertFalse(movie.analyze(text)['target_format'])

    def test_uhd_cadence_separate_from_legacy_targets(self):
        for scale, ticks, allowed in ((30000, 1001, True), (25000, 1000, True),
                                       (24000, 1000, True), (24000, 1001, True),
                                       (30000, 1000, False), (60000, 1001, False)):
            raw = report((3840, 2160), pts=(0, ticks, 2*ticks))
            raw = raw.replace('30000', str(scale)).replace('1001', str(ticks))
            raw = raw.replace('3003', str(3*ticks))
            item = movie.analyze(raw)
            self.assertIs(item['uhd_422'], allowed)
            self.assertFalse(item['fhd_422'] or item['target_format'])
            for wrong in (raw.replace('yuv422', 'yuv420'), raw.replace('3840', '4096'),
                          raw.replace('duration=', 'duration=9', 1)):
                self.assertFalse(movie.analyze(wrong)['uhd_422'])

    def test_timing_uses_all_pts_when_frame_duration_is_absent(self):
        for replacement in ('', '|pkt_duration=1001'):
            s = report().replace('|duration=1001', replacement)
            self.assertTrue(movie.analyze(s)['regular_2997'])
            self.assertFalse(movie.analyze(s.replace('pts=1401', 'pts=1402'))['regular_2997'])
        self.assertFalse(movie.analyze(report().replace('|duration=1001', '|duration=1000'))['regular_2997'])

    def test_file_match_is_distinct_from_source_identification(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'movie.MOV'
            p.write_bytes(b'clip')
            proof = {hashlib.sha256(p.read_bytes()).hexdigest()}
            with patch.object(movie.subprocess, 'run',
                              return_value=subprocess.CompletedProcess([], 0, report(), '')):
                s = movie.inspect(p, proof)
                self.assertTrue(s['target_format'])
                self.assertEqual(s['source'], 'known_simulator')
                self.assertIn('模拟器', movie.summary(s))
                self.assertEqual(movie.inspect(p, set())['source'], 'unverified')
            with patch.object(movie.subprocess, 'run',
                              return_value=subprocess.CompletedProcess([], 0, report(), 'decode warning')):
                with self.assertRaises(ValueError):
                    movie.inspect(p, proof)

    def test_inconsistent_reports_are_rejected(self):
        good = report()
        for bad in ('', good.replace('nb_frames=3', 'nb_frames=4'),
                    good.replace('2656', '1920', 1), good.replace('yuv422p10le', 'yuv420p10le', 1),
                    good.replace('stream_index=0', 'stream_index=1', 1),
                    good+'\n'+good.splitlines()[-1], good.replace('pts=400', 'pts=N/A'),
                    good.replace('bits_per_raw_sample=10', 'bits_per_raw_sample=8')):
            with self.assertRaises(ValueError):
                movie.analyze(bad)

    def test_known_movies_include_the_arm_and_host_samples(self):
        known = movie.simulator_hashes()
        self.assertIn('8b4391e42825bfc5c05a54a6e3fae3c74832863ceb79ab348d02ca24232d0577', known)
        self.assertIn('d3c548eb752f397052b67bede167fd9a31b549902df49019e54036b0da2af1c7', known)
        self.assertGreater(len(known), 118)

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg')
    def test_local_unrelated_movie_and_corrupt_file(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/'片 01.MOV'
            subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', '-f', 'lavfi', '-i',
                            'color=black:s=160x96:r=30000/1001', '-frames:v', '4',
                            '-c:v', 'mpeg4', p], check=True)
            before = p.read_bytes()
            out = subprocess.check_output([sys.executable, '-IB', movie.__file__, '--json', p])
            s = json.loads(out)[0]
            self.assertEqual((s['frames'], s['source'], s['target_format']), (4, 'unverified', False))
            self.assertEqual(p.read_bytes(), before)
            self.assertNotIn(str(p).encode(), out)
            p.write_bytes(before[:100])
            with self.assertRaises(ValueError):
                movie.inspect(p, set())


if __name__ == '__main__':
    unittest.main()
