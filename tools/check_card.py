"""Read-only R23 RC1 verification for the exact ZIP or its extracted root."""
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


def verify_file(name, data):
    size, digest = FILES[name]
    found = hashlib.sha256(data).hexdigest()
    need(len(data) == size and found == digest, 'Mismatch: ' + name)
    return found


def check(source):
    need(not source.is_symlink(),'Use the real path, not a symlink')
    if source.is_dir():
        entries={f.name for f in source.iterdir()}
        # Several camera models use the same names. Reporting a missing CFG
        # first could suggest adding it to an incompatible pair of boot files.
        verified = {}
        conflicts = []
        for name, (size, _) in FILES.items():
            if name not in entries:
                continue
            try:
                verified[name] = verify_file(name, read(source/name, size))
            except ValueError:
                conflicts.append(name)
        need(not conflicts, 'Mismatch with GFX50S II 2.12 R23 RC1: ' + ', '.join(conflicts)
             + '. Do not mix or overwrite boot files.')
        need(set(FILES)<=entries,'Missing: '+', '.join(sorted(set(FILES)-entries)))
        other=[]
        for name in entries-set(FILES):
            # FFDB is also found on camera-formatted cards. Only allow a real
            # directory at that name, without following a link or reading inside.
            if name.upper()=='FFDB' and stat.S_ISDIR((source/name).lstat().st_mode):
                continue
            if name.startswith('._') and name[2:] in FILES and mac_sidecar(source/name):
                continue
            if name.upper().endswith(('.BIN','.DAT','.CFG','.OK')) or name.upper().startswith('FF'):
                other.append(name)
        need(not other,'Unexpected root entries. Use a clean test folder/card: '+', '.join(sorted(other)))
    else:
        import io
        raw=read(source,274078)
        need(hashlib.sha256(raw).hexdigest()==ZIP_SHA,'Wrong ZIP digest')
        with zipfile.ZipFile(io.BytesIO(raw)) as z:
            need(z.namelist()==list(FILES),'Unexpected ZIP contents')
            verified={n:verify_file(n,z.read(n)) for n in FILES}
    for name, found in verified.items():
        print(name,FILES[name][0],found)
    print('PASS  R23 RC1 files only. This does not establish authenticity, bootability or hardware safety.')


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('path',type=Path)
    try:
        check(parser.parse_args().path.expanduser())
    except (OSError,ValueError,zipfile.BadZipFile) as exc:
        sys.exit('FAIL  '+str(exc))
