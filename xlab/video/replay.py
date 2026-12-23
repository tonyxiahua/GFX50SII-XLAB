"""Cold simulation from an actual R23 Video V1 through V1.4 ZIP. No physical card is used."""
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
UHD['60'] = Fraction(60)
MODE_ROWS = (0x0289492c, 0x0289486c, 0x028947ac, 0x028946ec, 0x02894aac)


def schedule(limit, seconds, policy, stock, pair, manual, delay=0, *,
             uhd=None, return_fhd=False, settle=False, sixty=False, fhd60=False, last_take=False):
    need(0 <= delay <= 2000, "Use 0 to 2000 ms of shutter delay")
    actions, end = run.movie_ready(setup_delay=2700 if sixty else 0)
    if uhd or return_fhd or fhd60:
        # Original first-page Movie Mode. Up from FHD reaches the UHD
        # group without scrolling through added controls on page three.
        # V1.4 inserts FHD 60p just above original FHD 29.97p, plus
        # UHD 60p immediately above the four V1.3 UHD rates.
        if fhd60:
            moves = 1
        elif uhd == '60' or (return_fhd and sixty):
            moves = 6
        else:
            moves = 4-list(UHD).index(uhd or '29.97')+int(sixty)
        keys = 'o....r..' + 'u'*moves + '..o........'
        if return_fhd:
            keys += 'r..'+'d'*moves+'..o........'
        elif (limit, seconds, policy) != (160 if sixty else 80, 2, 'ex'):
            keys += 'd'*16+'..'
            choices = (LIMITS.index(limit) - (2 if sixty else 0), SECONDS.index(seconds), int(policy == 'dc'))
            for row, choice in enumerate(choices):
                if not any(choices[row:]):
                    break
                if row:
                    keys += 'd..'
                if choice:
                    # Give each popup two additional LCD/menu steps before OK.
                    # Delaying the shutter has no effect on a missed confirmation.
                    keys += 'r.'+('u' if choice < 0 else 'd')*abs(choice)+('..' if settle else '')+'o.......'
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
    if last_take:
        # The default 2-second selection leaves the cursor on Movie Mode.
        # After returning to the menu read the status on page 3.
        keys = 'd'*18+'...'
        actions.extend(run.buttons(keys, stop+4300, 1250))
        stop += len(keys)*1250+4500
    return actions, end+50, stop+4300


def rejected_card(card, out, count, *, optional=False):
    """Keep stopped MOVs separate from successful takes before the sparse image is discarded."""
    result = dict(saved=[])
    try:
        with card.open('rb') as src:
            for name, data in movie_card.movies_from_card(src, count, True, optional=optional):
                # The FAT reader already restricts the basename to eight alphanumerics.
                path = out/('stopped-'+Path(name).name)
                with path.open('xb') as dst:
                    dst.write(data)
                result['saved'].append(dict(sha256=pack.sha(data), bytes=len(data)))
                del data
    except (OSError, ValueError) as err:
        result['error'] = str(err)
    return result


def capture_windows(events, submitted, reads, frames, takes):
    """Partition the queue at native open and close, never at an assumed offset.

    After the muxer's limit an already captured frame can still reach the
    encoder, with another RESZ in progress. The last two are accounted for
    separately. The MOV itself must have exactly the requested length.
    """
    starts = [e['tick'] for e in events if e['pc'] == 0x2341040]
    stops = [e['tick'] for e in events if e['pc'] == 0x233e0a4]
    need(len(starts) == len(stops) == takes, 'Missing recording boundaries')
    windows = []
    i = j = 0
    for k, (start, stop) in enumerate(zip(starts, stops)):
        need(start < stop and (not k or stops[k-1] < start), 'Overlapping takes')
        si, ri = i, j
        while i < len(submitted) and start < submitted[i]['tick'] < stop:
            i += 1
        while j < len(reads) and start < reads[j][0] < stop:
            j += 1
        ns, nr = i-si, j-ri
        need(ns >= frames, f'Take {k+1} closed early: {ns} submissions, {nr} resizes, '
                           f'{frames} frames requested. Check the saved MOV for the muxed length.')
        need(ns <= nr <= frames+2 and ns-frames <= 1 and nr-ns <= 1,
             f'Invalid number of trailing jobs, {ns} submissions and {nr} resizes for {frames} frames')
        windows.append(dict(first_resize=ri, first_submit=si, resize_jobs=nr, submitted=ns,
                            recorded=frames, pending_resize=nr-ns, draining=ns-frames))
    need(i == len(submitted) and j == len(reads), 'Jobs outside a recording')
    return windows


def drift_clock(trace, submits):
    """Negative control. Prove 60000/1001 source transfers until E0.

    The nominal 1 ms tolerance expires at 60 intervals of accumulated
    drift. Interrupt latency can change which side of the boundary fires.
    """
    n = len(submits)
    reads = trace['read60']
    need(60 <= n <= 62 and n <= len(reads) <= n+1, 'Unexpected 59.94 rejection point')
    first = reads[0][0]
    captures = [row for row in trace['drift60'] if first-900900 < row[1] <= submits[-1]]
    count = len(captures)
    need(count in (61, 62) and 0 <= count-n <= 1 and not trace.get('capture60'),
         'Missing or mixed 59.94 inputs')
    irq = sorted(e['tick'] for e in trace['watch_pcs'] if e['pc'] == 0x11bd2a0 and
                 captures[0][1] <= e['tick'] <= submits[-1])
    need(len(irq) == count and submits[-2] < irq[-1], 'Missing IRQ or late timing rejection')
    for i, (number, tick, address) in enumerate(captures):
        need(number == captures[0][0]+i and tick == captures[0][1]+i*900900 and
             address == 0x705a3000+(i%4)*0x1600000 and 0 <= irq[i]-tick < 54000,
             f'Unexpected fractional source at picture {i+1}')
    for i, ((when, source, dest), sent) in enumerate(zip(reads, submits)):
        _, tick, address = captures[i]
        need(tick <= when <= sent and when < tick+4*900900 and address == source and
             dest == source+0x5800000, f'Unexpected fractional DMA read at picture {i+1}')
    phase = [t-irq[0]-i*900000 for i, t in enumerate(irq)]
    need(max(map(abs, phase[:-1])) <= 54000 < phase[-1], 'No first 1 ms crossing at rejection')
    return dict(source_period_ticks=900900, measured_transfers=count, irq_drift_ticks=phase[-1],
                drift_ticks=captures[-1][1]-captures[0][1]-(count-1)*900000)



def check_standby(rows, events, period=900000):
    """Accept original packed FHD only between a native close and the next open.

    When 2.12 writes FHD geometry it may still advance the cached UHD
    descriptors. These are *standby* transfers. The programmed destination
    must be latched by the next DMA. They cannot appear as recorded inputs.
    """
    if not rows:
        return {}
    boundary = [(e['tick'], e['pc']) for e in sorted(events, key=lambda e: e['tick'])
                if e['pc'] in (0x2341040, 0x233e0a4)]
    need(boundary and [pc for _, pc in boundary] == [0x2341040, 0x233e0a4]*(len(boundary)//2),
         'Unpaired recording and standby windows')
    stock = {0x705a3000+i*0x72c000 for i in range(16)}
    old = {0x705a3000+i*0x1600000 for i in range(4)}
    allowed = stock | old
    previous_id = previous_tick = previous_close = previous_target = -1
    for seq, tick, dest, programmed in rows:
        preceding = [t for t, _ in boundary if t < tick]
        need(preceding and len(preceding) % 2 == 0 and
             all(t != tick for t, _ in boundary), 'FHD transfer inside an active UHD recording')
        close = preceding[-1]
        need(seq > previous_id and tick > previous_tick and programmed in allowed and dest in allowed,
             'Invalid FHD standby DMA sequence')
        if close == previous_close:
            need(seq == previous_id+1 and tick == previous_tick+period and dest == previous_target,
                 'Lost a standby transfer or latched another buffer')
        previous_id, previous_tick, previous_close, previous_target = seq, tick, close, programmed
    return dict(standby_frames=len(rows), first_standby_tick=rows[0][1],
                last_standby_tick=rows[-1][1], after_close=previous_close == boundary[-1][0])


def capture_clock(trace, submits, first, last, offset=0, *, trailing=0):
    """Follow decoded in-picture numbers back to the capture and resize DMA.

    MOVDC may run on for one or two ticks after STOP. Match the exact window
    in the file, not the number of refreshes or the muxer's declared rate.
    """
    period = 900000
    count = last - first + 1
    need(count == len(submits) and count >= 2, 'Wrong number of capture IDs')
    inputs = [row for row in trace['capture60'] if first <= row[0] <= last]
    reads = trace['read60'][offset:offset+count]
    need(len(inputs) == len(reads) == count, 'Incomplete DMA clock proof')
    for i, ((number, tick, addr), (when, source, dest), submitted) in enumerate(zip(inputs, reads, submits)):
        need(number == first+i and tick == inputs[0][1]+i*period,
             f'Wrong source clock or capture ID at picture {i+1}')
        need(addr == source == 0x705a3000 + (i % 4)*0x1600000 and dest == source+0x5800000,
             f'Unexpected DMA ring addresses at picture {i+1}')
        need(tick <= when <= submitted and when < tick + 4*period,
             f'Late or overwritten DMA picture {i+1}')
    need(all(b[0] > a[0] for a, b in zip(reads, reads[1:])), 'DMA reads out of order')
    # The completion ISR runs before RESZ, independently of queueing at the
    # software encoder. Watch the original instruction site, not an isolated
    # host-side fps label. Reject any missing, doubled, or shifted interrupt.
    irq = sorted(e['tick'] for e in trace['watch_pcs'] if e['pc'] == 0x11bd2a0
                 and inputs[0][1] <= e['tick'] < inputs[-1][1] + period)
    need(len(irq) == count, 'Missing or duplicate MOVDC0 interrupt')
    latency = [t - row[1] for t, row in zip(irq, inputs)]
    need(min(latency) >= 0 and max(latency) <= 54000 and
         all(t <= read[0] for t, read in zip(irq, reads)), 'MOVDC0 IRQ outside its frame')
    # While closing a busy queue, RESZ can start the next job even though
    # no corresponding picture reaches the muxer. Prove that it is a tail
    # job, never an omission inside the accepted capture window.
    need(0 <= trailing <= 2 and len(trace['read60']) >= offset+count+trailing,
         'Unexpected pending resize')
    previous = reads[-1][0]
    for j in range(1, trailing+1):
        extra = [r for r in trace['capture60'] if r[0] == last+j]
        tick = inputs[-1][1] + j*period
        when, source, dest = trace['read60'][offset+count+j-1]
        need(len(extra) == 1 and extra[0][1] == tick and
             extra[0][2] == source == 0x705a3000 + (count+j-1)%4*0x1600000
             and dest == source+0x5800000 and tick <= when < tick+4*period and when > previous,
             'Pending resize overlaps recorded pictures')
        previous = when
    span = inputs[-1][1] - inputs[0][1]
    return dict(source_hz=54000000, source_period_ticks=period, unique_sources=count,
                movdc_interrupts=len(irq), max_irq_delay_ticks=max(latency),
                first_capture_tick=inputs[0][1], last_capture_tick=inputs[-1][1],
                capture_seconds=(span + period) / 54000000, source_fps=54000000*(count-1)/span,
                max_read_delay_ms=round(max(r[0]-g[1] for g, r in zip(inputs, reads))/54000, 3))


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
            sequence = [56, 56, 65, 62, 59, 56, 56] if opts.sixty else [56, 65, 62, 59, 56]
            need(saved == sequence + sequence[::-1],
                 f'Expected UHD selection followed by FHD confirmation, observed {saved}')
        previous = vpu.get('previous_movie', {})
        expected = count // (1 + int(opts.pair))
        need(vpu.get('encoded') == vpu.get('frames_seen') == expected and
             previous.get('encoded', 0) == previous.get('frames_seen', 0) ==
             (expected if opts.pair else 0),
             f"Wrong FHD baseline frame count: {vpu.get('encoded')} encoded, "
             f"{vpu.get('frames_seen')} seen, expected {expected}")
        if opts.return_fhd:
            return dict(stock_frames=count, native_timing=saved, returned_to_fhd=True), []
        return dict(stock_frames=count), []
    warm = opts.same_session
    need(not trace.get('arm_writes') and (warm or not vpu.get('received')) and not vpu.get('encoded'),
         'Unexpected runtime patch, accelerator command or emulator codec')
    if opts.rate:
        index = list(UHD).index(opts.rate)
        watched = sorted(trace['watch_pcs'], key=lambda e: e['tick'])
        timing = [e['arguments'][1] for e in watched if e['pc'] == 0x88c098 and e['arguments'][0] == 0x407]
        rows = [e['arguments'][3] for e in watched if e['pc'] == 0x2341040]
        previews = [56]*(1+int(opts.sixty))+[65, 62, 59, 56]
        expected = ([56, 56] if opts.fhd else previews+[56] if opts.rate == '60'
                    else previews[:len(previews)-index])
        need(timing == expected and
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
        if opts.rate:
            need(before.get(0x7f6, 2 if opts.sixty else 0) == LIMITS.index(opts.limit), 'Wrong UHD packet budget')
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
    if opts.reject_timing:
        valid = range(60, 64) if opts.input_rate == '59.94' else (2, 3)
        need(count == 0 and len(lines) in valid, 'Wrong number of resizes before the timing rejection')
        count = len(lines)
    if opts.rate and negative:
        # The producer can have one more frame in flight on overflow.
        need(len(lines) in (1, 2), 'Unexpected UHD overflow queue')
        count = len(lines)
    integer = opts.rate == '60' and not negative and not opts.reject_timing
    jobs = len(lines) if integer else count
    need(len(lines) == jobs and all(x.startswith('GFX SOURCE422 ') for x in lines),
         'Unexpected transport receipts or missing inputs')
    need([int(x.split()[2]) for x in lines] == list(range(jobs)), 'Non-contiguous RESZ inputs')
    hashes = [x.split()[-1] for x in lines]
    scaler = devices['xp4-still-resz']
    # In a same-boot PLAY run the scaler has also read the decoder surfaces
    # by the time registers are captured. SOURCE422 counts only record jobs.
    need(scaler['jobs'] == jobs or (warm and scaler['jobs'] > jobs), 'Incorrect number of resizes')

    def register(device, offset):
        data = device.get('regs', device.get('words'))
        return data[offset//4] if isinstance(data, list) else data[str(offset)]

    geometry = [register(devices['xp4-movdc0'], off) for off in (0x18, 0xd0)]
    geometry += [register(scaler, off) for off in (8, 0x14, 0x18, 0xe4)]
    expected = ([0x0437077f, 6144, 0x111, 0x0437077f, 0x0437077f, 6144] if opts.fhd else
                [0x05d50a7f, 7168, 0x111, 0x05d50a5f, 0x05d50a61, 7168])
    if opts.uhd:
        expected = [0x086f0eff, 10240, 0x111, 0x086f0eff, 0x086f0eff, 10240]
    standby = check_standby(trace.get('standby60', ()), trace['watch_pcs'],
                            900900 if opts.input_rate == '59.94' else 900000)
    if standby:
        need(opts.uhd == '60', 'Unexpected standby transition outside UHD 60p')
        if standby['after_close']:
            # Geometry is sampled after STOP. CAPTURE60 excludes the newly
            # restored 1920x1080 ring. All MOV frames still need a full-size
            # DMA proof, RESZ read, IRQ and matching 10-bit decode.
            expected[:2] = [0x0437077f, 6144]
    if warm:
        need(geometry[:2] == expected[:2], 'Wrong MOVDC geometry')
    else:
        need(geometry == expected, 'Wrong DMA or resize geometry')
    events = sorted(trace['watch_pcs'], key=lambda row: row['tick'])
    select = lambda pc: [x for x in events if x['pc'] == pc]
    submitted, completed = select(0x2341254), select(0x2341258)
    if opts.reject_timing:
        n = len(submitted)
        need(n >= 2 and [x['arguments'][0] for x in completed] == [0]*(n-1)+[0xffffffff]
             and [x['arguments'][1] for x in select(0x233e0a4)] == [1],
             'Expected one timing rejection and one aborted close')
        delta = submitted[-1]['tick'] - submitted[0]['tick']
        extra = {}
        if opts.input_rate == '59.94':
            extra = drift_clock(trace, [x['tick'] for x in submitted])
        else:
            period = 1801800 if opts.input_rate == '29.97' else 2160000
            need(n == 2 and abs(delta-period) <= 54000, 'Unexpected slow input cadence')
        return dict(submitted=n, rejected=1, aborted=1, recovered=0, resize_jobs=count,
                    runtime_patches=0, vpu_commands=0, native_timing=timing, rate_rows=rows,
                    timing_control=opts.reject_timing, input_fps=opts.input_rate,
                    submission_ticks=delta, cpu_budget=4, **extra), []
    if negative and opts.rate:
        return dict(submitted=1, rejected=1, aborted=1, recovered=0, resize_jobs=count,
                    runtime_patches=0, vpu_commands=0, native_timing=timing), []
    if negative:
        return dict(submitted=count, rejected=1, aborted=1, recovered=count-1, resize_jobs=count,
                    runtime_patches=0, vpu_commands=0), hashes[1:]
    if integer:
        takes = 1+int(opts.pair)
        windows = capture_windows(events, submitted, trace['read60'], count//takes, takes)
        count = sum(w['submitted'] for w in windows)
    need(len(submitted) == len(completed) == count and not select(0x233df78),
         'Movie callback stalled or failed')
    need(all(x['arguments'][0] == 0 for x in completed), 'Packet rejected')
    need(len(select(0x233e0a4)) == 1+int(opts.pair) and
         all(x['arguments'][1] == 0 for x in select(0x233e0a4)), 'Teardown mismatch')
    settings = {x['arguments'][0]: x['arguments'][1] for x in select(0x88c098)}
    actual = [settings.get(k, 2 if opts.sixty and k == 0x7f6 else 0) for k in range(0x7f5, 0x7f9)]
    expected = ([0, LIMITS.index(opts.limit), SECONDS.index(opts.seconds), int(opts.policy == 'dc')] if opts.rate else
                [1, LIMITS.index(opts.limit), SECONDS.index(opts.seconds), POLICIES.index(opts.policy)])
    need(actual == expected,
         'Button sequence did not select the requested menu values')
    times = [(b['tick'] - a['tick']) / 54000 for a, b in zip(submitted, completed)]
    need(min(times) > 0, 'Overlapping submission clocks')
    signal = dict(submitted=len(times), min_ms=round(min(times), 3), max_ms=round(max(times), 3),
                  resize_jobs=jobs, runtime_patches=0, menu=actual)
    if opts.rate:
        signal.update(native_timing=timing, rate_rows=rows, input_fps=opts.rate)
    if opts.rate == '60':
        reads = trace.get('read60', ())
        need(len(reads) == jobs, 'Extra or missing resize reads')
        for window in windows:
            i, j = window['first_submit'], window['first_resize']
            for k in range(window['submitted']):
                event, row = submitted[i+k], reads[j+k]
                addr = int.from_bytes(bytes(event['argument_bus_memory'][0][8:12]), 'little')
                need(row[0] <= event['tick'] and row[2] == addr, 'Encoder consumed a different resized picture')
        signal['windows'] = windows
        signal.update(standby)
        signal.update(cpu_budget=8 if opts.fast_diagnostic else 4,
                      doubled_cpu_budget=opts.fast_diagnostic)
    if warm:
        finish = select(0x233e0a4)[-1]['tick']
        # Read back and validate the file before reporting a PLAY failure.
        signal['playback_after_close'] = bool(vpu.get('decoded') and trace.get('display')
                                              and int(trace['display'][0][0]) > finish)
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
    if opts.rate:
        need(Fraction(report['fps']) == UHD[opts.rate], 'MOV and selected clock differ')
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
            if opts.rate:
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
    exe, receipt = run.check_build(build, 'sixty' if opts.sixty else 'uhd' if opts.rate or opts.return_fhd else 'sound' if opts.sound else 'playback' if modern else 'armgrain')
    pkg = pack.Package.load(zipfile)
    need(zipfile.is_file(), 'Use the actual ZIP')
    digest = pack.sha(zipfile.read_bytes())
    initial = 'ex' if opts.recover_overflow else opts.policy
    actions, at, length = schedule(opts.limit, opts.seconds, initial, opts.stock,
                                   opts.pair, opts.manual, opts.shutter_delay_ms,
                                   uhd=opts.uhd, return_fhd=opts.return_fhd, settle=opts.settle_options,
                                   sixty=opts.sixty, fhd60=opts.sixty and opts.fhd, last_take=opts.last_take)
    fps = round(UHD[opts.rate]) if opts.rate else 30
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
        # Waiting for the card before pressing PLAY is distinct from
        # waiting on the thumbnail after entering playback.
        opening += opts.write_settle_ms
        more, start, length = playback.buttons(2 if opts.manual else opts.seconds, False, False, play=opening,
                                               lead_ms=opts.same_session_delay_ms)
        actions.extend(more)
    if opts.reject_overflow or opts.recover_overflow or opts.reject_timing:
        # E2 or E0 after a partial file leaves a prompt. On an early E0 the first OK
        # already opened the movie menu. A second OK there would reopen
        # the timing list and the down keys would change the movie mode.
        if not opts.reject_timing or opts.reject_timing == '59.94':
            actions.extend(run.buttons('o....', length-2000, 1250))
            length += 6500
        if opts.reject_timing or (opts.sixty and opts.reject_overflow):
            keys = 'd'*18 + '...'
            actions.extend(run.buttons(keys, length, 1250))
            length += len(keys)*1250 + 4500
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
    if opts.fast_diagnostic:
        env['GFX50S2_FAST_DIAG'] = '8'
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
            if opts.rate == '60':
                cli[-1] += ',0x11bd2a0'
            env.update(GFX50S2_FRAME_ID='1', GFX50S2_MOVIE_AT_MS=str(at), GFX50S2_ARM422='1')
            if opts.uhd or (opts.fhd and opts.input_rate in ('60', '59.94')):
                env.update(GFX50S2_UHD_RATE=opts.input_rate)
            if opts.uhd:
                env.update(GFX50S2_MOVIE_SIZE='3840x2160')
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
            if opts.rate or opts.return_fhd:
                events = sorted(trace.get('watch_pcs', ()), key=lambda item: item['tick'])
                controls = [e['arguments'][:2] for e in events if e['pc'] == 0x88c098 and
                            e['arguments'][0] in (0x407, 0x7f6, 0x7f7, 0x7f8)]
                failure = dict(hardware_verified=False, passed=False, error=str(error),
                               stage='record_events', emulator=receipt, zip_sha256=digest,
                               controls=controls, recording_rows=sum(e['pc'] == 0x2341040 for e in events),
                               settled=opts.settle_options, shutter_delay_ms=opts.shutter_delay_ms)
                if opts.sixty:
                    failure.update(requested_frames_per_take=expected, requested_takes=takes,
                                   submitted=sum(e['pc'] == 0x2341254 for e in events),
                                   resizes=len(trace.get('arm_lines', ())),
                                   close_status=[e['arguments'][1] for e in events if e['pc'] == 0x233e0a4],
                                   rejected_card=rejected_card(card, out, max(1, takes)))
                (out/'failure.json').write_text(json.dumps(failure, indent=2, sort_keys=True)+'\n')
            raise
        if opts.rate:
            signals['option_settle_ms'] = 2500 if opts.settle_options else 0
            if opts.last_take:
                signals['last_take_screen_sha256'] = pack.sha((out/'screen.png').read_bytes())
        refs = trace.get('centers', [])
        pins = json.loads((ROOT/'mac-emulator/pin.json').read_bytes())
        if not opts.stock and receipt['patch'] in (pins['playback_patch_sha256'], pins['sound_patch_sha256'],
                                                      pins['uhd_patch_sha256'], pins['sixty_patch_sha256']):
            need(len(refs) == signals['resize_jobs'], 'Missing input center proofs')
            if opts.recover_overflow:
                refs = refs[1:]
        results, entries = [], []
        if opts.reject_timing == '59.94':
            stopped = rejected_card(card, out, 1, optional=True)
            need('error' not in stopped, 'Could not read the card after E0')
            if stopped['saved']:
                path = next(out.glob('stopped-*.MOV'))
                partial = inspect.inspect(path, set(), opts.limit, motion=True)
                partial['source'] = 'known_simulator'
                need(partial['sha256'] == stopped['saved'][0]['sha256'] and
                     partial['frames'] == signals['submitted']-1 and partial['frames'] < expected and
                     not inspect.sixty_duration(partial, opts.seconds)['complete'],
                     'Unexpected MOV after timing rejection')
                signals['stopped_movie'] = partial
            signals['last_take_screen_sha256'] = pack.sha((out/'screen.png').read_bytes())
        with card.open('rb') as src:
            clips = () if opts.reject_timing == '59.94' else movie_card.movies_from_card(src, takes, True)
            for take, (name, data) in enumerate(clips):
                path = out / Path(name).name
                with path.open('xb') as target:
                    target.write(data)
                del data
                modes = []
                report = inspect.inspect(path, set(), opts.limit, modes=modes)
                report['source'] = 'known_simulator'
                if opts.rate == '60' and report['frames'] != expected:
                    failure = dict(hardware_verified=False, passed=False, stage='muxed_length',
                                   requested_frames_per_take=expected, take=take+1, movie=report,
                                   signal=signals, emulator=receipt, zip_sha256=digest)
                    (out/'failure.json').write_text(json.dumps(failure, indent=2, sort_keys=True)+'\n')
                need(report['frames'] == expected,
                     f'Wrong MOV length: {report["frames"]} frames, expected {expected}')
                if not opts.stock:
                    # The aborted request consumed one camera timecode tick
                    # and a file number, but did not leave a MOV in DCIM.
                    if opts.recover_overflow:
                        need(path.name == 'DSCF0002.MOV' and report['slices'] == {'DC160': 60},
                             'Expected the second file to contain the AUTO preview')
                    first_label = take*expected + int(opts.recover_overflow)
                    need(report['first_timecode'] == first_label,
                         f'Expected starting timecode {first_label}, got {report["first_timecode"]}')
                first = take*expected
                if opts.rate == '60':
                    window = signals['windows'][take]
                    first = window['first_resize']
                span = slice(first, first+expected)
                decode(path, report, hashes[span], opts, refs[span], modes)
                if opts.rate == '60':
                    submits = sorted(e['tick'] for e in trace['watch_pcs'] if e['pc'] == 0x2341254)
                    start_job = window['first_submit']
                    report['capture'] = capture_clock(
                        trace, submits[start_job:start_job+expected], report['first_dma_id'],
                        report['last_dma_id'], first, trailing=window['resize_jobs']-expected)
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
                    try:
                        need(opts.stock or signals['playback_after_close'], 'No playback after recording ended')
                        report['same_session'] = playback.check(trace, units, start, Fraction(report['fps']),
                                                               adjacent=neighbor)
                    except ValueError as err:
                        details = playback.failure_details(trace, units, start, out/'screen.png')
                        details.update(extra_play_delay_ms=opts.same_session_delay_ms,
                                       write_settle_ms=opts.write_settle_ms)
                        failure = dict(hardware_verified=False, passed=False, error=str(err),
                                       stage='same_session', signal=signals, observed=details,
                                       emulator=receipt, zip_sha256=digest, movie=report)
                        (out/'failure.json').write_text(json.dumps(failure, indent=2, sort_keys=True)+'\n')
                        raise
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
                        exe, d, out, entries, index, opts.sound, lead_ms=opts.play_delay_ms,
                        budget=opts.reboot_budget)
                except ValueError as err:
                    failure = dict(hardware_verified=False, passed=False, error=str(err),
                                   stage='raw_card_replay', signal=signals, emulator=receipt,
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
        if opts.same_session:
            evidence['same_session_delay_ms'] = opts.same_session_delay_ms
            if opts.write_settle_ms:
                evidence['write_settle_ms'] = opts.write_settle_ms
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
    parser.add_argument('--limit', type=int, choices=LIMITS)
    parser.add_argument('--seconds', type=int, choices=SECONDS, default=2)
    parser.add_argument('--policy', choices=POLICIES, default='auto')
    parser.add_argument('--fhd', action='store_true', help='FHD 10-bit 4:2:2 in V1.2F or V1.4 (--sixty)')
    parser.add_argument('--uhd', choices=tuple(UHD), help='Select a UHD movie rate')
    parser.add_argument('--last-take', action='store_true',
                        help='Inspect the native 3/3 result row after an isolated 160M 2s 60P take or pair')
    parser.add_argument('--sixty', action='store_true', help='V1.4 4K 60p or --fhd for 1080/60p, default 160 Mbps')
    parser.add_argument('--fast-diagnostic', action='store_true',
                        help='Double the simulated CPU quota for a separate 60p comparison')
    parser.add_argument('--write-settle-ms', type=int, default=0,
                        help='Extra waiting time before opening PLAY after STOP (0..10000 ms)')
    parser.add_argument('--same-session-delay-ms', type=int, default=0,
                        help='Extra time at the cover before same-session PLAY (0..3000 ms)')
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
    parser.add_argument('--reboot-budget', type=int, choices=(1, 4), default=1,
                        help='Cold PLAY only. 1 is stock, 4 is a separate CPU diagnostic')
    parser.add_argument('--play-delay-ms', type=int, default=0,
                        help='Extra time at the cover before cold PLAY (0..3000 ms)')
    parser.add_argument('--manual', action='store_true', help='Press stop after 2 s with a longer limit')
    overflow = parser.add_mutually_exclusive_group()
    overflow.add_argument('--reject-timing', choices=('59.94', '29.97', '25'),
                          help='Select 60P in the camera and supply a slower input clock (25 for UHD only)')
    overflow.add_argument('--reject-overflow', action='store_true',
                        help='Reject a full-width noise chart in UHD/60p, or 240px grain in V1.2. Expect no MOV.')
    overflow.add_argument('--recover-overflow', action='store_true',
                          help='Reject EX, use the menu to select AUTO and record in the same boot')
    opts = parser.parse_args()
    need(sum(map(bool, (opts.uhd, opts.fhd, opts.return_fhd))) <= 1, 'Choose one movie mode')
    if opts.uhd == '60':
        opts.sixty = True
    if opts.sixty:
        need(opts.policy != 'dc', 'V1.4 uses full pictures only')
        if not (opts.uhd or opts.fhd or opts.stock or opts.return_fhd):
            opts.uhd = '60'
    opts.rate = '60' if opts.sixty and opts.fhd else opts.uhd
    opts.input_rate = opts.reject_timing or opts.rate
    need(not opts.fast_diagnostic or (opts.uhd == '60' and opts.input_rate == '60'), 'Diagnostic CPU budget requires UHD 60p')
    need(0 <= opts.write_settle_ms <= 10000 and (not opts.write_settle_ms or opts.same_session),
         'Use 0..10000 ms of extra settling before same-session PLAY')
    need(0 <= opts.same_session_delay_ms <= 3000 and (not opts.same_session_delay_ms or opts.same_session),
         'Use 0..3000 ms with same-session PLAY')
    default_limit = 160 if opts.sixty and opts.rate else 80
    if opts.limit is None:
        opts.limit = default_limit
    need(not opts.settle_options or (opts.rate and
         (opts.limit != default_limit or opts.seconds != 2 or opts.policy == 'dc')),
         'Use --settle-options with UHD page-three settings')
    need(opts.reboot or opts.reboot_budget == 1, 'Use --reboot-budget with --reboot')
    need(0 <= opts.play_delay_ms <= 3000 and (not opts.play_delay_ms or opts.reboot),
         'Use 0..3000 ms of extra PLAY delay with --reboot')
    need(not opts.reboot or not (opts.reject_overflow or opts.recover_overflow),
         'Use ordinary completed takes for raw card replay')
    need(not opts.sound or opts.same_session, 'Use --sound with --same-session')
    need(not opts.same_session or not opts.pair or opts.reboot,
         'Use --reboot to check both titles after same-session playback of the latest')
    need(not opts.same_session or not ((opts.manual and not opts.rate) or
                                       opts.reject_overflow or opts.recover_overflow),
         'Use completed automatic, UHD manual or OFF takes for same-session playback')
    if opts.return_fhd:
        opts.stock = True
    if opts.rate:
        need(not opts.stock and not opts.recover_overflow,
             'UHD selects full frame or an explicit diagnostic')
        if opts.policy != 'dc':
            opts.policy = 'ex'
    need(opts.grain < 1920 or opts.grain == (3840 if opts.uhd else 1920 if opts.fhd else 2656),
         'Wrong full texture width')
    if opts.last_take:
        need(opts.rate == '60' and opts.seconds == 2 and opts.limit == 160 and
             not (opts.reject_timing or opts.reject_overflow or opts.manual or opts.same_session),
             'Inspect status after an isolated 160 Mbps, 2 s 60p recording')
    if opts.reject_timing:
        need(opts.rate == '60' and not (opts.reboot or opts.same_session or opts.grain or
             opts.manual or opts.pair) and opts.limit == 160 and opts.seconds == 2,
             'Timing control requires one isolated 60p, 2 s, 160 Mbps take')
        need(opts.reject_timing != '25' or opts.uhd, 'The 25 Hz input fixture requires UHD')
    if opts.rate and opts.reject_overflow:
        width = 1920 if opts.fhd else 3840
        need(opts.policy == 'ex' and not opts.manual and not opts.pair and opts.seconds == 2
             and opts.grain in (0, width),
             'Use the full texture for the UHD overflow check')
        opts.grain = width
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
