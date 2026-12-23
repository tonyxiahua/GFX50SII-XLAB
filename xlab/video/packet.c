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

int submit(const u32 *frame, Callback done) {
    if (SESSION->busy || SESSION->error || SESSION->active != 1) return -1;
    SESSION->busy = 1;
    const u32 id = frame[0], src = frame[2], seq = SESSION->seq, limit = SESSION->max_bytes;
    SESSION->source = src;
    SESSION->handle = id;
    SESSION->attempts++;
    const u32 index = (src - RESIZED) / OUT_STEP;
    const u32 handle = (id - FIRST_HANDLE) >> 16;
    if (frame[3] || (u32)done != 0x0233ebc4 || index >= SLOTS || GROUP >= 2 ||
        src != RESIZED + index * OUT_STEP || frame[1] != id + 0x128 || handle >= HANDLES ||
        id != FIRST_HANDLE + (handle << 16))
        return fail(1);
    if (seq >= SESSION->frame_limit || (limit != CAP80 && limit != CAP120 && limit != CAP160))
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
#ifdef XLAB_VIDEO_UHD
#pragma clang loop unroll_count(16)
#endif
    for (u32 i = 0; i < PITCH_BYTES * LINES; i += 64)
        invalidate(src + i);
    sync_dma();
    /* 58 distinct 704 KiB slots, each tied to the original frame handle.
     * No reuse by sequence-number wrap while a handle is still owned. */
    u32 *packet = (u32 *)(STREAM + handle * SLOT_BYTES);
    u32 n = xlab_encode((const u32 *)src, packet, limit, seq, SESSION->mode,
                        (uint8_t *)packet + WORKSPACE);
    /* Any dirty lookup lines or bytes from a failed exact attempt must
     * also reach memory before this pool can return to the native encoder. */
    for (u32 i = 0; i < SLOT_BYTES; i += 64)
        clean((u32)packet + i);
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
