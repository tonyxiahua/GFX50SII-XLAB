"""Bounded processed-frame experiments in an isolated simulator session."""
import struct

from images import need
import movie_arm422 as guest


FHD = '1920x1080'
SIZES = {f'{w}x{h}': (w, h) for w, h in (
    (1920, 1080), (1920, 1152), (1920, 1440), (2048, 1080),
    (2560, 1440), (2656, 1494), (2688, 1512), (2720, 1530),
    (2880, 1536), (2880, 2160), (3264, 1728), (3840, 2160))}
INTRA_SIZES = {'4032x2268': (4032, 2268), '3840x2880': (3840, 2880),
               '4032x3024': (4032, 3024)}
SIZES.update(INTRA_SIZES)
FHD_LEVELS = {'29.97': 40, '59.94': 42, '60': 42, '120': 51, '240': 52, '250': 52}
EDGE_SIZES = {'64': '3840x2160', '144': '2560x1440'}


def level_for(size, fps, chroma='420'):
    """Use coded macroblocks, including incomplete rows at the picture edge."""
    need(size in SIZES, 'Unknown movie size')
    need(chroma in ('420', '422'), 'Unknown movie chroma')
    need(chroma == '422' or size not in INTRA_SIZES, 'This chart requires 10-bit 4:2:2')
    if fps in EDGE_SIZES:
        need(size == EDGE_SIZES[fps], f'{fps} fps requires --size {EDGE_SIZES[fps]}')
    if size == FHD:
        need(fps in FHD_LEVELS, 'Unknown movie frame rate')
        return FHD_LEVELS[fps]
    clocks = ('29.97', '60', '64', '120', '144', '240')
    need(fps in clocks or (chroma == '422' and fps == '250'), 'Unsupported clock for this chart')
    w, h = SIZES[size]
    blocks = ((w + 15) // 16) * ((h + 15) // 16)
    num, den = (30000, 1001) if fps == '29.97' else (int(fps), 1)
    limits = [(51, 36864, 983040), (52, 36864, 2073600)]
    if chroma == '422':
        limits += [(60, 139264, 4177920), (61, 139264, 8355840), (62, 139264, 16711680)]
    for level, max_fs, max_mbps in limits:
        if blocks <= max_fs and blocks * num <= max_mbps * den:
            return level
    raise ValueError(f'Exceeds H.264 Level {limits[-1][0] / 10:.1f}')


def aligned(n, multiple):
    return ((n + multiple - 1) // multiple) * multiple


def strides(w):
    # Packed 4:2:2 uses six pixels in sixteen bytes. One Y0L2 row contains
    # two scanlines and the encoder expects 256-pixel alignment.
    return max(2304, aligned(w, 192)) * 8 // 3, aligned(w, 256) * 4


# The guest exposes 16 descriptors per stage. The two original ranges are
# adjacent. In a compact experiment we can rotate through fewer distinct
# backing stores while leaving those 16 logical queue entries intact.
ORIGINAL = ((0x705a3000, 0x72c000, 6336), (0x77863000, 0x440000, 4096))
POOL_BYTES = sum(length * 16 for _, length, _ in ORIGINAL)
FULL_SLOT = (24 << 20, 20 << 20)


def buffer_layout(size, compact=False, arm=False):
    need(size in SIZES, 'Unknown chart for frame buffers')
    need(not compact or size != FHD, 'FHD already uses its original buffers')
    if arm:
        need(size == guest.SIZE and compact, 'ARM422 requires compact 2656x1494 slots')
        name, slots = 'arm422', 8
        lengths = [guest.SLOT, guest.SLOT + guest.PACKET]
        need(ORIGINAL[0][0] + slots * sum(lengths) <= guest.CODE and
             guest.SEQ + 4 <= ORIGINAL[0][0] + POOL_BYTES, 'ARM422 memory ranges overlap')
    elif size in (FHD, '2048x1080') and (compact or size == FHD):
        name, slots = 'original', 16
        lengths = [row[1] for row in ORIGINAL]
    elif compact:
        w, h = SIZES[size]
        packed, y0l2 = strides(w)
        lengths = [aligned(aligned(h, 16) * pitch, 65536) for pitch in (packed, y0l2 // 2)]
        if size in ('3840x2160', '4032x2268'):
            # Four full-size pairs still fit. Tight UHD slots lost STOP at
            # frame 2326 in the delayed 64 fps run. Keep both slot spans.
            lengths = list(FULL_SLOT)
        slots = next((n for n in (16, 8, 4) if n * sum(lengths) <= POOL_BYTES), 0)
        need(slots, 'Not enough room for four separate frame pairs')
        name = 'compact'
    else:
        spans = (32 << 20, 24 << 20) if SIZES[size][1] > 2268 else FULL_SLOT
        name, slots, lengths = 'isolated', 16, list(spans)
    return dict(layout=name, slots=slots, slot_bytes=lengths, total_bytes=slots * sum(lengths),
                original_bytes=POOL_BYTES, shared_slots=slots < 16)


def pools(layout):
    base = 0x80000000 if layout['layout'] == 'isolated' else ORIGINAL[0][0]
    for length in layout['slot_bytes']:
        yield base, length
        base += length * layout['slots']


def check_slot_pointers(size, dma, source, output, arm=False):
    layout = buffer_layout(size, compact=True, arm=arm)
    (src, a), (dst, b) = pools(layout)
    packed = range(src, src + a * layout['slots'], a)
    destinations = range(dst, dst + b * layout['slots'], b)
    need(dma in packed and source in packed and output in destinations,
         'DMA or scaler left the expected movie frame pools')


def geometry_rows(size, compact=False, arm=False):
    """Guard all instruction and descriptor edits with their 2.12 originals."""
    layout = buffer_layout(size, compact, arm=arm)
    if size == FHD:
        return []
    w, h = SIZES[size]
    need(w % 16 == h % 2 == 0, 'Unsupported chart alignment')
    dma = aligned(w, 192)
    packed, y0l2 = strides(w)
    lines = (h + 15) & ~15

    def word(n):
        return struct.pack('<I', n)

    def movw_r3(value, condition=14):
        need(0 < value <= 4095, 'Unexpected MOVW immediate')
        return word((condition << 28) | 0x03003000 | value)

    changes = [
        (0x1756a3c, word(1920), word(w), 'Active MOV width'),
        (0x1756d3c, word(1080), word(h), 'Active MOV height'),
        (0x2501090, bytes.fromhex('1e3da013'), movw_r3(aligned(w, 6), 1), 'Packed source width'),
        (0x2501098, bytes.fromhex('383400e3'), movw_r3(h), 'Processed source height'),
    ]
    if arm:
        # Only the output width needs the twelfth bit. Leave height alone.
        changes.append((0x11bd528, bytes.fromhex('1c10cae7'),
                        bytes.fromhex('1c10cbe7'), '12-bit MOVDC width'))
    elif dma > 2048 or h > 2048:
        # Explicitly model a 12th bit for this packed output only. No claim
        # about the implemented register width on a physical device.
        changes.append((0x11bd528, bytes.fromhex('1c10cae71318dae7'),
                        bytes.fromhex('1c10cbe71318dbe7'), '12-bit chart dimensions'))
    if dma > 2304:
        changes += [
            (0x23702fc, bytes.fromhex('403096e5'), movw_r3(dma), 'MOVDC source pitch'),
            (0x2505ae4, bytes.fromhex('083094e5'), movw_r3(dma), 'RESZ source pitch'),
        ]
    if layout['layout'] == 'original':
        # The two DCI 2K pitches fit without editing a single descriptor.
        need(lines * packed <= ORIGINAL[0][1] and lines * (y0l2 // 2) <= ORIGINAL[1][1],
             'Chart would overflow an original movie slot')
        return [row for row in changes if row[1] != row[2]]
    for stage, (base, length) in enumerate(pools(layout)):
        old, span, step = ORIGINAL[stage]
        stride = y0l2 // 2 if stage and not arm else packed
        need(lines * stride <= length, 'Insufficient simulated image storage')
        for slot in range(16):
            a, b = old + slot * span, base + (slot % layout['slots']) * length
            changes.append((0x26f27dc + 0x300 * stage + slot * 48,
                            struct.pack('<9I', a, a, 0, a, 0, span, step, 4096, 1088),
                            struct.pack('<9I', b, b, 0, b, 0, length, stride, stride, lines),
                            'Virtual packed slot' if not stage else
                            'Packed output with ARM packet tail' if arm else 'Virtual Y0L2 slot'))
            if not stage:
                changes.append((0x30f3ce8 + slot * 16, struct.pack('<III', a, 0, span),
                                struct.pack('<III', b, 0, length), 'Packed slot at standby'))
    return [row for row in changes if row[1] != row[2]]


def check_geometry(devices, size, compact=False, arm=False):
    """Reject a larger label if the DMA, scaler or encoder still reports FHD."""
    w, h = SIZES[size]
    packed, y0l2 = strides(w)
    def dims(width, height):
        return ((height - 1) << 16) | (width - 1)
    padded, source, output = aligned(w, 192), aligned(w, 6), aligned(h, 4)
    dma = devices['xp4-movdc0']['regs']
    scaler = devices['xp4-still-resz']
    words = scaler['words']
    vpu = devices['xp4-mali-v61']
    previous = vpu.get('previous_movie', {})
    need((dma[2], dma[6], dma[52]) == (0x101, dims(padded, h), packed), 'Wrong MOVDC chart or stride')
    if arm:
        output = h
    stride = packed if arm else y0l2
    expected = {0x0c: dims(source, h), 0x14: dims(w, h), 0x18: dims(source if arm else w, output),
                0x1c: 4096, 0x20: 4096, 0xd0: packed, 0xe4: stride}
    if arm:
        expected[8] = 0x111
    need(all(words[str(reg)] == value for reg, value in expected.items()), 'Wrong RESZ geometry')
    received = vpu['frames_seen'] + previous.get('frames_seen', 0)
    encoded = vpu['encoded'] + previous.get('encoded', 0)
    need(vpu['movie_input'] == [w, h, guest.FRAME if arm else 0x121, stride] and
         (not previous or previous['movie_input'] == vpu['movie_input']) and
         scaler['jobs'] == received == encoded > 0,
         'Scaler and encoder disagree')
    layout = buffer_layout(size, compact, arm=arm)
    if compact:
        need(dma[48] == words.get('192', 0) == words.get('212', 0) == 0,
             'Unexpected movie buffer address high bits')
        check_slot_pointers(size, dma[49], words['196'], words['216'], arm=arm)
    destination = (dict(packed_output_stride=packed, resz_format='0x111',
                        scaler_output_width=source, height_bits=11) if arm else dict(y0l2_stride=y0l2))
    return dict(width=w, height=h, packed_stride=packed, **destination,
                dma_width=padded, scaler_input_width=source, scaler_output_height=output,
                movdc_window_words=[dma[3], dma[5]], movdc_step_words=[dma[7], dma[8]],
                dimension_bits=12 if max(padded, h) > 2048 else 11,
                relocated_buffers=layout['layout'] == 'isolated', buffers=layout,
                resz_jobs=scaler['jobs'])
