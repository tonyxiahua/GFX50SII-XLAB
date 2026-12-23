/* Switch only when the 2.12 FHD 29.97p movie setup owns both 16-slot pools. */
#include "video.h"

#define IN_ADDR(i) WORD(0x030f3ce8 + 16 * (i))
#define IN_LEN(i) WORD(0x030f3cf0 + 16 * (i))
#define IN_COUNT WORD(0x030f3ee8)
#define IN_QUEUE WORD(0x1fb280e0)
#define OUT_QUEUE WORD(0x1fb2820c)
#define ORIGINAL 0x72c000

static int stock_layout(void) {
    if (IN_QUEUE != 16 || OUT_QUEUE != 16 || IN_COUNT != 16 || GROUP >= 2) return 0;
    for (u32 i = 0; i < 16; i++) {
        if (IN_ADDR(i) != INPUT + i * ORIGINAL || IN_LEN(i) != ORIGINAL ||
            WORD(0x030f3cec + i * 16) || WORD(0x030f3cf4 + i * 16))
            return 0;
    }
    return 1;
}

static void pools(u32 count) {
    const u32 stride = count == SLOTS ? IN_STEP : ORIGINAL;
    for (u32 i = 0; i < 16; i++) {
        IN_ADDR(i) = INPUT + (i & (count - 1)) * stride;
        IN_LEN(i) = stride;
    }
    IN_COUNT = IN_QUEUE = OUT_QUEUE = count;
    sync_dma();
}

/* Updated once on teardown. Count is packets handed to the muxer,
 * not proof that a playable MOV reached the card. */
static void last_take(u32 error, u32 frames, u32 bounded) {
    volatile uint16_t *s = (volatile uint16_t *)0x0086fcc0;
    s[0] = error ? 'E' : bounded ? 'D' : 'E';
    s[1] = error ? '0' + error : bounded ? 'C' : 'X';
    s[3] = '0' + frames / 100;
    s[4] = '0' + frames / 10 % 10;
    s[5] = '0' + frames % 10;
    sync_dma();
}

u32 prepare(u32 mode, u32 rate, u32 unused, u32 row) {
    (void)unused;
    u32 width = ((u32 (*)(u32, u32))0x012ddae0)(mode, rate);
    u32 ceiling = PREF(1), duration = PREF(2), policy = PREF(3);
    if (PREF(0) != 1 || SESSION->active) return width;
    if (mode != 7 || rate != 2 || row != 0x0289492c || width != 1920 || ceiling > 2 ||
        duration > 2 || policy > 2) {
        last_take(9, 0, 0);
        return width;
    }
    if (!stock_layout()) {
        last_take(4, 0, 0);
        SESSION->error = 4;
        return width;
    }
    SESSION->seq = 0;
    SESSION->seen = 0;
    SESSION->busy = 0;
    SESSION->error = 0;
    SESSION->started++;
    SESSION->max_bytes = ceiling == 2 ? CAP160 : ceiling == 1 ? CAP120 : CAP80;
    SESSION->frame_limit = duration == 2 ? 300 : duration == 1 ? 150 : 60;
    SESSION->compressed = 0;
    SESSION->mode = policy;
    for (unsigned i = 0; i < SLOTS; i++) {
        edge(INPUT + i * IN_STEP, 1);
        edge(RESIZED + i * OUT_STEP, 1);
    }
    sync_dma();
    pools(SLOTS);
    SESSION->active = 1;
    sync_dma();
#ifdef XLAB_VIDEO_FHD
    return width;
#else
    return 2656;
#endif
}

u32 height(u32 mode, u32 rate) {
    if (SESSION->active && mode == 7 && rate == 2) return 1494;
    return ((u32 (*)(u32, u32))0x012ddc50)(mode, rate);
}

int finish(void *ctx, u32 op) {
    if (!SESSION->active) return ((int (*)(void *, u32))0x02341288)(ctx, op);
    SESSION->stopped++;
    SESSION->active = 0;
    sync_dma();
    pools(16);
    u32 err = SESSION->error;
    if (!err && (op || !SESSION->seq)) err = 8;
    last_take(err, SESSION->seq, SESSION->compressed);
    return 0;
}
