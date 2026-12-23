/* Original 2.12 AVC completion ABI. Keep the native muxer, PCM and timecode. */
#include "video.h"

typedef struct {
    u32 id, zero, address, high, size, offset;
    u32 headers[6], lens[3], count;
} Result;
_Static_assert(sizeof(Result) == 64, "Completion ABI");
typedef void (*Callback)(u32, u32, Result);
extern u32 xlab_encode(const u32 *, u32 *, u32, u32, u32, void *);

static int fail(u32 error) {
    SESSION->error = error;
    SESSION->busy = 0;
    return -1;
}

#ifdef XLAB_VIDEO_SIXTY
/* Read the two already-running XP4 interval counters. Never start,
 * stop or reset a peripheral. Either phase alone aliases slower rates.
 * The pair repeats after 10.01 seconds, longer than a single trial.
 * Bound the skew between reads so the near-alias at 50 ms is rejected.
 * This checks MOVDC completion cadence, not exposure uniqueness. */
static int error_ticks(u32 wanted, u32 actual, int period) {
    int d = (int)wanted - (int)actual;
    return d > period/2 ? d-period : d < -period/2 ? d+period : d;
}
__attribute__((noinline)) u32 on_time(u32 seq) {
    const u32 timer = 0xfff3c300;
    if ((WORD(timer) & 0x82) != 0x82 || WORD(timer+0x1c) != 900899 ||
        WORD(timer+0x4c) != 539999) return 0;
    for (int i = 0; i < 3; ++i) {
        u32 panel = WORD(timer+0x18);
        u32 os = WORD(timer+0x48);
        u32 end = WORD(timer+0x18);
        if (panel >= 900900 || os >= 540000 || panel-end > 128) continue;
        if (!seq) {
            SESSION->start_panel = panel;
            SESSION->start_os = os;
            return 1;
        }
        u32 expected1 = (SESSION->start_panel + seq*900) % 900900;
        u32 expected7 = (SESSION->start_os + (seq%3)*180000) % 540000;
        int a = error_ticks(expected1, panel, 900900);
        int b = error_ticks(expected7, os, 540000);
        return a >= -54000 && a <= 54000 && a-b >= -256 && a-b <= 256;
    }
    return 0;
}
/* The 4K queue can have one live encoder request when the muxer reaches
 * its limit. Service it exactly once, with the same clock and ownership
 * checks. The original clamp and the number of samples in the file stay
 * at frame_limit. This changes neither FHD nor lower-rate UHD. */
static u32 request_bound(void) {
    return SESSION->frame_limit + (SESSION->reserved[1] == 1);
}

/* Called after the MOVDC0 IRQ acknowledgement. Exclude preview. A bad
 * interval is sticky. The foreground path aborts through E0. */
void capture_stamp(void) {
    if (!SESSION->active || SESSION->reserved[0] != 6 || WORD(0xfff72008) != 0x101) return;
    u32 id = SESSION->captured;
    if (id < request_bound() && !SESSION->bad_stamp) {
        if (!on_time(id)) SESSION->bad_stamp = 1;
        else SESSION->captured = id + 1;
    }
}
#endif

int submit(const u32 *frame, Callback done) {
    if (SESSION->busy || SESSION->error || SESSION->active != 1) return -1;
    SESSION->busy = 1;
    const u32 id = frame[0], src = frame[2], seq = SESSION->seq, limit = SESSION->max_bytes;
    SESSION->source = src;
    SESSION->handle = id;
    SESSION->attempts++;
    const u32 index = (src - RESIZED) / OUT_STEP;
    const u32 handle = (id - FIRST_HANDLE) >> 16;
    /* 2.12 caller 0x23411bc writes frame[0]=id and frame[2..3]=(u64)src;
     * frame[1] at [fp,#-0x18] is uninitialized 8-byte alignment padding. */
    if (frame[3] || (u32)done != 0x0233ebc4 || index >= SLOTS || GROUP >= 2 ||
        src != RESIZED + index * OUT_STEP ||
#ifndef XLAB_VIDEO_SIXTY
        frame[1] != id + 0x128 ||
#endif
        handle >= HANDLES || id != FIRST_HANDLE + (handle << 16))
        return fail(1);
#ifdef XLAB_VIDEO_SIXTY
    if (SESSION->reserved[0] == 6) {
        u32 ready = SESSION->captured;
        if (SESSION->bad_stamp || ready <= seq || ready - seq > SLOTS) return fail(10);
    }
    if (seq >= request_bound() || (SESSION->reserved[0] == 6
        ? (limit != 333333 && limit != 250000 && limit != 166666)
        : (limit != CAP80 && limit != CAP120 && limit != CAP160)))
#else
    if (seq >= SESSION->frame_limit || (limit != CAP80 && limit != CAP120 && limit != CAP160))
#endif
        return fail(5);
    u32 pool = WORD(id + 0x7610);
    if (pool != 0x02dfd438 || WORD(pool + 0x50) != STREAM || WORD(pool + 0x60) != STREAM_LEN ||
        WORD(pool + 0x54) || !WORD(pool + 0x40))
        return fail(3);
    /* Reject a clipped width or an untouched bottom edge before submitting.
     * Descriptor pairs are independent of the lifetime of a MOV packet. */
    sync_dma();
    if (!(SESSION->seen & (1u << index))) {
        if (!edge(INPUT + index * IN_STEP, 0) || !edge(src, 0)) return fail(6);
        SESSION->seen |= 1u << index;
    }
    u32 frame_bytes = PITCH_BYTES * LINES;
#ifdef XLAB_VIDEO_SIXTY
    if (SHORT_FRAME) frame_bytes = 6144 * 1080;
    if (SESSION->reserved[1] == 1) {
        const u32 *lines = (const u32 *)ADDRESSES + index * LINE_COUNT;
        if (lines[0] != src || lines[LINE_COUNT-1] != src + 64 * (LINE_COUNT-1)) return fail(6);
        line_read(lines);
    } else {
#endif
#ifdef XLAB_VIDEO_UHD
#pragma clang loop unroll_count(16)
#endif
        for (u32 i = 0; i < frame_bytes; i += 64)
            invalidate(src + i);
#ifdef XLAB_VIDEO_SIXTY
    }
#endif
    sync_dma();
    /* 58 distinct 704 KiB slots, each tied to the original frame handle.
     * No reuse by sequence-number wrap while a handle is still owned. */
    u32 *packet = (u32 *)(STREAM + handle * SLOT_BYTES);
    u32 n = xlab_encode((const u32 *)src, packet, limit, seq, SESSION->mode,
                        (uint8_t *)packet + WORKSPACE);
    /* Any dirty lookup lines or bytes from a failed exact attempt must
     * also reach memory before this pool can return to the native encoder. */
#ifdef XLAB_VIDEO_SIXTY
    /* EX writes into the bounded packet and a single page-local PCM scratch. */
    for (u32 i = 0; i < limit; i += 64) clean((u32)packet+i);
    for (u32 i = WORKSPACE; i < WORKSPACE+640; i += 64) clean((u32)packet+i);
#else
    for (u32 i = 0; i < SLOT_BYTES; i += 64)
        clean((u32)packet + i);
#endif
    sync_dma();
    if (n < 64 || n > limit || packet[0] != 0x32323447 || packet[1] != seq || packet[2] < 5 ||
        packet[2] > 128 || packet[3] < 5 || packet[3] > 128 || packet[4] < 6 || packet[4] > limit ||
        n != 32 + packet[2] + packet[3] + packet[4])
        return fail(2);
    u32 s = (u32)(packet + 8), p = s + packet[2], d = p + packet[3];
    Result e = {id,         0, d, 0, packet[4], 0, {s, 0, p, 0, 0, 0}, {packet[2], packet[3], 0},
                seq ? 0 : 2};
    if (packet[7] >> 31) SESSION->compressed++;
    SESSION->packet = d;
    SESSION->size = packet[4];
    SESSION->seq++;
    done(0, 0, e);
    SESSION->busy = 0;
    return 0;
}
