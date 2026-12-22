"""Guest-side AVC recording for a single processed-frame experiment on GFX50S II 2.12."""
import hashlib
import json
from pathlib import Path
import re
import struct
import subprocess

from images import need

HERE = Path(__file__).resolve().parent
SIZE = '2656x1494'
WIDTH, HEIGHT, PITCH = 2656, 1494, 7168
FRAME = 0xf122  # private transport ID, no assertion about silicon format IDs
BUDGET = 4
CODE, SEQ = 0x7bc50000, 0x7bc58000
SLOT = 0xa50000
PACKET = 1 << 20
LIMIT = 416 << 20  # up to one minute at the guest target plus PCM and MOV overhead
INIT = 0x233c8cc
START = 1300  # after application initialization, before the movie tasks start
ENCODER = 'guest ARMv7, High 4:2:2 Intra, 10-bit, exact prediction and I_PCM'
TEXTURES = (48, 96, 144, 192, 240)
LEFT, TOP = 1440, 192
PLANES = ((0, WIDTH, 1), (2*WIDTH*HEIGHT, WIDTH//2, 2), (3*WIDTH*HEIGHT, WIDTH//2, 2))


def validate_texture(side, sweep, seconds):
    need(type(side) is int and side in (0, *TEXTURES) and not (side and sweep),
         'Select one ARM input, sweep or a supported 10-bit texture')
    limit = 30 if side > 96 else 60
    need(type(seconds) is int and 2 <= seconds <= limit, f'Use 2 to {limit} seconds for this ARM input')


def select(args, chroma):
    if args.arm_422:
        need(chroma == '422' and args.fps == '29.97' and args.size in (None, SIZE)
             and not (args.packed_422 or args.x264_preset or args.fine_422 or args.grain_side
                      or args.stress_hz or args.stress_sensor),
             'ARM422 requires 2656x1494, 29.97, 422 and no host or stress options')
        validate_texture(args.arm_grain, args.arm_sweep, 5 if args.seconds is None else args.seconds)
        args.size = SIZE
        args.compact_buffers = True


def arm_text(blob, symbol):
    """Accept exactly the self-contained ARM instruction section produced by Clang.

    A relocation against .text (including a call to a runtime library), external
    data, an unexpected entry offset or a different machine stops recording.
    No host linker, objcopy, executable mapping or downloaded object is used.
    """
    def span(pos, size):
        need(pos >= 0 and size >= 0 and pos + size <= len(blob), 'Short ARM object')
        return blob[pos:pos+size]

    def name(table, offset):
        end = table.find(b'\0', offset)
        need(end >= offset, 'Invalid ARM object name')
        return table[offset:end]

    head = struct.unpack('<16sHHIIIIIHHHHHH', span(0, 52))
    need(head[0][:7] == b'\x7fELF\x01\x01\x01' and head[1:4] == (1, 40, 1)
         and head[11] == 40 and 0 < head[13] < head[12] <= 128, 'Expected ARM32 ELF')
    sections = list(struct.iter_unpack('<10I', span(head[6], 40 * head[12])))

    def data(i):
        need(0 <= i < len(sections), 'Invalid ARM object section')
        return span(*sections[i][4:6])

    names = data(head[13])
    text = [i for i, s in enumerate(sections) if name(names, s[0]) == b'.text']
    need(len(text) == 1 and sections[text[0]][1:3] == (1, 6), 'Missing ARM instructions')
    idx = text[0]
    entries = []
    for i, s in enumerate(sections):
        if s[1] in (4, 9):
            need(s[7] != idx, 'ARM instructions require a linker')
        if i != idx and s[2] & 2 and s[5]:
            need(s[1] == 0x70000001, 'Unexpected ARM data section')  # .ARM.exidx
        if s[1] == 2:
            need(s[9] == 16 and s[5] % 16 == 0, 'Malformed ARM symbols')
            table = data(s[6])
            entries.extend((value, section) for off, value, _, _, _, section in
                           struct.iter_unpack('<IIIBBH', data(i)) if name(table, off) == symbol.encode())
    need(entries == [(0, idx)] and 0 < len(data(idx)) <= SEQ-CODE and len(data(idx)) % 4 == 0,
         'Invalid ARM entry point or length')
    return data(idx)


def build(directory):
    """Assemble the guest entry and compile the source-only encoder in private staging."""
    flags = ['clang', '--target=armv7-none-eabi', '-mcpu=cortex-a7', '-marm']
    cflags = ['-std=c11', '-O3', '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
              '-fno-jump-tables', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables',
              '-mfpu=neon', '-mfloat-abi=softfp', '-fno-vectorize', '-fno-slp-vectorize',
              '-munaligned-access', '-Wall', '-Wextra', '-Werror']
    parts = []
    for file, symbol, opts in (('arm422_entry.S', 'arm422_submit', []), ('arm422.c', 'arm422', cflags)):
        obj = directory / (file + '.o')
        subprocess.run([*flags, *opts, '-c', HERE / file, '-o', obj], check=True)
        parts.append(arm_text(obj.read_bytes(), symbol))
    code = b''.join(parts)
    need(len(parts[0]) % 16 == 0 and len(code) <= SEQ-CODE, 'Invalid ARM code layout')
    return code


def settings(code):
    """The private queue transport replaces a single ARM instruction triplet.

    At 0x1203d60 r2 already points to the current packed frame. The entry
    replays the displaced instructions, additionally passing the tail VA
    in the otherwise unused third plane. All writes are to emulated RAM.
    """
    need(0 < len(code) <= SEQ-CODE and len(code) % 4 == 0, 'Invalid ARM code length')
    hx = bytes.fromhex
    return [
        (INIT, hx('023800e3'), hx('023400e3'), 'Initialize both packed 10-bit movie tasks'),
        (0x233f12c, hx('020800e3'), hx('020400e3'), 'Packed output pitch conversion'),
        (0x1203c60, hx('211100e3'), hx('22110fe3'), 'Private 3001 ARM422 transport'),
        (0x1203c7c, hx('0331a0e1'), hx('003c01e3'), 'Packed 7168-byte output pitch'),
        (0x1203d60, hx('023083e01c3081e50030a0e3'), hx('00c000e3c5cb47e33cff2fe1'),
         'Call the guest ARM encoder before submitting 3001'),
        (CODE, bytes(len(code)), code, 'Freestanding ARM encoder in unused movie memory'),
        (SEQ, bytes(4), bytes(4), 'Require a fresh ARM frame counter'),
    ]


def check_writes(lines, code, at):
    """Match the guest program, hook and setup against the simulator's actual writes."""
    expected = settings(code)
    addresses = {addr for addr, _, _, _ in expected}
    seen = []
    for line in lines:
        match = re.fullmatch(r'FUJIMOD patch: (0x[0-9a-f]+) \[([0-9a-f, ]+)\] -> '
                             r'\[([0-9a-f, ]+)\] at (\d+): .*', line)
        need(match, 'Malformed ARM simulator RAM log')
        addr, before, after, ticks = match.groups()
        if int(addr, 16) in addresses:
            seen.append((int(addr, 16), bytes.fromhex(before.replace(',', '')),
                         bytes.fromhex(after.replace(',', '')), int(ticks)))
    need(seen == [(addr, before, after, 54000 * (START if addr == INIT else at))
                  for addr, before, after, _ in expected], 'ARM program or load time mismatch')


def require_complete(queue, scaled, per_take, takes):
    """Report the last completed stage before discarding an incomplete virtual card."""
    jobs = [queue['previous_movie'], queue] if queue.get('previous_movie') else [queue]
    requested = per_take * takes
    queued = sum(job.get('frames_seen', 0) for job in jobs)
    encoded = sum(job.get('encoded', 0) for job in jobs)
    stopped = sum(bool(job.get('movie_stop_tick')) for job in jobs)
    need(scaled == queued == encoded == requested and stopped == len(jobs) == takes
         and all(job.get('encoded') == job.get('frames_seen') == per_take for job in jobs),
         f'Incomplete ARM422 capture: requested={requested} RESZ={scaled} queued={queued} '
         f'encoded={encoded} STOP={stopped}/{takes}')


def receipts(lines, count):
    """Pair independent pre-RESZ hashes with the corresponding ARM access units."""
    sources, units = [], []
    for line in lines:
        fields = line.split()
        need(len(fields) >= 4 and fields[0] == 'GFX'
             and re.fullmatch('[0-9a-f]{64}', fields[-1]), 'Malformed ARM422 hash')
        if fields[1] == 'SOURCE422':
            need(len(fields) == 4 and fields[2] == str(len(sources)), 'Missing or reordered source')
            sources.append(fields[3])
        else:
            need(fields[1] == 'ARM422' and len(fields) == 8 and fields[2] == str(len(units))
                 and len(units) < len(sources), 'Missing or reordered ARM access unit')
            size, pcm, vertical, horizontal = map(int, fields[3:7])
            need(6 <= size < PACKET and min(pcm, vertical, horizontal) >= 0 and
                 pcm + vertical + horizontal == 166*94, 'Invalid ARM frame size or macroblocks')
            units.append(dict(idr_bytes=size, pcm=pcm, vertical=vertical, horizontal=horizontal,
                              idr_sha256=fields[7], source_sha256=sources[len(units)]))
    need(len(sources) == len(units) == count > 0,
         f'Incomplete ARM422 evidence: expected={count} sources={len(sources)} packets={len(units)}')
    return units


SWEEP_SLOTS = 56 * 32
_LOW = bytes(i & 3 for i in range(256))
_CYCLE = bytes([1, 2, 3] * 17)
_LEVELS = struct.pack('<96H', *(448 + x//24 for x in range(96)))


def sweep_position(seq):
    tile = seq % SWEEP_SLOTS
    return tile % 56 * 48, tile // 56 * 48


def coverage(first, count):
    """Distinct luma sites checked by the sweep and the independent fixed marker."""
    area = 96 * 32
    for seq in range(first, first + min(count, SWEEP_SLOTS)):
        x, y = sweep_position(seq)
        area += min(48, WIDTH - x) * min(48, HEIGHT - y)
        if y == 0 and 96 <= x < 192:
            area -= 48 * 32
    return area


def check_sweep(raw, seq):
    """Independently recover the two low bits from planar LE samples.

    MOVDC writes Cb Y Cr Y-packed words. The decoder returns three full-height
    planes. Use decoded frame IDs to locate the marker, including edge tiles.
    """
    area = WIDTH * HEIGHT
    planes = ((0, WIDTH), (2*area, WIDTH//2), (3*area, WIDTH//2))
    x0, y0 = sweep_position(seq)
    for y in range(y0, min(y0+48, HEIGHT)):
        if 16 <= y < 48 and 96 <= x0 < 192:
            continue
        for plane, (base, width) in enumerate(planes):
            left, side = (x0, 48) if plane == 0 else (x0//2, 24)
            n = min(side, width-left)
            start = base + 2 * (y*width + left)
            offset = (left + 2*y + plane + seq) % 3
            low = raw[start:start+2*n:2].translate(_LOW)
            need(low == _CYCLE[offset:offset+n], f'Low bits changed at frame {seq}, row {y}, plane {plane}')
    # No tolerance at the fixed marker, including its first and last lines.
    for y in range(16, 48):
        cb, cr = (766, 254) if (seq+y) % 2 else (257, 769)
        tests = (_LEVELS, struct.pack('<H', cb)*48, struct.pack('<H', cr)*48)
        for (base, width), expected in zip(planes, tests):
            start = base + 2*(y*width + (96 if width == WIDTH else 48))
            need(raw[start:start+len(expected)] == expected, f'Fixed marker changed at frame {seq}, row {y}')


def texture_row(seq, y, side):
    """Independent planar reference for the numbered 10-bit MOVDC texture."""
    state = ((seq + 1) * 2654435761 ^ (y + 1) * 2246822507) & 0xffffffff
    values = [[], [], []]
    for i in range(side):
        state ^= (state << 13) & 0xffffffff
        state ^= state >> 17
        state ^= (state << 5) & 0xffffffff
        levels = 897 if i & 1 else 877
        values[i & 1].append(64 + (state & 65535) * levels // 65536)
        values[(i & 1)*2].append(64 + (state >> 16) * levels // 65536)
    return [struct.pack(f'<{len(v)}H', *v) for v in values]


def check_texture(raw, seq, side):
    need(side in TEXTURES, 'Invalid ARM texture size')
    for y in range(side):
        for (base, stride, step), row in zip(PLANES, texture_row(seq, y, side)):
            pos = base + 2*((TOP+y)*stride + LEFT//step)
            need(raw[pos:pos+len(row)] == row, f'ARM texture changed at frame {seq}, row {y}')


def compare_frames(stream, hashes, frame_bytes, first=None, texture=0):
    """Hash the exact decoded Y, Cb and Cr bytes before any colour conversion."""
    buf = bytearray(frame_bytes)
    whole = hashlib.sha256()
    for i, expected in enumerate(hashes, 1):
        need(stream.readinto(buf) == frame_bytes, f'Missing decoded ARM frame {i}')
        need(hashlib.sha256(buf).hexdigest() == expected, f'ARM frame {i} differs from packed input')
        if texture:
            check_texture(buf, first + i - 1, texture)
        elif first is not None:
            check_sweep(buf, first + i - 1)
        whole.update(buf)
    need(not stream.read(1), 'Extra decoded ARM frames')
    return whole.hexdigest()


def check_pixels(path, units, first=None, texture=0):
    """Stream one visible frame at a time. The plus prefix forbids pixel conversion."""
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '4', '-i', path,
           '-map', '0:v:0', '-fps_mode', 'passthrough', '-c:v', 'rawvideo', '-threads', '1',
           '-pix_fmt', '+yuv422p10le', '-f', 'rawvideo', '-']
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as decoder:
        try:
            digest = compare_frames(decoder.stdout, (u['source_sha256'] for u in units),
                                    WIDTH * HEIGHT * 4, first, texture)
        except BaseException:
            decoder.kill()
            raise
        need(decoder.wait() == 0, 'ARM422 decoder failed')
    details = {}
    if texture:
        details = dict(grain_side=texture, grain_exact_samples=len(units)*texture*texture*2)
    elif first is not None:
        sites = coverage(first, len(units))
        need(len(units) < SWEEP_SLOTS or sites == WIDTH*HEIGHT, 'Incomplete precision sweep')
        details = dict(sweep_frames=len(units), sweep_checked_sites=sites,
                       sweep_full_picture=sites == WIDTH*HEIGHT)
    return dict(exact_source_frames=len(units), exact_idr_frames=len(units), **details,
                exact_samples=len(units)*WIDTH*HEIGHT*2, full_frame_sha256=digest,
                pcm_macroblocks=sum(u['pcm'] for u in units),
                vertical_macroblocks=sum(u['vertical'] for u in units),
                horizontal_macroblocks=sum(u['horizontal'] for u in units))


def read_evidence(folder, report):
    """Require both entry points and complete per-frame witnesses on a replay."""
    from movie_geometry import buffer_layout
    pin = json.loads((HERE / 'pin.json').read_bytes())
    build = report['build']
    allowed = {pin['patch_sha256']}
    sweep = report.get('arm_sweep', False)
    texture = report.get('arm_grain', 0)
    validate_texture(texture, sweep, report['requested_seconds'])
    if not texture:
        allowed.add(pin['sweep_patch_sha256'])
        if not sweep:
            allowed.add(pin['arm_patch_sha256'])
    need(type(sweep) is bool and build['commit'] == pin['commit'] and build['patch'] in allowed
         and re.fullmatch('[0-9a-f]{64}', build['executable']), 'Unknown ARM422 build')
    c = report['counters']
    g = c['geometry']
    meta = c['arm422']
    seconds = report['requested_seconds']
    takes = report.get('takes', [report])
    need((report['requested_size'], report['requested_fps'], report['encoder']) ==
         (SIZE, '29.97', ENCODER) and type(seconds) is int and 2 <= seconds <= 60
         and len(takes) in (1, 2) and report['compact_buffers'] is True
         and all(k not in report for k in ('x264_preset', 'fine_422', 'requested_grain_side'))
         and 'packed_readback' not in c,
         'Unexpected guest recording mode')
    count = seconds * 30 * len(takes)
    need(0 < meta['code_bytes'] <= SEQ-CODE and meta['code_bytes'] % 4 == 0
         and re.fullmatch('[0-9a-f]{64}', meta['code_sha256']), 'Invalid ARM code receipt')
    need(c['raw_dma_frames'] == [0, 0] and c['audio_converted'] > 0
         and c['audio_skipped'] == c['audio_silent_tail'] == 0, 'Unexpected ARM chart or audio path')
    need((g['width'], g['height'], g['dma_width'], g['dimension_bits'], g['height_bits'])
         == (WIDTH, HEIGHT, 2688, 12, 11) and g['relocated_buffers'] is False
         and g['scaler_input_width'] == g['scaler_output_width'] == 2658
         and g['scaler_output_height'] == HEIGHT and g['resz_jobs'] == count, 'ARM geometry mismatch')
    need(c['receiver_period_ticks'] == 1801800 and c['instructions_per_tick'] == [BUDGET, 1]
         and c['resz_jobs'] == meta['frames'] == count and g['resz_format'] == '0x111'
         and g['packed_stride'] == g['packed_output_stride'] == PITCH and 'y0l2_stride' not in g
         and g['buffers'] == buffer_layout(SIZE, True, arm=True), 'ARM capture path mismatch')
    for take in takes:
        queue = take['vpu']
        need(queue['frames_seen'] == queue['encoded'] == seconds * 30 and queue['stop_seen'] is True
             and queue['frame'] == dict(width=WIDTH, height=HEIGHT, format=hex(FRAME), stride=PITCH),
             'Unverified ARM422 queue')
    path = folder / 'arm422.sha256'
    need(not path.is_symlink() and path.is_file() and 0 < path.stat().st_size <= 256*count,
         'Expected bounded ARM422 evidence')
    raw = path.read_bytes()
    need(hashlib.sha256(raw).hexdigest() == meta['evidence_sha256'], 'ARM422 evidence changed')
    return receipts(raw.decode('ascii').splitlines(), count)
