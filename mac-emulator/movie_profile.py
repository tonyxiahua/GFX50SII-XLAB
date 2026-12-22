"""GFX50S II 2.12 movie clock profiles for the simulator, never an update file."""
from fractions import Fraction
import struct

from images import need
import movie_arm422 as guest
from movie_geometry import FHD, geometry_rows, level_for


RATES = {'29.97': Fraction(30000, 1001), '59.94': Fraction(60000, 1001),
         **{str(hz): Fraction(hz) for hz in (60, 64, 120, 144, 240, 250)}}
MAX_SECONDS = {'29.97': 12, '59.94': 12, '60': 120, '64': 60, '120': 120,
               '144': 60, '240': 60, '250': 60}
CPU_BUDGET = {'59.94': 2, '60': 2, '64': 3, '120': 4, '144': 5, '240': 8, '250': 9}
SECOND_STEPS = {'64': 15, '144': 5, '250': 6}


def max_seconds(fps, size, chroma='420'):
    """Keep the original limits for unmodified FHD recordings and probes."""
    level_for(size, fps, chroma)
    return MAX_SECONDS[fps] if size == FHD else 60


def profile_time(actions, delay_ms=0):
    """Switch after setup at a fixed time, even in the delayed shutter control."""
    first = actions[-8]
    need(first.get('gpio') == dict(port=0, pin=0, high=False), 'Missing recording shutter')
    at = first['at_ms'] - delay_ms - 600
    need(actions[-9]['at_ms'] < at, 'Movie settings still in progress')
    return at


def profile_rows(fps):
    """Expected bytes and changes in the temporary 2.12 application RAM only."""
    need(fps in CPU_BUDGET, 'Unknown high-speed profile')
    # 04/04 and 06/06 are the paired recording and playback settings.
    rows = [(0x1b19aa2, b'\x04\x04', b'\x06\x06', 'Select the FHD 59.94 rate pair')]
    if fps == '59.94':
        return rows
    # The 64-byte FHD record contains fps * 100, movie and media timescales,
    # frame duration, frames per chunk and PCM samples per chunk.
    base = 0x2894aac
    hz = int(fps)
    # Keep the firmware's 60-entry groups. A 120-entry group would run
    # past the per-group frame metadata and overwrite the next descriptor.
    samples = 48000 * 60 // hz
    rows += [
        (base + 6, struct.pack('<H', 5994), struct.pack('<H', hz * 100), 'Integer FHD rate'),
        (base + 40, struct.pack('<5I', 60000, 60000, 1001, 60, 48048),
         struct.pack('<5I', hz * 1000, hz * 1000, 1000, 60, samples), 'MOV chunk timing'),
        # The PCM writer has its own sample count (MOVW r2). Leaving 48048
        # here makes stsz/stts disagree with stsc even if FFmpeg decodes it.
        (0x233372c, bytes.fromhex('b02b0be3'),
         struct.pack('<I', 0xe3002000 | ((samples & 0xf000) << 4) | (samples & 0xfff)),
         'PCM samples per group'),
        # MOVW/MOVT r1 for the Q16.16 encoder option 3003/9.
        (0x233f3f0, bytes.fromhex('a3100fe33b1040e3'),
         bytes.fromhex('001000e3') + struct.pack('<I', 0xe3401000 | hz), 'VPU frame rate'),
        # The 59.94 path normally reuses each 30-base timecode twice.
        # For integer rates count every picture and use the same non-drop
        # base for the guest counter, the day rollover and the tmcd track.
        (0x2336a30, bytes.fromhex('013003e2'), bytes.fromhex('003003e2'), 'One label per frame'),
        (0x2331854, bytes.fromhex('1e00a0e3'), struct.pack('<I', 0xe3a00000 | hz), 'Counter base'),
        (0x2343000, bytes.fromhex('e53cd5e5'), bytes.fromhex('0130a0e3'), 'Non-drop timecode'),
        (0x2343678, bytes.fromhex('1e20a0e3'), struct.pack('<I', 0xe3a02000 | hz), 'Timecode base'),
    ]
    if fps in SECOND_STEPS:
        # Each 60-picture group lasts 60/hz seconds. Replace the constant
        # used by both UMULLs with ceil(2^32 * 60/hz). Their high halves
        # give exactly 60,000 movie ticks and 48,000 * 60/hz PCM samples.
        factor = ((1 << 32) * 60 + hz - 1) // hz
        def half(value):
            return ((value & 0xf000) << 4) | (value & 0xfff)
        rows += [
            (0x2343d90, bytes.fromhex('d32d04e3622041e3'),
             struct.pack('<II', 0xe3002000 | half(factor), 0xe3402000 | half(factor >> 16)),
             'Fractional group multiplier'),
            (0x2343d9c, bytes.fromhex('233386e0'), bytes.fromhex('0330a0e1'), 'Movie group duration'),
            (0x2343dc4, bytes.fromhex('228388e0'), bytes.fromhex('0280a0e1'), 'Audio group duration'),
            (0x2343ddc, bytes.fromhex('e93300e3'), bytes.fromhex('e83300e3'), 'Integer timecode'),
        ]
    elif hz in (120, 240):
        # At finalization the 06 path treats a non-60.00 profile as 1001/1000
        # seconds per group. A group now lasts 1/2 or 1/4 second, so shift
        # both timescales by one or two bits before computing track lengths.
        shift = 1 if hz == 120 else 2
        rows += [
            (0x2343d9c, bytes.fromhex('233386e0'), struct.pack('<I', 0xe1a03026 | shift << 7),
             'Movie group duration'),
            (0x2343dc4, bytes.fromhex('228388e0'), struct.pack('<I', 0xe1a08028 | shift << 7),
             'Audio group duration'),
            (0x2343ddc, bytes.fromhex('e93300e3'), bytes.fromhex('e83300e3'), 'Integer timecode'),
        ]
    return rows


def movie_profile(fps, at, size=FHD, compact=False, restart=None, arm_code=None):
    arm = arm_code is not None
    need(not arm or (fps == '29.97' and at > guest.START), 'Unexpected ARM movie clock')
    clock = [] if fps == '29.97' else profile_rows(fps)
    rows = clock + geometry_rows(size, compact, arm=arm)
    if arm:
        rows.extend(guest.settings(arm_code))
    need(rows, 'Stock profile needs no changes')
    timed = [(guest.START if arm and row[0] == guest.INIT else at, row) for row in rows]
    timed.sort(key=lambda pair: pair[0])
    if restart is not None:
        # The guest restores the selected rate and the standby DMA table
        # after STOP. Leave the persistent tables and instructions alone.
        need(restart > at, 'Expected a later recording start')
        timed.extend((restart, row) for row in rows
                     if row[0] == 0x1b19aa2 or 0x30f3ce8 <= row[0] < 0x30f3de8)
    return ''.join(f'[[patch]]\nat_ms = {when}\naddress = {address}\n'
                   f'original_hex = "{before.hex()}"\npatched_hex = "{after.hex()}"\n'
                   f'reason = "{reason}"\n'
                   for when, (address, before, after, reason) in timed)


def check_capture(vpu, counters, ratio, fps, seconds, takes=1, arm=False):
    """Independently require guest requests, clock, frame count and a clean drain."""
    rate = RATES[fps]
    period = 54000000 / rate
    expected = round(rate) * seconds
    budget = guest.BUDGET if arm else 1 if fps == '29.97' else CPU_BUDGET[fps]
    need(counters['receiver_period_ticks'] == period and ratio == [budget, 1],
         'Movie clock switch missing')
    need(counters['resz_jobs'] == takes * expected and
         vpu['frames_seen'] == vpu['encoded'] == expected,
         f"Expected {expected} frames per take, scaled {counters['resz_jobs']} total, "
         f"received {vpu['frames_seen']}, encoded {vpu['encoded']}")
    # The two stock 3003 values use truncated decimal rates.
    q16 = {'29.97': 1964113, '59.94': 3928227}.get(fps, int(rate) << 16)
    need(vpu.get('movie_params', {}).get('9') == [q16], 'Unexpected 3003 frame rate')
    need(not vpu.get('pending') and not vpu.get('outbox'), 'Movie queue did not drain')
    first, last, shortest, longest = vpu['movie_timing']
    need(0 < first < last < vpu['movie_stop_tick'], 'Invalid complete frame timeline')
    measured = 54000000 * (expected - 1) / (last - first)
    need(abs(measured / float(rate) - 1) <= 0.005 and
         period / 2 < shortest <= longest < period * 3 / 2, 'Irregular movie input cadence')
    return dict(measured_full_hz=round(measured, 4),
                input_span_ms=round((last - first) / 54000, 3),
                shortest_interval_ms=round(shortest / 54000, 3),
                longest_interval_ms=round(longest / 54000, 3),
                last_to_stop_ms=round((vpu['movie_stop_tick'] - last) / 54000, 3))
