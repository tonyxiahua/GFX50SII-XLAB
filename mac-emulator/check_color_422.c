/* Compare an FFmpeg yuv422p10le crop against the simulated moving chart.
 * Read stdin only. The source model packs groups of six in the DMA. This
 * independent checker works directly on planar samples, including odd rows. */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>

static int positive(const char *text, int max)
{
    char *end;
    long n = strtol(text, &end, 10);
    return *end || n < 1 || n > max ? 0 : (int)n;
}

static uint32_t next_word(uint32_t *seed)
{
    uint32_t x = *seed;
    x ^= x << 13;
    x ^= x >> 17;
    x ^= x << 5;
    *seed = x;
    return x;
}

static int error(uint16_t actual, uint16_t bits, unsigned levels)
{
    int reference = 64 + (int)((bits * levels) >> 16);
    return abs((int)actual - reference);
}

int main(int argc, char **argv)
{
    const uint16_t little = 1;
    if (argc != 4 || *(const uint8_t *)&little != 1)
        return 2;
    int side = positive(argv[1], 384), count = positive(argv[2], 1920);
    /* Pass the first sequence plus one to allow frame zero. */
    int first = positive(argv[3], 100000);
    if ((side != 180 && side != 264 && side != 384) || !count || !first)
        return 2;
    int size = side * side;
    uint16_t *data = malloc(2 * size * sizeof(*data));
    if (!data)
        return 2;
    const uint16_t *cb = data + size, *cr = cb + size/2;
    uint64_t totals[3] = {0};
    int worst[3] = {0};
    double peak = 0;
    int status = 3;
    for (int frame = 0; frame < count; ++frame) {
        if (fread(data, sizeof(*data), 2 * size, stdin) != (size_t)2 * size)
            goto end;
        uint64_t sums[3] = {0};
        for (int row = 0; row < side; ++row) {
            uint32_t seed = ((uint32_t)(first + frame) * 2654435761u)
                          ^ ((uint32_t)(row + 1) * 2246822507u);
            for (int x = 0; x < side; x += 2) {
                int i = row * side + x;
                uint32_t y = next_word(&seed), uv = next_word(&seed);
                int delta[4] = {error(data[i], y, 877), error(data[i+1], y >> 16, 877),
                                error(cb[i/2], uv, 897), error(cr[i/2], uv >> 16, 897)};
                for (int k = 0; k < 4; ++k) {
                    int plane = k < 2 ? 0 : k - 1;
                    if (delta[k] > 8) {
                        fprintf(stderr, "color grain frame %d row %d pair %d channel %d\n",
                                frame + 1, row, x/2, plane);
                        goto end;
                    }
                    sums[plane] += delta[k];
                    if (delta[k] > worst[plane])
                        worst[plane] = delta[k];
                }
            }
        }
        for (int k = 0; k < 3; ++k) {
            double mean = (double)sums[k] / (k == 0 ? size : size/2);
            if (mean > 2)
                goto end;
            if (mean > peak)
                peak = mean;
            totals[k] += sums[k];
        }
    }
    if (getchar() != EOF || ferror(stdin))
        goto end;
    double n = (double)count * size;
    printf("{\"components\":%d,\"worst\":[%d,%d,%d],"
           "\"mean_absolute\":[%.6f,%.6f,%.6f],\"peak_plane_mae\":%.6f}\n",
           2 * size * count, worst[0], worst[1], worst[2],
           totals[0]/n, 2*totals[1]/n, 2*totals[2]/n, peak);
    status = 0;
end:
    free(data);
    return status;
}
