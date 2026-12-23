/* Switch only when a supported 2.12 FHD mode owns both 16-slot pools. */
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
#ifdef XLAB_VIDEO_SIXTY
    if (error == 10) s[1] = '0';
#endif
    s[3] = '0' + frames / 100;
    s[4] = '0' + frames / 10 % 10;
    s[5] = '0' + frames % 10;
    sync_dma();
}

#ifdef XLAB_VIDEO_SIXTY
#define RATE_PAIR (*(volatile uint16_t *)0x1b19aa2)
u32 enter_sixty(void) {
    u32 choice = PREF(0);
    if (!SESSION->active) SESSION->drained = 0;
    if ((choice == 14 || choice == 50) && !SESSION->active && RATE_PAIR == 0x0404) {
        SESSION->reserved[1] = choice == 50 ? 2 : 1;
        RATE_PAIR = 0x0606;
        sync_dma();
    }
    return ((u32 (*)(void))0x012d1578)();
}
static void leave_sixty(void) {
    if (SESSION->reserved[1] && RATE_PAIR == 0x0606) RATE_PAIR = 0x0404;
    SESSION->reserved[1] = 0;
    sync_dma();
}
#endif

u32 prepare(u32 mode, u32 rate, u32 unused, u32 row) {
    (void)unused;
    u32 width = ((u32 (*)(u32, u32))0x012ddae0)(mode, rate);
    u32 ceiling = PREF(1), duration = PREF(2), policy = PREF(3);
#ifdef XLAB_VIDEO_UHD
    /* The UI stores the underlying native timing ID, never a UHD value
     * in the camera configuration. Reject stale choices and unrecognized rows
     * before touching the original buffers or reading the row. */
    u32 choice = PREF(0);
    if (!choice || SESSION->active) return width;
#ifdef XLAB_VIDEO_SIXTY
    int fast = choice == 14 || choice == 50;
    if (fast) {
        if (SESSION->reserved[1] != (choice == 50 ? 2 : 1) || mode != 7 || rate != 2 || row != 0x02894aac ||
            width != 1920 || ceiling > 2 || duration > 2 || policy ||
            WORD(row) != 0x06020700 || WORD(row+44) != 60000 || WORD(row+48) != 1000 ||
            WORD(row+52) != 60 || WORD(row+56) != 48000) {
            leave_sixty();
            last_take(9, 0, 0);
            return width;
        }
    }
#else
#define fast 0
#endif
    u32 index = (choice - 56) / 3;
    u32 nominal = index == 0 ? 30 : index == 1 ? 25 : 24;
    if (!fast && (index > 3 || choice != 56 + 3 * index || mode != 7 || rate != 2 ||
        row != 0x0289492c - index * 192 || width != 1920 || ceiling > 2 || duration > 2 ||
        policy > 1 || WORD(row) != (((4 - index) << 24) | 0x20700) ||
        WORD(row+44) != nominal*1000 || WORD(row+48) != (index == 0 || index == 3 ? 1001 : 1000) ||
        WORD(row+52) != nominal)) {
#else
    if (PREF(0) != 1 || SESSION->active) return width;
    if (mode != 7 || rate != 2 || row != 0x0289492c || width != 1920 || ceiling > 2 ||
        duration > 2 || policy > 2) {
#endif
        last_take(9, 0, 0);
        return width;
    }
    if (!stock_layout()) {
#ifdef XLAB_VIDEO_SIXTY
        leave_sixty();
#endif
        last_take(4, 0, 0);
        SESSION->error = 4;
        return width;
    }
#ifdef XLAB_VIDEO_SIXTY
    SESSION->captured = SESSION->bad_stamp = 0;
#endif
    SESSION->seq = 0;
    SESSION->seen = 0;
    SESSION->busy = 0;
    SESSION->error = 0;
    SESSION->started++;
    SESSION->max_bytes = ceiling == 2 ? CAP160 : ceiling == 1 ? CAP120 : CAP80;
#ifdef XLAB_VIDEO_UHD
#ifdef XLAB_VIDEO_SIXTY
    if (fast) {
        nominal = 60;
        SESSION->max_bytes = ceiling == 2 ? 333333 : ceiling == 1 ? 250000 : 166666;
    }
#endif
    SESSION->reserved[0] = fast ? 6 : 4 - index;
    SESSION->frame_limit = nominal * (duration == 2 ? 10 : duration == 1 ? 5 : 2);
#else
    SESSION->frame_limit = duration == 2 ? 300 : duration == 1 ? 150 : 60;
#endif
    SESSION->compressed = 0;
    SESSION->mode = policy;
#ifdef XLAB_VIDEO_SIXTY
    /* The two modes share four pairs of physical slots. Set the pitch
     * and padded height of both descriptor lists before activation. */
    u32 pitch = SHORT_FRAME ? 6144 : 10240, lines = SHORT_FRAME ? 1088 : 2160;
    for (unsigned i = 0; i < 2 * SLOTS; ++i) {
        u32 base = 0x0086ec00 + 0x210 + i * 48;
        WORD(base + 28) = WORD(base + 32) = pitch;
        WORD(base + 36) = lines;
    }
#endif
    for (unsigned i = 0; i < SLOTS; i++) {
        edge(INPUT + i * IN_STEP, 1);
        edge(RESIZED + i * OUT_STEP, 1);
    }
    sync_dma();
#ifdef XLAB_VIDEO_SIXTY
    if (fast && !SHORT_FRAME)
        for (unsigned i = 0; i < SLOTS; ++i)
            line_map((u32 *)ADDRESSES + i*LINE_COUNT, RESIZED + i*OUT_STEP);
#endif
    pools(SLOTS);
    SESSION->active = 1;
    sync_dma();
#ifdef XLAB_VIDEO_SIXTY
    return SHORT_FRAME ? 1920 : 3840;
#elif defined(XLAB_VIDEO_FHD)
    return width;
#elif defined(XLAB_VIDEO_UHD)
    return 3840;
#else
    return 2656;
#endif
}

u32 height(u32 mode, u32 rate) {
#ifdef XLAB_VIDEO_UHD
#ifdef XLAB_VIDEO_SIXTY
    if (SESSION->active && mode == 7 && rate == 2) return SHORT_FRAME ? 1080 : 2160;
#else
    if (SESSION->active && mode == 7 && rate == 2) return 2160;
#endif
#else
    if (SESSION->active && mode == 7 && rate == 2) return 1494;
#endif
    return ((u32 (*)(u32, u32))0x012ddc50)(mode, rate);
}

int finish(void *ctx, u32 op) {
#ifdef XLAB_VIDEO_SIXTY
    /* A cancelled start can reach the stock close path before prepare. */
    if (SESSION->reserved[1]) leave_sixty();
#endif
    if (!SESSION->active) return ((int (*)(void *, u32))0x02341288)(ctx, op);
    SESSION->stopped++;
    SESSION->active = 0;
    sync_dma();
    pools(16);
    u32 err = SESSION->error;
    if (!err && (op || !SESSION->seq)) err = 8;
#ifdef XLAB_VIDEO_SIXTY
    /* The status counts packets in the requested window. Do not add a
     * trailing work request to the recorded duration or the timecode. */
    u32 count = SESSION->seq;
    if (count > SESSION->frame_limit) {
        if (!err && SESSION->reserved[0] == 6) SESSION->drained = 1;
        count = SESSION->frame_limit;
    }
    last_take(err, count, SESSION->compressed);
#else
    last_take(err, SESSION->seq, SESSION->compressed);
#endif
    return 0;
}
