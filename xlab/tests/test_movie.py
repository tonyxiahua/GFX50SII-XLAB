"""Movie controls, session evidence and build compatibility. No firmware required."""
import json
from pathlib import Path
import sys
from tempfile import TemporaryDirectory
import unittest

EMU = Path(__file__).resolve().parents[2] / 'mac-emulator'
sys.path.insert(0, str(EMU))
import run  # noqa: E402


class MovieTests(unittest.TestCase):
    def test_dial_stays_in_movie_until_scene_ends(self):
        live, live_end = run.timeline('live', '')
        for scene in ('movie', 'movie-menu', 'movie-mode', 'movie-film'):
            with self.subTest(scene=scene):
                self.assertIn(scene, run.SCENES)
                actions, end = run.timeline(scene, '')
                self.assertEqual(live, actions[:len(live)])
                extra = actions[len(live):]
                self.assertEqual(extra[0]['gpio'], dict(port=7, pin=5, high=False))
                self.assertGreater(extra[0]['at_ms'], live_end)
                self.assertGreater(end - extra[0]['at_ms'], 3000)
                self.assertFalse(any(a.get('gpio', {}).get('port') == 7 and
                                     a['gpio']['pin'] == 5 for a in extra[1:]))
                self.assertEqual(actions, sorted(actions, key=lambda a: a['at_ms']))
                self.assertLess(extra[-1]['at_ms'], end)
                if scene == 'movie':
                    self.assertEqual(len(extra), 1)
                else:
                    self.assertEqual(extra[1]['adc'], dict(channel=3, sample=2800))
                extended, later = run.timeline(scene, 'd')
                self.assertEqual(extended[:len(actions)], actions)
                self.assertGreater(extended[len(actions)]['at_ms'], end)
                self.assertGreater(later, extended[-1]['at_ms'])

    def test_baseline_scenes(self):
        scenes = json.loads((EMU / 'examples/session-checks.json').read_bytes())['scenes']
        for scene, ref in scenes.items():
            events, end = run.timeline(scene, '')
            self.assertEqual((len(events), end), (ref['input_events'], ref['requested_ms']))
            self.assertFalse(any(a.get('gpio') == dict(port=7, pin=5, high=False) for a in events))

    def test_recorded_movie_sessions(self):
        reference = json.loads((EMU / 'examples/movie-checks.json').read_bytes())
        pin = json.loads((EMU / 'pin.json').read_bytes())
        self.assertEqual(reference['patch_sha256']['probe-capable'], pin['probe_patch_sha256'])
        records = reference['sessions']
        for scene in ('movie-mode', 'movie-menu'):
            self.assertEqual(records['stock-' + scene]['screen_sha256'],
                             records['r23-' + scene]['screen_sha256'])
        for name in ('movie-final-probe', 'movie-final-probe-r23'):
            vpu = records[name]['vpu']
            self.assertTrue(vpu['go'])
            self.assertEqual((vpu['frames_seen'], vpu['encoded']), (0, 0))

    def test_movie_film_needs_r23(self):
        self.assertIn('movie-film', run.R23_SCENES)
        self.assertNotIn('movie-mode', run.R23_SCENES)
        events, _ = run.timeline('movie-film', '')
        self.assertEqual(sum(a.get('adc', {}).get('sample') == 2074
                             for a in events if a['at_ms'] > 31500), 4)

    def test_probe_only(self):
        self.assertIn('movie-probe', run.MOVIE_SCENES)
        for scene in run.SCENES:
            events, end = run.timeline(scene, '')
            env = run.session_env(scene)
            full = [e for e in events if e.get('gpio') == dict(port=0, pin=1, high=False)]
            if scene == 'movie-probe':
                self.assertEqual(env['GFX50S2_VPU_PROBE'], '1')
                self.assertEqual(len(full), 1)
                self.assertLess(full[0]['at_ms'], end)
                self.assertEqual([e['gpio']['pin'] for e in events[-4:]], [0, 1, 1, 0])
                self.assertEqual([e['gpio']['high'] for e in events[-4:]], [False, False, True, True])
                with self.assertRaises(ValueError):
                    run.timeline(scene, 's')
            else:
                self.assertNotIn('GFX50S2_VPU_PROBE', env)
                self.assertFalse(full)

    def test_probe_refuses_placeholder_output_and_missing_requests(self):
        state = dict(received=3, sent=3, history=[[5, 0, 0x3f1], [8, 0, 1001]])
        dev = dict(kind='xp4-mali-v61', state=state)
        with self.assertRaises(ValueError):
            run.vpu_evidence([])
        probe = run.vpu_evidence([dev])
        self.assertEqual(probe['frames_seen'], 0)
        self.assertTrue(probe['go'])
        state['encoded'] = 1
        with self.assertRaises(ValueError):
            run.vpu_evidence([dev])
        state.update(encoded=0, received=0)
        with self.assertRaises(ValueError):
            run.vpu_evidence([dev])

    def test_movie_requires_audio_build(self):
        pin = json.loads((EMU / 'pin.json').read_bytes())
        with TemporaryDirectory() as tmp:
            d = Path(tmp)
            (d / 'fujimod-emulator').write_bytes(b'test')
            def write(patch):
                receipt = dict(commit=pin['commit'], executable=run.sha(b'test'), patch=patch)
                (d / 'build.json').write_text(json.dumps(receipt))
            write(pin['previous_patch_sha256'])
            run.check_build(d, 'menu')
            for scene in run.MOVIE_SCENES:
                with self.assertRaisesRegex(ValueError, 'audio'):
                    run.check_build(d, scene)
            write('unknown')
            with self.assertRaises(ValueError):
                run.check_build(d, 'menu')
            write(pin['probe_patch_sha256'])
            run.check_build(d, 'movie-probe')
            with self.assertRaisesRegex(ValueError, 'Recording'):
                run.check_build(d, 'record')
            write(pin['record_patch_sha256'])
            run.check_build(d, 'record')
            with self.assertRaisesRegex(ValueError, 'High-speed'):
                run.check_build(d, 'hfr')
            write(json.loads((EMU / 'examples/hfr-checks.json').read_bytes())['build']['patch'])
            run.check_build(d, 'hfr')
            with self.assertRaisesRegex(ValueError, 'extended'):
                run.check_build(d, 'extended')
            write(pin['patch_sha256'])
            run.check_build(d, 'extended')
            run.check_build(d, 'hfr')
            run.check_build(d, 'record')
            run.check_build(d, 'movie')
            (d / 'fujimod-emulator').write_bytes(b'changed')
            with self.assertRaises(ValueError):
                run.check_build(d, 'movie')

    def test_audio_evidence(self):
        channels = [dict(completed=0, submitted=False) for _ in range(16)]
        devices = [dict(kind='xp4-dma', state=dict(channels=channels))]
        trace = dict(state=dict(bus=dict(devices=devices)))
        with self.assertRaises(ValueError):
            run.movie_evidence(trace)
        channels[4].update(completed=64, submitted=True)
        channels[8].update(completed=63, submitted=True)
        result = run.movie_evidence(trace)
        self.assertEqual(result['completed_blocks'], {'4': 64, '8': 63})
        self.assertNotIn('registers', str(result))
        devices.clear()
        with self.assertRaises(ValueError):
            run.movie_evidence(trace)

    def test_live_observation_does_not_assume_an_fps(self):
        regs = {'404': 0x2061e, '408': 0x1b047d, '0': 1234}
        sensor = dict(kind='imaging-sensor', state=dict(command=dict(registers=regs)))
        trace = dict(state=dict(bus=dict(devices=[sensor])))
        self.assertEqual(run.observations('live', trace), {
            'timing_words': {'0x194': '0x0002061e', '0x198': '0x001b047d'}})
        self.assertEqual(run.observations('menu', trace), {})
        regs.clear()
        self.assertEqual(run.observations('live', trace)['timing_words'], {})


if __name__ == '__main__':
    unittest.main()
