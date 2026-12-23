.syntax unified
.arm
.arch armv7-a
.global playback_pitch
playback_pitch:
 @ Called with a temporary RESZ descriptor. Keep the visible rectangle.
 @ Only the 2656 movie's decoded Y0L2 source has 32 extra pixels per row.
 ldr r1,[r0,#0x10]
 cmp r1,#3
 ldreq r1,[r0,#0x14]
 addeq r1,r1,#1
 cmpeq r1,#2656
 ldreq r1,[r0,#0x18]
 movweq r2,#1495
 cmpeq r1,r2
 ldreq r1,[r0,#0xf0]
 cmpeq r1,#10624
 moveq r1,#10752
 streq r1,[r0,#0xf0]
 ldr pc,=0x011fb0a4
.ltorg
