"""Keep the figure in the development journal in sync with the measured takes."""
import json
from pathlib import Path
import sys
import unittest
from xml.etree import ElementTree

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'mac-emulator'))
import plot_422


class Figure(unittest.TestCase):
    def test_mean_is_weighted_by_the_actual_422_sample_counts(self):
        self.assertEqual(plot_422.mean([1, 0, 0]), 0.5)
        self.assertEqual(plot_422.mean([0, 1, 0]), 0.25)
        self.assertEqual(plot_422.mean([0, 0, 1]), 0.25)

    def test_published_values_and_paired_sources(self):
        proof = json.loads((ROOT/'mac-emulator/examples/movie-422.json').read_bytes())
        expected = (ROOT/'docs/movie-422.svg').read_text()
        self.assertEqual(plot_422.draw(proof), expected)
        svg = ElementTree.fromstring(expected)
        ns = {'s': 'http://www.w3.org/2000/svg'}
        groups = svg.findall('s:g', ns)
        controls = proof['validation']['fine_control']
        self.assertEqual({g.attrib['id'] for g in groups}, set(controls))
        for group in groups:
            key = group.attrib['id']
            text = ' '.join(group.itertext())
            for k in (key, controls[key]):
                c = proof['recordings'][k]
                self.assertIn(f"{c['video_bps']/1e6:.2f}", text)
                self.assertIn(f"{plot_422.mean(c['color_grain']['mean_absolute']):.4f}", text)
        proof['recordings']['fine120']['dma_ids'][0] += 1
        with self.assertRaises(ValueError):
            plot_422.draw(proof)


if __name__ == '__main__':
    unittest.main()
