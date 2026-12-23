/* A complete 48-pixel band occupies 32 packed words in each of 16
 * rows. Compare each unsigned lane around a CLOSED cycle including
 * the predictor row. A nonconstant cycle has a strictly increasing
 * edge. VQSUB saturates on at least one edge iff the rows differ.
 * The cumulative saturation flag is sticky. Restore the caller's FPSCR.
 * No read beyond the right edge, including in the last band.
 */
INLINE int same48(const u32 *src, unsigned col, unsigned y) {
    uintptr_t p = (uintptr_t)(src + (y - 1) * PITCH + col / 3 * 32);
    u32 orig, diff;
    __asm__ volatile(
        "vmrs %[orig],fpscr\n"
        "bic %[diff],%[orig],#0x8000000\n"
        "vmsr fpscr,%[diff]\n"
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
        "vmrs %[diff],fpscr\n"
        "vmsr fpscr,%[orig]\n"
        : [p] "+&r"(p), [orig] "=&r"(orig), [diff] "=&r"(diff)
        : [pitch] "I"(PITCH * 4)
        : "cc", "memory", "q0", "q1", "q2", "q3", "q4", "q5", "q6", "q7", "q8", "q9",
          "q10", "q11", "q12", "q13", "q14", "q15");
    return !(diff & (1u << 27));
}
