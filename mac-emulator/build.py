"""Build the FujiMod GFX50S II research fork locally. Does not take any camera files."""
from pathlib import Path
import argparse
import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
PIN = json.loads((HERE / 'pin.json').read_bytes())
PATCH = HERE / 'patches/gfx50s2-212.patch'
PLAY = HERE / 'patches/gfx50s2-playback.patch'
SOUND = HERE / 'patches/gfx50s2-sound.patch'
UHD = HERE / 'patches/gfx50s2-uhd.patch'
SIXTY = HERE / 'patches/gfx50s2-sixty.patch'
REV = '093d258828ea5d9e388f7f08c9e5d95a998b2b00'
URL = 'https://github.com/justjake/fujimod.git'


def need(ok, message):
    if not ok:
        raise ValueError(message)


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(args, cwd, env):
    subprocess.run([str(x) for x in args], check=True, cwd=cwd, env=env)


def source_git(*args):
    # This CLI uses none of the upstream LFS models, RAFs or profile archives.
    # SKIP_SMUDGE alone still launches git-lfs, which may no longer be installed.
    # Keep the tracked pointers, with overrides scoped to this git invocation.
    return ['git', '-c', 'filter.lfs.required=false', '-c', 'filter.lfs.process=',
            '-c', 'filter.lfs.smudge=', *args]


def archive(src, revision, dest, env):
    obj = subprocess.check_output(['git','rev-parse','--verify',revision+'^{commit}'], cwd=src, env=env)
    need(obj.decode().strip()==revision, 'Missing pinned commit '+revision)
    dest.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryFile(dir=dest.parent) as data:
        subprocess.run(source_git('archive','--format=tar',revision),cwd=src,stdout=data,check=True,env=env)
        data.seek(0)
        subprocess.run(['/usr/bin/tar','-xf','-'],cwd=dest,stdin=data,check=True,env=env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source',type=Path,help='existing upstream clone with all pinned submodules')
    parser.add_argument('--out',type=Path,default=HERE/'build',help='a NEW output directory')
    parser.add_argument('--offline',action='store_true',help='reuse Git & Cargo caches, no downloads')
    parser.add_argument('--jobs',type=int,default=6)
    parser.add_argument('--prepare-only',action='store_true',help='verify source and patch only')
    parser.add_argument('--playback',action='store_true',help='add the optional GFX playback model')
    parser.add_argument('--sound', action='store_true', help='include playback plus the optional test microphone')
    parser.add_argument('--uhd', action='store_true', help='include stereo and UHD input/playback')
    parser.add_argument('--sixty', action='store_true', help='include guest 60 fps input and source timing')
    args=parser.parse_args()
    args.uhd = args.uhd or args.sixty
    args.sound = args.sound or args.uhd
    args.playback = args.playback or args.sound
    need(platform.system()=='Darwin' and platform.machine()=='arm64','Use an Apple Silicon Mac with native tools.')
    need(PIN['commit']==REV and PIN['upstream']==URL and sha(PATCH)==PIN['patch_sha256'],'Patch checksum mismatch')
    need(not args.offline or args.source,'--offline requires --source and a populated Cargo cache')
    need(1<=args.jobs<=32,'Expected 1 to 32 jobs')
    for item in ['git']+([] if args.prepare_only else ['cargo','rustc','clang','ninja','cmake']):
        need(shutil.which(item),'Missing tool '+item)
    out=args.out.expanduser().resolve()
    need(not any(out.is_relative_to(p) for p in ['/Volumes','/dev','/mnt','/media']),'Use a local folder')
    need(not out.exists(),'Choose a new --out path. Existing builds are left intact.')
    out.mkdir(parents=True,mode=0o700)
    env=os.environ.copy()
    env.update(GIT_LFS_SKIP_SMUDGE='1',GIT_CEILING_DIRECTORIES=str(out))
    if args.source:
        src=args.source.expanduser().resolve(strict=True)
    else:
        src=out/'reference'
        run(['git','init','--quiet',src],out,env)
        run(['git','remote','add','origin',URL],src,env)
        run(['git','fetch','--depth=1','origin',REV],src,env)
        run(source_git('checkout','--detach',REV),src,env)
        run(source_git('submodule','update','--init','--recursive'),src,env)
    tree=out/'src'
    archive(src,REV,tree,env)
    for name,revision in sorted(PIN['submodules'].items()):
        need(name.startswith('crates/emulator-cpu-') and '..' not in Path(name).parts,'Unexpected dependency location')
        archive(src/name,revision,tree/name,env)
    apply=['git','apply','--whitespace=nowarn']
    run(apply+['--check',PATCH],tree,env)
    run(apply+[PATCH],tree,env)
    for f,expected in PIN['files'].items():
        need(sha(tree/f)==expected,'Source mismatch '+f)
    if args.playback:
        need(sha(PLAY) == PIN['playback_patch_sha256'], 'Playback patch checksum mismatch')
        run(apply+['--check',PLAY],tree,env)
        run(apply+[PLAY],tree,env)
        for f,expected in PIN['playback_files'].items():
            need(sha(tree/f)==expected, 'Playback source mismatch '+f)
        print('Optional playback patch verified.',flush=True)
    if args.sound:
        need(sha(SOUND) == PIN['sound_patch_sha256'], 'Sound patch checksum mismatch')
        run(apply+['--check',SOUND],tree,env)
        run(apply+[SOUND],tree,env)
        for f,expected in PIN['sound_files'].items():
            need(sha(tree/f)==expected, 'Sound source mismatch '+f)
        print('Optional test microphone verified.',flush=True)
    if args.uhd:
        need(sha(UHD) == PIN['uhd_patch_sha256'], 'UHD patch checksum mismatch')
        run(apply+['--check',UHD],tree,env)
        run(apply+[UHD],tree,env)
        for f,expected in PIN['uhd_files'].items():
            need(sha(tree/f)==expected, 'UHD source mismatch '+f)
        print('Optional UHD clock and playback verified.',flush=True)
    if args.sixty:
        need(sha(SIXTY) == PIN['sixty_patch_sha256'], '60p patch checksum mismatch')
        run(apply+['--check',SIXTY],tree,env)
        run(apply+[SIXTY],tree,env)
        for f,expected in PIN['sixty_files'].items():
            need(sha(tree/f)==expected, '60p source mismatch '+f)
        print('60.000 fps input and timing probes verified.',flush=True)
    print('Pinned FujiMod sources, submodules and',len(PIN['files']),'changed files verified.',flush=True)
    if args.prepare_only:
        return
    if 'BOOST_ROOT' not in env and shutil.which('brew'):
        found=subprocess.run(['brew','--prefix','boost'],capture_output=True,text=True)
        if found.returncode==0:
            env['BOOST_ROOT']=found.stdout.strip()
    if 'BOOST_ROOT' in env:
        base=Path(env['BOOST_ROOT'])
        env.setdefault('Boost_INCLUDE_DIR',str(base/'include' if (base/'include/boost').is_dir() else base))
    env.update(CARGO_TARGET_DIR=str(out/'target'),CARGO_INCREMENTAL='0',CARGO_PROFILE_RELEASE_DEBUG='0',
               CARGO_PROFILE_RELEASE_LTO='false',CARGO_PROFILE_RELEASE_CODEGEN_UNITS='16')
    cmd=['cargo','build','--release','--locked','-p','fujimod-emulator-cli','-j',str(args.jobs)]
    if args.offline:
        cmd.append('--offline')
    run(cmd,tree,env)
    finish(out,tree,env,playback=args.playback,sound=args.sound,uhd=args.uhd,sixty=args.sixty)


def finish(out,tree,env,*,playback=False,sound=False,uhd=False,sixty=False):
    exe=out/'target/release/fujimod-emulator'
    result=subprocess.run([exe,'--help'],cwd=tree,env=env,capture_output=True,text=True,check=True)
    need('--camera' in result.stdout and '--screenshot' in result.stdout,'Unexpected command line')
    output=out/'fujimod-emulator'
    need(not output.exists() and not output.is_symlink(),'Refusing to replace an existing executable')
    shutil.copyfile(exe,output)
    output.chmod(0o755)
    patch = SIXTY if sixty else UHD if uhd else SOUND if sound else PLAY if playback else PATCH
    (out/'build.json').write_text(json.dumps(dict(commit=REV,patch=sha(patch),executable=sha(output)),indent=2)+'\n')
    print('CLI ready:',output)


if __name__=='__main__':
    try:
        main()
    except (ValueError,OSError,subprocess.CalledProcessError) as exc:
        sys.exit('Build stopped. '+str(exc))
