"""Build a local, experimental GFX50S II 2.12 R23 Video card ZIP.

Uses the pin-checked R23 application as input. Reuses the original loader,
settings and package format. No device I/O. See docs/R23-UHD.md for --uhd or xlab/README.md for earlier versions.
"""
import argparse
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path[:0] = [str(ROOT / 'xlab'), str(ROOT / 'mac-emulator')]
import images
import pack
from pack import require, sha

R23 = ROOT / 'input/r23/GFX50SII-2.12-R23-800T-RC1.zip'
DAT = ROOT / 'input/GXUP0005.DAT'
BUILD = ROOT / 'out/movie-arm'
CODE = 0x0083a000
TEXT = 0x0086d000
POOLS = 0x0086e800
UHD_POOLS = 0x0086ec00
UI = 0x0086f000
STATE = 0x0086fc00
PREFS = STATE + 128
LAST = STATE + 192
DISPLAY = STATE + 256
ALIAS = 0x00891e00
# Every overwritten instruction is compared to the original active application.
HOOKS = {
    0x02340998: (0xe5933ac4, 'clamp'),
    0x012ddb48: (0xe7930100, 'wd'),
    0x012ddcb8: (0xe7930100, 'ht'),
    0x02341040: (0xebbe72a6, 'prepare'),
    0x0234105c: (0xebbe72fb, 'height'),
    0x0233e0a4: (0xeb000c77, 'finish'),
    0x02341254: (0xebbafc9d, 'wrap'),
    0x0233f0d4: (0xe5963610, 'begin_software'),
    0x0233cec8: (0xe51b10fc, 'get_a'),
    0x0233dbd4: (0xe51b10fc, 'get_b'),
    0x0233dce8: (0xe51b10fc, 'get_c'),
    0x0233df14: (0xe51b20fc, 'get_d'),
    0x0229d47c: (0xe30a3f38, 'get_pool1'),
    0x0229d518: (0xe30a3f38, 'get_pool2'),
    0x0229d780: (0xe30a3f38, 'get_pool3'),
    0x0229e318: (0xe30a2f38, 'get_count'),
    0x0229e35c: (0xe30acf38, 'get_lookup'),
    0x011bd528: (0xe7ca101c, 'bit_width'),
    0x02501090: (0x13a03d1e, 'in_w'),
    0x02501098: (0xe3003438, 'in_h'),
    0x023702fc: (0xe5963040, 'dma_pitch'),
    0x02505ae4: (0xe5943008, 'resz_pitch'),
    0x00892044: (0x0a000001, 'get_pref'),
    0x00892070: (0x0a000001, 'set_pref'),
}
UHD_HOOKS = {
    0x01f7f7e4: (0xeb076ad7, 'set_mode'),
    0x01f356d8: (0xeb08c17b, 'get_mode'),
    0x02183220: (0xebff8aa9, 'transaction'),
    0x01f30bc8: (0xeb08f24f, 'valid_mode'),
    0x01f38df8: (0xeb08d1c3, 'valid_mode'),
}
UHD_BADGE = '\uf305'  # 2.12 UHD 4K filmstrip, same size as the native FULL HD badge.
FHD_BADGE = '\uf1b2'
UHD_RATES = ('29.97P', '25P', '24P', '23.98P')
# Caption, main-page value and expanded value are separate native fields.
# Use the same translation order as the three R23 tables (English, SC, TC).
LAST_TITLE = ('LAST CLIP', '上次录制', '上次錄製')
LAST_COUNT = ('NONE', '未录制', '未錄製')
CENTER = ('CENTER  160×160', '仅中心  160×160', '僅中心  160×160')
# Offset, UTF-16 capacity and maximum displayed width in each 128-byte slot.
LIVE_TEXT = {LAST_TITLE: (0, 24, 512), LAST_COUNT: (48, 8, 184), CENTER: (64, 24, 456)}
ROW_LABELS = [
    (('MOVIE 2656×1494', '视频内录 2656×1494', '短片內錄 2656×1494'),
     [None, ('29.97P', '2656×1494  29.97P')]),
    (('10-bit 4:2:2 LIMIT', '10-bit 4:2:2 码率上限', '10-bit 4:2:2 位元率上限'),
     [(f'{rate}Mbps', f'{rate} Mbps  {rate // 8} MB/s') for rate in (80, 120, 160)]),
    (('AUTO STOP', '自动停止录制', '自動停止錄製'),
     [((f'{s} s', f'{s} 秒', f'{s} 秒'),
       (f'{s} s  {s * 30} FRAMES', f'{s} 秒  {s * 30} 帧', f'{s} 秒  {s * 30} 幀'))
      for s in (2, 5, 10)]),
    (('IMAGE DETAIL', '细节保留范围', '細節保留範圍'),
     [(('AUTO', '自动', '自動'), ('AUTO  FULL FIRST', '自动（全画面优先）', '自動（全畫面優先）')),
      (('FULL', '全画面', '全畫面'), ('FULL OR STOP', '全画面（超限停录）', '全畫面（超限停錄）')),
      (('CENTER', '仅中心', '僅中心'), CENTER)]),
    (LAST_TITLE, [(LAST_COUNT, LAST_COUNT)]),
]


def words(*values):
    return struct.pack('<%dI' % len(values), *values)


def branch(address, target, old, condition=None):
    delta = target - address - 8
    require(not delta % 4 and -(1 << 25) <= delta < (1 << 25), 'Invalid ARM branch')
    # Preserve NE on the conditional input width MOV. Use BL only at call sites.
    op = 0xeb if old >> 24 == 0xeb else (old >> 28) * 16 + 10
    if condition is not None:
        op = (condition << 4) | (op & 15)
    return words((op << 24) | ((delta >> 2) & 0xffffff))


def utility(name):
    candidates = [shutil.which(name), '/opt/homebrew/opt/llvm/bin/' + name,
                  '/usr/local/opt/llvm/bin/' + name, '/opt/homebrew/bin/' + name]
    for candidate in candidates:
        if candidate and os.access(candidate, os.X_OK):
            return candidate
    raise ValueError('Cannot find ' + name + '. Install Clang, LLVM and LLD.')


def compile_code(directory, menu=False, *, fhd=False, playback=False, uhd=False, sixty=False):
    """Link only freestanding ARM sources, with no host transport or C library."""
    clang = utility('clang')
    flags = ['--target=armv7-none-eabi', '-mcpu=cortex-a7', '-marm']
    cflags = ['-std=c11', '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
              '-fno-jump-tables', '-fno-unwind-tables', '-fno-asynchronous-unwind-tables',
              '-mfpu=neon', '-mfloat-abi=softfp', '-fno-vectorize', '-fno-slp-vectorize',
              '-munaligned-access', '-Wall', '-Werror']
    if sixty:
        flags.append('-DXLAB_VIDEO_SIXTY')
    if fhd:
        flags.append('-DXLAB_VIDEO_FHD')
    if uhd or sixty:
        flags.append('-DXLAB_VIDEO_UHD')
    if fhd or playback:
        flags.append('-DXLAB_VIDEO_SINGLE')
    inputs = ['menu.S', 'display.c'] if menu else ['hooks.S', 'session.c', 'packet.c', 'codec.c']
    if playback and not menu:
        inputs.append('playback.S')
    objects = []
    for name in inputs:
        obj = directory / (name + '.o')
        options = [] if name.endswith('.S') else [*cflags, '-O3' if name == 'codec.c' else '-Os']
        subprocess.run([clang, *flags, *options, '-c', HERE / name, '-o', obj], check=True)
        objects.append(obj)
    dest = directory / ('menu.elf' if menu else 'video.elf')
    raw = dest.with_suffix('.bin')
    params = ['-T', HERE / ('menu.ld' if menu else 'firmware.ld')]
    subprocess.run([utility('ld.lld'), *params, *objects, '-o', dest], check=True)
    subprocess.run([utility('llvm-objcopy'), '-O', 'binary', dest, raw], check=True)
    symbols = {}
    lines = subprocess.check_output([utility('llvm-nm'), '-n', dest], text=True)
    for line in lines.splitlines():
        pieces = line.split()
        if len(pieces) != 3:
            continue
        addr, kind, name = pieces
        require(kind in 'TtAaRr', 'Unexpected data or storage symbol ' + name)
        if kind == 'T':
            symbols[name] = int(addr, 16)
    base = UI if menu else CODE
    blob = raw.read_bytes()
    require(0 < len(blob) <= (STATE - UI if menu else 0x840000 - CODE),
            'Code exceeds R23 application space')
    require(all(base <= address < base + len(blob) for address in symbols.values()),
            'Symbol outside the linked binary')
    return blob, symbols


class Application:
    """Images checked against pin.json and the R23 application digest."""

    def __init__(self, directory):
        rows = json.loads((directory / 'plan.json').read_bytes())['images']
        self.blocks = {}
        for row in rows:
            blob = (directory / row['file']).read_bytes()
            require(sha(blob) == row['sha256'], 'Corrupt application preload')
            self.blocks[row['address']] = blob
        self.changes = []

    def read(self, address, size):
        for start, block in self.blocks.items():
            if start <= address and address + size <= start + len(block):
                return block[address-start:address-start+size]
        raise ValueError('Outside the loaded images at %#x' % address)

    def word(self, address):
        return struct.unpack('<I', self.read(address, 4))[0]

    def add(self, address, data, previous=None):
        expected = bytes(len(data)) if previous is None else words(previous)
        require(self.read(address, len(data)) == expected, 'Wrong R23 contents at %#x' % address)
        self.changes.append((address, data))


def menu_records(app, *, fhd=False, uhd=False, sixty=False):
    """Extend the two original tables. Keep the R23 text indices 0..39."""
    uhd = uhd or sixty
    buf, alias = bytearray(), bytearray(app.read(0x891000, 80))
    tables = {a: bytearray(app.read(a, 40 * 8)) for a in (0x8910d0, 0x891260, 0x8913f0)}
    names = {}

    def store(blob):
        ptr = TEXT + len(buf)
        buf.extend(blob)
        buf.extend(bytes(-len(buf) % 4))
        return ptr

    live = bytearray(3 * 128)

    def text(key, title=False):
        if key in names:
            return names[key]
        labels = key if isinstance(key, tuple) else (key,) * 3
        require(len(labels) == 3, 'Expected three translations')
        descriptors = {}
        for language, (table, label) in enumerate(zip(tables.values(), labels)):
            value = (label + '\0').encode('utf-16le')
            if key in LIVE_TEXT:
                off, capacity, width = LIVE_TEXT[key]
                require(len(value) <= capacity*2 and off + 2*capacity <= 128, 'Display slot overflow')
                i = 128*language + off
                live[i:i+len(value)] = value
                pointer = store(words(DISPLAY + i, 0x00640064, 0))
            else:
                if label not in descriptors:
                    descriptors[label] = store(words(store(value), 0x00640064, 0))
                pointer = descriptors[label]
                width = sum(48 if ord(x) > 255 else 25 for x in label)
            table.extend(words(0x10000 + width, pointer))
        alias.extend(struct.pack('<H', 0xc91 if title else 0xc92))
        names[key] = 0x2028 + len(names)
        return names[key]

    items = bytearray(app.read(0x1518b64, 0x80))
    captions = bytearray(app.read(0x1518bec, 0x300))
    # Use the movie page's own selection list. The photo overlay control
    # (0x8008f) accepts key presses here but can present an empty dialog.
    style = app.word(app.word(0x1518b68))
    require(style == 0x65, 'Unknown 2.12 movie list layout')
    rows = list(ROW_LABELS)
    if uhd:
        # Extend the first item in place. Reuse the four native FHD records,
        # their order, the terminator and the native movie setting (0x407).
        desc = words(style, 0x407, 8, 0, 0x1519074, 0x154bc84, 0x154bcac, 0x1ba)
        fhd_values = app.read(0x154bc84, 40)
        fhd_labels = app.read(0x154bcac, 192)
        require(items[:8] == words(7, 0x154bd9c) and app.read(0x154bd9c, 32) == desc
                and fhd_values == words(56, 0, 59, 0, 62, 0, 65, 0, 0x7ffffffe, 0)
                and fhd_labels == b''.join(words(0, 0xff000a88+i, 0x72d+i)+bytes(36)
                                           for i in range(4)), 'Unexpected FHD movie list')
        opts = b''.join(words(0, text(UHD_BADGE+' '+r), text(UHD_BADGE+' 2160/'+r))+bytes(36)
                        for r in (('60P',) if sixty else ()) + UHD_RATES)
        modes = words(20, 0, 23, 0, 26, 0, 29, 0)
        if sixty:
            opts += words(0, text(FHD_BADGE+' 60P'), text(FHD_BADGE+' 1080/60P')) + bytes(36)
            modes = words(14, 0) + modes + words(50, 0)
        values = store(modes + fhd_values)
        labels = store(opts + fhd_labels)
        items[4:8] = words(store(desc[:20]+words(values, labels)+desc[28:]))
        footer = app.read(0x3c8a250, 84)
        require(footer[:20] == words(0, 0x737, 0, 13, 0x1c2000b), 'Unexpected FHD footer')
        footers = bytearray()
        for sec in (2, 5, 10):
            title = tuple(f'3840×2160  10-bit 4:2:2  {key} {sec}s'
                          for key in ('TEST', '试录', '試錄'))
            footers.extend(footer[:4]+words(text(title))+footer[8:])
        # The trial can also test otherwise intractable, noisy input. Always
        # show its reduced detail in the mode picker, never the usual footer.
        diag = ('TEST   CENTER ONLY 160×160', '诊断  仅中心 160×160', '診斷  僅中心 160×160')
        extra = '1920×1080  10-bit 4:2:2  60P' if sixty else diag
        footers.extend(footer[:4]+words(text(extra))+footer[8:])
        require(DISPLAY + len(live) + len(footers) <= 0x870000, 'UHD footer overflow')
        app.add(DISPLAY + len(live), bytes(footers))
        # Do not add a second resolution toggle on page three.
        rows[1] = (('4K RATE LIMIT', '4K 码率上限', '4K 位元率上限'), rows[1][1])
        rows[2] = (('4K AUTO STOP', '4K 自动停止', '4K 自動停止'),
                   [(short, short) for short, _ in rows[2][1]])
        rows[3] = (('4K 10-bit 4:2:2',)*3, [
            rows[3][1][1],
            (('CENTER', '中心预览', '中心預覽'),
             ('CENTER 160×160', '仅中心 160×160', '僅中心 160×160')),
        ])
        if sixty:
            rows[1] = (('MOVIE RATE LIMIT', '视频码率上限', '短片位元率上限'), rows[1][1])
            rows[2] = (('MOVIE AUTO STOP', '视频自动停止', '短片自動停止'), rows[2][1])
            rows[3] = (('MOV 10-bit 4:2:2',)*3, [rows[3][1][0]])
        rows = rows[1:]
    if fhd:
        rows[0] = (('MOVIE 1920×1080', '视频内录 1920×1080', '短片內錄 1920×1080'),
                   [None, ('29.97P', '1920×1080  29.97P')])
    for i, (label, choices) in enumerate(rows, int(uhd)):
        captions.extend(words(0x359, text(label, True), 0) + bytes(36))
        opts = bytearray()
        for choice in choices:
            if choice is None:
                # Reuse the existing translated OFF choice.
                record = app.read(0x88ce98, 48)
            else:
                short, expanded = choice
                record = words(0, text(short), text(expanded)) + bytes(36)
            require(len(record) == 48, 'Invalid native option stride')
            opts.extend(record)
        values = store(b''.join(words(j, 0) for j in range(len(choices))) + words(0x7ffffffe, 0))
        desc = store(words(style, 0x7f5 + i, 8, 0, 0x1519074, values, store(opts), 0x4b0 + i))
        items.extend(words(0x2f5 + i, desc))
    require(DISPLAY + len(live) <= 0x870000, 'Display text exceeds the available space')
    app.add(DISPLAY, bytes(live))
    items.extend(words(0x7ffffffe, 0))
    app.add(0x1519088, words(store(items)), 0x1518b64)
    app.add(0x151908c, words(store(captions)), 0x1518bec)
    refs = {addr: store(t) for addr, t in tables.items()}
    for a in [0x863020, *range(0x863404, 0x86348c, 4)]:
        old = app.word(a)
        require(old in refs, 'Unexpected R23 language table')
        app.add(a, words(refs[old]), old)
    for a in (0x88c174, 0x88c190, 0x88c1bc, 0x88c1f0):
        app.add(a, words(0xe35c0009), 0xe35c0004)
    highest = 39 + len(names)
    for a in (0x892004, 0x892018, 0x89202c):
        app.add(a, words(0xe35c0000 + highest - 0x24), 0xe35c0003)
    count = 0
    for a in range(0x862300, 0x862b60, 4):
        old = app.word(a)
        if old in (0xe3530027, 0x93023027):
            app.add(a, words((old & ~255) | highest), old)
            count += 1
    require(count == 29, 'Missing language boundaries')
    for a in (0x88da20, 0x88da50, 0x88da80, 0x8627ec, 0x86284c, 0x8628ac):
        app.add(a, words(0xe301ce00), 0xe301c000)
    require(TEXT + len(buf) <= (UHD_POOLS if uhd else POOLS) and len(alias) <= 512,
            'Menu allocation overflow')
    app.add(ALIAS, bytes(alias))
    app.add(TEXT, bytes(buf))
    app.add(PREFS, words(0, 2, 0, 0, 0) if sixty else bytes(20 if uhd else 16))
    app.add(LAST, '-- 000F\0'.encode('utf-16le'))


def frame_tables(app, *, fhd=False, uhd=False):
    slots, pools = (4, UHD_POOLS) if uhd else (8, POOLS)
    base = 0x026faf38
    patched = bytearray(app.read(base, 0x210))
    for group, start, stride in ((28, 0x77863000, 0x440000), (29, 0x705a3000, 0x72c000)):
        for row in (0, 0x108):
            offset = row + group * 8
            count, pointer = struct.unpack_from('<II', patched, offset)
            require(count == 16, 'Wrong original buffer count')
            for i in range(16):
                slot = pointer + i * 48
                require(app.word(slot + 4) == start + i * stride and app.word(slot + 24) == stride,
                        'Unrecognized frame pool')
            patched[offset:offset+8] = words(slots, pools + len(patched))
        if uhd:
            start = 0x75da3000 if group == 28 else 0x705a3000
            stride, pitch, lines = 0x1600000, 10240, 2160
        elif fhd:
            # Preserve both original bases and the stock input stride.
            if group == 28:
                stride *= 2
            pitch, lines = 6144, 1088
        else:
            start, stride = (0x75823000, 0xb50000) if group == 28 else (0x705a3000, 0xa50000)
            pitch, lines = 7168, 1504
        for k in range(start, start + slots * stride, stride):
            patched.extend(words(3, k, k, 0, k, 0, stride, pitch, pitch, lines, 0, 0))
    require(pools + len(patched) <= UI, 'Descriptor overflow')
    app.add(pools, bytes(patched))


def player_tables(app, resz):
    """Register a distinct 2656x1494 size for movie parsing and reverse lookup.

    Do not change the separate OSD icon table. It has no 2.6K icon and its
    original unknown-size path leaves the badge blank. The decoder checks,
    SPS, MOV dimensions and all existing table entries remain intact.
    """
    source, dest = 0x040bcbc0, DISPLAY + 3*128
    raw = app.read(source, 8*6)
    require(sha(raw) == 'fd9af2fcdf67a5d5b83e89e2082130b920fb2f28686bb2eb6a2ff86dc2fd1beb',
            'Unexpected 2.12 player size table')
    extra = struct.pack('<HHH', 2656, 1494, 11)
    require(dest + len(raw) + len(extra) <= 0x870000, 'Player table overflow')
    app.add(dest, raw[:-6]+extra+raw[-6:])

    def pair(address, reg, ne):
        base = (0x10000000 if ne else 0xe0000000) | reg << 12

        def load(code, value):
            return base | code | ((value & 0xf000) << 4) | (value & 0xfff)

        for offset, op, shift in ((0, 0x3000000, 0), (4, 0x3400000, 16)):
            app.add(address+offset, words(load(op, dest >> shift)), load(op, source >> shift))

    pair(0x03f1815c, 2, False)
    pair(0x03f1819c, 3, False)
    pair(0x03f18c64, 3, True)
    pair(0x03f18c94, 3, False)
    # Thumbnail and full player prepare separate decoder surfaces. Keep
    # ceil(width/32)*32 except for 2656, which needs 2688 (VPU alignment).
    for address, reg in ((0x03f1f8e0, 2), (0x03f4699c, 0)):
        old = (0xe210301f | reg << 16, 0x13a03001, 0xe08332a0 | reg, 0xe1a03283)
        new = (0xe280301f | reg << 16, 0xe3c3301f, 0xe3500ea6 | reg << 16, 0x03a03ea8)
        for i, (before, after) in enumerate(zip(old, new)):
            app.add(address+4*i, words(after), before)
    site, before = 0x01293138, 0xebfd9fd9
    app.add(site, branch(site, resz, before), before)


def overlay(records, additions):
    """Apply disjoint edits to the original bytes, including partial words."""
    data = {}
    for layer in (records, additions):
        end = 0
        for addr, blob in sorted(layer):
            require(addr >= end and blob, 'Overlapping or empty record at %#x' % addr)
            end = addr + len(blob)
            data.update(zip(range(addr, end), blob))
    result, end = [], 0
    for addr in sorted(data):
        if addr != end:
            result.append((addr, bytearray()))
        result[-1][1].append(data[addr])
        end = addr + 1
    return [(a, bytes(v)) for a, v in result]


# Leave the original MOVDC dimensions, the 11-bit width field and the two
# native FHD pitch calculations alone. Only the new packed output needs space.
LARGE_FRAME_HOOKS = frozenset(('wd', 'ht', 'height', 'bit_width', 'in_w', 'in_h',
                               'dma_pitch', 'resz_pitch'))


def integer_clock(app, symbols):
    """Use the FHD 06 timebase exclusively for the new integer 60p session."""
    app.add(0x0382e250, words(0xe51ff004), 0xe52db004)
    app.add(0x0382e254, words(symbols['live_rate']), 0xe28db000)
    app.add(0x03f180f0, words(0xe51ff004), 0xe301376a)
    app.add(0x03f180f4, words(symbols['player_rate']), 0xe1500003)
    for address, old, value in (
            (0x02894ab0, 5994 << 16, 6000 << 16),
            (0x02894adc, 1001, 1000), (0x02894ae4, 48048, 48000)):
        app.add(address, words(value), old)
    for address, old, name in (
            (0x011bd2a0, 0xe30c33d0, 'capture_irq'),
            (0x02333584, 0xebbe77fb, 'enter_sixty'),
            (0x0233372c, 0xe30b2bb0, 'clock_pcm'),
            (0x02336a30, 0xe2033001, 'clock_step'),
            (0x02331854, 0xe3a0001e, 'clock_counter'),
            (0x023364d4, 0xe5820f98, 'close_label'),
            (0x02343000, 0xe5d53ce5, 'clock_nondrop'),
            (0x02343678, 0xe3a0201e, 'clock_label')):
        app.add(address, branch(address, symbols[name], old), old)


def assemble(original, app, directory, *, fhd=False, playback=False, uhd=False, sixty=False):
    require(sum((fhd, playback, uhd, sixty)) <= 1, 'Choose one geometry')
    video, symbols = compile_code(directory, fhd=fhd, playback=playback, uhd=uhd, sixty=sixty)
    menu, prefs = compile_code(directory, menu=True, uhd=uhd, sixty=sixty)
    symbols.update(prefs)
    app.add(CODE, video)
    app.add(UI, menu)
    app.add(STATE, bytes(92 if sixty else 72))
    for address, (old, name) in HOOKS.items():
        if fhd and name in LARGE_FRAME_HOOKS:
            continue
        # Only branch out of R23 for its top private preference ID and
        # above. Ordinary menu reads retain their original fast path.
        condition = 2 if name in ('get_pref', 'set_pref') else None
        app.add(address, branch(address, symbols[name], old, condition), old)
    if uhd or sixty:
        require(app.word(0x11bd52c) == 0xe7da1813, 'Unexpected MOVDC height field')
        for addr, (old, name) in UHD_HOOKS.items():
            app.add(addr, branch(addr, symbols[name], old), old)
        # The native footer is beyond direct ARM branch range.
        app.add(0x38e0148, words(0xe51ff004), 0xe14b29d4)
        app.add(0x38e014c, words(symbols['movie_info']), 0xe1923003)
    if playback:
        player_tables(app, symbols['playback_pitch'])
    if sixty:
        integer_clock(app, symbols)
    menu_records(app, fhd=fhd, uhd=uhd, sixty=sixty)
    frame_tables(app, fhd=fhd, uhd=uhd or sixty)
    records = overlay(original.records, app.changes)
    # The record pool is larger than RC1's tested size. Keep pack.py's
    # default guard in place for other builds. No loader or file size changes.
    size = len(pack.join_pool(records))
    require(size <= pack.POOL_LIMIT + 32768, 'Exceeded the experimental record budget')
    files = pack.build(original.head, original.init, original.cfg, records, allow_larger_pool=True)
    pkg = pack.Package(*(files[k] for k in pack.NAMES))
    require(pkg.cfg == original.cfg and pkg.init[:0x4788] == original.init[:0x4788]
            and pkg.init[0x478c:] == original.init[0x478c:]
            and pkg.head[:0xc0c] == original.head[:0xc0c] and pkg.head[0xc14:] == original.head[0xc14:],
            'Unexpected change outside CRC and record sizes')
    require(records == pkg.records, 'Repacked application differs')
    return files, dict(records=len(records), pool_bytes=len(pkg.pool), packed_bytes=len(pkg.packed),
                       previous_pool_bytes=len(original.pool), capacity=pack.BOOT_SIZE - pack.START,
                       code_bytes=len(video), code_sha256=sha(video), edits=len(app.changes),
                       menu_bytes=len(menu), menu_sha256=sha(menu),
                       symbols={name: hex(addr) for name, addr in symbols.items()})


def build(dat, base, tree, destination, *, fhd=False, playback=False, uhd=False, sixty=False):
    destination = pack.local_path(destination)
    require(destination.suffix.lower() == '.zip' and not destination.exists(), 'Choose a new ZIP path')
    require(not Path(base).is_symlink() and not Path(dat).is_symlink(), 'Use regular local inputs')
    dat, base, tree = map(pack.local_path, (dat, base, tree))
    raw = pack.read_regular(base, 274078)
    require(sha(raw) == images.ZIP_HASH, 'Only the exact R23 RC1 ZIP is supported')
    destination.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=destination.parent) as name:
        scratch = Path(name)
        copy = scratch / 'rc1.zip'
        copy.write_bytes(raw)
        original = pack.Package.load(copy)
        # Full DAT, catalog and original RAM validation, including menu preimages.
        images.prepare(dat, copy, tree, scratch)
        files, receipt = assemble(original, Application(scratch), scratch,
                                  fhd=fhd, playback=playback, uhd=uhd, sixty=sixty)
        data = pack.make_zip(files)
        trial = scratch / 'trial.zip'
        trial.write_bytes(data)
        reload = pack.Package.load(trial)
        require((reload.init, reload.boot, reload.cfg) == tuple(files[k] for k in pack.NAMES),
                'Failed ZIP readback')
        receipt.update(files={k: sha(v) for k, v in files.items()}, sha256=sha(data),
                       hardware_verified=False)
        with destination.open('xb') as target:
            target.write(data)
        require(destination.read_bytes() == data, 'Failed final file comparison')
    return receipt


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dat', type=Path, default=DAT)
    parser.add_argument('--base', type=Path, default=R23)
    parser.add_argument('--build', type=Path, default=BUILD)
    parser.add_argument('--out', required=True, type=Path)
    modes = parser.add_mutually_exclusive_group()
    modes.add_argument('--playback', action='store_true', help='Build the 2656x1494 V1.2 trial')
    modes.add_argument('--sixty', action='store_true', help='Build the 60.000 fps V1.4 trial')
    modes.add_argument('--uhd', action='store_true', help='Build the 3840x2160 V1.3 trial')
    modes.add_argument('--fhd', action='store_true', help='Build the separate 1920x1080 trial')
    args = parser.parse_args()
    require(not args.out.is_symlink(), 'Choose a new local path')
    print(json.dumps(build(args.dat, args.base, args.build / 'src', args.out,
                           fhd=args.fhd, playback=args.playback, uhd=args.uhd, sixty=args.sixty),
                     indent=2, sort_keys=True))


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, subprocess.CalledProcessError) as error:
        raise SystemExit(str(error))
