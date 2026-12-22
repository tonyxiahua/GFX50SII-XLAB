"""A local libx264 worker for simulated H.264 High 4:2:2 Intra recording."""
from pathlib import Path
import re
import shlex
import shutil
import subprocess

from images import need
from movie_checks import COLOR_GRAIN, validate_grain
from movie_geometry import SIZES, level_for
from movie_profile import RATES
import run


# Default FFmpeg 9.0.2 on the test Mac disagreed with its generic CPU path
# at sharp luma transitions for these charts. Keep old MOVs reproducible.
COMPAT_SIZES = {'1920x1080', '2048x1080', '2656x1494', '2688x1512'}


def preset_for(size, requested):
    need(size in SIZES, 'Unsupported 4:2:2 chart')
    if requested is None:
        return 'superfast' if size in COMPAT_SIZES else 'ultrafast'
    need(requested == 'ultrafast' or (requested == 'superfast' and size in COMPAT_SIZES),
         'Unsupported 4:2:2 preset for this chart')
    return requested


def compile_encoder(directory):
    need(shutil.which('cc') and shutil.which('pkg-config'),
         'Install a C compiler, pkg-config and 10-bit libx264 for 4:2:2')
    source = Path(__file__).with_name('x264_422.c')
    target = directory / 'x264-422'
    flags = subprocess.check_output(['pkg-config', '--cflags', '--libs', 'x264'], text=True)
    subprocess.run(['cc', '-std=c11', '-O3', '-Wall', '-Wextra', source, '-o', target,
                    *shlex.split(flags)], check=True)
    return target


def texture_offset(side, fps, frames):
    """Budget the moving noise tests per file. Plain charts always use CQP."""
    if not side:
        return 0
    validate_grain(side, '3840x2160', fps, frames, True)
    if side in COLOR_GRAIN:
        return 0
    # The stress budget is 240 Mb/s, and the virtual-card reader accepts
    # 256 MiB including tables and audio. Longer takes need more headroom.
    if side == 512:
        if fps == '64':
            return 14
        return 0 if frames <= 600 else 18
    return 15 if side == 768 and frames <= 480 else 20


def packed_receipt(lines, frames, height):
    """Require one emulator-side completion message covering every lower scanline."""
    m = re.fullmatch(r'GFX PACKED422 ([0-9]+) ([0-9]+) ([0-9]+)', lines[0]) if len(lines) == 1 else None
    need(m and int(m[1]) == frames and int(m[2]) == frames * (height // 2)
         and 1 <= int(m[3]) <= 16, 'Missing or incomplete packed 4:2:2 readback')
    return dict(frames=frames, rows=int(m[2]), max_pending=int(m[3]), row_tag_bytes=4*height)


def replay(cli, directory, env, timeout, size, fps, expected, texture=0, fine=False, preset=None):
    """Use private inherited pipe ends, and fail closed if the worker was bypassed."""
    w, h = SIZES[size]
    rate = RATES[fps]
    exe = compile_encoder(directory)
    command = [exe, str(w), str(h), str(rate.numerator), str(rate.denominator),
               str(level_for(size, fps, '422'))]
    preset = preset_for(size, preset)
    if preset == 'superfast':
        need(not texture and not fine, 'This preset requires a plain compatibility chart')
        command.append(preset)
    elif fine:
        need(not texture, 'Cannot combine fine 4:2:2 and activity offsets')
        command.append('fine')
    elif texture:
        command.append(str(texture))
    with (directory / 'x264.log').open('w+b') as log, subprocess.Popen(
            command, cwd=directory, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=log) as encoder:
        fd_in, fd_out = encoder.stdin.fileno(), encoder.stdout.fileno()
        options = dict(env, GFX50S2_422='1', GFX50S2_FRAME_ID='1',
                       GFX50S2_X264_INPUT=str(fd_in), GFX50S2_X264_OUTPUT=str(fd_out))
        try:
            trace = run.replay(cli, directory, options, timeout, pass_fds=(fd_in, fd_out))
            encoder.stdin.close()
            encoder.stdout.close()
            status = encoder.wait(timeout=15)
        finally:
            if encoder.poll() is None:
                encoder.kill()
        log.seek(0)
        msg = log.read(4096).decode('utf-8', 'replace')
        counts = re.findall(r'^I422-10 encoded (\d+)$', msg, re.MULTILINE)
        need(status == 0 and counts == [str(expected)],
             f'Expected {expected} 10-bit 4:2:2 frames, worker reported {msg.strip()}')
    if options.get('GFX50S2_PACKED422') == '1':
        trace['packed_readback'] = packed_receipt(trace.pop('packed_lines', []), expected, h)
    return trace
