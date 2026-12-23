"""Cold 2.12 playback of simulator MOVs. Local libavcodec models decoder pixels only."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import shlex
import statistics
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from replay import emu, images, movie_card, need, pack, run, video
import check_playback as mac

CLOCK = 54_000_000


def nal(data):
    return struct.pack('<I', len(data)) + data


def parameters(extra):
    """Read the actual AVCDecoderConfigurationRecord for these lab files."""
    need(len(extra) > 7 and extra[0] == 1 and extra[4:6] == b'\xff\xe1',
         'Expected one SPS and four byte lengths')
    length = int.from_bytes(extra[6:8], 'big')
    end = 8+length
    need(length > 1 and end+3 < len(extra) and extra[8] & 31 == 7 and extra[end] == 1,
         'Invalid AVC parameters')
    pps = int.from_bytes(extra[end+1:end+3], 'big')
    need(pps > 1 and end+3+pps <= len(extra) and extra[end+3] & 31 == 8, 'Invalid PPS')
    return nal(extra[8:end]) + nal(extra[end+3:end+3+pps])


def sequence(path, count):
    """Reconstruct the expected compressed input independently of the guest."""
    probe = ['ffprobe', '-v', 'error', *mac.LOCAL_MOV, '-select_streams', 'V',
             '-of', 'json', '-show_entries']
    raw = json.loads(subprocess.check_output([*probe, 'stream=extradata', '-show_data', path]))
    rows = raw['streams'][0]['extradata'].strip().splitlines()
    extra = b''.join(bytes.fromhex(row.split(': ', 1)[1].split('  ', 1)[0]) for row in rows)
    prefix = parameters(extra)
    frames = json.loads(subprocess.check_output([*probe, 'packet=pos,size', path]))['packets']
    need(len(frames) == count, 'Wrong number of samples')
    expected = []
    with path.open('rb') as f:
        for i, entry in enumerate(frames):
            f.seek(int(entry['pos']))
            length = int(entry['size'])
            need(6 <= length <= 1 << 20, 'Unsupported picture length')
            packet = f.read(length)
            need(len(packet) == length and int.from_bytes(packet[:4], 'big') == length-4
                 and packet[4] & 31 == 5, 'The player needs one complete IDR slice per picture')
            unit = (prefix if not i else b'') + nal(packet[4:])
            expected.append((len(unit), pack.sha(unit)))
    return expected


def cadence(steps, fps, *, panel, pause=False):
    """Check the 59.94 Hz panel without rounding a 24/25p frame to two refreshes."""
    median = statistics.median(steps)
    if fps not in (Fraction(25), Fraction(24), Fraction(24000, 1001)):
        need(abs(median*float(fps)-1) < (.05 if panel else .08),
             'Unexpected panel cadence' if panel else 'Unexpected median playback cadence')
        return
    tick = 1001/60000
    # The decoder fills eight frames ahead. Only scanout is paced throughout.
    if not panel:
        need(1.9 < median/tick < 3.1, 'Unexpected decoder cadence')
        return
    gaps = [s for s in steps if not (pause and s > .5)]
    need(gaps and all(min(abs(s/tick-n) for n in (2, 3)) < .08 for s in gaps),
         'Expected two or three panel refreshes per picture')
    if not pause:
        need(abs(sum(gaps) - len(gaps)/float(fps)) < 1.1*tick, 'Panel clock drift')


def panel_proof(trace, first, count, fps, partial, pause):
    """Compare RESZ output with pixels fetched at the actual LCDC scanout.

    The guest decodes and resizes several frames ahead, then rotates the
    screen buffers. The filmstrip starts at y=0. The movie starts at y=96.
    """
    decoder = trace['display']
    scaler, scaled = trace['scaler'], trace['scaled']
    # At a deliberate mid-play stop the decoder may be several frames
    # ahead of both the scaler and LCD. Only a completed run claims all.
    need(len(scaler) <= len(decoder) and (partial or len(scaler) == len(decoder))
         and [r[-1] for r in scaler] == [r[-1] for r in decoder[:len(scaler)]],
         'Decoded pixels did not reach the scaler in order')
    need(len(scaled) == len(scaler) and
         all(src[0] == out[0] and int(src[0]) >= int(dec[0])
             for dec, src, out in zip(decoder, scaler, scaled)),
         'Missing screen-sized frames or impossible buffer times')
    pool = scaled[first:first+count]
    hashes = [row[-1] for row in pool]
    need(2 <= len(pool) <= count and len(set(hashes)) == len(pool),
         'Downscaled chart images are not distinct')
    start = int(pool[0][0])
    scans = trace['panel']
    need(all(int(b[0]) > int(a[0]) for a, b in zip(scans, scans[1:])),
         'LCD scanout clock did not advance')
    panels = [row for row in scans if int(row[0]) >= start and int(row[2]) == 96]
    shown = [row for i, row in enumerate(panels) if i == 0 or row[-1] != panels[i-1][-1]]
    need(len(shown) >= 2 and (partial or len(shown) == count) and len(shown) <= len(pool),
         f'Panel showed {len(shown)} pictures for {count} decoder submissions')
    for i, ((t, address, _, pixel), (done, dest, expected)) in enumerate(zip(shown, pool)):
        need(int(t) >= int(done) and dest == address and pixel == expected,
             f'Panel surface lost, out of order or wrong at picture {i+1}')
    if not partial:
        need(any(int(row[0]) > int(shown[-1][0]) and int(row[2]) == 0 for row in trace['panel']),
             'Panel did not return to file view')
    steps = [(int(b[0])-int(a[0]))/CLOCK for a, b in zip(shown, shown[1:])]
    median = statistics.median(steps)
    elapsed = (int(shown[-1][0])-int(shown[0][0]))/CLOCK
    expected = (len(shown)-1)/float(fps)
    if pause:
        need(max(steps) > .5, 'Pause did not hold')
    else:
        need(abs(elapsed-expected) < .08 and max(steps) < 2.1/float(fps),
             'Unexpected display time span or hold')
    cadence(steps, fps, panel=True, pause=pause)
    return dict(panel_frames=len(shown), scaler_matches=len(pool), median_panel_ms=round(1000*median, 3),
                max_panel_gap_ms=round(1000*max(steps), 3), panel_span_s=round(elapsed, 5),
                panel_sha256=pack.sha(''.join(row[-1] for row in shown).encode('ascii')))


def check_covers(before, after, target, pixel, adjacent=None, previous=False):
    """A two-entry filmstrip prefetches both neighbors, wrapping to the same title."""
    if adjacent is None:
        need(not previous and all((n, sha) == target and px == pixel
                                  for _, n, sha, px in before+after), 'First picture or cover changed')
        return
    need(adjacent != target, 'Two distinct cover packets required')
    selected = [target, adjacent, adjacent, target]
    initial = [adjacent, target, target, adjacent] if previous else []
    need([(n, sha) for _, n, sha, _ in before] == initial+selected
         and [(n, sha) for _, n, sha, _ in after] == selected,
         'Unexpected filmstrip before or after playback')
    adjacent_pixels = {px for _, n, sha, px in before+after if (n, sha) == adjacent}
    need(len(adjacent_pixels) == 1 and pixel not in adjacent_pixels and
         all(px == pixel for _, n, sha, px in before+after if (n, sha) == target),
         'Filmstrip pixels did not match the selected cover')


def check(trace, expected, start, fps, *, partial=False, pause=False, adjacent=None, previous=False):
    need(not trace['state']['failure'] and not trace['discovery_callee_stubs']
         and not trace['play_writes'] and trace['cpu_backend'] == 'dynarmic', 'Incomplete guest')
    devices = {m['kind']: m['state'] for m in trace['state']['bus']['devices']}
    rows = [(int(t)/CLOCK, int(n), sha, pixel) for t, n, sha, pixel in trace['display']]
    need(devices['xp4-mali-v61'].get('decoded') == len(rows) and rows, 'No complete decoded output')
    need(all(b[0] > a[0] for a, b in zip(rows, rows[1:])), 'Decoder clock did not advance')
    first = sum(t < start/1000 for t, *_ in rows)
    need(0 < first < len(rows) and len(expected) > 1, 'Missing thumbnail or PLAY')
    body = rows[first:first+len(expected)]
    after = rows[first+len(expected):]
    if partial:
        need(2 <= len(body) < len(expected) and not after, 'Expected a playing picture')
    else:
        need(len(body) == len(expected) and after, 'Player failed to return to the cover')
    need([(n, sha) for _, n, sha, _ in body] == expected[:len(body)],
         'A picture was lost, repeated, out of order or different at the decoder')
    check_covers(rows[:first], after, expected[0], body[0][3], adjacent, previous)
    unique = len({p for *_, p in body})
    need(unique == len(body), 'Duplicated player surface on the moving chart')
    audio = devices['xp4-dma']['channels'][7]['completed']
    duration = len(body)/float(fps)
    need(audio > 0, 'No PCM transfers')
    if not partial:
        # Each full 30-picture section has 65 x 720 + 1248 stereo slots.
        # The final monitor block is silent. Pause can add monitor transfers.
        # Completion counts alone cannot verify the samples. See tx_signal.
        if fps == Fraction(30000, 1001) and len(body) % 30 == 0 and not pause:
            need(audio == 66*(len(body)//30)+1, 'Unexpected audio DMA block count')
        else:
            need(abs(audio - 66*duration) < max(6, duration*2), 'PCM DMA duration mismatch')
    steps = [b[0]-a[0] for a, b in zip(body, body[1:])]
    median = statistics.median(steps)
    if not partial:
        cadence(steps, fps, panel=False)
    elapsed = body[-1][0]-body[0][0]
    if pause:
        need(elapsed > duration+.5 and max(steps) > .5, 'Pause did not hold')
    panel = panel_proof(trace, first, len(body), fps, partial, pause)
    return dict(**panel, played=len(body), distinct_surfaces=unique, compressed_packets_matched=len(body),
                preview_frames=first, cover_frames=len(after), returned_to_cover=bool(after),
                audio_dma_blocks=audio, pause_resume=pause,
                median_decode_ms=round(median*1000, 3), max_decode_gap_ms=round(max(steps)*1000, 3),
                decode_span_s=round(elapsed, 4), scaler_jobs=devices['xp4-still-resz']['jobs'],
                sequence_sha256=pack.sha(''.join(x[2] for x in body).encode('ascii')),
                display_sha256=pack.sha(''.join(x[3] for x in body).encode('ascii')))


def identify(data):
    """Prove every 24-bit stereo sample against the two synthetic microphone slots."""
    need(len(data) >= 8*720 and len(data) % 8 == 0, 'Need whole stereo blocks')
    # The low bytes repeat every 65536 samples. The 120 and 80 sample
    # triangle periods distinguish their 15 possible phases within 20.48 s.
    mark = data[1] + (data[5] << 8)
    for first in range(mark, 983040, 65536):
        for n, (left, right) in enumerate(struct.iter_unpack('<ii', data)):
            i = first+n
            a = (abs(i % 120 - 60) - 30) * 16384 + (i & 255)
            b = (abs(i % 80 - 40) - 20) * 24576 + ((i >> 8) & 255)
            if (left, right) != (a << 8, b << 8):
                break
        else:
            return first
    raise ValueError('Missing, shifted or corrupt microphone samples')


class StartupSilence(ValueError):
    """Preserve exact MOV and TX agreement while rejecting incomplete capture."""
    def __init__(self, proof):
        self.proof = proof
        super().__init__(f"Unexpected leading silence: {proof['leading_zero_samples']} samples/channel")


def tx_signal(audio, rows):
    """Compare stereo samples in the 2.12 player with the microphone and the MOV."""
    # Neither channel of the reference pair can be zero simultaneously.
    # A silent prefix is a failure even when the rest and the player agree.
    lead = (len(audio)-len(audio.lstrip(b'\0')))//8
    first = identify(audio[lead*8:])
    need(rows, 'Missing serial output')
    slots = bytearray()
    end = None
    monitor = blocks = 0
    for tick, dest, hexdata in rows:
        data = bytes.fromhex(hexdata)
        need(0 < len(data) <= 8192*8 and len(data) % 8 == 0, 'Unexpected TX geometry')
        count = len(data)//8
        start = int(tick)-count*(CLOCK//48000)
        need(start >= 0 and (end is None or start == end), 'Non-contiguous sound output')
        end = int(tick)
        if dest == 'fff4f004':
            need(not monitor, 'Unexpected monitor gap')
            slots.extend(data)
            blocks += 1
        else:
            need(dest == 'fff78004' and len(slots) == len(audio) and not any(data),
                 'Unexpected secondary port or data')
            monitor += count
    need(slots == audio, 'Samples differ between the MOV and the serial output')
    proof = dict(input='simulated stereo, 400/600 Hz', mic_phase_mod_983040=first,
                 leading_zero_samples=lead, matched_mic_samples=len(audio)//8-lead,
                 recorded_samples_per_channel=len(audio)//8, tx_samples_per_channel=len(slots)//8,
                 tx_blocks=blocks, monitor_silence_samples=monitor, pcm_sha256=pack.sha(audio),
                 tx_sha256=pack.sha(slots), speaker_verified=False)
    if lead:
        raise StartupSilence(proof)
    return proof


def stereo(path, trace, count, preview_frames):
    """Read the raw stereo stream without filtering and compare the guest's output."""
    audio = subprocess.check_output(['ffmpeg', '-nostdin', '-v', 'error', '-xerror',
                                     *mac.LOCAL_MOV, '-i', path, '-map', '0:a:0',
                                     '-c:a', 'pcm_s32le', '-f', 's32le', '-'])
    need(len(audio) == count*8, 'Wrong microphone track length')
    rows = trace['audio_tx']
    dma = next(x['state'] for x in trace['state']['bus']['devices'] if x['kind'] == 'xp4-dma')
    need(len(rows) == dma['channels'][7]['completed'] > 0, 'Incomplete audio transmitter capture')
    try:
        proof = tx_signal(audio, rows)
    except StartupSilence as error:
        proof = error.proof
    # Compare the start of the first serial block to the first LCD scanout
    # of the moving image. This does not model a loudspeaker or sound latency.
    first = int(rows[0][0]) - (len(rows[0][2])//16)*(CLOCK//48000)
    # During this same-boot test the first surface can predate audio by a
    # few refreshes. Exclude standby and file view, using the verified frame.
    done, dst, sha = trace['scaled'][preview_frames]
    panel = [int(t) for t, address, y, pixel in trace['panel']
             if int(y) == 96 and int(t) >= int(done) and address == dst and pixel == sha]
    need(panel, 'Missing playback screen')
    proof['tx_minus_first_scan_ms'] = round((first-panel[0])*1000/CLOCK, 3)
    if proof['leading_zero_samples']:
        raise StartupSilence(proof)
    return proof


def build_decoder(directory):
    exe = directory/'screen-decoder'
    flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'libavcodec', 'libavutil'],
                                    text=True)
    subprocess.run(['cc', '-std=c11', '-O3', '-Wall', '-Werror', video.ROOT/'mac-emulator/screen_decode.c',
                    '-o', exe, *shlex.split(flags)], check=True)
    return exe


def run_guest(cmd, d, env, decoder):
    # Combined record + replay jobs set a longer host wall limit than
    # playback alone. Allow the guest to finish and flush the virtual card.
    wall_seconds = int(cmd[cmd.index('--wall-seconds') + 1]) if '--wall-seconds' in cmd else 600
    with subprocess.Popen([decoder], stdin=subprocess.PIPE, stdout=subprocess.PIPE) as worker:
        tx, rx = worker.stdin.fileno(), worker.stdout.fileno()
        env.update(GFX50S2_PLAY='1', GFX50S2_PLAY_INPUT=str(tx), GFX50S2_PLAY_OUTPUT=str(rx))
        try:
            trace = run.replay(cmd, d, env, timeout=wall_seconds + 30, pass_fds=(tx, rx))
        finally:
            worker.stdin.close()
            worker.stdout.close()
        need(worker.wait(timeout=8) == 0, 'Decoder rejected the guest bitstream')
        return trace


def buttons(seconds, partial, pause, play=None, *, previous=False, lead_ms=0):
    need(0 <= lead_ms <= 3000, 'Invalid PLAY delay')
    actions = []
    if play is None:
        actions, end = run.timeline('live', '')
        play = end + 1200
    actions.extend(dict(at_ms=play+i, gpio=dict(port=9, pin=6, high=v))
                   for i, v in ((0, False), (160, True)))
    if previous:
        play += 8000
        actions.extend(run.buttons('l', play))
    start = play+10000+lead_ms
    actions.extend(run.buttons('d', start))
    if pause:
        for at in (start+1550, start+3200):
            actions.extend(run.buttons('d', at))
    # Large chart files take longer to enter PLAY. Leave time for prefill.
    length = start + (850 + int(500*seconds) if partial else
                      int(seconds*1000) + 6450 + 2000*int(pause))
    return actions, start, length


def failure_details(trace, expected, start, shot):
    """Report only observations. A rejected trial never issues a success receipt."""
    begin = sum(int(r[0]) < start*54000 for r in trace['display'])
    rows = trace['display'][begin:begin+len(expected)]
    units = [(int(n), sha) for _, n, sha, _ in rows]
    shown = [row[-1] for row in trace['panel']
             if int(row[0]) >= start*54000 and int(row[2]) == 96]
    surfaces = [row[-1] for row in trace['scaled'][begin:begin+len(expected)]]
    skipped = [i for i, frame in enumerate(surfaces) if frame not in shown]
    panel = [int(t) for t, _, y, _ in trace['panel'] if int(t) >= start*54000 and int(y) == 96]
    times = [t for i, t in enumerate(panel) if not i or shown[i-1] != shown[i]]
    holds = [round((t1-t0)/900900, 3) for t0, t1 in zip(times, times[1:])]
    return dict(decoded_for_play=len(rows), compressed_match=units == expected, panel_holds=holds,
                panel_unique=len(set(shown)), missing_scaled_indices=skipped,
                screen_sha256=pack.sha(shot.read_bytes()))


class ReplayRejected(ValueError):
    def __init__(self, reason, details):
        self.details = details
        super().__init__(reason)


def reopen_config(camera, image):
    """Start with precisely the medium saved by the recording process."""
    card = camera['sd_card']
    need(set(card) == {'present', 'write_protected', 'files'}
         and set(card['files']) == {'FFMOD.CFG'}, 'Expected the unmodified recording setup')
    return dict(camera, sd_card=dict(present=True, write_protected=False, image=str(image)))


def no_recording(trace):
    vpu = next(d['state'] for d in trace['state']['bus']['devices'] if d['kind'] == 'xp4-mali-v61')
    need(not any(trace.get(k) for k in ('arm_lines', 'arm_writes', 'centers'))
         and not vpu.get('encoded'), 'Unexpected recording activity in PLAY')


def playback_budget(env, item, budget):
    """Use the unmodified 1x cold boot by default, or the 4x recording allowance."""
    need(budget in (1, 4), 'Unknown playback CPU budget')
    if budget == 4:
        env.update(GFX50S2_FRAME_ID='1', GFX50S2_ARM422='1', GFX50S2_MOVIE_AT_MS='24100')
        if item['width'] == 1920:
            env['GFX50S2_FHD422'] = '1'
        else:
            env['GFX50S2_MOVIE_SIZE'] = f"{item['width']}x{item['height']}"


def reopen(exe, d, out, entries, index, sound, *, lead_ms=0, budget=1):
    """Cold application process, same sparse FAT image, no file import or snapshot."""
    name, report = entries[index]
    previous = index != len(entries)-1
    suffix = str(index+1) if len(entries) > 1 else ''
    cfg, after, shot = d/'reopen.json', d/f'after{suffix}.img', out/f'reopen{suffix}.png'
    camera = json.loads((d/'camera.json').read_bytes())
    raw = d/'private.img'
    cfg.write_text(json.dumps(reopen_config(camera, raw)))
    env = run.session_env('record')
    env['GFX50S2_RECORD'] = '1'
    playback_budget(env, report, budget)
    if sound:
        env['GFX50S2_PCM'] = '1'
    actions, start, length = buttons(report['seconds'], False, False, previous=previous, lead_ms=lead_ms)
    decoder = d/'screen-decoder'
    if not decoder.exists():
        decoder = build_decoder(d)
    cmd = [exe, 'boot', '--camera', cfg, '--cpu-backend', 'dynarmic',
           '--seconds', str(length/1000), '--wall-seconds', '600', '--screenshot', shot,
           '--save-card', after, '--actions', json.dumps(actions)]
    trace = run_guest(cmd, d, env, decoder)
    no_recording(trace)
    with after.open('rb') as medium:
        found = {key: pack.sha(payload) for key, payload in
                 movie_card.movies_from_card(medium, len(entries), True)}
    need(found == {key: item['sha256'] for key, item in entries},
         'Movie name or content changed after reopening the virtual card')
    units = sequence(out/Path(name).name, report['frames'])
    adjacent = None
    if len(entries) > 1:
        other, neighbor = entries[1-index]
        adjacent = sequence(out/Path(other).name, neighbor['frames'])[0]
    try:
        screen = check(trace, units, start, Fraction(report['fps']),
                       adjacent=adjacent, previous=previous)
    except ValueError as error:
        details = failure_details(trace, units, start, shot)
        details.update(raw_card=True, cpu_budget=budget, extra_play_delay_ms=lead_ms, preserved_movie_sha256=report['sha256'])
        raise ReplayRejected(str(error), details) from error
    if 'same_session' in report:
        for metric in ('panel_sha256', 'sequence_sha256', 'display_sha256'):
            need(screen[metric] == report['same_session'][metric],
                 'The two playbacks diverged at '+metric)
    if sound:
        try:
            proof = stereo(out/Path(name).name, trace, report['pcm_samples'], screen['preview_frames'])
        except StartupSilence as error:
            # Finish checking BOTH files on this medium. The caller must
            # reject the entire pair if either capture starts with silence.
            if len(entries) == 1:
                raise
            proof = error.proof
        if 'stereo' in report:
            need(proof['tx_sha256'] == report['stereo']['tx_sha256'],
                 'Serial audio changed on cold boot')
        screen['stereo'] = proof
    if len(entries) > 1:
        screen.update(previous_selected=previous, movies_preserved=list(found.values()))
    return dict(raw_card=True, cpu_budget=budget, extra_play_delay_ms=lead_ms, preserved_movie_sha256=report['sha256'],
                screen_sha256=pack.sha(shot.read_bytes()), **screen)


def play(opts):
    out, build, package, movie = map(pack.local_path, (opts.out, opts.build, opts.package, opts.movie))
    need(not out.exists() and not opts.out.is_symlink(), 'Choose a new local folder')
    need(movie.stat().st_size <= 240_000_000 and not opts.movie.is_symlink(), 'Use a local lab clip')
    exe, receipt = run.check_build(build, 'playback')
    digest = pack.sha(package.read_bytes())
    recorded = movie.parent/'report.json'
    known = mac.movie.simulator_hashes()
    if recorded.is_file():
        info = json.loads(recorded.read_bytes())
        need(info.get('hardware_verified') is False, 'Use a simulation receipt')
        known.update(x['sha256'] for x in info['recordings'])
    item = mac.read_media(movie, known)
    need(item['source'] == 'known_simulator' and item['codec'] == 'h264'
         and (item['width'], item['height']) in ((1920, 1080), (2656, 1494), (3840, 2160))
         and 2 <= item['seconds'] < 11, 'Use a supported 2 to 10 second simulator MOV')
    expected = sequence(movie, item['frames'])
    actions, start, length = buttons(item['seconds'], opts.partial, opts.pause)
    out.mkdir(parents=True, mode=0o700)
    shot = out/'screen.png'
    with TemporaryDirectory(dir=out) as temp:
        d = Path(temp)
        decoder = build_decoder(d)
        original = images.apply_rc1
        try:
            pkg = pack.Package.load(package)
            images.apply_rc1 = emu.apply_package(pkg, emu.exported_spans(build/'src'))
            images.prepare(opts.dat, package, build/'src', d)
        finally:
            images.apply_rc1 = original
        cfg = d/'camera.json'
        cam = json.loads(cfg.read_bytes())
        cam['sd_card']['files']['DCIM/100_FUJI/DSCF0001.MOV'] = {'source': str(movie)}
        cfg.write_text(json.dumps(cam))
        env = run.session_env('record')
        env.update(GFX50S2_RECORD='1')
        # Reproduce the same virtual CPU allowance as a warm recording.
        # The default cold boot runs at one instruction per reference tick.
        # These switches must never introduce encoder work or patch writes.
        playback_budget(env, item, 4 if opts.record_budget else 1)
        cli = [exe, 'boot', '--camera', cfg, '--cpu-backend', 'dynarmic',
               '--seconds', str(length/1000), '--wall-seconds', '600',
               '--screenshot', shot, '--actions', json.dumps(actions)]
        trace = run_guest(cli, d, env, decoder)
        try:
            no_recording(trace)
            result = check(trace, expected, start, Fraction(item['fps']),
                           partial=opts.partial, pause=opts.pause)
        except ValueError as exc:
            # Preserve failure evidence separately. A rejected run never
            # writes a success receipt, even if the host can play the MOV.
            failure = dict(hardware_verified=False, passed=False, error=str(exc), emulator=receipt,
                           cpu_budget=4 if opts.record_budget else 1,
                           zip_sha256=digest, movie_sha256=item['sha256'], fps=item['fps'],
                           frames=item['frames'], **failure_details(trace, expected, start, shot))
            (out/'failure.json').write_text(json.dumps(failure, indent=2, sort_keys=True)+'\n')
            raise
        need(pack.sha(package.read_bytes()) == digest and
             pack.sha(movie.read_bytes()) == item['sha256'], 'Input changed')
    report = dict(hardware_verified=False, decoder='host libavcodec', emulator=receipt,
                  cpu_budget=4 if opts.record_budget else 1,
                  movie_sha256=item['sha256'], zip_sha256=digest, frames=item['frames'],
                  fps=item['fps'], screen_sha256=pack.sha(shot.read_bytes()), **result)
    (out/'report.json').write_text(json.dumps(report, indent=2, sort_keys=True)+'\n')
    print(f"{result['played']} of {item['frames']} packets, {result['panel_frames']} "
          f"on panel, cover restored {result['returned_to_cover']}")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--build', required=True, type=Path)
    parser.add_argument('--dat', type=Path, default=video.DAT)
    parser.add_argument('--package', required=True, type=Path)
    parser.add_argument('--movie', required=True, type=Path)
    parser.add_argument('--out', required=True, type=Path)
    parser.add_argument('--record-budget', action='store_true',
                        help='Diagnostic only: match the 4x virtual CPU budget used during capture')
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--partial', action='store_true', help='Capture mid-play, no completion claim')
    group.add_argument('--pause', action='store_true', help='Pause, resume and check completion')
    play(parser.parse_args())


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, subprocess.SubprocessError) as error:
        raise SystemExit(str(error))
