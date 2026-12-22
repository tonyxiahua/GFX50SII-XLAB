"""Render matched 4:2:2 color-grain measurements for the development journal."""
import json
from pathlib import Path
import sys
from xml.sax.saxutils import escape, quoteattr


def mean(planes):
    """4:2:2 stores two Y samples per Cb/Cr pair."""
    y, cb, cr = planes
    return (2*y + cb + cr) / 4


def draw(proof):
    sessions = proof['sessions']
    clips = proof['recordings']
    pairs = proof['validation']['fine_control']
    keys = sorted(pairs, key=lambda k: (int(sessions[k]['requested_fps']), sessions[k]['size']))
    if not keys:
        raise ValueError('No paired takes')
    ink, dim, regular, fine = '#163633', '#46645c', '#ae522b', '#007266'
    end = 188 + len(keys)*96
    out = [
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 1180 {end+84}" role="img">',
        '<title>10-bit 4:2:2 彩色颗粒的码率与误差</title>',
        '<desc>同一行以相同的画幅、时钟和传输编号录制两次。每组上条为常规档，下条为高精度档。</desc>',
        '<style>text {font-family: -apple-system, "PingFang SC", "Noto Sans CJK SC", sans-serif; '
        'font-variant-numeric: tabular-nums}</style>',
        f'<rect width="1180" height="{end+84}" rx="20" fill="#f4f6ef"/>',
    ]

    def label(x, y, msg, size=20, color=ink, weight=500):
        out.append(f'<text x="{x}" y="{y}" font-size="{size}" fill="{color}" '
                   f'font-weight="{weight}">{escape(msg)}</text>')

    def bar(x, y, length, color):
        out.append(f'<rect x="{x}" y="{y}" width="{length:.2f}" height="14" rx="4" fill="{color}"/>')

    label(32, 53, '10-bit 4:2:2   /   码率与彩色颗粒误差', 33, ink, 650)
    for x, color, name in [(775, regular, '常规  QP 14'), (965, fine, '高精度  QP 3')]:
        bar(x, 36, 34, color)
        label(x+45, 50, name, 21, ink, 600)
    label(32, 93, 'GFX50S II   ·   Mac 模拟器   /   相同尺寸、帧率、颗粒和画面编号', 19, dim)
    label(32, 143, '画幅与帧率', 23, ink, 600)
    label(302, 143, '平均视频码率   /   Mbps', 23, ink, 600)
    label(744, 143, '平均绝对误差   /   码值', 23, ink, 600)
    for origin, ticks in [(302, ['0', '160', '320']), (744, ['0', '0.3', '0.6'])]:
        for i, t in enumerate(ticks):
            x = origin+155*i
            label(x, 175, t, 17, dim)
            out.append(f'<path d="M{x} 188 V{end}" stroke="#ccd9d1" stroke-dasharray="4 5"/>')
    for i, key in enumerate(keys):
        top = 188+i*96
        s, b = sessions[key], sessions[pairs[key]]
        if any(s[k] != b[k] for k in ('size', 'seconds', 'requested_fps', 'grain_side')) or (
            clips[key]['dma_ids'] != clips[pairs[key]]['dma_ids']
            or (b['requested_qp'], s['requested_qp']) != (14, 3)
        ):
            raise ValueError('Unmatched color inputs')
        out.append(f'<g id={quoteattr(key)}>')
        out.append(f'<path d="M32 {top} H1148" stroke="#c2d1c9"/>')
        label(32, top+40, s['size'].replace('x', ' × '), 25, ink, 650)
        label(32, top+71, f"{s['requested_fps']} fps   ·   {s['seconds']} 秒", 21, dim)
        for name, offset, color in [(pairs[key], 25, regular), (key, 58, fine)]:
            take = clips[name]
            rate = take['video_bps']/1e6
            error = mean(take['color_grain']['mean_absolute'])
            if not (0 < rate <= 320 and 0 <= error <= 0.6):
                raise ValueError('Measurement outside figure scale')
            bar(302, top+offset, rate*310/320, color)
            bar(744, top+offset, error*310/0.6, color)
            label(624, top+offset+14, f'{rate:.2f}', 21, color, 600)
            label(1067, top+offset+14, f'{error:.4f}', 21, color, 600)
        out.append('</g>')
    out.append(f'<path d="M32 {end} H1148" stroke="#c2d1c9"/>')
    label(32, end+32, '误差按颗粒区域的全部样本计算，每两个亮度值对应一对 Cb、Cr。码率仅含视频轨。', 18, dim)
    label(32, end+60, '模拟时钟下的合成输入。测试未涉及真实传感器、硬件编码器与实体存储卡。', 18, dim)
    out.append('</svg>')
    return '\n'.join(out)+'\n'


if __name__ == '__main__':
    data = json.loads((Path(__file__).parent/'examples/movie-422.json').read_bytes())
    sys.stdout.buffer.write(draw(data).encode('utf-8'))
