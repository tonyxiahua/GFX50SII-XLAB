.syntax unified
.arm
.arch armv7-a
.equ GUI, 0x86fc80
.global get_pref,set_pref
get_pref:
 @ The original CMP at 0x892040 already selected IDs >= 0x7f4.
 @ Handle the 800T preference at its existing entry.
 movw ip,#0x7f4
 cmp r0,ip
 ldreq pc,=0x892050
 movw ip,#0x7f5
 sub ip,r0,ip
 cmp ip,#4
 beq refresh_display
 bhi 1f
#ifdef XLAB_VIDEO_UHD
 @ Resolution is owned by the native movie mode list.
 cmp ip,#0
 moveq r0,#0
 bxeq lr
#endif
 movw r0,#:lower16:GUI
 movt r0,#:upper16:GUI
 ldr r0,[r0,ip,lsl #2]
 bx lr
1: ldr pc,=0x892048
set_pref:
 movw ip,#0x7f4
 cmp r0,ip
 ldreq pc,=0x89207c
 movw ip,#0x7f5
 sub ip,r0,ip
 cmp ip,#4
 moveq r0,#0
 bxeq lr
 bhi 1f
#ifdef XLAB_VIDEO_UHD
 @ Resolution is owned by the native movie mode list.
 cmp ip,#0
 moveq r0,#0
 bxeq lr
#endif
 movw r0,#:lower16:GUI
 movt r0,#:upper16:GUI
 mov r2,#2
#ifdef XLAB_VIDEO_UHD
 cmp ip,#3
#else
 cmp ip,#0
#endif
#ifdef XLAB_VIDEO_SIXTY
 moveq r2,#0
#else
 moveq r2,#1
#endif
 cmp r1,r2
 strls r1,[r0,ip,lsl #2]
 dmb ish
 @ Update the center size when the bitrate cap changes.
 cmp ip,#1
 beq refresh_display
 mov r0,#0
 bx lr
1: ldr pc,=0x892074
.ltorg
#ifdef XLAB_VIDEO_UHD
#include "uhd_menu.S"
#endif
