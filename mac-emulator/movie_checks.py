"""Read-only validation of native GFX50S II simulator MOV files."""
import argparse
from fractions import Fraction
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

if __name__ == '__main__':
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from images import local, need
from movie_geometry import FHD, SIZES, level_for
from movie_profile import RATES, max_seconds


# At 216, 420 and 512 KiB per frame including headroom, leave room for
# stereo PCM and the MOV tables inside the virtual card reader's 256 MiB cap.
COLOR_GRAIN = {180: ('240', '250'), 264: ('120',), 384: ('60',)}
GRAIN_FRAMES = {180: 1920, 264: 960, 384: 480, 512: 1200, 768: 600, 848: 480}


def validate_grain(side, size, fps, frames, numbered, chroma="422", fine=False):
    need(type(fine) is bool, 'Invalid fine setting')
    if fine:
        need(side in COLOR_GRAIN and fps in COLOR_GRAIN[side] and frames <= 6 * int(fps),
             'Fine 4:2:2 requires a color grain chart up to six seconds')
    if not side:
        return
    if side in COLOR_GRAIN:
        need(numbered and chroma == '422' and size in ('3840x2160', '4032x2268', '4032x3024'),
             'Color grain requires 10-bit 4:2:2 on a numbered UHD or 4032-wide chart')
        need(fps in COLOR_GRAIN[side], 'Unsupported color grain clock')
        maximum = 1500 if fps == '250' else GRAIN_FRAMES[side]
        need(int(fps) <= frames <= maximum, f'Color grain is limited to {maximum} frames per take')
        return
    need(numbered and size == '3840x2160' and fps in ('60', '64'),
         'Grain requires --frame-id --size 3840x2160 and --fps 60 or 64')
    need(side in GRAIN_FRAMES and (fps == '60' or side == 512), 'Unsupported grain size')
    need(int(fps) <= frames <= GRAIN_FRAMES[side],
         f'For {side} pixels of grain use up to {GRAIN_FRAMES[side]} frames')


def check_grain_budget(peak, fine, stats):
    """Keep the original 240 Mbps gate. The opt-in profile also tightens all three planes."""
    budget = 320000000 if fine else 240000000
    need(peak <= budget, f'Video exceeds the {budget//1000000} Mbps test budget')
    if fine:
        need(stats and max(stats['worst']) <= 2 and stats['peak_plane_mae'] <= 0.1,
             'Fine 4:2:2 color precision check failed')


def sample_digest(path):
    """Hash the full decoded planar crop without another in-memory copy."""
    digest = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            digest.update(block)
    return digest.hexdigest()


def check_color(path, side, frames, first):
    """Validate every Y, Cb and Cr in the moving noise square, including its edges."""
    need(side in COLOR_GRAIN and 1 <= frames <= GRAIN_FRAMES[side] and 0 <= first < 100000,
         'Invalid color grain parameters')
    source = Path(__file__).with_name('check_color_422.c')
    with TemporaryDirectory(prefix='gfx-color-') as tmp:
        exe = Path(tmp) / 'check'
        subprocess.run(['cc', '-std=c11', '-O3', '-Wall', '-Wextra', source, '-o', exe], check=True)
        with path.open('rb') as raw:
            result = subprocess.run([exe, str(side), str(frames), str(first+1)], stdin=raw,
                                    capture_output=True, text=True)
    need(result.returncode == 0, 'Wrong or truncated color grain. ' + result.stderr.strip())
    stats = json.loads(result.stdout)
    need(stats['components'] == side * side * 2 * frames and max(stats['worst']) <= 8 and
         stats['peak_plane_mae'] <= 2, 'Invalid 4:2:2 color statistics')
    return stats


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


def check_avcc_422(config, level):
    """Require the single SPS/PPS pair emitted by this simulator's AVC worker."""
    need(len(config) >= 18 and config[0] == 1 and config[4:6] == b'\xff\xe1',
         'Unexpected AVC configuration record')
    end = 8 + struct.unpack_from('>H', config, 6)[0]
    need(14 <= end <= len(config)-4 and config[8] == 0x67,
         'Invalid AVC sequence parameter set')
    need(config[1:4] == config[9:12], 'AVC configuration and SPS disagree')
    # High 4:2:2 Intra, SPS ID 0, chroma 2 and two depth offsets of 2.
    need(config[1] == 122 and config[2] == 16 and config[3] == level and
         config[12] == 0xb6 and config[13] & 0xc0 == 0xc0,
         'Unexpected 10-bit 4:2:2 SPS or level')
    length = struct.unpack_from('>H', config, end+1)[0]
    need(config[end] == 1 and length > 1 and end+3+length == len(config)
         and config[end+3] == 0x68, 'Invalid AVC picture parameter set')


def check_idrs(data, index, packets, count, arm_units=None):
    """No overlapping video samples and no non-IDR pictures hidden by container flags."""
    need(arm_units is None or len(arm_units) == count, 'Missing guest IDR evidence')
    previous_end = frames = 0
    for packet in packets:
        if packet['stream_index'] != index:
            continue
        pos, size = int(packet['pos']), int(packet['size'])
        need(previous_end <= pos and size > 5 and pos+size <= len(data),
             'Invalid or overlapping video sample')
        length, kind = struct.unpack_from('>IB', data, pos)
        need(length == size-4 and kind == 0x65, f'Expected one IDR at frame {frames+1}')
        if arm_units is not None:
            need(frames < count and size == arm_units[frames]['idr_bytes'] and
                 hashlib.sha256(memoryview(data)[pos:pos+size]).hexdigest() == arm_units[frames]['idr_sha256'],
                 f'Card sample differs from ARM IDR {frames+1}')
        previous_end = pos+size
        frames += 1
    need(frames == count, 'Incorrect IDR count')


def check_headers(data, duration, fps=None, dimensions=None, intra_level=None):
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
                if intra_level is not None:
                    # 8 bytes for stsd, then 86 for the visual sample entry.
                    need(len(desc) >= 94 and struct.unpack_from('>II', desc, 4) == (1, len(desc)-8),
                         'Unexpected AVC sample description')
                    check_avcc_422(one(desc[94:], b'avcC'), intra_level)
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
    cycle = width // 8
    need(len(luma) == width * frames and frames > 1, 'Incomplete motion check')
    last = None
    for index in range(frames):
        row = luma[index*width:(index+1)*width]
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


def check_format(video, width, height, chroma='422'):
    need(video['codec_name'] == 'h264' and (video['width'], video['height']) == (width, height),
         'Unexpected video format')
    if chroma == '422':
        need(video.get('pix_fmt') == 'yuv422p10le' and
             video.get('profile') == 'High 4:2:2 Intra' and
             str(video.get('bits_per_raw_sample')) == '10',
             'Expected H.264 High 4:2:2 Intra, 10 bits per component')
    else:
        need(chroma == '420' and video.get('pix_fmt') == 'yuv420p', 'Expected legacy 8-bit 4:2:0')


def check_422_tile(raw, frames, first):
    """Check four adjacent scanlines at native precision before any conversion."""
    tile = struct.Struct('<768H')  # 96 x 4 luma, 48 x 4 of each chroma component
    need(frames > 0 and len(raw) == frames * tile.size, 'Truncated 4:2:2 sample rows')
    worst = 0
    for i, samples in enumerate(tile.iter_unpack(raw)):
        for y in range(4):
            # Mean of the center of each band must resolve adjacent 10-bit codes.
            for band in range(4):
                start = y * 96 + 24 * band + 4
                error = sum(samples[start:start+16]) - 16 * (448 + band)
                need(abs(error) < 8, f'Lost 10-bit luma step at frame {i+1}, row {y+1}')
            cb, cr = (766, 254) if (first + i + y) % 2 else (257, 769)
            for base, target in [(384, cb), (576, cr)]:
                offset = base + 48 * y
                row = samples[offset:offset+48]
                deviation = max(abs(min(row) - target), abs(max(row) - target))
                need(deviation <= 4, f'Lost 4:2:2 chroma at frame {i+1}, row {y+1}')
                worst = max(worst, deviation)
    return worst


def decode_probes(path, w, h, frame_id, grain_side, chroma, directory):
    """One decode feeds the full-frame hash and all independent marker crops."""
    # Sample the leftmost white bar in the dark part of the lower ramp.
    # Keep just the tested columns of each row, so 15k frames fit easily.
    c = w // 8
    motion = (f'extractplanes=y,scale={w}:4:flags=neighbor,split=2[lower][upper];'
              f'[lower]crop={c}:1:0:3[a];[upper]crop={w-c}:1:{c}:0[b];[a][b]hstack')
    outputs = {'bars': ('scale=32:18:flags=area', 'rgb24'),
               'motion': (motion, 'gray')}
    if frame_id:
        outputs['digits'] = (f'crop=320:80:{w-408}:{h-144},extractplanes=y,scale=20:5:flags=area', 'gray')
    if (w, h) != SIZES[FHD]:
        outputs['detail'] = (f'crop=32:32:{w-64}:{h-48},extractplanes=y', 'gray')
    if grain_side in COLOR_GRAIN:
        x, y = (w-grain_side)//2, h//4
        outputs['grain'] = (f'crop={grain_side}:{grain_side}:{x}:{y}:exact=1', 'yuv422p10le')
    elif grain_side:
        outputs['grain'] = (f'extractplanes=y,crop=64:1:{(w-grain_side)//2}:{h//4}', 'gray')
    if chroma == '422':
        outputs['chroma'] = ('crop=96:4:96:24', 'yuv422p10le')
    command = ['ffmpeg', '-nostdin', '-v', 'error', '-xerror', '-threads', '4',
               '-filter_threads', '1', '-i', path, '-map', '0:v:0', '-fps_mode', 'passthrough',
               '-f', 'framemd5', '-', '-map', '0:a:0', '-f', 's24le', directory / 'pcm']
    for name, (crop, fmt) in outputs.items():
        command += ['-map', '0:v:0', '-vf', crop, '-fps_mode', 'passthrough',
                    '-threads', '1', '-pix_fmt', fmt, '-f', 'rawvideo', directory / name]
    return subprocess.check_output(command, text=True)


def inspect_clip(path, encoded, fps='29.97', frame_id=False, size=FHD, grain_side=0, first_label=0,
                 chroma='422', fine=False, arm_units=None, sweep=False, arm_grain=0):
    """Decode both streams and check display order, duration and picture changes."""
    level = level_for(size, fps, chroma)
    need(not (sweep or arm_grain) or arm_units is not None, 'ARM input requires source packets')
    if arm_units is not None:
        import movie_arm422 as guest
        need((size, fps, chroma) == (guest.SIZE, '29.97', '422'), 'Invalid ARM media profile')
    frame_id = frame_id or chroma == '422'
    validate_grain(grain_side, size, fps, encoded, frame_id, chroma, fine)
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
    check_format(v, w, h, chroma)
    rate = RATES[fps]
    data = path.read_bytes()
    check_headers(data, Fraction(encoded, 1) / rate, fps, (w, h), level if chroma == '422' else None)
    if chroma == '422':
        check_idrs(data, v['index'], probe['packets'], encoded, arm_units)
    if arm_units is not None:
        need(v.get('field_order') == 'progressive', 'Expected progressive ARM pictures')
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
    with TemporaryDirectory(prefix='gfx-movie-check-') as stage:
        d = Path(stage)
        result = decode_probes(path, w, h, frame_id, grain_side, chroma, d)
        numbers = check_probes(d, result, v, a, w, h, encoded, frame_id, grain_side, chroma)
    if grain_side:
        sizes = [int(p['size']) for p in probe['packets'] if p['stream_index'] == v['index']]
        hz = int(rate)
        peak = max(sum(sizes[i:i+hz]) for i in range(encoded - hz + 1)) * 8
        check_grain_budget(peak, fine, numbers.get('color_grain'))
        numbers.update(largest_video_sample_bytes=max(sizes), peak_one_second_bps=peak)
    digest = subprocess.check_output([
        'ffmpeg', '-nostdin', '-v', 'error', '-i', path, '-map', '0:v:0',
        '-c', 'copy', '-f', 'hash', '-hash', 'sha256', '-'], text=True).strip()
    need(digest.startswith('SHA256='), 'Missing video payload hash')
    if arm_units is not None:
        first = numbers['first_dma_id'] if sweep or arm_grain else None
        numbers['arm422'] = guest.check_pixels(path, arm_units, first, arm_grain)
    return dict(width=w, height=h, codec=v['codec_name'], pixel_format=v['pix_fmt'],
                profile=v['profile'], bits_per_component=10 if chroma == '422' else 8,
                h264_level=v['level'], timecode_base=base, timecode_samples=encoded,
                first_timecode_label=first_label, timecode_drop_frame=rate.denominator == 1001,
                video_payload_sha256=digest[7:],
                fps=v['avg_frame_rate'], video_seconds=float(v['duration']),
                video_bps=int(v['bit_rate']), decoded_frames=encoded,
                bars_passed=encoded, silent_samples_per_channel=int(a['nb_frames']),
                audio_codec=a['codec_name'], channels=a['channels'], sample_rate=int(a['sample_rate']),
                audio_seconds=float(a['duration']), **numbers)


def check_probes(d, result, v, a, w, h, encoded, frame_id, grain_side, chroma):
    frames = [line.split(',') for line in result.splitlines() if line and not line.startswith('#')]
    pts = [int(row[2]) for row in frames]
    need(30 <= len(frames) == int(v['nb_frames']) == encoded, 'Frame counts disagree')
    need(pts == list(range(len(frames))), 'Non-contiguous video timestamps')
    unique = len({row[-1].strip() for row in frames})
    need(unique > 1, 'Decoded movie has no motion')
    check_bars((d / 'bars').read_bytes(), encoded)
    numbers = dict(unique_frames=unique)
    if frame_id:
        first, last = check_frame_ids((d / 'digits').read_bytes(), encoded)
        need(unique == encoded, 'Expected a distinct image for each numbered frame')
        numbers.update(first_dma_id=first, last_dma_id=last)
    numbers['motion_steps'] = check_motion((d / 'motion').read_bytes(), encoded,
                                            numbers.get('first_dma_id'), w)
    if chroma == '422':
        raw = (d / 'chroma').read_bytes()
        maximum = check_422_tile(raw, encoded, numbers['first_dma_id'])
        numbers['probe_sha256'] = {'tile': hashlib.sha256(raw).hexdigest()}
        numbers.update(chroma_frames=encoded, luma_step_frames=encoded, max_chroma_error=maximum)
    if (w, h) != SIZES[FHD]:
        check_detail((d / 'detail').read_bytes(), encoded)
        numbers['detail_frames'] = encoded
    if grain_side in COLOR_GRAIN:
        color = check_color(d / 'grain', grain_side, encoded, numbers['first_dma_id'])
        numbers['probe_sha256']['grain'] = sample_digest(d / 'grain')
        numbers.update(grain_side=grain_side, grain_frames=encoded,
                       max_grain_mae=color['peak_plane_mae'], color_grain=color)
    elif grain_side:
        grain = (d / 'grain').read_bytes()
        numbers.update(grain_side=grain_side, grain_frames=encoded,
                       max_grain_mae=check_grain(grain, encoded, numbers['first_dma_id']))
    samples = (d / 'pcm').read_bytes()
    need(len(samples) == int(a['nb_frames']) * 6 and not any(samples),
         'Expected a complete silent audio track')
    return numbers


def clip_limit(size, fps, chroma):
    """The standalone reader sees only a MOV, without its capture report."""
    import movie_arm422 as guest
    return guest.LIMIT if (size, fps, chroma) == (guest.SIZE, '29.97', '422') else 256 << 20


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path', type=Path, help='Unmodified simulator test chart MOV')
    parser.add_argument('--fps', choices=RATES, required=True)
    parser.add_argument('--chroma', choices=('422', '420'), default='422',
                        help='Expect 10-bit 4:2:2. Use 420 only for historical measurements.')
    parser.add_argument('--size', choices=SIZES, default=FHD)
    parser.add_argument('--frames', type=int, required=True, help='Expected number of pictures')
    parser.add_argument('--frame-id', action='store_true', help='Verify the five-digit DMA counter')
    parser.add_argument('--fine-422', action='store_true', help='Require fine 4:2:2 accuracy and rate limits')
    parser.add_argument('--grain-side', choices=GRAIN_FRAMES, type=int, default=0)
    parser.add_argument('--first-label', type=int, default=0, help='Expected initial tmcd counter')
    args = parser.parse_args()
    path = local(args.path)
    limit = clip_limit(args.size, args.fps, args.chroma)
    need(path.is_file() and 0 < path.stat().st_size <= limit, 'Expected a local simulator MOV')
    maximum = max_seconds(args.fps, args.size, args.chroma) * round(RATES[args.fps])
    need(30 <= args.frames <= maximum, f'Expected 30 to {maximum} frames')
    need(0 <= args.first_label <= maximum, 'Invalid initial timecode')
    print(json.dumps(inspect_clip(path, args.frames, args.fps, args.frame_id,
                                  args.size, args.grain_side, args.first_label, args.chroma, args.fine_422), indent=2))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit('Stopped. ' + str(exc))
