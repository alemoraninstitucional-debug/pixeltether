.arm
.section .text
.global _start
_start:
  b main
  .space 0xBC
main:
  ldr r0, =0x04000134
  mov r1, #0
  strh r1, [r0]
  ldr r0, =0x04000128
  ldr r1, =0x6003
  strh r1, [r0]
  ldr r0, =0x03007FFC
  ldr r1, =irq
  str r1, [r0]
  ldr r0, =0x04000200
  mov r1, #0x80
  strh r1, [r0]
  ldr r0, =0x04000208
  mov r1, #1
  strh r1, [r0]
  ldr r0, =0x04000128
  ldrh r1, [r0]
  and r1, r1, #4
  mov r1, r1, lsr #2
  ldr r2, =0x02000000
  str r1, [r2]
  mov r3, r1, lsl #14
  orr r3, r3, #0xA000
  ldr r0, =0x0400012A
  strh r3, [r0]
loop:
  ldr r2, =0x02000000
  ldr r1, [r2]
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
  cmp r1, #4096
  bhi skip
  sub r2, r1, #1
  ldr r3, =0x02000010
  add r3, r3, r2, lsl #3
  ldr r12, =0x04000120
  ldr r2, [r12]
  str r2, [r3]
  ldr r2, [r12, #4]
  str r2, [r3, #4]
skip:
  ldr r0, =0x02000000
  ldr r2, [r0]
  mov r2, r2, lsl #14
  orr r2, r2, #0xA000
  ldr r3, =0xFFF
  and r3, r1, r3
  orr r2, r2, r3
  ldr r0, =0x0400012A
  strh r2, [r0]
  bx lr
.ltorg
