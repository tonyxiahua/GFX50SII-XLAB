/*
 * Optional 4K pipeline diagnostic. 135 macroblock rows means a centered
 * 160x160 square touches eleven complete bands. Encode all 110 blocks
 * losslessly. Each remaining 16x16 block has a single Y, Cb and Cr value.
 *
 * The residuals are limited to 5 / 15 / 56 levels per channel. Including
 * mb_type, chroma prediction and qp_delta this costs at most 9+15+16+16,
 * 9+26+27+27 or 9+35+36+36 bits respectively. Allow 976 bytes per I_PCM
 * block even with escaping, 128 header bytes and 3 bytes of final padding.
 */
enum { PCM_BLOCKS = 10 * 11, DC_BLOCKS = COLS * BANDS - PCM_BLOCKS };
#define UHD_BYTES(bits) (131 + 976 * PCM_BLOCKS + (DC_BLOCKS * (bits) + 7) / 8)
_Static_assert(UHD_BYTES(56) <= CAP80 && UHD_BYTES(89) <= CAP120 && UHD_BYTES(116) <= CAP160,
               "UHD diagnostic packet exceeds the selected ceiling");
#undef UHD_BYTES

/* Fold a normal coeff_token into the level table whenever it fits in a
 * word. A 29-bit level needs a separate token. No shorter entry in the
 * table has length 29. */
INLINE Entry combined(int i, u32 chroma) {
    Entry e = entry(i);
    if (e.n == 29 || (e.n <= 4 && e.sample != 3))
        return e;
    return (Entry){((chroma ? 15u : 5u) << e.n) | e.sample, e.n + (chroma ? 7 : 6)};
}
INLINE void emit(Sink *s, Entry e, u32 chr) {
    if (e.n == 29)
        append(s, chr ? 7 : 6, chr ? 15 : 5);
    append(s, e.n, e.sample);
}
static void lookup(Entry *table) {
    for (int i = -56; i <= 56; ++i) {
        table[i + 64] = combined(i, 0);
        table[i + 64 + 128] = combined(i, 1);
    }
}

/* I_PCM makes nC >= 8 at the boundary. A trailing one uses 000001,
 * followed by its sign and TotalZeros=0. */
INLINE void border_token(Sink *s, Entry e) {
    if (e.n == 4 && e.sample != 3) {
        append(s, 8, e.sample);
        return;
    }
    append(s, 6, e.n == 1 ? 3 : 0);
    if (e.n != 1)
        append(s, e.n, e.sample);
}

/* Slice QP 47 gives a 10-bit luma DC step of 36 and chroma DC step
 * of 18. Bias the rounded indices so 512 is represented exactly.
 * Both row parities contribute. Each component fits in its own byte. */
INLINE u32 block_mean(const u32 *src, unsigned x) {
    const u32 *p = src + ((x * 8 + 3) / 3) * 4;
    u32 a = avg4(p[3 * PITCH], p[6 * PITCH + 4], p[9 * PITCH], p[14 * PITCH + 4]);
    u32 cb = ((a & 1023) + 1) / 18, cr = ((a >> 20) + 1) / 18;
    u32 y = (((a >> 10) & 1023) + 10) / 36;
    return (cr << 16) | (y << 8) | cb;
}

INLINE u32 sub8(u32 a, u32 b) {
#ifdef __arm__
    u32 out;
    __asm__("uqsub8 %0, %1, %2" : "=r"(out) : "r"(a), "r"(b));
    return out;
#else
    u32 out = 0;
    for (unsigned i = 0; i < 24; i += 8) {
        int v = (int)((a >> i) & 255) - (int)((b >> i) & 255);
        if (v > 0)
            out |= (u32)v << i;
    }
    return out;
#endif
}
static u32 bounded(const u32 *src, u32 *packet, u32 cap, u32 seq, Workspace *work) {
    const unsigned half = 5;
    const unsigned left = COLS / 2 - half, right = COLS / 2 + half;
    const unsigned top = BANDS / 2 - half, bottom = BANDS / 2 + half + 1;
    u32 step = cap == CAP160 ? 56 : cap == CAP120 ? 15 : 5;
    const u32 bias = 0x404040, low = bias - step * 0x010101, high = bias + step * 0x010101;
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
    ue(&b, 2 + (seq & 1));
    put(&b, 2, 0);
    ue(&b, 41); /* signed +21 from pic_init_qp=26 */
    ue(&b, 1);
    lookup(work->table);
    const Entry *e = work->table;
    Sink bits = resume_dc(&b);
    u32 first = ((28u << 16) | (14u << 8) | 28u), after = first;

    for (unsigned j = 0; j < BANDS; j++) {
        u32 prev = first;
        const u32 *line = src + j * 16 * PITCH;
        for (unsigned i = 0; i < COLS; i++) {
            unsigned edge = j >= top && j < bottom && i == left;
            if (edge) {
                resume_pcm(&b, &bits);
                for (; i < right; i++)
                    fastpcm(&b, src, i * 16, j * 16, work->pixels);
                bits = resume_dc(&b);
                prev = after;
            }
            u32 a = block_mean(line, i);
            /* Bias by 64 before subtraction to avoid carries between the
             * lanes. Predict from reconstructed values, including the first
             * column and the vertical predictor next to the PCM window. */
            u32 diff = (a + bias) - prev;
            diff = high - sub8(high, low + sub8(diff, low));
            a = prev + diff - bias;
            int y = (diff >> 8) & 255, u = diff & 255, v = diff >> 16;
            /* Intra16x16 + chroma prediction + mb_qp_delta. DC at the
             * left border, vertical at the PCM edge, else horizontal. */
            append(&bits, 9, !i ? 35 : edge ? 103 : 117);
            if (edge || (j == bottom && i >= left && i < right))
                border_token(&bits, entry(y - 64));
            else
                emit(&bits, e[y], 0);
            emit(&bits, e[u + 128], 1);
            emit(&bits, e[v + 128], 1);
            if (!i)
                first = a;
            if (i == right)
                after = a;
            prev = a;
        }
    }
    finish_bits(&bits);
    b.p = (u8 *)bits.p + (bits.n + 7) / 8;
    nal_size(head, b.p);
    packet[4] = (u32)(b.p - head);
    packet[5] = PCM_BLOCKS;
    packet[6] = 0;
    packet[7] = 0x80000000 | (COLS * BANDS - packet[5]);
    packet[0] = 0x32323447;
    return (u32)(b.p - base);
}
