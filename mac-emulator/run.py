"""Replay a short scripted session on a local, virtual GFX50S II. No physical card."""
import argparse
from concurrent.futures import ThreadPoolExecutor
import gzip
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import sys
from tempfile import TemporaryDirectory, TemporaryFile

sys.path.insert(0,str(Path(__file__).resolve().parent))
from images import HERE, DAT_HASH, RAM_HASH, ZIP_HASH, prepare, local, sha, need

MOVIE_SCENES = ('movie', 'movie-menu', 'movie-mode', 'movie-film', 'movie-probe')
R23_SCENES = ('film', 'halo', 'movie-film')
SCENES = ('language', 'live', 'menu', 'film', 'halo') + MOVIE_SCENES


def buttons(keys, start, step=1060):
    events = []
    for i,key in enumerate(keys):
        t = start + i * step
        if key == '.':
            continue
        if key == 'o':
            events.extend([dict(at_ms=t,adc=dict(channel=3,sample=2800)),
                           dict(at_ms=t+125,adc=dict(channel=3,sample=4000))])
        elif key in 'bqs':
            port,pin = {'b':(9,5), 'q':(6,1), 's':(0,0)}[key]
            events.extend([dict(at_ms=t,gpio=dict(port=port,pin=pin,high=False)),
                           dict(at_ms=t+(350 if key=='s' else 140),gpio=dict(port=port,pin=pin,high=True))])
        else:
            value = dict(u=2074,d=2823,l=3380,r=1568)[key]
            events.extend([dict(at_ms=t,adc=dict(channel=9,sample=value)),
                           dict(at_ms=t+25,gpio=dict(port=7,pin=9,high=False)),
                           dict(at_ms=t+175,gpio=dict(port=7,pin=9,high=True)),
                           dict(at_ms=t+200,adc=dict(channel=9,sample=4000))])
    return events


def movie_ready(*, setup_delay=0):
    actions, end = timeline('menu', '')
    end += setup_delay
    # Setup > Button/Dial > Shoot without lens > On (virtual settings).
    seq = 'ldddd....r.dddr..dddddddd..ruo........s'
    actions += buttons(seq, end + 700, 1250)
    switch = end + len(seq) * 1250 + 6300
    actions.append(dict(at_ms=switch, gpio=dict(port=7, pin=5, high=False)))
    return actions, switch + 8200


def shutter(at_ms):
    return [dict(at_ms=at_ms + delay, gpio=dict(port=0, pin=pin, high=released))
            for delay, pin, released in ((0, 0, False), (400, 1, False),
                                         (700, 1, True), (800, 0, True))]


def timeline(scene, extra):
    # A round trip from Movie Mode to the third page and back takes 77 keys.
    limit = 80 if scene == 'movie-mode' else 48
    need(len(extra) <= limit and set(extra) <= set('udlrobsq.'), f'Use up to {limit} keys from udlrobsq.')
    if scene == 'movie-probe':
        need(not extra, 'The bounded VPU probe does not accept extra keys.')
        actions, start = movie_ready()
        return actions + shutter(start + 700), start + 3500
    actions = []
    end = 12000
    if scene!='language':
        actions += buttons('uuuo.bb.o',12700)
        end = 23340
    if scene in MOVIE_SCENES:
        # This is a latching switch, not a press/release pair. Wait for the
        # display restart and the silent audio rings before opening the menu.
        actions.append(dict(at_ms=24040, gpio=dict(port=7, pin=5, high=False)))
        end = 31500
        if scene in ('movie-menu', 'movie-mode'):
            actions += buttons('o', 32200)
            end = 34800
            if scene == 'movie-mode':
                actions += buttons('r', 35500)
                end = 38100
        if scene == 'movie-film':
            # Movie image quality has a separate film selector. Leave 8T
            # highlighted so the caller can inspect it or confirm with o.
            actions += buttons('o..ldr', 32200, 1250)
            actions += buttons('r.uuuu..', 42800, 1250)
            end = 55200
    if scene in ('menu','film','halo'):
        actions += buttons('..s..o',24040)
        end = 31500
    if scene in ('film','halo'):
        seq='dddr.uuuu..'
        if scene=='halo':
            seq+='o....lddr..'+'d'*14+'..r..'
        actions += buttons(seq,32200,1250)
        end=33700+len(seq)*1250
    if extra:
        actions += buttons(extra,end+700,1250)
        end+=2000+len(extra)*1250
    return actions, end


def session_env(scene):
    env = {k: v for k, v in os.environ.items() if not k.startswith(('GFX', 'XT5', 'FUJIMOD_'))}
    env['FUJIMOD_HANDOVER_CACHE'] = '0'
    if scene == 'movie-probe':
        env['GFX50S2_VPU_PROBE'] = '1'
    return env


def compress_trace(fd, destination):
    """Drain stdout concurrently so neither pipe fills while the guest runs."""
    with os.fdopen(fd, 'rb') as source, gzip.GzipFile(
            mode='wb', fileobj=destination, compresslevel=1) as compressed:
        shutil.copyfileobj(source, compressed, 256 * 1024)


def replay(cli, directory, env, timeout=480, pass_fds=()):
    """Keep the verbose board state compressed and private until the CLI exits."""
    with TemporaryFile(dir=directory) as trace:
        with ThreadPoolExecutor(max_workers=1) as pool:
            reader, writer = os.pipe()
            with os.fdopen(writer, 'wb') as sink:
                done = pool.submit(compress_trace, reader, trace)
                result = subprocess.run(cli, cwd=directory, env=env, stdout=sink,
                                        stderr=subprocess.PIPE, timeout=timeout, pass_fds=pass_fds)
            done.result()
        lines = result.stderr.decode('utf-8', errors='replace').splitlines()
        for line in lines:
            if env.get('GFX50S2_ARM422') == '1' and line.startswith(
                    ('GFX SOURCE422 ', 'GFX ARM422 ', 'GFX CAPTURE60 ', 'GFX DRIFT60 ', 'GFX READ60 ', 'GFX STANDBY60 ', 'GFX CENTER422 ', 'FUJIMOD patch: 0x')):
                continue
            if env.get('GFX50S2_PLAY') == '1' and line.startswith(
                    ('GFX DISPLAY ', 'GFX SCALER ', 'GFX SCALED ', 'GFX PANEL ', 'GFX PCMTX ')):
                continue
            if not line.startswith(('LAB STILL xp4-still-reszl ticks=', 'LAB STILL xp4-still-resz ticks=')):
                print(line, file=sys.stderr)
        result.check_returncode()
        trace.seek(0)
        with gzip.GzipFile(mode='rb', fileobj=trace) as data:
            result = json.load(data)
        if env.get('GFX50S2_ARM422') == '1':
            result['arm_lines'] = [s for s in lines if s.startswith(('GFX SOURCE422 ', 'GFX ARM422 '))]
            if env.get('GFX50S2_UHD_RATE') in ('60', '59.94'):
                for name in ('CAPTURE60', 'DRIFT60', 'READ60', 'STANDBY60'):
                    result[name.lower()] = [list(map(int, s.split()[2:])) for s in lines
                                            if s.startswith('GFX '+name+' ')]
            result['arm_writes'] = [s for s in lines if s.startswith('FUJIMOD patch: 0x')]
            result['centers'] = [s.split()[2:] for s in lines if s.startswith('GFX CENTER422 ')]
        if env.get('GFX50S2_PLAY') == '1':
            result['display'] = [s.split()[2:] for s in lines if s.startswith('GFX DISPLAY ')]
            result['scaler'] = [s.split()[2:] for s in lines if s.startswith('GFX SCALER ')]
            result['scaled'] = [s.split()[2:] for s in lines if s.startswith('GFX SCALED ')]
            result['panel'] = [s.split()[2:] for s in lines if s.startswith('GFX PANEL ')]
            if env.get('GFX50S2_PCM') == '1':
                result['audio_tx'] = [s.split()[2:] for s in lines if s.startswith('GFX PCMTX ')]
            result['play_writes'] = [s for s in lines if s.startswith('FUJIMOD patch: 0x')]
        if env.get('GFX50S2_PACKED422') == '1':
            result['packed_lines'] = [s for s in lines if s.startswith('GFX PACKED422 ')]
        return result


def movie_evidence(trace):
    """Only retain DMA block counts. No guest memory or simulated samples."""
    devices = trace['state']['bus']['devices']
    dma = next((d['state'] for d in devices if d['kind'] == 'xp4-dma'), None)
    need(dma and len(dma['channels']) > 8, 'Missing XP4 audio DMA state')
    counts = {str(i): dma['channels'][i]['completed'] for i in (4, 8)}
    need(counts['4'] > 0, 'No simulated movie audio input observed')
    return dict(completed_blocks=counts, source='XP4 silent audio model')


def vpu_evidence(devices):
    """Count requests only. Keep raw descriptors and guest addresses private."""
    vpu = next((d['state'] for d in devices if d['kind'] == 'xp4-mali-v61'), None)
    need(vpu and vpu['received'] > 0, 'No VPU queue requests observed')
    need(not vpu.get('encoded'), 'Unexpected simulated encoder output')
    commands = [header & 0xffff for _, page, header in vpu.get('history', []) if page == 0]
    return dict(received=vpu['received'], sent=vpu['sent'], frames_seen=vpu.get('frames_seen', 0),
                go=1001 in commands, set_options=commands.count(0x3f2), encoded=0)


def observations(scene, trace):
    """Export just the last two timing words for comparisons, never infer fps."""
    if scene != 'live' and scene not in MOVIE_SCENES:
        return {}
    devices = trace['state']['bus']['devices']
    sensor = next((d['state'] for d in devices if d['kind'] == 'imaging-sensor'), {})
    regs = sensor.get('command', {}).get('registers', {})
    words = {hex(off): '0x%08x' % regs[str(off)] for off in (0x194, 0x198) if str(off) in regs}
    result = dict(timing_words=words)
    if scene in MOVIE_SCENES:
        result['movie_audio'] = movie_evidence(trace)
    if scene == 'movie-probe':
        result['vpu'] = vpu_evidence(devices)
    return result


def check_build(build, scene):
    spec=json.loads((HERE/'pin.json').read_bytes())
    meta=json.loads((build/'build.json').read_bytes())
    exe=build/'fujimod-emulator'
    legacy = meta['patch'] == spec['previous_patch_sha256']
    sixty = meta['patch'] == spec['sixty_patch_sha256']
    uhd = sixty or meta['patch'] == spec['uhd_patch_sha256']
    sound = uhd or meta['patch'] == spec['sound_patch_sha256']
    playback = sound or meta['patch'] == spec['playback_patch_sha256']
    current = playback or meta['patch'] == spec['patch_sha256']
    sweep = current or meta['patch'] == spec['sweep_patch_sha256']
    arm = sweep or meta['patch'] == spec['arm_patch_sha256']
    packed = arm or meta['patch'] == spec['packed_patch_sha256']
    color = packed or meta['patch'] == spec['color_patch_sha256']
    studio = color or meta['patch'] == spec['studio_patch_sha256']
    intra = studio or meta['patch'] == spec['intra_patch_sha256']
    extended = intra or meta['patch'] == spec['limits_patch_sha256']
    hfr = extended or meta['patch'] == spec['hfr_patch_sha256']
    recorder = hfr or meta['patch'] == spec['record_patch_sha256']
    need(meta['commit']==spec['commit'] and (recorder or legacy or meta['patch']==spec['probe_patch_sha256'])
         and meta['executable']==sha(exe.read_bytes()),'Build does not match its receipt or the project pin.')
    need(scene != 'record' or recorder, 'Recording requires a build with the GFX50S II recording model.')
    need(scene != 'hfr' or hfr, 'High-speed recording requires the new clock model.')
    need(scene != 'extended' or extended, 'Rebuild for extended movie profiles.')
    need(scene != 'sixty' or sixty, 'Rebuild with --sixty for 60.000 fps timing.')
    need(scene != 'uhd' or uhd, 'Rebuild with --uhd for the UHD movie test.')
    need(scene != 'sound' or sound, 'Rebuild with --sound for the stereo test.')
    need(scene != 'playback' or playback, 'Rebuild with --playback for the GFX playback model.')
    need(scene != 'armgrain' or current, 'Rebuild for the ARM422 texture chart.')
    need(scene != 'sweep422' or sweep, 'Rebuild for the ARM422 precision sweep.')
    need(scene != 'arm422' or arm, 'Rebuild for the guest ARM422 transport.')
    need(scene != 'packed422' or packed, 'Rebuild for packed 4:2:2 readback.')
    need(scene != 'color422' or color, 'Rebuild for native 4:2:2 color grain.')
    need(scene != 'extended422' or studio, 'Rebuild for extended 4:2:2 recording.')
    need(scene != '422' or intra, 'Rebuild for 10-bit 4:2:2 recording.')
    need(not legacy or scene not in MOVIE_SCENES,
         'Movie scenes need the XP4 audio model. Rebuild in a new folder and pass --build.')
    return exe,meta


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--dat',type=Path,required=True,help='Local, exact GFX50S II 2.12 GXUP0005.DAT')
    p.add_argument('--r23',type=Path,help='Optional exact R23 RC1 ZIP, generated locally')
    p.add_argument('--build',type=Path,default=HERE/'build')
    p.add_argument('--out',type=Path,required=True,help='New local output folder')
    p.add_argument('--scene',choices=SCENES,default='menu')
    p.add_argument('--keys',default='',help='Optional extra keys e.g. dddr.  See README.')
    p.add_argument('--keep',action='store_true',help='Keep a PRIVATE full memory snapshot in the output')
    args=p.parse_args()
    need(args.r23 or args.scene not in R23_SCENES,'This scene needs --r23')
    actions,ms=timeline(args.scene,args.keys)
    build=local(args.build)
    exe,receipt=check_build(build,args.scene)
    out=local(args.out)
    need(not out.exists(),'--out must be a new folder')
    out.mkdir(mode=0o700,parents=True)
    env=session_env(args.scene)
    with TemporaryDirectory(dir=out,prefix='private-') as tmp:
        d=Path(tmp)
        hashes=prepare(args.dat,args.r23,build/'src',d)
        print('Verified',len(hashes),'preloads. Simulating',ms/1000,'guest seconds.',flush=True)
        args_cli=[exe,'boot','--camera',d/'camera.json','--cpu-backend','dynarmic',
                  '--seconds',str(ms/1000),'--wall-seconds','420','--screenshot',d/'screen.png']
        if actions:
            args_cli+=['--actions',json.dumps(actions,separators=(',',':'))]
        if args.keep:
            args_cli+=['--save-snapshot',d/'private.snap']
        run=replay(args_cli,d,env)
        steps=run['instructions']
        need(run['cpu_backend']=='dynarmic' and len(steps)==4 and min(steps)>0,'Incomplete XP4 session')
        need(not run['state']['failure'] and not run['discovery_callee_stubs'],'Stopped or stubbed guest')
        png=(d/'screen.png').read_bytes()
        need(png[:8]==b'\x89PNG\r\n\x1a\n' and len(png)>512,'No display recorded')
        result=dict(body='GFX50S II',version='2.12',mode='R23 RC1' if args.r23 else 'stock',
                    dat_sha256=DAT_HASH,application_sha256=RAM_HASH if args.r23 else None,
                    input_zip_sha256=ZIP_HASH if args.r23 else None,build=receipt,preloads=hashes,
                    scene=args.scene,extra_keys=args.keys,requested_ms=ms,instructions=steps,
                    cpu_backend=run['cpu_backend'],screen_size=struct.unpack_from('>II',png,16),
                    screen_sha256=sha(png),events=actions)
        result.update(observations(args.scene, run))
        (d/'screen.png').rename(out/'screen.png')
        if args.keep:
            (d/'private.snap').rename(out/'private.snap')
        (out/'report.json').write_text(json.dumps(result,indent=2)+'\n',encoding='utf-8')
    print('Recorded',out/'screen.png','\nInspect the screenshot to verify the menu. No hardware was tested.')


if __name__=='__main__':
    try:
        main()
    except (ValueError, KeyError, OSError, subprocess.SubprocessError) as exc:
        sys.exit('Stopped. '+str(exc))
