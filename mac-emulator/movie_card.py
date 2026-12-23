"""Read camera MOV files from FujiMod's private, sparse MBR/FAT32 image."""
import re
import struct

from images import need
import movie_arm422 as guest


def word(data, offset):
    return struct.unpack_from('<I', data, offset)[0]


def movie_from_card(card):
    """Single-clip callers must still reject an extra file."""
    return next(movies_from_card(card, 1))


def movies_from_card(card, expected, arm=False, *, optional=False):
    """Follow directory entries and FAT chains. Never mount or repair the image."""
    # Only the explicit timing-abort diagnostic permits zero or one
    # MOV. Positive recordings and the zero-file controls stay strict.
    need(not optional or (arm and expected == 1), 'Optional MOV is for one stopped ARM take')
    need(expected in (1, 2) or (arm and expected == 0), 'Expected one or two takes')
    length = card.seek(0, 2)

    def read(pos, n):
        need(0 <= pos <= length - n, 'Outside virtual card')
        card.seek(pos)
        data = card.read(n)
        need(len(data) == n, 'Short read from virtual card')
        return data

    mbr = read(0, 512)
    start = word(mbr, 454) * 512
    boot = read(start, 512)
    need(mbr[510:] == boot[510:] == b'\x55\xaa' and boot[82:90] == b'FAT32   '
         and boot[11:13] == b'\0\2', 'Expected FujiMod FAT32 with 512-byte sectors')
    size = boot[13] * 512
    reserved = int.from_bytes(boot[14:16], 'little')
    fat = start + reserved * 512
    fat_bytes = word(boot, 36) * 512
    data = fat + boot[16] * fat_bytes
    end = start + word(boot, 32) * 512
    need(size and not size & (size - 1) and start < fat < data < end <= length,
         'Invalid FAT32 geometry')
    limit = min((end - data) // size + 2, fat_bytes // 4)

    seen = set()

    def clusters(first, maximum):
        consumed = 0
        n = first
        while True:
            need(2 <= n < limit and n not in seen and consumed < maximum,
                 'Invalid or oversized FAT32 chain')
            seen.add(n)
            consumed += size
            yield read(data + (n - 2) * size, size)
            n = word(read(fat + n * 4, 4), 0) & 0x0fffffff
            if n >= 0x0ffffff8:
                break

    def entries(first):
        for block in clusters(first, 1024 * 1024):
            for pos in range(0, size, 32):
                row = block[pos:pos+32]
                if not row[0]:
                    return
                if row[0] in (0xe5, 46) or row[11] & 8:  # deleted, dot, LFN or volume
                    continue
                cluster = int.from_bytes(row[20:22], 'little') << 16 | int.from_bytes(row[26:28], 'little')
                yield row[:11], bool(row[11] & 16), cluster, word(row, 28)

    dcim = [n for name, folder, n, _ in entries(word(boot, 44)) if folder and name.rstrip() == b'DCIM']
    need(len(dcim) == 1, 'No unique DCIM folder')
    matches = []
    for folder, is_dir, first, _ in entries(dcim[0]):
        if not is_dir or not re.fullmatch(rb'[0-9]{3}[A-Z0-9_]{5}   ', folder):
            continue
        for name, is_subdir, n, length_bytes in entries(first):
            if not is_subdir and re.fullmatch(rb'[A-Z0-9_]{8}MOV', name):
                path = b'DCIM/' + folder[:8] + b'/' + name[:8] + b'.MOV'
                matches.append((path.decode('ascii'), n, length_bytes))
    if optional and not matches:
        return
    need(len(matches) == len({p.rsplit('/', 1)[1] for p, _, _ in matches}) == expected,
         f'Expected {expected} distinct MOV file(s) in DCIM')
    for path, first, length_bytes in sorted(matches):
        need(0 < length_bytes <= (guest.LIMIT if arm else 256 << 20), 'Empty or oversized MOV')
        payload = b''.join(clusters(first, length_bytes))
        need(len(payload) >= length_bytes, 'Truncated MOV on virtual card')
        yield path, payload[:length_bytes]
        del payload
