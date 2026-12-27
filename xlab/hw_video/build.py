#!/usr/bin/env python3
"""Build GFX50S II 2.12 R23 Hardware Video package (V1.2F-HW24).

Requires local (untracked) inputs:
  - input/GXUP0005.DAT (Fujifilm GFX50S II 2.12 firmware)
  - input/r23/GFX50SII-2.12-R23-800T-RC1.zip (R23 RC1 base package)
  - LLVM/LLD toolchain (clang, ld.lld, llvm-objcopy, llvm-nm)
  - Local mac-emulator catalog (out/**/catalog/bodies/gfx50s2/2.12/manifest.json)
"""
import argparse
import importlib.util
import json
import pathlib
import struct
import subprocess
import sys
import tempfile

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / 'xlab'))
sys.path.insert(0, str(ROOT / 'mac-emulator'))
import images
import pack

_spec = importlib.util.spec_from_file_location('vb', str(ROOT / 'xlab/video/build.py'))
vb = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vb)

# 5-Row Orthogonal Production Menu on Video Settings Page 3/3:
#   1. 视频编码 (H.264 / H.265 10-bit)
#   2. 视频码率 (50M / 100M / 150M / 200M / 200M 全帧内 GOP=1)
#   3. 帧率格式 (原厂 24/25/30P / 50P / 59.94P)
#   4. 画幅比例 (16:9 / 4:3 满幅 1920x1440 / 3:2 中画幅 1920x1280)
#   5. 色彩曲线 (胶片模拟 / F-Log 14-bit / HLG BT.2020)
HW24_ROWS = [
    (('VIDEO CODEC', '视频编码', '視訊編碼'), [
        ('H.264',                                 ('H.264 (8-bit)',          'H.264 (原厂 8-bit)',     'H.264 (原廠 8-bit)')),
        ('H.265 10b',                             ('H.265 10-bit (Main10)',  'H.265 10-bit (高画质)',  'H.265 10-bit (高畫質)')),
    ]),
    (('BITRATE', '视频码率', '視訊碼率'), [
        ('50M',                                   ('50 Mbps (STOCK)',        '50M (原厂默认)',         '50M (原廠預設)')),
        ('100M',                                  ('100 Mbps (LONG-GOP)',    '100M (高码率)',          '100M (高碼率)')),
        ('150M',                                  ('150 Mbps (LONG-GOP)',    '150M (高码率)',          '150M (高碼率)')),
        ('200M',                                  ('200 Mbps (LONG-GOP)',    '200M (超高码率)',        '200M (超高碼率)')),
        (('200M INTRA', '200M 帧内', '200M 幀內'), ('200 Mbps ALL-INTRA',     '200M 全帧内 (GOP=1)',    '200M 全幀內 (GOP=1)')),
    ]),
    (('FRAME RATE', '帧率格式', '幀率格式'), [
        (('24-30P', '原厂帧率', '原廠幀率'),       ('STOCK (24/25/30P)',      '原厂帧率 (24/25/30P)',   '原廠幀率 (24/25/30P)')),
        ('50P',                                   ('50P (FHD / 4:3)',        '50P (支持16:9与4:3)',    '50P (支援16:9與4:3)')),
        ('59.94P',                                ('59.94P (1080p 60P)',     '59.94P (1080p 60P)',     '59.94P (1080p 60P)')),
    ]),
    (('ASPECT RATIO', '画幅比例', '畫幅比例'), [
        ('16:9',                                  ('16:9 (1920x1080)',       '16:9 标准 (1920x1080)',  '16:9 標準 (1920x1080)')),
        (('4:3 OPEN', '4:3 满幅', '4:3 滿幅'),     ('4:3 OPEN (1920x1440)',   '4:3 满幅 (1920x1440)',   '4:3 滿幅 (1920x1440)')),
        (('3:2 FULL', '3:2 中画', '3:2 中畫'),     ('3:2 FULL (1920x1280)',   '3:2 中画幅 (1920x1280)', '3:2 中畫幅 (1920x1280)')),
    ]),
    (('COLOR CURVE', '色彩曲线', '色彩曲線'), [
        (('FILM SIM', '胶片模拟', '底片模擬'),     ('FILM SIM (DEFAULT)',     '胶片模拟 (默认)',        '底片模擬 (預設)')),
        ('F-Log',                                 ('F-LOG (14-BIT ISP)',     'F-Log (14-bit硬件曲线)', 'F-Log (14-bit硬體曲線)')),
        ('HLG',                                   ('HLG (BT.2020 ISP)',      'HLG (BT.2020硬件曲线)',  'HLG (BT.2020硬體曲線)')),
    ]),
]

HOOKS = [
    # 1. Codec, Bitrate, Rate Control & Native All-Intra (GOP=1)
    (0x02335880, 0xebbe7b6d, 'hw_codec'),
    (0x0233f450, 0xe5922a9c, 'hw_br_h264'),
    (0x0233f5c0, 0xe5922a9c, 'hw_br_h265a'),
    (0x0233f5f0, 0xe5922a9c, 'hw_br_h265b'),
    (0x0233f44c, 0xe583100c, 'hw_rc_mode'),
    (0x023410d8, 0xe5d43cdd, 'hw_tbl_intra'),
    (0x0233f73c, 0xe5d43cdd, 'hw_v61_intra'),
    (0x023161d0, 0xe5d43cdd, 'hw_mn_intra'),
    # 2. VUI / MOV colr / MakerNote & Real XP4 Hardware 14-bit F-Log / HLG ISP
    (0x0233f490, 0xe5d43cda, 'hw_hlg_vui'),
    (0x02341fbc, 0xe5d63cda, 'hw_hlg_mov'),
    (0x02316524, 0xe5d43cda, 'hw_mn_curve'),
    (0x021a3b08, 0xe52db004, 'hw_isp_flog'),
    # 3. High-FPS Sensor Readout (Row 28 50P & Row 28C 59.94P + VOB Y=4 H=4 Fix)
    (0x024fa818, 0xe7d30100, 'hw_row1'),
    (0x024fa830, 0xe7d33100, 'hw_row2'),
    (0x024fe020, 0xe7d30100, 'hw_row3'),
    (0x024f3254, 0xe732f710, 'hw_vmax50'),
    (0x023718c8, 0xe3a00008, 'hw_isp_idx8'),
    (0x023718b8, 0xe3a00013, 'hw_isp_idx13'),
    (0x0235feb4, 0xe52db004, 'hw_fe00_b0'),
    (0x0235feec, 0xe52db004, 'hw_fe00_b8'),
    (0x0235ff1c, 0xe52db004, 'hw_fe00_b1'),
    (0x0235ff4c, 0xe52db004, 'hw_fe00_u4'),
    (0x02389a18, 0xe24bd020, 'hw_vob_epilogue'),
    (0x02333584, 0xebbe77fb, 'hw_enter50'),
    (0x02343000, 0xe5d53ce5, 'hw_ndf_tc'),
    # 4. Open Gate 4:3 / 3:2 Geometry & Pools
    (0x02341040, 0xebbe72a6, 'hw24_prepare'),
    (0x0234105c, 0xebbe72fb, 'hw24_height'),
    (0x0233e0a4, 0xeb000c77, 'hw24_finish'),
    (0x012ddcb8, 0xe7930100, 'ht'),
    (0x02501098, 0xe3003438, 'in_h'),
    (0x0229d47c, 0xe30a3f38, 'get_pool1'),
    (0x0229d518, 0xe30a3f38, 'get_pool2'),
    (0x0229d780, 0xe30a3f38, 'get_pool3'),
    (0x0229e318, 0xe30a2f38, 'get_count'),
    (0x0229e35c, 0xe30acf38, 'get_lookup'),
    # 5. Top Shoulder Screen (DOTLCD) Sync
    (0x020d7cd0, 0xe5d4106e, 'hw_dotlcd_fps0'),
    (0x020d7ce0, 0xe5d4106e, 'hw_dotlcd_fps1'),
    (0x020d87e8, 0xe5d41588, 'hw_dotlcd_bps0'),
    (0x020d87f8, 0xe5d41588, 'hw_dotlcd_bps1'),
    (0x020d8958, 0xeb0234db, 'hw_dotlcd_mode'),
    (0x020d8970, 0xeb0234d5, 'hw_dotlcd_mode'),
]


def emit_pool_table(app, dest, slots, in_start, in_stride, in_pitch, out_start, out_stride, out_pitch, lines):
    base = 0x026faf38
    patched = bytearray(app.read(base, 0x210))
    for group, start, stride, pitch in (
        (28, out_start, out_stride, out_pitch),
        (29, in_start, in_stride, in_pitch),
    ):
        for row in (0, 0x108):
            offset = row + group * 8
            patched[offset:offset + 8] = vb.words(slots, dest + len(patched))
        for k in range(start, start + slots * stride, stride):
            patched.extend(vb.words(3, k, k, 0, k, 0, stride, pitch, pitch, lines, 0, 0))
    app.add(dest, bytes(patched))


def register_open_gate_playback(app):
    source, dest = 0x040bcbc0, vb.DISPLAY + 3 * 128
    raw = app.read(source, 8 * 6)
    extra = struct.pack('<HHH', 1920, 1440, 11) + struct.pack('<HHH', 1920, 1280, 12)
    app.add(dest, raw[:-6] + extra + raw[-6:])

    def pair(address, reg, ne):
        base = (0x10000000 if ne else 0xe0000000) | reg << 12

        def load(code, value):
            return base | code | ((value & 0xf000) << 4) | (value & 0xfff)

        for offset, op, shift in ((0, 0x3000000, 0), (4, 0x3400000, 16)):
            app.add(address + offset, vb.words(load(op, dest >> shift)), load(op, source >> shift))

    pair(0x03f1815c, 2, False)
    pair(0x03f1819c, 3, False)
    pair(0x03f18c64, 3, True)
    pair(0x03f18c94, 3, False)


def build_package(base: pathlib.Path, dat: pathlib.Path, out_zip: pathlib.Path, tree: pathlib.Path) -> dict:
    d = pathlib.Path(__file__).resolve().parent
    out_zip.parent.mkdir(parents=True, exist_ok=True)
    if out_zip.exists():
        out_zip.unlink()

    with tempfile.TemporaryDirectory(dir=out_zip.parent) as td:
        tdp = pathlib.Path(td)
        o1, o2 = tdp / 'hooks.o', tdp / 'session.o'
        elf, binf = tdp / 'hw24.elf', tdp / 'hw24.bin'
        subprocess.check_call([
            'clang', '--target=armv7-none-eabi', '-mcpu=cortex-a7', '-marm',
            '-c', str(d / 'hooks.S'), '-o', str(o1),
        ])
        subprocess.check_call([
            'clang', '--target=armv7-none-eabi', '-mcpu=cortex-a7', '-marm',
            '-std=c11', '-ffreestanding', '-fno-builtin', '-fno-stack-protector',
            '-mfpu=none', '-mfloat-abi=soft', '-Os', '-Wall', '-Werror',
            '-c', str(d / 'session.c'), '-o', str(o2),
        ])
        subprocess.check_call([
            'ld.lld', '-N', '-Ttext', hex(vb.CODE), '-e', 'hw_codec', '-o', str(elf), str(o1), str(o2),
        ])
        subprocess.check_call(['llvm-objcopy', '-O', 'binary', str(elf), str(binf)])
        syms = {}
        for line in subprocess.check_output(['llvm-nm', str(elf)], text=True).splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[1] in ('T', 't'):
                syms[parts[2]] = int(parts[0], 16)
        code = binf.read_bytes()

        mo, melf, mbin = tdp / 'menu.o', tdp / 'menu.elf', tdp / 'menu.bin'
        subprocess.check_call([
            'clang', '--target=armv7-none-eabi', '-mcpu=cortex-a7', '-marm',
            '-c', str(d / 'menu.S'), '-o', str(mo),
        ])
        subprocess.check_call([
            'ld.lld', '-N', '-Ttext', hex(vb.UI), '-e', 'get_pref',
            f'--defsym=hw24_apply_prefs={syms["hw24_apply_prefs"]:#x}',
            '-o', str(melf), str(mo),
        ])
        subprocess.check_call(['llvm-objcopy', '-O', 'binary', str(melf), str(mbin)])
        for line in subprocess.check_output(['llvm-nm', str(melf)], text=True).splitlines():
            parts = line.split()
            if len(parts) == 3 and parts[1] in ('T', 't'):
                syms[parts[2]] = int(parts[0], 16)
        menu = mbin.read_bytes()

        copy = tdp / 'rc1.zip'
        copy.write_bytes(base.read_bytes())
        original = pack.Package.load(copy)
        images.prepare(dat, copy, tree, tdp)
        app = vb.Application(tdp)
        app.add(vb.CODE, code)
        app.add(vb.UI, menu)
        app.add(vb.STATE, bytes(72))

        geom16 = struct.pack(
            '<29H',
            2816, 728, 0, 0,
            2816, 728, 0, 0,
            2816, 728,
            16, 4, 2760, 724,
            26, 8, 2740, 716,
            16, 9, 3, 7, 1795,
            0, 256, 256, 1024, 5120, 0,
        )
        assert app.read(0x0271e770, 58) == b'\x00' * 58
        app.add(0x0271e770, geom16)

        isp28_orig = struct.pack('<6H', 936, 2333, 2254, 725, 2710, 1060)
        isp28_new = struct.pack('<6H', 724, 2333, 2740, 716, 260, 80)
        assert app.read(0x02710860, 12) == isp28_orig
        for i, (nv, ov) in enumerate(zip(struct.unpack('<3I', isp28_new), struct.unpack('<3I', isp28_orig))):
            app.add(0x02710860 + i * 4, vb.words(nv), ov)

        for address, (old, name) in vb.HOOKS.items():
            if name in ('get_pref', 'set_pref'):
                app.add(address, vb.branch(address, syms[name], old, 2), old)

        for addr, old, name in HOOKS:
            app.add(addr, vb.branch(addr, syms[name], old), old)

        app.add(0x0382e250, vb.words(0xe51ff004), 0xe52db004)
        app.add(0x0382e254, vb.words(syms['hw_live_rate']), 0xe28db000)

        app.add(0x011acbb4, vb.words(0xe3a06000), 0xe0566003)
        app.add(0x011acbb8, vb.words(0xe1a00000), 0x13e06000)
        app.add(0x03f0b678, vb.words(0xe1a00000), 0x13a00003)
        app.add(0x03f0b67c, vb.words(0xe1a00000), 0x1a000013)
        app.add(0x040b4484, vb.words(syms['hw24_mov_parse']), 0x011ac22c)

        assert vb.CODE + len(code) <= 0x0083b000, f'Code {len(code)} overflows into 0x0083b000'
        vb.TEXT = 0x0083b000
        vb.ROW_LABELS = HW24_ROWS
        vb.menu_records(app, fhd=False)
        app.add(vb.PREFS + 16, bytes(4))
        for addr, blob in app.changes:
            if addr == vb.TEXT:
                assert addr + len(blob) <= 0x00840000, f'TEXT overflow: {addr + len(blob):#x}'
        register_open_gate_playback(app)
        emit_pool_table(app, vb.POOLS, 8, 0x705a3000, 0xa50000, 6336, 0x75823000, 0xb50000, 4096, 1440)

        records = vb.overlay(original.records, app.changes)
        files = pack.build(original.head, original.init, original.cfg, records, allow_larger_pool=True)
        data = pack.make_zip(files)
        out_zip.write_bytes(data)
        pkg = pack.Package.load(out_zip)
        return {
            'sha256': vb.sha(data),
            'code_bytes': len(code),
            'menu_bytes': len(menu),
            'records': len(records),
            'pool_bytes': len(pkg.pool),
            'packed_bytes': len(pkg.packed),
            'syms_count': len(syms),
        }


def main():
    p = argparse.ArgumentParser(description='Build GFX50S II 2.12 R23 Hardware Video (V1.2F-HW24)')
    p.add_argument('--base', type=pathlib.Path, default=ROOT / 'input/r23/GFX50SII-2.12-R23-800T-RC1.zip')
    p.add_argument('--dat', type=pathlib.Path, default=ROOT / 'input/GXUP0005.DAT')
    p.add_argument('--out', type=pathlib.Path, default=ROOT / 'out/hw24/GFX50SII-212-R23-HW24.zip')
    p.add_argument('--tree', type=pathlib.Path, default=None, help='Path to mac-emulator build tree containing catalog')
    args = p.parse_args()
    tree = args.tree
    if tree is None:
        matches = list((ROOT / 'out').rglob(images.CATALOG))
        if not matches:
            raise SystemExit(f'Missing emulator catalog ({images.CATALOG}) under out/. Pass --tree explicitly.')
        tree = matches[0].parents[4]
    meta = build_package(args.base, args.dat, args.out, tree)
    print(json.dumps(meta, indent=2))


if __name__ == '__main__':
    main()
