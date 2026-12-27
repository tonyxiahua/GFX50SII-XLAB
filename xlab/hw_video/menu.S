.syntax unified
.arm
.arch armv7-a
.equ GUI, 0x0086fc80
.global get_pref, set_pref

@ Clean 5-row orthogonal shooting menu on Video Settings Page 3/3 (0x7f5..0x7f9):
@   Row 0 (0x7f5): 视频编码 (0=H.264, 1=H.265 10b)                  -> max 1
@   Row 1 (0x7f6): 视频码率 (0=50M, 1=100M, 2=150M, 3=200M, 4=全帧内) -> max 4
@   Row 2 (0x7f7): 帧率格式 (0=原厂24-30P, 1=50P, 2=59.94P)          -> max 2
@   Row 3 (0x7f8): 画幅比例 (0=16:9, 1=4:3满幅, 2=3:2中画幅)         -> max 2
@   Row 4 (0x7f9): 色彩曲线 (0=胶片模拟, 1=F-Log, 2=HLG)             -> max 2
get_pref:
    movw ip, #0x7f4
    cmp r0, ip
    ldreq pc, =0x00892050
    movw ip, #0x7f5
    sub ip, r0, ip
    cmp ip, #4
    bhi 1f
    movw r0, #:lower16:GUI
    movt r0, #:upper16:GUI
    ldr r0, [r0, ip, lsl #2]
    bx lr
1:
    ldr pc, =0x00892048

set_pref:
    movw ip, #0x7f4
    cmp r0, ip
    ldreq pc, =0x0089207c
    movw ip, #0x7f5
    sub ip, r0, ip
    cmp ip, #4
    bhi 1f
    push {r4, lr}
    movw r2, #:lower16:GUI
    movt r2, #:upper16:GUI
    mov r3, #2
    cmp ip, #0
    moveq r3, #1
    cmp ip, #1
    moveq r3, #4
    cmp r1, r3
    bhi 3f
    str r1, [r2, ip, lsl #2]
    ldr r3, =hw24_apply_prefs
    blx r3
3:
    pop {r4, lr}
    dmb ish
    mov r0, #0
    bx lr
1:
    ldr pc, =0x00892074
.ltorg
