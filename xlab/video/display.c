/* Presentation only. The recorder still hands off its original 7-character
 * summary. Format into separate, bounded menu strings on the UI task. */
#include <stdint.h>

typedef uint16_t Glyph;
typedef struct {
    Glyph title[24], count[8], center[24], spare[8];
} Display;
_Static_assert(sizeof(Display) == 128 && __builtin_offsetof(Display, center) == 64,
               "Keep the wire layout used by build.py");

static const Glyph *const titles[][3] = {
    {u"LAST CLIP",          u"上次录制",           u"上次錄製"},
    {u"LAST CLIP  FULL",    u"上次录制  全画面",   u"上次錄製  全畫面"},
#ifdef XLAB_VIDEO_SIXTY
    {u"60P TIMING  E0",     u"60P 时序异常  E0",   u"60P 時序異常  E0"},
#else
    {u"LAST CLIP  CENTER",  u"上次录制  中心预览", u"上次錄製  中心預覽"},
#endif
    {u"FRAME ERROR  E1",    u"画面输入异常  E1",   u"畫面輸入異常  E1"},
    {u"ENCODE ERROR  E2",   u"编码失败  E2",       u"編碼失敗  E2"},
    {u"BUFFER ERROR  E3",   u"编码缓冲异常  E3",   u"編碼緩衝異常  E3"},
    {u"QUEUE ERROR  E4",    u"画面队列异常  E4",   u"畫面佇列異常  E4"},
    {u"LIMIT ERROR  E5",    u"录制上限异常  E5",   u"錄製上限異常  E5"},
    {u"FRAME SIZE  E6",     u"画面尺寸异常  E6",   u"畫面尺寸異常  E6"},
    {u"CPU MODE  E7",       u"编码不可用  E7",     u"編碼不可用  E7"},
    {u"STOP ERROR  E8",     u"录制中断  E8",       u"錄製中斷  E8"},
    {u"CHECK MODE  E9",     u"请检查摄像模式  E9", u"請檢查錄影模式  E9"}
};
static const Glyph *const empty[] = {u"NONE", u"未录制", u"未錄製"};
static const Glyph *const sizes[] = {u"160×160", u"256×256", u"320×320"};

static unsigned copy(volatile Glyph *dst, const Glyph *src, unsigned capacity) {
    unsigned n = 0;
    while (n + 1 < capacity && src[n]) {
        dst[n] = src[n];
        n++;
    }
    dst[n] = 0;
    return n;
}

static unsigned result(const Glyph *s) {
    if (s[2] != ' ' || s[6] != 'F' || s[7] != 0) return 0;
    for (unsigned k = 3; k < 6; k++)
        if (s[k] < '0' || s[k] > '9') return 0;
#ifdef XLAB_VIDEO_SIXTY
    if (s[3] > '6' || (s[3] == '6' && (s[4] != '0' || s[5] != '0'))) return 0;
#else
    if (s[3] > '3' || (s[3] == '3' && (s[4] != '0' || s[5] != '0'))) return 0;
#endif
#ifdef XLAB_VIDEO_SIXTY
    if (s[0] == 'E' && s[1] == '0') return 2;
#else
    if (s[0] == 'D' && s[1] == 'C') return 2;
#endif
    if (s[0] != 'E') return 0;
    if (s[1] == 'X') return 1;
    if (s[1] >= '1' && s[1] <= '9') return 2 + s[1] - '0';
    return 0;
}

/* Only the result row and a ceiling change need to refresh these strings.
 * Read the status once. No setting or encoder state is written here. */
unsigned refresh_display(void) {
    const volatile Glyph *raw = (const volatile Glyph *)0x0086fcc0;
    volatile Display *out = (volatile Display *)0x0086fd00;
    unsigned rate = *(const volatile unsigned *)0x0086fc84;
    Glyph text[8];
    for (unsigned i = 0; i < 8; i++) text[i] = raw[i];
    unsigned row = result(text);
    for (unsigned lang = 0; lang < 3; lang++) {
        volatile Display *d = out + lang;
        copy(d->title, titles[row][lang], 24);
        unsigned first = copy(d->center, lang == 0 ? u"CENTER  " : lang == 1 ? u"仅中心  " : u"僅中心  ", 24);
        copy(d->center + first, sizes[rate > 2 ? 0 : rate], 24 - first);
        if (!row) {
            copy(d->count, empty[lang], 8);
            continue;
        }
        unsigned n = 0;
        for (unsigned k = 3; k < 6; k++)
            if (n || k == 5 || text[k] != '0') d->count[n++] = text[k];
        if (lang) d->count[n++] = ' ';
        d->count[n++] = lang == 0 ? 'F' : lang == 1 ? u'帧' : u'幀';
        d->count[n] = 0;
    }
    __asm__ volatile("dmb ish" ::: "memory");
    return 0;
}
