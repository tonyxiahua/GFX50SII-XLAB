"""Recheck published 4:2:2 MOVs or complete local recording directories on a Mac."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
if __name__ == '__main__':
    sys.path.insert(0, str(HERE))

from images import local, need
from movie_checks import check_422_tile, inspect_clip, validate_grain
from movie_geometry import FHD, level_for
from movie_profile import RATES, max_seconds


def digest(path):
    need(path.is_file() and 0 < path.stat().st_size <= 256 << 20, 'Expected a local simulator MOV')
    sha = hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda: stream.read(1 << 20), b''):
            sha.update(block)
    return sha.hexdigest()


def expected(size, fps, seconds, grain, index, payload, fine=False):
    level_for(size, fps, '422')
    need(type(seconds) is int and 2 <= seconds <= max_seconds(fps, size, '422'),
         'Invalid recording length')
    count = seconds * round(RATES[fps])
    validate_grain(grain, size, fps, count, True, fine=fine)
    label = index * count // (2 if fps == '59.94' else 1)
    return dict(size=size, fps=fps, count=count, grain=grain, label=label, payload=payload, fine=fine)


def identify(proof, checksum):
    """A single take can be byte-identical to the first file of a pair."""
    matches = {}
    for s in proof['sessions'].values():
        for i, name in enumerate(s['files']):
            row = proof['recordings'][name]
            if row['sha256'] == checksum:
                matches[name] = expected(s['size'], s['requested_fps'], s['seconds'],
                                         s['grain_side'], i, row['video_payload_sha256'],
                                         s.get('fine_422', False))
    need(matches, 'MOV checksum unknown. For a new recording pass the report directory.')
    job = next(iter(matches.values()))
    need(all(x == job for x in matches.values()), 'Conflicting records for a single file')
    return sorted(matches), job


def private_clips(folder):
    """Select the simulator's two possible file names, never paths supplied by a report."""
    report = folder / 'report.json'
    need(not report.is_symlink() and report.is_file() and report.stat().st_size < 1 << 20,
         'Expected a recording report')
    r = json.loads(report.read_bytes())
    need(r['chroma'] == '4:2:2' and r['frame_id'] is True, 'Expected numbered 4:2:2 recording')
    takes = r.get('takes', [r])
    need(len(takes) in (1, 2), 'Expected one or two takes')
    for i, take in enumerate(takes):
        name = f'DSCF{i+1:04d}.MOV'
        path = folder / name
        need(take['source'] == 'DCIM/100_FUJI/'+name and not path.is_symlink(),
             'Unexpected simulator path')
        need(digest(path) == take['sha256'] and path.stat().st_size == take['bytes'],
             f'{name} checksum or length changed')
        yield path, expected(r['requested_size'], r['requested_fps'], r['requested_seconds'],
                             r.get('requested_grain_side', 0), i, take['media']['video_payload_sha256'],
                             r.get('fine_422', False))


def record_command(name, s):
    """Print the original options, substituting the current build and a new output directory."""
    args = ['python3', '-IB', 'mac-emulator/record.py', '--build', 'out/movie-rows',
            '--dat', 'input/GXUP0005.DAT', '--chroma', '422', '--size', s['size'],
            '--fps', s['requested_fps'], '--seconds', str(s['seconds'])]
    if s['source'].startswith('R23 '):
        args += ['--r23', 'input/r23/GFX50SII-2.12-R23-800T-RC1.zip']
        if s['source'] == 'R23 8T':
            args += ['--film-800t']
    if s['buffers'] != 'isolated' and s['size'] != FHD:
        args += ['--compact-buffers']
    if s['delay_ms']:
        args += ['--shutter-delay-ms', str(s['delay_ms'])]
    if s.get('packed_readback'):
        args.append('--packed-422')
    if s.get('fine_422'):
        args.append('--fine-422')
    if s['grain_side']:
        args += ['--grain-side', str(s['grain_side'])]
    if len(s['files']) == 2:
        args += ['--takes', '2']
    return shlex.join(args + ['--out', 'runs/replay-'+name])


def marker_means(raw):
    """Read two 96 x 4 yuv422p10le crops. Keep Cb and Cr scanlines separate."""
    tile = struct.Struct('<768H')
    need(len(raw) == 2 * tile.size, 'Expected two complete marker crops')
    results = []
    for samples in tile.iter_unpack(raw):
        row = {'Y_first_row': [sum(samples[i:i+16]) / 16 for i in (4, 28, 52, 76)]}
        for component, offset in [('Cb_rows', 384), ('Cr_rows', 576)]:
            row[component] = [round(sum(samples[i:i+48]) / 48, 4)
                              for i in range(offset, offset+192, 48)]
        results.append(row)
    return results


def marker_comparison(path, first):
    """Show how dropping alternate chroma rows or low bits affects one verified file."""
    results = {}
    for name, conversion in [('native', 'null'),
                             ('via_420', 'format=yuv420p10le,format=yuv422p10le'),
                             ('via_8bit', 'format=yuv422p,format=yuv422p10le')]:
        raw = subprocess.check_output([
            'ffmpeg', '-v', 'error', '-nostdin', '-xerror', '-threads', '2', '-i', path,
            '-frames:v', '2', '-vf', 'crop=96:4:96:24,' + conversion,
            '-an', '-pix_fmt', 'yuv422p10le', '-f', 'rawvideo', '-'])
        results[name] = marker_means(raw)
        if name == 'native':
            check_422_tile(raw, 2, first)
    return results


def verify(native, path, size, fps, count, grain, label, payload, fine=False, show_samples=False):
    result = inspect_clip(path, count, fps, True, size, grain, label, '422', fine)
    need(result['video_payload_sha256'] == payload, 'Video payload checksum changed')
    print(f'{path.name} FFmpeg OK {size} {fps} fps, {count} frames, '
          f"max chroma error {result['max_chroma_error']}", flush=True)
    if 'color_grain' in result:
        print('10-bit Y/Cb/Cr', json.dumps(result['color_grain']), flush=True)
    text = subprocess.check_output([native, fps, str(count), '--size', size, '--first-label',
                                    str(label), '--chroma', '422', path], text=True)
    print(text, end='', flush=True)
    need(re.search(r' [1-9]\d* exact seeks 10-bit 4:2:2 verified\s*$', text),
         'Missing native decode or seek checks. Use macOS 13 or later.')
    if show_samples:
        print(json.dumps(marker_comparison(path, result['first_dma_id']), indent=2))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('paths', type=Path, nargs='*', help='Published MOV or local recording folder')
    parser.add_argument('--commands', metavar='SESSION', help='Print replay commands without running them')
    parser.add_argument('--show-samples', action='store_true',
                        help='Show the first two marker readings plus deliberate 4:2:0 and 8-bit controls')
    args = parser.parse_args()
    proof = json.loads((HERE/'examples/movie-422.json').read_bytes())
    if args.commands:
        need(not args.paths and not args.show_samples and args.commands in proof['sessions'], 'Supply one published session key')
        print(record_command(args.commands, proof['sessions'][args.commands]))
        print(shlex.join(['python3', '-IB', 'mac-emulator/verify_422.py', 'runs/replay-'+args.commands]))
        return
    need(args.paths, 'Supply a published MOV or a recording directory')
    jobs = []
    for argument in args.paths:
        path = local(argument)
        if path.is_dir():
            jobs.extend(private_clips(path))
        else:
            names, job = identify(proof, digest(path))
            print(f"{path.name} SHA-256 OK ({', '.join(names)})", flush=True)
            jobs.append((path, job))
    with TemporaryDirectory(prefix='gfx-native-') as tmp:
        native = Path(tmp)/'native'
        subprocess.run(['swiftc', '-O', HERE/'check_movie.swift', '-o', native], check=True)
        for path, job in jobs:
            verify(native, path, show_samples=args.show_samples, **job)


if __name__ == '__main__':
    try:
        main()
    except (ValueError, TypeError, KeyError, OSError, subprocess.SubprocessError) as exc:
        if isinstance(exc, subprocess.CalledProcessError) and exc.stdout:
            print(exc.stdout, file=sys.stderr)
        sys.exit('Stopped. '+str(exc))
