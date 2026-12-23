/*
 * Intra-only 10-bit 4:2:2 for the R23 movie task.
 * The existing lossless path is useful for flat test charts. A full field of
 * texture needs bounded residuals even when no two neighboring pixels agree.
 */
#ifdef XLAB_VIDEO_UHD
#include "video.h"
#define XLAB_VIDEO_SINGLE 1
#endif
#define XLAB_CARD_422 1
#include "../../mac-emulator/arm422.c"

#ifdef XLAB_VIDEO_SIXTY
/* Only exact full pictures. AVC samples are length-prefixed in this MOV. */
u32 xlab_encode(const u32 *src, u32 *packet, u32 cap, u32 seq, u32 policy, void *workspace) {
    (void)workspace;
    if (policy || cap > CAP160) return 0;
    u32 n = arm422(src, packet, cap, seq);
    if (n) {
        u8 *d = (u8 *)(packet + 8) + packet[2] + packet[3];
        u32 len = __builtin_bswap32(packet[4]-4);
        __builtin_memcpy_inline(d, &len, sizeof(len));
    }
    return n;
}
#else
/* Write aligned 32-bit words to the packet. An unfinished row may leave
 * 1..3 preceding bytes in the same aligned word. Carry them into the next row.
 * Only the compact DC slices use this writer. Their coefficient tokens end
 * in 1 and each nonempty level ends in TotalZeros=0 (one bit set). Prefixes
 * have at most 15 zero bits. The optional gradients have at most two
 * trailing zeros before the next prefix (22 zero bits would be needed
 * for a forbidden unescaped sequence). The fixed slice header and the permitted row
 * indices are checked exhaustively in the tests. PCM uses byte() escaping. */
typedef struct {
    u32 *p;
    u32 bits, n;
} Sink;
INLINE void append(Sink *b, u32 n, u32 v) {
    u32 left = 32 - b->n;
    if (n < left) {
        b->bits = (b->bits << n) | v;
        b->n += n;
    } else {
        *b->p++ = __builtin_bswap32((b->bits << left) | (v >> (n - left)));
        b->bits = v;
        b->n = n - left;
    }
}
INLINE void finish_bits(Sink *b) {
    append(b, 1, 1);
    if (b->n) *b->p = __builtin_bswap32(b->bits << (32 - b->n));
}
INLINE Sink align_begin(u8 *ptr) {
    unsigned leading = (uintptr_t)ptr & 3;
    const u8 *start = ptr - leading;
    u32 bits = 0;
    for (unsigned i = 0; i < leading; i++)
        bits = bits << 8 | start[i];
    return (Sink){(u32 *)start, bits, leading * 8};
}
#ifndef XLAB_VIDEO_SINGLE
INLINE void strip(Sink *b, unsigned first, unsigned seq) {
    unsigned n = 31 - __builtin_clz(first + 1);
    append(b, 2 * n + 1, first + 1);
    append(b, 12, 0x110);
    append(b, (seq & 1) ? 5 : 3, (seq & 1) ? 8 : 4);
    append(b, 14, 32 * 8 + 8 + 2);
}
#endif
typedef struct {
    u32 sample, n;
} Entry;
#ifndef XLAB_VIDEO_UHD
_Static_assert(sizeof(Entry) * 4096 == 32768, "Lookup memory");
/* Per DC macroblock 9 header bits + 35 Y + 36 Cb + 36 Cr at most.
 * Charge PCM as extra, allowing > 50% for emulation prevention.
 * At most 94 original bands plus at most 40 splits, including NAL prefix,
 * slice header and trailing bits. Include the final word padding. */
enum { DC_MAX = 128 + (COLS * BANDS * 116 + 7) / 8 + (BANDS + 40) * 20 + 3 };
_Static_assert(DC_MAX + 100 * 976 <= 333666 && DC_MAX + 256 * 976 <= 500500 &&
                   DC_MAX + 400 * 976 <= 667333,
               "Packet ceilings");
#endif
/* The first level in a one-coefficient block has no suffix until prefix
 * fourteen. Emit both its token and TotalZeros=0. */
INLINE Entry entry(int v) {
    if (!v) return (Entry){1, 1};
    if (v == 1 || v == -1) return (Entry){5 + 2 * (v < 0), 4};
    unsigned a = (u32)(v < 0 ? -v : v);
    unsigned x = 2 * a + (v < 0) - 4;
    if (x < 14) return (Entry){3, x + 2};
    if (x < 30) return (Entry){2 * x + 5, 20};
    return (Entry){2 * x + 8133, 29};
}
#ifndef XLAB_VIDEO_UHD
INLINE void emit(Sink *s, Entry e, u32 chr) {
    if (e.n <= 4 && e.sample != 3) {
        append(s, e.n, e.sample);
    } else {
        append(s, chr ? 7 : 6, chr ? 15 : 5);
        append(s, e.n, e.sample);
    }
}
static void lookup(Entry *table) {
    for (int i = -1023; i <= 1023; i++) {
        table[i + 1023] = entry(2 * i);
        table[i + 1023 + 2048] = entry((i * 16 + (i < 0 ? -5 : 5)) / 11);
    }
}
#endif
/* Four packed Cb/Y/Cr triples. Sum low and high separately from middle
 * so the carries stay in their own channels. Both line parities contribute.
 * This is a coarse preview outside the exact center, not a fine texture model. */
static inline u32 avg4(u32 a, u32 b, u32 c, u32 d) {
    const u32 mask = 0x3ff003ffu;
    u32 lh = (a & mask) + (b & mask) + (c & mask) + (d & mask);
    u32 m = a + b + c + d - lh;
    return (((lh >> 2) & mask) | ((m >> 2) & 0xffc00));
}
#ifdef XLAB_VIDEO_UHD
typedef struct {
    Entry table[256];
    u8 pixels[640];
} Workspace;
_Static_assert(sizeof(Workspace) <= SLOT_BYTES - WORKSPACE, "UHD workspace overflow");
#else
typedef struct {
    u32 a, b;
    unsigned n, m;
    int h, v;
    unsigned suffix;
} Pattern;
typedef struct {
    Entry table[4096];
    Pattern gradients[256];
    u8 pixels[640];
} Workspace;
_Static_assert(sizeof(Workspace) <= 40960, "Workspace overflow");

#endif
#ifndef XLAB_VIDEO_SINGLE
/* Low-frequency luma slopes are two more I16x16 DC coefficients. Levels
 * are even, avoid trailing ones, and do not create a long zero suffix at
 * the next level prefix. The last level is followed by TotalZeros=0. */
static int step_gradient(int k) {
    static const u8 values[8] = {2, 2, 6, 12, 22, 46, 94, 190};
    return k < 8 ? -values[k] : values[k - 8];
}
INLINE int pick(int d) {
    unsigned x = (d < 0 ? -d : d) | 1;
    unsigned l = 31 - __builtin_clz(x);
    return (l > 7 ? 7 : l) + (d >= 0 ? 8 : 0);
}
static void make_vectors(Pattern *g) {
    for (int h = 0; h < 16; h++)
        for (int v = 0; v < 16; v++) {
            int x = step_gradient(h), y = step_gradient(v);
            Entry t = entry(y);
            u32 s = (y > 3 || y < -3) ? 2 : 1;
            u32 a = x < 0 ? -x : x;
            unsigned code = 2 * a - 2 + (x < 0), prefix = code >> s;
            unsigned value =
                prefix < 15 ? (1u << s) | (code & ((1u << s) - 1)) : 4096 + code - (15u << s);
            unsigned count = prefix < 15 ? prefix + 1 + s : 28;
            g[h + v * 16] = (Pattern){
                t.sample >> 1, value, t.n - 1, count, x / 2, y / 2, s + (a > (3u << (s - 1)))};
        }
}
INLINE int clamp_val(int x, int hi) { return x < 0 ? 0 : x > hi ? hi : x; }
INLINE int calc_line(Sink *b, const Workspace *work, int target, int pred, int h, int v) {
    int y = target - pred;
    if ((unsigned)(h + 3) <= 6 && (unsigned)(v + 3) <= 6) {
        const Entry *e = work->table;
        emit(b, e[y + 1023], 0);
        return target;
    }
    const Pattern p = work->gradients[pick(h) + 16 * pick(v)];
    append(b, 9, 7);
    append(b, p.n, p.a);
    append(b, p.m, p.b);
    unsigned s = p.suffix;
    int level = y ? y * 2 : -1;
    unsigned mag = level < 0 ? -level : level;
    unsigned x = mag * 2 - 2 + (level < 0);
    unsigned prefix = x >> s;
    if (prefix < 15)
        append(b, prefix + 1 + s, (1u << s) | (x & ((1u << s) - 1)));
    else
        append(b, 28, 4096 + x - (15u << s));
    append(b, 4, 5);
    int r = target - p.h;
    return (clamp_val(r + p.v, 1023) + clamp_val(r - p.v, 1023) + 1) >> 1;
}
static __attribute__((noinline)) void row_dc(Sink *b, const u32 *p, const Workspace *work, int last,
                                             unsigned begin, unsigned end, unsigned quality) {
    const Entry *e = work->table;
    u32 old = 0x20080200;
    int pred = 512;
    const u32 *q = p + (last ? 1 : 6) * PITCH, *r = p + (last ? 4 : 9) * PITCH,
              *t = p + (last ? 5 : 14) * PITCH;
    p += (last ? 0 : 3) * PITCH;
    for (unsigned i = begin; i < end; i++) {
        unsigned start = (i * 8 + 3) / 3 * 4;
        u32 a = avg4(p[start], p[start + 4], q[start], q[start + 4]);
        u32 btm = avg4(r[start], r[start + 4], t[start], t[start + 4]);
        int vdiff = ((a >> 10) & 1023) - ((btm >> 10) & 1023);
        int hdiff = ((p[start] & 0xffc00) + (q[start] & 0xffc00) + (r[start] & 0xffc00) +
                     (t[start] & 0xffc00)) >>
                    12;
        a = (a & btm) + (((a ^ btm) & 0x3feffbfe) >> 1);
        int y = (int)((a >> 10) & 1023) - (int)((old >> 10) & 1023);
        int u = (int)(a & 1023) - (int)(old & 1023);
        int v = (int)(a >> 20) - (int)(old >> 20);
        old = a;
        append(b, 9, 35);
        int target = (a >> 10) & 1023;
        if (quality)
            pred = calc_line(b, work, target, pred, (hdiff - target) * 2, vdiff);
        else
            emit(b, e[y + 1023], 0);
        emit(b, e[u + 3071], 1);
        emit(b, e[v + 3071], 1);
    }
}
#endif
INLINE void nal_size(u8 *start, u8 *end) {

    volatile u8 *dest = start;
    u32 size = (u32)(end - start) - 4;
    dest[0] = size >> 24;
    dest[1] = size >> 16;
    dest[2] = size >> 8;
    dest[3] = size;
}
#include "pcm_neon.h"
#ifdef XLAB_VIDEO_SINGLE
#include "single.h"
#else
static u32 bounded(const u32 *src, u32 *packet, u32 cap, u32 seq, Workspace *work) {
    if (cap < 333666) return 0;
    u8 *base = (u8 *)packet, *head = base + 32;
    Bits b = {head, 0, 0};
    packet[0] = 0;
    packet[1] = seq;
    sps(&b);
    packet[2] = (u32)(b.p - head);
    head = b.p;
    pps(&b);
    packet[3] = (u32)(b.p - head);
    head = b.p;
    lookup(work->table);
    make_vectors(work->gradients);
    unsigned half = cap >= 667333 ? 10 : cap >= 500500 ? 8 : 5;
    for (unsigned j = 0; j < BANDS; j++) {
        unsigned full = 4 * half * half;
        unsigned covered = j > BANDS / 2 - half ? (j - (BANDS / 2 - half)) * 2 * half : 0;
        unsigned pending = full > covered ? full - covered : 0;
        /* One band with all three luma coefficients needs at most 62
         * more bits per block. Reserve the worst case for all future
         * bands first, then spend up to 1287 extra bytes here. */
        int allow =
            (int)cap - (int)(b.p - base) - (int)(DC_MAX - j * COLS * 116 / 8 + pending * 976);
        unsigned quality = (allow > 1500);
        unsigned take = (j >= BANDS / 2 - half && j < BANDS / 2 + half);
        unsigned first = 0;
        unsigned bound = take ? COLS / 2 - half : COLS;
        for (;;) {
            unsigned worst = (bound - first) * (quality ? 178 : 116);
            if ((u32)(b.p - base) + 20 + (worst + 7) / 8 > cap) return 0;
            u8 *st = b.p;
            start(&b, 0x65);
            Sink bits = align_begin(b.p);
            strip(&bits, j * COLS + first, seq);
            row_dc(&bits, src + j * PITCH * 16, work, j == BANDS - 1, first, bound, quality);
            finish_bits(&bits);
            b.p = (u8 *)bits.p + (bits.n + 7) / 8;
            nal_size(st, b.p);
            if (bound == COLS) break;
            if ((u32)(b.p - base) + 20 + 2 * half * 976 > cap) return 0;
            st = b.p;
            start(&b, 0x65);
            ue(&b, j * COLS + bound);
            ue(&b, 7);
            ue(&b, 0);
            put(&b, 4, 0);
            ue(&b, seq & 1);
            put(&b, 2, 0);
            ue(&b, 32);
            ue(&b, 1);
            for (unsigned x = bound; x < COLS / 2 + half; x++) {
                fastpcm(&b, src, x * 16, j * 16, work->pixels);
            }
            end(&b);
            nal_size(st, b.p);
            first = COLS / 2 + half;
            bound = COLS;
        }
    }
    packet[4] = (u32)(b.p - head);
    packet[5] = 4 * half * half;
    packet[6] = 0;
    packet[7] = 0x80000000 | (COLS * BANDS - packet[5]);
    packet[0] = 0x32323447;
    return (u32)(b.p - base);
}
#endif
#ifdef XLAB_VIDEO_UHD
/* Full frame is the default. A diagnostic must be selected explicitly,
 * including after a rejected full frame. Never retry with reduced detail. */
u32 xlab_encode(const u32 *src, u32 *packet, u32 cap, u32 seq, u32 policy, void *workspace) {
    if ((cap != CAP80 && cap != CAP120 && cap != CAP160) || policy > 1 || !workspace) return 0;
    if (policy == 1) {
        u32 n = bounded(src, packet, cap, seq, (Workspace *)workspace);
        return n <= cap ? n : 0;
    }
    u32 n = arm422(src, packet, cap, seq);
    if (n) {
        u8 *d = (u8 *)(packet + 8) + packet[2] + packet[3];
        nal_size(d, d + packet[4]);
    }
    return n;
}
#else
/* A cheap rejection test for scenes unlikely to fit the exact encoder.
 * A negative result still requires a complete pixel and capacity check. */
static int dense(const u32 *src, u32 cap) {
    unsigned n = cap < 500500 ? 405 : 525;
    for (unsigned j = 1; j < BANDS - 1; j++) {
        const u32 *a = src + (j * 16 - 1) * PITCH;
        for (unsigned x = 0; x < COLS; x++) {
            unsigned k = (x * 8 + 2) / 3 * 4;
            if ((a[k] != a[k + 4 * PITCH] || a[k] != a[k + 13 * PITCH]) && !--n) return 1;
        }
    }
    return 0;
}
/* Camera packet consists of the shared 32-byte header, Annex B SPS/PPS
 * and one or more length-prefixed IDR slices. Policy 0 is automatic,
 * 1 requires exact reconstruction, 2 explicitly selects center detail. */
u32 xlab_encode(const u32 *src, u32 *packet, u32 cap, u32 seq, u32 policy, void *workspace) {
    if (cap < 333666 || policy > 2 || !workspace) return 0;
    u32 n = 0;
    if (policy == 1 || (policy == 0 && !dense(src, cap))) n = arm422(src, packet, cap, seq);
    if (n) {
        u8 *d = (u8 *)(packet + 8) + packet[2] + packet[3];
        nal_size(d, d + packet[4]);
        return n;
    }
    return policy == 1 ? 0 : bounded(src, packet, cap, seq, (Workspace *)workspace);
}
#endif
#endif
