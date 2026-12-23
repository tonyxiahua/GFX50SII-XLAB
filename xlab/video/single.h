/*
 * The 2.12 movie player submits a single IDR slice for a picture. Keep all
 * prediction, including the exact I_PCM rectangle, in that one slice.
 * Each preview block is a flat 16x16 Y / 8x16 Cb,Cr approximation. Do not
 * predict from the last line or column of a textured PCM block.
 */
INLINE Sink resume_dc(const Bits *b) {
    Sink s = align_begin(b->p);
    if (b->count) append(&s, b->count, b->bits & ((1u << b->count) - 1));
    return s;
}
INLINE void resume_pcm(Bits *b, const Sink *s) {
    if (s->n) *s->p = __builtin_bswap32(s->bits << (32 - s->n));
    b->p = (u8 *)s->p + s->n / 8;
    b->bits = s->bits;
    b->count = s->n % 8;
}

#ifdef XLAB_VIDEO_UHD
#include "uhd_dc.h"
#else
/* I_PCM counts as 16 nonzero coefficients when predicting nC at the
 * neighboring block. Use the fixed-length token for luma DC. Nonzero
 * luma levels here are even, so there is no trailing one. */
INLINE void border_token(Sink *s, Entry e) {
    append(s, 6, e.n == 1 ? 3 : 0);
    if (e.n != 1) append(s, e.n, e.sample);
}

INLINE u32 block_mean(const u32 *src, unsigned x, unsigned last) {
    const u32 *p = src + ((x * 8 + 3) / 3) * 4;
    const u32 *q = p + (last ? 1 : 6) * PITCH, *r = p + (last ? 4 : 9) * PITCH,
              *t = p + (last ? 5 : 14) * PITCH;
    p += (last ? 0 : 3) * PITCH;
    u32 a = avg4(p[0], p[4], q[0], q[4]);
    u32 c = avg4(r[0], r[4], t[0], t[4]);
    return (a & c) + (((a ^ c) & 0x3feffbfe) >> 1);
}

static u32 bounded(const u32 *src, u32 *packet, u32 cap, u32 seq, Workspace *work) {
    if (cap < 333666) return 0;
    const unsigned detail = cap >= 667333 ? 3 : cap >= 500500 ? 2 : 1;
    const unsigned half = detail == 3 ? 10 : detail == 2 ? 8 : 5;
    const unsigned left = COLS / 2 - half, right = COLS / 2 + half;
    const unsigned top = BANDS / 2 - half, bottom = BANDS / 2 + half;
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
    start(&b, 0x65);
    ue(&b, 0);
    ue(&b, 7);
    ue(&b, 0);
    put(&b, 4, 0);
    ue(&b, 2 * detail + (seq & 1));
    put(&b, 2, 0);
    ue(&b, 32);
    ue(&b, 1);
    lookup(work->table);
    const Entry *e = work->table;
    Sink bits = resume_dc(&b);
    u32 first = 0x20080200, after = first;
    /* The static DC_MAX bound includes more headers than we use. The
     * fixed token is no longer than the worst-case ordinary luma token. */
    for (unsigned j = 0; j < BANDS; j++) {
        u32 prev = first;
        const u32 *line = src + j * 16 * PITCH;
        for (unsigned i = 0; i < COLS; i++) {
            unsigned edge = j >= top && j < bottom && i == left;
            if (edge) {
                resume_pcm(&b, &bits);
                for (; i < right; i++) fastpcm(&b, src, i * 16, j * 16, work->pixels);
                bits = resume_dc(&b);
                prev = after;
            }
            u32 a = block_mean(line, i, j == BANDS - 1);
            int y = (int)((a >> 10) & 1023) - (int)((prev >> 10) & 1023);
            int u = (int)(a & 1023) - (int)(prev & 1023);
            int v = (int)(a >> 20) - (int)(prev >> 20);
            /* Intra16x16 + chroma prediction + mb_qp_delta. DC at the
             * left border, vertical at the PCM edge, else horizontal. */
            append(&bits, 9, !i ? 35 : edge ? 103 : 117);
            if (edge || (j == bottom && i >= left && i < right))
                border_token(&bits, e[y + 1023]);
            else
                emit(&bits, e[y + 1023], 0);
            emit(&bits, e[u + 3071], 1);
            emit(&bits, e[v + 3071], 1);
            if (!i) first = a;
            if (i == right) after = a;
            prev = a;
        }
    }
    finish_bits(&bits);
    b.p = (u8 *)bits.p + (bits.n + 7) / 8;
    nal_size(head, b.p);
    packet[4] = (u32)(b.p - head);
    packet[5] = 4 * half * half;
    packet[6] = 0;
    packet[7] = 0x80000000 | (COLS * BANDS - packet[5]);
    packet[0] = 0x32323447;
    return (u32)(b.p - base);
}
#endif
