/*
 * Local GFX50S II playback probe only. Read access units delivered by the
 * emulated 2.12 player, not a file or an encoder. One Y0L2 display
 * surface per complete intra picture. Reject mismatched geometry or damage.
 * Display chroma comes from the upper scanline, as in the XP4 screen model.
 * The recorded 4:2:2 is verified separately, before the display conversion.
 */
#include <stdint.h>
#include <stdio.h>
#include <libavcodec/avcodec.h>
#include <libavutil/intreadwrite.h>

enum { MAX_STRIDE = 15360, MAX_HEIGHT = 2160, MAX_UNIT = 1 << 20 };
static uint8_t display[MAX_STRIDE * (MAX_HEIGHT/2)];

static int surface(const AVFrame *f, int width, int height, int stride) {
    int eight = f->format == AV_PIX_FMT_YUV420P || f->format == AV_PIX_FMT_YUVJ420P;
    if ((!eight && f->format != AV_PIX_FMT_YUV422P10LE) ||
        f->width != width || f->height != height || f->pict_type != AV_PICTURE_TYPE_I ||
        f->decode_error_flags || (f->flags & AV_FRAME_FLAG_CORRUPT))
        return 0;
    uint8_t *out = display;
    for (int y = 0; y < height; y += 2) {
        const uint8_t *a = f->data[0] + y * f->linesize[0];
        const uint8_t *b = a + f->linesize[0];
        const int row = eight ? y / 2 : y;
        const uint8_t *u = f->data[1] + row * f->linesize[1];
        const uint8_t *v = f->data[2] + row * f->linesize[2];
        for (int x = 0; x < width; x += 2) {
            uint32_t top, bottom;
            if (eight) {
                top = (uint32_t)a[x] << 2 | (uint32_t)u[x/2] << 12 | (uint32_t)a[x+1] << 22;
                bottom = (uint32_t)b[x] << 2 | (uint32_t)v[x/2] << 12 | (uint32_t)b[x+1] << 22;
            } else {
                top = AV_RL16(a+2*x) | AV_RL16(u+x) << 10 | (uint32_t)AV_RL16(a+2*x+2) << 20;
                bottom = AV_RL16(b+2*x) | AV_RL16(v+x) << 10 | (uint32_t)AV_RL16(b+2*x+2) << 20;
            }
            AV_WL32(out, top);
            AV_WL32(out+4, bottom);
            out += 8;
        }
        for (int j = 4*width; j < stride; ++j) *out++ = 0;
    }
    size_t bytes = (size_t)(out-display);
    return fwrite(display, 1, bytes, stdout) == bytes && !fflush(stdout);
}

static int run(AVCodecContext *ctx, AVFrame *f, AVPacket *pkt) {
    uint8_t word[16];
    for (;;) {
        size_t n = fread(word, 1, sizeof(word), stdin);
        if (!n) return feof(stdin) && !ferror(stdin);
        if (n != sizeof(word)) return 0;
        uint32_t w = AV_RL32(word+4), h = AV_RL32(word+8), stride = AV_RL32(word+12);
        if (!(w == 1920 && h == 1080 && stride == 7680) &&
            !(w == 2656 && h == 1494 && stride == 10752) &&
            !(w == 3840 && h == 2160 && stride == 15360)) return 0;
        uint32_t length = AV_RL32(word);
        if (length < 5 || length > MAX_UNIT || av_new_packet(pkt, (int)length) < 0 ||
            fread(pkt->data, 1, length, stdin) != length) return 0;
        /* 2.12 supplies little-endian 32-bit NAL lengths to the VPU. */
        for (uint32_t i = 0; i < length;) {
            if (length-i < 5) return 0;
            uint32_t size = AV_RL32(pkt->data+i);
            if (!size || size > length-i-4) return 0;
            AV_WB32(pkt->data+i, 1);
            i += size + 4;
        }
        if (avcodec_send_packet(ctx, pkt) < 0 || avcodec_receive_frame(ctx, f) < 0 ||
            !surface(f, w, h, stride)) return 0;
        av_frame_unref(f);
        av_packet_unref(pkt);
    }
}

int main(void) {
    const AVCodec *codec = avcodec_find_decoder(AV_CODEC_ID_H264);
    AVCodecContext *ctx = avcodec_alloc_context3(codec);
    AVFrame *f = av_frame_alloc();
    AVPacket *pkt = av_packet_alloc();
    int ok = 0;
    if (codec && ctx && f && pkt) {
        ctx->thread_count = 1;
        ctx->max_pixels = 3968 * 2304;
        ctx->err_recognition = AV_EF_EXPLODE | AV_EF_BITSTREAM | AV_EF_BUFFER;
        if (avcodec_open2(ctx, codec, NULL) >= 0) ok = run(ctx, f, pkt);
    }
    av_packet_free(&pkt);
    av_frame_free(&f);
    avcodec_free_context(&ctx);
    if (!ok) fprintf(stderr, "Failed to decode a complete GFX playback picture.\n");
    return ok ? 0 : 1;
}
