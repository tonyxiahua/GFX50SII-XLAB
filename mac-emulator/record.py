"""Record a simulated GFX50S II MOV to a temporary virtual card."""
import argparse
import json
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run
from images import DAT_HASH, ZIP_HASH, local, need, prepare, sha
from movie_card import movie_from_card
from movie_checks import check_bars, inspect_clip
from movie_profile import MAX_SECONDS, RATES, check_capture, movie_profile, profile_time


def recording_actions(seconds, film, delay_ms=0, fps='29.97'):
    limit = MAX_SECONDS[fps]
    need(2 <= seconds <= limit, f'Use 2 to {limit} seconds between shutter presses')
    actions, start = run.movie_ready()
    if film:
        # Same menu path as movie-film, relative to the later lensless standby.
        actions += run.buttons('o..ldr', start + 700, 1250)
        actions += run.buttons('r.uuuu..', start + 11300, 1250)
        actions += run.buttons('o....s', start + 24400, 1250)
        start += 34000
    first = start + 700 + delay_ms
    last = first + 1000 * seconds
    return actions + run.shutter(first) + run.shutter(last), last + 7200


def queue_report(vpu):
    """Preserve dimensions and selected control words, without guest pointers."""
    encoded = vpu.get('encoded', 0)
    need(encoded > 0 and encoded == vpu.get('frames_seen') and not vpu.get('frames'),
         'Unpaired or missing video frames')
    events = {code: next((tick for tick, page, header in vpu['history']
                          if page == queue and header & 0xffff == code), None)
              for code, queue in ((1001, 0), (3001, 2))}
    need(events[1001] and events[3001] and vpu.get('movie_stop_tick')
         and events[1001] <= events[3001] < vpu['movie_stop_tick'],
         'Missing or out-of-order GO, FRAME or STOP')
    width, height, fmt, stride = vpu['movie_input']
    return dict(frames_seen=vpu['frames_seen'], encoded=encoded,
                go_to_first_ms=round((events[3001] - events[1001]) / 54000, 3),
                frame=dict(width=width, height=height, format=hex(fmt), stride=stride),
                params_3003=vpu.get('movie_params', {}), stop_seen=True)


def cadence(vpu):
    """Measure arrivals independently of the requested clock or playback rate."""
    starts = [tick for tick, page, header in vpu.get('history', ())
              if page == 2 and header & 0xffff == 3001]
    if len(starts) < 2:
        return dict(history_frames=len(starts), median_interval_ms=None, measured_queue_hz=None)
    intervals = [b - a for a, b in zip(starts, starts[1:])]
    need(starts[-1] > starts[0], 'No elapsed time in the FRAME history')
    return dict(history_frames=len(starts),
                history_span_ms=round((starts[-1] - starts[0]) / 54000, 3),
                median_interval_ms=round(median(intervals) / 54000, 3),
                measured_queue_hz=round(54000000 * len(intervals) / (starts[-1] - starts[0]), 3))


def stress_report(vpu, hz, sensor=False):
    go = any(page == 0 and header & 0xffff == 1001 for _, page, header in vpu.get('history', ()))
    stop = bool(vpu.get('movie_stop_tick'))
    status = ('no_go' if not go else 'no_frames' if not vpu.get('frames_seen') else
              'no_stop' if not stop else 'stopped')
    return dict(scope='packed MOVDC and sensor' if sensor else 'packed MOVDC only',
                status=status, go_seen=go, stop_seen=stop,
                vpu_irq_pending=bool(vpu.get('pending')),
                unsent_replies=len(vpu.get('outbox', ())),
                sensor_period_ticks=54000000 // hz if sensor else 1801800,
                requested_dma_hz=hz, **cadence(vpu),
                frames_seen=vpu.get('frames_seen', 0), encoded=vpu.get('encoded', 0),
                params_3003=vpu.get('movie_params', {}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dat', type=Path, required=True)
    parser.add_argument('--r23', type=Path)
    parser.add_argument('--film-800t', action='store_true', help='Select 8T in the R23 movie menu')
    parser.add_argument('--seconds', type=int, default=5,
                        help='Interval between presses (2-12, up to 120 for integer 60/120 fps)')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--fps', choices=RATES, default='29.97',
                      help='Simulator movie profile. Default 29.97, high rates use temporary RAM.')
    parser.add_argument('--frame-id', action='store_true',
                        help='Print and verify the MOVDC sequence on high-speed test bars')
    mode.add_argument('--stress-hz', type=int, choices=(60, 120),
                      help='Test packed DMA cadence. Save metrics instead of a MOV.')
    parser.add_argument('--stress-sensor', action='store_true',
                        help='Also scale simulated sensor timing to --stress-hz')
    parser.add_argument('--shutter-delay-ms', '--stress-delay-ms', type=int, choices=(0, 2000),
                        default=0, help='Delay both presses without moving the high-speed clock switch')
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    need(not args.film_800t or args.r23, '8T requires --r23')
    need(not args.stress_sensor or args.stress_hz, '--stress-sensor requires --stress-hz')
    hfr = args.fps != '29.97'
    need(not args.shutter_delay_ms or args.stress_hz or hfr,
         '--shutter-delay-ms needs a high-speed profile or stress mode')
    need(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Install ffmpeg and ffprobe first')
    actions, ms = recording_actions(args.seconds, args.film_800t, args.shutter_delay_ms, args.fps)
    build, out = local(args.build), local(args.out)
    need(not args.frame_id or hfr, '--frame-id requires --fps 59.94, 60 or 120')
    exe, receipt = run.check_build(build, 'hfr' if hfr else 'record')
    out.mkdir(mode=0o700, parents=True)
    env = run.session_env('record')
    env['GFX50S2_RECORD'] = '1'
    if args.stress_hz:
        env['GFX50S2_STRESS_HZ'] = str(args.stress_hz)
    if args.stress_sensor:
        env['GFX50S2_STRESS_SENSOR'] = '1'
    with TemporaryDirectory(dir=out, prefix='private-') as tmp:
        d = Path(tmp)
        prepare(args.dat, args.r23, build / 'src', d)
        print('Recording in the simulator. Simulated seconds', ms / 1000, flush=True)
        wall = max(420, 120 + 18 * args.seconds)
        cli = [exe, 'boot', '--camera', 'camera.json', '--cpu-backend', 'dynarmic',
               '--seconds', str(ms / 1000), '--wall-seconds', str(wall),
               '--actions', json.dumps(actions), '--screenshot', 'screen.png']
        if hfr:
            at = profile_time(actions, args.shutter_delay_ms)
            profile = movie_profile(args.fps, at).encode('ascii')
            (d / 'movie.toml').write_bytes(profile)
            env.update(GFX50S2_MOVIE_FPS=args.fps, GFX50S2_MOVIE_AT_MS=str(at))
            if args.frame_id:
                env['GFX50S2_FRAME_ID'] = '1'
            cli += ['--patch', 'movie.toml']
        if not args.stress_hz:
            cli += ['--save-card', 'card.img']
        trace = run.replay(cli, d, env, timeout=wall + 60)
        need(not trace['state']['failure'] and not trace['discovery_callee_stubs']
             and trace['now'] >= ms * 54000, 'Stopped or incomplete recording session')
        devices = {x['kind']: x.get('state') for x in trace['state']['bus']['devices']}
        blocks = [x['state'] for x in trace['state']['bus']['devices']
                  if x['kind'] == 'xpp-register-block']
        receiver = devices['imaging-receiver']
        counters = dict(movdc0_frames=devices['xp4-movdc0']['frames'],
                        receiver_frames=receiver['state']['frames'],
                        receiver_period_ticks=receiver['period_ticks'],
                        raw_dma_frames=devices['imaging-sensor']['sensor']['frames'],
                        resz_jobs=devices['xp4-still-resz']['jobs'],
                        audio_converted=sum(x.get('audio_converted', 0) for x in blocks),
                        audio_skipped=sum(x.get('audio_skipped', 0) for x in blocks))
        need(counters['audio_converted'] > 0 and not counters['audio_skipped'],
             'Missing or unsupported XP4 audio conversion')
        if args.stress_hz:
            report = stress_report(devices['xp4-mali-v61'], args.stress_hz, args.stress_sensor)
            need(receiver['period_ticks'] == report['sensor_period_ticks'],
                 'Simulated receiver timing differs from requested period')
            report.update(build=receipt, shutter_interval_s=args.seconds, counters=counters,
                          timing_words=run.observations('live', trace)['timing_words'])
            if args.shutter_delay_ms:
                report['shutter_delay_ms'] = args.shutter_delay_ms
            (d / 'screen.png').rename(out / 'screen.png')
            (out / 'stress.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
            print(report)
            return
        vpu = queue_report(devices['xp4-mali-v61'])
        vpu.update(cadence(devices['xp4-mali-v61']))
        if hfr:
            ratio = trace['state']['timeline']['ratio']
            vpu.update(check_capture(devices['xp4-mali-v61'], counters, ratio,
                                     args.fps, args.seconds))
            counters.update(instructions_per_tick=ratio, switch_ms=at, profile_sha256=sha(profile))
        audio = run.movie_evidence(trace)
        del trace, devices, receiver, blocks
        with (d / 'card.img').open('rb') as card:
            name, data = movie_from_card(card)
        clip = d / Path(name).name
        clip.write_bytes(data)
        report = dict(source=name, bytes=len(data), sha256=sha(data), build=receipt,
                      dat_sha256=DAT_HASH, r23_sha256=ZIP_HASH if args.r23 else None,
                      requested_film='8T' if args.film_800t else 'STD',
                      requested_fps=args.fps, frame_id=args.frame_id,
                      shutter_interval_s=args.seconds, virtual_ms=ms,
                      counters=counters,
                      input='simulated colour bars', encoder='host OpenH264, IDR only',
                      simulated_audio=audio, vpu=vpu)
        del data
        report['media'] = inspect_clip(clip, vpu['encoded'], args.fps, args.frame_id)
        if args.shutter_delay_ms:
            report['shutter_delay_ms'] = args.shutter_delay_ms
        (d / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        for file in [clip, d / 'screen.png', d / 'report.json']:
            file.rename(out / file.name)
        print(out / clip.name, report['media'])


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit('Stopped. ' + str(exc))
