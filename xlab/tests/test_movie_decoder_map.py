"""Reproduce the decoder difference chart without shipping any camera images."""
import json
from pathlib import Path
import struct
import sys
import unittest
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'mac-emulator'))
import decoder_map


class DecoderFigure(unittest.TestCase):
    def test_separate_the_three_planes_and_count_visible_block_edges(self):
        normal = bytearray(1920 * 1080 * 4)
        reference = bytearray(normal)
        for x, y in [(1512, 928), (1519, 935), (1520, 935), (1831, 1023), (1832, 1023)]:
            struct.pack_into('<H', normal, (y * 1920 + x) * 2, 1)
        normal[1920*1080*2] = 1
        normal[-2] = 1
        result = decoder_map.compare(normal, reference)
        self.assertEqual(result['different'], [5, 1, 1])
        self.assertEqual(result['outside_y'], 1)
        self.assertEqual(result['blocks'], [[0, 0, 2], [1, 0, 1], [39, 11, 1]])
        with self.assertRaises(ValueError):
            decoder_map.compare(normal[:-2], reference)

    def test_plot_uses_actual_first_frame_and_diff_counts(self):
        proof = json.loads((ROOT/'mac-emulator/examples/movie-422.json').read_bytes())
        svg = decoder_map.draw(proof)
        self.assertEqual(svg, (ROOT/'docs/decoder-422.svg').read_text())
        root = ElementTree.fromstring(svg)
        groups = root.findall('{http://www.w3.org/2000/svg}g')
        self.assertEqual([g.attrib['id'] for g in groups], ['f60', 'simd60'])
        full = proof['validation']['full_frame']
        for name in ['f60', 'simd60']:
            data = full['digit_map'][name]
            src = full['first_frame'][name]
            self.assertEqual(data['different'], [src[k]['n'] for k in ('Y', 'Cb', 'Cr')])
            self.assertEqual(data['outside_y'], 0)
            self.assertEqual(sum(cell[2] for cell in data['blocks']), src['Y']['n'])
        full['digit_map']['f60']['blocks'][0][2] -= 1
        with self.assertRaises(ValueError):
            decoder_map.draw(proof)


if __name__ == '__main__':
    unittest.main()
