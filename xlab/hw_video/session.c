#include <stdint.h>
typedef uint32_t u32;
#define WORD(a) (*(volatile u32 *)(uintptr_t)(a))
#define HALF(a) (*(volatile uint16_t *)(uintptr_t)(a))
#define BYTE(a) (*(volatile uint8_t *)(uintptr_t)(a))

#define ACTIVE_GEO    WORD(0x0086fc40)
#define POOLS_CHG     WORD(0x0086fc44)

#define PREF0         WORD(0x0086fc80)  /* Row 1: 视频编码 (0=H.264, 1=H.265 10b) */
#define PREF1         WORD(0x0086fc84)  /* Row 2: 视频码率 (0=50M, 1=100M, 2=150M, 3=200M, 4=200M全帧内) */
#define PREF2         WORD(0x0086fc88)  /* Row 3: 帧率格式 (0=原厂24-30P, 1=50P, 2=59.94P) */
#define PREF3         WORD(0x0086fc8c)  /* Row 4: 画幅比例 (0=16:9, 1=4:3 1440, 2=3:2 1280) */
#define PREF4         WORD(0x0086fc90)  /* Row 5: 色彩曲线 (0=胶片模拟, 1=F-Log 14b, 2=HLG BT.2020) */

#define CFG_CODEC     WORD(0x0086fc94)  /* 0=H.264, 1=H.265 10b */
#define CFG_FPS_MODE  WORD(0x0086fc98)  /* 0=stock, 1=50P(R28), 2=59.94P(R28C) */
#define CFG_GEO_MODE  WORD(0x0086fc9c)  /* 0=1080, 1=1440(4:3), 2=1280(3:2) */
#define CFG_BITRATE   WORD(0x0086fca0)  /* 0=stock, else bps */
#define CFG_RC_MODE   WORD(0x0086fca4)  /* 0=RC1, 1=RC3 */
#define CFG_INTRA     WORD(0x0086fca8)  /* 0=Long-GOP, 1=All-Intra(GOP=1) */
#define CFG_VUI_HLG   WORD(0x0086fcac)  /* 0=normal, 1=BT.2020/HLG VUI(9,18,9) */
#define CFG_ISP_CURVE WORD(0x0086fcb0)  /* 0=FilmSim, 1=F-Log, 2=HLG */

#define INPUT 0x705a3000
#define IN_ADDR(i) WORD(0x030f3ce8 + 16 * (i))
#define IN_LEN(i)  WORD(0x030f3cf0 + 16 * (i))
#define IN_COUNT   WORD(0x030f3ee8)
#define IN_QUEUE   WORD(0x1fb280e0)
#define OUT_QUEUE  WORD(0x1fb2820c)
#define GROUP      (*(volatile uint8_t *)0x02ea724c)

#define SLOT8_BASE 0x0289a6a8u
#define SENSOR_ROW 0x02895c08u

static inline void sync_dma(void) { __asm__ volatile("dsb sy" ::: "memory"); }
static inline void clean(u32 a) { __asm__ volatile("mcr p15,0,%0,c7,c10,1" ::"r"(a) : "memory"); }
static void clean_range(u32 start, u32 len) {
    for (u32 a = start & ~63u; a < start + len; a += 64) clean(a);
}

void hw24_apply_prefs(void) {
    u32 p0 = PREF0, p1 = PREF1, p2 = PREF2, p3 = PREF3, p4 = PREF4;
    u32 codec = (p0 == 1) ? 1u : 0u;
    u32 br = 0, rc = 0, intra = 0;

    /* Row 2: Bitrate & GOP */
    switch (p1) {
    case 1: br = 100000000u; break;
    case 2: br = 150000000u; break;
    case 3: br = 200000000u; rc = 1; break;
    case 4: br = 200000000u; rc = 1; intra = 1; break;
    default: break; /* Stock 50M */
    }

    /* Row 3: Frame rate (0=Stock 24-30P, 1=50P, 2=59.94P) */
    u32 fps = (p2 <= 2) ? p2 : 0u;

    /* Row 4: Aspect ratio (0=16:9, 1=4:3 1440, 2=3:2 1280) */
    u32 geo = (p3 <= 2) ? p3 : 0u;

    /* Row 5: Hardware 14-bit ISP Color Curve (0=FilmSim, 1=F-Log, 2=HLG) */
    u32 curve = (p4 <= 2) ? p4 : 0u;
    u32 hlg_vui = (curve == 2) ? 1u : 0u;

    /* Automatic safety guardrails so no combination can ever hang */
    if (fps == 2) {
        /* 59.94P uses a 16:9 740-line crop: lock 16:9 + Long-GOP + proven bitrate */
        geo = 0;
        intra = 0;
        rc = 0;
        u32 cap = codec ? 80000000u : 100000000u;
        if (br == 0 || br > cap) br = cap;
    } else if (fps == 1) {
        /* 50P supports 16:9, 4:3 Open Gate, and 3:2! Use proven Long-GOP <= 100M */
        intra = 0;
        rc = 0;
        if (br == 0) br = codec ? 80000000u : 100000000u;
        else if (br > 100000000u) br = 100000000u;
    }

    CFG_CODEC     = codec;
    CFG_FPS_MODE  = fps;
    CFG_GEO_MODE  = geo;
    CFG_BITRATE   = br;
    CFG_RC_MODE   = rc;
    CFG_INTRA     = intra;
    CFG_VUI_HLG   = hlg_vui;
    CFG_ISP_CURVE = curve;

    /* Sensor readout mode & Slot 8 SPI table (keeps r16=0x0c in ALL modes!) */
    if (fps == 2) {
        BYTE(SENSOR_ROW + 1) = 16;
        BYTE(SENSOR_ROW + 6) = 11;
        WORD(SLOT8_BASE + 0x0c) = 0x01;
        WORD(SLOT8_BASE + 0x84) = 0xac;
        WORD(SLOT8_BASE + 0x8c) = 0x02;
        WORD(SLOT8_BASE + 0x94) = 0xe4;
        WORD(SLOT8_BASE + 0x9c) = 0x02;
        WORD(SLOT8_BASE + 0xac) = 0x0c;
    } else if (fps == 1) {
        BYTE(SENSOR_ROW + 1) = 6;
        BYTE(SENSOR_ROW + 6) = 11;
        WORD(SLOT8_BASE + 0x0c) = 0x00;
        WORD(SLOT8_BASE + 0x84) = 0x00;
        WORD(SLOT8_BASE + 0x8c) = 0x00;
        WORD(SLOT8_BASE + 0x94) = 0x00;
        WORD(SLOT8_BASE + 0x9c) = 0x00;
        WORD(SLOT8_BASE + 0xac) = 0x0c;
    } else {
        BYTE(SENSOR_ROW + 1) = 5;
        BYTE(SENSOR_ROW + 6) = 8;
        WORD(SLOT8_BASE + 0x0c) = 0x00;
        WORD(SLOT8_BASE + 0x84) = 0x00;
        WORD(SLOT8_BASE + 0x8c) = 0x00;
        WORD(SLOT8_BASE + 0x94) = 0x00;
        WORD(SLOT8_BASE + 0x9c) = 0x00;
        WORD(SLOT8_BASE + 0xac) = 0x0c;
    }

    clean_range(0x0086fc80u, 64);
    clean(SENSOR_ROW);
    clean_range(SLOT8_BASE, 0xc0);
    sync_dma();
}

static int stock_layout(void) {
    if (IN_QUEUE != 16 || OUT_QUEUE != 16 || IN_COUNT != 16 || GROUP >= 2) return 0;
    for (u32 i = 0; i < 16; i++) {
        if (IN_ADDR(i) != INPUT + i * 0x72c000 || IN_LEN(i) != 0x72c000 ||
            WORD(0x030f3cec + i * 16) || WORD(0x030f3cf4 + i * 16))
            return 0;
    }
    return 1;
}

static void set_pools(u32 count, u32 stride) {
    for (u32 i = 0; i < 16; i++) {
        IN_ADDR(i) = INPUT + (i & (count - 1)) * stride;
        IN_LEN(i) = stride;
    }
    IN_COUNT = IN_QUEUE = OUT_QUEUE = count;
    clean_range(0x030f3ce8, 16 * 16 + 8);
    clean(0x1fb280e0);
    clean(0x1fb2820c);
    clean_range(0x0086e800, 0x540);
    sync_dma();
}

u32 hw24_prepare(u32 mode, u32 aspect, u32 unused, u32 row) {
    (void)unused; (void)row;
    u32 width = ((u32 (*)(u32, u32))0x012ddae0)(mode, aspect);
    u32 geo = CFG_GEO_MODE;
    if ((geo != 1 && geo != 2) || mode != 7 || aspect != 2 || width != 1920) {
        ACTIVE_GEO = 0;
        POOLS_CHG = 0;
        clean(0x0086fc40);
        sync_dma();
        return width;
    }
    if (!stock_layout()) {
        ACTIVE_GEO = 0;
        POOLS_CHG = 0;
        clean(0x0086fc40);
        sync_dma();
        return width;
    }
    set_pools(8, 0xa50000);
    ACTIVE_GEO = geo;
    POOLS_CHG = 1;
    clean(0x0086fc40);
    sync_dma();
    return 1920;
}

u32 hw24_height(u32 mode, u32 aspect) {
    if (mode == 7 && aspect == 2) {
        u32 g = ACTIVE_GEO;
        if (g == 1) return 1440;
        if (g == 2) return 1280;
    }
    return ((u32 (*)(u32, u32))0x012ddc50)(mode, aspect);
}

int hw24_finish(void *ctx, u32 op) {
    int rc = ((int (*)(void *, u32))0x02341288)(ctx, op);
    uint16_t rp = HALF(0x01b19aa2);
    if (rp == 0x0505 || rp == 0x0606) {
        HALF(0x01b19aa2) = 0x0404;
        clean(0x01b19aa2);
        sync_dma();
    }
    if (ACTIVE_GEO) {
        ACTIVE_GEO = 0;
        if (POOLS_CHG) {
            POOLS_CHG = 0;
            set_pools(16, 0x72c000);
        }
        clean(0x0086fc40);
        sync_dma();
    }
    return rc;
}

int hw24_mov_parse(u32 a0, u32 r6, u32 a2, u32 a3, u32 a4) {
    int rc = ((int (*)(u32, u32, u32, u32, u32))0x011ac22c)(a0, r6, a2, a3, a4);
    if (rc == 0 && r6 >= 0x01000000) {
        u32 c6 = WORD(r6 + 0xc);
        if (c6 >= 0x01000000) {
            uint16_t narr = *(const volatile uint16_t *)(uintptr_t)(c6 + 0x2b8);
            uint8_t  vps0 = *(const volatile uint8_t  *)(uintptr_t)(c6 + 0x2c0);
            if (narr == 3 && (vps0 & 0x7e) == 0x40) {
                WORD(r6 + 0x548) = 0x10004;
                clean(r6 + 0x548);
                sync_dma();
            }
        }
    }
    return rc;
}
