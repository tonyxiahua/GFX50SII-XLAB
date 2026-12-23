/* Host-only round trips. Not linked into FFBOOT. All AVC is encoded by codec.c. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "codec.c"

static u32 input[H * PITCH], output[262144 + 16];
static struct {
    u32 before;
    Workspace work;
    u32 after;
} scratch;
static uint16_t decoded[W * H * 2];
#define CHECK(x)                                                                                   \
    do {                                                                                           \
        if (!(x)) {                                                                                \
            fprintf(stderr, "check failed on line %d\n", __LINE__);                                \
            return 1;                                                                              \
        }                                                                                          \
    } while (0)

static void generate(const char *kind) {
    u32 seed = 723;
    if (!strcmp(kind, "random")) {
        for (unsigned i = 0; i < H * PITCH; i++) {
            seed = seed * 1664525u + 1013904223u;
            input[i] = seed & 0x3fffffffu;
        }
        return;
    }
    int flat = !strcmp(kind, "flat");
    int tiles = !strcmp(kind, "tiles");
    int zeros = !strcmp(kind, "zeros");
    for (u32 y = 0; y < H; y++) {
        for (u32 i = 0; i < 2 * W; i++) {
            unsigned comp = i & 1 ? 0 : i & 2 ? 2 : 1;
            u32 v = (i * 19 + y * 43 + comp * 27) & 1023;
            if (flat) v = 201 + 73 * comp;
            if (tiles) v = ((i / 32) * 47 + (y / 16) * 59 + comp * 103) & 1023;
            if (zeros) v = 0;
            input[y * PITCH + i / 3] |= v << (10 * (i % 3));
        }
    }
}

static int verify_samples(unsigned half, int all) {
    CHECK(fread(decoded, sizeof(decoded), 1, stdin) == 1 && getchar() == EOF);
    unsigned start = all ? 0 : 16 * (COLS / 2 - half);
    unsigned stop = all ? W : 16 * (COLS / 2 + half);
    unsigned top = all ? 0 : 16 * (BANDS / 2 - half);
    unsigned bottom = all ? H : 16 * (BANDS / 2 + half);
    for (unsigned y = top; y < bottom; y++) {
        for (unsigned x = start; x < stop; x++) {
            unsigned i = y * W + x;
            const u32 *row = input + y * PITCH;
            CHECK(decoded[i] == sample(row, 2 * x + 1));
            if (x & 1) continue;
            CHECK(decoded[W * H + i / 2] == sample(row, 2 * x));
            CHECK(decoded[W * H * 3 / 2 + i / 2] == sample(row, 2 * x + 2));
        }
    }
    return 0;
}

/* Enumerate the row headers, coefficient tables and slope coding. */
static int pattern(const u8 *p, unsigned n) {
    for (unsigned i = 0; i + 1 < n; i++)
        if (!p[i] && !p[i + 1]) return 0;
    return 1;
}
static int codebooks(void) {
    lookup(scratch.work.table);
    for (unsigned i = 0; i < 4095; i++) {
        if (i == 2047) continue;
        for (unsigned off = 0; off < 32; off++) {
            Sink b = {output, (1u << off) - 1, off};
            emit(&b, scratch.work.table[i], i >= 2048);
            finish_bits(&b);
            CHECK(pattern((u8 *)output, (b.p - output) * 4 + (b.n + 7) / 8));
        }
    }
#ifdef XLAB_VIDEO_SINGLE
    /* Test the fixed six-bit token at the edge of the I_PCM rectangle.
     * At worst the next level starts with 15 zero bits, for a run of 21. */
    for (int delta = -1023; delta <= 1023; delta++)
        for (unsigned off = 0; off < 32; off++) {
            Sink b = {output, (1u << off) - 1, off};
            append(&b, 9, 103);
            border_token(&b, scratch.work.table[delta + 1023]);
            emit(&b, scratch.work.table[2048], 1);
            finish_bits(&b);
            const u8 *bytes = (const u8 *)output;
            unsigned n = (b.p - output) * 4 + (b.n + 7) / 8;
            for (unsigned j = 2; j < n; j++)
                CHECK(bytes[j-2] || bytes[j-1] || bytes[j] > 3);
        }
#else
    /* Every gradient combination, Y prediction delta and byte boundary.
     * Follow the slope by a long chroma token so a zero suffix is tested
     * across coefficient boundaries as well. */
    make_vectors(scratch.work.gradients);
    for (int xy = 0; xy < 256; xy++) {
        int h = 1 << (xy & 7), v = 1 << ((xy >> 4) & 7);
        if (!(xy & 8)) h = -h;
        if (!(xy & 128)) v = -v;
        CHECK(pick(h) + pick(v) * 16 == xy);
        for (int d = -1023; d <= 1023; d++) {
            for (unsigned off = 0; off < 8; off++) {
                Sink b = {output, (1u << off) - 1, off};
                append(&b, 9, 35);
                int pred = calc_line(&b, &scratch.work, d > 0 ? d : 0, d < 0 ? -d : 0, h, v);
                CHECK(pred >= 0 && pred <= 1023);
                emit(&b, scratch.work.table[2048], 1);
                emit(&b, scratch.work.table[4094], 1);
                CHECK((b.p - output) * 32 + b.n <= off + 178);
                finish_bits(&b);
                const u8 *bytes = (const u8 *)output;
                unsigned n = (b.p - output) * 4 + (b.n + 7) / 8;
                for (unsigned j = 2; j < n; j++)
                    CHECK(bytes[j-2] || bytes[j-1] || bytes[j] > 3);
            }
        }
    }
    for (unsigned j = 0; j < BANDS; j++)
        for (unsigned half = 0; half <= 10; half++) {
            if (half && half != 5 && half != 8 && half != 10) continue;
            if (half && (j < BANDS / 2 - half || j >= BANDS / 2 + half)) continue;
            for (unsigned seq = 0; seq < 2; seq++) {
                Sink b = {output, 0, 0};
                strip(&b, j * COLS + (half ? COLS / 2 + half : 0), seq);
                append(&b, 9, 35);
                finish_bits(&b);
                CHECK(pattern((u8 *)output, (b.p - output) * 4 + (b.n + 7) / 8));
            }
        }
#endif
    return 0;
}

int main(int argc, char **argv) {
    if (argc == 2 && !strcmp(argv[1], "codes")) return codebooks();
    CHECK(argc >= 5);
    unsigned rate = (unsigned)atoi(argv[1]), mode = (unsigned)atoi(argv[2]);
    unsigned seq = (unsigned)atoi(argv[3]);
    unsigned cap = rate == 0 ? 500 : (unsigned)((uint64_t)rate * 1000000 * 1001 / 240000);
    CHECK(cap <= 1048576);
    generate(argv[4]);
    if (argc == 6 && !strcmp(argv[5], "packed"))
        return fwrite(input, sizeof(input), 1, stdout) != 1;
    unsigned half = rate == 160 ? 10 : rate == 120 ? 8 : 5;
    if (argc == 6) return verify_samples(half, !strcmp(argv[5], "all"));
    memset(output, 0x5a, sizeof(output));
    memset(&scratch, 0x5a, sizeof(scratch));
    u32 n = xlab_encode(input, output, cap, seq, mode, &scratch.work);
    for (unsigned i = cap; i < sizeof(output); i++)
        CHECK(((u8 *)output)[i] == 0x5a);
    CHECK(scratch.before == 0x5a5a5a5a && scratch.after == 0x5a5a5a5a);
    if (!rate || mode > 2 || (mode == 1 && !strcmp(argv[4], "random"))) return n != 0;
    CHECK(n >= 64 && n <= cap && output[0] == 0x32323447 && output[1] == seq &&
          n == 32 + output[2] + output[3] + output[4]);
    unsigned count = 0, pos = 32 + output[2] + output[3];
    u8 *buf = (u8 *)output;
    while (pos < n) {
        CHECK(pos + 5 <= n);
        u32 size =
            ((u32)buf[pos] << 24) | (buf[pos + 1] << 16) | (buf[pos + 2] << 8) | buf[pos + 3];
        CHECK(size >= 2 && size <= n - pos - 4 && buf[pos + 4] == 0x65);
        for (unsigned i = pos + 5; i + 2 < pos + 4 + size; i++) {
            if (!buf[i] && !buf[i + 1]) CHECK(buf[i + 2] >= 3);
        }
        count++;
        buf[pos] = buf[pos + 1] = buf[pos + 2] = 0;
        buf[pos + 3] = 1;
        pos += 4 + size;
    }
    unsigned dc = output[7] >> 31;
#ifdef XLAB_VIDEO_SINGLE
    CHECK(count == 1);
#else
    CHECK(count == (dc ? BANDS + 4 * half : 1));
#endif
    if (mode == 1 || !strcmp(argv[4], "flat")) CHECK(!dc || mode == 2);
    if (mode == 2 || !strcmp(argv[4], "random")) CHECK(dc);
    CHECK(fwrite(output + 8, 1, n - 32, stdout) == n - 32);
    return 0;
}
