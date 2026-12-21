"""XLAB package tool for the GFX50S II 2.12 SD trial package.

Takes an existing three-file trial package (R23 RC1 or later XLAB builds) apart
into editable patch records and puts it back together. Runs on the computer
only: no network, no shell calls, no device access, never writes to a card.
Python 3.9+.

    python3 -IB xlab/pack.py info    input/r23/GFX50SII-2.12-R23-800T-RC1.zip
    python3 -IB xlab/pack.py unpack  input/r23/GFX50SII-2.12-R23-800T-RC1.zip out/r23-tree
    python3 -IB xlab/pack.py pack    out/r23-tree out/rebuilt.zip
    python3 -IB xlab/pack.py verify  input/r23/GFX50SII-2.12-R23-800T-RC1.zip

Package layout (learned from r23/upgrade.py):
  FFINIT.BIN  loader. Offset 0x4784 holds <u32 length, u32 crc32> of FFBOOT.BIN.
  FFBOOT.BIN  boot[:START] is the boot head. Offset 0xc08 holds
              <u32 load address, u32 packed size, u32 pool size>. The LZ4 block
              at START unpacks to the record pool.
  pool        repeated <u32 address, u32 length, data, pad to 4>, ending with
              an <0, 0> terminator. Each record is written into the running
              2.12 application memory.
"""
import argparse
import hashlib
import io
import json
from pathlib import Path
import stat
import struct
import sys
import zipfile
import zlib

NAMES = ('FFINIT.BIN', 'FFBOOT.BIN', 'FFMOD.CFG')
INIT_SIZE = 43112
BOOT_SIZE = 230400          # fixed file size of FFBOOT.BIN, zero padded
START = 33372               # start of the LZ4 block inside FFBOOT.BIN
LOAD = 0x05000000
INIT_FIELD = 0x4784         # <length, crc32> of FFBOOT.BIN inside FFINIT.BIN
BOOT_FIELD = 0xc08          # <address, packed size, pool size>
POOL_LIMIT = 304988         # largest pool known to run (R23). Larger is untested.
ADDR_MIN, ADDR_MAX = 0x20000, 0x0423c000
CFG_LIMIT = 4092
UNSAFE_ROOTS = ('/Volumes', '/media', '/run/media', '/mnt', '/dev')
ZIP_DATE = (2026, 12, 18, 0, 0, 0)


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def local_path(path):
    """Refuse cards, external volumes and device nodes."""
    full = Path(path).resolve()
    require(not any(full.is_relative_to(Path(root)) for root in UNSAFE_ROOTS),
            'Use an ordinary folder on the computer, not a card or device: ' + str(path))
    return full


def read_regular(path, limit):
    meta = path.lstat()
    require(stat.S_ISREG(meta.st_mode) and 0 < meta.st_size <= limit,
            'Not a regular file of expected size: ' + path.name)
    data = path.read_bytes()
    require(len(data) == meta.st_size, 'File changed while reading')
    return data


# ---------------------------------------------------------------- LZ4 block

def lz4_unpack(data, raw_size):
    """Bounded LZ4 block reader. Returns the bytes and the sequence layout."""
    require(0 < raw_size <= 16 << 20, 'Invalid pool size')
    i = 0
    out = bytearray()
    layout = []

    def read_len(v):
        nonlocal i
        if v == 15:
            while True:
                require(i < len(data), 'Truncated length')
                k = data[i]
                i += 1
                v += k
                if k < 255:
                    break
        return v

    while i < len(data):
        tok = data[i]
        i += 1
        lit = read_len(tok >> 4)
        require(i + lit <= len(data) and len(out) + lit <= raw_size, 'Invalid literal')
        out += data[i:i + lit]
        i += lit
        if i == len(data):
            layout.append((lit, 0, 0))
            break
        require(i + 2 <= len(data), 'Truncated reference')
        dist, = struct.unpack_from('<H', data, i)
        i += 2
        size = read_len(tok & 15) + 4
        require(0 < dist <= len(out) and len(out) + size <= raw_size, 'Invalid reference')
        if dist >= size:
            out += out[len(out) - dist:len(out) - dist + size]
        else:
            for _ in range(size):
                out.append(out[-dist])
        layout.append((lit, dist, size))
    require(len(out) == raw_size and i == len(data) and layout and layout[-1][1] == 0,
            'Short data stream')
    return bytes(out), layout


def lz4_emit(raw, layout):
    """Write an LZ4 block from a sequence layout. Checks every back-reference."""
    out = bytearray()
    i = 0

    def excess(length):
        if length >= 15:
            q, r = divmod(length - 15, 255)
            out.extend(b'\xff' * q)
            out.append(r)

    for j, (lit, dist, match) in enumerate(layout):
        last = j == len(layout) - 1
        require(0 <= lit <= len(raw) - i, 'Bad literal length')
        require((last and dist == match == 0) or (not last and match >= 4), 'Invalid sequence')
        out.append((min(lit, 15) << 4) | min(15, max(0, match - 4)))
        excess(lit)
        out += raw[i:i + lit]
        i += lit
        if not last:
            require(1 <= dist <= min(i, 65535) and i + match <= len(raw), 'Bad back-reference')
            require(raw[i:i + match] == bytes(raw[i - dist + k % dist] for k in range(match))
                    if dist < match else raw[i:i + match] == raw[i - dist:i - dist + match],
                    'Layout does not fit this data')
            out += struct.pack('<H', dist)
            excess(match - 4)
            i += match
    require(i == len(raw), 'Layout does not cover the data')
    return bytes(out)


def lz4_plan(raw, depth=96):
    """Pick an LZ4 sequence layout for new data: hash chains with lazy matching.
    Follows the standard end rules (last 5 bytes literal, no match starting in
    the last 12 bytes) so any conforming reader accepts it."""
    n = len(raw)
    table = {}
    layout = []
    limit = n - 12          # last position where a match may start
    end = n - 5             # matches must stop here

    def find(i):
        best_len, best_dist = 3, 0
        chain = table.get(raw[i:i + 4])
        if not chain:
            return best_len, best_dist
        probe = raw[i:i + 4]
        tries = depth
        for k in range(len(chain) - 1, -1, -1):
            j = chain[k]
            if i - j > 65535 or tries == 0:
                break
            tries -= 1
            if raw[j + best_len:j + best_len + 1] != raw[i + best_len:i + best_len + 1]:
                continue
            m = 4
            while m + 32 <= end - i and raw[j + m:j + m + 32] == raw[i + m:i + m + 32]:
                m += 32
            while m < end - i and raw[j + m] == raw[i + m]:
                m += 1
            if m > best_len:
                best_len, best_dist = m, i - j
        del probe
        return best_len, best_dist

    def insert(i):
        if i + 4 <= n:
            table.setdefault(raw[i:i + 4], []).append(i)

    i = anchor = 0
    while i < limit:
        length, dist = find(i)
        if not dist:
            insert(i)
            i += 1
            continue
        while i + 1 < limit:            # lazy: prefer a longer match one byte later
            insert(i)
            nxt_len, nxt_dist = find(i + 1)
            if nxt_dist and nxt_len > length:
                i += 1
                length, dist = nxt_len, nxt_dist
            else:
                break
        else:
            insert(i)
        layout.append((i - anchor, dist, length))
        for k in range(i + 1, i + length):
            insert(k)
        i += length
        anchor = i
    layout.append((n - anchor, 0, 0))
    return layout


# ---------------------------------------------------------------- records

def split_pool(pool):
    """Record pool -> ordered list of (address, data)."""
    records = []
    i = 0
    floor = ADDR_MIN
    while i + 8 <= len(pool):
        address, length = struct.unpack_from('<II', pool, i)
        i += 8
        if length == 0:
            require(address == 0 and i == len(pool) and records, 'Bad record terminator')
            return records
        require(floor <= address and address + length <= ADDR_MAX and i + length <= len(pool),
                'Record out of range at 0x%08x' % address)
        require(not any(pool[i + length:(i + length + 3) & ~3]), 'Non-zero record padding')
        records.append((address, pool[i:i + length]))
        floor = address + length
        i = (i + length + 3) & ~3
    raise ValueError('Missing record terminator')


def join_pool(records):
    """Ordered list of (address, data) -> record pool, with the same checks."""
    out = bytearray()
    floor = ADDR_MIN
    require(records, 'No records')
    for address, data in records:
        require(len(data) > 0, 'Empty record at 0x%08x' % address)
        require(floor <= address and address + len(data) <= ADDR_MAX,
                'Record overlaps the previous one or leaves memory: 0x%08x' % address)
        out += struct.pack('<II', address, len(data)) + data
        out += bytes(-len(data) % 4)
        floor = address + len(data)
    out += bytes(8)
    return bytes(out)


# ---------------------------------------------------------------- package

class Package:
    """One trial package held in memory."""

    def __init__(self, init, boot, cfg):
        require(len(init) == INIT_SIZE, 'FFINIT.BIN has an unexpected size')
        require(len(boot) == BOOT_SIZE, 'FFBOOT.BIN has an unexpected size')
        require(struct.unpack_from('<II', init, INIT_FIELD) == (len(boot), zlib.crc32(boot)),
                'FFINIT.BIN does not match this FFBOOT.BIN (length or CRC)')
        address, packed, raw_len = struct.unpack_from('<III', boot, BOOT_FIELD)
        require(address == LOAD + START and START + packed <= len(boot)
                and not any(boot[START + packed:]), 'Unknown FFBOOT.BIN layout')
        self.init, self.boot, self.cfg = init, boot, cfg
        self.head = boot[:START]
        self.packed = boot[START:START + packed]
        self.pool, self.layout = lz4_unpack(self.packed, raw_len)
        self.records = split_pool(self.pool)
        require(join_pool(self.records) == self.pool, 'Record pool does not round trip')

    @classmethod
    def load(cls, source):
        source = local_path(source)
        if source.is_dir():
            files = {n: read_regular(source / n, BOOT_SIZE) for n in NAMES}
        else:
            data = read_regular(source, 4 << 20)
            with zipfile.ZipFile(io.BytesIO(data)) as arc:
                require(sorted(arc.namelist()) == sorted(NAMES), 'ZIP must hold exactly the three files')
                require(all(arc.getinfo(n).file_size <= BOOT_SIZE for n in NAMES), 'Oversized ZIP member')
                files = {n: arc.read(n) for n in NAMES}
        require(len(files['FFMOD.CFG']) <= CFG_LIMIT, 'FFMOD.CFG too large')
        return cls(files['FFINIT.BIN'], files['FFBOOT.BIN'], files['FFMOD.CFG'])


def build(head, init, cfg, records, layout=None, allow_larger_pool=False, depth=96):
    """Assemble the three files. With `layout` the exact given LZ4 sequence
    layout is reused (byte-identical rebuild); otherwise a new one is planned."""
    pool = join_pool(records)
    require(allow_larger_pool or len(pool) <= POOL_LIMIT,
            'Record pool is %d bytes, above the %d known to run. Untested on any camera.'
            % (len(pool), POOL_LIMIT))
    packed = lz4_emit(pool, layout if layout is not None else lz4_plan(pool, depth))
    require(lz4_unpack(packed, len(pool))[0] == pool, 'Packed data did not round trip')
    room = BOOT_SIZE - START
    require(len(packed) <= room,
            'Packed records need %d bytes, only %d fit in FFBOOT.BIN' % (len(packed), room))
    boot = bytearray(head)
    require(len(boot) == START, 'Boot head has an unexpected size')
    struct.pack_into('<III', boot, BOOT_FIELD, LOAD + START, len(packed), len(pool))
    boot += packed
    boot += bytes(BOOT_SIZE - len(boot))
    new_init = bytearray(init)
    struct.pack_into('<II', new_init, INIT_FIELD, BOOT_SIZE, zlib.crc32(boot))
    files = {'FFINIT.BIN': bytes(new_init), 'FFBOOT.BIN': bytes(boot), 'FFMOD.CFG': cfg}
    Package(files['FFINIT.BIN'], files['FFBOOT.BIN'], cfg)   # re-read as a final check
    return files


def make_zip(files, date=ZIP_DATE):
    dest = io.BytesIO()
    with zipfile.ZipFile(dest, 'w', compression=zipfile.ZIP_STORED) as arc:
        for name in NAMES:
            entry = zipfile.ZipInfo(name, date_time=tuple(date))
            entry.create_system = 3
            entry.external_attr = 0o100644 << 16
            arc.writestr(entry, files[name])
    return dest.getvalue()


# ---------------------------------------------------------------- tree on disk

def write_tree(pkg, dest):
    dest = local_path(dest)
    require(not dest.exists(), 'Output folder already exists: ' + str(dest))
    (dest / 'records').mkdir(parents=True)
    listing = []
    for address, data in pkg.records:
        name = '%08x.bin' % address
        (dest / 'records' / name).write_bytes(data)
        listing.append({'address': '0x%08x' % address, 'length': len(data), 'file': name})
    (dest / 'head.bin').write_bytes(pkg.head)
    (dest / 'FFINIT.BIN').write_bytes(pkg.init)
    (dest / 'FFMOD.CFG').write_bytes(pkg.cfg)
    (dest / 'layout.csv').write_text(''.join('%d,%d,%d\n' % row for row in pkg.layout), encoding='ascii')
    manifest = {
        'format': 1,
        'source': {n: sha(d) for n, d in zip(NAMES, (pkg.init, pkg.boot, pkg.cfg))},
        'pool_sha256': sha(pkg.pool),
        'zip_date': list(ZIP_DATE),
        'records': listing,
    }
    (dest / 'manifest.json').write_text(json.dumps(manifest, indent=1) + '\n', encoding='ascii')
    return len(listing)


def read_tree(source):
    source = local_path(source)
    manifest = json.loads(read_regular(source / 'manifest.json', 1 << 20))
    require(manifest.get('format') == 1, 'Unknown tree format')
    records = []
    for item in manifest['records']:
        name = item['file']
        require(Path(name).name == name and name.endswith('.bin'), 'Bad record file name')
        records.append((int(item['address'], 16), read_regular(source / 'records' / name, 16 << 20)))
    records.sort(key=lambda r: r[0])
    head = read_regular(source / 'head.bin', START)
    init = read_regular(source / 'FFINIT.BIN', INIT_SIZE)
    cfg = read_regular(source / 'FFMOD.CFG', CFG_LIMIT)
    layout = None
    if sha(join_pool(records)) == manifest['pool_sha256'] and (source / 'layout.csv').exists():
        rows = read_regular(source / 'layout.csv', 4 << 20).decode('ascii').splitlines()
        layout = [tuple(map(int, row.split(','))) for row in rows]
    return manifest, head, init, cfg, records, layout


# ---------------------------------------------------------------- commands

def cmd_info(args):
    pkg = Package.load(args.package)
    spans = sorted(pkg.records, key=lambda r: -len(r[1]))[:8]
    print('records      ', len(pkg.records))
    print('pool bytes   ', len(pkg.pool), '(known-good limit %d)' % POOL_LIMIT)
    print('packed bytes ', len(pkg.packed), '(room %d, spare %d)'
          % (BOOT_SIZE - START, BOOT_SIZE - START - len(pkg.packed)))
    print('address range 0x%08x .. 0x%08x' % (pkg.records[0][0], pkg.records[-1][0] + len(pkg.records[-1][1])))
    print('largest records:')
    for address, data in spans:
        print('  0x%08x  %6d bytes' % (address, len(data)))
    for name, data in zip(NAMES, (pkg.init, pkg.boot, pkg.cfg)):
        print(sha(data), name)


def cmd_unpack(args):
    count = write_tree(Package.load(args.package), args.tree)
    print('Wrote', count, 'records to', args.tree)


def cmd_pack(args):
    manifest, head, init, cfg, records, layout = read_tree(args.tree)
    files = build(head, init, cfg, records, layout, args.allow_larger_pool)
    data = make_zip(files, manifest.get('zip_date', ZIP_DATE))
    target = local_path(args.output)
    require(target.suffix == '.zip', 'Output must end in .zip')
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open('xb') as out:
        out.write(data)
    require(read_regular(target, len(data)) == data, 'Read-back failed. Do not use this ZIP')
    print('unchanged records, original layout reused' if layout is not None
          else 'records changed, new LZ4 layout planned')
    for name in NAMES:
        print(sha(files[name]), name)
    print(sha(data), target.name)


def cmd_verify(args):
    """Prove both paths on a real package without writing anything."""
    source = local_path(args.package)
    pkg = Package.load(source)
    same = build(pkg.head, pkg.init, pkg.cfg, pkg.records, pkg.layout)
    require((same['FFINIT.BIN'], same['FFBOOT.BIN']) == (pkg.init, pkg.boot), 'Exact rebuild differs')
    print('exact rebuild   identical FFINIT.BIN and FFBOOT.BIN')
    if source.is_file():
        require(make_zip(same) == source.read_bytes(), 'Rebuilt ZIP differs from the input ZIP')
        print('exact rebuild   identical ZIP', sha(make_zip(same)))
    fresh = build(pkg.head, pkg.init, pkg.cfg, pkg.records)
    again = Package(fresh['FFINIT.BIN'], fresh['FFBOOT.BIN'], pkg.cfg)
    require(again.pool == pkg.pool and again.records == pkg.records, 'Replanned build changed the records')
    print('replanned build same %d records, packed %d bytes (original %d, room %d)'
          % (len(again.records), len(again.packed), len(pkg.packed), BOOT_SIZE - START))


def main():
    parser = argparse.ArgumentParser(description='XLAB package tool for the GFX50S II 2.12 trial package. Computer only.')
    sub = parser.add_subparsers(dest='command', required=True)
    p = sub.add_parser('info', help='Summarise a package')
    p.add_argument('package', type=Path)
    p.set_defaults(run=cmd_info)
    p = sub.add_parser('unpack', help='Write an editable tree of records')
    p.add_argument('package', type=Path)
    p.add_argument('tree', type=Path)
    p.set_defaults(run=cmd_unpack)
    p = sub.add_parser('pack', help='Build a ZIP from an edited tree')
    p.add_argument('tree', type=Path)
    p.add_argument('output', type=Path)
    p.add_argument('--allow-larger-pool', action='store_true',
                   help='Allow a record pool above the size known to run (untested on any camera)')
    p.set_defaults(run=cmd_pack)
    p = sub.add_parser('verify', help='Check that a package rebuilds byte for byte')
    p.add_argument('package', type=Path)
    p.set_defaults(run=cmd_verify)
    args = parser.parse_args()
    args.run(args)


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, struct.error, zipfile.BadZipFile) as exc:
        sys.exit('FAIL: ' + str(exc))
