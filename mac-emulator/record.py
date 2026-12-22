"""Record a simulated GFX50S II MOV to a temporary virtual card."""
import argparse
from contextlib import contextmanager
import json
from pathlib import Path
import shutil
from statistics import median
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
import movie_422
import movie_arm422 as guest
import run
from images import DAT_HASH, ZIP_HASH, local, need, prepare, sha
from movie_card import movies_from_card
from movie_checks import COLOR_GRAIN, GRAIN_FRAMES, check_bars, inspect_clip, validate_grain
from movie_geometry import FHD, INTRA_SIZES, SIZES, buffer_layout, check_geometry, level_for
from movie_profile import RATES, SECOND_STEPS, check_capture, max_seconds, movie_profile, profile_time


def recording_chroma(chroma, stress):
    need(not stress or not chroma, '--stress-hz does not record a MOV or use --chroma')
    return None if stress else chroma or '422'


@contextmanager
def staging(out):
    """Keep the card, inputs and partial outputs private, even after an error."""
    need(not out.exists(), '--out must be a new folder')
    out.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with TemporaryDirectory(dir=out.parent, prefix='private-') as tmp:
        d = Path(tmp)
        yield d
        need(not out.exists(), '--out was created during recording')
        (d / 'deliver').rename(out)


def host_limit(seconds, size, fps, takes):
    """Bound host wall time independently of the guest clock and shutter."""
    extended = size != FHD or fps in ('240', '250') or takes == 2
    w, h = SIZES[size]
    # Allow one wall second per 25 million chart pixels on large HFR runs.
    pixels = seconds * round(RATES[fps]) * w * h
    allowance = max(seconds * (30 if extended else 18), (pixels + 24999999) // 25000000)
    return max(420, 120 + allowance) * takes


def recording_actions(seconds, film, delay_ms=0, fps='29.97', size=FHD, chroma='420'):
    limit = max_seconds(fps, size, chroma)
    need(2 <= seconds <= limit, f'Use 2 to {limit} seconds for this recording profile')
    step = SECOND_STEPS.get(fps, 1)
    need(seconds % step == 0, f'At {fps} fps use a multiple of {step} seconds')
    actions, start = run.movie_ready()
    if film:
        # Same menu path as movie-film, relative to the later lensless standby.
        actions += run.buttons('o..ldr', start + 700, 1250)
        actions += run.buttons('r.uuuu..', start + 11300, 1250)
        actions += run.buttons('o....s', start + 24400, 1250)
        start += 34000
    first = start + 700 + delay_ms
    # At these clocks compensate for one 60-picture group at
    # the shutter. Preserve all guest pictures, timestamps and samples.
    last = first + 1000 * seconds + {'144': 417, '240': 250, '250': 240}.get(fps, 0)
    return actions + run.shutter(first) + run.shutter(last), last + 7200


def two_takes(first, end):
    """Stay in the same boot. Replay the two shutter presses after a quiet gap."""
    offset = first[-4]['at_ms'] - first[-8]['at_ms'] + 8300
    again = [dict(a, at_ms=a['at_ms'] + offset) for a in first[-8:]]
    need(again[0]['at_ms'] > end, 'Overlapping movie actions')
    return first + again, end + offset, offset


def check_audio(counters, fps):
    """A decodable silent track alone cannot prove that the converter ran."""
    converted, skipped = counters['audio_converted'], counters['audio_skipped']
    tails = counters['audio_silent_tail']
    need(converted > 0 and skipped == 0, f'XP4 audio converted {converted}, skipped {skipped}')
    need(0 <= tails <= converted and (tails > 0) == (fps == '64'),
         f'Unexpected silent tail count {tails} at {fps} fps')


def queue_report(vpu):
    """Preserve dimensions and selected control words, without guest pointers."""
    encoded = vpu.get('encoded', 0)
    need(encoded > 0 and encoded == vpu.get('frames_seen') and not vpu.get('frames'),
         'Unpaired or missing video frames')
    events = {code: next((tick for tick, page, header in vpu['history']
                          if page == queue and header & 0xffff == code), None)
              for code, queue in ((1001, 0), (3001, 2))}
    need(events[1001] and events[3001] and events[1001] <= events[3001],
         'Missing or out-of-order GO or FRAME')
    if not vpu.get('movie_stop_tick'):
        timing = vpu.get('movie_timing') or ()
        span = ''
        if len(timing) >= 2 and 0 < timing[0] < timing[1]:
            span = f', input span {(timing[1] - timing[0]) / 54000:.3f} ms'
        raise ValueError(f'Missing STOP after {encoded} frames{span}')
    need(events[3001] < vpu['movie_stop_tick'], 'Missing or out-of-order STOP')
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


def recording_queues(current, counters, ratio, fps, seconds, takes, strict, arm=False):
    sessions = [current]
    if current.get('previous_movie'):
        sessions.insert(0, current['previous_movie'])
    need(len(sessions) == takes, 'Missing or extra recording session')
    result = []
    for source in sessions:
        queue = queue_report(source)
        queue.update(cadence(source))
        if fps != '29.97' or strict:
            queue.update(check_capture(source, counters, ratio, fps, seconds, takes, arm=arm))
        result.append(queue)
    if takes == 2:
        need(sessions[0]['movie_stop_tick'] < sessions[1]['movie_timing'][0] and
             result[0]['frame'] == result[1]['frame'] and
             result[0]['params_3003'] == result[1]['params_3003'], 'Recording profile changed between takes')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dat', type=Path, required=True)
    parser.add_argument('--r23', type=Path)
    parser.add_argument('--film-800t', action='store_true', help='Select 8T in the R23 movie menu')
    parser.add_argument('--seconds', type=int,
                        help='Target seconds. Use multiples of 15 at 64, 5 at 144 and 6 at 250 fps')
    parser.add_argument('--takes', default=1, choices=(1, 2), type=int,
                        help='Number of separate clips per boot. Seconds apply to each clip.')
    parser.add_argument('--size', choices=SIZES,
                        help='Simulated processed chart. Larger sizes use separate virtual buffers')
    parser.add_argument('--chroma', choices=('422', '420'),
                        help='Default 422 verifies every frame and uses 10-bit libx264 unless ARM is selected. '
                             '420 only reproduces historic OpenH264 experiments.')
    parser.add_argument('--compact-buffers', action='store_true',
                        help='Restrict a numbered larger chart to the two original movie pool ranges')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--fps', choices=RATES, default='29.97',
                      help='Simulator movie profile. Default 29.97, high rates use temporary RAM.')
    parser.add_argument('--frame-id', action='store_true',
                        help='Print and verify the MOVDC sequence on the test bars')
    parser.add_argument('--fine-422', action='store_true',
                        help='Color grain only. Request QP 3, verify peak plane MAE <= 0.1, up to 320 Mbps')
    parser.add_argument('--arm-sweep', action='store_true',
                        help='Implies --arm-422. Vary and verify the low bits in a moving 48x48 tile. '
                             '60 seconds covers the whole picture.')
    parser.add_argument('--arm-grain', type=int, choices=guest.TEXTURES, default=0, metavar='SIDE',
                        help='Implies --arm-422. Extra moving 10-bit texture, 48/96/144/192/240. '
                             'Larger patches can miss the recording deadline. No frame substitution.')
    parser.add_argument('--arm-422', action='store_true',
                        help='Encode 2656x1494 29.97p on the simulated ARM core. No host x264. '
                             'Selects numbered 10-bit 4:2:2, two compact packed pools and full verification.')
    parser.add_argument('--packed-422', action='store_true',
                        help='Read checked odd lines from the original MOVDC buffer at VPU submission')
    parser.add_argument('--x264-preset', choices=('superfast', 'ultrafast'),
                        help='4:2:2 only. Override the tested preset to replay an earlier recording')
    parser.add_argument('--grain-side', type=int, choices=GRAIN_FRAMES, default=0,
                        help='Noise width. 180/264/384 use 10-bit Y/Cb/Cr, 512/768/848 vary luma')
    mode.add_argument('--stress-hz', type=int, choices=(60, 120),
                      help='Test packed DMA cadence. Save metrics instead of a MOV.')
    parser.add_argument('--stress-sensor', action='store_true',
                        help='Also scale simulated sensor timing to --stress-hz')
    parser.add_argument('--shutter-delay-ms', '--stress-delay-ms', type=int, choices=(0, 2000),
                        default=0, help='Delay both presses without moving the high-speed clock switch')
    parser.add_argument('--build', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    chroma = recording_chroma(args.chroma, args.stress_hz)
    args.arm_422 = args.arm_422 or args.arm_sweep or bool(args.arm_grain)
    guest.select(args, chroma)
    args.size = args.size or FHD
    use422 = chroma == '422'
    host422 = use422 and not args.arm_422
    need(not args.packed_422 or use422, '--packed-422 requires 10-bit 4:2:2 recording')
    need(not args.x264_preset or use422, '--x264-preset requires 10-bit 4:2:2 recording')
    preset = movie_422.preset_for(args.size, args.x264_preset) if host422 else None
    args.frame_id = args.frame_id or use422
    if args.seconds is None:
        args.seconds = SECOND_STEPS.get(args.fps, 5)
    actions, ms = recording_actions(args.seconds, args.film_800t, args.shutter_delay_ms,
                                    args.fps, args.size, chroma or '420')
    validate_grain(args.grain_side, args.size, args.fps,
                   args.seconds * round(RATES[args.fps]), args.frame_id, chroma, args.fine_422)
    larger = args.size != FHD
    need(not args.compact_buffers or (larger and args.frame_id),
         '--compact-buffers requires a larger chart with --frame-id')
    if args.compact_buffers:
        buffer_layout(args.size, compact=True, arm=args.arm_422)
    need(not larger or not args.stress_hz, 'Stress tests require the stock chart')
    need(not args.film_800t or args.r23, '8T requires --r23')
    need(not args.stress_sensor or args.stress_hz, '--stress-sensor requires --stress-hz')
    hfr = args.fps != '29.97'
    need(not args.shutter_delay_ms or args.stress_hz or hfr or larger,
         '--shutter-delay-ms needs a high-speed profile or stress mode')
    need(shutil.which('ffmpeg') and shutil.which('ffprobe'), 'Install ffmpeg and ffprobe first')
    build, out = local(args.build), local(args.out)
    need(not args.frame_id or hfr or larger or use422,
         '--frame-id needs 422, a high rate or a larger chart')
    need(args.takes == 1 or args.frame_id, 'Two takes require --frame-id')
    extended = larger or args.fps in ('240', '250') or args.takes == 2
    restart = None
    if hfr or larger or args.takes == 2:
        at = profile_time(actions, args.shutter_delay_ms)
        if args.takes == 2:
            actions, ms, offset = two_takes(actions, ms)
            restart = at + offset
    scene = '422' if use422 else 'extended' if extended else 'hfr' if hfr else 'record'
    if use422 and (args.size in INTRA_SIZES or level_for(args.size, args.fps, chroma) >= 60
                   or (larger and args.fps == '250')):
        scene = 'extended422'
    if args.grain_side in COLOR_GRAIN:
        scene = 'color422'
    if args.packed_422:
        scene = 'packed422'
    if args.arm_422:
        scene = 'sweep422' if args.arm_sweep else 'arm422'
        if args.arm_grain:
            scene = 'armgrain'
    exe, receipt = run.check_build(build, scene)
    env = run.session_env('record')
    env['GFX50S2_RECORD'] = '1'
    if args.packed_422:
        env['GFX50S2_PACKED422'] = '1'
    if args.stress_hz:
        env['GFX50S2_STRESS_HZ'] = str(args.stress_hz)
    if args.stress_sensor:
        env['GFX50S2_STRESS_SENSOR'] = '1'
    with staging(out) as d:
        deliver = d / 'deliver'
        deliver.mkdir(mode=0o700)
        arm_code = guest.build(d) if args.arm_422 else None
        prepare(args.dat, args.r23, build / 'src', d)
        print('Recording in the simulator. Simulated seconds', ms / 1000, flush=True)
        wall = host_limit(args.seconds, args.size, args.fps, args.takes)
        cli = [exe, 'boot', '--camera', 'camera.json', '--cpu-backend', 'dynarmic',
               '--seconds', str(ms / 1000), '--wall-seconds', str(wall),
               '--actions', json.dumps(actions), '--screenshot', 'screen.png']
        if hfr or larger:
            profile = movie_profile(args.fps, at, args.size, args.compact_buffers, restart,
                                    arm_code=arm_code).encode('ascii')
            (d / 'movie.toml').write_bytes(profile)
            if args.arm_422:
                env.update(GFX50S2_ARM422='1', GFX50S2_MOVIE_AT_MS=str(at))
                if args.arm_sweep:
                    env['GFX50S2_ARM_SWEEP'] = '1'
                if args.arm_grain:
                    env['GFX50S2_GRAIN_SIDE'] = str(args.arm_grain)
            if hfr:
                env.update(GFX50S2_MOVIE_FPS=args.fps, GFX50S2_MOVIE_AT_MS=str(at))
            if larger:
                env['GFX50S2_MOVIE_SIZE'] = args.size
            if args.frame_id:
                env['GFX50S2_FRAME_ID'] = '1'
            if args.grain_side:
                env['GFX50S2_GRAIN_SIDE'] = str(args.grain_side)
            cli += ['--patch', 'movie.toml']
        if not args.stress_hz:
            cli += ['--save-card', 'card.img']
        per_take = args.seconds * round(RATES[args.fps])
        if host422:
            texture = movie_422.texture_offset(args.grain_side, args.fps, per_take)
            trace = movie_422.replay(cli, d, env, wall + 60, args.size, args.fps,
                                     args.takes * per_take, texture, args.fine_422, preset)
        else:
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
                        audio_silent_tail=sum(x.get('audio_silent_tail', 0) for x in blocks),
                        audio_skipped=sum(x.get('audio_skipped', 0) for x in blocks))
        if args.arm_422:
            guest.check_writes(trace.pop('arm_writes'), arm_code, at)
            guest.require_complete(devices['xp4-mali-v61'], counters['resz_jobs'], per_take, args.takes)
            lines = trace.pop('arm_lines')
            units = guest.receipts(lines, args.takes * per_take)
            evidence = ('\n'.join(lines) + '\n').encode('ascii')
            (deliver / 'arm422.sha256').write_bytes(evidence)
            counters['arm422'] = dict(code_sha256=sha(arm_code), code_bytes=len(arm_code),
                                      evidence_sha256=sha(evidence), frames=len(units))
        if args.packed_422:
            counters['packed_readback'] = trace['packed_readback']
        check_audio(counters, args.fps)
        if args.stress_hz:
            report = stress_report(devices['xp4-mali-v61'], args.stress_hz, args.stress_sensor)
            need(receiver['period_ticks'] == report['sensor_period_ticks'],
                 'Simulated receiver timing differs from requested period')
            report.update(build=receipt, shutter_interval_s=args.seconds, counters=counters,
                          timing_words=run.observations('live', trace)['timing_words'])
            if args.shutter_delay_ms:
                report['shutter_delay_ms'] = args.shutter_delay_ms
            (d / 'screen.png').rename(deliver / 'screen.png')
            (deliver / 'stress.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
            print(report)
            return
        ratio = trace['state']['timeline']['ratio']
        queues = recording_queues(devices['xp4-mali-v61'], counters, ratio,
                                  args.fps, args.seconds, args.takes, larger or use422, arm=args.arm_422)
        if hfr or larger:
            counters.update(instructions_per_tick=ratio, switch_ms=at, profile_sha256=sha(profile))
        if extended or use422:
            counters['instructions_per_tick'] = ratio
            counters['geometry'] = check_geometry(devices, args.size, args.compact_buffers, arm=args.arm_422)
            counters['sensor_timing_words'] = run.observations('live', trace)['timing_words']
        audio = run.movie_evidence(trace)
        del trace, devices, receiver, blocks
        report = dict(build=receipt,
                      dat_sha256=DAT_HASH, r23_sha256=ZIP_HASH if args.r23 else None,
                      requested_film='8T' if args.film_800t else 'STD',
                      requested_fps=args.fps, requested_size=args.size, frame_id=args.frame_id,
                      requested_seconds=args.seconds,
                      shutter_interval_s=(actions[-4]['at_ms'] - actions[-8]['at_ms']) / 1000,
                      virtual_ms=ms,
                      counters=counters,
                      input='simulated colour bars', chroma='4:2:2' if use422 else '4:2:0',
                      encoder='host libx264, High 4:2:2 Intra, 10-bit' if use422 else 'host OpenH264, IDR only',
                      simulated_audio=audio)
        if args.arm_422:
            report['encoder'] = guest.ENCODER
            if args.arm_sweep:
                report.update(arm_sweep=True, input='simulated colour bars with a moving 10-bit precision tile')
            if args.arm_grain:
                report.update(arm_grain=args.arm_grain, input='simulated colour bars with dynamic 10-bit ARM texture')
        if host422:
            report['x264_preset'] = preset
        if args.grain_side:
            pattern = '10-bit Y/Cb/Cr' if args.grain_side in COLOR_GRAIN else 'luma'
            report.update(input=f'simulated colour bars with dynamic {pattern} noise',
                          requested_grain_side=args.grain_side)
            if use422:
                report['texture_qp_offset'] = texture
                if args.fine_422:
                    report['fine_422'] = True
        if args.compact_buffers:
            report['compact_buffers'] = True
        clips, takes = [], []
        with (d / 'card.img').open('rb') as card:
            for i, (name, data) in enumerate(movies_from_card(card, args.takes, arm=args.arm_422)):
                clip = deliver / Path(name).name
                clip.write_bytes(data)
                clips.append(clip)
                takes.append(dict(source=name, bytes=len(data), sha256=sha(data), vpu=queues[i]))
                del data
        # The card can be larger than the file, especially in stress runs.
        # Release it before decoding all pictures and measuring the probes.
        (d / 'card.img').unlink()
        for i, (clip, take) in enumerate(zip(clips, takes)):
            count = take['vpu']['encoded']
            label = i * count // (2 if args.fps == '59.94' else 1)
            take['media'] = inspect_clip(clip, count, args.fps, args.frame_id,
                                         args.size, args.grain_side, label, chroma, args.fine_422,
                                         arm_units=units[i*count:(i+1)*count] if args.arm_422 else None,
                                         sweep=args.arm_sweep, arm_grain=args.arm_grain)
        if args.takes == 1:
            report.update(takes[0])
        else:
            need(takes[0]['media']['last_dma_id'] < takes[1]['media']['first_dma_id'],
                 'DMA sequence did not advance between takes')
            report.update(takes=takes, second_start_ms=actions[-8]['at_ms'])
        if args.shutter_delay_ms:
            report['shutter_delay_ms'] = args.shutter_delay_ms
        (deliver / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
        (d / 'screen.png').rename(deliver / 'screen.png')
    for clip, take in zip(clips, takes):
        print(out / clip.name, take['media'])


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit('Stopped. ' + str(exc))
