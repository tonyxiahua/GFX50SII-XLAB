"""Card-root checks using local stand-ins only, with no camera files."""
import contextlib
import hashlib
import io
from pathlib import Path
import struct
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'tools'))
import check_card


class CardRoot(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        entries = {}
        for name in check_card.FILES:
            data = name.encode('ascii')
            (self.root / name).write_bytes(data)
            entries[name] = (len(data), hashlib.sha256(data).hexdigest())
        mocked = patch.object(check_card, 'FILES', entries)
        mocked.start()
        self.addCleanup(mocked.stop)

    def check(self):
        with contextlib.redirect_stdout(io.StringIO()):
            check_card.check(self.root)

    def test_video_requires_an_explicit_match_and_rejects_a_mixed_pair(self):
        video = dict(check_card.FILES)
        for name in ('FFINIT.BIN', 'FFBOOT.BIN'):
            data = ('video-' + name).encode('ascii')
            video[name] = len(data), hashlib.sha256(data).hexdigest()
        with patch.object(check_card, 'VIDEO_FILES', video), contextlib.redirect_stdout(io.StringIO()):
            self.check()
            with self.assertRaisesRegex(ValueError, 'R23 Video V1'):
                check_card.check(self.root, video_v1=True)
            for name in ('FFINIT.BIN', 'FFBOOT.BIN'):
                (self.root / name).write_bytes(('video-' + name).encode('ascii'))
                with self.assertRaisesRegex(ValueError, 'R23 RC1'):
                    self.check()
                if name == 'FFINIT.BIN':
                    with self.assertRaisesRegex(ValueError, 'FFBOOT.BIN'):
                        check_card.check(self.root, video_v1=True)
            check_card.check(self.root, video_v1=True)

    def test_menu_revision_is_distinct_from_both_earlier_packages(self):
        menu = dict(check_card.FILES)
        old = dict(menu)
        for name in ('FFINIT.BIN', 'FFBOOT.BIN'):
            for version, index in ((b'old', old), (b'menu', menu)):
                data = version + name.encode('ascii')
                index[name] = len(data), hashlib.sha256(data).hexdigest()
            (self.root/name).write_bytes(data)
        with patch.object(check_card, 'VIDEO_11_FILES', menu), patch.object(check_card, 'VIDEO_FILES', old):
            with contextlib.redirect_stdout(io.StringIO()) as log:
                check_card.check(self.root, video_v1_1=True)
            self.assertIn('R23 Video V1.1', log.getvalue())
            for flags in ({}, {'video_v1': True}, {'video_v1': True, 'video_v1_1': True}):
                with self.assertRaises(ValueError):
                    check_card.check(self.root, **flags)
            (self.root/'FFINIT.BIN').write_bytes(b'oldFFINIT.BIN')
            with self.assertRaisesRegex(ValueError, 'FFINIT.BIN'):
                check_card.check(self.root, video_v1_1=True)
            with self.assertRaisesRegex(ValueError, 'FFBOOT.BIN'):
                check_card.check(self.root, video_v1=True)

    def test_uhd_root_rejects_cross_version_mixes(self):
        files = dict(check_card.FILES)
        for name in ('FFINIT.BIN', 'FFBOOT.BIN'):
            data = b'uhd-' + name.encode()
            (self.root/name).write_bytes(data)
            files[name] = len(data), hashlib.sha256(data).hexdigest()
        with patch.object(check_card, 'VIDEO_UHD_FILES', files):
            with contextlib.redirect_stdout(io.StringIO()) as log:
                check_card.check(self.root, video_uhd=True)
            self.assertIn('3840x2160', log.getvalue())
            for flag in ('video_v1', 'video_v1_1', 'video_v1_2', 'video_fhd'):
                with self.assertRaisesRegex(ValueError, 'Choose one'):
                    check_card.check(self.root, video_uhd=True, **{flag: True})
                with self.assertRaisesRegex(ValueError, 'Mismatch'):
                    check_card.check(self.root, **{flag: True})
            (self.root/'FFBOOT.BIN').write_bytes(b'earlier boot')
            with self.assertRaisesRegex(ValueError, 'FFBOOT.BIN'):
                check_card.check(self.root, video_uhd=True)

    def test_sixty_requires_its_own_pair(self):
        with patch.object(check_card, 'VIDEO_SIXTY_FILES', check_card.FILES):
            with contextlib.redirect_stdout(io.StringIO()):
                check_card.check(self.root, video_sixty=True)
            for flag in ('video_v1', 'video_v1_1', 'video_v1_2', 'video_fhd', 'video_uhd'):
                with self.assertRaisesRegex(ValueError, 'Choose one'):
                    check_card.check(self.root, video_sixty=True, **{flag: True})
            (self.root/'FFINIT.BIN').write_bytes(b'other version')
            with self.assertRaisesRegex(ValueError, 'FFINIT.BIN'):
                check_card.check(self.root, video_sixty=True)

    def test_preserve_existing_data_directories(self):
        for folder, name in (('DCIM', 'file.JPG'), ('FFDB', 'data.DAT'), ('XLAB50S', 'SAMPLE.ZIP')):
            (self.root / folder).mkdir()
            (self.root / folder / name).write_bytes(b'existing')

        def contents():
            return {p.relative_to(self.root): p.read_bytes() for p in self.root.rglob('*') if p.is_file()}

        before = contents()
        self.check()
        self.assertEqual(contents(), before)

    def test_no_exception_for_an_ffdb_file_link_or_other_root_payload(self):
        for name in ('FFDB', 'FFDB.BIN', 'OTHER.DAT', 'FFMOD.OLD', 'OTHER.CFG', 'OLD.OK'):
            with self.subTest(name=name):
                f = self.root / name
                f.write_bytes(b'stale')
                with self.assertRaisesRegex(ValueError, 'Unexpected root entries'):
                    self.check()
                f.unlink()
        (self.root / 'FFDB').symlink_to(self.root, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, 'Unexpected root entries'):
            self.check()
        (self.root / 'FFDB').unlink()
        (self.root / 'FFOTHER').mkdir()
        with self.assertRaisesRegex(ValueError, 'Unexpected root entries'):
            self.check()

    def test_still_requires_exact_payload_with_database_folder_present(self):
        (self.root / 'FFDB').mkdir()
        boot = self.root / 'FFBOOT.BIN'
        boot.write_bytes(b'x' * boot.stat().st_size)
        with self.assertRaisesRegex(ValueError, 'Mismatch'):
            self.check()
        boot.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing'):
            self.check()

    def test_foreign_pair_takes_priority_over_missing_config(self):
        (self.root / 'FFMOD.CFG').unlink()
        init = self.root / 'FFINIT.BIN'
        boot = self.root / 'FFBOOT.BIN'
        init.write_bytes(b'?' * len(init.name))
        boot.write_bytes(b'longer boot for a different camera')
        with self.assertRaisesRegex(ValueError, 'Mismatch') as caught:
            self.check()
        for msg in ('GFX50S II', 'FFINIT.BIN', 'FFBOOT.BIN', 'Do not mix'):
            self.assertIn(msg, str(caught.exception))
        self.assertNotIn('Missing', str(caught.exception))
        self.assertFalse((self.root / 'FFMOD.CFG').exists())
        self.assertEqual(boot.read_bytes(), b'longer boot for a different camera')
        init.write_bytes(init.name.encode('ascii'))
        boot.write_bytes(boot.name.encode('ascii'))
        with self.assertRaisesRegex(ValueError, 'Missing: FFMOD.CFG'):
            self.check()

    def test_only_recognize_bounded_appledouble_for_an_exact_companion(self):
        header = struct.pack('>II16sH', 0x51607, 0x20000, b'Mac OS X        ', 2)
        data = header + struct.pack('>6I', 9, 50, 3760, 2, 3810, 286) + bytes(4046)
        for name in check_card.FILES:
            (self.root / ('._' + name)).write_bytes(data)
        self.check()
        # These files are metadata, and must not stand in for the payload.
        path = self.root / 'FFINIT.BIN'
        path.unlink()
        with self.assertRaisesRegex(ValueError, 'Missing'):
            self.check()
        path.write_bytes(b'FFINIT.BIN')
        foreign = self.root / '._OTHER.BIN'
        foreign.write_bytes(data)
        with self.assertRaisesRegex(ValueError, 'Unexpected root entries'):
            self.check()
        foreign.unlink()
        companion = self.root / '._FFBOOT.BIN'
        for bad in (b'stale', data[:-1], data + bytes(65536), bytes(4096),
                    header + struct.pack('>6I', 9, 50, 3760, 2, 3809, 287) + bytes(4046)):
            companion.write_bytes(bad)
            with self.assertRaisesRegex(ValueError, 'Unexpected root entries'):
                self.check()
        companion.unlink()
        companion.symlink_to(self.root / '._FFINIT.BIN')
        with self.assertRaisesRegex(ValueError, 'Unexpected root entries'):
            self.check()


if __name__ == '__main__':
    unittest.main()
