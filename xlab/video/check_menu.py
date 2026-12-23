"""Replay a Video V1.1 / V1.3 / V1.4 menu selection and compare the native display to its reviewed capture.

No firmware or screenshots are distributed. Supply the same local inputs as for
replay.py. Only the 1024 x 768 emulator's unfiltered RGBA output is accepted.
"""
import argparse
from collections import Counter
import json
from pathlib import Path
import struct
import subprocess
import sys
import zlib

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT/'xlab'))
from pack import local_path, read_regular, require, sha

REFERENCE = ROOT/'mac-emulator/examples/movie-r23-menu.json'
SIXTY_REFERENCE = REFERENCE.with_name('movie-r23-sixty.json')
UHD_REFERENCE = REFERENCE.with_name('movie-r23-uhd.json')
ROWS = (97, 174, 250, 326, 403, 480, 557)


def option_pixels(png, *, uhd=False):
    """Count contrasting pixels in each popup label, excluding the cursor and divider lines.

    A moving cursor and a valid preference change are possible with blank
    rows. This is a visibility check. The full screenshot digest checks the text.
    """
    require(png[:8] == b'\x89PNG\r\n\x1a\n' and png[12:16] == b'IHDR' and
            png[16:29] == struct.pack('>2I5B', 1024, 768, 8, 6, 0, 0, 0),
            'Expected a raw XP4 display capture')
    pos = 8
    image = bytearray()
    while pos + 12 <= len(png):
        length, kind = struct.unpack_from('>I4s', png, pos)
        end = pos + 8 + length
        require(end + 4 <= len(png) and
                zlib.crc32(png[pos+4:end]) == struct.unpack_from('>I', png, end)[0],
                'Damaged display capture')
        if kind == b'IDAT':
            image.extend(png[pos+8:end])
        pos = end + 4
        if kind == b'IEND':
            break
    stride = 1024*4 + 1
    decoder = zlib.decompressobj()
    pixels = decoder.decompress(image, stride * 768 + 1)
    require(decoder.eof and len(pixels) == stride * 768 and not any(pixels[::stride]),
            'Unexpected emulator scanlines')
    counts = []
    for y in (ROWS + (634,) if uhd else ROWS):
        colors = Counter()
        for row in range(y-22, y+23):
            start = row*stride + 1
            colors.update(pixels[start+458*4:start+983*4:4])
        background = colors.most_common(1)[0][0]
        counts.append(sum(n for k, n in colors.items() if abs(k-background) > 50))
    return counts


def check(directory, ref, case, *, uhd=False):
    directory = local_path(directory)
    info = json.loads(read_regular(directory/'report.json', 1 << 20))
    png = read_regular(directory/'screen.png', 4 << 20)
    require(info['package'] == ref['build']['files'] and info['build'] == ref['emulator'] and
            info['pool_sha256'] == ref['pool_sha256'], 'Different package or emulator')
    require(info['scene'] == ('movie-mode' if uhd else 'movie-menu') and info['extra_keys'] == case['keys'] and
            info['screen_size'] == [1024, 768] and len(info['instructions']) == 4 and
            min(info['instructions']) > 0, 'Incorrect menu scene or key sequence')
    if case['choices']:
        counts = option_pixels(png, uhd=uhd)
        require(sum(n > 400 for n in counts) == len(case['choices']),
                f'Expected {len(case["choices"])} visible options, got pixel counts {counts}')
        require(counts == case['option_pixels'], 'Different option text or position')
    require(sha(png) == info['screen_sha256'] == case['screen_sha256'], 'Menu capture changed')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--package', type=Path, required=True, help='Local Video V1.1, V1.3 or V1.4 ZIP')
    profile = parser.add_mutually_exclusive_group()
    profile.add_argument('--sixty', action='store_true', help='V1.4 ten choices, eight visible at a time')
    profile.add_argument('--uhd', action='store_true', help='V1.3 eight-row Movie Mode list')
    parser.add_argument('--dat', type=Path, default=ROOT/'input/GXUP0005.DAT')
    parser.add_argument('--build', type=Path)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--case', action='append', help='Default: all screens')
    parser.add_argument('--existing', action='store_true', help='Check saved captures without a new boot')
    args = parser.parse_args()
    mode_list = args.uhd or args.sixty
    ref = json.loads((SIXTY_REFERENCE if args.sixty else UHD_REFERENCE if args.uhd else REFERENCE).read_bytes())
    cases = ref['menu_screens']
    scene = 'movie-mode' if mode_list else 'movie-menu'
    if not args.build:
        args.build = ROOT / ('out/movie-sixty' if args.sixty else 'out/movie-uhd' if args.uhd else 'out/movie-arm')
    package = local_path(args.package)
    require(sha(read_regular(package, 274078)) == ref['zip_sha256'], 'Wrong R23 Video ZIP for this profile')
    root = local_path(args.out)
    for name in args.case or cases:
        require(name in cases and name.isascii() and name.replace('-', '').isalnum(), 'Invalid capture name')
        folder = root/name
        case = cases[name]
        if not args.existing:
            require(not folder.exists() and not folder.is_symlink(), 'Use a fresh output folder')
            subprocess.run([sys.executable, '-IB', ROOT/'xlab/emu.py', '--dat', local_path(args.dat),
                            '--build', local_path(args.build), '--package', package,
                            '--scene', scene, '--keys', case['keys'], '--out', folder],
                           check=True)
        check(folder, ref, case, uhd=mode_list)
        print('PASS', name, ' / '.join(case['choices']) or case.get('view', '3/3'), flush=True)


if __name__ == '__main__':
    try:
        main()
    except (OSError, KeyError, ValueError, zlib.error, subprocess.CalledProcessError) as exc:
        sys.exit('FAIL  ' + str(exc))
