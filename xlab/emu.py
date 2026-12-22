"""Run any XLAB trial package in the Mac emulator.

mac-emulator/run.py accepts only the exact R23 RC1 ZIP. This launcher reuses its
scenes, key scripts and memory preparation, but reads the package with
xlab/pack.py and applies its records without a fixed checksum, so edited
packages can be looked at. Computer only: no card, no camera.

    python3 -IB xlab/emu.py --dat input/GXUP0005.DAT \
        --package out/some-build.zip --scene film --out runs/some-build-film

Like run.py, the emulator starts from the already loaded application. It does
not execute the loader in FFBOOT.BIN (see xlab/loader_check.py for that) and
says nothing about a real camera.
"""
import argparse
import json
from pathlib import Path
import runpy
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory

HERE = Path(__file__).resolve().parent
EMU = HERE.parent / 'mac-emulator'
sys.path.insert(0, str(EMU))
import images          # noqa: E402  (mac-emulator/images.py)
import run as stock    # noqa: E402  (mac-emulator/run.py)

pack = runpy.run_path(str(HERE / 'pack.py'))
require, Package, sha = pack['require'], pack['Package'], pack['sha']
PATCH_SPAN = (0x823000, 0x78000)      # the extra block run.py exports for R23
CODE_SIZE = 0xd000


def exported_spans(tree):
    """Memory ranges the emulator is given. Records outside them would be lost."""
    desc = json.loads((tree / images.CATALOG).read_bytes())
    spans = [(row['address'], row['size']) for row in desc['images']]
    return spans + [PATCH_SPAN]


def apply_package(pkg, spans):
    """Stand-in for images.apply_rc1 that takes any package read by pack.py."""
    def apply(ram, _path):
        n = struct.unpack_from('<I', pkg.boot, 0xc04)[0]
        code = bytearray(pack['lz4_unpack'](pkg.boot[0x1000:0x1000 + n], CODE_SIZE)[0])
        struct.pack_into('<I', code, 0x598, 0xe30b3394)      # same word the loader writes
        ram[:len(code)] = code
        for address, data in pkg.records:
            require(any(a <= address and address + len(data) <= a + size for a, size in spans),
                    'Record at 0x%08x lies outside the memory the emulator loads' % address)
            ram[address:address + len(data)] = data
        if sha(pkg.boot) == images_r23_boot():
            require(sha(ram) == images.RAM_HASH, 'R23 memory image differs from run.py')
        return pkg.cfg
    return apply


def images_r23_boot():
    return 'c0dcce845067f9c14be702a9e9d5e0e056588eb925e1b43829c5890ca10c07a2'


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--dat', type=Path, required=True, help='Local, exact GFX50S II 2.12 GXUP0005.DAT')
    p.add_argument('--package', type=Path, required=True, help='XLAB trial ZIP or a folder with the three files')
    p.add_argument('--build', type=Path, default=EMU / 'build')
    p.add_argument('--out', type=Path, required=True, help='New local output folder')
    p.add_argument('--scene', choices=stock.SCENES, default='menu')
    p.add_argument('--flat', action='store_true',
                   help='Use a static preview to compare menu pixels without the moving colour-bar stripe')
    p.add_argument('--keys', default='', help='Extra keys after the scene, e.g. dddr. Same letters as run.py')
    args = p.parse_args()
    pkg = Package.load(args.package)
    actions, ms = stock.timeline(args.scene, args.keys)
    build = images.local(args.build)
    exe, receipt = stock.check_build(build, args.scene)
    out = images.local(args.out)
    require(not out.exists(), '--out must be a new folder')
    images.apply_rc1 = apply_package(pkg, exported_spans(build / 'src'))
    out.mkdir(mode=0o700, parents=True)
    env = stock.session_env(args.scene)
    with TemporaryDirectory(dir=out, prefix='private-') as tmp:
        d = Path(tmp)
        hashes = images.prepare(args.dat, args.package, build / 'src', d)
        if args.flat:
            # This changes only the simulated sensor input. Keep the application
            # and button schedule identical across the two package runs.
            camera = d / 'camera.json'
            config = json.loads(camera.read_bytes())
            require(config.get('picture') == 'bars', 'Unexpected initial scene')
            config['picture'] = 'none'
            camera.write_text(json.dumps(config), encoding='utf-8')
        print('Prepared', len(hashes), 'preloads. Simulating', ms / 1000, 'guest seconds.', flush=True)
        cli = [exe, 'boot', '--camera', d / 'camera.json', '--cpu-backend', 'dynarmic',
               '--seconds', str(ms / 1000), '--wall-seconds', '420', '--screenshot', d / 'screen.png']
        if actions:
            cli += ['--actions', json.dumps(actions, separators=(',', ':'))]
        trace = stock.replay(cli, d, env)
        steps = trace['instructions']
        require(trace['cpu_backend'] == 'dynarmic' and len(steps) == 4 and min(steps) > 0, 'Incomplete XP4 session')
        require(not trace['state']['failure'] and not trace['discovery_callee_stubs'], 'Stopped or stubbed guest')
        png = (d / 'screen.png').read_bytes()
        require(png[:8] == b'\x89PNG\r\n\x1a\n' and len(png) > 512, 'No display recorded')
        report = dict(body='GFX50S II', version='2.12', mode='XLAB package',
                      package={n: sha(x) for n, x in zip(pack['NAMES'], (pkg.init, pkg.boot, pkg.cfg))},
                      records=len(pkg.records), pool_sha256=sha(pkg.pool), build=receipt, preloads=hashes,
                      picture='none' if args.flat else 'bars',
                      scene=args.scene, extra_keys=args.keys, requested_ms=ms, instructions=steps,
                      screen_size=struct.unpack_from('>II', png, 16), screen_sha256=sha(png))
        report.update(stock.observations(args.scene, trace), events=actions)
        (d / 'screen.png').rename(out / 'screen.png')
        (out / 'report.json').write_text(json.dumps(report, indent=2) + '\n', encoding='utf-8')
    print('Recorded', out / 'screen.png')
    print('screen', report['screen_sha256'])
    print('Look at the screenshot. No hardware was tested.')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, struct.error, subprocess.SubprocessError) as exc:
        sys.exit('FAIL: ' + str(exc))
