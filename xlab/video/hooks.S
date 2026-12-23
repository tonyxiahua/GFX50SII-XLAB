.syntax unified
.arm
.arch armv7-a
.fpu neon
.equ ACTIVE, 0x86fc40
.macro alt name, ret, reg, off:vararg
.global \name
\name:
 push {r0,ip}
 mrs r0,apsr
 ldr ip,=ACTIVE
 ldr ip,[ip]
 cmp ip,#1
 bne 1f
 \off
 b 2f
1:
 .word \reg
2:
 msr apsr_nzcvq,r0
 pop {r0,ip}
 ldr pc,=\ret
.endm
#ifdef XLAB_VIDEO_UHD
alt in_w,0x2501094,0xe3a03d1e,movw r3,#3840
alt in_h,0x250109c,0xe3003438,movw r3,#2160
alt dma_pitch,0x2370300,0xe5963040,movw r3,#3840
alt resz_pitch,0x2505ae8,0xe5943008,movw r3,#3840
#else
alt in_w,0x2501094,0xe3a03d1e,movw r3,#2658
alt in_h,0x250109c,0xe3003438,movw r3,#1494
alt dma_pitch,0x2370300,0xe5963040,movw r3,#2688
alt resz_pitch,0x2505ae8,0xe5943008,movw r3,#2688
#endif
alt get_a,0x233cecc,0xe51b10fc,ldr r1,=0x80402
alt get_b,0x233dbd8,0xe51b10fc,ldr r1,=0x80402
alt get_c,0x233dcec,0xe51b10fc,ldr r1,=0x80402
alt get_d,0x233df18,0xe51b20fc,ldr r2,=0x80402
.global begin_software
begin_software:
 @ 2.12 already reset the AVC header store. Select the software session
 @ before any V61 header buffers, JOB or GO commands can be queued.
 ldr r3,=ACTIVE
 ldr r3,[r3]
 cmp r3,#1
 moveq r4,#0
 ldreq pc,=0x0233f0bc
 ldr r3,[r6,#0x610]
 ldr pc,=0x0233f0d8
.global bit_width
bit_width:
 push {r0,r2}
 mrs r0,apsr
 ldr r2,=ACTIVE
 ldr r2,[r2]
 cmp r2,#1
#ifdef XLAB_VIDEO_UHD
 @ Both width-1 and height-1 exceed 11 bits. Only extend the exact
 @ movie pair. Emulate both original BFIs for all other clients.
 movw r2,#3839
 cmpeq ip,r2
 movw r2,#2159
 cmpeq r3,r2
 bfieq r1,r3,#16,#12
 bfine r1,r3,#16,#11
#else
 movw r2,#0xa7f
 cmpeq ip,r2
#endif
 bfieq r1,ip,#0,#12
 bfine r1,ip,#0,#11
 msr apsr_nzcvq,r0
 pop {r0,r2}
#ifdef XLAB_VIDEO_UHD
 ldr pc,=0x11bd530
#else
 ldr pc,=0x11bd52c
#endif
.global wrap
wrap:
 ldr ip,=ACTIVE
 ldr ip,[ip]
 cmp ip,#1
 ldrne pc,=0x12004d0
 mrc p15,0,ip,c1,c0,2
 and ip,ip,#0xf00000
 cmp ip,#0xf00000
 beq 1f
 ldr ip,=ACTIVE
 mov r0,#7
 str r0,[ip,#-52]
 mvn r0,#0
 bx lr
1:
 push {r4,lr}
 vpush {d0-d15}
 vpush {d16-d31}
 vmrs r4,fpscr
 bl submit
 vmsr fpscr,r4
 vpop {d16-d31}
 vpop {d0-d15}
 pop {r4,pc}
.ltorg
.macro table name, reg, ret
.global \name
\name:
 push {r0,r1}
 mrs r0,apsr
 ldr r1,=ACTIVE
 ldr r1,[r1]
 cmp r1,#1
 bne 1f
 ldr r1,=0x02ea724c
 ldrb r1,[r1]
 cmp r1,#2
#ifdef XLAB_VIDEO_UHD
 ldrlo \reg,=0x86ec00
#else
 ldrlo \reg,=0x86e800
#endif
 blo 2f
1: ldr \reg,=0x26faf38
2: msr apsr_nzcvq,r0
 pop {r0,r1}
 ldr pc,=\ret
.endm
table get_pool1,r3,0x229d484
table get_pool2,r3,0x229d520
table get_pool3,r3,0x229d788
table get_count,r2,0x229e320
table get_lookup,ip,0x229e364
.ltorg
.macro get_dim name, dim, ret
.global \name
\name:
 cmp r0,#58
 ldrne r0,[r3,r0,lsl #2]
 bne 1f
 ldr ip,=ACTIVE
 ldr ip,[ip]
 cmp ip,#1
 movweq r0,#\dim
 ldrne r0,[r3,r0,lsl #2]
1: ldr pc,=\ret
.endm
#ifdef XLAB_VIDEO_UHD
get_dim wd,3840,0x12ddb4c
get_dim ht,2160,0x12ddcbc
#else
get_dim wd,2656,0x12ddb4c
get_dim ht,1494,0x12ddcbc
#endif
.ltorg
.global clamp
clamp:
 push {r1, r2}
 ldr r1,=ACTIVE
 ldr r2,[r1]
 cmp r2,#1
 bne 1f
 ldr r1,[r1,#4]
 ldr r2,[r3,#0xac4]
 cmp r2,r1
 strhi r1,[r3,#0xac4]
1:
 ldr r3,[r3,#0xac4]
 pop {r1,r2}
 ldr pc,=0x234099c
.ltorg
