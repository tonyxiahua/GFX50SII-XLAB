"""Reject missing source-read evidence and truncated packed color data."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import movie_422
import run


class SourceRows(unittest.TestCase):
    def test_match_every_frame_and_row_to_the_readback_report(self):
        self.assertEqual(movie_422.packed_receipt(['GFX PACKED422 300 162000 2'], 300, 1080),
                         dict(frames=300, rows=162000, max_pending=2, row_tag_bytes=4320))
        for values in ('299 162000 1', '300 161999 1', '300 162001 1', '300 162000 0',
                       '300 162000 17', '300 162000 1 surplus', '300 -1 1'):
            with self.assertRaises(ValueError):
                movie_422.packed_receipt(['GFX PACKED422 '+values], 300, 1080)
        for lines in ([], ['GFX PACKED422 300 162000 1']*2):
            with self.assertRaises(ValueError):
                movie_422.packed_receipt(lines, 300, 1080)

    def test_published_readback_matches_the_staged_control(self):
        proof = json.loads((run.HERE / 'examples/movie-422.json').read_bytes())
        sessions, clips = proof['sessions'], proof['recordings']
        matches = proof['validation']['same_mov_as_staged']
        self.assertTrue({'read60', 'read120', 'readU120', 'readWindow',
                         'readPair-1', 'readPair-2', 'readPair4-1', 'readPair4-2',
                         'readPeak'} <= matches.keys())
        compared = set()
        for s in sessions.values():
            if 'packed_readback' not in s:
                continue
            w, h = map(int, s['size'].split('x'))
            check = s['packed_readback']
            self.assertEqual(s['build'], proof['current_build'])
            self.assertEqual(s['host_chroma_bytes_per_frame'], 0)
            self.assertEqual(check['row_tag_bytes'], h * 4)
            self.assertEqual(check['frames'], s['resz_jobs'])
            self.assertEqual(check['rows'], h // 2 * check['frames'])
            self.assertTrue(1 <= check['max_pending'] <= s['slots'])
            self.assertGreater(s['packed_reread_Bps'], 0)
            if s.get('fine_422'):
                continue
            for name in s['files']:
                old = matches[name]
                self.assertNotEqual(name, old)
                self.assertNotIn(old, matches)
                for prop in ['bytes', 'sha256', 'video_payload_sha256', 'frames', 'dma_ids',
                             'first_tmcd', 'fps', 'pcm_per_channel']:
                    self.assertEqual(clips[name][prop], clips[old][prop], (name, prop))
                self.assertEqual(clips[name].get('color_grain'), clips[old].get('color_grain'))
                compared.add(name)
        self.assertEqual(compared, set(matches))

    def test_previous_worker_cannot_substitute_staged_rows(self):
        pin = json.loads((run.HERE / 'pin.json').read_bytes())
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / 'fujimod-emulator').write_bytes(b'demo')
            for key in ('color_patch_sha256', 'patch_sha256'):
                meta = dict(patch=pin[key], executable=run.sha(b'demo'), commit=pin['commit'])
                (d / 'build.json').write_text(json.dumps(meta))
                run.check_build(d, 'color422')
                if key == 'patch_sha256':
                    run.check_build(d, 'packed422')
                else:
                    with self.assertRaisesRegex(ValueError, 'packed'):
                        run.check_build(d, 'packed422')

    @unittest.skipUnless(shutil.which('cc') and shutil.which('pkg-config') and
                         subprocess.run(['pkg-config', '--exists', 'x264']).returncode == 0,
                         'Requires local x264 headers')
    def test_truncated_or_overflowing_last_chroma_pair_rejects_entire_frame(self):
        with tempfile.TemporaryDirectory() as tmp:
            worker = movie_422.compile_encoder(Path(tmp))
            frame = bytes(8192*540 + 1920*1080)
            for bad in [frame[:-2], frame[:-1]+b'\x04']:
                result = subprocess.run([worker, '1920', '1080', '60', '1', '42'],
                                        input=bad, capture_output=True)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(result.stdout, b'')
                self.assertIn(b'I422-10 encoded 0', result.stderr)


if __name__ == '__main__':
    unittest.main()
