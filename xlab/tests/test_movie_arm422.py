"""End-to-end contract for the simulated ARM-only 2.12 recording profile."""
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tempfile
import unittest

EMU = Path(__file__).resolve().parents[2] / 'mac-emulator'
sys.path.insert(0, str(EMU))
import movie_arm422 as arm
import movie_geometry as geom
import movie_profile as profile
from movie_checks import check_idrs
import run


class GuestProfile(unittest.TestCase):
    def test_both_packed_pools_and_code_fit_inside_original_movie_memory(self):
        layout = geom.buffer_layout(arm.SIZE, True, arm=True)
        self.assertEqual(layout['slot_bytes'], [0xa50000, 0xb50000])
        self.assertEqual((layout['slots'], layout['total_bytes']), (8, 173 << 20))
        (src, a), (dst, b) = geom.pools(layout)
        self.assertEqual((src, dst), (0x705a3000, 0x75823000))
        self.assertLessEqual(7168 * 1504, a)
        self.assertEqual(a + 1048576, b)
        self.assertLessEqual(dst + 8 * b, arm.CODE)
        self.assertLess(arm.SEQ + 4, src + geom.POOL_BYTES)
        geom.check_slot_pointers(arm.SIZE, src, src + 7*a, dst + 7*b, arm=True)
        with self.assertRaises(ValueError):
            geom.check_slot_pointers(arm.SIZE, src, src, dst + a, arm=True)
        for size, compact in ((arm.SIZE, False), ('2560x1440', True)):
            with self.assertRaises(ValueError):
                geom.buffer_layout(size, compact, arm=True)

    def test_cold_profile_initializes_both_tasks_without_patching_stacks(self):
        text = profile.movie_profile('29.97', 95000, arm.SIZE, True, 110000, arm_code=b'\x55'*64)
        self.assertEqual(text.count('at_ms = 1300\n'), 1)
        self.assertIn(f'at_ms = 1300\naddress = {0x233c8cc}\n', text)
        self.assertEqual(text.count('at_ms = 110000\n'), 16)
        self.assertEqual(text.count(f'address = {arm.CODE}\n'), 1)
        self.assertIn('patched_hex = "22110fe3"', text)
        self.assertNotIn(f'address = {0x1a78390}\n', text)
        self.assertNotIn(f'address = {0x1a7bfa8}\n', text)
        edits = {a: (old, new) for a, old, new, _ in geom.geometry_rows(arm.SIZE, True, arm=True)}
        self.assertEqual(edits[0x11bd528], (bytes.fromhex('1c10cae7'), bytes.fromhex('1c10cbe7')))
        self.assertEqual(struct.unpack('<9I', edits[0x26f2adc][1])[-4:], (0xb50000, 7168, 7168, 1504))
        for code in (b'', b'\0'*3, b'\0'*0x8004):
            with self.assertRaises(ValueError):
                profile.movie_profile('29.97', 95000, arm.SIZE, True, arm_code=code)
        for rate in ('60', '120'):
            with self.assertRaises(ValueError):
                profile.movie_profile(rate, 95000, arm.SIZE, True, arm_code=b'\x55'*64)

    def test_pre_arm_build_still_replays_packed_but_cannot_select_arm(self):
        pin = json.loads((EMU/'pin.json').read_bytes())
        with tempfile.TemporaryDirectory() as d:
            build = Path(d)
            exe = build/'fujimod-emulator'
            exe.write_bytes(b'test')
            for key in ('packed_patch_sha256', 'patch_sha256'):
                meta = dict(commit=pin['commit'], patch=pin[key], executable=run.sha(b'test'))
                (build/'build.json').write_text(json.dumps(meta))
                self.assertEqual(run.check_build(build, 'packed422')[0], exe)
                if key == 'patch_sha256':
                    self.assertEqual(run.check_build(build, 'arm422')[0], exe)
                else:
                    with self.assertRaises(ValueError):
                        run.check_build(build, 'arm422')

    def test_arm_mode_cannot_fall_back_to_host_or_other_sizes(self):
        for options in (['--chroma', '420'], ['--packed-422'], ['--x264-preset', 'superfast'],
                        ['--size', '1920x1080'], ['--fps', '60'], ['--stress-hz', '60'],
                        ['--fine-422'], ['--grain-side', '384']):
            result = subprocess.run([sys.executable, '-IB', EMU/'record.py', '--build', 'missing',
                                     '--dat', 'missing', '--out', 'missing', '--arm-422', *options],
                                    capture_output=True, text=True)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn('ARM422 requires', result.stderr)

    @unittest.skipUnless(shutil.which('clang'), 'requires Clang')
    def test_link_free_arm_text_is_bounded_and_rejects_a_host_object(self):
        with tempfile.TemporaryDirectory() as d:
            code = arm.build(Path(d))
            self.assertLessEqual(len(code), 32768)
            self.assertEqual(code[:4], bytes.fromhex('ff5f2de9'))
            for blob in (b'', bytes(64), b'\x7fELF'+bytes(100), Path(sys.executable).read_bytes()[:80]):
                with self.assertRaises(ValueError):
                    arm.arm_text(blob, 'arm422')


class ProofChecks(unittest.TestCase):
    def test_relay_and_source_require_every_id_in_order_and_exact_card_data(self):
        sample = struct.pack('>IBB', 2, 0x65, 128)
        tag = hashlib.sha256(sample).hexdigest()
        lines = [f'GFX SOURCE422 0 {tag}', f'GFX ARM422 0 6 1 15599 4 {tag}']
        items = arm.receipts(lines, 1)
        packets = [dict(stream_index=0, pos=0, size=len(sample))]
        check_idrs(sample, 0, packets, 1, items)
        for other in (sample[:-1]+b'\x90', sample[:-1]):
            with self.assertRaises(ValueError):
                check_idrs(other, 0, packets, 1, items)
        for bad in (lines[:1], lines[1:], lines*2, [lines[0].replace(' 0 ', ' 1 '), lines[1]],
                    [lines[0], lines[1][:-1]], [lines[0], lines[1].replace(' 4 ', ' 5 ')],
                    [lines[0], lines[1].replace(' 6 ', ' 1048577 ')]):
            with self.assertRaises(ValueError):
                arm.receipts(bad, 1)

    def test_readback_rejects_changed_pixels_truncation_and_extra_data(self):
        import io
        tag = hashlib.sha256(b'12345678').hexdigest()
        self.assertEqual(arm.compare_frames(io.BytesIO(b'12345678'), [tag], 8), tag)
        for pixels in (b'12345679', b'1234567', b'123456789'):
            with self.assertRaises(ValueError):
                arm.compare_frames(io.BytesIO(pixels), [tag], 8)

    def test_replay_command_cannot_enable_any_host_owner(self):
        import verify_422 as verify
        spec = dict(arm422=True, source='R23 8T', buffers='arm422', size=arm.SIZE,
                    requested_fps='29.97', seconds=5, delay_ms=2000,
                    grain_side=0, files=['one', 'two'])
        cli = verify.record_command('test', spec)
        for flag in ('--arm-422', '--takes 2', '--r23', '--film-800t', '--shutter-delay-ms 2000'):
            self.assertIn(flag, cli)
        self.assertNotIn('--x264-preset', cli)
        self.assertNotIn('--packed-422', cli)

    def test_closed_capture_proof_rejects_removed_lines_and_side_paths(self):
        from copy import deepcopy
        tag = 'a'*64
        count = 60
        evidence = ''.join(f'GFX SOURCE422 {i} {tag}\nGFX ARM422 {i} 65536 1 15599 4 {tag}\n'
                           for i in range(count)).encode()
        counters = dict(arm422=dict(frames=count, evidence_sha256=hashlib.sha256(evidence).hexdigest()),
                        geometry=dict(resz_format='0x111', packed_stride=arm.PITCH,
                                      packed_output_stride=arm.PITCH, buffers=geom.buffer_layout(arm.SIZE, True, arm=True)),
                        receiver_period_ticks=1801800, resz_jobs=count, instructions_per_tick=[arm.BUDGET, 1])
        vpu = dict(frames_seen=count, encoded=count, stop_seen=True,
                   frame=dict(width=arm.WIDTH, height=arm.HEIGHT, stride=arm.PITCH, format=hex(arm.FRAME)))
        report = dict(counters=counters, requested_size=arm.SIZE, requested_fps='29.97', requested_seconds=2,
                      encoder=arm.ENCODER, vpu=vpu)
        with tempfile.TemporaryDirectory() as d:
            path = Path(d)/'arm422.sha256'
            path.write_bytes(evidence)
            self.assertEqual(len(arm.read_evidence(Path(d), report)), 60)
            for update in (lambda r: r.update(x264_preset='ultrafast'),
                           lambda r: r['counters'].update(packed_readback={}),
                           lambda r: r['counters']['geometry'].update(resz_format='0x131'),
                           lambda r: r['vpu']['frame'].update(format='0x121'),
                           lambda r: r['vpu'].update(stop_seen=False),
                           lambda r: r['counters'].update(receiver_period_ticks=900000)):
                bad = deepcopy(report)
                update(bad)
                with self.assertRaises(ValueError):
                    arm.read_evidence(Path(d), bad)
            path.write_bytes(evidence[:-1])
            with self.assertRaises(ValueError):
                arm.read_evidence(Path(d), report)
            path.rename(path.with_suffix('.copy'))
            path.symlink_to(path.with_suffix('.copy'))
            with self.assertRaises(ValueError):
                arm.read_evidence(Path(d), report)


if __name__ == '__main__':
    unittest.main()
