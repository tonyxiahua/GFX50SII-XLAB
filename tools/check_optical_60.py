"""Read an independent screen clock in an unmodified 2, 5 or 10 second R23 60p MOV."""
import argparse
from collections import Counter
from fractions import Fraction
import json
from pathlib import Path
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_r23_video as r23

need = r23.movie.need
WIDTH, HEIGHT = 960, 120
MASK = 0x7fff
FRAME_COUNTS = (120, 300, 600)


def read_row(line):
    """Decode 60 cells at one scan line, including both guards and the CRC-8."""
    if len(line) != WIDTH:
        return None
    low, high = min(line), max(line)
    if high-low < 55:
        return None
    split = (low+high)//2
    left = next(i for i, x in enumerate(line) if x >= split)
    right = WIDTH-next(i for i, x in enumerate(reversed(line)) if x >= split)
    span = right-left
    if left < 12 or right > WIDTH-12 or not 384 <= span <= 920:
        return None
    cells = []
    for j in range(60):
        mid = left+(2*j+1)*span//120
        value = sum(line[mid-1:mid+2])//3
        if abs(value-split) < (high-low)/7:
            return None
        cells.append(int(value > split))
    if cells[:6] != [1, 1, 1, 0, 1, 0] or cells[-6:] != [0, 1, 1, 0, 0, 1]:
        return None
    packet = 0
    for a, b in zip(cells[6:-6:2], cells[7:-6:2]):
        if a == b:
            return None
        packet = (packet << 1) | a
    # CRC-8/ATM, polynomial 0x07, no reflection or final xor.
    crc = 0
    for octet in packet.to_bytes(3, 'big'):
        crc ^= octet
        for _ in range(8):
            crc = ((crc << 1) ^ (7 if crc & 128 else 0)) & 255
    return packet >> 8 if not crc else None


def read_frames(stream, count):
    """Lock on the first picture. Do not search for a favorable clock in later pictures."""
    values, y = [], None
    for i in range(count):
        frame = stream.read(WIDTH*HEIGHT)
        need(len(frame) == WIDTH*HEIGHT, f'第 {i+1} 帧的计时区不完整。')

        def row(k):
            return read_row(frame[k*WIDTH:(k+1)*WIDTH])

        if y is None:
            runs, n = [], 0
            for k in range(HEIGHT):
                n = n+1 if row(k) is not None else 0
                if n >= 7:
                    runs.append((n, k-n//2))
            need(runs, '首帧找不到计时条。请保持相机水平，黑底完整入镜，白条居中并清晰合焦。')
            y = max(runs)[1]
        nearby = Counter(row(k) for k in range(y-2, y+3))
        value, votes = nearby.most_common(1)[0]
        values.append(value if votes >= 3 else None)
    need(not stream.read(1), '计时区多出画面。')
    return values


def timing(values):
    """A consistency check in display milliseconds, independent of MOV PTS."""
    report = dict(hardware_verified=False, consistent=False, frames=len(values),
                  readable=sum(x is not None for x in values), findings=[])
    notes = report['findings']
    report['unreadable_frames'] = [i for i, x in enumerate(values, 1) if x is None]
    if len(values) not in FRAME_COUNTS:
        notes.append('2、5、10 秒应分别有 120、300、600 帧。')
    if None in values:
        notes.append('计时条有丢失或模糊。请固定相机、缩短曝光并重新对焦。')
    if notes:
        return report
    if not all(x & 0x8000 for x in values):
        notes.append('屏幕刷新不足或曾有停顿。请换用稳定的高刷新率屏幕后复测。')
    # The 15-bit millisecond clock can wrap once within any supported take.
    ticks = [v & MASK for v in values]
    elapsed = [(t-ticks[0]) & MASK for t in ticks]
    steps = [b-a for a, b in zip(elapsed, elapsed[1:])]
    expected = len(steps)*1000/60
    # Check every 60-interval window, including those that straddle
    # full seconds. Keep the non-overlapping boundaries for the summary.
    windows = [elapsed[i]-elapsed[i-60] for i in range(60, len(elapsed))]
    bad_starts = [i for i, ms in enumerate(windows, 1) if abs(ms-1000) > 16]
    report.update(intervals=len(steps), window_60_ms=windows[::60], max_gap_ms=max(steps),
                  rolling_windows=len(windows), shortest_60_ms=min(windows), longest_60_ms=max(windows),
                  bad_window_starts=bad_starts,
                  nonincreasing_frames=[i for i, d in enumerate(steps, 2) if d <= 0])
    drift = max(abs(t-i*1000/60) for i, t in enumerate(elapsed))
    report.update(observed_span_ms=elapsed[-1], expected_span_ms=round(expected, 3),
                  unique_times=len(set(ticks)), max_phase_error_ms=round(drift, 3),
                  relative_ms=elapsed, repeated_steps=sum(d == 0 for d in steps))
    if min(steps) <= 0:
        notes.append('计时值重复或倒退。请排除屏幕停顿、曝光重叠和重复写帧。')
    if (max(steps) > 32 or drift > 16 or abs(elapsed[-1]-expected) > 16
            or bad_starts):
        notes.append('画面里经过的时间与每秒 60 帧不一致。检查屏幕和相机是否跳帧或变速。')
    report['consistent'] = not notes
    return report


def verify(path, known):
    path = r23.movie.local_path(path)
    before = r23.movie.stamp(path)
    item = r23.inspect(path, known, 160, motion=True)
    need(item['source'] not in ('known_simulator', 'generated_pattern'), '模拟样片不能代替拍摄计时条。')
    count = item['frames']
    need((item.get('fhd_422') or item.get('uhd_422')) and Fraction(item['fps']) == 60 and
         count in FRAME_COUNTS and item['seconds'] == count/60 and item.get('slices') == {'EX': count},
         '请选择 2、5 或 10 秒的 60.000P、10-bit 4:2:2 完整原片。')
    need(item.get('picture_check') == dict(unique=count, repeated=[]), '画面像素存在完全重复的帧。')
    # The timing reader uses only luma. Full 10-bit 4:2:2 pictures were
    # decoded and checked independently above.
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
           '-protocol_whitelist', 'file', '-f', 'mov', '-enable_drefs', '0', '-i', path,
           '-map', '0:V:0', '-vf', 'scale=960:540:flags=area,crop=960:120:0:210',
           '-fps_mode', 'passthrough', '-frames:v', str(count+1), '-pix_fmt', 'gray',
           '-c:v', 'rawvideo', '-threads', '1', '-f', 'rawvideo', '-']
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as p:
        try:
            values = read_frames(p.stdout, count)
        except BaseException:
            p.kill()
            raise
        need(p.wait() == 0, '解码计时条失败。')
    need(r23.movie.stamp(path) == before, '检查期间副本发生变化。')
    return dict(timing(values), sha256=item['sha256'], width=item['width'], height=item['height'],
                container_fps=item['fps'], source_verified=False, camera_playback='unverified')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('movie', type=Path)
    parser.add_argument('--json', action='store_true')
    args = parser.parse_args()
    result = verify(args.movie, r23.movie.simulator_hashes())
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"读到计时条 {result['readable']}/{result['frames']} 帧。")
        if 'observed_span_ms' in result:
            print(f"首帧到末帧共 {result['intervals']} 个间隔，读到 {result['observed_span_ms']} ms，预期约 {result['expected_span_ms']} ms。"
                  f"不同时间值 {result['unique_times']} 个。")
            spans = '、'.join(map(str, result['window_60_ms']))
            print(f"以首帧为起点，每 60 个间隔经过 {spans} ms。相邻两帧的最大间隔为 {result['max_gap_ms']} ms。")
            print(f"逐帧移动起点，共核对 {result['rolling_windows']} 段。每段 60 个间隔用时"
                  f" {result['shortest_60_ms']} 至 {result['longest_60_ms']} ms。")
            if result['bad_window_starts']:
                start = result['bad_window_starts'][0]
                print(f"首个超出容差的区间为第 {start} 至 {start+60} 帧。")
        for key, label in [('unreadable_frames', '读不到计时值'), ('nonincreasing_frames', '计时值未前进')]:
            if result.get(key):
                positions = '、'.join(map(str, result[key][:8]))
                print(f"{label}，先检查第 {positions} 帧。")
        if result['consistent']:
            print('画面里的独立时钟与每秒约 60 帧相符。')
        else:
            print('本次未能确认拍摄速度。', *result['findings'], sep='\n')
        print('屏幕计时无法单独区分 59.94 和 60.000，也无法确认传感器曝光、原片来源或机内回放。')
    return 0 if result['consistent'] else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, TypeError, ValueError, KeyError, ZeroDivisionError, subprocess.SubprocessError) as err:
        sys.exit('未能核对拍摄时间。'+str(err))
