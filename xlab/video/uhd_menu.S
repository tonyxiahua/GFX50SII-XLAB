/* Included only in the UHD build. In 2.12, opening a list previews
 * each cursor change. Keep the resolution flag in volatile R23 RAM.
 * The native movie backend must see only its own four timing IDs. */
.equ BACKUP, 16
.equ FOOTERS, 0x86fe80
.macro movie_key other
 movw ip,#0x407
 cmp r0,ip
 ldrne pc,=\other
.endm
.macro match_four reg, base
 cmp \reg,#\base
 cmpne \reg,#(\base+3)
 cmpne \reg,#(\base+6)
 cmpne \reg,#(\base+9)
.endm
.global transaction, get_mode, set_mode, valid_mode, movie_info
transaction:
 movie_key 0x2165ccc
 @ R5 is the saved action parameter of the 2.12 list reader.
 @ 0x16 opens a choice, 0x17 cancels it (even at the same rate).
 ldr ip,=GUI
 cmp r5,#0x16
 ldreq r1,[ip]
 streq r1,[ip,#BACKUP]
 cmp r5,#0x17
 ldreq r1,[ip,#BACKUP]
 streq r1,[ip]
 b read_mode
get_mode:
 movie_key 0x2165ccc
read_mode:
 push {r4,lr}
 ldr ip,=0x2165ccc
 blx ip
 ldr ip,=GUI
 ldr ip,[ip]
#ifdef XLAB_VIDEO_SIXTY
 cmp ip,#14
 cmpne ip,#50
 cmpeq r0,#56
 moveq r0,ip
#endif
 match_four ip,56
 cmpeq r0,ip
 subeq r0,r0,#36
 pop {r4,pc}
set_mode:
 movie_key 0x215a348
#ifdef XLAB_VIDEO_SIXTY
 cmp r1,#14
 cmpne r1,#50
 moveq ip,r1
 moveq r1,#56
 beq 2f
#endif
 match_four r1,20
 beq 1f
 match_four r1,56
 ldrne pc,=0x215a348
 mov ip,#0
 b 2f
1:
 add r1,r1,#36
 mov ip,r1
2:
 push {r2,r3}
 ldr r2,=GUI
 str ip,[r2]
 dmb ish
 pop {r2,r3}
 ldr pc,=0x215a348
valid_mode:
 movie_key 0x216d50c
#ifdef XLAB_VIDEO_SIXTY
 cmp r1,#14
 cmpne r1,#50
 moveq r1,#56
#endif
 match_four r1,20
 addeq r1,r1,#36
 ldr pc,=0x216d50c

/* Keep the normal FHD resolution and card time renderer unmodified.
 * Show the actual trial length for a UHD cursor, even before pressing OK.
 * All four translated text descriptors have the native 84-byte stride. */
movie_info:
 ldrd r2,r3,[fp,#-0x44]
 cmp r3,#0
 bne 1f
 match_four r2,20
#ifdef XLAB_VIDEO_SIXTY
 cmpne r2,#14
 cmpne r2,#50
#endif
 bne 1f
 ldr r0,=FOOTERS
 ldr ip,=GUI
#ifndef XLAB_VIDEO_SIXTY
 ldr r2,[ip,#12]
#endif
 ldr ip,[ip,#8]
 cmp ip,#2
 movhi ip,#0
#ifdef XLAB_VIDEO_SIXTY
 cmp r2,#50
#else
 cmp r2,#1
#endif
 moveq ip,#3
 add r0,r0,ip,lsl #6
 add r0,r0,ip,lsl #4
 add r0,r0,ip,lsl #2
 mov r2,#0x4f
 str r2,[sp,#8]
 str r2,[sp,#4]
 str r2,[sp]
 mov r3,r2
 mov r1,#0x26
 ldr pc,=0x38dce80
1:
 ldrd r2,r3,[fp,#-0x94]
 orrs r3,r2,r3
 ldr pc,=0x38e0150
.ltorg
