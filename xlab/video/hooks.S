.syntax unified
.arm
.arch armv7-a
.fpu neon
.equ ACTIVE, 0x86fc40
.macro alt name, ret, reg, dim, off:vararg
.global \name
\name:
 push {r0,ip}
 mrs r0,apsr
 ldr ip,=ACTIVE
 ldr ip,[ip]
 cmp ip,#1
 bne 1f
#ifdef XLAB_VIDEO_SIXTY
 .if \dim
  ldr ip,=0x86fc3c
  ldr ip,[ip]
  cmp ip,#2
  beq 1f
 .endif
#endif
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
alt in_w,0x2501094,0xe3a03d1e,1,movw r3,#3840
alt in_h,0x250109c,0xe3003438,1,movw r3,#2160
alt dma_pitch,0x2370300,0xe5963040,1,movw r3,#3840
alt resz_pitch,0x2505ae8,0xe5943008,1,movw r3,#3840
#else
alt in_w,0x2501094,0xe3a03d1e,1,movw r3,#2658
alt in_h,0x250109c,0xe3003438,1,movw r3,#1494
alt dma_pitch,0x2370300,0xe5963040,1,movw r3,#2688
alt resz_pitch,0x2505ae8,0xe5943008,1,movw r3,#2688
#endif
alt get_a,0x233cecc,0xe51b10fc,0,ldr r1,=0x80402
alt get_b,0x233dbd8,0xe51b10fc,0,ldr r1,=0x80402
alt get_c,0x233dcec,0xe51b10fc,0,ldr r1,=0x80402
alt get_d,0x233df18,0xe51b20fc,0,ldr r2,=0x80402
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
#ifdef XLAB_VIDEO_SIXTY
 bne 2f
 ldr ip,=0x86fc3c
 ldr ip,[ip]
 cmp ip,#2
 movweq r0,#(\dim/2)
 movwne r0,#\dim
 b 1f
2:
#else
 movweq r0,#\dim
#endif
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

#ifdef XLAB_VIDEO_SIXTY
 @ Standby draws the resolution and cadence separately. A movie
 @ mode preview changes neither the control block nor the time base.
 @ Answer the UI's fps * 100 predicate only for a virtual 60P choice.
.global live_rate
live_rate:
 ldr ip,=0x86fc80
 ldr ip,[ip]
 cmp ip,#14
 cmpne ip,#50
 bne 1f
 movw ip,#6000
 cmp r0,ip
 moveq r0,#1
 movne r0,#0
 bx lr
1:
 str fp,[sp,#-4]!
 add fp,sp,#0
 ldr pc,=0x0382e258

 @ The factory reader classifies nominal fps*100. Preserve 59.94
 @ and route exact 60 through the same 60-picture playback class.
.global player_rate
player_rate:
 movw r3,#6000
 cmp r0,r3
 movwne r3,#5994
 cmpne r0,r3
 ldr pc,=0x03f180f8

 @ Only the selected integer movie uses one non-drop label per picture.
.macro clock name, ret, old, new:vararg
.global \name
\name:
 push {r1,ip}
 mrs r1,apsr
 ldr ip,=0x86fc3c
 ldr ip,[ip]
 cmp ip,#0
 beq 1f
 \new
 b 2f
1: .word \old
2: msr apsr_nzcvq,r1
 pop {r1,ip}
 ldr pc,=\ret
.endm

 @ Sample MOVDC0 after the original interrupt acknowledgement.
.global capture_irq
capture_irq:
 push {r0-r3,ip,lr}
 mrs r0,apsr
 push {r0,r1}
 bl capture_stamp
 pop {r0,r1}
 msr apsr_nzcvq,r0
 pop {r0-r3,ip,lr}
 movw r3,#0xc3d0
 ldr pc,=0x11bd2a4
.ltorg

 @ The four maps are made once, after the original layout check.
 @ Each store emits ten consecutive 64-byte line addresses. Clean the
 @ list before eventually returning the same region to stock DMA.
.global line_map
line_map:
 push {r4-r10,lr}
 mov r2,r1
 add r3,r1,#64
 add r4,r1,#128
 add r5,r1,#192
 add r6,r1,#256
 add r7,r1,#320
 add r8,r1,#384
 add r9,r1,#448
 add r10,r1,#512
 add ip,r1,#576
 movw r1,#34560
1:
 stmia r0!,{r2-r10,ip}
 add r2,r2,#640
 add r3,r3,#640
 add r4,r4,#640
 add r5,r5,#640
 add r6,r6,#640
 add r7,r7,#640
 add r8,r8,#640
 add r9,r9,#640
 add r10,r10,#640
 add ip,ip,#640
 subs r1,r1,#1
 bne 1b
 movw r1,#21600
2:
 sub r0,r0,#64
 mcr p15,0,r0,c7,c10,1
 subs r1,r1,#1
 bne 2b
 dsb sy
 pop {r4-r10,pc}

 @ Read ten addresses at a time. 5760 x 6 x 10 = 345600 invalidations.
 @ The caller verifies the frame slot and issues DSB before reading it.
.global line_read
line_read:
 push {r4-r10,lr}
 movw r1,#5760
1:
 .rept 6
 ldmia r0!,{r2-r10,ip}
 mcr p15,0,r2,c7,c6,1
 mcr p15,0,r3,c7,c6,1
 mcr p15,0,r4,c7,c6,1
 mcr p15,0,r5,c7,c6,1
 mcr p15,0,r6,c7,c6,1
 mcr p15,0,r7,c7,c6,1
 mcr p15,0,r8,c7,c6,1
 mcr p15,0,r9,c7,c6,1
 mcr p15,0,r10,c7,c6,1
 mcr p15,0,ip,c7,c6,1
 .endr
 subs r1,r1,#1
 bne 1b
 pop {r4-r10,pc}

clock clock_pcm,0x2333730,0xe30b2bb0,movw r2,#48000
 @ The final REC RUN conversion happens after finish has restored
 @ the live selection. This switch still receives timing ID minus
 @ one. Count row 06 at 60 and leave row 04 at 30 even at teardown.
.global clock_counter
clock_counter:
 push {r1,ip}
 mrs ip,apsr
 cmp r0,#5
 moveq r0,#60
 movne r0,#30
 msr apsr_nzcvq,ip
 pop {r1,ip}
 ldr pc,=0x2331858
 @ The native muxer discards the trailing UHD work request, while
 @ REC RUN includes it in its next label. Reconcile the one clean
 @ drain at the final conversion. r3 is the last label before wrap.
.global close_label
close_label:
 push {r1,r4,ip,lr}
 mrs r4,apsr
 ldr ip,=0x86fc58
 ldr r1,[ip]
 cmp r1,#1
 bne 1f
 mov r1,#0
 str r1,[ip]
 ldrb r1,[r2,#0xfa6]
 cmp r1,#6
 bne 1f
 cmp r0,#0
 moveq r0,r3
 subne r0,r0,#1
1:
 msr apsr_nzcvq,r4
 pop {r1,r4,ip,lr}
 str r0,[r2,#0xf98]
 ldr pc,=0x23364d8
.ltorg
clock clock_step,0x2336a34,0xe2033001,mov r3,#0
clock clock_nondrop,0x2343004,0xe5d53ce5,mov r3,#1
clock clock_label,0x234367c,0xe3a0201e,mov r2,#60
.ltorg
#endif

#ifdef XLAB_VIDEO_SIXTY
 @ Compare 48 pixels across 16 scanlines plus the predictor. Each
 @ unsigned lane forms a closed cycle. Any strict increase sets QC.
 @ Alternate halves of the NEON register file to retain each new row.
.macro next_odd row
 vldmia \row,{d16-d31}
 vqsub.u32 q0,q0,q8
 vqsub.u32 q1,q1,q9
 vqsub.u32 q2,q2,q10
 vqsub.u32 q3,q3,q11
 vqsub.u32 q4,q4,q12
 vqsub.u32 q5,q5,q13
 vqsub.u32 q6,q6,q14
 vqsub.u32 q7,q7,q15
.endm
.macro next_even row
 vldmia \row,{d0-d15}
 vqsub.u32 q8,q8,q0
 vqsub.u32 q9,q9,q1
 vqsub.u32 q10,q10,q2
 vqsub.u32 q11,q11,q3
 vqsub.u32 q12,q12,q4
 vqsub.u32 q13,q13,q5
 vqsub.u32 q14,q14,q6
 vqsub.u32 q15,q15,q7
.endm

 @ r0 predictor, r1 byte pitch, r2 number of complete 48-pixel groups.
 @ Return the length of the matching prefix in 16-pixel blocks.
.global match_bands
match_bands:
 push {r0,r4-r11,lr}
 vpush {d8-d15}
 vmrs r3,fpscr
 push {r2,r3}
 bic ip,r3,#0x8000000
 vmsr fpscr,ip
 add r11,r0,r2,lsl #7
 mov ip,r1
 add r1,r0,ip
 add r2,r1,ip
 add r3,r2,ip
 add r4,r3,ip
 add r5,r4,ip
 add r6,r5,ip
 add r7,r6,ip
 add r8,r7,ip
 add r9,r8,ip
 add r10,r9,ip
1:
 @ Eleven streams use load writeback. lr walks the final six rows.
 vldmia r0,{d0-d15}
 next_odd r1!
 next_even r2!
 next_odd r3!
 next_even r4!
 next_odd r5!
 next_even r6!
 next_odd r7!
 next_even r8!
 next_odd r9!
 add lr,r10,ip
 next_even r10!
 next_odd lr
 .rept 2
 add lr,lr,ip
 next_even lr
 add lr,lr,ip
 next_odd lr
 .endr
 add lr,lr,ip
 next_even lr
 next_odd r0!
 vmrs lr,fpscr
 tst lr,#0x8000000
 bne 2f
 cmp r0,r11
 blo 1b
 b 3f
2:
 sub r0,r0,#128
3:
 pop {r2,r3}
 vmsr fpscr,r3
 vpop {d8-d15}
 pop {r1,r4-r11,lr}
 sub r0,r0,r1
 lsr r0,r0,#7
 add r0,r0,r0,lsl #1
 bx lr
#endif
