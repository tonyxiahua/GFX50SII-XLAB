"""Keep the texture experiment independent of the recorder and its input packing."""
from array import array
import io
import json
from pathlib import Path
import struct
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / 'mac-emulator'))
import measure_arm422 as measure
import movie_arm422 as arm


class LoadTest(unittest.TestCase):
    def test_texture_stats_count_code_values_and_disjoint_even_odd_pairs(self):
        # Two frames, separate 4x4 Y and 2x4 Cb/Cr planes. Only Cr has
        # identical even/odd rows. Low-bit variation is independent of that.
        pixels = [0, 1, 2, 3, 1, 1, 2, 3]*2 + [0, 1020, 4, 1016]*2 + [1023, 12]*4
        data = struct.pack('<32H', *pixels)
        stats = measure.texture_stats(io.BytesIO(data*2), 4, 2)
        self.assertEqual(stats['Y']['lsb2_counts'], [4, 12, 8, 8])
        self.assertEqual(stats['Y']['unequal_row_pairs'], 4)
        self.assertEqual(stats['Cb']['lsb2_counts'], [16, 0, 0, 0])
        self.assertEqual(stats['Cb']['unequal_row_pairs'], 8)
        self.assertEqual(stats['Cr']['unequal_row_pairs'], 0)
        self.assertEqual(stats['Cr']['row_pairs'], 8)
        self.assertEqual(stats['Cr']['distinct_levels'], 2)
        self.assertEqual(stats['Cr']['range'], [12, 1023])
        for bad in (data[:-1], data+b'X', b'\x00\x04'+data[2:]):
            with self.assertRaises(ValueError):
                measure.texture_stats(io.BytesIO(bad), 4, 1)

    def test_standalone_inputs_and_idrs_match_first_delivered_samples(self):
        directory = arm.HERE / 'examples'
        clips = json.loads((directory/'movie-arm422.json').read_bytes())
        load = json.loads((directory/'movie-arm422-load.json').read_bytes())
        by_side = {row['side']: row for row in load['rows']}
        covered = set()
        for session in clips['sessions'].values():
            take = clips['recordings'][session['files'][0]]
            if session.get('arm_sweep') or take['dma'][0] != load['first_dma_id']:
                continue
            side = session.get('arm_grain', 0)
            self.assertEqual(take['first_source_sha256'], by_side[side]['source_sha256'])
            self.assertEqual(take['first_idr_sha256'], by_side[side]['idr_sha256'])
            if side:
                self.assertEqual(take['arm']['grain_exact_samples'], 2*side*side*take['frames'])
                tile = take['decoded_texture']
                self.assertEqual((tile['side'], tile['frames']), (side, take['frames']))
                self.assertCountEqual(tile['planes'], ['Y', 'Cb', 'Cr'])
                for plane, stats in tile['planes'].items():
                    count = side*side*take['frames']//(1 if plane == 'Y' else 2)
                    self.assertEqual(stats['range'], [64, 940 if plane == 'Y' else 960])
                    self.assertEqual(stats['distinct_levels'], 877 if plane == 'Y' else 897)
                    self.assertEqual(len(stats['lsb2_counts']), 4)
                    self.assertGreater(min(stats['lsb2_counts']), 0)
                    self.assertEqual(sum(stats['lsb2_counts']), count)
                    self.assertEqual(stats['row_pairs'], count//2)
                    self.assertTrue(0 < stats['unequal_row_pairs'] <= stats['row_pairs'])
            covered.add(side)
        self.assertEqual(covered, {0, *arm.TEXTURES})
        self.assertEqual(by_side[0]['source_sha256'], load['source_sha256'])

    def test_benchmark_archive_separates_the_frame_cap_from_the_clock(self):
        load = json.loads((arm.HERE/'examples/movie-arm422-load.json').read_bytes())
        self.assertEqual((load['gross_instructions'], load['packet_limit']), (7207200, 1 << 20))
        self.assertEqual(load['origin'], [measure.LEFT, measure.TOP])
        self.assertNotEqual(load['code_sha256'], load['before_code_sha256'])
        rows = load['rows']
        self.assertEqual([r['side'] for r in rows], sorted({r['side'] for r in rows}))
        exact = [r for r in rows if r['status'] == 'exact']
        self.assertEqual(load['equal_idrs'], len(exact))
        self.assertEqual(rows[0]['side'], 0)
        self.assertTrue(any(r['beyond_gross_budget'] for r in exact))
        self.assertTrue(any(r['status'] == 'packet_rejected' for r in rows))
        for row in rows:
            self.assertRegex(row['source_sha256'], '^[0-9a-f]{64}$')
            self.assertEqual(row['beyond_gross_budget'], row['instructions'] > measure.GROSS)
            if row['status'] == 'exact':
                self.assertEqual(row['projected_bps'], row['idr_bytes']*8*30000//1001)
                self.assertLess(row['idr_bytes'], row['packet_bytes'])
                self.assertLessEqual(row['packet_bytes'], arm.PACKET)
                self.assertRegex(row['idr_sha256'], '^[0-9a-f]{64}$')
            else:
                self.assertEqual(row['status'], 'packet_rejected')
                self.assertNotIn('idr_bytes', row)
                self.assertNotIn('projected_bps', row)

    def test_dynamic_grain_checks_every_pair_on_all_planes(self):
        raw = bytes(measure.FRAME_BYTES)
        frame = bytearray(measure.add_texture(raw, 48, seq=658))
        values = arm.texture_row(658, 0, 48)
        self.assertEqual(struct.unpack_from('<HH', values[0]), (434, 926))
        self.assertEqual([struct.unpack_from('<H', v)[0] for v in values[1:]], [145, 467])
        arm.check_texture(frame, 658, 48)
        with self.assertRaises(ValueError):
            arm.check_texture(frame, 659, 48)
        for base, stride, scale in measure.PLANES:
            pos = base + 2*(stride*(measure.TOP+47) + (measure.LEFT+48)//scale - 1)
            frame[pos] ^= 1
            with self.assertRaises(ValueError):
                arm.check_texture(frame, 658, 48)
            frame[pos] ^= 1
        for side in (0, 12, 180, 384, 592):
            with self.assertRaises(ValueError):
                arm.check_texture(frame, 658, side)

    def test_arm_grain_has_its_own_size_clock_and_duration_limits(self):
        for n in (48, 96, 144, 192, 240):
            arm.validate_texture(n, False, 5)
            with self.assertRaises(ValueError):
                arm.validate_texture(n, True, 5)
        arm.validate_texture(96, False, 60)
        for n, seconds in ((48, 61), (144, 60), (192, 31), (180, 5), (True, 2)):
            with self.assertRaises(ValueError):
                arm.validate_texture(n, False, seconds)

    def test_packed_lanes_include_all_ten_bits_and_exclude_invalid_columns(self):
        y = array('H', [0])*arm.WIDTH
        u, v = array('H', [0])*(arm.WIDTH//2), array('H', [0])*(arm.WIDTH//2)
        y[:6] = array('H', [64, 65, 66, 67, 68, 69])
        u[:3], v[:3] = array('H', [257, 258, 259]), array('H', [769, 770, 771])
        y[-1], u[-1], v[-1] = 1023, 3, 1019
        row = measure.packed_row(y.tobytes(), u.tobytes(), v.tobytes())
        self.assertEqual(len(row), arm.PITCH)
        samples = [(word >> shift) & 1023 for (word,) in struct.iter_unpack('<I', row)
                   for shift in (0, 10, 20)]
        self.assertEqual(samples[:12], [257, 64, 769, 65, 258, 66, 770, 67, 259, 68, 771, 69])
        self.assertEqual(samples[2*arm.WIDTH-4:2*arm.WIDTH], [3, 0, 1019, 1023])

    def test_stress_tiles_are_nested_and_change_only_the_specified_area(self):
        blank = b'\xff'*(arm.WIDTH*arm.HEIGHT*4)
        self.assertEqual(measure.add_texture(blank, 0), blank)
        small, large = (measure.add_texture(blank, side) for side in (48, 96))
        for start, stride, scale in measure.PLANES:
            width = 48//scale
            for y in range(measure.TOP-1, measure.TOP + 49):
                left = start + 2*(stride*y + measure.LEFT//scale)
                right = left + width*2
                if measure.TOP <= y < measure.TOP + 48:
                    self.assertEqual(small[left:right], large[left:right])
                    self.assertLess(max(array('H', small[left:right])), 1024)
                    self.assertEqual(small[left-2:left], b'\xff\xff')
                    self.assertEqual(small[right:right+2], b'\xff\xff')
                else:
                    self.assertEqual(small[left:right], blank[left:right])
        for side in (-1, 15, 641, 672):
            with self.assertRaises(ValueError):
                measure.add_texture(blank, side)
        with self.assertRaises(ValueError):
            measure.add_texture(blank[:-1], 48)


if __name__ == '__main__':
    unittest.main()
