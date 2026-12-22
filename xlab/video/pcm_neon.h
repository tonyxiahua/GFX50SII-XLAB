#if defined(__ARM_NEON) && defined(__arm__)
#include <arm_neon.h>
/* Two scanlines per iteration. Transpose packed 10-bit 4:2:2 and emit
 * sixteen planar samples in twenty bytes. Keep the escape history across
 * 16-byte vectors and avoid all unaligned cross-page stores. */
INLINE void fast16(u8 *p, uint16x8_t l, uint16x8_t h) {
    const int16x8_t shift = {6, 4, 2, 0, 6, 4, 2, 0};
    uint8x16_t a = vreinterpretq_u8_u16(vshlq_u16(l, shift)),
               b = vreinterpretq_u8_u16(vshlq_u16(h, shift));
    uint8x8x4_t t = {{vget_low_u8(a), vget_high_u8(a), vget_low_u8(b), vget_high_u8(b)}};
    uint8x8_t x = vorr_u8(vtbl4_u8(t, (uint8x8_t){1, 0, 2, 4, 6, 9, 8, 10}),
                          vtbl4_u8(t, (uint8x8_t){255, 3, 5, 7, 255, 255, 11, 13}));
    uint8x8_t y = vorr_u8(vtbl4_u8(t, (uint8x8_t){12, 14, 17, 16, 18, 20, 22, 25}),
                          vtbl4_u8(t, (uint8x8_t){15, 255, 255, 19, 21, 23, 255, 255}));
    uint8x8_t z = vorr_u8(vtbl4_u8(t, (uint8x8_t){24, 26, 28, 30, 255, 255, 255, 255}),
                          vtbl4_u8(t, (uint8x8_t){27, 29, 31, 255, 255, 255, 255, 255}));
    vst1_u8(p, x);
    vst1_u8(p + 8, y);
    vst1_lane_u32((u32 *)(p + 16), vreinterpret_u32_u8(z), 0);
}
INLINE uint16x8x4_t unpack(const u32 *p, unsigned phase) {
    uint16_t t[36] __attribute__((aligned(16)));
#pragma clang loop unroll(full)
    for (int k = 0; k < 3; k++) {
        uint32x4_t v = vld1q_u32(p + 4 * k);
        uint16x4x3_t rgb = {{vmovn_u32(v), vshrn_n_u32(v, 10), vmovn_u32(vshrq_n_u32(v, 20))}};
        vst3_u16(t + 12 * k, rgb);
    }
    uint16x8x4_t q = vld4q_u16(t + phase);
#pragma clang loop unroll(full)
    for (int k = 0; k < 4; k++)
        q.val[k] = vandq_u16(q.val[k], vdupq_n_u16(1023));
    return q;
}
static __attribute__((noinline)) void fastpcm(Bits *b, const u32 *src, unsigned x, unsigned y,
                                              u8 *buf) {
    ue(b, 25);
    align_bits(b);
    unsigned off = x * 2 / 3, phase = x * 2 % 3;
    const u32 *p = src + y * PITCH + off;
#pragma clang loop unroll(disable)
    for (int j = 0; j < 16; j += 2, p += 2 * PITCH) {
        uint16x8x4_t left = unpack(p, phase);
        uint16x8x4_t right = unpack(p + PITCH, phase);
        uint16x8x2_t u = vzipq_u16(left.val[1], left.val[3]);
        uint16x8x2_t v = vzipq_u16(right.val[1], right.val[3]);
        fast16(buf + 20 * j, u.val[0], u.val[1]);
        fast16(buf + 20 * j + 20, v.val[0], v.val[1]);
        fast16(buf + 320 + 10 * j, left.val[0], right.val[0]);
        fast16(buf + 480 + 10 * j, left.val[2], right.val[2]);
    }
    uint8x16_t old = vdupq_n_u8(b->p[-1]);
    u8 *dst = b->p;
    for (int k = 0; k < 640; k += 16) {
        uint8x16_t d = vld1q_u8(buf + k);
        uint8x16_t pair = vorrq_u8(d, vextq_u8(old, d, 15));
        uint8x8_t flags = vceq_u8(vmin_u8(vget_low_u8(pair), vget_high_u8(pair)), vdup_n_u8(0));
        old = d;
        if (!vget_lane_u64(vreinterpret_u64_u8(flags), 0) && (dst[-1] || dst[-2]) &&
            ((uintptr_t)dst & 4095) <= 4080) {
            vst1q_u8(dst, d);
            dst += 16;
        } else if (!vget_lane_u64(vreinterpret_u64_u8(vorr_u8(vget_low_u8(d), vget_high_u8(d))),
                                  0)) {
            // A whole zero vector alternates 00 00 03. Preserve the escape phase.
            unsigned run = dst[-1] != 0 ? 0 : dst[-2] != 0 ? 1 : 2;
            static const u8 zeros[26] = {0, 0, 3, 0, 0, 3, 0, 0, 3, 0, 0, 3, 0,
                                         0, 3, 0, 0, 3, 0, 0, 3, 0, 0, 3, 0, 0};
            // The final source zero is never followed by a superfluous escape.
            unsigned total = (run == 0 ? 23 : 24);
            volatile u8 *q = dst;
#pragma clang loop unroll(full)
            for (int i = 0; i < 23; i++)
                q[i] = zeros[i + run];
            if (total == 24) q[23] = zeros[23 + run];
            dst += total;
        } else {
#pragma clang loop unroll(disable)
            for (int i = 0; i < 16; i++) {
                u8 code = buf[k + i];
                if (code <= 3 && !dst[-1] && !dst[-2]) *dst++ = 3;
                *dst++ = code;
            }
        }
    }
    b->p = dst;
}
#else
static void fastpcm(Bits *b, const u32 *src, unsigned x, unsigned y, u8 *unused) {
    (void)unused;
    pcm(b, src, x, y);
}
#endif
