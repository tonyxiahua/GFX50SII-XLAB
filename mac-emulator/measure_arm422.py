"""Measure a 10-bit ARM picture under synthetic load or inspect a recorded texture."""
import argparse
from array import array
from collections import Counter
from functools import lru_cache
import json
from operator import ne
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

sys.path.insert(0, str(Path(__file__).resolve().parent))
from images import local, need, sha
import movie_arm422 as guest
from verify_422 import private_clips

W, H = guest.WIDTH, guest.HEIGHT
LEFT, TOP, SIDE = guest.LEFT, guest.TOP, 640
PLANES = guest.PLANES
FRAME_BYTES = W*H*4
TICKS = 1801800
GROSS = TICKS * guest.BUDGET
SIDES = (48, 80, 96, 144, 192, 208, 224, 240, 256, 272, 384, 528, 576, 592, 640)


def texture_stats(stream, side, count):
    """Count decoded levels and paired rows without assuming the pattern generator."""
    need(0 < side <= SIDE and side % 2 == 0 and count > 0, 'Invalid texture size or length')
    hist = {plane: Counter() for plane in ('Y', 'Cb', 'Cr')}
    different = Counter()
    for _ in range(count):
        for name, width in (('Y', side), ('Cb', side//2), ('Cr', side//2)):
            raw = stream.read(side*width*2)
            need(len(raw) == side*width*2, 'Incomplete texture plane')
            values = array('H', raw)
            if sys.byteorder != 'little':
                values.byteswap()
            hist[name].update(values)
            for p in range(0, len(values), width*2):
                different[name] += sum(map(ne, values[p:p+width], values[p+width:p+2*width]))
    need(not stream.read(1), 'Extra texture data')
    result = {}
    for name, levels in hist.items():
        need(max(levels) < 1024, 'Decoded texture exceeds 10 bits')
        low = [sum(levels[k] for k in range(r, 1024, 4)) for r in range(4)]
        result[name] = dict(distinct_levels=len(levels), range=[min(levels), max(levels)],
                            lsb2_counts=low, row_pairs=sum(low)//2, unequal_row_pairs=different[name])
    return result


def inspect_texture(path, job):
    side = job.get('arm_grain')
    need(side in guest.TEXTURES, 'Expected a recorded --arm-grain directory')
    cmd = ['ffmpeg', '-v', 'error', '-nostdin', '-xerror', '-i', path, '-map', '0:v:0',
           '-vf', f'crop={side}:{side}:{LEFT}:{TOP}', '-fps_mode', 'passthrough',
           '-c:v', 'rawvideo', '-pix_fmt', '+yuv422p10le', '-f', 'rawvideo', '-']
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as decoder:
        try:
            planes = texture_stats(decoder.stdout, side, job['count'])
        except BaseException:
            decoder.kill()
            raise
        need(decoder.wait() == 0, 'Texture decode failed')
    return dict(side=side, frames=job['count'], planes=planes)


def add_texture(raw, side, seq=658):
    """Same per-row pattern for every crop, independent of the order of tests."""
    need(len(raw) == FRAME_BYTES and 0 <= side <= SIDE and side % 16 == 0, 'Bad texture input')
    if not side:
        return raw
    frame = bytearray(raw)
    for y in range(side):
        for (base, stride, scale), samples in zip(PLANES, guest.texture_row(seq, y, side)):
            dst = base + 2*((TOP+y)*stride + LEFT//scale)
            frame[dst:dst+len(samples)] = samples
    return bytes(frame)


@lru_cache(maxsize=128)
def packed_row(y, cb, cr):
    """Convert planar 10-bit samples to the guest's little-endian DMA order."""
    samples = array('H', [0]) * (2*(W+2))
    samples[0:2*W:4] = array('H', cb)
    samples[1:2*W:2] = array('H', y)
    samples[2:2*W:4] = array('H', cr)
    triples = zip(samples[::3], samples[1::3], samples[2::3])
    words = array('I', (a | b << 10 | c << 20 for a, b, c in triples))
    return words.tobytes().ljust(guest.PITCH, b'\x00')


def packed(raw):
    for j in range(H):
        yield packed_row(*(raw[p+2*j*s:p+2*(j+1)*s] for p, s, _ in PLANES))


def encode(code, pixels):
    """Count ARM instructions by basic block for the isolated C function only."""
    from unicorn import Uc, UC_ARCH_ARM, UC_HOOK_BLOCK, UC_MODE_ARM, arm_const as reg
    address, src, dest = 0x1000000, 0x2000000, 0x3000000
    end = address + 0x10000
    cpu = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    cpu.mem_map(address, 0x40000)
    cpu.mem_map(src, guest.SLOT)
    cpu.mem_map(dest, guest.PACKET)
    cpu.mem_write(address, code)
    cpu.mem_write(src, pixels)
    for register, value in ((reg.UC_ARM_REG_R0, src), (reg.UC_ARM_REG_R1, dest),
                            (reg.UC_ARM_REG_R2, guest.PACKET), (reg.UC_ARM_REG_R3, 0),
                            (reg.UC_ARM_REG_LR, end), (reg.UC_ARM_REG_SP, address+0x30000),
                            (reg.UC_ARM_REG_C1_C0_2, 0xf00000), (reg.UC_ARM_REG_FPEXC, 1 << 30)):
        cpu.reg_write(register, value)
    count = 0

    def block(machine, pc, size, user):
        nonlocal count
        count += size // 4
        if count > 100000000:
            machine.emu_stop()

    cpu.hook_add(UC_HOOK_BLOCK, block)
    cpu.emu_start(address, end, timeout=60000000)
    need(cpu.reg_read(reg.UC_ARM_REG_PC) == end, 'ARM measurement incomplete')
    size = cpu.reg_read(reg.UC_ARM_REG_R0)
    header = struct.unpack('<8I', cpu.mem_read(dest, 32))
    if not size:
        need(header[0] == 0, 'Failed ARM packet still marked valid')
        return count, header, None
    need(header[:2] == (0x32323447, 0) and sum(header[2:5]) + 32 == size <= guest.PACKET
         and sum(header[5:]) == 166*94, 'Malformed ARM frame')
    return count, header, bytes(cpu.mem_read(dest+32, size-32))


def decode(source, packet=None):
    return subprocess.check_output([
        'ffmpeg', '-v', 'error', '-xerror', '-threads', '1', *source, '-map', '0:v:0',
        '-frames:v', '1', '-c:v', 'rawvideo', '-pix_fmt', '+yuv422p10le',
        '-f', 'rawvideo', '-'], input=packet)


def measure(code, base, side, first, seq=658):
    raw = add_texture(base, side, seq)
    count, h, nal = encode(code, b''.join(packed(raw)))
    row = dict(side=side, source_sha256=sha(raw), instructions=count, beyond_gross_budget=count > GROSS)
    if nal is None:
        need(side > 0, 'Base frame did not fit')
        return dict(row, status='packet_rejected')
    idr = nal[h[2]+h[3]:]
    tag = sha(struct.pack('>I', len(idr)-4) + idr[4:])
    if not side:
        need(tag == first['idr_sha256'], 'Repacked base IDR differs from the original ARM output')
    need(decode(['-f', 'h264', '-i', 'pipe:0'], nal) == raw, '10-bit source mismatch')
    return dict(row, status='exact', pcm_blocks=h[5], idr_bytes=len(idr), packet_bytes=len(nal)+32,
                idr_sha256=tag, projected_bps=len(idr)*8*30000//1001)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('directory', type=Path, help='Local ARM422 recording with its frame evidence')
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument('--sides', nargs='+', type=int, default=SIDES,
                      help='Test these square sizes and the unmodified first picture')
    mode.add_argument('--texture-stats', action='store_true',
                      help='Read actual levels and even/odd row differences from --arm-grain MOVs')
    args = parser.parse_args()
    need(sys.byteorder == 'little' and array('I').itemsize == 4, 'Use a little-endian host')
    folder = local(args.directory)
    if args.texture_stats:
        print(json.dumps({p.name: inspect_texture(p, job) for p, job in private_clips(folder)}, indent=2))
        return
    path, proof = next(private_clips(folder))
    need(proof.get('arm_units') and not proof['arm_grain'] and not proof['sweep'],
         'Expected a standard guest ARM422 recording')
    report = json.loads((folder/'report.json').read_bytes())
    seq = report.get('takes', [report])[0]['media']['first_dma_id']
    first = proof['arm_units'][0]
    base = decode(['-i', path])
    need(sha(base) == first['source_sha256'], 'Source digest mismatch in first picture')
    with TemporaryDirectory(prefix='arm-measure-') as tmp:
        guest_code = guest.build(Path(tmp))
        code = guest.arm_text((Path(tmp)/'arm422.c.o').read_bytes(), 'arm422')
    rows = []
    for side in sorted({0, *args.sides}):
        row = measure(code, base, side, first, seq)
        rows.append(row)
        print(side, row['instructions'], row['status'], row.get('idr_bytes', '-'), file=sys.stderr, flush=True)
    print(json.dumps(dict(scope='Single-picture synthetic load, isolated C encoder, no camera timing.',
                          source_sha256=sha(base), code_sha256=sha(guest_code), first_dma_id=seq, origin=[LEFT, TOP],
                          packet_limit=guest.PACKET, gross_instructions=GROSS, rows=rows), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ImportError, ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit('Stopped. ' + str(exc))
