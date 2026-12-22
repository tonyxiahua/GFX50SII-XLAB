"""Read-only validation of native GFX50S II simulator MOV files."""
import argparse
from fractions import Fraction
import json
from pathlib import Path
import struct
import subprocess
import sys

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from images import local, need
from movie_geometry import FHD, SIZES, level_for
from movie_profile import RATES, max_seconds


# At 216, 420 and 512 KiB per frame including headroom, leave room for
# stereo PCM and the MOV tables inside the virtual card reader's 256 MiB cap.
GRAIN_FRAMES = {512: 1200, 768: 600, 848: 480}


def validate_grain(side, size, fps, frames, numbered):
    if not side:
        return
    need(numbered and size == '3840x2160' and fps in ('60', '64'),
         'Grain requires --frame-id --size 3840x2160 and --fps 60 or 64')
    need(side in GRAIN_FRAMES and (fps == '60' or side == 512), 'Unsupported grain size')
    need(int(fps) <= frames <= GRAIN_FRAMES[side],
         f'For {side} pixels of grain use up to {GRAIN_FRAMES[side]} frames')


def grain_row(sequence):
    """Reference first 64 Y samples of the MOVDC xorshift32 patch."""
    state = ((sequence + 1) * 2654435761) & 0xffffffff
    row = bytearray()
    for _ in range(32):
        state ^= (state << 13) & 0xffffffff
        state ^= state >> 17
        state ^= (state << 5) & 0xffffffff
        row.extend((16 + (state & 65535) * 220 // 65536, 16 + (state >> 16) * 220 // 65536))
    return bytes(row)


def check_grain(luma, frames, first):
    """Allow quantization but reject static noise or the wrong DMA sequence."""
    need(len(luma) == frames * 64 and frames > 0, 'Truncated grain samples')
    worst = 0
    for i in range(frames):
        row = luma[i * 64:(i + 1) * 64]
        error = sum(abs(x - y) for x, y in zip(row, grain_row(first + i))) / 64
        need(error <= 12, f'Wrong grain pattern at picture {i + 1}')
        worst = max(worst, error)
    return worst


def check_packets(video, audio, packets, fps, encoded):
    """Validate the MOV sample tables before any decoder rounds timestamps."""
    duration = Fraction(encoded, 1) / fps
    for stream, clock, expected in [(video, fps, encoded), (audio, 48000, duration * 48000)]:
        step = Fraction(stream['time_base'])
        need(int(stream['nb_frames']) == expected, 'MOV sample count mismatch')
        need(int(stream['duration_ts']) * step == duration, 'Incorrect MOV track duration')
        end = 0
        for packet in packets:
            if packet['stream_index'] != stream['index']:
                continue
            n = packet['duration']
            need(packet['pts'] == packet['dts'] == end and n > 0, 'MOV timestamp gap or overlap')
            if stream is video:
                need(n * step * clock == 1, 'Incorrect video packet interval')
            end += n
        need(end * step == duration, 'Incomplete MOV packet timeline')


def timecode_format(fps):
    # Only the native 59.94 profile reuses a label on two successive frames.
    rate = RATES[fps]
    if rate.denominator == 1001:
        return 3, rate.numerator, 1001, 30
    return 2, int(rate) * 1000, 1000, int(rate)


def check_timecode(data, stream, packets, fps, encoded, first_label=0):
    """A correct track duration can still conceal an incorrectly paced counter."""
    rate = RATES[fps]
    _, scale, ticks, base = timecode_format(fps)
    need(Fraction(stream['avg_frame_rate']) == rate and
         Fraction(stream['time_base']) == Fraction(1, scale) and
         int(stream['duration_ts']) == ticks * encoded and
         int(stream['nb_frames']) == encoded, 'Incorrect movie timecode')
    n = 0
    for packet in packets:
        if packet['stream_index'] != stream['index']:
            continue
        pos = int(packet['pos'])
        need(packet['pts'] == packet['dts'] == n * ticks and packet['duration'] == ticks,
             'Timecode discontinuity')
        need(int(packet['size']) == 4 and 0 <= pos <= len(data) - 4, 'Invalid timecode sample')
        label = struct.unpack_from('>I', data, pos)[0]
        need(label == first_label + n * base // round(rate),
             'Incorrect timecode label at frame ' + str(n+1))
        n += 1
    need(n == encoded, 'Timecode sample count mismatch')
    return base


def check_headers(data, duration, fps=None, dimensions=None):
    """Check version-zero QuickTime durations that demuxers can silently shorten."""
    def atoms(view, tag):
        result = []
        while view:
            need(len(view) >= 8, 'Truncated MOV atom header')
            size, kind = struct.unpack_from('>I4s', view)
            offset = 8
            if size == 1:
                need(len(view) >= 16, 'Truncated extended MOV atom header')
                size = struct.unpack_from('>Q', view, 8)[0]
                offset = 16
            need(offset <= size <= len(view), 'Invalid MOV atom size')
            if kind == tag:
                result.append(view[offset:size])
            view = view[size:]
        return result

    def one(view, tag):
        found = atoms(view, tag)
        need(len(found) == 1, 'Expected one ' + tag.decode('ascii') + ' atom')
        return found[0]

    def timing(view, tag):
        h = one(view, tag)
        need(len(h) >= 20 and h[0] == 0, 'Unsupported MOV time header')
        scale, ticks = struct.unpack_from('>II', h, 12)
        need(scale and ticks == scale * duration, 'Incorrect MOV header duration')
        return ticks

    movie = one(memoryview(data), b'moov')
    total = timing(movie, b'mvhd')
    tracks = atoms(movie, b'trak')
    need(len(tracks) == 3, 'Expected video, PCM and timecode')
    descriptions = []
    pictures = []
    for track in tracks:
        h = one(track, b'tkhd')
        need(len(h) >= 24 and h[0] == 0 and struct.unpack_from('>I', h, 20)[0] == total,
             'Incorrect track duration')
        media = one(track, b'mdia')
        timing(media, b'mdhd')
        if fps is not None:
            desc = one(one(one(media, b'minf'), b'stbl'), b'stsd')
            if desc[12:16] == b'tmcd':
                descriptions.append(desc[24:])
            if dimensions and desc[12:16] == b'avc1':
                need(len(desc) >= 44 and len(h) >= 84, 'Truncated video dimensions')
                pictures.append(struct.unpack_from('>HH', desc, 40))
                need(struct.unpack_from('>II', h, 76) == tuple(n << 16 for n in dimensions),
                     'Wrong MOV display size')
        for edits in atoms(track, b'edts'):
            edit = one(edits, b'elst')
            need(edit == struct.pack('>5I', 0, 1, total, 0, 65536), 'Unexpected MOV edit list')
    if fps is not None:
        expected = struct.pack('>4IBB', 0, *timecode_format(fps), 0)
        need(descriptions == [expected], 'Unexpected timecode description')
    if dimensions:
        need(pictures == [dimensions], 'Wrong AVC sample dimensions')


def check_bars(rgb, frames):
    """Reject even one blank/green frame, including a bad first DMA buffer."""
    size = 32 * 18 * 3
    need(len(rgb) == size * frames, 'Short decoded colour sequence')
    for i in range(frames):
        row = rgb[i*size+96:i*size+192]
        for col, channel in ((12, 1), (20, 0), (24, 2)):
            # Test the central two pixels of each primary bar. A narrow moving
            # stripe may partially cover either sample.
            pixels = (row[x*3:x*3+3] for x in (col+1, col+2))
            need(any(p[channel] > 150 and sum(p) - p[channel] < 160 for p in pixels),
                 'Missing test bars at decoded frame ' + str(i + 1))


def check_frame_ids(tiles, frames):
    """Read the five 3x5 digits from decoded DMA charts, including blank columns."""
    glyphs = ['75557', '26227', '71747', '71717', '55711',
              '74717', '74757', '71111', '75757', '75717']
    need(len(tiles) == frames * 100 and frames > 0, 'Incomplete frame IDs')
    first = None
    for n in range(frames):
        tile = tiles[n*100:(n+1)*100]
        need(all(v < 70 or v > 180 for v in tile), 'Ambiguous frame ID')
        number = 0
        for x in range(0, 20, 4):
            glyph = ''
            for pos in range(x, 100, 20):
                a, b, c, gap = tile[pos:pos+4]
                need(gap < 70, 'Missing frame ID separator')
                glyph += str(4 * (a > 180) + 2 * (b > 180) + (c > 180))
            need(glyph in glyphs, 'Unreadable frame ID at frame ' + str(n+1))
            number = 10 * number + glyphs.index(glyph)
        if first is None:
            first = number
        need(number == first + n, 'Non-contiguous DMA ID at frame ' + str(n+1))
    return first, first + frames - 1


def check_detail(tiles, frames):
    """Validate alternating one-pixel columns and rows near the far corner."""
    need(len(tiles) == frames * 1024 and frames > 0, 'Incomplete line-pair chart')
    classes = bytes(0 if v < 70 else 1 if v > 180 else 2 for v in range(256))
    pattern = b''.join(bytes([0, 1] * 8 + [y % 2] * 16) for y in range(32))
    for i in range(frames):
        need(tiles[i*1024:(i+1)*1024].translate(classes) == pattern,
             'Lost line pairs at decoded frame ' + str(i+1))


def check_motion(luma, frames, first_id=None, width=1920):
    """The white stripe advances one 8-pixel step per DMA across the chart."""
    size, cycle = width * 4, width // 8
    need(len(luma) == size * frames and frames > 1, 'Incomplete motion check')
    last = None
    for index in range(frames):
        offset = index * size
        # The leftmost bar is white. Read its portion in the dark end of the
        # lower ramp, and the rest in the non-white part of the upper bars.
        bottom = offset + 3 * width
        row = luma[bottom:bottom+cycle] + luma[offset+cycle:offset+width]
        stripe = [x for x, value in enumerate(row) if value > 206]
        need(7 <= len(stripe) <= 17 and stripe[-1] - stripe[0] <= 16,
             'Missing or ambiguous motion marker at frame ' + str(index + 1))
        position = round((stripe[-1] - 7) / 8)
        if first_id is not None:
            need(position == (first_id + index) % cycle, 'DMA ID and stripe disagree')
        need(last is None or position == (last + 1) % cycle,
             'Repeated or skipped DMA image at frame ' + str(index + 1))
        last = position
    return frames - 1


def inspect_clip(path, encoded, fps='29.97', frame_id=False, size=FHD, grain_side=0, first_label=0):
    """Decode both streams and check display order, duration and picture changes."""
    level = level_for(size, fps)
    validate_grain(grain_side, size, fps, encoded, frame_id)
    w, h = SIZES[size]
    path = Path(path)
    result = subprocess.check_output([
        'ffprobe', '-v', 'error', '-show_streams', '-show_packets',
        '-show_entries', 'stream:packet=stream_index,pts,dts,duration,pos,size', '-of', 'json', path])
    probe = json.loads(result)
    video = [s for s in probe['streams'] if s['codec_type'] == 'video']
    audio = [s for s in probe['streams'] if s['codec_type'] == 'audio']
    need(len(video) == len(audio) == 1, 'Expected video and audio tracks')
    v, a = video[0], audio[0]
    need(v['codec_name'] == 'h264' and v.get('pix_fmt') == 'yuv420p' and
         (v['width'], v['height']) == (w, h),
         'Unexpected video format')
    rate = RATES[fps]
    data = path.read_bytes()
    check_headers(data, Fraction(encoded, 1) / rate, fps, (w, h))
    need(Fraction(v['avg_frame_rate']) == Fraction(v['r_frame_rate']) == rate,
         'Unexpected frame rate')
    need(v['level'] == level, 'Unexpected H.264 level')
    timecode = [s for s in probe['streams'] if s.get('codec_tag_string') == 'tmcd']
    need(len(timecode) == 1, 'Missing or ambiguous timecode track')
    base = check_timecode(data, timecode[0], probe['packets'], fps, encoded, first_label)
    del data
    need(a['codec_name'] == 'pcm_s24le' and a['channels'] == 2 and a['sample_rate'] == '48000',
         'Unexpected audio format')
    check_packets(v, a, probe['packets'], rate, encoded)
    result = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path,
        '-map', '0:v:0', '-fps_mode', 'passthrough', '-f', 'framemd5', '-',
        '-map', '0:a:0', '-f', 'null', '-'], text=True)
    frames = [line.split(',') for line in result.splitlines() if line and not line.startswith('#')]
    pts = [int(row[2]) for row in frames]
    need(30 <= len(frames) == int(v['nb_frames']) == encoded, 'Frame counts disagree')
    need(pts == list(range(len(frames))), 'Non-contiguous video timestamps')
    unique = len({row[-1].strip() for row in frames})
    need(unique > 1, 'Decoded movie has no motion')
    pixels = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path, '-map', '0:v:0',
        '-vf', 'scale=32:18:flags=area', '-fps_mode', 'passthrough',
        '-pix_fmt', 'rgb24', '-f', 'rawvideo', '-'])
    check_bars(pixels, len(frames))
    luma = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path, '-map', '0:v:0',
        '-vf', f'extractplanes=y,scale={w}:4:flags=neighbor', '-fps_mode', 'passthrough',
        '-f', 'rawvideo', '-'])
    numbers = {}
    if frame_id:
        tiles = subprocess.check_output([
            'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path, '-map', '0:v:0',
            '-vf', f'crop=320:80:{w-408}:{h-144},extractplanes=y,scale=20:5:flags=area',
            '-fps_mode', 'passthrough', '-f', 'rawvideo', '-'])
        first, last = check_frame_ids(tiles, encoded)
        need(unique == encoded, 'Expected a distinct image for each numbered frame')
        numbers.update(first_dma_id=first, last_dma_id=last)
    transitions = check_motion(luma, len(frames), numbers.get('first_dma_id'), w)
    if size != FHD:
        detail = subprocess.check_output([
            'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path, '-map', '0:v:0',
            '-vf', f'crop=32:32:{w-64}:{h-48},extractplanes=y',
            '-fps_mode', 'passthrough', '-f', 'rawvideo', '-'])
        check_detail(detail, encoded)
        numbers['detail_frames'] = encoded
    if grain_side:
        grain = subprocess.check_output([
            'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path, '-map', '0:v:0',
            '-vf', f'extractplanes=y,crop=64:1:{(w-grain_side)//2}:{h//4}',
            '-fps_mode', 'passthrough', '-f', 'rawvideo', '-'])
        sizes = [int(p['size']) for p in probe['packets'] if p['stream_index'] == v['index']]
        hz = int(rate)
        peak = max(sum(sizes[i:i+hz]) for i in range(encoded - hz + 1)) * 8
        need(peak <= 240000000, 'Video exceeds the 240 Mbps test budget')
        numbers.update(grain_side=grain_side, grain_frames=encoded,
                       max_grain_mae=check_grain(grain, encoded, numbers['first_dma_id']),
                       largest_video_sample_bytes=max(sizes), peak_one_second_bps=peak)
    samples = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-i', path, '-map', '0:a:0',
        '-f', 's24le', '-'])
    need(len(samples) == int(a['nb_frames']) * 6 and not any(samples),
         'Expected a complete silent audio track')
    digest = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-i', path, '-map', '0:v:0',
        '-c', 'copy', '-f', 'hash', '-hash', 'sha256', '-'], text=True).strip()
    need(digest.startswith('SHA256='), 'Missing video payload hash')
    return dict(width=v['width'], height=v['height'], codec=v['codec_name'],
                h264_level=v['level'], motion_steps=transitions, timecode_base=base,
                timecode_samples=encoded, first_timecode_label=first_label,
                timecode_drop_frame=rate.denominator == 1001,
                video_payload_sha256=digest[7:],
                fps=v['avg_frame_rate'], video_seconds=float(v['duration']),
                video_bps=int(v['bit_rate']), decoded_frames=len(frames), unique_frames=unique,
                bars_passed=len(frames), silent_samples_per_channel=len(samples) // 6,
                audio_codec=a['codec_name'], channels=a['channels'], sample_rate=int(a['sample_rate']),
                audio_seconds=float(a['duration']), **numbers)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path, help='Unmodified simulator test chart MOV')
    parser.add_argument('--fps', choices=RATES, required=True)
    parser.add_argument('--size', choices=SIZES, default=FHD)
    parser.add_argument('--frames', type=int, required=True, help='Expected number of pictures')
    parser.add_argument('--frame-id', action='store_true', help='Verify the five-digit DMA counter')
    parser.add_argument('--grain-side', choices=GRAIN_FRAMES, type=int, default=0)
    parser.add_argument('--first-label', type=int, default=0, help='Expected initial tmcd counter')
    args = parser.parse_args()
    path = local(args.path)
    need(path.is_file() and 0 < path.stat().st_size <= 256 << 20, 'Expected a local simulator MOV')
    maximum = max_seconds(args.fps, args.size) * round(RATES[args.fps])
    need(30 <= args.frames <= maximum, f'Expected 30 to {maximum} frames')
    need(0 <= args.first_label <= maximum, 'Invalid initial timecode')
    print(json.dumps(inspect_clip(path, args.frames, args.fps, args.frame_id,
                                  args.size, args.grain_side, args.first_label), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit('Stopped. ' + str(exc))
