"""Read-only R23 RC1 or explicit R23 Video verification for the exact ZIP or its extracted root."""
import argparse
import hashlib
from pathlib import Path
import stat
import struct
import sys
import zipfile

ZIP_SHA='cc7dc8d13b5ce8aa595e994d3461afb90dbc6b92d3e5eacf9790ce2cdc463392'
FILES={
    'FFINIT.BIN':(43112,'065879ba0e6a04d76d4c41367d4e00f9a772808361ca4c5d17905ffbea602000'),
    'FFBOOT.BIN':(230400,'c0dcce845067f9c14be702a9e9d5e0e056588eb925e1b43829c5890ca10c07a2'),
    'FFMOD.CFG':(258,'bbfc65b4f327493d80a508da99215d6ea8f4618cc269d7c3a7ef1f8d914cb6ed')
}

VIDEO_ZIP_SHA = '89c2d3d18fa9519608b79a215ea17740ff754f70544204e9bad7953e9dc00e83'
VIDEO_FILES = {
    'FFINIT.BIN': (43112, 'd7888d7043f70c7f918f02e197599e1b9d76fd239c8b6a3ad4c8136e6d53aac0'),
    'FFBOOT.BIN': (230400, '93ce1938d606c057323becb37c0b95a65af0a681a80b60c96e79457a0c403f94'),
    'FFMOD.CFG': FILES['FFMOD.CFG'],
}

VIDEO_11_ZIP_SHA = '59aaf0195f8dece48073a27a63d89e6d4667e80d044e42518419a4a573d29393'
VIDEO_11_FILES = {
    'FFINIT.BIN': (43112, '05dd6c51de6af6524f2e8926b71bcd873558680e6469ad25527372a00b1af771'),
    'FFBOOT.BIN': (230400, '6990aa05e5130eda889831c253ce508722ff7903fd310511faf27c6c9881ed3a'),
    'FFMOD.CFG': FILES['FFMOD.CFG'],
}

VIDEO_12_ZIP_SHA = 'c90bf178b75a4f257819b2bafb90f69ed62ebac97e17cab9da224678258e3000'
VIDEO_12_FILES = {
    'FFINIT.BIN': (43112, '11edbcb25f3f58b096ee616d1b06cc69265f27972a5ae389751429d78a88493e'),
    'FFBOOT.BIN': (230400, '947b12690c37119e63b2a7e8525e443a3f62f5ce795ece210c6c106a47b4fe92'),
    'FFMOD.CFG': FILES['FFMOD.CFG'],
}

VIDEO_FHD_ZIP_SHA = 'f9bf20b6bb789da9bb50176eb9a1e77f943131bad55a9942ef3784de74e328b7'
VIDEO_FHD_FILES = {
    'FFINIT.BIN': (43112, '469d5b5a20345a8e05f8d8aaadfe18eb671c0efbf420115a3e45b43b5f56a724'),
    'FFBOOT.BIN': (230400, '2bc99a085d765f874879687ab8f5445187e6f6cd3f55d392ab52afa93b63adf8'),
    'FFMOD.CFG': FILES['FFMOD.CFG'],
}


VIDEO_UHD_ZIP_SHA = '380f4ff0238e7d497e39cb454502d1b7c65feef4dfdfeec3287d5f7f4cd2c1e8'
VIDEO_UHD_FILES = {
    'FFINIT.BIN': (43112, '298937e3126828cf6a1077d937bb1ad4a1b943b266c3d349331c80088e66e489'),
    'FFBOOT.BIN': (230400, 'ad82ceb2865935119b23e7f8c87eaec7555fc735e29b0f1c579c66347f9d26d8'),
    'FFMOD.CFG': FILES['FFMOD.CFG'],
}


VIDEO_SIXTY_ZIP_SHA = 'c7bb5b674dca96624ef9e716f9bf98e684484e4175292ff459fca9fb603bc82e'
VIDEO_SIXTY_FILES = {
    'FFINIT.BIN': (43112, '86373d44c8e6d7f51548aaa49dac80c638fa0fa7fce1468ae93096f69e7b7190'),
    'FFBOOT.BIN': (230400, 'a10453e392aa4c4197eade37e5ed692a662e8b5c6145e7d2779a717303e7d913'),
    'FFMOD.CFG': FILES['FFMOD.CFG'],
}


def need(ok, message):
    if not ok:
        raise ValueError(message)


def read(path, n):
    info=path.lstat()
    need(stat.S_ISREG(info.st_mode) and info.st_size==n,'Wrong type or size: '+path.name)
    with path.open('rb') as f:
        return f.read(n+1)


def mac_sidecar(path):
    """Recognize the bounded two-entry AppleDouble layout seen on macOS exFAT."""
    info = path.lstat()
    if not stat.S_ISREG(info.st_mode) or not 82 <= info.st_size <= 65536:
        return False
    with path.open('rb') as f:
        header = f.read(50)
    if len(header) != 50:
        return False
    signature = struct.unpack_from('>II16sH', header)
    if signature != (0x51607, 0x20000, b'Mac OS X        ', 2):
        return False
    first, start, length, second, offset, remainder = struct.unpack_from('>6I', header, 26)
    return (first == 9 and start == 50 and length >= 32 and second == 2
            and offset == start + length and offset + remainder == info.st_size)


def verify_file(name, data, files=None):
    if files is None:
        files = FILES
    size, digest = files[name]
    found = hashlib.sha256(data).hexdigest()
    need(len(data) == size and found == digest, 'Mismatch: ' + name)
    return found


def check(source, *, video_v1=False, video_v1_1=False, video_v1_2=False, video_fhd=False, video_uhd=False, video_sixty=False):
    need(sum((video_v1, video_v1_1, video_v1_2, video_fhd, video_uhd, video_sixty)) <= 1, 'Choose one R23 Video version')
    if video_sixty:
        files, label, expected_zip = VIDEO_SIXTY_FILES, 'R23 Video V1.4.1 (1080/60P and UHD 60P)', VIDEO_SIXTY_ZIP_SHA
    elif video_uhd:
        files, label, expected_zip = VIDEO_UHD_FILES, 'R23 Video V1.3 (3840x2160)', VIDEO_UHD_ZIP_SHA
    elif video_fhd:
        files, label, expected_zip = VIDEO_FHD_FILES, 'R23 Video V1.2F (1920x1080)', VIDEO_FHD_ZIP_SHA
    elif video_v1_2:
        files, label, expected_zip = VIDEO_12_FILES, 'R23 Video V1.2 (2656x1494)', VIDEO_12_ZIP_SHA
    elif video_v1_1:
        files, label, expected_zip = VIDEO_11_FILES, 'R23 Video V1.1', VIDEO_11_ZIP_SHA
    elif video_v1:
        files, label, expected_zip = VIDEO_FILES, 'R23 Video V1', VIDEO_ZIP_SHA
    else:
        files, label, expected_zip = FILES, 'R23 RC1', ZIP_SHA
    need(not source.is_symlink(),'Use the real path, not a symlink')
    if source.is_dir():
        entries={f.name for f in source.iterdir()}
        # Several camera models use the same names. Reporting a missing CFG
        # first could suggest adding it to an incompatible pair of boot files.
        verified = {}
        conflicts = []
        for name, (size, _) in files.items():
            if name not in entries:
                continue
            try:
                verified[name] = verify_file(name, read(source/name, size), files)
            except ValueError:
                conflicts.append(name)
        need(not conflicts, 'Mismatch with GFX50S II 2.12 ' + label + ': ' + ', '.join(conflicts)
             + '. Do not mix or overwrite boot files.')
        need(set(files)<=entries,'Missing: '+', '.join(sorted(set(files)-entries)))
        other=[]
        for name in entries-set(files):
            # FFDB is also found on camera-formatted cards. Only allow a real
            # directory at that name, without following a link or reading inside.
            if name.upper()=='FFDB' and stat.S_ISDIR((source/name).lstat().st_mode):
                continue
            if name.startswith('._') and name[2:] in files and mac_sidecar(source/name):
                continue
            if name.upper().endswith(('.BIN','.DAT','.CFG','.OK')) or name.upper().startswith('FF'):
                other.append(name)
        need(not other,'Unexpected root entries. Use a clean test folder/card: '+', '.join(sorted(other)))
    else:
        import io
        raw=read(source,274078)
        need(hashlib.sha256(raw).hexdigest()==expected_zip,'Wrong ZIP digest')
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            need(z.namelist()==list(files),'Unexpected ZIP contents')
            verified={n:verify_file(n,z.read(n),files) for n in files}
    for name, found in verified.items():
        print(name,files[name][0],found)
    print('PASS  ' + label + ' files only. This does not establish authenticity, bootability or hardware safety.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path',type=Path)
    group = parser.add_mutually_exclusive_group()
    group.add_argument('--video-v1', action='store_true', help='Check the original Video V1 files')
    group.add_argument('--video-v1-1', action='store_true', help='Check the Video V1.1 menu revision')
    group.add_argument('--video-v1-2', action='store_true', help='Check V1.2 2656x1494 files')
    group.add_argument('--video-fhd', action='store_true', help='Check V1.2F 1920x1080 files')
    group.add_argument('--video-uhd', action='store_true', help='Check V1.3 3840x2160 files')
    group.add_argument('--video-sixty', action='store_true', help='Check V1.4.1 60.000 fps files')
    args = parser.parse_args()
    try:
        check(args.path.expanduser(), video_v1=args.video_v1, video_v1_1=args.video_v1_1,
              video_v1_2=args.video_v1_2, video_fhd=args.video_fhd, video_uhd=args.video_uhd,
              video_sixty=args.video_sixty)
    except (OSError,ValueError,zipfile.BadZipFile) as exc:
        sys.exit('FAIL  '+str(exc))
