"""Compare local STD and 8T MOV copies without assuming their origin or film mode."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import sys
from tempfile import NamedTemporaryFile

sys.path.insert(0, str(Path(__file__).resolve().parent))
import check_camera_movie as movie


def folder_inputs(root):
    root = movie.local_path(root)
    paths = []
    for role in ('01-STD', '02-8T'):
        folder = movie.local_path(root/role)
        choices = [p for p in folder.iterdir() if not p.name.startswith('.') and p.suffix.lower() == '.mov']
        movie.need(len(choices) == 1, f'{role} 需要一段原始 MOV，当前找到 {len(choices)} 段。')
        p = movie.local_path(choices[0])
        movie.need(p.is_file(), f'{role} 请放入普通 MOV 文件。')
        paths.append(p)
    return paths


def pixel_summary(text, expected):
    """Hash ordered frame digests. Container tags, audio and timestamps are excluded."""
    sequence = hashlib.sha256()
    frames = duplicates = 0
    previous = None
    for line in text.splitlines():
        if line.startswith('#') or not line.strip():
            continue
        fields = [s.strip() for s in line.split(',')]
        movie.need(len(fields) == 6 and fields[0] == '0' and len(fields[-1]) == 64,
                   '无法读取解码帧摘要。')
        digest = bytes.fromhex(fields[-1])
        movie.need(len(digest) == 32, '解码帧摘要不完整。')
        sequence.update(digest)
        duplicates += digest == previous
        previous = digest
        frames += 1
    movie.need(frames == expected and frames > 0, '两次解码的帧数不一致。')
    return dict(frame_sequence_sha256=sequence.hexdigest(), adjacent_duplicates=duplicates)


def inspect_clip(path, known):
    item = movie.inspect(path, known)
    source = ['-protocol_whitelist', 'file', '-f', 'mov', '-enable_drefs', '0']
    # No resampling, rotation, color conversion or timestamp-based frame duplication.
    frames = subprocess.run(['ffmpeg', '-nostdin', '-v', 'error', '-xerror', *source,
                             '-noautorotate', '-i', path, '-map', '0:V:0', '-fps_mode', 'passthrough',
                             '-pix_fmt', '+', '-c:v', 'rawvideo', '-threads', '1',
                             '-f', 'framehash', '-hash', 'sha256', '-'], capture_output=True, text=True)
    movie.need(frames.returncode == 0 and not frames.stderr.strip(), 'FFmpeg 无法按原像素格式核对画面。')
    item.update(pixel_summary(frames.stdout, item['frames']))
    audio = subprocess.run(['ffprobe', '-v', 'error', *source, '-select_streams', 'a', '-show_entries',
                            'stream=codec_name,sample_rate,channels,duration', '-of', 'json', path],
                           capture_output=True, text=True)
    movie.need(audio.returncode == 0 and not audio.stderr.strip(), '音轨信息读取失败。')
    item['audio'] = []
    for stream in json.loads(audio.stdout)['streams']:
        rate = stream.get('sample_rate', '')
        item['audio'].append(dict(codec=stream.get('codec_name'), channels=stream.get('channels'),
                                  sample_rate=int(rate) if rate.isdigit() else None,
                                  seconds=float(stream['duration']) if 'duration' in stream else None))
    return item


def compare(std, eight, known):
    paths = [movie.local_path(p) for p in (std, eight)]
    before = [movie.stamp(p) for p in paths]
    items = {}
    for role, path in zip(('STD', '8T'), paths):
        try:
            items[role] = inspect_clip(path, known)
        except ValueError as exc:
            raise ValueError(f'{role} 检查失败。{exc}') from exc
    movie.need(before == [movie.stamp(p) for p in paths], '检查期间文件发生变化。')
    a, b = items['STD'], items['8T']
    same_shape = all(a[k] == b[k] for k in ('width', 'height', 'pixel_format'))
    return dict(items, contains_known_simulator=any(i['source'] == 'known_simulator' for i in items.values()),
                same_file_bytes=a['sha256'] == b['sha256'],
                same_video_format=same_shape and all(a[k] == b[k] for k in ('codec', 'fps', 'progressive')),
                same_decoded_video=same_shape and a['frame_sequence_sha256'] == b['frame_sequence_sha256'])


def summary(data):
    lines = ['GFX50S II · STD 与 8T 对照', '模式名称由文件位置指定，工具没有识别机身设置。']
    if data['contains_known_simulator']:
        lines.append('含已知模拟器样片，不能作为真机对照。')
    if data['same_file_bytes']:
        lines.append('两份文件完全相同，请确认是否重复拷贝。')
    elif data['same_decoded_video']:
        lines.append('两个文件不同，但逐帧解码画面完全相同，请核实是否使用同一素材。')
    elif not data['same_video_format']:
        lines.append('视频格式或标称帧率不同，请核对机内录像设置。')
    else:
        lines.append('两段视频格式相同，画面序列有差异。单凭差异不能证明 8T 生效。')
    for role in ('STD', '8T'):
        item = data[role]
        lines.extend(['', f'【{role}】', movie.summary(item)])
        start = {True: '是关键帧', False: '未标为关键帧', None: '关键帧标志不明'}[item['first_keyframe']]
        cadence = '符合' if item['regular_2997'] else '未通过'
        scan = '逐行标志一致' if item['progressive'] else '未确认全程逐行'
        lines.append(f'首帧{start}。29.97 帧/秒时序{cadence}。{scan}。')
        if item['video_bps']:
            lines.append(f"视频轨平均码率约 {item['video_bps']/1e6:.2f} Mbps")
        lines.append(f"相邻两帧画面完全相同 {item['adjacent_duplicates']} 次，静止场景也可能重复。")
        if not item['audio']:
            lines.append('未发现音轨。')
        for audio in item['audio']:
            lines.append(f"音轨 {audio['codec'] or '?'}  {audio['sample_rate'] or '?'} Hz  "
                         f"{audio['channels'] or '?'} 声道  {audio['seconds'] if audio['seconds'] is not None else '?'} 秒")
    lines.extend(['', '检查不证明机内来源、有效位深、8T 效果或声音正常。请另记机内停录和回放结果。'])
    return '\n'.join(lines)


def save_report(folder, text):
    with NamedTemporaryFile('w', dir=movie.local_path(folder), prefix='MOV对照-', suffix='.txt',
                            delete=False, encoding='utf-8') as f:
        f.write(text+'\n')
        return Path(f.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('clips', nargs='*', type=Path, help='First STD, then 8T')
    parser.add_argument('--folder', type=Path, help='Local folder containing 01-STD and 02-8T')
    parser.add_argument('--json', action='store_true', help='Print path-free JSON')
    parser.add_argument('--save', action='store_true', help='Create a new text report in --folder')
    args = parser.parse_args()
    if args.folder and not args.clips:
        paths = folder_inputs(args.folder)
    elif not args.folder and len(args.clips) == 2 and not args.save:
        paths = args.clips
    else:
        parser.error('请依次给出 STD、8T 两个文件，或用 --folder 指定对照目录。--save 仅适用于目录。')
    data = compare(*paths, movie.simulator_hashes())
    report = summary(data)
    if args.save:
        saved = save_report(args.folder, report)
        print('对照报告已保存在目录中。'+saved.name, file=sys.stderr)
    print(json.dumps(data, indent=2) if args.json else report)


if __name__ == '__main__':
    try:
        main()
    except (KeyError, ValueError, OSError, ZeroDivisionError) as exc:
        sys.exit('检查停止。' + str(exc))
