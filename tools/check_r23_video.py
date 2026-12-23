"""Read-only R23 Video V1 through V1.4 MOV check. Use a local, unmodified copy."""
import argparse
from collections import Counter
from fractions import Fraction
from functools import lru_cache
import json
from pathlib import Path
import subprocess
import sys

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_camera_movie as movie

# V1.2 uses one IDR per picture. The high bits of idr_pic_id identify
# EX or the retained center size. V1 and V1.1 DC had two extra splits for every
# 16-line band in the center. These identify the layout, not provenance.
SHAPES = {1: 'EX', 114: 'DC160', 126: 'DC256', 134: 'DC320'}
FHD_SHAPES = {1: 'EX', 88: 'DC160', 100: 'DC256', 108: 'DC320'}
FHD60_AVCC_HASH = 'SHA256:0a06c4490331703cc0b3a787474ef65a255c999db4cafd0e471eb96aafeac20f'
FHD_AVCC_HASH = 'SHA256:2b8f07f373fe37d8dbb75c81b5b5ba408fbe7fded318e622b0376593f357adde'
DETAIL = {'EX': '全画面', 'DC160': '中心预览 160×160', 'DC256': '中心预览 256×256',
          'DC320': '中心预览 320×320'}
# All V1 presets share a single AVCDecoderConfigurationRecord. Its SPS
# and PPS are outside the MOV sample but charged to every guest packet.
AVCC_HASH = 'SHA256:781d83317497c76b962994b1d20a51785d580b53769de7424167281355ffe58d'
UHD_AVCC = {
    movie.RATE: 'SHA256:1eba38b129a7797e193b9d7a6aa020844d0d6b6fe4893d1e99d55649d11c0503',
    Fraction(25): 'SHA256:b95897dca949b07413039aa8f68d465ec9ce997087345a609f94a13b447ef1b9',
    Fraction(24): 'SHA256:ad9a2035d750c8c8ec8b1c9c364cea783e3c3a32f9aff73ec88f98ea602164ff',
    Fraction(24000, 1001): 'SHA256:ac53ebe514be62aef3bf46c18f9713979b5a3c737007138f7839818a2ea4fe3a',
    Fraction(60): 'SHA256:6e4902af0ba19872feb5235fba2b501e6a5d9c658942a152a61d5ceda7d23453',
}
PACKET_OVERHEAD = 32 + (4 + 23) + (4 + 4)


def packet_budget(rate, limit):
    bits = (limit or 160) * 1_000_000
    return bits // 480 if rate == 60 else bits * 1001 // 240000


def packet_overhead(item):
    # The FHD or UHD sequence header is one byte shorter.
    return PACKET_OVERHEAD - int(item.get('fhd_422') or item.get('uhd_422', False))


def exp_golomb(n):
    bits = bin(n+1)[2:]
    return '0'*(len(bits)-1) + bits


@lru_cache(maxsize=32)
def slice_prefixes(count, parity, fhd=False, detail=0, *, uhd=False):
    """Check every V1 first_mb_in_slice, IDR field, PPS, QP delta and filter flag."""
    movie.need(not uhd or (not fhd and count == 1 and detail in (0, 1)), '4K 只允许单切片全画面或诊断帧。')
    shapes = FHD_SHAPES if fhd else SHAPES
    rows, cols = (68, 120) if fhd else (94, 166)
    movie.need(count in shapes, '切片数量与内录编码方式不符。')
    starts = [0]
    if count != 1:
        half = (count-rows)//4
        starts.clear()
        for row in range(rows):
            base = row*cols
            starts.append(base)
            if rows//2-half <= row < rows//2+half:
                starts.extend((base+cols//2-half, base+cols//2+half))
    fixed = exp_golomb(7) + exp_golomb(0) + '0000' + exp_golomb(detail*2 + parity) + '00'
    delta = 0 if count == 1 and not detail else 41 if uhd else 32
    fixed += exp_golomb(delta) + exp_golomb(1)
    # These short prefixes never need emulation prevention before the last bit.
    return tuple((len(prefix), int(prefix, 2))
                 for prefix in (exp_golomb(start)+fixed for start in starts))


def packet_type(data, index, fhd=False, *, uhd=False):
    pos, slices = 0, []
    while pos < len(data):
        movie.need(pos + 5 <= len(data), '样本结尾的 NAL 长度不完整。')
        size = int.from_bytes(data[pos:pos+4], 'big')
        movie.need(2 <= size <= len(data)-pos-4, 'NAL 长度超出当前视频帧。')
        movie.need(data[pos+4] == 0x65 and len(slices) < 134, '视频帧的数据类型或数量异常。')
        slices.append((pos+5, size-1))
        pos += 4 + size
    if len(slices) == 1:
        kinds = ('EX', 'DC160') if uhd else ('EX', 'DC160', 'DC256', 'DC320')
        for detail, label in enumerate(kinds):
            (bits, value), = slice_prefixes(1, index & 1, fhd, detail, uhd=uhd)
            offset, available = slices[0]
            size = (bits+7)//8
            if (available*8 > bits and
                    int.from_bytes(data[offset:offset+size], 'big') >> (8*size-bits) == value):
                return label
        raise ValueError(f'第 {index+1} 帧的切片位置或头部不符合内录格式。')
    expected = slice_prefixes(len(slices), index & 1, fhd, uhd=uhd)
    for (offset, available), (bits, value) in zip(slices, expected):
        size = (bits+7)//8
        movie.need(available*8 > bits and
                   int.from_bytes(data[offset:offset+size], 'big') >> (8*size-bits) == value,
                   f'第 {index+1} 帧的切片位置或头部不符合内录格式。')
    return (FHD_SHAPES if fhd else SHAPES)[len(slices)]


def analyze_packets(path, report, limit=None, *, modes=None):
    command = ['ffprobe', '-v', 'error', '-protocol_whitelist', 'file', '-f', 'mov',
               '-enable_drefs', '0', '-show_data_hash', 'sha256', '-show_entries',
               'packet=stream_index,pos,size,pts,dts,duration:stream=index,codec_name,codec_type,'
               'nal_length_size,codec_tag_string,sample_rate,channels,bits_per_sample,duration_ts,'
               'time_base,profile,extradata_hash', '-of', 'json', path]
    probe = subprocess.run(command, capture_output=True, text=True, check=True)
    movie.need(not probe.stderr, '封装检查出错。')
    info = json.loads(probe.stdout)
    tracks = info['streams']
    video = [x for x in tracks if x['codec_type'] == 'video']
    audio = [x for x in tracks if x.get('codec_name') == 'pcm_s24le' and x.get('sample_rate') == '48000']
    tc = [x for x in tracks if x.get('codec_tag_string') == 'tmcd']
    movie.need(len(video) == len(audio) == len(tc) == 1, '没有同时找到一条视频、24-bit PCM 和时间码。')
    movie.need(len(tracks) == 3 and audio[0].get('channels') == 2 and
               audio[0].get('bits_per_sample') == 24, '内录文件需要三条轨道且 PCM 为 24 位双声道。')
    movie.need(video[0].get('codec_tag_string') == 'avc1' and video[0].get('nal_length_size') == '4',
               '视频轨不是预期的 AVC 长度格式。')
    fhd = report.get('fhd_422', False)
    uhd = report.get('uhd_422')
    rate = Fraction(report.get('fps', movie.RATE)) if uhd or fhd else movie.RATE
    movie.need(not uhd or rate in UHD_AVCC, '未识别的 4K 帧率。')
    avcc = (UHD_AVCC[rate] if uhd else FHD60_AVCC_HASH if fhd and rate == 60 else
            FHD_AVCC_HASH if fhd else AVCC_HASH)
    movie.need(video[0].get('extradata_hash') == avcc, '视频参数集与内录格式不符。')
    duration = report['frames'] / rate
    movie.need(all(int(t['duration_ts'])*Fraction(t['time_base']) == duration
                   for t in (video[0], audio[0], tc[0])), '音视频和时间码时长不一致。')
    histogram, peak, timecodes = Counter(), 0, []
    cap = packet_budget(rate, limit)
    total = path.stat().st_size
    elapsed = {track['index']: 0 for track in tracks}
    video_index = 0
    with path.open('rb') as f:
        for sample in info['packets']:
            kind = sample['stream_index']
            position, length = int(sample['pos']), int(sample['size'])
            pts, span = int(sample['pts']), int(sample['duration'])
            movie.need(pts == int(sample['dts']) == elapsed[kind] and span > 0,
                       '视频、音频或时间码包存在断点。')
            elapsed[kind] += span
            movie.need(0 < length <= cap and 0 <= position <= total-length, '数据包超出文件或码率上限。')
            if kind == audio[0]['index']:
                movie.need(length == span*6 and Fraction(audio[0]['time_base']) == Fraction(1, 48000),
                           '双声道 PCM 数据长度不符。')
                continue
            track = video[0] if kind == video[0]['index'] else tc[0]
            movie.need(span*Fraction(track['time_base']) == 1/rate, '视频或时间码包时长不符。')
            f.seek(position)
            data = f.read(length)
            movie.need(len(data) == length, '视频帧读取不完整。')
            if kind == tc[0]['index']:
                movie.need(length == 4, '时间码长度不符。')
                timecodes.append(int.from_bytes(data, 'big'))
            else:
                movie.need(length + packet_overhead(report) <= cap, '加上参数集和帧头后超出单帧预算。')
                layout = packet_type(data, video_index, fhd, uhd=uhd)
                histogram[layout] += 1
                if modes is not None:
                    modes.append(layout)
                video_index += 1
                peak = max(peak, length)
    movie.need(all(elapsed[t['index']] == int(t['duration_ts']) for t in tracks),
               '轨道实际长度与封装不符。')
    movie.need(sum(histogram.values()) == len(timecodes) == report['frames'], '帧数或时间码数量不一致。')
    movie.need(all(b == a+1 for a, b in zip(timecodes, timecodes[1:])), '时间码不连续。')
    if rate == 60:
        movie.need(set(histogram) == {'EX'}, '60P 仅接受逐帧全画面。')
        movie.need(elapsed[audio[0]['index']] == report['frames'] * 800, '60P 每帧需 800 个双声道采样。')
    if uhd or rate == 60:
        movie.need(set(histogram) in ({'EX'}, {'DC160'}), '全画面和诊断帧不可混用。')
        movie.need(report['frames'] <= round(rate)*10, '录像超过 10 秒试录限制。')
    else:
        movie.need(report['frames'] <= 300, '时长超出最长 300 帧的试录限制。')
    movie.need(len(set(histogram) - {'EX'}) <= 1, '同一次试录出现多个中心预览尺寸。')
    if limit is not None:
        expected = 'DC160' if uhd else {80: 'DC160', 120: 'DC256', 160: 'DC320'}[limit]
        movie.need(set(histogram) <= {'EX', expected}, '中心预览范围与所选码率上限不符。')
    return dict(slices=dict(histogram), peak_video_bytes=peak, timecodes=len(timecodes),
                pcm_samples=elapsed[audio[0]['index']], first_timecode=timecodes[0], profile=video[0].get('profile'))


def uhd_chart(raw, frames):
    """Identify the simulated 96x32 tile, including temporal phase, before any conversion."""
    size = 96*32*4
    movie.need(2 <= frames <= 600 and len(raw) == size*frames, '4K 测试区的解码帧数不符。')
    luma = b''.join(value.to_bytes(2, 'little')*24 for value in range(448, 452))*32

    def plane(even, odd):
        return (even.to_bytes(2, 'little')*48 + odd.to_bytes(2, 'little')*48)*16

    tiles = (luma + plane(257, 766) + plane(769, 254),
             luma + plane(766, 257) + plane(254, 769))
    phase = int(raw.startswith(tiles[1]))
    if all(raw.startswith(tiles[(phase+i) % 2], size*i) for i in range(frames)):
        return dict(left=96, top=16, width=96, height=32, first_phase=phase,
                    frames=frames, samples_checked=frames*size//2)


def identify_uhd_chart(path, item):
    # Compare the complete decoded tile even when different container metadata
    # would prevent the known-file digest from matching a simulator clip.
    if (not item.get('uhd_422') and not (item.get('fhd_422') and Fraction(item['fps']) == 60)
            or item.get('slices') != {'EX': item['frames']}):
        return
    args = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
            '-protocol_whitelist', 'file', '-f', 'mov', '-enable_drefs', '0', '-i', path,
            '-map', '0:V:0', '-vf', 'crop=96:32:96:16', '-pix_fmt', '+yuv422p10le',
            '-fps_mode', 'passthrough', '-frames:v', str(item['frames']+1),
            '-c:v', 'rawvideo', '-threads', '1', '-f', 'rawvideo', '-']
    marker = uhd_chart(subprocess.check_output(args), item['frames'])
    if marker:
        item.update(simulator_chart=marker, source='known_simulator')


def chart_summary(marker):
    return (f"模拟器左上方 96×32 测试区逐帧一致，共 {marker['samples_checked']:,} 个分量。"
            "亮度值 448、449、450、451 可区分，Cb 和 Cr 在相邻行与相邻帧交替。")


def center_stats(stream, frames, side=160):
    """Measure the common exact center only, before any colour conversion."""
    movie.need(side > 0 and side % 2 == 0 and frames > 0, '中心采样范围无效。')
    size = side*side
    counts = {name: [0]*4 for name in ('Y', 'Cb', 'Cr')}
    changed = dict(Cb=0, Cr=0)
    low = bytes(x & 3 for x in range(256))
    data = bytearray(size*4)
    for i in range(frames):
        movie.need(stream.readinto(data) == len(data), f'第 {i+1} 帧中心区域读取不完整。')
        movie.need(max(data[1::2]) < 4, '中心区域的样本超出 10 位。')
        for name, begin, end in (('Y', 0, 2*size), ('Cb', 2*size, 3*size), ('Cr', 3*size, 4*size)):
            residues = data[begin:end:2].translate(low)
            for k in range(4):
                counts[name][k] += residues.count(k)
            if name != 'Y':
                # Each 4:2:2 chroma row has side/2 little-endian words.
                changed[name] += sum(data[j:j+side] != data[j+side:j+2*side]
                                     for j in range(begin, end, 2*side))
    movie.need(not stream.read(1), '解码出现多余帧。')
    return dict(side=side, low_bits=counts, changed_pairs=changed, pairs_per_plane=side//2*frames)


def measure_center(path, frames):
    # At all three ceilings the I_PCM square contains the same central 160x160.
    # '+' refuses a decoder-side depth or subsampling conversion.
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
               '-protocol_whitelist', 'file', '-f', 'mov', '-enable_drefs', '0', '-i', path,
               '-map', '0:v:0', '-vf', 'crop=160:160:(iw-160)/2:ceil(ih/16)*8-80', '-pix_fmt', '+yuv422p10le',
               '-fps_mode', 'passthrough', '-c:v', 'rawvideo', '-threads', '1', '-f', 'rawvideo', '-']
    with subprocess.Popen(command, stdout=subprocess.PIPE) as decoder:
        try:
            signal = center_stats(decoder.stdout, frames)
        except BaseException:
            decoder.kill()
            raise
        movie.need(decoder.wait() == 0, '中心区域解码失败。')
    return signal


def center_summary(signal):
    notes = ['中心 160×160，低两位出现的取值种数为 ']
    notes.append('、'.join(f'{name} {sum(x>0 for x in bins)}/4'
                          for name, bins in signal['low_bits'].items()) + '。')
    n = signal['pairs_per_plane']
    cb, cr = (signal['changed_pairs'][name] for name in ('Cb', 'Cr'))
    notes.append(f'奇偶行色度不同的行对数为 Cb {cb}/{n}，Cr {cr}/{n}。')
    if any(sum(x > 0 for x in bins) == 1 for bins in signal['low_bits'].values()) or not (cb and cr):
        notes.append('部分低位或相邻行没有变化。平坦画面、补位或重复行都可能造成这种结果。')
    else:
        notes.append('低位与相邻行存在变化，插值或抖动也可能产生这些变化。')
    return ''.join(notes)


def picture_check(path, item):
    """Check every decoded component. Changing timecodes or IDR parity cannot hide repeats."""
    n = item['frames']
    movie.need(2 <= n <= 600, '60P 的检查范围为 2 至 600 帧。')
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
           '-protocol_whitelist', 'file', '-f', 'mov', '-enable_drefs', '0', '-i', path,
           '-map', '0:V:0', '-pix_fmt', '+yuv422p10le', '-fps_mode', 'passthrough',
           '-frames:v', str(n+1), '-c:v', 'rawvideo', '-threads', '1',
           '-f', 'framehash', '-hash', 'sha256', '-']
    rows = subprocess.check_output(cmd).decode('ascii').splitlines()
    movie.need('#tb 0: 1/60' in rows, '逐帧输出的时基不是精确的 1/60 秒。')
    frames = [line for line in rows if line and not line.startswith('#')]
    movie.need(len(frames) == n, '逐帧解码数量与视频轨不符。')
    seen, repeated = set(), []
    for i, line in enumerate(frames):
        fields = [x.strip() for x in line.split(',')]
        movie.need(len(fields) == 6 and tuple(map(int, fields[:5])) ==
                   (0, i, i, 1, 4*item['width']*item['height']) and len(fields[5]) == 64 and
                   all(c in '0123456789abcdef' for c in fields[5]), '逐帧时间、大小或摘要异常。')
        if fields[5] in seen:
            repeated.append(i+1)
        seen.add(fields[5])
    return dict(unique=len(seen), repeated=repeated)


def inspect(path, known, limit=None, signal=False, *, modes=None, motion=False):
    path = movie.local_path(path)
    before = movie.stamp(path)
    item = movie.inspect(path, known)
    if item['target_format'] or item.get('fhd_422') or item.get('uhd_422'):
        movie.need(item['first_keyframe'], '首帧不是关键帧。')
        item.update(analyze_packets(path, item, limit, modes=modes))
        identify_uhd_chart(path, item)
        if motion and Fraction(item['fps']) == 60:
            item['picture_check'] = picture_check(path, item)
        if signal:
            item['center'] = measure_center(path, item['frames'])
    movie.need(movie.stamp(path) == before, '检查期间文件发生变化。')
    return item


def sixty_duration(item, seconds=None):
    """An E0 abort can leave a short MOV. Keep track validity separate from duration."""
    n = item['frames']
    expected = [seconds*60] if seconds else [120, 300, 600]
    complete = bool((item.get('fhd_422') or item.get('uhd_422')) and Fraction(item['fps']) == 60
                    and n in expected and item['seconds'] == n/60
                    and item.get('pcm_samples') == n*800 and item.get('timecodes') == n
                    and item.get('slices') == {'EX': n})
    return dict(expected_frames=expected, complete=complete)


def summary(item):
    result = movie.summary(item)
    if 'automatic_60p' in item:
        check = item['automatic_60p']
        if check['complete']:
            result += f"\n轨道长度符合 {item['frames']//60} 秒自动停录。仍需核对画面、停录提示和拍摄时钟。"
        else:
            expected = '、'.join(map(str, check['expected_frames']))
            result += f"\n未通过 60P 自动停录检查。预期全画面 {expected} 帧，实有 {item['frames']} 帧。"
            result += '请核对是否手动停录、出现 E0 或 E2，以及声轨和时间码是否完整。'
    if 'slices' in item:
        counts = '，'.join(f'{DETAIL[k]} {n} 帧' for k, n in item['slices'].items())
        result += f"\n{counts}。最大视频帧 {item['peak_video_bytes']:,} 字节。"
        if item.get('video_bps'):
            mbps = item['video_bps'] / 1_000_000
            result += f"\n平均视频码率 {mbps:.2f} Mbps，约 {mbps/8:.2f} MB/s，未计声音和封装。"
        result += f"\n时间码 {item['timecodes']} 个，PCM {item['pcm_samples']:,} 个采样。"
        if any(name.startswith('DC') for name in item['slices']):
            result += '\n中心预览帧只保留标出的中心范围，外围细节不可恢复。'
        if 'picture_check' in item:
            proof = item['picture_check']
            result += f"\n整幅像素不同的画面共 {proof['unique']} 张，完全重复 {len(proof['repeated'])} 帧。"
            if proof['repeated']:
                result += f"首次重复出现在第 {proof['repeated'][0]} 帧。"
        if 'simulator_chart' in item:
            result += '\n' + chart_summary(item['simulator_chart'])
        if 'center' in item:
            result += '\n' + center_summary(item['center'])
        result += '\n文件检查无法证明传感器读出精度、整幅细节或实机来源。'
    return result


def first_trial(items, *, fhd=False, uhd=False, sixty=False):
    """Check the original FHD control and a two-second trial at the selected cadence."""
    if sixty:
        movie.need(len(items) == 2 and bool(fhd) != bool(uhd), '先选普通 1080/29.97P 对照，再选 60P 原片。')
        off, take = items
        notes = []
        size = '3840×2160' if uhd else '1920×1080'
        simulated = any(x['source'] in ('known_simulator', 'generated_pattern') for x in items)
        if simulated:
            notes.append('模拟或生成的样片不能作为相机实录。')
        if not off['fhd_baseline'] or off['sha256'] == take['sha256']:
            notes.append('第一段需要单独录制的普通 1080/29.97P 对照。')
        if not (take.get('uhd_422' if uhd else 'fhd_422') and Fraction(take['fps']) == 60):
            notes.append(f'第二段须为 {size} 60.000P 10-bit 4:2:2。')
        else:
            if (take['frames'], take['seconds'], take.get('timecodes'), take.get('pcm_samples')) != (
                    120, 2, 120, 96000):
                notes.append('两秒需 120 帧、120 个连续时间码和每声道 96,000 个音频采样。')
            if take.get('picture_check') != dict(unique=120, repeated=[]):
                notes.append('需对照连续运动的目标，确认两秒有 120 张不同画面。静止画面请换运动目标复试。')
            if take.get('slices') != {'EX': 120}:
                notes.append('两秒需全程保留 120 个全画面。')
            if take['peak_video_bytes'] + packet_overhead(take) > packet_budget(60, 160):
                notes.append('第二段超出 60P、160 Mbps 的单帧预算。')
        return dict(off=off, video=take, expected_size=size, expected_fps=60,
                    files_match=not notes, findings=notes, contains_known_simulator=simulated)
    movie.need(len(items) == 2, '先选 1080/29.97P 对照，再选 4K 2160/29.97P 原始 MOV。' if uhd else
               '先选关闭时的 FHD，再选开启内录后的原始 MOV。')
    baseline, take = items
    notes = []
    if baseline['sha256'] == take['sha256']:
        notes.append('两段文件完全相同，请分开选择普通 1080P 和 4K 的原片。' if uhd else
                     '两段文件完全相同，请分开选择关闭和开启内录时的原片。')
    if not baseline['fhd_baseline']:
        notes.append('第一段不符合普通 FHD 29.97P 对照规格，请检查顺序和原机视频设置。')
    size = '3840×2160' if uhd else '1920×1080' if fhd else '2656×1494'
    if not take.get('uhd_422' if uhd else 'fhd_422' if fhd else 'target_format') or (
            (uhd or fhd) and Fraction(take.get('fps', movie.RATE)) != movie.RATE):
        option = '摄像模式 → 4K 2160/29.97P' if uhd else '视频内录'
        notes.append(f'第二段仍是 8-bit 4:2:0 的 FHD，请核对「{option}」及原机设置。' if take['fhd_baseline'] else
                     f'第二段未达到 {size} 29.97p 10-bit 4:2:2。')
    else:
        if uhd and take['slices'] != {'EX': take['frames']}:
            notes.append('4K 首轮须全程保留全画面。中心预览只用于诊断。')
        if take['frames'] != 60:
            notes.append(f"第二段有 {take['frames']} 帧，2 秒自动停录应有 60 帧。请记录是否手动停录。")
        if set(take['slices']) - {'EX', 'DC160'} or take['peak_video_bytes'] + packet_overhead(take) > 333666:
            notes.append('第二段超出 80 Mbps 档的尺寸或帧预算，请确认机内上限。')
    return dict(off=baseline, video=take, expected_size=size, files_match=not notes, findings=notes,
                contains_known_simulator=any(x['source'] == 'known_simulator' for x in items))


def trial_summary(trial):
    label = trial['expected_size']
    lines = ['第一段 · 普通 FHD 对照', movie.summary(trial['off']), '',
             f'第二段 · 目标 {label} 内录', summary(trial['video']), '']
    if trial['files_match']:
        lines.append('第二段为 60.000P，两秒 120 帧，符合 160 Mbps 档上限。' if trial.get('expected_fps') == 60
                     else '第二段为 29.97P，两秒约 60 帧，符合 80 Mbps 档上限。')
    else:
        lines.extend(trial['findings'])
    if trial['contains_known_simulator']:
        lines.append('包含已知模拟片，不能当作真机试录结果。')
    else:
        lines.append('来源未核实。请对照机内菜单照片、停录方式和播放结果。')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', type=Path, nargs='+')
    parser.add_argument('--limit', type=int, choices=(80, 120, 160))
    parser.add_argument('--seconds', type=int, choices=(2, 5, 10),
                        help='Expected 60P automatic stop time. Otherwise check any supported duration')
    parser.add_argument('--signal', action='store_true', help='Measure the decoded 160x160 center with FFmpeg')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--first-trial', action='store_true',
                        help='Compare ordinary FHD and the first 2s trial (160M with --sixty, otherwise 80M)')
    format_group = parser.add_mutually_exclusive_group()
    format_group.add_argument('--uhd', action='store_true', help='Require full-detail 3840x2160 R23 10-bit 4:2:2')
    format_group.add_argument('--fhd', action='store_true', help='Expect an R23 FHD 10-bit 4:2:2 file')
    parser.add_argument('--sixty', action='store_true', help='Require a full 2/5/10 s take of distinct 60/1 pictures at 1080 or 2160. Specify --fhd or --uhd to restrict the size')
    args = parser.parse_args()
    if args.seconds and (not args.sixty or (args.first_trial and args.seconds != 2)):
        parser.error('--seconds 仅用于 60P 自动停录，首轮试录固定为 2 秒。')
    if args.first_trial and args.sixty and not (args.uhd or args.fhd):
        parser.error('首轮请同时选择 --fhd 或 --uhd，明确要检查的 60P 规格。')
    limit = 160 if args.sixty else 80
    if args.first_trial and (len(args.files) != 2 or args.limit not in (None, limit)):
        parser.error(f'首轮检查只接受 FHD 对照和 {limit} Mbps / 2 秒 两段原片。')
    known = movie.simulator_hashes()
    results = [inspect(path, known, args.limit, args.signal, motion=args.sixty) for path in args.files]
    if args.sixty:
        for item in results[1:] if args.first_trial else results:
            item['automatic_60p'] = sixty_duration(item, 2 if args.first_trial else args.seconds)
    if args.first_trial:
        trial = first_trial(results, fhd=args.fhd, uhd=args.uhd, sixty=args.sixty)
        print(json.dumps(trial, ensure_ascii=False, indent=2) if args.json else trial_summary(trial))
        return 0 if trial['files_match'] else 2
    print(json.dumps(results, ensure_ascii=False, indent=2) if args.json else
          '\n\n'.join(map(summary, results)))
    if args.sixty and not all(x['automatic_60p']['complete']
                              and x.get('picture_check') == dict(unique=x['frames'], repeated=[])
                              for x in results):
        return 2
    if args.sixty and not (args.fhd or args.uhd):
        return 0 if all(x['fhd_422'] or x['uhd_422'] for x in results) else 2
    if args.uhd:
        return 0 if all(x['uhd_422'] and x.get('slices') == {'EX': x['frames']} for x in results) else 2
    return 0 if all(x['fhd_422' if args.fhd else 'target_format'] for x in results) else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, KeyError, TypeError, ValueError, ZeroDivisionError, subprocess.CalledProcessError) as error:
        raise SystemExit('未通过检查。' + str(error))
