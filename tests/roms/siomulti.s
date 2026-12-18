@ siomulti.s: homebrew SIO Multi-Play test ROM for PixelTether (2-4 players).
@ The parent starts N transfers per frame (--defsym N=1|4|16|64), spread over the frame by VCOUNT
@ (back to back when they do not fit: 115200 bps, ~2621 cycles per player). Every GBA sends
@ (ID << 12) | (transfers & 0xFFF), so every received word can be checked: each slot must hold the
@ previous value of that GBA + 1 (or 0xFFFF when nobody is there).
@ EWRAM results: 0x02000000 child flag, +4 transfers, +8 errors, +0xC frames, +0x10 own ID,
@                0x02000020 + 4*slot: last word seen per slot.
.arm
.section .text
.global _start
_start:
  b main
  .space 0xBC
.equ STEP, 160 / N
main:
  ldr r0, =0x04000134          @ RCNT = 0 (SIO)
  mov r1, #0
  strh r1, [r0]
  ldr r0, =0x04000128          @ SIOCNT: Multi-Play, 115200 bps, IRQ on
  ldr r1, =0x6003
  strh r1, [r0]
  ldr r0, =0x03007FFC
  ldr r1, =irq
  str r1, [r0]
  ldr r0, =0x04000200          @ IE = serial
  mov r1, #0x80
  strh r1, [r0]
  ldr r0, =0x04000208          @ IME
  mov r1, #1
  strh r1, [r0]
  ldr r2, =0x02000000          @ clear the result area
  mov r1, #0
  mov r3, #0x40
clr:
  subs r3, r3, #4
  str r1, [r2, r3]
  bne clr
  ldr r0, =0x04000128
  ldrh r1, [r0]
  and r1, r1, #4               @ SI: 0 = parent, 1 = child
  mov r1, r1, lsr #2
  str r1, [r2]
  mov r3, #0                   @ first word: counter 0, ID unknown yet (0)
  ldr r0, =0x0400012A
  strh r3, [r0]

frame:
  ldr r4, =0x04000006          @ wait for line 0 of the next frame
w1:
  ldrh r1, [r4]
  cmp r1, #160
  blt w1
w0:
  ldrh r1, [r4]
  cmp r1, #160
  bge w0
  ldr r2, =0x02000000
  ldr r1, [r2, #0xC]
  add r1, r1, #1
  str r1, [r2, #0xC]
  ldr r1, [r2]
  cmp r1, #0
  bne frame                    @ children only answer (IRQ)
  mov r5, #0                   @ transfer index in this frame
  mov r6, #0                   @ target line
xfer:
  ldrh r1, [r4]
  cmp r1, #160                 @ past the visible area: no wrap waiting games here
  bge next_frame
  cmp r1, r6
  blt xfer
  ldr r0, =0x04000128
busy:
  ldrh r1, [r0]
  tst r1, #0x80
  bne busy
  orr r1, r1, #0x80
  strh r1, [r0]
  add r6, r6, #STEP
  add r5, r5, #1
  cmp r5, #N
  blt xfer
next_frame:
  b frame

irq:
  ldr r0, =0x04000202          @ ack
  ldrh r1, [r0]
  strh r1, [r0]
  ldr r12, =0x02000000
  ldr r1, [r12, #4]
  add r1, r1, #1               @ transfers
  str r1, [r12, #4]
  ldr r0, =0x04000128
  ldrh r2, [r0]
  mov r2, r2, lsr #4
  and r2, r2, #3               @ own ID
  str r2, [r12, #0x10]
  @ check the four slots
  ldr r3, =0x04000120
  mov r9, #0
slot:
  mov r10, r9, lsl #1
  ldrh r8, [r3, r10]           @ received word of this slot
  add r11, r12, #0x20
  ldr r7, [r11, r9, lsl #2]    @ last word seen (0 = none yet)
  ldr r10, =0xFFFF
  cmp r8, r10
  beq slot_next                @ nobody there
  cmp r7, #0
  beq slot_store
  ldr r11, [r12, #4]           @ the first two words carry no ID yet: start checking at the third
  cmp r11, #2
  bls slot_store
  add r10, r7, #1              @ expected: same ID, counter + 1
  ldr r11, =0xF000
  and r11, r7, r11
  ldr r12, =0x0FFF
  and r10, r10, r12
  orr r10, r10, r11
  ldr r12, =0x02000000
  cmp r8, r10
  ldrne r11, [r12, #8]
  addne r11, r11, #1
  strne r11, [r12, #8]
slot_store:
  ldr r12, =0x02000000
  orr r10, r8, #0x10000        @ bit 16: seen
  add r11, r12, #0x20
  str r10, [r11, r9, lsl #2]
slot_next:
  ldr r12, =0x02000000
  add r9, r9, #1
  cmp r9, #4
  blt slot
  @ next word: (ID << 12) | (transfers & 0xFFF)
  ldr r1, [r12, #4]
  ldr r10, =0x0FFF
  and r1, r1, r10
  orr r1, r1, r2, lsl #12
  ldr r0, =0x0400012A
  strh r1, [r0]
  bx lr
.ltorg
