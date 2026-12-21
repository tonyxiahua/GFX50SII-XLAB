"""Run the real loader code from FFBOOT.BIN on a package, on the computer.

The camera unpacks FFBOOT.BIN with a short ARM program stored at the start of
FFBOOT.BIN itself. xlab/pack.py and the Mac emulator both unpack it in Python
instead, so neither shows that the camera's own code accepts a repacked file.
This tool executes that ARM code under Unicorn against empty memory and checks
what it leaves behind.

    .venv/bin/python -IB xlab/loader_check.py input/r23/GFX50SII-2.12-R23-800T-RC1.zip
    .venv/bin/python -IB xlab/loader_check.py out/some-build.zip --against input/r23/GFX50SII-2.12-R23-800T-RC1.zip

What runs (addresses in FFBOOT.BIN loaded at 0x05000000):
  0x05000000..0x05000108  LZ4 reader that unpacks the second-stage code to address 0
  0x05000704..0x05000898  LZ4 reader that unpacks the record pool to 0x06400000,
                          then the loop that copies every record into memory
What does not run: FFINIT.BIN (memory setup, reading the card, the CRC check),
the flash reads, the 2.12 fingerprint check, the cache and page table code, and
the camera application. Needs Unicorn 2.1.4 (Python bindings).
"""
import argparse
import hashlib
from pathlib import Path
import runpy
import struct
import sys

from unicorn import Uc, UcError, UC_ARCH_ARM, UC_MODE_ARM, UC_HOOK_MEM_UNMAPPED
from unicorn.arm_const import UC_CPU_ARM_CORTEX_A7, UC_ARM_REG_PC, UC_ARM_REG_SP, UC_ARM_REG_R0

pack = runpy.run_path(str(Path(__file__).with_name('pack.py')))
require, Package = pack['require'], pack['Package']

LOAD = 0x05000000
POOL = 0x06400000
RAM_END = 0x0423c000
CODE_SIZE = 0xd000
STAGE_A = (0x05000000, 0x05000108, 0x05000144)     # start, success, failure
RECORDS = (0x05000704, 0x05000898, 0x05000900)
# Bytes of the loader this tool depends on. If a later package changes the
# loader, these stop matching and the addresses above must be re-read.
LOADER_SPANS = ((0x000, 0x150), (0x400, 0xa40))


def sha(data):
    return hashlib.sha256(data).hexdigest()


def loader_fingerprint(boot):
    return {span: sha(boot[span[0]:span[1]]) for span in LOADER_SPANS}


def machine(boot):
    m = Uc(UC_ARCH_ARM, UC_MODE_ARM)
    m.ctl_set_cpu_model(UC_CPU_ARM_CORTEX_A7)
    m.mem_map(0, 0x08000000)                          # RAM seen by the loader, all zero
    m.mem_write(LOAD, boot)
    m.reg_write(UC_ARM_REG_SP, 0x07f00000)
    faults = []
    m.hook_add(UC_HOOK_MEM_UNMAPPED, lambda uc, kind, addr, size, value, _: faults.append(addr) or False)
    return m, faults


def run(m, faults, start, good, bad, budget):
    try:
        m.emu_start(start, good, count=budget)
    except UcError as exc:
        raise ValueError('Loader code faulted at 0x%08x: %s' % (m.reg_read(UC_ARM_REG_PC), exc))
    pc = m.reg_read(UC_ARM_REG_PC)
    require(not faults, 'Loader touched unmapped memory at 0x%08x' % (faults[0] if faults else 0))
    require(not bad <= pc < bad + 0x10, 'Loader rejected the data (reached its failure path at 0x%08x)' % bad)
    require(pc == good, 'Loader did not finish within the instruction budget (stopped at 0x%08x)' % pc)


def load_with_camera_code(boot):
    """Execute both readers and the record loop. Returns (stage-2 code, pool, RAM)."""
    require(len(boot) == pack['BOOT_SIZE'], 'FFBOOT.BIN has an unexpected size')
    src, n, rec, packed, pool_size = struct.unpack_from('<5I', boot, 0xc00)
    require(src == LOAD + 0x1000 and rec == LOAD + pack['START'], 'Unknown FFBOOT.BIN header')
    require(POOL + pool_size <= 0x07f00000 - 0x10000, 'Record pool would not fit below the test stack')
    m, faults = machine(boot)
    run(m, faults, *STAGE_A, budget=40 * (n + CODE_SIZE) + 10000)
    require(m.reg_read(UC_ARM_REG_R0) == CODE_SIZE, 'Second-stage code has the wrong length')
    code = bytes(m.mem_read(0, CODE_SIZE))
    m.mem_write(0, bytes(CODE_SIZE))                  # so RAM below holds records only
    run(m, faults, *RECORDS, budget=60 * (packed + 2 * pool_size) + 10000)
    pool = bytes(m.mem_read(POOL, pool_size))
    ram = bytes(m.mem_read(0, RAM_END))
    require(bytes(m.mem_read(LOAD, len(boot))) == boot, 'Loader overwrote FFBOOT.BIN')
    return code, pool, ram


def expected_ram(records):
    ram = bytearray(RAM_END)
    for address, data in records:
        ram[address:address + len(data)] = data
    return bytes(ram)


def check(pkg):
    """Compare the camera code's result with the Python model. Returns a summary."""
    code, pool, ram = load_with_camera_code(pkg.boot)
    n = struct.unpack_from('<I', pkg.boot, 0xc04)[0]
    model_code = pack['lz4_unpack'](pkg.boot[0x1000:0x1000 + n], CODE_SIZE)[0]
    require(code == model_code, 'Second-stage code differs from the Python reading')
    require(pool == pkg.pool, 'Record pool differs from the Python reading')
    require(ram == expected_ram(pkg.records), 'Memory after the record loop differs from the records')
    return {'code': sha(code), 'pool': sha(pool), 'ram': sha(ram),
            'records': len(pkg.records), 'packed': len(pkg.packed), 'loader': loader_fingerprint(pkg.boot)}


def main():
    parser = argparse.ArgumentParser(description='Run the loader code inside FFBOOT.BIN on the computer.')
    parser.add_argument('package', type=Path)
    parser.add_argument('--against', type=Path,
                        help='A reference package. Reports whether the loader code and second-stage code are the same.')
    args = parser.parse_args()
    pkg = Package.load(args.package)
    got = check(pkg)
    print('loader code ran to its success path twice')
    print('records %d, packed %d bytes' % (got['records'], got['packed']))
    print('second-stage code', got['code'])
    print('record pool      ', got['pool'])
    print('memory image     ', got['ram'])
    if args.against:
        ref = check(Package.load(args.against))
        for key, label in (('loader', 'loader code'), ('code', 'second-stage code'),
                           ('pool', 'record pool'), ('ram', 'memory image')):
            print('%-18s %s the reference' % (label, 'same as' if got[key] == ref[key] else 'DIFFERS from'))
        require(got['loader'] == ref['loader'] and got['code'] == ref['code'],
                'Loader or second-stage code differs from the reference')


if __name__ == '__main__':
    try:
        main()
    except (OSError, ValueError, KeyError, struct.error) as exc:
        sys.exit('FAIL: ' + str(exc))
