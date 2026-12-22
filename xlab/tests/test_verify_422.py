"""Read-only checks for the downloadable examples and a fresh recording."""
from pathlib import Path
import hashlib
import json
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import verify_422 as verifier


class VerificationTests(unittest.TestCase):
    def test_every_published_object_can_be_matched_even_if_names_differ(self):
        proof = json.loads((verifier.HERE / 'examples/movie-422.json').read_bytes())
        for name, row in proof['recordings'].items():
            names, checks = verifier.identify(proof, row['sha256'])
            self.assertIn(name, names)
            self.assertEqual(checks['count'], row['frames'])
            self.assertEqual(checks['label'], row['first_tmcd'])
            self.assertEqual(checks['payload'], row['video_payload_sha256'])
        with self.assertRaisesRegex(ValueError, 'unknown'):
            verifier.identify(proof, '0'*64)
        self.assertEqual(verifier.identify(proof, proof['recordings']['g848']['sha256'])[1]['grain'], 848)

    def test_conflicting_metadata_for_one_file_is_rejected(self):
        proof = json.loads((verifier.HERE / 'examples/movie-422.json').read_bytes())
        a, b = (proof['recordings'][k] for k in ['stock', 'f120'])
        b['sha256'] = a['sha256']
        with self.assertRaisesRegex(ValueError, 'Conflicting'):
            verifier.identify(proof, a['sha256'])

    def test_directory_checks_both_takes_and_never_follows_external_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            d = Path(tmp)
            entries = []
            for i in [1, 2]:
                leaf = f'DSCF{i:04d}.MOV'
                (d / leaf).write_bytes(bytes([i]))
                entries.append(dict(source='DCIM/100_FUJI/'+leaf, bytes=1,
                                    sha256=hashlib.sha256(bytes([i])).hexdigest(),
                                    media=dict(video_payload_sha256='e'*64)))
            r = dict(chroma='4:2:2', frame_id=True, requested_fps='59.94', requested_seconds=3,
                     requested_size='1920x1080', takes=entries)
            def read():
                (d/'report.json').write_text(json.dumps(r))
                return list(verifier.private_clips(d))
            jobs = read()
            self.assertEqual([job[1]['label'] for job in jobs], [0, 90])
            self.assertEqual([job[1]['count'] for job in jobs], [180, 180])
            r['chroma'] = '4:2:0'
            with self.assertRaises(ValueError):
                read()
            r['chroma'] = '4:2:2'
            entries[1]['source'] = '../DSCF0001.MOV'
            with self.assertRaises(ValueError):
                read()
            entries[1]['source'] = 'DCIM/100_FUJI/DSCF0002.MOV'
            (d/'DSCF0002.MOV').write_bytes(b'X')
            with self.assertRaisesRegex(ValueError, 'checksum'):
                read()

    def test_commands_keep_the_actual_shutter_layout_and_grain(self):
        base = dict(size='3840x2160', requested_fps='60', seconds=5, delay_ms=2000,
                    grain_side=848, buffers='compact', source='R23 8T', files=['one', 'two'])
        command = verifier.record_command('case', base)
        for arg in ['--chroma 422', '--compact-buffers', '--shutter-delay-ms 2000',
                    '--grain-side 848', '--takes 2', '--film-800t', '--r23', '--seconds 5']:
            self.assertIn(arg, command)
        dci = dict(base, size='2048x1080', buffers='original', source='2.12 STD', grain_side=0)
        self.assertIn('--compact-buffers', verifier.record_command('dci', dci))
        self.assertNotIn('--compact-buffers', verifier.record_command('fhd', dict(dci, size='1920x1080')))


if __name__ == '__main__':
    unittest.main()
