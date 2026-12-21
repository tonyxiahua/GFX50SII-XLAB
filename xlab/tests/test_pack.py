"""Checks for xlab/pack.py. The synthetic part needs no firmware. The package
part runs only when a local trial ZIP is passed or found in input/r23/.

    python3 -IB xlab/tests/test_pack.py [path/to/trial.zip]
"""
import random
import runpy
import struct
import sys
import tempfile
import zlib
from pathlib import Path

root = Path(__file__).resolve().parents[2]
p = runpy.run_path(str(root / 'xlab' / 'pack.py'))
must = p['require']
R23_ZIP = 'cc7dc8d13b5ce8aa595e994d3461afb90dbc6b92d3e5eacf9790ce2cdc463392'


def rejects(func, *args, **kw):
    try:
        func(*args, **kw)
    except ValueError:
        return
    raise RuntimeError('unexpected acceptance: ' + func.__name__)


def synthetic():
    rng = random.Random(50)
    samples = [b'x' * 13, bytes(range(256)) * 9, b'abcabcabcabcabcabcabcabcabc' * 40, bytes(4000)]
    for _ in range(40):
        words = [bytes(rng.randrange(256) for _ in range(rng.randrange(1, 24))) for _ in range(12)]
        samples.append(b''.join(rng.choice(words) for _ in range(rng.randrange(1, 400))))
    for raw in samples:
        layout = p['lz4_plan'](raw, 16)
        packed = p['lz4_emit'](raw, layout)
        back, seen = p['lz4_unpack'](packed, len(raw))
        must(back == raw and seen == layout, 'LZ4 round trip')
        must(layout[-1][0] >= min(5, len(raw)), 'last bytes must stay literal')
        rejects(p['lz4_unpack'], packed, len(raw) + 1)
        rejects(p['lz4_unpack'], packed[:-1], len(raw))
    raw = samples[2]
    wrong = [(1, 1, 8), (len(raw) - 9, 0, 0)]
    rejects(p['lz4_emit'], b'abcdefghijklmnop' * 2, [(4, 3, 8), (20, 0, 0)])
    must(p['lz4_emit'](b'x' * 13, [(1, 1, 7), (5, 0, 0)]) is not None and wrong, 'overlap copy')

    records = [(0x826000, b'\x01\x02\x03'), (0x826004, b'\xaa' * 8), (0x900000, b'z')]
    pool = p['join_pool'](records)
    must(p['split_pool'](pool) == records and len(pool) % 4 == 0, 'pool round trip')
    rejects(p['join_pool'], [(0x826000, b'abcde'), (0x826004, b'x')])        # overlap
    rejects(p['join_pool'], [(0x900000, b'x'), (0x826000, b'x')])            # order
    rejects(p['join_pool'], [(0x1000, b'x')])                                # below memory
    rejects(p['join_pool'], [(0x0423bfff, b'xy')])                           # above memory
    rejects(p['join_pool'], [(0x826000, b'')])
    rejects(p['split_pool'], pool[:-8])
    rejects(p['split_pool'], pool + bytes(4))
    for bad in ('/Volumes/CARD/x', '/dev/disk4'):
        rejects(p['local_path'], bad)
    return len(samples)


def package(zip_path):
    Package, build, make_zip, sha = p['Package'], p['build'], p['make_zip'], p['sha']
    pkg = Package.load(zip_path)
    original = zip_path.read_bytes()

    same = build(pkg.head, pkg.init, pkg.cfg, pkg.records, pkg.layout)
    must(make_zip(same) == original, 'exact rebuild')
    if sha(original) == R23_ZIP:
        must(len(pkg.records) == 827 and len(pkg.pool) == 304988, 'R23 shape')

    with tempfile.TemporaryDirectory(dir=root) as tmp:
        tree = Path(tmp) / 'tree'
        p['write_tree'](pkg, tree)
        manifest, head, init, cfg, records, layout = p['read_tree'](tree)
        must(layout is not None and records == pkg.records, 'tree round trip')
        must(make_zip(build(head, init, cfg, records, layout)) == original, 'tree exact rebuild')

        # Change one byte of one record on disk: the build must replan and carry it.
        address, data = pkg.records[-1]
        target = tree / 'records' / ('%08x.bin' % address)
        target.write_bytes(data[:-1] + bytes([data[-1] ^ 0xff]))
        manifest, head, init, cfg, records, layout = p['read_tree'](tree)
        must(layout is None, 'changed tree must not reuse the old layout')
        files = build(head, init, cfg, records)
        new = Package(files['FFINIT.BIN'], files['FFBOOT.BIN'], cfg)
        must(new.records[:-1] == pkg.records[:-1] and new.records[-1][1] == target.read_bytes(), 'edit carried')
        must(new.head[:0xc08] == pkg.head[:0xc08] and new.head[0xc14:] == pkg.head[0xc14:], 'boot head untouched')
        must(files['FFINIT.BIN'][:0x4784] == pkg.init[:0x4784]
             and files['FFINIT.BIN'][0x478c:] == pkg.init[0x478c:], 'loader untouched')
        must(struct.unpack_from('<II', files['FFINIT.BIN'], 0x4784)
             == (230400, zlib.crc32(files['FFBOOT.BIN'])), 'length and CRC')
        must(len(files['FFBOOT.BIN']) == 230400, 'boot size')

    # A new record in free space, and the guards around size.
    extra = pkg.records + [(pkg.records[-1][0] + len(pkg.records[-1][1]) + 16, b'XLAB')]
    rejects(build, pkg.head, pkg.init, pkg.cfg, extra)                       # pool limit
    files = build(pkg.head, pkg.init, pkg.cfg, extra, allow_larger_pool=True)
    must(Package(files['FFINIT.BIN'], files['FFBOOT.BIN'], pkg.cfg).records == extra, 'added record')
    rng = random.Random(7)
    noise = pkg.records[:-1] + [(pkg.records[-1][0], bytes(rng.randrange(256) for _ in range(60000)))]
    rejects(build, pkg.head, pkg.init, pkg.cfg, noise, allow_larger_pool=True)  # does not fit FFBOOT

    # Damaged inputs are refused.
    boot = bytearray(pkg.boot)
    boot[40000] ^= 1
    rejects(Package, pkg.init, bytes(boot), pkg.cfg)
    rejects(Package, pkg.init[:-1], pkg.boot, pkg.cfg)
    return len(pkg.records)


def main():
    print('synthetic   ok,', synthetic(), 'LZ4 samples')
    given = [Path(a) for a in sys.argv[1:]]
    found = given or sorted((root / 'input' / 'r23').glob('*.zip'))
    if not found:
        print('package     skipped, no local trial ZIP')
        return
    for path in found:
        print('package     ok,', package(path.resolve()), 'records,', path.name)


if __name__ == '__main__':
    main()
