"""Read local MOV copies with ffprobe. A format match never establishes camera origin."""
import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys

HERE = Path(__file__).resolve().parent
RATE = Fraction(30000, 1001)
UHD_RATES = (RATE, Fraction(25), Fraction(24), Fraction(24000, 1001), Fraction(60))
FIELDS = ('stream=index,codec_name,width,height,pix_fmt,field_order,time_base,avg_frame_rate,'
          'duration_ts,nb_frames,bits_per_raw_sample,bit_rate:'
          'frame=stream_index,key_frame,pts,duration,pkt_duration,width,height,pix_fmt,interlaced_frame')
RECORDS = ('record-checks', 'hfr-checks', 'movie-limits', 'movie-422', 'movie-arm422',
           'movie-r23-video', 'movie-r23-menu', 'movie-r23-playback', 'movie-r23-uhd',
           'movie-r23-sixty-initial', 'movie-r23-sixty')


def need(ok, message):
    if not ok:
        raise ValueError(message)


def simulator_hashes():
    """The standalone local kit carries just the hashes, without the source reports."""
    index = HERE/'simulator-movies.txt'
    if index.is_file():
        return set(index.read_text(encoding='ascii').splitlines())
    known = set()
    for name in RECORDS:
        path = HERE.parent/'mac-emulator'/'examples'/(name+'.json')
        report = json.loads(path.read_bytes())
        if name == 'movie-r23-video':
            known.add(report['overflow']['recovery']['movie']['sha256'])
        if name in ('movie-r23-uhd', 'movie-r23-sixty-initial', 'movie-r23-sixty'):
            known.update(report['other_simulator_sha256'])
        if name == 'movie-r23-playback':
            known.update(item['sha256'] for item in report.get('stress', {}).values())
            known.update(item['movie_sha256'] for item in report['high_frame_rate_controls'].values())
            for trial in report.get('split_takes', {}).values():
                known.update(item['sha256'] for item in trial['recordings'])
        for item in report['recordings'].values():
            known.add(item['movie_sha256'] if name == 'hfr-checks' else item['sha256'])
    return known


def shape(fields):
    return int(fields['width']), int(fields['height']), fields['pix_fmt']


def analyze(text):
    stream = first = previous = step = None
    frames = 0
    progressive = True
    uniform = True
    for row in text.splitlines():
        kind, *entries = row.split('|')
        if kind not in ('stream', 'frame'):
            continue
        fields = dict(e.split('=', 1) for e in entries if '=' in e)
        if kind == 'stream':
            need(stream is None, '检测到多条视频轨，请保留原机文件单独核对。')
            stream = fields
            continue
        pts = int(fields['pts'])
        if first is None:
            first = fields
        need(shape(fields) == shape(first) and fields['stream_index'] == first['stream_index'],
             '中途出现视频格式或轨道变化。')
        progressive &= fields.get('interlaced_frame') == '0'
        # Some ffprobe versions omit the frame duration. Always check the
        # decoded presentation timestamps and the complete track duration.
        if previous is not None:
            if step is None:
                step = pts - previous
            uniform &= pts - previous == step
        for key in ('duration', 'pkt_duration'):
            if fields.get(key) not in (None, 'N/A'):
                length = int(fields[key])
                if step is None:
                    step = length
                uniform &= length == step
        previous = pts
        frames += 1
    need(stream and frames and shape(stream) == shape(first)
         and stream['index'] == first['stream_index'], '未读到一致、可解码的视频轨。')
    need(frames == int(stream['nb_frames']), '解码帧数与容器帧数不符。')
    width, height, fmt = shape(stream)
    depth = {'yuv422p10le': 10, 'yuv420p10le': 10, 'yuv422p': 8, 'yuv420p': 8,
             'yuvj420p': 8, 'yuvj422p': 8}.get(fmt)
    declared = stream.get('bits_per_raw_sample')
    if depth and declared not in (None, 'N/A', '0'):
        need(int(declared) == depth, '色深与解码后的像素格式不符。')
    base = Fraction(stream['time_base'])
    avg = Fraction(stream['avg_frame_rate'])
    duration = int(stream['duration_ts'])*base
    need(base > 0 and duration > 0 and avg > 0, '时间信息异常。')
    progressive &= stream.get('field_order') == 'progressive'
    constant = (uniform and frames > 1 and duration == frames/avg and step*base == 1/avg)
    cadence = constant and avg == RATE
    valid = cadence and progressive and stream['codec_name'] == 'h264'
    bitrate = stream.get('bit_rate')
    return dict(source='unverified', width=width, height=height, frames=frames, fps=str(avg),
                video_bps=int(bitrate) if bitrate and bitrate.isdigit() else None,
                first_keyframe={'1': True, '0': False}.get(first.get('key_frame')),
                seconds=round(float(duration), 6), codec=stream['codec_name'], pixel_format=fmt,
                progressive=progressive, constant_fps=constant, regular_2997=cadence,
                fhd_baseline=valid and (width, height) == (1920, 1080) and fmt in ('yuv420p', 'yuvj420p'),
                fhd_422=constant and progressive and avg in (RATE, 60) and stream['codec_name'] == 'h264'
                        and (width, height, fmt) == (1920, 1080, 'yuv422p10le'),
                uhd_422=constant and progressive and avg in UHD_RATES and stream['codec_name'] == 'h264'
                        and (width, height, fmt) == (3840, 2160, 'yuv422p10le'),
                target_format=valid and (width, height, fmt) == (2656, 1494, 'yuv422p10le'))


def local_path(path):
    def check_location(p):
        need(not any(p.is_relative_to(mount) for mount in ('/Volumes', '/dev', '/media', '/mnt', '/run/media')),
             '先把文件拷到电脑内置磁盘，再检查副本。')

    check_location(path.absolute())
    need(not path.is_symlink(), '请使用本机的原始文件副本，勿用符号链接。')
    path = path.resolve(strict=True)
    check_location(path)
    return path


def stamp(path):
    info = path.stat()
    need(stat.S_ISREG(info.st_mode) and info.st_size, '请传入普通视频文件。')
    # Reading an iCloud placeholder can change ctime without changing the file.
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns


def inspect(path, known):
    path = local_path(path)
    need(path.suffix.lower() in ('.mov', '.mp4'), '请传入本机 MOV 或 MP4 副本。')
    before = stamp(path)
    h = hashlib.sha256()
    with path.open('rb') as src:
        for block in iter(lambda: src.read(1 << 20), b''):
            h.update(block)
    # Select video only, without cover images. Do not open external data references.
    probe = subprocess.run(['ffprobe', '-v', 'error', '-err_detect', 'explode', '-protocol_whitelist',
                            'file', '-f', 'mov', '-enable_drefs', '0', '-select_streams', 'V',
                            '-show_entries', FIELDS, '-of', 'compact=p=1:nk=0', path],
                           capture_output=True, text=True)
    need(probe.returncode == 0 and not probe.stderr.strip(), 'FFprobe 解码报错，未通过完整性检查。')
    need(before == stamp(path), '检查期间文件发生变化。')
    result = analyze(probe.stdout)
    result['sha256'] = h.hexdigest()
    if result['sha256'] in known:
        result['source'] = 'known_simulator'
    return result


def summary(item):
    origin = ('已知模拟器样片，不能当作真机结果。' if item['source'] == 'known_simulator'
              else '来源未核实。请保留未转码的原机文件。')
    if item.get('uhd_422'):
        label = '文件格式符合 3840×2160 10-bit 4:2:2。'
    elif item['target_format']:
        label = '文件格式符合 2656×1494 29.97p 10-bit 4:2:2。'
    elif item.get('fhd_422'):
        label = '文件格式符合 1920×1080 10-bit 4:2:2。'
    elif item['fhd_baseline']:
        label = '符合 FHD 29.97p 8-bit 4:2:0 对照规格。没有达到 4:2:2 内录目标。'
    else:
        label = '文件未满足目标规格或精确帧间隔要求。'
    return (f"{origin}\n{label}\n{item['width']}×{item['height']}  {item['fps']} fps  "
            f"{item['codec']}  {item['pixel_format']}  {item['frames']} 帧  {item['seconds']} 秒\n"
            f"SHA-256  {item['sha256']}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--json', action='store_true', help='Emit results without paths or camera metadata')
    parser.add_argument('files', nargs='+', type=Path, help='MOV or MP4 copied to the local disk')
    args = parser.parse_args()
    known = simulator_hashes()
    items = [inspect(p, known) for p in args.files]
    if args.json:
        print(json.dumps(items, indent=2))
    else:
        for p, item in zip(args.files, items):
            print(p.name, summary(item), sep='\n')
        print('仅核对文件格式和帧时序。无法证明机身来源、真实色彩精度或传感器读出。')


if __name__ == '__main__':
    try:
        main()
    except (KeyError, ValueError, OSError, ZeroDivisionError) as exc:
        sys.exit('检查停止。' + str(exc))
