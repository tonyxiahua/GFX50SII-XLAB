/*
 * Fixed-geometry, freestanding H.264 High 4:2:2 Intra experiment for the
 * simulated GFX50S II. One slice per IDR. No host codec or lookup tables.
 * I_16x16 is only used for an exact prediction. Otherwise signal I_PCM.
 * All visible samples, including odd-row chroma, survive bit for bit.
 */
#include <stdint.h>

typedef uint32_t u32;
typedef uint8_t u8;
#ifdef XLAB_VIDEO_UHD
enum { W = 3840, H = 2160, PITCH = 10240 / 4, COLS = W / 16, BANDS = H / 16 };
#elif defined(XLAB_VIDEO_FHD)
enum { W = 1920, H = 1080, PITCH = 6144 / 4, COLS = W / 16, BANDS = (H + 15) / 16 };
#else
enum { W = 2656, H = 1494, PITCH = 7168 / 4, COLS = W / 16, BANDS = (H + 15) / 16 };
#endif
#ifdef XLAB_VIDEO_SIXTY
#define FRAME_HEIGHT (SHORT_FRAME ? 1080 : H)
#define FRAME_PITCH (SHORT_FRAME ? 1536 : PITCH)
#else
#define FRAME_HEIGHT H
#define FRAME_PITCH PITCH
#endif
#define INLINE static inline __attribute__((always_inline))

/* The card build also uses PCM in the independent detail slices. Keep
 * one copy of the larger routines in that fixed-size application region. */
#ifdef XLAB_CARD_422
#define SHARED static __attribute__((noinline))
#else
#define SHARED INLINE
#endif

typedef struct {
    u8 *p;
    u32 bits, count;
#if defined(XLAB_VIDEO_SIXTY) && defined(__ARM_NEON) && defined(__arm__)
    u8 *scratch;
#endif
} Bits;

INLINE void byte(Bits *b, u32 value) {
    u8 v = (u8)value;
    if (v <= 3 && b->p[-1] == 0 && b->p[-2] == 0) *b->p++ = 3;
    *b->p++ = v;
}

/* Append at most 16 significant bits. */
INLINE void put(Bits *b, unsigned n, u32 v) {
    b->bits = (b->bits << n) | v;
    b->count += n;
    while (b->count >= 8) {
        b->count -= 8;
        byte(b, b->bits >> b->count);
    }
}

SHARED void ue(Bits *b, u32 code) {
    unsigned n = 31 - __builtin_clz(code + 1);
    put(b, 2 * n + 1, code + 1);
}

INLINE void start(Bits *b, u8 header) {
    *b->p++ = 0;
    *b->p++ = 0;
    *b->p++ = 0;
    *b->p++ = 1;
    *b->p++ = header;
    b->bits = b->count = 0;
}

INLINE void align_bits(Bits *b) {
    if (b->count) put(b, 8 - b->count, 0);
}

INLINE void end(Bits *b) {
    put(b, 1, 1);
    align_bits(b);
}

SHARED void sps(Bits *b) {
    start(b, 0x67);
    put(b, 8, 122); /* High 4:2:2 */
    put(b, 8, 16);  /* constraint_set3_flag, intra only */
#ifdef XLAB_VIDEO_SIXTY
    put(b, 8, SHORT_FRAME ? 42 : SESSION->reserved[0] == 6 ? 52 : 51);
#else
    put(b, 8, W == 1920 ? 41 : 51);
#endif
    ue(b, 0);
    ue(b, 2);
    ue(b, 2);
    ue(b, 2); /* chroma and both depth offsets */
    put(b, 2, 0);
    ue(b, 0);
    ue(b, 2);
    ue(b, 1); /* 4-bit frame_num, POC type 2 */
    put(b, 1, 0);
#ifdef XLAB_VIDEO_SIXTY
    ue(b, SHORT_FRAME ? 119 : COLS - 1);
    ue(b, SHORT_FRAME ? 67 : BANDS - 1);
#else
    ue(b, COLS - 1);
    ue(b, BANDS - 1);
#endif
    put(b, 3, 7); /* progressive, direct 8x8, crop */
    ue(b, 0);
    ue(b, 0);
    ue(b, 0);
#ifdef XLAB_VIDEO_SIXTY
    ue(b, SHORT_FRAME ? 8 : 0);
#else
    ue(b, 16 * BANDS - H);
#endif
    put(b, 1, 1); /* VUI */
    put(b, 1, 1);
    put(b, 8, 1); /* square pixels */
    put(b, 3, 0); /* no overscan, video signal or chroma location */
    put(b, 1, 1);
    put(b, 16, 0);
#ifdef XLAB_VIDEO_UHD
    /* 4,3,2,1 are the four original movie timing rows. Keep fractional
     * clocks distinct in the H.264 VUI as well as the MOV time base. */
    unsigned i = SESSION->reserved[0];
    put(b, 16, (i == 4 || i == 1) ? 1001 : 1000);
#ifdef XLAB_VIDEO_SIXTY
    put(b, 16, i == 6);
    put(b, 16, i == 6 ? 120000 - 65536 : i == 4 ? 60000 : i == 3 ? 50000 : 48000);
#else
    put(b, 16, 0);
    put(b, 16, i == 4 ? 60000 : i == 3 ? 50000 : 48000);
#endif
#else
    put(b, 16, 1001);
    put(b, 16, 0);
    put(b, 16, 60000);
#endif
    put(b, 1, 1); /* fixed frame rate */
    put(b, 4, 0);
    end(b);
}

SHARED void pps(Bits *b) {
    start(b, 0x68);
    ue(b, 0);
    ue(b, 0);
    put(b, 2, 0); /* CAVLC, no bottom field */
    ue(b, 0);
    ue(b, 0);
    ue(b, 0);
    put(b, 3, 0);
    ue(b, 0);
    ue(b, 0);
    ue(b, 0);     /* signed zeros */
    put(b, 3, 4); /* deblocking control present */
    end(b);
}

SHARED void slice(Bits *b, u32 seq) {
    start(b, 0x65);
    ue(b, 0);
    ue(b, 7);
    ue(b, 0);
    put(b, 4, 0);
    ue(b, seq & 1);
    put(b, 2, 0);
    ue(b, 0);
    ue(b, 1); /* disable filtering across PCM and prediction boundaries */
}

INLINE const u32 *line(const u32 *src, unsigned y) {
    unsigned h = FRAME_HEIGHT;
    return src + (y < h ? y : h - 1) * FRAME_PITCH;
}

/* The packed words carry Cb Y Cr Y ... with two unused high bits. */
INLINE u32 sample(const u32 *row, unsigned n) { return (row[n / 3] >> ((n % 3) * 10)) & 1023; }

/* Each group of three macroblocks covers an integral 128 bytes per
 * scanline. Compare with the predictor once before checking individual
 * blocks. The OR reduction includes every lane and has no hash collisions. */
#if defined(__ARM_NEON) && defined(__arm__)
#ifdef XLAB_VIDEO_UHD
#include "uhd_rows.h"
#else
INLINE int same48(const u32 *src, unsigned col, unsigned y) {
    uintptr_t p = (uintptr_t)(line(src, y - 1) + col / 3 * 32);
    _Static_assert(H % 2 == 0, "Paired scanlines require an even height");
    unsigned n = H - y < 16 ? H - y : 16;
    /* Eight predictor vectors in q8-q15. Two 64-byte loads per row,
     * OR-reduce all XOR lanes. Unaligned transfers are unnecessary. */
    __asm__ volatile("vldmia %[p], {d16-d31}\n"
                     "veor q7, q7, q7\n"
                     "add %[p], %[p], %[pitch]\n"
                     "1:\n"
                     ".rept 2\n"
                     "vldmia %[p]!, {d0-d7}\n"
                     "veor q0, q0, q8\n"
                     "veor q1, q1, q9\n"
                     "veor q2, q2, q10\n"
                     "veor q3, q3, q11\n"
                     "vorr q0, q0, q1\n"
                     "vorr q2, q2, q3\n"
                     "vorr q7, q7, q0\n"
                     "vorr q7, q7, q2\n"
                     "vldmia %[p], {d0-d7}\n"
                     "veor q0, q0, q12\n"
                     "veor q1, q1, q13\n"
                     "veor q2, q2, q14\n"
                     "veor q3, q3, q15\n"
                     "vorr q0, q0, q1\n"
                     "vorr q2, q2, q3\n"
                     "vorr q7, q7, q0\n"
                     "vorr q7, q7, q2\n"
                     "add %[p], %[p], %[stride]\n"
                     ".endr\n"
                     "subs %[n], %[n], #2\n"
                     "bne 1b\n"
                     "vorr d14, d14, d15\n"
                     "vmov %[p], %[n], d14\n"
                     : [p] "+&r"(p), [n] "+&r"(n)
                     : [stride] "r"(PITCH * 4 - 64), [pitch] "I"(PITCH * 4)
                     : "cc", "memory", "q0", "q1", "q2", "q3", "q7", "q8", "q9", "q10", "q11", "q12",
                       "q13", "q14", "q15");
    return !(p | n);
}
#endif
#endif

/* A 16-pixel block spans 11 or 12 packed words. Testing 12 never
 * crosses the final padded group. A mismatch can only cost a fast path. */
INLINE int same16(const u32 *a, const u32 *b, unsigned x) {
    unsigned i = (x * 2) / 3;
#ifdef XLAB_VIDEO_UHD
    /* No padding on a UHD row. Include the previous word at the edge. */
    if (i > PITCH - 12) i = PITCH - 12;
#endif
#if defined(__ARM_NEON) && defined(__arm__)
    u32 lo, hi;
    __asm__ volatile("vldmia %[a], {d0-d5}\n"
                     "vldmia %[b], {d6-d11}\n"
                     "veor q0, q0, q3\n"
                     "veor q1, q1, q4\n"
                     "veor q2, q2, q5\n"
                     "vorr q0, q0, q1\n"
                     "vorr q0, q0, q2\n"
                     "vorr d0, d0, d1\n"
                     "vmov %[lo], %[hi], d0\n"
                     : [lo] "=r"(lo), [hi] "=r"(hi)
                     : [a] "r"(a + i), [b] "r"(b + i)
                     : "memory", "q0", "q1", "q2", "q3", "q4", "q5");
    return !(lo | hi);
#else
    u32 diff = 0;
#pragma clang loop unroll(full)
    for (unsigned k = 0; k < 12; ++k)
        diff |= a[i + k] ^ b[i + k];
    return diff == 0;
#endif
}

#if defined(XLAB_VIDEO_SIXTY) && defined(__ARM_NEON) && defined(__arm__)
/* changed_rows covers all three blocks, including the two boundary
 * words. Compare only the start of each distinct run to the predictor. */
INLINE int vertical_changes(const u32 *src, unsigned x, unsigned y, u32 changes) {
    if (!y) return 0;
    unsigned start = (x * 2) / 3, stop = ((x + 16) * 2 + 2) / 3;
    const u32 *above = line(src, y - 1);
    for (; changes; changes &= changes - 1) {
        const u32 *row = line(src, y + __builtin_ctz(changes));
        if (same16(row, above, x)) continue;
        for (unsigned i = start; i < stop; ++i)
            if (row[i] != above[i]) return 0;
    }
    return 1;
}
#else
INLINE int vertical(const u32 *src, unsigned x, unsigned y) {
    if (!y) return 0;
    unsigned start = (x * 2) / 3, stop = ((x + 16) * 2 + 2) / 3;
    const u32 *above = line(src, y - 1);
    for (unsigned j = 0; j < 16 && j + y < FRAME_HEIGHT; ++j) {
        const u32 *row = line(src, y + j);
        if (same16(row, above, x)) continue;
        for (unsigned i = start; i < stop; ++i)
            if (row[i] != above[i]) return 0;
    }
    return 1;
}

#endif

/* A constant Cb/Y/Cr/Y pair repeats every four packed words (a,b,c,d).
 * The predictor supplies the first one or two samples before the block.
 * To reach the next 'a', consume 0/8/4 in-block samples at phases 0/1/2.
 * After eight full words, compare only the remaining 8/0/4 samples. */
INLINE int horizontal_row(const u32 *row, unsigned x) {
    unsigned index = (x * 2) / 3, phase = x * 2 - 3 * index;
    const u32 *p = row + index;
    u32 l = sample(row, x * 2 - 1);
    u32 u = sample(row, x * 2 - 4), v = sample(row, x * 2 - 2);
    u32 a = u | (l << 10) | (v << 20);
    u32 b = l | (u << 10) | (l << 20);
    u32 c = v | (l << 10) | (u << 20);
    u32 d = l | (v << 10) | (l << 20);
    u32 diff = 0;
    if (phase == 1) diff |= *p++ ^ b;
    if (phase) diff |= *p++ ^ c;
    if (phase) diff |= *p++ ^ d;
    diff |= (p[0] ^ a) | (p[1] ^ b) | (p[2] ^ c) | (p[3] ^ d);
    diff |= (p[4] ^ a) | (p[5] ^ b) | (p[6] ^ c) | (p[7] ^ d);
    if (phase != 1) {
        diff |= p[8] ^ a;
        diff |= (p[9] ^ b) & (phase == 2 ? 1023 : 0x3fffffff);
    }
    if (!phase) diff |= (p[10] ^ c) & 0xfffff;
    return !(diff & 0x3fffffff);
}

INLINE int horizontal(const u32 *src, unsigned x, unsigned y) {
    if (!x) return 0;
    for (unsigned j = 0; j < 16 && j + y < FRAME_HEIGHT; ++j) {
        const u32 *row = line(src, y + j);
        if (j && same16(row, row - FRAME_PITCH, x) &&
            row[(x * 2 - 4) / 3] == (row - FRAME_PITCH)[(x * 2 - 4) / 3] &&
            row[(x * 2 - 1) / 3] == (row - FRAME_PITCH)[(x * 2 - 1) / 3])
            continue;
        if (!horizontal_row(row, x)) return 0;
    }
    return 1;
}

/* Four 10-bit samples give five byte-aligned RBSP octets. */
SHARED void four(Bits *b, u32 a, u32 c, u32 d, u32 e) {
    /* The first byte is greater than 3, so the previous byte history
     * cannot trigger an escape. A nonzero third byte then rules out a
     * pair of zeros before any of the last three bytes. */
    u32 high = (a << 22) | (c << 12) | (d << 2) | (e >> 8);
    if (a >= 16 && (high & 0xff00)) {
        /* The packet has byte alignment. Keep these as byte stores in
         * the guest, even when the compiler can merge the first four. */
        volatile u8 *dst = b->p;
        dst[0] = (u8)(high >> 24);
        dst[1] = (u8)(high >> 16);
        dst[2] = (u8)(high >> 8);
        dst[3] = (u8)high;
        dst[4] = (u8)e;
        b->p += 5;
        return;
    }
    byte(b, a >> 2);
    byte(b, a << 6 | c >> 4);
    byte(b, c << 4 | d >> 6);
    byte(b, d << 2 | e >> 8);
    byte(b, e);
}

#if defined(XLAB_VIDEO_SIXTY) && defined(__ARM_NEON) && defined(__arm__)
/* A PCM row is 20 Y bytes and two 10-byte chroma rows. Try the
 * unescaped layout within the already checked 976-byte reservation.
 * If any group could require emulation prevention, restart this
 * macroblock after its header with the byte-wise writer. */
INLINE unsigned raw_group(u8 *p, u32 a, u32 c, u32 d, u32 e) {
    u32 high = (a << 22) | (c << 12) | (d << 2) | (e >> 8);
    u32 word = __builtin_bswap32(high);
    __builtin_memcpy_inline(p, &word, 4);
    p[4] = e;
    return (a < 16) | ((high & 0xff00) == 0);
}

/* The first sample has only three phases in a packed v210 word.
 * Specialize each shift and lane at compile time, once per changed row. */
INLINE u32 row_payload(const u32 *row, unsigned phase, u8 *luma, u8 *cb, u8 *cr) {
    u32 slow = 0;
#pragma clang loop unroll(full)
    for (unsigned k = 0; k < 4; k++) {
        unsigned i = phase + 8*k + 1;
        slow |= raw_group(luma + 5*k, sample(row, i), sample(row, i + 2),
                           sample(row, i + 4), sample(row, i + 6));
    }
#pragma clang loop unroll(full)
    for (unsigned k = 0; k < 2; k++) {
        unsigned i = phase + 16*k;
        slow |= raw_group(cb + 5*k, sample(row, i), sample(row, i + 4),
                           sample(row, i + 8), sample(row, i + 12));
        slow |= raw_group(cr + 5*k, sample(row, i + 2), sample(row, i + 6),
                           sample(row, i + 10), sample(row, i + 14));
    }
    return slow;
}

INLINE unsigned raw_pcm(u8 *start, const u32 *src, unsigned x, unsigned y, u32 changes) {
    while (changes) {
        unsigned j = __builtin_ctz(changes);
        changes &= changes - 1;
        unsigned end = __builtin_ctz(changes | 0x10000);
        const u32 *row = line(src, y + j);
        u8 *luma = start + 20 * j;
        u8 *cb = start + 320 + 10 * j;
        u8 *cr = cb + 160;
        u32 slow = 0;
        unsigned first = x*2/3;
        switch (x*2 - 3*first) {
        case 2: slow = row_payload(row+first, 2, luma, cb, cr); break;
        case 1: slow = row_payload(row+first, 1, luma, cb, cr); break;
        default: slow = row_payload(row+first, 0, luma, cb, cr); break;
        }
        if (slow) return 0;
        /* The entire 640-byte target is on one page. Load 20 Y and
         * 10 bytes of each chroma plane once, then repeat exact lanes. */
        unsigned count = end-j-1;
        if (count) {
            __asm__ volatile(
                "vld1.8 {d0,d1}, [%[y]]!\n"
                "vld1.32 {d2[0]}, [%[y]]!\n"
                "vld1.8 {d3}, [%[u]]!\n"
                "vld1.16 {d4[0]}, [%[u]]!\n"
                "vld1.8 {d5}, [%[v]]!\n"
                "vld1.16 {d6[0]}, [%[v]]!\n"
                "1:\n"
                "vst1.8 {d0,d1}, [%[y]]!\n"
                "vst1.32 {d2[0]}, [%[y]]!\n"
                "vst1.8 {d3}, [%[u]]!\n"
                "vst1.16 {d4[0]}, [%[u]]!\n"
                "vst1.8 {d5}, [%[v]]!\n"
                "vst1.16 {d6[0]}, [%[v]]!\n"
                "subs %[n],%[n],#1\n"
                "bne 1b\n"
                : [y] "+&r"(luma), [u] "+&r"(cb), [v] "+&r"(cr), [n] "+&r"(count)
                : : "cc", "memory", "q0", "q1", "q2", "q3");
        }
    }
    return 1;
}

SHARED void pcm(Bits *b, const u32 *src, unsigned x, unsigned y, u32 changes) {
    ue(b, 25);
    align_bits(b);
    /* Stage only the blocks spanning two pages. The 4K-aligned
     * scratch belongs to this frame handle, outside the payload. */
    int crossing = ((uintptr_t)b->p & 4095) > 4096-640;
    if (raw_pcm(crossing ? b->scratch : b->p, src, x, y, changes)) {
        if (crossing) {
            u8 *from = b->scratch, *to = b->p;
            while ((uintptr_t)to & 3) *(volatile u8 *)to++ = *from++;
#pragma clang loop unroll_count(8)
            while (to <= b->p + 636) {
                __builtin_memcpy_inline(to, from, 4);
                from += 4;
                to += 4;
            }
            while (to != b->p + 640) *(volatile u8 *)to++ = *from++;
        }
        b->p += 640;
        return;
    }
    u32 same = crossing ? 0 : ~changes;
#else
SHARED void pcm(Bits *b, const u32 *src, unsigned x, unsigned y) {
    ue(b, 25);
    align_bits(b);
    u32 same = 0;
    for (unsigned j = 1; j < 16; ++j) {
        if (same16(line(src, y + j), line(src, y + j - 1), x)) same |= 1u << j;
    }
#endif
#pragma clang loop unroll(full)
    for (unsigned plane = 0; plane < 3; ++plane) {
        unsigned delta = plane ? 4 : 2, base = plane ? 2 * (plane - 1) : 1;
        unsigned copy = 0;
        for (unsigned j = 0; j < 16; ++j) {
            const u32 *row = line(src, y + j);
            if ((same & (1u << j)) && copy) {
                if (plane) {
                    __builtin_memcpy_inline(b->p, b->p - 10, 10);
                    b->p += 10;
                } else {
                    __builtin_memcpy_inline(b->p, b->p - 20, 20);
                    b->p += 20;
                }
                continue;
            }
            u8 *first = b->p;
#pragma clang loop unroll(full)
            for (unsigned i = 0; i < 32; i += delta * 4) {
                unsigned n = x * 2 + i + base;
                four(b, sample(row, n), sample(row, n + delta), sample(row, n + 2 * delta),
                     sample(row, n + 3 * delta));
            }
            /* Reuse only a row with no escapes and no start code at
             * the join. Require the same trailing-zero state on entry
             * and exit so that the next replay is also safe. */
            copy = (unsigned)(b->p - first) == (plane ? 10u : 20u) &&
                   (first[-1] == 0) == (b->p[-1] == 0) && (first[-2] == 0) == (b->p[-2] == 0);
        }
    }
}

/* Little-endian metadata, then Annex B SPS, PPS, IDR. The simulated stream
 * transport checks this header before returning a single byte to the muxer. */
u32 arm422(const u32 *src, u32 *packet, u32 cap, u32 seq) {
    if (cap < 2048) return 0;
    packet[0] = 0;
    packet[1] = seq;
    u8 *base = (u8 *)packet, *prev = base + 32;
    Bits b = {prev, 0, 0};
#if defined(XLAB_VIDEO_SIXTY) && defined(__ARM_NEON) && defined(__arm__)
    _Static_assert(WORKSPACE % 4096 == 0 && WORKSPACE+640 <= SLOT_BYTES, "PCM scratch page");
    b.scratch = base + WORKSPACE;
#endif
    sps(&b);
    packet[2] = (u32)(b.p - prev);
    prev = b.p;
    pps(&b);
    packet[3] = (u32)(b.p - prev);
    prev = b.p;
    slice(&b, seq);
    u8 top[COLS];
#ifdef XLAB_VIDEO_SIXTY
    const unsigned h = FRAME_HEIGHT, columns = SHORT_FRAME ? 120 : COLS;
    const unsigned bands = (h + 15)/16;
#else
    const unsigned columns = COLS, bands = BANDS;
#endif
    u32 n_pcm = 0, n_v = 0;
#if defined(XLAB_VIDEO_SIXTY) && defined(__ARM_NEON) && defined(__arm__)
    _Static_assert(COLS % 3 == 0 && H % 16 == 0, "Complete 48x16 bands");
    unsigned first_pcm = COLS, last_pcm = 0;
    u32 changes = 0;
#endif
    for (unsigned row = 0; row < bands; ++row) {
#if defined(XLAB_VIDEO_SIXTY) && defined(__ARM_NEON) && defined(__arm__)
        unsigned first_top = first_pcm, last_top = last_pcm;
        first_pcm = COLS;
        last_pcm = 0;
#endif
        unsigned left = 0;
        unsigned run = 0;
        for (unsigned col = 0; col < columns; ++col) {
            /* I_PCM, alignment, worst-case emulation prevention, stop bit. */
            if ((u32)(b.p - base) > cap - 976) return 0;
            unsigned x = col * 16, y = row * 16;
#if defined(__ARM_NEON) && defined(__arm__)
#ifdef XLAB_VIDEO_SIXTY
            if (col >= run && col % 3 == 0) {
                changes = 0;
                if (row && y+16 <= h) {
                    unsigned n = vertical_run(src, col, y, columns);
                    run = col + n;
                    if (n && !left && (run <= first_top || col >= last_top) &&
                        (u32)(b.p - base) + n <= cap - 976) {
                        put_vertical(&b, n);
                        n_v += n;
                        col += n-1;
                        continue;
                    }
                }
            }
#else
            if (col % 3 == 0 && col + 3 <= COLS && row && same48(src, col, y)) {
                run = col + 3;
                if (!(left | top[col] | top[col + 1] | top[col + 2])) {
                    /* Three consecutive zero-residual vertical blocks.
                     * The last two packed octets are rotations of 0x4f. */
                    b.bits = (b.bits << 24) | 0x4f4f4f;
                    u32 code = b.bits >> b.count;
                    byte(&b, code >> 16);
                    *b.p++ = (u8)(code >> 8);
                    *b.p++ = (u8)code;
                    col += 2;
                    n_v += 3;
                    continue;
                }
            }
#endif
#endif
#if defined(XLAB_VIDEO_SIXTY) && defined(__ARM_NEON) && defined(__arm__)
            if (col >= run && !changes) changes = changed_rows(src, col, y);
            int v = col < run || vertical_changes(src, x, y, changes);
            int pred = v;
            if (!v) {
                pred = x != 0;
                for (u32 rows = changes; pred && rows; rows &= rows-1)
                    pred = horizontal_row(line(src, y + __builtin_ctz(rows)), x);
            }
#else
            int v = col < run || vertical(src, x, y);
            int pred = v || horizontal(src, x, y);
#endif
            if (pred) {
                /* I_16x16, chroma prediction, qp_delta=0. nC >= 8 next
                 * to I_PCM, 0 everywhere else. No residual AC or DC. */
                unsigned header = v ? 0x4f : 0x6b;
                if (left || (row && top[col]))
                    put(&b, 13, ((header >> 1) << 6) | 3);
                else
                    put(&b, 8, header);
                n_v += v;
            } else {
#if defined(XLAB_VIDEO_SIXTY) && defined(__ARM_NEON) && defined(__arm__)
                pcm(&b, src, x, y, changes);
#else
                pcm(&b, src, x, y);
#endif
                ++n_pcm;
#if defined(XLAB_VIDEO_SIXTY) && defined(__ARM_NEON) && defined(__arm__)
                if (first_pcm == COLS) first_pcm = col;
                last_pcm = col+1;
#endif
            }
            top[col] = left = !pred;
        }
    }
    end(&b);
    packet[4] = (u32)(b.p - prev);
    packet[5] = n_pcm;
    packet[6] = n_v;
    packet[7] = columns * bands - n_pcm - n_v;
    packet[0] = 0x32323447;
    return (u32)(b.p - base);
}
