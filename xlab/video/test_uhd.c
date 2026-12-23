/* Local scalar oracle for the final ARM image. Not linked into R23. */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define XLAB_VIDEO_UHD 1
#include "video.h"
#undef SESSION
static Session session;
#define SESSION (&session)
#include "codec.c"

static u32 source[PITCH * H], packet[SLOT_BYTES / 4];

int main(int argc, char **argv) {
    size_t size = sizeof(source);
#ifdef XLAB_VIDEO_SIXTY
    if (argc == 5 && !strcmp(argv[4], "1920")) {
        session.reserved[1] = 2;
        size = 6144 * 1080;
        --argc;
    }
#endif
    if (argc != 4) return 2;
    if (fread(source, size, 1, stdin) != 1 || getchar() != EOF) return 2;
    u32 mode = atoi(argv[1]), limit = atoi(argv[2]);
    if (limit > CAP160) return 3;
    session.reserved[0] = atoi(argv[3]);
    memset(packet, 0x55, sizeof(packet));
    u32 n = xlab_encode(source, packet, limit, 0, mode, (u8 *)packet + WORKSPACE);
    if (n > limit) return 4;
    for (unsigned i = limit; i < WORKSPACE; i++)
        if (((u8 *)packet)[i] != 0x55) return 5;
    return fwrite(packet, 1, n, stdout) != n;
}
