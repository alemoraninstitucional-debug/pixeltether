@ PixelTether test ROM (public domain): Multi-Play link that carries the
@ player's buttons. Parent (id 0) starts a transfer every DELAY loops; in
@ the serial IRQ each GBA logs SIOMULTI0-3 and loads its next SIOMLT_SEND
@ with (keys & 0x3FF) | (count & 0xF) << 10 | id << 14, so the log mixes
@ both players' inputs. A tag word (TAG) distinguishes ROM variants.
.arm
.section .text
.global _start
_start:
  b main
  .space 0xBC
main:
  ldr r0, =0x04000134       @ RCNT = 0 (SIO mode)
  mov r1, #0
  strh r1, [r0]
  ldr r0, =0x04000128       @ SIOCNT: multi, 115200, IRQ
  ldr r1, =0x6003
  strh r1, [r0]
  ldr r0, =0x03007FFC       @ IRQ vector
  ldr r1, =irq
  str r1, [r0]
  ldr r0, =0x04000200       @ IE = serial
  mov r1, #0x80
  strh r1, [r0]
  ldr r0, =0x04000208       @ IME = 1
  mov r1, #1
  strh r1, [r0]
  ldr r2, =0x02000008       @ tag
  ldr r1, =TAG
  str r1, [r2]
  ldr r0, =0x04000128
  ldrh r1, [r0]
  and r1, r1, #4
  mov r1, r1, lsr #2        @ id from SI
  ldr r2, =0x02000000
  str r1, [r2]
  mov r3, r1, lsl #14
  ldr r0, =0x0400012A
  strh r3, [r0]
loop:
.ifdef SRAMREAD
  @ save-memory variant: every loop reads one byte of the cartridge save memory
  @ (0x0E000000 + i, i = 0..255) into a running sum at 0x02000020 / index at 0x02000024
  ldr r2, =0x02000020
  ldr r1, [r2, #4]
  add r1, r1, #1
  and r1, r1, #0xFF
  str r1, [r2, #4]
  ldr r0, =0x0E000000
  ldrb r3, [r0, r1]
  ldr r4, [r2]
  add r4, r4, r3
  str r4, [r2]
.endif
  ldr r0, =0x04000128       @ re-read id: a cable may be plugged mid-game
  ldrh r1, [r0]
  and r1, r1, #4
  mov r1, r1, lsr #2
  ldr r2, =0x02000000
  str r1, [r2]
  cmp r1, #0
  bne loop
  ldr r5, =DELAY
d:
  subs r5, r5, #1
  bne d
  ldr r0, =0x04000128
w:
  ldrh r1, [r0]
  tst r1, #0x80
  bne w
  orr r1, r1, #0x80
  strh r1, [r0]
  b loop

irq:
  ldr r0, =0x04000202
  ldrh r1, [r0]
  strh r1, [r0]
  ldr r0, =0x02000004
  ldr r1, [r0]
  add r1, r1, #1
  str r1, [r0]
  @ rolling checksum of every exchanged word at 0x0200000C
  ldr r12, =0x04000120
  ldr r2, [r12]
  ldr r3, [r12, #4]
  ldr r0, =0x0200000C
  ldr r4, [r0]
  eor r4, r4, r4, lsl #5
  add r4, r4, r2
  eor r4, r4, r3, ror #7
  str r4, [r0]
  cmp r1, #4096
  bhi skip
  sub r0, r1, #1
  ldr r4, =0x02000010
  add r4, r4, r0, lsl #3
  str r2, [r4]
  str r3, [r4, #4]
skip:
  ldr r0, =0x04000130       @ KEYINPUT (active low)
  ldrh r2, [r0]
  mvn r2, r2
  ldr r3, =0x3FF
  and r2, r2, r3
  and r3, r1, #0xF
  orr r2, r2, r3, lsl #10
  ldr r0, =0x02000000
  ldr r3, [r0]
  orr r2, r2, r3, lsl #14
  ldr r0, =0x0400012A
  strh r2, [r0]
  bx lr
.ltorg
