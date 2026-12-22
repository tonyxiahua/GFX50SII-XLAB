"""STD and 8T are labels supplied by the photographer, never inferred."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import compare_camera_movies as pair


class PairTest(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory(prefix='两段 录像 ')
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.a, self.b = [self.root/d/'DSCF0001.MOV' for d in ('01-STD', '02-8T')]
        for f in (self.a, self.b):
            f.parent.mkdir()

    def test_require_exactly_one_movie_per_role(self):
        self.b.touch()
        (self.a.parent/'._DSCF0001.MOV').touch()
        with self.assertRaisesRegex(ValueError, '01-STD'):
            pair.folder_inputs(self.root)
        self.a.touch()
        self.assertEqual(pair.folder_inputs(self.root), [self.a.resolve(), self.b.resolve()])
        (self.b.parent/'other.mov').touch()
        with self.assertRaisesRegex(ValueError, '02-8T'):
            pair.folder_inputs(self.root)

    def test_no_symlinks_or_external_paths(self):
        self.a.touch()
        self.b.symlink_to(self.a)
        with self.assertRaises(ValueError):
            pair.folder_inputs(self.root)
        self.b.unlink()
        self.b.parent.rmdir()
        self.b.parent.symlink_to(self.a.parent)
        with self.assertRaises(ValueError):
            pair.folder_inputs(self.root)
        with self.assertRaisesRegex(ValueError, '内置磁盘'):
            pair.folder_inputs(Path('/Volumes') / 'NO_SUCH_CARD')

    def test_frame_hashes_follow_decoded_pixels_not_timestamps(self):
        one = '01'*32
        two = '02'*32
        rows = '#format: frame checksums\n' + ''.join(
            f'0, {i}, {i}, 1, 45, {h}\n' for i, h in enumerate((one, one, two)))
        a = pair.pixel_summary(rows, 3)
        self.assertEqual(a['adjacent_duplicates'], 1)
        self.assertEqual(a, pair.pixel_summary(rows.replace('1, 1, 1,', '8, 8, 1,'), 3))
        self.assertNotEqual(a, pair.pixel_summary(rows.replace(two, one), 3))
        for bad in (rows.replace(two, 'ee'), rows+'bad\n', rows.split(two)[0]):
            with self.assertRaises(ValueError):
                pair.pixel_summary(bad, 3)
        with self.assertRaises(ValueError):
            pair.pixel_summary(rows, 4)

    def test_downloading_a_cloud_placeholder_can_change_only_ctime(self):
        from types import SimpleNamespace
        info = SimpleNamespace(st_mode=0o100644, st_dev=12, st_ino=34, st_size=789,
                               st_mtime_ns=56, st_ctime_ns=78)
        with patch.object(Path, 'stat', return_value=info):
            original = pair.movie.stamp(self.a)
            info.st_ctime_ns += 1
            self.assertEqual(original, pair.movie.stamp(self.a))
            info.st_mtime_ns += 1
            self.assertNotEqual(original, pair.movie.stamp(self.a))

    def test_cannot_change_input_while_processing_second_clip(self):
        for f in (self.a, self.b):
            f.write_bytes(b'old')

        def inspect(path, known):
            if path.parent.name == '02-8T':
                self.a.write_bytes(b'new input')
            return {}

        with patch.object(pair, 'inspect_clip', side_effect=inspect):
            with self.assertRaisesRegex(ValueError, '变化'):
                pair.compare(self.a, self.b, set())

    def test_text_reports_never_overwrite(self):
        first = pair.save_report(self.root, 'first')
        second = pair.save_report(self.root, 'second')
        self.assertNotEqual(first, second)
        self.assertEqual(first.read_text().strip(), 'first')
        self.assertEqual(second.read_text().strip(), 'second')

    @unittest.skipUnless(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'requires FFmpeg')
    def test_remuxed_same_video_with_different_audio_and_independent_take(self):
        def ffmpeg(*args):
            subprocess.run(['ffmpeg', '-v', 'error', '-nostdin', *args], check=True)

        ffmpeg('-f', 'lavfi', '-i', 'testsrc2=s=160x96:r=30000/1001', '-f', 'lavfi', '-i',
               'sine=r=48000', '-t', '0.3', '-c:v', 'mpeg4', '-c:a', 'pcm_s16le', self.a)
        original = self.a.read_bytes()
        ffmpeg('-i', self.a, '-an', '-c:v', 'copy', '-metadata', 'title=private-tag', self.b)
        out = subprocess.check_output([sys.executable, '-IB', pair.__file__, '--folder', self.root, '--json'])
        self.assertNotIn(b'private-tag', out)
        self.assertNotIn(str(self.root).encode(), out)
        self.assertNotIn(self.a.name.encode(), out)
        data = json.loads(out)
        self.assertTrue(data['same_decoded_video'])
        self.assertFalse(data['same_file_bytes'])
        self.assertFalse(data['contains_known_simulator'])
        self.assertEqual(data['STD']['audio'][0]['sample_rate'], 48000)
        self.assertEqual(data['8T']['audio'], [])
        self.assertGreater(data['STD']['video_bps'], 0)
        self.assertIs(data['STD']['first_keyframe'], True)
        self.assertIn('首帧', pair.summary(data))
        self.assertIn('29.97 帧/秒时序符合', pair.summary(data))
        data['STD']['progressive'] = False
        self.assertIn('29.97 帧/秒时序符合。未确认全程逐行', pair.summary(data))
        self.assertIn('相同', pair.summary(data))
        self.b.write_bytes(original)
        same = pair.compare(self.a, self.b, {data['STD']['sha256']})
        self.assertTrue(same['same_file_bytes'] and same['contains_known_simulator'])
        self.assertIn('模拟', pair.summary(same))
        self.b.unlink()
        ffmpeg('-f', 'lavfi', '-i', 'color=blue:s=160x96:r=30000/1001', '-frames:v', '9',
               '-c:v', 'mpeg4', self.b)
        other = pair.compare(self.a, self.b, set())
        self.assertFalse(other['same_decoded_video'])
        self.assertTrue(other['same_video_format'])
        self.assertEqual(self.a.read_bytes(), original)
        self.assertIn('不能', pair.summary(other))
        self.b.write_bytes(original[:120])
        with self.assertRaises(ValueError):
            pair.compare(self.a, self.b, set())


if __name__ == '__main__':
    unittest.main()
