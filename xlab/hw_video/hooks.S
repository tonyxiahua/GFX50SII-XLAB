.syntax unified
.arm
.arch armv7-a
.equ ACTIVE_GEO,    0x0086fc40
.equ CFG_CODEC,     0x0086fc94
.equ CFG_FPS_MODE,  0x0086fc98
.equ CFG_GEO_MODE,  0x0086fc9c
.equ CFG_BITRATE,   0x0086fca0
.equ CFG_RC_MODE,   0x0086fca4
.equ CFG_INTRA,     0x0086fca8
.equ CFG_VUI_HLG,   0x0086fcac
.equ CFG_ISP_CURVE, 0x0086fcb0
.equ POOL_TABLE,    0x0086e800

@ =========================================================================
@ 1. Hardware V61 Codec, Bitrate, Rate Control & Native All-Intra (GOP=1)
@ =========================================================================
.global hw_codec
hw_codec:
    push {r1, r2, lr}
    ldr r2, =CFG_CODEC
    ldr r1, [r2]
    cmp r1, #0
    bne 2f
    pop {r1, r2, lr}
    ldr pc, =0x012d463c
2:
    mov r0, #1
    pop {r1, r2, pc}

.macro bitrate_hook name, ret_addr
.global \name
\name:
    push {r0, r1}
    mrs r0, apsr
    ldr r1, =CFG_BITRATE
    ldr r1, [r1]
    cmp r1, #0
    movne r2, r1
    ldreq r2, [r2, #2716]
    msr apsr_nzcvq, r0
    pop {r0, r1}
    ldr pc, =\ret_addr
.endm

bitrate_hook hw_br_h264,  0x0233f454
bitrate_hook hw_br_h265a, 0x0233f5c4
bitrate_hook hw_br_h265b, 0x0233f5f4

@ RC_MODE hook at 0x0233f44c (orig: str r1, [r3, #0xc], keeps r1=1 for [r3, #0x14]!)
.global hw_rc_mode
hw_rc_mode:
    push {r0, r4}
    mrs r0, apsr
    ldr r4, =CFG_RC_MODE
    ldr r4, [r4]
    cmp r4, #0
    movne r4, #3
    moveq r4, r1
    str r4, [r3, #0xc]
    msr apsr_nzcvq, r0
    pop {r0, r4}
    ldr pc, =0x0233f450

@ Native All-Intra (GOP=1, P_FRAMES=0, MakerNote=2) hooks
.macro intra_hook name, ret_addr
.global \name
\name:
    push {r0, r1}
    mrs r0, apsr
    ldr r1, =CFG_INTRA
    ldr r1, [r1]
    cmp r1, #0
    movne r3, #0
    ldrbeq r3, [r4, #0xcdd]
    msr apsr_nzcvq, r0
    pop {r0, r1}
    ldr pc, =\ret_addr
.endm

intra_hook hw_tbl_intra, 0x023410dc
intra_hook hw_v61_intra, 0x0233f740
intra_hook hw_mn_intra,  0x023161d4

@ =========================================================================
@ 2. VUI / MOV colr / MakerNote & Real XP4 Hardware 14-bit F-Log / HLG ISP
@ =========================================================================
.global hw_hlg_vui
hw_hlg_vui:
    push {r0, r1}
    mrs r0, apsr
    ldr r1, =CFG_VUI_HLG
    ldr r1, [r1]
    cmp r1, #0
    movne r3, #2
    ldrbeq r3, [r4, #0xcda]
    msr apsr_nzcvq, r0
    pop {r0, r1}
    ldr pc, =0x0233f494

.global hw_hlg_mov
hw_hlg_mov:
    push {r0, r1}
    mrs r0, apsr
    ldr r1, =CFG_VUI_HLG
    ldr r1, [r1]
    cmp r1, #0
    movne r3, #2
    ldrbeq r3, [r6, #0xcda]
    msr apsr_nzcvq, r0
    pop {r0, r1}
    ldr pc, =0x02341fc0

.global hw_mn_curve
hw_mn_curve:
    push {r0, r1}
    mrs r0, apsr
    ldr r1, =CFG_ISP_CURVE
    ldr r1, [r1]
    cmp r1, #0
    movne r3, r1
    bne 1f
    ldr r1, =CFG_VUI_HLG
    ldr r1, [r1]
    cmp r1, #0
    movne r3, #2
    ldrbeq r3, [r4, #0xcda]
1:
    msr apsr_nzcvq, r0
    pop {r0, r1}
    ldr pc, =0x02316528

@ Real XP4 Hardware 14-bit F-Log / HLG ISP curve hook at 0x021a3b08!
@ Movie mode only (r2 in {1, 2}); Still photos (r2 == 0) always store 0!
.global hw_isp_flog
hw_isp_flog:
    sub r2, r2, #1
    cmp r2, #1
    bhi 1f
    ldr r3, =CFG_ISP_CURVE
    ldr r3, [r3]
    cmp r3, #0
    movne r1, r3
    strb r1, [r0, #0x136]
    bx lr
1:
    mov r3, #0
    strb r3, [r0, #0x136]
    bx lr

@ =========================================================================
@ 3. High-FPS Sensor Readout (Row 28 50P & Row 28C 59.94P + HW23 VOB Fix!)
@ =========================================================================
.macro rowmap_r0 name, ret_addr
.global \name
\name:
    cmp r0, #41
    bne 1f
    push {r1, r2}
    mrs r1, apsr
    ldr r2, =CFG_FPS_MODE
    ldr r2, [r2]
    cmp r2, #0
    beq 3f
    mov r0, #28
    msr apsr_nzcvq, r1
    pop {r1, r2}
    ldr pc, =\ret_addr
3:
    msr apsr_nzcvq, r1
    pop {r1, r2}
1:
    ldrb r0, [r3, r0, lsl #2]
    ldr pc, =\ret_addr
.endm

rowmap_r0 hw_row1, 0x024fa81c
rowmap_r0 hw_row3, 0x024fe024

.global hw_row2
hw_row2:
    cmp r0, #41
    bne 1f
    push {r1, r2}
    mrs r1, apsr
    ldr r2, =CFG_FPS_MODE
    ldr r2, [r2]
    cmp r2, #0
    beq 3f
    mov r3, #28
    msr apsr_nzcvq, r1
    pop {r1, r2}
    ldr pc, =0x024fa834
3:
    msr apsr_nzcvq, r1
    pop {r1, r2}
1:
    ldrb r3, [r3, r0, lsl #2]
    ldr pc, =0x024fa834

@ UPSTREAM VMAX hook at 0x024f3254 (orig: udiv r2, r0, r7 = 0xe732f710)
@   CFG_FPS_MODE=1 (50P R28):   r0 = 1080060 (940 * 1149 -> 49.997222 fps)
@   CFG_FPS_MODE=2 (60P R28C):  r0 =  900816 (784 * 1149 -> 59.945738 fps)
.global hw_vmax50
hw_vmax50:
    cmp r5, #41
    bne 1f
    push {r1, r2}
    mrs r1, apsr
    ldr r2, =CFG_FPS_MODE
    ldr r2, [r2]
    cmp r2, #1
    blo 2f
    beq 4f
    ldr r0, =900816
    b 2f
4:
    ldr r0, =1080060
2:
    msr apsr_nzcvq, r1
    pop {r1, r2}
1:
    .word 0xe732f710
    ldr pc, =0x024f3258

@ ISP / RESZ vertical de-squeeze scaler hooks inside 0x02371670:
.global hw_isp_idx8
hw_isp_idx8:
    push {r1, r2}
    mrs r1, apsr
    ldr r2, =CFG_FPS_MODE
    ldr r2, [r2]
    cmp r2, #1
    blo 1f
    moveq r0, #9
    movhi r0, #28
    b 2f
1:
    mov r0, #8
2:
    msr apsr_nzcvq, r1
    pop {r1, r2}
    ldr pc, =0x023718cc

.global hw_isp_idx13
hw_isp_idx13:
    push {r1, r2}
    mrs r1, apsr
    ldr r2, =CFG_FPS_MODE
    ldr r2, [r2]
    cmp r2, #1
    blo 1f
    moveq r0, #9
    movhi r0, #28
    b 2f
1:
    mov r0, #0x13
2:
    msr apsr_nzcvq, r1
    pop {r1, r2}
    ldr pc, =0x023718bc

@ RO-safe 0x0270fe00 ISP calibration / VOB / LSC / Color-Shading getters:
@ HW23: BOTH 50P and 59.94P use Row 28's TRUE b0=12 (keeping Row 28 HOB & clamp intact!),
@ while hw_vob_epilogue shifts ONLY 59.94P VOB rows to Y=4, H=4 (rows 4..7 inside r16=0x0c OB band!).
.global hw_fe00_b0
hw_fe00_b0:
    cmp r0, #41
    bne 1f
    ldr r2, =CFG_FPS_MODE
    ldr r2, [r2]
    cmp r2, #0
    movne r0, #12
    bxne lr
1:
    str fp, [sp, #-4]!
    ldr pc, =0x0235feb8

.global hw_fe00_b8
hw_fe00_b8:
    cmp r0, #41
    bne 1f
    ldr r2, =CFG_FPS_MODE
    ldr r2, [r2]
    cmp r2, #0
    movne r0, #3
    bxne lr
1:
    str fp, [sp, #-4]!
    ldr pc, =0x0235fef0

.global hw_fe00_b1
hw_fe00_b1:
    cmp r0, #41
    bne 1f
    ldr r2, =CFG_FPS_MODE
    ldr r2, [r2]
    cmp r2, #0
    movne r0, #9
    bxne lr
1:
    str fp, [sp, #-4]!
    ldr pc, =0x0235ff20

.global hw_fe00_u4
hw_fe00_u4:
    cmp r0, #41
    bne 1f
    ldr r2, =CFG_FPS_MODE
    ldr r2, [r2]
    cmp r2, #0
    movne r0, #8
    bxne lr
1:
    str fp, [sp, #-4]!
    ldr pc, =0x0235ff50

@ HW23 Surgical VOB window fix at 0x02389a18 (epilogue of 0x02389970):
@ For CFG_FPS_MODE == 2 (59.94P) & sensor_id == 41:
@   - Leaves HOB cases (r5 == 4, 5) 100% untouched (Row 28 X=2 W=12 Y=25 H=62)
@   - Moves all VOB windows to Y=4, H=4 (rows 4..7): after 0..1 dummy lines, before act_y=8!
.global hw_vob_epilogue
hw_vob_epilogue:
    cmp r4, #0
    beq 1f
    ldr r0, =CFG_FPS_MODE
    ldr r0, [r0]
    cmp r0, #2
    bne 1f
    ldr r0, [fp, #-0x30]
    cmp r0, #41
    bne 1f
    cmp r5, #4
    beq 1f
    cmp r5, #5
    beq 1f
    mov r0, #4
    str r0, [r4, #4]
    cmp r5, #6
    strne r0, [r4, #8]
1:
    sub sp, fp, #0x20
    ldr pc, =0x02389a1c

@ Enter 50P (0x0505) or 59.94P (0x0606) at 0x02333584
.global hw_enter50
hw_enter50:
    push {r0, r1, r2, r3, lr}
    ldr r0, =CFG_FPS_MODE
    ldr r0, [r0]
    cmp r0, #1
    blo 1f
    ldr r1, =0x01b19aa2
    movweq r2, #0x0505
    movwne r2, #0x0606
    strh r2, [r1]
    dmb ish
1:
    pop {r0, r1, r2, r3, lr}
    ldr pc, =0x012d1578

@ Non-drop timecode for integer 50.000P only (0x02343000)
.global hw_ndf_tc
hw_ndf_tc:
    push {r0, r1}
    mrs r0, apsr
    ldr r1, =CFG_FPS_MODE
    ldr r1, [r1]
    cmp r1, #1
    moveq r3, #1
    ldrbne r3, [r5, #0xce5]
    msr apsr_nzcvq, r0
    pop {r0, r1}
    ldr pc, =0x02343004

@ =========================================================================
@ 4. Live Display Sync (Main LCD + EVF + Top Shoulder Screen DOTLCD 肩屏)
@ =========================================================================
.global hw_live_rate
hw_live_rate:
    ldr ip, =CFG_FPS_MODE
    ldr ip, [ip]
    cmp ip, #1
    blo 1f
    movweq ip, #5000
    movwne ip, #5994
    cmp r0, ip
    moveq r0, #1
    movne r0, #0
    bx lr
1:
    str fp, [sp, #-4]!
    add fp, sp, #0
    ldr pc, =0x0382e258

.macro dotlcd_fps_hook name, ret_addr
.global \name
\name:
    push {r0, r3}
    mrs r0, apsr
    ldr r3, =CFG_FPS_MODE
    ldr r3, [r3]
    cmp r3, #1
    blo 1f
    moveq r1, #5
    movhi r1, #6
    b 2f
1:
    ldrb r1, [r4, #0x6e]
2:
    msr apsr_nzcvq, r0
    pop {r0, r3}
    ldr pc, =\ret_addr
.endm

dotlcd_fps_hook hw_dotlcd_fps0, 0x020d7cd4
dotlcd_fps_hook hw_dotlcd_fps1, 0x020d7ce4

.macro dotlcd_bps_hook name, ret_addr
.global \name
\name:
    push {r0, r3}
    mrs r0, apsr
    ldr r3, =CFG_BITRATE
    ldr r3, [r3]
    cmp r3, #0
    movne r1, #1
    ldrbeq r1, [r4, #0x588]
    msr apsr_nzcvq, r0
    pop {r0, r3}
    ldr pc, =\ret_addr
.endm

dotlcd_bps_hook hw_dotlcd_bps0, 0x020d87ec
dotlcd_bps_hook hw_dotlcd_bps1, 0x020d87fc

.global hw_dotlcd_mode
hw_dotlcd_mode:
    push {r4, lr}
    ldr ip, =0x02165ccc
    blx ip
    ldr r4, =CFG_FPS_MODE
    ldr r4, [r4]
    cmp r4, #1
    moveq r0, #53
    movhi r0, #50
    pop {r4, pc}

@ =========================================================================
@ 5. Open Gate 4:3 (1920x1440) & 3:2 (1920x1280) Geometry & Pool Hooks
@ =========================================================================
.global in_h
in_h:
    push {r0, ip}
    mrs r0, apsr
    ldr ip, =ACTIVE_GEO
    ldr ip, [ip]
    cmp ip, #1
    movweq r3, #1440
    beq 2f
    cmp ip, #2
    movweq r3, #1280
    beq 2f
    .word 0xe3003438
2:
    msr apsr_nzcvq, r0
    pop {r0, ip}
    ldr pc, =0x0250109c

.macro table name, reg, ret
.global \name
\name:
    push {r0, r1}
    mrs r0, apsr
    ldr r1, =ACTIVE_GEO
    ldr r1, [r1]
    cmp r1, #1
    blo 1f
    ldr r1, =0x02ea724c
    ldrb r1, [r1]
    cmp r1, #2
    ldrlo \reg, =POOL_TABLE
    blo 2f
1:
    ldr \reg, =0x026faf38
2:
    msr apsr_nzcvq, r0
    pop {r0, r1}
    ldr pc, =\ret
.endm

table get_pool1, r3, 0x0229d484
table get_pool2, r3, 0x0229d520
table get_pool3, r3, 0x0229d788
table get_count, r2, 0x0229e320
table get_lookup, ip, 0x0229e364

.global ht
ht:
    cmp r0, #58
    ldrne r0, [r3, r0, lsl #2]
    bne 1f
    ldr ip, =ACTIVE_GEO
    ldr ip, [ip]
    cmp ip, #1
    movweq r0, #1440
    beq 1f
    cmp ip, #2
    movweq r0, #1280
    ldrne r0, [r3, r0, lsl #2]
1:
    ldr pc, =0x012ddcbc

.ltorg
