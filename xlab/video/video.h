/* R23 RC1 / 2.12 only. All addresses are in the application, never flash. */
#ifndef XLAB_VIDEO_H
#define XLAB_VIDEO_H
#include <stdint.h>
#include <stddef.h>
typedef uint32_t u32;
typedef struct {
    u32 seq, started, stopped, error;
    u32 source, packet, attempts, size, handle;
    u32 max_bytes, seen, busy, compressed, mode, reserved[2];
    u32 active, frame_limit;
#ifdef XLAB_VIDEO_SIXTY
    u32 start_panel, start_os, captured, bad_stamp, drained;
#endif
} Session;
#define SESSION ((volatile Session *)0x0086fc00)
#define WORD(a) (*(volatile u32 *)(uintptr_t)(a))
#define PREF(i) WORD(0x0086fc80 + 4 * (i))
#ifdef XLAB_VIDEO_SIXTY
_Static_assert(offsetof(Session, drained) == 88 && sizeof(Session) == 92, "REC RUN state offset");
#define SHORT_FRAME (SESSION->reserved[1] == 2)
#endif
#define GROUP (*(volatile uint8_t *)0x02ea724c)
_Static_assert(offsetof(Session, active) == 64 && offsetof(Session, frame_limit) == 68,
               "Check the offsets used by hooks.S");
enum {
    INPUT = 0x705a3000,
#ifdef XLAB_VIDEO_UHD
    SLOTS = 4,
    IN_STEP = 0x1600000,
    OUT_STEP = 0x1600000,
    RESIZED = INPUT + SLOTS * IN_STEP,
    PITCH_BYTES = 10240,
    LINES = 2160,
    ALIGNED_LINES = 2160,
    EDGE_WORD = 2558,
#else
    SLOTS = 8,
#ifdef XLAB_VIDEO_FHD
    /* Stock 1920-pixel MOVDC. Use the first 8 input slots and pair
     * adjacent 0x440000 output slots to retain all packed scanlines. */
    IN_STEP = 0x72c000,
    RESIZED = 0x77863000,
    OUT_STEP = 0x880000,
    PITCH_BYTES = 6144,
    LINES = 1080,
    ALIGNED_LINES = 1088,
    EDGE_WORD = 1278,
#else
    IN_STEP = 0xa50000,
    OUT_STEP = 0xb50000,
    RESIZED = INPUT + SLOTS * IN_STEP,
    PITCH_BYTES = 7168,
    LINES = 1494,
    ALIGNED_LINES = 1504,
    EDGE_WORD = 1768,
#endif
#endif
    RING_END = 0x7bc63000,
    FIRST_HANDLE = 0x1fc26000,
    HANDLES = 58,
    STREAM = 0x43160000,
    STREAM_LEN = 0x02800000,
    SLOT_BYTES = 0xb0000,
    WORKSPACE = 0xa5000,
    CAP80 = 333666,
    CAP120 = 500500,
    CAP160 = 667333
};
_Static_assert(PITCH_BYTES * ALIGNED_LINES <= IN_STEP && IN_STEP <= OUT_STEP &&
                   INPUT + SLOTS * IN_STEP <= RESIZED &&
                   RESIZED + SLOTS * OUT_STEP <= RING_END,
               "Exceeds stock frame pool");
_Static_assert(HANDLES *SLOT_BYTES <= STREAM_LEN && CAP160 <= WORKSPACE &&
                   WORKSPACE + 40960 <= SLOT_BYTES,
               "Exceeds stock stream pool");

#ifdef XLAB_VIDEO_SIXTY
/* The unallocated tail of the original 16-slot ring is reserved only
 * for UHD 60P. Neither the input nor output DMA reaches these lists. */
enum {
    ADDRESSES = RESIZED + SLOTS * OUT_STEP,
    LINE_COUNT = PITCH_BYTES * LINES / 64
};
_Static_assert(ADDRESSES + SLOTS * LINE_COUNT * 4 <= RING_END && LINE_COUNT == 345600,
               "Room for all four cache-line lists");
void line_map(u32 *lines, u32 base);
void line_read(const u32 *lines);
#endif

#ifdef __arm__
static inline void sync_dma(void) { __asm__ volatile("dsb sy" ::: "memory"); }
static inline void clean(u32 a) { __asm__ volatile("mcr p15,0,%0,c7,c10,1" ::"r"(a) : "memory"); }
static inline void invalidate(u32 a) {
    __asm__ volatile("mcr p15,0,%0,c7,c6,1" ::"r"(a) : "memory");
}
/* Two packed words entirely within the last four active pixels.
 * Only in the two verified frame pools, before starting the capture. */
static inline int edge(u32 base, int mark) {
    const u32 offsets[] = {0, PITCH_BYTES, 743 * PITCH_BYTES, (LINES - 2) * PITCH_BYTES,
                           (LINES - 1) * PITCH_BYTES};
#ifdef XLAB_VIDEO_SIXTY
    const u32 fhd_offsets[] = {0, 6144, 743 * 6144, 1078 * 6144, 1079 * 6144};
    const unsigned small = SHORT_FRAME;
#endif
    for (unsigned k = 0; k < 5; k++) {
        u32 a = base + offsets[k] + EDGE_WORD * 4;
#ifdef XLAB_VIDEO_SIXTY
        if (small) a = base + fhd_offsets[k] + 1278 * 4;
#endif
        if (mark) {
            WORD(a) = WORD(a + 4) = 0xffffffff;
            clean(a);
        } else {
            invalidate(a);
            sync_dma();
            u32 left = WORD(a), right = WORD(a + 4);
            if (((left | right) & 0xc0000000) || !(left | right)) return 0;
        }
    }
    return 1;
}
#endif
#endif
