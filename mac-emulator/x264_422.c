/* Process-local 10-bit 4:2:2 encoder for the GFX simulator.
 * stdin: one pitched Y0L2 frame followed by the matching odd-line Cb/Cr
 * samples (little-endian uint16 pairs). stdout: SPS, PPS, IDR, each with
 * a little-endian 32-bit size followed by a four-byte Annex B start code.
 * No file or camera access. Compile against the user's installed libx264.
 */
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <x264.h>

static int number(const char *text, long maximum)
{
    char *end = NULL;
    long n = strtol(text, &end, 10);
    return *end || n < 1 || n > maximum ? 0 : (int)n;
}

static int unpack(x264_picture_t *pic, const uint8_t *input, int w, int h, size_t pitch)
{
    /* Consume one lower line at a time, including in the staged control. */
    uint8_t chroma[2 * 4032];
    for (int y = 0; y < h; y += 2) {
        const uint8_t *row = input + pitch * (y / 2);
        if (fread(chroma, 2, w, stdin) != (size_t)w)
            return 0;
        const uint8_t *odd = chroma;
        uint16_t *line[3][2];
        for (int c = 0; c < 3; ++c)
            for (int j = 0; j < 2; ++j)
                line[c][j] = (uint16_t *)(pic->img.plane[c] + (y + j) * pic->img.i_stride[c]);
        for (int x = 0; x < w; x += 2) {
            uint64_t bits;
            memcpy(&bits, row + 4 * x, sizeof(bits));
            line[0][0][x]     = bits & 1023;
            line[0][0][x + 1] = (bits >> 20) & 1023;
            line[0][1][x]     = (bits >> 32) & 1023;
            line[0][1][x + 1] = (bits >> 52) & 1023;
            line[1][0][x/2] = (bits >> 10) & 1023;
            line[2][0][x/2] = (bits >> 42) & 1023;
            if ((odd[1] | odd[3]) & 0xfc)
                return 0;
            line[1][1][x/2] = odd[0] | (odd[1] << 8);
            line[2][1][x/2] = odd[2] | (odd[3] << 8);
            odd += 4;
        }
    }
    return 1;
}

/* Detect texture in the actual luma samples. No dependence on the position
 * of the noise square, the colour bars or the low-bit validation tile. */
static int busy_luma(const uint16_t *row, int stride)
{
    unsigned transitions = 0;
    for (int y = 0; y < 16; ++y) {
        const uint16_t *line = row + y * stride;
        for (int x = 1; x < 16; ++x)
            transitions += abs((int)line[x] - line[x-1]) > 64;
    }
    return transitions > 24;
}

static int emit(x264_nal_t *nals, int count)
{
    const x264_nal_t *units[3] = {NULL, NULL, NULL};
    for (int i = 0; i < count; ++i) {
        int t = nals[i].i_type;
        if (t == NAL_SEI || t == NAL_AUD)
            continue;
        int index = t == NAL_SPS ? 0 : t == NAL_PPS ? 1 : t == NAL_SLICE_IDR ? 2 : -1;
        if (index < 0 || units[index])
            return 0;
        units[index] = &nals[i];
    }
    for (int i = 0; i < 3; ++i) {
        const x264_nal_t *nal = units[i];
        if (!nal || nal->i_payload < 5)
            return 0;
        const uint8_t *data = nal->p_payload;
        int prefix = !memcmp(data, "\0\0\0\1", 4) ? 4 : !memcmp(data, "\0\0\1", 3) ? 3 : 0;
        if (!prefix || nal->i_payload > (i == 2 ? 4194304 : 1024))
            return 0;
        uint32_t n = (uint32_t)(nal->i_payload - prefix) + 4;
        if (fwrite(&n, 4, 1, stdout) != 1 || fwrite("\0\0\0\1", 4, 1, stdout) != 1 ||
            fwrite(data + prefix, 1, n - 4, stdout) != n - 4)
            return 0;
    }
    return fflush(stdout) == 0;
}

int main(int argc, char **argv)
{
    const uint16_t order = 1;
    if ((argc != 6 && argc != 7) || *(const uint8_t *)&order != 1)
        return 2;
    int w = number(argv[1], 4032), h = number(argv[2], 3024);
    int rate = number(argv[3], 60000), base = number(argv[4], 1001), level = number(argv[5], 62);
    if (w < 1920 || w % 16 || h < 1080 || h % 2 || !rate || !base ||
        (level != 40 && level != 42 && level != 51 && level != 52 &&
         level != 60 && level != 61 && level != 62))
        return 2;
    int fine = argc == 7 && !strcmp(argv[6], "fine");
    if (fine && (base != 1 || (rate != 60 && rate != 120 && rate != 240 && rate != 250)
                 || !((w == 3840 && h == 2160) || (w == 4032 && (h == 2268 || h == 3024)))))
        return 2;
    int compatible = argc == 7 && !strcmp(argv[6], "superfast");
    int offset = argc == 7 && !fine && !compatible ? number(argv[6], 20) : 0;
    if (argc == 7 && !fine && !compatible && (!offset || w != 3840 || h != 2160 || base != 1 ||
                      (rate != 60 && rate != 64)))
        return 2;
    x264_param_t param;
    const char *preset = compatible ? "superfast" : "ultrafast";
    if (x264_param_default_preset(&param, preset, "zerolatency") < 0)
        return 2;
    param.i_width = w;
    param.i_height = h;
    param.i_bitdepth = 10;
    param.i_csp = X264_CSP_I422 | X264_CSP_HIGH_DEPTH;
    param.i_fps_num = rate;
    param.i_fps_den = base;
    param.i_timebase_num = base;
    param.i_timebase_den = rate;
    param.i_level_idc = level;
    param.i_threads = 1;
    param.i_keyint_max = 1;
    param.b_repeat_headers = 1;
    param.b_annexb = 1;
    param.b_cabac = 1;
    param.rc.i_rc_method = X264_RC_CQP;
    param.rc.i_qp_constant = fine ? 3 : 14;
    if (offset) {
        /* Only for UHD synthetic noise. x264 needs AQ enabled for
         * quant_offsets. Fix each picture's base QP below. */
        param.rc.i_rc_method = X264_RC_CRF;
        param.rc.f_rf_constant = 2;
        param.rc.i_aq_mode = X264_AQ_VARIANCE;
        param.rc.f_aq_strength = 0.001f;
    }
    param.i_log_level = X264_LOG_WARNING;
    if (x264_param_apply_profile(&param, "high422") < 0)
        return 3;
    x264_t *encoder = x264_encoder_open(&param);
    if (!encoder)
        return 3;
    size_t pitch = (size_t)((w + 255) & ~255) * 4;
    size_t size = pitch * (h / 2);
    uint8_t *frame = malloc(size);
    x264_picture_t input, output;
    if (!frame || x264_picture_alloc(&input, param.i_csp, w, h) < 0) {
        free(frame);
        x264_encoder_close(encoder);
        return 3;
    }
    float adjustments[(3840/16)*(2160/16)];
    int done = 0, ok = 0;
    for (;;) {
        size_t n = fread(frame, 1, size, stdin);
        if (!n && feof(stdin) && !ferror(stdin)) {
            ok = done > 0 && !x264_encoder_delayed_frames(encoder);
            break;
        }
        if (n != size || !unpack(&input, frame, w, h, pitch))
            break;
        x264_nal_t *nals = NULL;
        int count = 0;
        if (offset) {
            int stride = input.img.i_stride[0] / 2;
            for (int y = 0; y < h; y += 16) {
                const uint16_t *row = (const uint16_t *)input.img.plane[0] + y * stride;
                for (int x = 0; x < w; x += 16)
                    adjustments[(y/16)*(w/16)+x/16] = busy_luma(row+x, stride) ? offset : 0;
            }
            input.i_qpplus1 = 15;
            input.prop.quant_offsets = adjustments;
        }
        input.i_pts = done;
        if (x264_encoder_encode(encoder, &nals, &count, &input, &output) <= 0 ||
            output.i_pts != done || !emit(nals, count))
            break;
        ++done;
    }
    x264_picture_clean(&input);
    x264_encoder_close(encoder);
    free(frame);
    fprintf(stderr, "I422-10 encoded %d\n", done);
    return ok ? 0 : 4;
}
