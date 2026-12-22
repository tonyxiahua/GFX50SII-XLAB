/*
 * Entry on the simulated ARM movie task immediately before it submits
 * 3001. r1 is its frame descriptor, r2 the current physical DMA address,
 * r3 the offset from physical memory to the queue's virtual address.
 * Clang emits one position-independent .text section. The C entry follows
 * the aligned final label directly. Never installed in a firmware file.
 */
.syntax unified
.arm
.arch armv7-a
.fpu neon
.global arm422_submit
arm422_submit:
    push    {r0-r12,lr}
    /* Accept only the eight declared destination slots. */
    movw    r4, #0x3000
    movt    r4, #0x7582
    mov     r5, #8
1:
    cmp     r2, r4
    beq     2f
    add     r4, r4, #0xb50000
    subs    r5, r5, #1
    bne     1b
    b       6f
2:
    ldrh    r4, [r1, #0x18]
    movw    r5, #0xf122
    cmp     r4, r5
    bne     6f
    ldr     r4, [r1, #0x34]
    cmp     r4, #7168
    bne     6f
    mov     r0, r2
    add     r1, r0, #0xa50000
    mov     r2, #0x100000
    movw    r4, #0x8000
    movt    r4, #0x7bc5
    ldr     r3, [r4]
    add     r5, r3, #1
    str     r5, [r4]
    vpush   {d0-d15}
    vpush   {d16-d31}
    adr     lr, 3f
    b       9f
3:
    vpop    {d16-d31}
    vpop    {d0-d15}
    cmp     r0, #0
    beq     6f
    pop     {r0-r12,lr}
    add     r3, r3, r2
    str     r3, [r1, #0x1c]
    add     ip, r3, #0xa50000
    str     ip, [r1, #0x24]
    mov     r3, #0
    bx      lr
6:
    /* Request validation stops the run instead of accepting a stale NAL. */
    pop     {r0-r12,lr}
    mov     r3, #0
    str     r3, [r1, #0x1c]
    str     r3, [r1, #0x24]
    bx      lr
    .balign 16
9:
