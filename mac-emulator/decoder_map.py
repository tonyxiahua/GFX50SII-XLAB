"""Chart the first 1080p60 frame's decoder differences, in 8 x 8 cells."""
import argparse
from array import array
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
if __name__ == '__main__':
    sys.path.insert(0, str(HERE))
from images import local, need
from verify_422 import digest


KEYS = ('f60', 'simd60')
WIDTH, HEIGHT = 1920, 1080
PIXELS = WIDTH * HEIGHT


def compare(normal, reference):
    """Count differences on all three planes, then locate Y differences around the counter."""
    need(len(normal) == len(reference) == PIXELS * 4, 'Expected one planar 1080p 10-bit 4:2:2 frame')
    a, b = array('H'), array('H')
    a.frombytes(normal)
    b.frombytes(reference)
    if sys.byteorder == 'big':
        a.byteswap()
        b.byteswap()
    offsets = (0, PIXELS, PIXELS * 3 // 2, PIXELS * 2)
    counts = [sum(x != y for x, y in zip(a[i:j], b[i:j])) if a[i:j] != b[i:j] else 0
              for i, j in zip(offsets, offsets[1:])]
    blocks, mask = [], []
    for row in range(12):
        bits = 0
        for col in range(40):
            start = (928 + row * 8) * WIDTH + 1512 + col * 8
            indices = [start + line * WIDTH + px for line in range(8) for px in range(8)]
            if sum(b[i] for i in indices) >= 512 * 64:
                bits |= 1 << col
            n = sum(a[i] != b[i] for i in indices)
            if n:
                blocks.append([col, row, n])
        mask.append(f'{bits:010x}')
    return dict(different=counts, outside_y=counts[0] - sum(n for _, _, n in blocks),
                blocks=blocks, reference_mask=mask)


def measure(movie):
    """CPU options are the only difference between these two reads."""
    def frame(flags):
        return subprocess.check_output([
            'ffmpeg', '-v', 'error', '-nostdin', '-xerror', '-threads', '1', *flags, '-i', movie,
            '-map', '0:v:0', '-frames:v', '1', '-c:v', 'rawvideo', '-threads', '1',
            '-pix_fmt', '+yuv422p10le', '-f', 'rawvideo', '-'])
    return compare(frame([]), frame(['-cpuflags', '0']))


def draw(proof):
    full = proof['validation']['full_frame']
    sequence = proof['recordings']['f60']['dma_ids'][0]
    ink, muted, teal = '#163633', '#46645c', '#007266'
    warm, hot = '#ffbe69', '#fa6c43'
    svg = [
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1180 402" role="img">',
        '<title>帧号处的亮度差异</title>',
        '<desc>相同编号，两次独立录制。按每个八乘八像素块内解码数值不同的亮度样本数着色。</desc>',
        '<style>text{font-family:-apple-system,"PingFang SC","Noto Sans CJK SC",sans-serif}</style>',
        '<rect width="1180" height="402" rx="20" fill="#f4f6ef"/>',
    ]

    def text(x, y, value, size=20, color=ink, weight=500):
        svg.append(f'<text x="{x}" y="{y}" fill="{color}" font-size="{size}" '
                   f'font-weight="{weight}">{value}</text>')

    def path(points, color):
        if points:
            codes = ''.join(f'M{x} {y}h12v12h-12z' for x, y in points)
            svg.append(f'<path fill="{color}" d="{codes}"/>')

    text(32, 49, '1080p60   /   同一帧号，两种编码预设', 32, weight=650)
    text(32, 85, f'首帧  {sequence:05d}   ·   FFmpeg 默认设置与通用 CPU 路径的亮度差异', 20, muted)
    for x, color, caption in [(825, warm, '1–32 个'), (986, hot, '33–64 个')]:
        svg.append(f'<rect x="{x}" y="65" width="22" height="22" rx="3" fill="{color}"/>')
        text(x+34, 84, caption)
    for left, key in zip((32, 608), KEYS):
        data = full['digit_map'][key]
        first = full['first_frame'][key]
        y, cb, cr = data['different']
        need(proof['recordings'][key]['dma_ids'][0] == sequence and
             [y, cb, cr] == [first[p]['n'] for p in ('Y', 'Cb', 'Cr')] and
             data['outside_y'] == 0 and y == sum(n for _, _, n in data['blocks']),
             'Frame identity or difference counts changed')
        preset = proof['sessions'][key]['x264_preset']
        need(preset in ('ultrafast', 'superfast') and len(data['reference_mask']) == 12 and
             all(0 <= x < 40 and 0 <= row < 12 and 1 <= n <= 64 for x, row, n in data['blocks']),
             'Unexpected grid or encoding preset')
        svg.append(f'<g id="{key}">')
        text(left, 132, f'{key}   /   {preset}', 23, weight=600)
        text(left+309, 132, f'Y  {y:,}     Cb  {cb}     Cr  {cr}', 20, '#ab4429' if y else teal, 600)
        svg.append(f'<rect x="{left}" y="151" width="540" height="176" rx="8" fill="#143b36"/>')
        def cell(x, row):
            return left + 10 + 13*x, 161 + 13*row
        light = [cell(x, row) for row, bits in enumerate(data['reference_mask'])
                 for x in range(40) if int(bits, 16) & (1 << x)]
        path(light, '#d7e9dc')
        for lo, hi, color in [(1, 32, warm), (33, 64, hot)]:
            path([cell(x, row) for x, row, n in data['blocks'] if lo <= n <= hi], color)
        svg.append('</g>')
    text(32, 369, '每格代表 8 × 8 像素。浅色为通用 CPU 解码下的亮区，橙色标出数值不同的位置。两份文件的色度均一致。', 19, muted)
    return '\n'.join(svg + ['</svg>', ''])


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--measure', type=Path, metavar='MOV',
                        help='Print the local CPU comparison for a published f60 or simd60 MOV')
    args = parser.parse_args()
    proof = json.loads((HERE/'examples/movie-422.json').read_bytes())
    if args.measure:
        path = local(args.measure)
        need(digest(path) in {proof['recordings'][k]['sha256'] for k in KEYS},
             'Expected f60 or simd60')
        print(json.dumps(measure(path), indent=2))
    else:
        sys.stdout.buffer.write(draw(proof).encode('utf-8'))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        sys.exit('Stopped. '+str(exc))
