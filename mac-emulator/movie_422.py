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


def replay(cli, directory, env, timeout, size, fps, expected, texture=0):
    """Use private inherited pipe ends, and fail closed if the worker was bypassed."""
    w, h = SIZES[size]
    rate = RATES[fps]
    exe = compile_encoder(directory)
    command = [exe, str(w), str(h), str(rate.numerator), str(rate.denominator),
               str(level_for(size, fps, '422'))]
    if texture:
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
    return trace
