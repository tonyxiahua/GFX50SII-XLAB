"""Checks for xlab/loader_check.py: the real loader code from FFBOOT.BIN, run
under Unicorn, on the original, a repacked, an edited and two damaged packages.
Needs Unicorn 2.1.4 and a local trial ZIP (argument, or found in input/r23/).

    .venv/bin/python -IB xlab/tests/test_loader.py [path/to/trial.zip]
"""
import runpy
import struct
import sys
from pathlib import Path

root = Path(__file__).resolve().parents[2]
lc = runpy.run_path(str(root / 'xlab' / 'loader_check.py'))
p = lc['pack']
must, Package, build, check = p['require'], p['Package'], p['build'], lc['check']


def rejects(boot):
    try:
        lc['load_with_camera_code'](bytes(boot))
    except ValueError:
        return
    raise RuntimeError('loader accepted damaged data')


def main():
    found = [Path(a) for a in sys.argv[1:]] or sorted((root / 'input' / 'r23').glob('*.zip'))
    must(found, 'Pass a local trial ZIP')
    pkg = Package.load(found[0].resolve())
    ref = check(pkg)

    files = build(pkg.head, pkg.init, pkg.cfg, pkg.records)            # new LZ4 layout
    new = Package(files['FFINIT.BIN'], files['FFBOOT.BIN'], pkg.cfg)
    must(new.packed != pkg.packed, 'expected a different packed block')
    got = check(new)
    must(all(got[k] == ref[k] for k in ('loader', 'code', 'pool', 'ram')), 'repacked result differs')

    records = list(pkg.records)
    address, data = records[len(records) // 2]
    records[len(records) // 2] = (address, bytes(b ^ 0x5a for b in data))
    extra = records + [(records[-1][0] + len(records[-1][1]) + 64, b'XLAB' * 300)]
    for changed, larger in ((records, False), (extra, True)):
        files = build(pkg.head, pkg.init, pkg.cfg, changed, allow_larger_pool=larger)
        got = check(Package(files['FFINIT.BIN'], files['FFBOOT.BIN'], pkg.cfg))
        must(got['loader'] == ref['loader'] and got['code'] == ref['code'] and got['ram'] != ref['ram'],
             'edited package result')

    boot = bytearray(pkg.boot)
    struct.pack_into('<I', boot, 0xc10, len(pkg.pool) - 4)             # wrong pool length
    rejects(boot)
    boot = bytearray(pkg.boot)
    boot[p['START'] + len(pkg.packed) - 1:p['START'] + len(pkg.packed)] = b''   # truncated block
    boot += b'\0'
    struct.pack_into('<I', boot, 0xc0c, len(pkg.packed) - 1)
    rejects(boot)
    print('loader      ok,', ref['records'], 'records: original, repacked, edited, enlarged, 2 damaged')


if __name__ == '__main__':
    main()
