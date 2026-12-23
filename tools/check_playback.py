"""Read a local camera copy completely, then monitor actual AVPlayer output at normal speed."""
import argparse
from array import array
from contextlib import contextmanager
from fractions import Fraction
import json
import math
from pathlib import Path
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import check_camera_movie as movie
import check_r23_video as r23

need = movie.need
PRORES_PATTERN = 'f9f01c134092eae939af84f6b8524c871fdf1ca97f5875296eb323af23de96a4'
LOCAL_MOV = ['-protocol_whitelist', 'file', '-f', 'mov', '-enable_drefs', '0']


def pcm_track(path, media):
    fields = ('stream=index,codec_type,codec_name,channels,bits_per_sample,time_base,start_pts,'
              'duration_ts,sample_rate:packet=pts,duration,size,pos')
    probe = subprocess.run(['ffprobe', '-v', 'error', *LOCAL_MOV, '-select_streams', 'a',
                            '-show_entries', fields, '-of', 'json', path], capture_output=True)
    need(probe.returncode == 0 and not probe.stderr, '音频封装检查出错。')
    info = json.loads(probe.stdout)
    need(len(info['streams']) == 1, '需要一条 PCM 音轨，请保留原片另查。')
    a = info['streams'][0]
    depth = int(a['bits_per_sample'])
    channels, rate = int(a['channels']), int(a['sample_rate'])
    need(depth in (16, 24) and a['codec_name'] in (f'pcm_s{depth}le', f'pcm_s{depth}be')
         and rate == 48000 and channels >= 2, '需要至少双声道、48 kHz 的 16 或 24 位 PCM 音频。')
    need(Fraction(a['time_base']) == Fraction(1, rate) and int(a['start_pts']) == 0,
         '音轨的起点或时间单位有误。')
    cursor, total = 0, path.stat().st_size
    for pkt in info['packets']:
        n, pos = int(pkt['duration']), int(pkt['pos'])
        size = n * channels * (depth // 8)
        need(n > 0 and int(pkt['pts']) == cursor and size == int(pkt['size'])
             and 0 <= pos <= total - size, '音轨有断点、短包或截断。')
        cursor += n
    skew = abs(cursor - media['frames'] * rate / Fraction(media['fps']))
    need(cursor == int(a['duration_ts']) and skew <= 1, '音视频长度不一致，未通过完整性检查。')
    return dict(samples_per_channel=cursor, channels=channels, sample_rate=rate, depth=depth)


def audio_stats(source, channels, samples):
    """Read every signed PCM slot, measuring peaks and exact zero runs on each channel."""
    frame = channels*4
    peaks, count, tail = [0]*channels, 0, b''
    leading, trailing = [0]*channels, [0]*channels
    for chunk in iter(lambda: source.read(262144), b''):
        data = tail + chunk
        stop = len(data)//frame*frame
        tail = data[stop:]
        if not stop:
            continue
        slots = array('i', data[:stop])
        if sys.byteorder != 'little':
            slots.byteswap()
        for i in range(channels):
            stream = slots[i::channels]
            peak = max(abs(min(stream)), abs(max(stream)))
            if peak:
                wire = stream.tobytes()
                if not peaks[i]:
                    leading[i] += (len(wire)-len(wire.lstrip(b'\0')))//4
                trailing[i] = (len(wire)-len(wire.rstrip(b'\0')))//4
                peaks[i] = max(peaks[i], peak)
            else:
                if not peaks[i]:
                    leading[i] += len(stream)
                trailing[i] += len(stream)
        count += stop//frame
    need(not tail and count == samples, '音频解码样本不完整。')
    return dict(leading_zero_samples=leading, trailing_zero_samples=trailing,
                non_silent=any(peaks), active_channels=[i+1 for i, x in enumerate(peaks) if x],
                peaks_dbfs=[round(20*math.log10(x/(1 << 31)), 2) if x else None for x in peaks])


def read_media(path, known):
    path = movie.local_path(path)
    before = movie.stamp(path)
    item = movie.inspect(path, known)
    if item['sha256'] == PRORES_PATTERN:
        item['source'] = 'generated_pattern'
    need(item['constant_fps'] and item['first_keyframe'] and item['progressive'],
         '需要首帧可独立解码、逐行、固定帧率的原始录像。')
    need(item['codec'] in ('h264', 'prores'), '当前只验收 H.264 和 ProRes。')
    pcm = pcm_track(path, item)
    # Reopen with a strict decoder. Deliver the entire video to a null sink.
    # Count decoded PCM bytes and test silence without writing or playing audio.
    cmd = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-err_detect', 'explode',
           *LOCAL_MOV, '-i', path, '-map', '0:V:0', '-fps_mode', 'passthrough', '-f', 'null', '-',
           '-map', '0:a:0', '-c:a', 'pcm_s32le', '-f', 's32le', 'pipe:1']
    with subprocess.Popen(cmd, stdout=subprocess.PIPE) as proc:
        pcm.update(audio_stats(proc.stdout, pcm['channels'], pcm['samples_per_channel']))
        need(proc.wait() == 0, 'FFmpeg 全片解码出错。')
    item['pcm'] = pcm
    if item['target_format'] or item['fhd_422'] or item.get('uhd_422'):
        # Accept other 4:2:2 recorders without treating them as R23 files.
        # A matching R23 header must pass every packet and timecode check.
        avcc = subprocess.check_output(['ffprobe', '-v', 'error', *LOCAL_MOV,
                                        '-select_streams', 'V', '-show_data_hash', 'sha256',
                                        '-show_entries', 'stream=extradata_hash', '-of', 'json', path])
        digest = json.loads(avcc)['streams'][0].get('extradata_hash')
        if digest in (r23.AVCC_HASH, r23.FHD_AVCC_HASH, r23.FHD60_AVCC_HASH, *r23.UHD_AVCC.values()):
            item.update(r23.analyze_packets(path, item))
            r23.identify_uhd_chart(path, item)
    item['camera_playback'] = 'unverified'
    need(movie.stamp(path) == before, '检查期间副本发生变化。')
    return item


@contextmanager
def player():
    with TemporaryDirectory() as directory:
        exe = Path(directory)/'play_movie'
        subprocess.run(['swiftc', '-O', '-parse-as-library', HERE/'play_movie.swift',
                        '-o', exe], check=True, timeout=120)
        yield exe


def check(path, known, exe):
    path = movie.local_path(path)
    before = movie.stamp(path)
    result = read_media(path, known)
    played = subprocess.run([exe, path], capture_output=True, timeout=30 + 1.1 * result['seconds'])
    playback = json.loads(played.stdout)
    need(movie.stamp(path) == before, '播放期间副本发生变化。')
    if playback.get('passed'):
        need(played.returncode == 0 and playback['reached_end'] and playback['seek_resumed']
             and playback['stalls'] == 0 and abs(playback['duration'] - result['seconds']) < 0.001,
             '播放器时长或结束状态与已解码视频不符。')
    result['playback'] = playback
    return result


def has_stereo(pcm):
    """Look for signal on L and R. Other recorder channels may be unused."""
    return {1, 2}.issubset(pcm.get('active_channels', []))


def full_422(item):
    """A file gate only. It cannot establish origin or camera playback."""
    return (item['pixel_format'] == 'yuv422p10le' and item['progressive'] and item['constant_fps']
            and item['first_keyframe'] and item['playback']['passed']
            and item['playback']['sampled_frames'] == item['frames']
            and ('slices' not in item or not item['slices'] or item['slices'] == {'EX': item['frames']}))


def check_pair(items, labels, notes):
    """Common file checks only. Neither device playback nor provenance is visible here."""
    if any(x['source'] in ('known_simulator', 'generated_pattern') for x in items):
        notes.append('包含已知模拟样片，请改用相机写出的原始文件。')
    for label, item in zip(labels, items):
        if not item['pcm']['non_silent']:
            notes.append(label + '整条音轨静音，请在有声音的场景中复测。')
        elif not has_stereo(item['pcm']):
            notes.append(label + '未同时检测到左右声道信号，请检查录音设置并试听。')
        screen = item['playback']
        if not screen['passed'] or screen['sampled_frames'] != item['frames']:
            notes.append(label + '未采集到完整的 Mac 回放，请保留原片并在系统空闲时复验。')
        if screen.get('changed_samples') == 0:
            notes.append(label + '未观察到画面变化，请拍摄移动物体以排除冻结。')


def dual_pair(items):
    """Compare the two files from the FHD 29.97p simultaneous recording test."""
    need(len(items) == 2, '需要机内 SD 和 HDMI 外录各一份原片。')
    sd, master = items
    notes = []
    if not sd['fhd_baseline']:
        notes.append('第一段应为机内 FHD 29.97P H.264 8-bit 4:2:0 对照。')
    if (not master['regular_2997'] or (master['width'], master['height']) != (1920, 1080)
            or master['codec'] not in ('prores', 'h264') or not full_422(master)):
        notes.append('第二段未通过 FHD 29.97P 10-bit 4:2:2 主文件检查，请核对外录信号与格式。')
    if master.get('slices') or sd['sha256'] == master['sha256']:
        notes.append('请分开选择 SD 原片和外录机直接写出的主文件。')
    check_pair(items, ('SD 原片', '外录主文件'), notes)
    return dict(files_ready=not notes, findings=notes, camera_playback='unverified',
                source_verified=False, sync_verified=False, files=items,
                master_minus_sd_ms=round(1000*(master['seconds']-sd['seconds']), 3))


def field_pair(items, fhd, uhd=False, *, sixty=False):
    """A first field trial needs a real control, complete full-detail frames and PCM."""
    need(len(items) == 2, '首轮验收需要两段原片。')
    take = items[1]
    if take.get('uhd_422' if uhd else 'fhd_422' if fhd else 'target_format'):
        need(take.get('slices') and 'peak_video_bytes' in take, '第二段不符合 R23 的编码头和画面布局。')
    trial = r23.first_trial(items, fhd=fhd, uhd=uhd, sixty=sixty)
    notes = trial['findings']
    check_pair(items, ('对照', '试录'), notes)
    # The R23 start-time regression leaves exactly 160 muted stereo slots.
    # A field clip cannot tell us what was present at the microphone.
    if take['pcm'].get('leading_zero_samples') == [160, 160]:
        notes.append('试录开头两声道各有 160 个连续零值。请在开录前就有持续声音的条件下复查。')
    if not uhd and set(take.get('slices', {})) - {'EX'}:
        notes.append('试录含中心预览。按全画面要求不通过。')
    return dict(files_ready=not notes, findings=notes, camera_playback='unverified',
                source_verified=False, files=items)


def summary(item):
    p, pcm = item['playback'], item['pcm']
    if item['source'] == 'known_simulator':
        origin = '已知模拟片。'
    elif item['source'] == 'generated_pattern':
        origin = '本机生成的 ProRes 测试图与测试音，未经过 HDMI。'
    else:
        origin = '来源未核实。'
    lines = [f"{item['width']}×{item['height']}  {item['fps']}p  {item['codec']}  {item['pixel_format']}",
             f"全片解码通过，共 {item['frames']} 帧。{origin}",
             f"PCM {pcm['depth']} 位，{pcm['channels']} 声道，每声道 {pcm['samples_per_channel']} 个样本。" +
             ('含非零样本，仍需听检。' if pcm['non_silent'] else '整轨静音。')]
    if 'simulator_chart' in item:
        lines.append(r23.chart_summary(item['simulator_chart']))
    if 'peaks_dbfs' in pcm:
        peaks = ['静音' if x is None else f'{x:g} dBFS' for x in pcm['peaks_dbfs']]
        lines.append('各声道峰值为 ' + '、'.join(peaks) + '。')
    if pcm['non_silent'] and not has_stereo(pcm):
        lines.append('左右两路未同时检测到信号，请核实录音设置。')
    if pcm['non_silent'] and 'leading_zero_samples' in pcm:
        for label, key in (('开头', 'leading_zero_samples'), ('结尾', 'trailing_zero_samples')):
            runs = pcm[key][:2]
            if max(runs) >= 48:
                times = [f'{n} 个样本（{n/48:.2f} ms）' for n in runs]
                lines.append(label + '连续零值，左、右分别为 ' + '、'.join(times) +
                             '。请结合现场声音听检。')
    if p['passed']:
        lines.append(f"Mac 已播至结尾并跳回中段续播。读取到 {p['sampled_frames']} 帧显示输出。")
        if not p['changed_samples']:
            lines.append('采样点未变化，请核实静帧或画面冻结。')
    else:
        lines.append('Mac 实时播放未通过。请保留原片。')
    if set(item.get('slices', {})) - {'EX'}:
        lines.append('含中心预览帧，外围已损失细节。仅供诊断。')
    elif full_422(item):
        lines.append('通过 10-bit 4:2:2 文件和 Mac 播放检查。')
    if p['passed'] and p['sampled_frames'] != item['frames']:
        lines.append('本次实时播放未采到每帧，建议在系统空闲时重验。')
    lines.append('机身回放、原始采样精度和实录稳定性均须另验。')
    return '\n'.join(lines)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('files', type=Path, nargs='+')
    parser.add_argument('--json', action='store_true')
    parser.add_argument('--require-422', action='store_true', help='Reject 4:2:0, 8-bit and center previews')
    parser.add_argument('--require-audio', action='store_true', help='Require signal on both of the first two PCM channels')
    parser.add_argument('--trial', choices=('fhd', '2656', 'uhd', 'fhd60', 'uhd60', 'hdmi'),
                        help='FHD control then 2s trial (60p 160 Mbps, 29.97p 80 Mbps), or SD then HDMI')
    args = parser.parse_args()
    if args.trial and (len(args.files) != 2 or args.require_422 or args.require_audio):
        parser.error('首轮已包含对照、4:2:2 和音频检查，请只选两段原片。')
    dual = args.trial == 'hdmi'
    labels = ('第一段 · SD 原片', '第二段 · HDMI 主文件') if dual else (
        '第一段 · 原厂 FHD 对照', '第二段 · 试录')
    known = movie.simulator_hashes()
    items = []
    with player() as exe:
        for path in args.files:
            item = check(path, known, exe)
            if args.trial and not dual and item.get('slices'):
                before = movie.stamp(path)
                item['center'] = r23.measure_center(path, item['frames'])
                if args.trial.endswith('60') and Fraction(item['fps']) == 60:
                    item['picture_check'] = r23.picture_check(path, item)
                need(movie.stamp(path) == before, '信号检查期间副本发生变化。')
            items.append(item)
            if not args.json:
                if args.trial:
                    print('\n' + labels[len(items)-1])
                print(summary(item), flush=True)
                if 'center' in item:
                    print(r23.center_summary(item['center']), flush=True)
    if args.trial:
        report = dual_pair(items) if dual else field_pair(
            items, args.trial.startswith('fhd'), args.trial.startswith('uhd'), sixty=args.trial.endswith('60'))
        if args.json:
            print(json.dumps(report, indent=2, ensure_ascii=False))
        elif dual and report['files_ready']:
            print(f"\n两份文件通过。外录时长减 SD 时长为 {report['master_minus_sd_ms']:+g} ms。"
                  "请分别在相机和外录机上回看，按拍手声核对内容、首尾和同步。文件检查无法确认来源和同步。")
        elif report['files_ready']:
            print('\n首轮文件通过。请另行核实机身即录即放、重启回放、声音和画面细节。')
        else:
            print('\n首轮未通过。', *report['findings'], sep='\n')
        return 0 if report['files_ready'] else 2
    if args.json:
        print(json.dumps(items, indent=2, ensure_ascii=False))
    return 0 if all(i['playback']['passed'] and (not args.require_422 or full_422(i))
                    and (not args.require_audio or has_stereo(i['pcm'])) for i in items) else 2


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (ValueError, KeyError, TypeError, OSError, ZeroDivisionError, subprocess.SubprocessError) as err:
        sys.exit('未通过检查。' + str(err))
