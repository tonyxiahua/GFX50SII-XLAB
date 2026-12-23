/* A complete 48-pixel band occupies 32 packed words in each of 16
 * rows. Compare each unsigned lane around a CLOSED cycle including
 * the predictor row. A nonconstant cycle has a strictly increasing
 * edge. VQSUB saturates on at least one edge iff the rows differ.
 * The cumulative saturation flag is sticky. Restore the caller's FPSCR.
 * No read beyond the right edge, including in the last band.
 */
#ifdef XLAB_VIDEO_SIXTY
/* Count complete 48-pixel matches without re-entering the C entropy
 * writer for every three blocks. Stop before the first differing group. */
INLINE unsigned vertical_run(const u32 *src, unsigned col, unsigned y, unsigned columns) {
    u32 count = 0;
#else
INLINE int same48(const u32 *src, unsigned col, unsigned y) {
#endif
    uintptr_t p = (uintptr_t)(src + (y - 1) * FRAME_PITCH + col / 3 * 32);
    u32 orig, diff;
    __asm__ volatile(
        "vmrs %[orig],fpscr\n"
        "bic %[diff],%[orig],#0x8000000\n"
        "vmsr fpscr,%[diff]\n"
#ifdef XLAB_VIDEO_SIXTY
        "1:\n"
#endif
        "mov %[diff],%[p]\n"
        "vldmia %[p],{d0-d15}\n"
        ".rept 8\n"
        "add %[p],%[p],%[pitch]\n"
        "vldmia %[p],{d16-d31}\n"
        "vqsub.u32 q0,q0,q8\n"
        "vqsub.u32 q1,q1,q9\n"
        "vqsub.u32 q2,q2,q10\n"
        "vqsub.u32 q3,q3,q11\n"
        "vqsub.u32 q4,q4,q12\n"
        "vqsub.u32 q5,q5,q13\n"
        "vqsub.u32 q6,q6,q14\n"
        "vqsub.u32 q7,q7,q15\n"
        "add %[p],%[p],%[pitch]\n"
        "vldmia %[p],{d0-d15}\n"
        "vqsub.u32 q8,q8,q0\n"
        "vqsub.u32 q9,q9,q1\n"
        "vqsub.u32 q10,q10,q2\n"
        "vqsub.u32 q11,q11,q3\n"
        "vqsub.u32 q12,q12,q4\n"
        "vqsub.u32 q13,q13,q5\n"
        "vqsub.u32 q14,q14,q6\n"
        "vqsub.u32 q15,q15,q7\n"
        ".endr\n"
        "vldmia %[diff],{d16-d31}\n"
        "vqsub.u32 q0,q0,q8\n"
        "vqsub.u32 q1,q1,q9\n"
        "vqsub.u32 q2,q2,q10\n"
        "vqsub.u32 q3,q3,q11\n"
        "vqsub.u32 q4,q4,q12\n"
        "vqsub.u32 q5,q5,q13\n"
        "vqsub.u32 q6,q6,q14\n"
        "vqsub.u32 q7,q7,q15\n"
#ifdef XLAB_VIDEO_SIXTY
        "add %[p],%[diff],#128\n"
        "vmrs %[diff],fpscr\n"
        "tst %[diff],#0x8000000\n"
        "bne 2f\n"
        "add %[count],%[count],#3\n"
        "cmp %[count],%[remaining]\n"
        "blo 1b\n"
        "2:\n"
#else
        "vmrs %[diff],fpscr\n"
#endif
        "vmsr fpscr,%[orig]\n"
        : [p] "+&r"(p), [orig] "=&r"(orig), [diff] "=&r"(diff)
#ifdef XLAB_VIDEO_SIXTY
        , [count] "+&r"(count)
        : [pitch] "r"(FRAME_PITCH * 4), [remaining] "r"(columns - col)
#else
        : [pitch] "I"(PITCH * 4)
#endif
        : "cc", "memory", "q0", "q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9",
          "q10", "q11", "q12", "q13", "q14", "q15");
#ifdef XLAB_VIDEO_SIXTY
    return count;
#else
    return !(diff & (1u << 27));
#endif
}

#ifdef XLAB_VIDEO_SIXTY
/* A run begins at a group of three and contains at least three bytes.
 * Only the first octet can depend on the previous escaping state.
 * Every later one is a nonzero rotation of 0x4f. */
INLINE void put_vertical(Bits *b, unsigned n) {
    b->bits = (b->bits << 24) | 0x4f4f4f;
    u32 code = b->bits >> b->count;
    byte(b, code >> 16);
    u32 pattern = (code & 255) * 0x01010101;
    --n;
    /* Align before bulk stores. A guest packet may start at any
     * byte and a single store must not straddle a mapped page. */
    while (n && ((uintptr_t)b->p & 3)) {
        *(volatile u8 *)b->p++ = (u8)pattern;
        --n;
    }
    for (; n >= 16; n -= 16) {
        for (unsigned i = 0; i < 16; i += 4) __builtin_memcpy_inline(b->p + i, &pattern, 4);
        b->p += 16;
    }
    for (; n >= 4; n -= 4) {
        __builtin_memcpy_inline(b->p, &pattern, 4);
        b->p += 4;
    }
    while (n--) *b->p++ = (u8)pattern;
}

/* When vertical prediction fails, find distinct scanlines once for
 * all three macroblocks. Include the horizontal predictor on the left.
 * A conservative extra change costs work but never discards detail. */
SHARED u32 changed_rows(const u32 *src, unsigned col, unsigned y) {
    const unsigned pitch = FRAME_PITCH, h = FRAME_HEIGHT;
    const u32 *row = src + y*pitch + col/3*32;
    u32 changed = 1;
    for (unsigned j = 1; j < 16 && j+y < h; ++j, row += pitch) {
        u32 a, b;
        __asm__ volatile(
            "vldmia %[first],{d0-d15}\n"
            "vldmia %[next],{d16-d31}\n"
            "veor q0,q0,q8\n"
            "veor q1,q1,q9\n"
            "veor q2,q2,q10\n"
            "veor q3,q3,q11\n"
            "veor q4,q4,q12\n"
            "veor q5,q5,q13\n"
            "veor q6,q6,q14\n"
            "veor q7,q7,q15\n"
            "vorr q0,q0,q1\n"
            "vorr q2,q2,q3\n"
            "vorr q4,q4,q5\n"
            "vorr q6,q6,q7\n"
            "vorr q0,q0,q2\n"
            "vorr q4,q4,q6\n"
            "vorr q0,q0,q4\n"
            "vorr d0,d0,d1\n"
            "vmov %[a],%[b],d0\n"
            : [a] "=r"(a), [b] "=r"(b)
            : [first] "r"(row), [next] "r"(row + pitch)
            : "memory", "q0", "q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9",
              "q10", "q11", "q12", "q13", "q14", "q15");
        if ((a | b) || (col && (row[-2] != row[pitch-2] || row[-1] != row[pitch-1])))
            changed |= 1u << j;
    }
    return changed;
}
#endif
