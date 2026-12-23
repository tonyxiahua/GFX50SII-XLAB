"""Cold simulation from an actual R23 Video V1 through V1.3 ZIP. No physical card is used."""
import argparse
from collections import Counter
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(HERE), str(ROOT / 'tools')]
import build as video
import check_r23_video as inspect
import emu
import images
import movie_arm422
import movie_card
import movie_checks
import pack
import run

need = pack.require
LIMITS = (80, 120, 160)
SECONDS = (2, 5, 10)
POLICIES = ('auto', 'ex', 'dc')
UHD = dict(zip((s[:-1] for s in video.UHD_RATES), inspect.movie.UHD_RATES))
MODE_ROWS = (0x0289492c, 0x0289486c, 0x028947ac, 0x028946ec)


def schedule(limit, seconds, policy, stock, pair, manual, delay=0, *,
             uhd=None, return_fhd=False, settle=False):
    need(0 <= delay <= 2000, "Use 0 to 2000 ms of shutter delay")
    actions, end = run.movie_ready()
    if uhd or return_fhd:
        # Original first-page Movie Mode. Up from FHD reaches the UHD
        # group without scrolling through added controls on page three.
        keys = 'o....r..' + 'u'*(4-list(UHD).index(uhd or '29.97')) + '..o........'
        if return_fhd:
            keys += 'r..dddd..o........'
        elif (limit, seconds, policy) != (80, 2, 'ex'):
            keys += 'd'*16+'..'
            choices = (LIMITS.index(limit), SECONDS.index(seconds), int(policy == 'dc'))
            for row, choice in enumerate(choices):
                if not any(choices[row:]):
                    break
                if row:
                    keys += 'd..'
                if choice:
                    # Give each popup two additional LCD/menu steps before OK.
                    # Delaying the shutter has no effect on a missed confirmation.
                    keys += 'r.'+'d'*choice+('..' if settle else '')+'o.......'
        keys += 's'
        actions.extend(run.buttons(keys, end+700, 1250))
        end += len(keys)*1250+7400
    elif not stock:
        values = [1, LIMITS.index(limit), SECONDS.index(seconds), POLICIES.index(policy)]
        keys = 'o....' + 'd'*16 + '...'
        for i, choice in enumerate(values):
            if i > 0 and not any(values[i:]):
                break
            if i:
                keys += 'd..'
            if choice:
                keys += 'r.' + 'd'*choice + 'o.......'
        keys += '..s'
        actions.extend(run.buttons(keys, end+700, 1250))
        end += len(keys)*1250+7400
    first = end+700+delay
    for i in range(2 if pair else 1):
        stop = first + (2000 if manual else seconds * 1000)
        actions.extend(run.shutter(first))
        if stock or manual:
            actions.extend(run.shutter(stop))
        first = stop+5300
    if not stock:
        # On return to the menu the last activated row is still selected.
        actions.extend(run.buttons('o....', stop+3900, 1250))
        stop += 10850
    return actions, end+50, stop+4300


def check_events(trace, opts, count):
    devices = {d['kind']: d['state'] for d in trace['state']['bus']['devices']}
    vpu = devices['xp4-mali-v61']
    need(not trace['state']['failure'] and not trace['discovery_callee_stubs'], 'Incomplete guest')
    need(trace['cpu_backend'] == 'dynarmic' and len(trace['instructions']) == 4
         and min(trace['instructions']) > 0, 'Expected four running XP4 cores')
    if opts.stock:
        if opts.return_fhd:
            saved = [e['arguments'][1] for e in sorted(trace['watch_pcs'], key=lambda e:e['tick'])
                     if e['pc'] == 0x88c098 and e['arguments'][0] == 0x407]
            need(saved == [56, 65, 62, 59, 56, 56, 59, 62, 65, 56],
                 f'Expected UHD selection followed by FHD confirmation, observed {saved}')
        previous = vpu.get('previous_movie', {})
        expected = count // (1 + int(opts.pair))
        need(vpu.get('encoded') == vpu.get('frames_seen') == expected and
             previous.get('encoded', 0) == previous.get('frames_seen', 0) ==
             (expected if opts.pair else 0), 'Wrong FHD baseline frame count')
        if opts.return_fhd:
            return dict(stock_frames=count, native_timing=saved, returned_to_fhd=True), []
        return dict(stock_frames=count), []
    warm = opts.same_session
    need(not trace.get('arm_writes') and (warm or not vpu.get('received')) and not vpu.get('encoded'),
         'Unexpected runtime patch, accelerator command or emulator codec')
    if opts.uhd:
        index = list(UHD).index(opts.uhd)
        watched = sorted(trace['watch_pcs'], key=lambda e: e['tick'])
        timing = [e['arguments'][1] for e in watched if e['pc'] == 0x88c098 and e['arguments'][0] == 0x407]
        rows = [e['arguments'][3] for e in watched if e['pc'] == 0x2341040]
        need(timing == [56, 65, 62, 59, 56][:5-index] and
             rows == [MODE_ROWS[index]] * (1+int(opts.pair)),
             f'Wrong native timing selection, preview IDs {timing}, recording rows {rows}')
    negative = opts.reject_overflow or opts.recover_overflow
    if negative:
        # The fixed EX chart cannot fit in 80M. Verify rejection before
        # attempting an explicit menu change, never silently retry as AUTO.
        events = sorted(trace['watch_pcs'], key=lambda e: e['tick'])
        attempts = [e for e in events if e['pc'] == 0x2341254]
        responses = [e['arguments'][0] for e in events if e['pc'] == 0x2341258]
        endings = [e for e in events if e['pc'] == 0x233e0a4]
        settings = [e for e in events if e['pc'] == 0x88c098]
        before = {e['arguments'][0]: e['arguments'][1] for e in settings
                  if attempts and e['tick'] < attempts[0]['tick']}
        if opts.uhd:
            need(before.get(0x7f6, 0) == LIMITS.index(opts.limit), 'Wrong UHD packet budget')
        else:
            need(before.get(0x7f5) == before.get(0x7f8) == 1, 'EX was not selected')
        need(len(attempts) == 1+count and responses == [0xffffffff] + [0]*count and
             [e['arguments'][1] for e in endings] == ([1, 0] if count else [1]),
             'Unexpected overflow or fallback behavior')
        if count:
            need(any(e['arguments'][:2] == [0x7f8, 0] and
                     endings[0]['tick'] < e['tick'] < attempts[1]['tick'] for e in settings),
                 'AUTO was not selected after the error')
        count += 1
    lines = trace['arm_lines']
    if opts.uhd and negative:
        # The producer can have one more frame in flight on overflow.
        need(len(lines) in (1, 2), 'Unexpected UHD overflow queue')
        count = len(lines)
    need(len(lines) == count and all(x.startswith('GFX SOURCE422 ') for x in lines),
         'Unexpected transport receipts or missing inputs')
    need([int(x.split()[2]) for x in lines] == list(range(count)), 'Non-contiguous RESZ inputs')
    hashes = [x.split()[-1] for x in lines]
    scaler = devices['xp4-still-resz']
    # In a same-boot PLAY run the scaler has also read the decoder surfaces
    # by the time registers are captured. SOURCE422 counts only record jobs.
    need(scaler['jobs'] == count or (warm and scaler['jobs'] > count), 'Incorrect number of resizes')

    def register(device, offset):
        data = device.get('regs', device.get('words'))
        return data[offset//4] if isinstance(data, list) else data[str(offset)]

    geometry = [register(devices['xp4-movdc0'], off) for off in (0x18, 0xd0)]
    geometry += [register(scaler, off) for off in (8, 0x14, 0x18, 0xe4)]
    expected = ([0x0437077f, 6144, 0x111, 0x0437077f, 0x0437077f, 6144] if opts.fhd else
                [0x05d50a7f, 7168, 0x111, 0x05d50a5f, 0x05d50a61, 7168])
    if opts.uhd:
        expected = [0x086f0eff, 10240, 0x111, 0x086f0eff, 0x086f0eff, 10240]
    if warm:
        need(geometry[:2] == expected[:2], 'Wrong MOVDC geometry')
    else:
        need(geometry == expected, 'Wrong DMA or resize geometry')
    events = sorted(trace['watch_pcs'], key=lambda row: row['tick'])
    select = lambda pc: [x for x in events if x['pc'] == pc]
    submitted, completed = select(0x2341254), select(0x2341258)
    if negative and opts.uhd:
        return dict(submitted=1, rejected=1, aborted=1, recovered=0, resize_jobs=count,
                    runtime_patches=0, vpu_commands=0, native_timing=timing), []
    if negative:
        return dict(submitted=count, rejected=1, aborted=1, recovered=count-1, resize_jobs=count,
                    runtime_patches=0, vpu_commands=0), hashes[1:]
    need(len(submitted) == len(completed) == count and not select(0x233df78),
         'Movie callback stalled or failed')
    need(all(x['arguments'][0] == 0 for x in completed), 'Packet rejected')
    need(len(select(0x233e0a4)) == 1+int(opts.pair) and
         all(x['arguments'][1] == 0 for x in select(0x233e0a4)), 'Teardown mismatch')
    settings = {x['arguments'][0]: x['arguments'][1] for x in select(0x88c098)}
    actual = [settings.get(k, 0) for k in range(0x7f5, 0x7f9)]
    expected = ([0, LIMITS.index(opts.limit), SECONDS.index(opts.seconds), int(opts.policy == 'dc')] if opts.uhd else
                [1, LIMITS.index(opts.limit), SECONDS.index(opts.seconds), POLICIES.index(opts.policy)])
    need(actual == expected,
         'Button sequence did not select the requested menu values')
    times = [(b['tick'] - a['tick']) / 54000 for a, b in zip(submitted, completed)]
    need(min(times) > 0, 'Overlapping submission clocks')
    signal = dict(submitted=len(times), min_ms=round(min(times), 3), max_ms=round(max(times), 3),
                  resize_jobs=count, runtime_patches=0, menu=actual)
    if opts.uhd:
        signal.update(native_timing=timing, rate_rows=rows, input_fps=opts.uhd)
    if warm:
        finish = select(0x233e0a4)[-1]['tick']
        need(vpu.get('decoded') and int(trace['display'][0][0]) > finish,
             'No playback after recording ended')
        signal.update(total_scaler_jobs=scaler['jobs'], total_vpu_commands=vpu['received'],
                      vpu_encoded=vpu.get('encoded', 0))
    else:
        signal.update(vpu_commands=0)
    return signal, hashes


def chart_numbers(path, frames, w=2656, h=1494):
    # The simulated MOVDC starts counting while the picture is still in
    # standby. Its sequence can also advance while the muxer is closed.
    digits = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path, '-map', '0:v:0',
        '-vf', f'crop=320:80:{w-408}:{h-144},extractplanes=y,scale=20:5:flags=area',
        '-fps_mode', 'passthrough', '-pix_fmt', 'gray', '-c:v', 'rawvideo', '-threads', '1',
        '-f', 'rawvideo', '-'])
    return movie_checks.check_frame_ids(digits, frames)


def decoded_hashes(path, frames):
    data = bytearray(2656*1494*4)
    whole = hashlib.sha256()
    seen = set()
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path, '-map', '0:v:0',
               '-pix_fmt', '+yuv422p10le', '-fps_mode', 'passthrough', '-c:v', 'rawvideo',
               '-threads', '1', '-f', 'rawvideo', '-']
    with subprocess.Popen(command, stdout=subprocess.PIPE) as decoder:
        try:
            for i in range(frames):
                need(decoder.stdout.readinto(data) == len(data), f'Incomplete DC decode at {i}')
                seen.add(hashlib.sha256(data).digest())
                whole.update(data)
            need(not decoder.stdout.read(1), 'Extra decoded picture')
        except BaseException:
            decoder.kill()
            raise
        need(not decoder.wait(), 'DC decode failed')
    return whole.hexdigest(), len(seen)


def center_digest(data, width, height, side):
    """Planar yuv422p10le. The coded macroblock rectangle includes bottom padding."""
    need(len(data) == width*height*4 and side in (160, 256, 320), 'Invalid decoded geometry')
    h = hashlib.sha256()
    view = memoryview(data)
    start_y = ((height+15)//16)*8-side//2
    plane = width*height
    for offset, stride, length in ((0, width*2, side*2), (2*plane, width, side),
                                   (3*plane, width, side)):
        pos = offset + stride*start_y + (stride-length)//2
        for _ in range(side):
            h.update(view[pos:pos+length])
            pos += stride
    return h.hexdigest()


def retained(path, report, hashes, refs, modes):
    """Check the declared region of each picture against the actual RESZ input."""
    w, h = report['width'], report['height']
    need(len(refs) == len(hashes) == len(modes) == report['frames'], 'Missing input references')
    expected = Counter(modes)
    need(expected == Counter(report['slices']), 'Slice/region mismatch')
    data = bytearray(w*h*4)
    aggregate = hashlib.sha256()
    distinct = set()
    full, center = 0, 0
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
               '-i', path, '-map', '0:v:0', '-pix_fmt', '+yuv422p10le', '-fps_mode', 'passthrough',
               '-c:v', 'rawvideo', '-threads', '1', '-f', 'rawvideo', '-']
    with subprocess.Popen(command, stdout=subprocess.PIPE) as decoder:
        try:
            for i, (source, targets, mode) in enumerate(zip(hashes, refs, modes)):
                need(decoder.stdout.readinto(data) == len(data), f'Incomplete decode at {i}')
                digest = hashlib.sha256(data).hexdigest()
                distinct.add(digest)
                aggregate.update(data)
                if mode == 'EX':
                    need(digest == source, f'Full frame differs at {i}')
                    full += 2*w*h
                else:
                    side = int(mode[2:])
                    need(len(targets) == 3 and
                         center_digest(data, w, h, side) == targets[(160, 256, 320).index(side)],
                         f'Retained {side}x{side} center differs at {i}')
                    center += 2*side*side
            need(not decoder.stdout.read(1), 'Unexpected decoded picture')
        except BaseException:
            decoder.kill()
            raise
        need(not decoder.wait(), 'Strict decode failed')
    need(len(distinct) == report['frames'], 'Chart did not advance every frame')
    report.update(planar_sha256=aggregate.hexdigest(), unique_pictures=len(distinct),
                  source_samples_checked=full, center_samples_checked=center,
                  all_pixels_exact=not center)


def decode(path, report, hashes, opts, refs, modes):
    if opts.stock:
        need(report['fhd_baseline'], 'Stock setting is not the 8-bit FHD reference')
        return
    if opts.uhd:
        need(Fraction(report['fps']) == UHD[opts.uhd], 'MOV and selected clock differ')
    need(report['uhd_422' if opts.uhd else 'fhd_422' if opts.fhd else 'target_format'] and report['first_keyframe'],
         'Recording does not match the target')
    counts = Counter(report['slices'])
    if opts.policy == 'ex':
        need(set(counts) == {'EX'}, 'Strict EX enabled a preview')
    if opts.policy == 'dc':
        need('EX' not in counts, 'Forced center preview was ignored')
    if refs or opts.fhd or opts.grain >= 1920:
        retained(path, report, hashes, refs, modes)
        if 'EX' in counts and len(counts) == 1:
            first, last = chart_numbers(path, report['frames'], report['width'], report['height'])
            if opts.uhd:
                marker = report.get('simulator_chart')
                need(marker and marker['first_phase'] == first % 2,
                     'The exact 10-bit 4:2:2 reference tile disagrees with the chart number')
            report.update(first_dma_id=first, last_dma_id=last)
        return
    if set(counts) == {'EX'}:
        units = [dict(source_sha256=h, pcm=0, vertical=0, horizontal=0) for h in hashes]
        first, last = chart_numbers(path, report['frames'])
        report.update(first_dma_id=first, last_dma_id=last, unique_pictures=report['frames'])
        evidence = movie_arm422.check_pixels(path, units, first if opts.grain else None, opts.grain)
        if opts.grain:
            report['grain_samples_checked'] = evidence['grain_exact_samples']
        report['source_samples_checked'] = evidence['exact_samples']
        report['planar_sha256'] = evidence['full_frame_sha256']
    else:
        digest, distinct = decoded_hashes(path, report['frames'])
        report.update(planar_sha256=digest, unique_pictures=distinct)
        report['source_samples_checked'] = 0


def replay(opts):
    build, out, zipfile = map(pack.local_path, (opts.build, opts.out, opts.package))
    need(not out.exists() and not opts.out.is_symlink(), 'Use a new output directory')
    modern = opts.fhd or opts.grain >= 1920 or opts.same_session or opts.reboot
    exe, receipt = run.check_build(build, 'uhd' if opts.uhd or opts.return_fhd else 'sound' if opts.sound else 'playback' if modern else 'armgrain')
    pkg = pack.Package.load(zipfile)
    need(zipfile.is_file(), 'Use the actual ZIP')
    digest = pack.sha(zipfile.read_bytes())
    initial = 'ex' if opts.recover_overflow else opts.policy
    actions, at, length = schedule(opts.limit, opts.seconds, initial, opts.stock,
                                   opts.pair, opts.manual, opts.shutter_delay_ms,
                                   uhd=opts.uhd, return_fhd=opts.return_fhd, settle=opts.settle_options)
    fps = round(UHD[opts.uhd]) if opts.uhd else 30
    takes, expected = 1+int(opts.pair), (2 if opts.manual else opts.seconds)*fps
    if opts.same_session:
        import playback
        # Skip the post-take menu visit. Press PLAY on the just-written
        # virtual card, without reloading the application or importing files.
        if opts.stock:
            # No post-take menu. Preserve the full manual stop sequence.
            opening = length+1050
        else:
            opening = length-9800
            actions = [a for a in actions if a['at_ms'] < length-11250]
        more, start, length = playback.buttons(2 if opts.manual else opts.seconds, False, False, play=opening)
        actions.extend(more)
    if opts.reject_overflow or opts.recover_overflow:
        # The first OK dismisses the native write-error prompt. Ask for
        # the actual menu again so that E2/000F can be checked visually.
        actions.extend(run.buttons('o....', length-2000, 1250))
        length += 6500
        if opts.recover_overflow:
            keys = 'r.u.o........s'
            actions.extend(run.buttons(keys, length, 1250))
            first = length + 1250*len(keys) + 6500
            actions.extend(run.shutter(first))
            actions.extend(run.buttons('o....', first+5900, 1250))
            length = first+17150
        else:
            takes = 0
    env = run.session_env('record')
    env.update(GFX50S2_RECORD='1', XT5_WATCH_ALL='1')
    if opts.sound:
        env['GFX50S2_PCM'] = '1'
    out.mkdir(mode=0o700, parents=True)
    need(shutil.disk_usage(out).free > 450_000_000, 'Insufficient local space for simulation')
    with TemporaryDirectory(dir=out) as tmp:
        d = Path(tmp)
        original = images.apply_rc1
        try:
            images.apply_rc1 = emu.apply_package(pkg, emu.exported_spans(build / 'src'))
            images.prepare(opts.dat, zipfile, build / 'src', d)
        finally:
            images.apply_rc1 = original
        card = d / 'private.img'
        cli = [exe, 'boot', '--camera', d / 'camera.json', '--cpu-backend', 'dynarmic',
               '--seconds', str(length/1000), '--wall-seconds', '1200', '--screenshot',
               out / 'screen.png', '--save-card', card, '--actions', json.dumps(actions)]
        if opts.return_fhd:
            cli += ['--watch-pcs', '0x88c098']
        if not opts.stock:
            if not opts.same_session:
                # The isolated recording fixture requires an empty edit list.
                empty = d / 'no-edits.toml'
                empty.write_text('patch = []\n', encoding='ascii')
                cli += ['--patch', empty]
            cli += ['--watch-pcs',
                    '0x2341040,0x2341254,0x2341258,0x233df78,0x233e0a4,0x88c098']
            env.update(GFX50S2_FRAME_ID='1', GFX50S2_MOVIE_AT_MS=str(at), GFX50S2_ARM422='1')
            if opts.uhd:
                env.update(GFX50S2_MOVIE_SIZE='3840x2160', GFX50S2_UHD_RATE=opts.uhd)
            elif opts.fhd:
                env.update(GFX50S2_FHD422='1')
            else:
                env.update(GFX50S2_MOVIE_SIZE='2656x1494')
            if opts.grain:
                env.update(GFX50S2_GRAIN_SIDE=str(opts.grain))
        print('Starting cold simulation', digest[:12], 'guest ms', length, flush=True)
        if opts.same_session:
            trace = playback.run_guest(cli, d, env, playback.build_decoder(d))
        else:
            trace = run.replay(cli, d, env, timeout=1250)
        try:
            signals, hashes = check_events(trace, opts, takes*expected)
        except ValueError as error:
            if opts.uhd or opts.return_fhd:
                events = sorted(trace.get('watch_pcs', ()), key=lambda item: item['tick'])
                controls = [e['arguments'][:2] for e in events if e['pc'] == 0x88c098 and
                            e['arguments'][0] in (0x407, 0x7f6, 0x7f7, 0x7f8)]
                failure = dict(hardware_verified=False, passed=False, error=str(error),
                               stage='record_events', emulator=receipt, zip_sha256=digest,
                               controls=controls, recording_rows=sum(e['pc'] == 0x2341040 for e in events),
                               settled=opts.settle_options, shutter_delay_ms=opts.shutter_delay_ms)
                (out/'failure.json').write_text(json.dumps(failure, indent=2, sort_keys=True)+'\n')
            raise
        if opts.uhd:
            signals['option_settle_ms'] = 2500 if opts.settle_options else 0
        refs = trace.get('centers', [])
        pins = json.loads((ROOT/'mac-emulator/pin.json').read_bytes())
        if not opts.stock and receipt['patch'] in (pins['playback_patch_sha256'], pins['sound_patch_sha256'],
                                                      pins['uhd_patch_sha256']):
            need(len(refs) == signals['resize_jobs'], 'Missing input center proofs')
            if opts.recover_overflow:
                refs = refs[1:]
        results, entries = [], []
        with card.open('rb') as src:
            for take, (name, data) in enumerate(movie_card.movies_from_card(src, takes, True)):
                path = out / Path(name).name
                with path.open('xb') as target:
                    target.write(data)
                del data
                modes = []
                report = inspect.inspect(path, set(), opts.limit, modes=modes)
                report['source'] = 'known_simulator'
                need(report['frames'] == expected, 'Truncated recording')
                if not opts.stock:
                    # The aborted request consumed one camera timecode tick
                    # and a file number, but did not leave a MOV in DCIM.
                    if opts.recover_overflow:
                        need(path.name == 'DSCF0002.MOV' and report['slices'] == {'DC160': 60},
                             'Expected the second file to contain the AUTO preview')
                    first_label = take*expected + int(opts.recover_overflow)
                    need(report['first_timecode'] == first_label,
                         f'Expected starting timecode {first_label}, got {report["first_timecode"]}')
                span = slice(take*expected, (take+1)*expected)
                decode(path, report, hashes[span], opts, refs[span], modes)
                entries.append((name, report))
                if opts.sound and opts.stock:
                    pcm = playback.mac.pcm_track(path, report)
                    need(pcm['channels'] == 2 and pcm['depth'] == 24,
                         'Expected a stereo 24-bit OFF control')
                    report['pcm_samples'] = pcm['samples_per_channel']
                if opts.same_session and take == takes-1:
                    units = playback.sequence(path, report['frames'])
                    neighbor = None
                    if opts.pair:
                        sibling, other = entries[0]
                        neighbor = playback.sequence(out/Path(sibling).name, other['frames'])[0]
                    report['same_session'] = playback.check(trace, units, start, Fraction(report['fps']),
                                                           adjacent=neighbor)
                    if opts.sound:
                        try:
                            report['stereo'] = playback.stereo(
                                path, trace, report['pcm_samples'], report['same_session']['preview_frames'])
                        except ValueError as err:
                            if opts.pair and isinstance(err, playback.StartupSilence):
                                report['stereo'] = err.proof
                            else:
                                failure = dict(hardware_verified=False, passed=False, error=str(err),
                                               emulator=receipt, zip_sha256=digest, movie=report,
                                               seconds=opts.seconds, grain=opts.grain, policy=opts.policy,
                                               limit=opts.limit, shutter_delay_ms=opts.shutter_delay_ms)
                                if isinstance(err, playback.StartupSilence):
                                    failure['stereo'] = err.proof
                                (out/'failure.json').write_text(json.dumps(failure, indent=2, sort_keys=True)+'\n')
                                raise
                if take and 'first_dma_id' in report and 'last_dma_id' in results[-1]:
                    need(report['first_dma_id'] > results[-1]['last_dma_id'],
                         'Chart sequence did not advance between takes')
                print(path.name, report['frames'], report['pixel_format'], flush=True)
                results.append(report)
        if opts.reboot:
            import playback
            for index, (_, report) in enumerate(entries):
                try:
                    report['reopened_card'] = playback.reopen(
                        exe, d, out, entries, index, opts.sound, lead_ms=opts.play_delay_ms)
                except ValueError as err:
                    failure = dict(hardware_verified=False, passed=False, error=str(err),
                                   stage='raw_card_replay', emulator=receipt,
                                   zip_sha256=digest, movie=report)
                    if isinstance(err, playback.ReplayRejected):
                        failure['observed'] = err.details
                    (out/'failure.json').write_text(json.dumps(failure, indent=2, sort_keys=True)+'\n')
                    raise
        need(len(results) == takes and pack.sha(zipfile.read_bytes()) == digest,
             'Missing take or package changed')
        evidence = dict(zip_sha256=digest, hardware_verified=False, emulator=receipt, signal=signals,
                        grain=opts.grain, limit=opts.limit, policy=opts.policy, seconds=opts.seconds,
                        manual=opts.manual, stock=opts.stock, recordings=results,
                        shutter_delay_ms=opts.shutter_delay_ms)
        if opts.sound and opts.pair:
            muted = []
            for i, movie in enumerate(results, 1):
                cold = movie['reopened_card']['stereo']
                need(cold['pcm_sha256'] == cold['tx_sha256'], 'Second playback sound differs')
                if cold['leading_zero_samples']:
                    muted.append(i)
            if muted:
                error = 'Unexpected leading silence in take(s) '+str(muted)
                evidence.update(passed=False, stage='microphone', error=error)
                (out/'failure.json').write_text(json.dumps(evidence, indent=2, sort_keys=True)+'\n')
                raise ValueError(error)
        (out/'report.json').write_text(json.dumps(evidence, indent=2, sort_keys=True)+'\n')
    return evidence


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--dat', type=Path, default=video.DAT)
    parser.add_argument('--build', type=Path, default=video.BUILD)
    parser.add_argument('--limit', type=int, choices=LIMITS, default=80)
    parser.add_argument('--seconds', type=int, choices=SECONDS, default=2)
    parser.add_argument('--policy', choices=POLICIES, default='auto')
    parser.add_argument('--fhd', action='store_true', help='Use the FHD V1.2F package')
    parser.add_argument('--uhd', choices=tuple(UHD), help='Use V1.3 and select this UHD movie rate')
    parser.add_argument('--return-fhd', action='store_true', help='Select UHD and then return to 1080/29.97P')
    parser.add_argument('--grain', type=int, choices=(0, 48, 96, 144, 192, 240, 1920, 2656, 3840), default=0)
    parser.add_argument('--stock', action='store_true', help='Leave the new setting OFF')
    parser.add_argument('--sound', action='store_true',
                        help='Verify stereo test input during same-session playback')
    parser.add_argument('--same-session', action='store_true',
                        help='Open the new recording immediately on the same virtual card')
    parser.add_argument('--reboot', action='store_true',
                        help='Cold-start 2.12 from the saved FAT image and verify playback and file bytes')
    parser.add_argument('--pair', action='store_true')
    parser.add_argument('--shutter-delay-ms', type=int, default=0,
                        help='Vary the first shutter time without moving the menu or source start (0..2000)')
    parser.add_argument('--settle-options', action='store_true',
                        help='Wait an extra 2500 ms before confirming each UHD page-three selection')
    parser.add_argument('--play-delay-ms', type=int, default=0,
                        help='Extra time at the cover before cold PLAY (0..3000 ms)')
    parser.add_argument('--manual', action='store_true', help='Press stop after 2 s with a longer limit')
    overflow = parser.add_mutually_exclusive_group()
    overflow.add_argument('--reject-overflow', action='store_true',
                        help='Negative test: strict EX, 80M, 240-pixel grain. Expect no MOV.')
    overflow.add_argument('--recover-overflow', action='store_true',
                          help='Reject EX, use the menu to select AUTO and record in the same boot')
    opts = parser.parse_args()
    need(not opts.settle_options or (opts.uhd and
         (opts.limit != 80 or opts.seconds != 2 or opts.policy == 'dc')),
         'Use --settle-options with UHD page-three settings')
    need(0 <= opts.play_delay_ms <= 3000 and (not opts.play_delay_ms or opts.reboot),
         'Use 0..3000 ms of extra PLAY delay with --reboot')
    need(not opts.reboot or not (opts.reject_overflow or opts.recover_overflow),
         'Use ordinary completed takes for raw card replay')
    need(not opts.sound or opts.same_session, 'Use --sound with --same-session')
    need(not opts.same_session or not opts.pair or opts.reboot,
         'Use --reboot to check both titles after same-session playback of the latest')
    need(not opts.same_session or not ((opts.manual and not opts.uhd) or
                                       opts.reject_overflow or opts.recover_overflow),
         'Use completed automatic, UHD manual or OFF takes for same-session playback')
    need(sum(map(bool, (opts.uhd, opts.fhd, opts.return_fhd))) <= 1, 'Choose one movie package')
    if opts.return_fhd:
        opts.stock = True
    if opts.uhd:
        need(not opts.stock and not opts.recover_overflow,
             'UHD selects full frame or an explicit diagnostic')
        if opts.policy != 'dc':
            opts.policy = 'ex'
    need(opts.grain < 1920 or opts.grain == (3840 if opts.uhd else 1920 if opts.fhd else 2656),
         'Wrong full texture width')
    if opts.uhd and opts.reject_overflow:
        need(opts.policy == 'ex' and not opts.manual and not opts.pair and opts.seconds == 2
             and opts.grain in (0, 3840),
             'Use the full texture for the UHD overflow check')
        opts.grain = 3840
    elif opts.reject_overflow or opts.recover_overflow:
        need(not opts.stock and not opts.manual and not opts.pair and opts.limit == 80
             and opts.seconds == 2 and opts.grain in (0, 240) and opts.policy in ('auto', 'ex'),
             'Use the default settings with --reject-overflow')
        opts.grain, opts.policy = 240, ('auto' if opts.recover_overflow else 'ex')
    need(not opts.stock or (not opts.grain and opts.policy == 'auto' and not opts.manual
                            and opts.limit == 80), 'Stock control has no XLAB overrides')
    need(not opts.manual or opts.seconds > 2, 'Choose 5 or 10 s for manual stop')
    replay(opts)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error))
