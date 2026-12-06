@ PixelTether test ROM: GBA Wireless Adapter (RFU) protocol, homebrew.
@ HOST=1: handshake, broadcast data, host start, wait for a client, then every frame
@         send 0xA0000000|n and read what the client sent.
@ HOST=0: handshake, scan broadcasts, connect to the host found, then every frame
@         read what the host sent and send 0xB0000000|n.
@ EWRAM 0x02000000: [0] stage (4 = exchanging data), [4] words received, [8] TAG,
@ [12] last word received, [16] own counter, [20] device id / slot, 0x02000100 response.
.arm
.section .text
.global _start
_start:
  b main
  .space 0xBC
main:
  ldr r0, =0x04000134         @ RCNT = 0: normal serial mode
  mov r1, #0
  strh r1, [r0]
  ldr r9, =0x02000000
  mov r1, #0
  str r1, [r9, #0]
  str r1, [r9, #4]
  str r1, [r9, #12]
  str r1, [r9, #16]
  ldr r1, =TAG
  str r1, [r9, #8]
  mov r1, #1
  str r1, [r9, #0]
  ldr r0, =0x0000494E         @ adapter handshake
  bl xfer
  ldr r0, =0xB0BB8001
  bl xfer
  mov r1, #2
  str r1, [r9, #0]
.if HOST
  ldr r4, =0x99660616         @ broadcast data, 6 words
  ldr r5, =bdata
  bl cmd
  ldr r4, =0x99660019         @ host start
  bl cmd
  mov r1, #3
  str r1, [r9, #0]
accept:
  bl wframe
  ldr r4, =0x9966001A         @ list connected clients
  bl cmd
  cmp r6, #0
  beq accept
  mov r1, #4
  str r1, [r9, #0]
hloop:
  bl wframe
  ldr r1, [r9, #16]
  add r1, r1, #1
  str r1, [r9, #16]
  ldr r5, =0x02000080
  mov r2, #4
  str r2, [r5]
  orr r1, r1, #0xA0000000
  str r1, [r5, #4]
  ldr r4, =0x99660224         @ send data: header (4 bytes) + 1 word
  bl cmd
  ldr r4, =0x99660026         @ receive data
  bl cmd
  cmp r6, #2
  blt hloop
  ldr r1, =0x02000100
  ldr r2, [r1]
  cmp r2, #0
  beq hloop
  ldr r2, [r1, #4]
  str r2, [r9, #12]
  ldr r2, [r9, #4]
  add r2, r2, #1
  str r2, [r9, #4]
  b hloop
.else
  ldr r4, =0x9966001C         @ broadcast read start
  bl cmd
scan:
  bl wframe
  ldr r4, =0x9966001D         @ broadcast read
  bl cmd
  cmp r6, #7
  blt scan
  ldr r1, =0x02000100
  ldr r2, [r1]
  ldr r3, =0xFFFF
  and r2, r2, r3
  str r2, [r9, #20]
  ldr r5, =0x02000080
  str r2, [r5]
  ldr r4, =0x9966011F         @ connect to that device id
  bl cmd
  mov r1, #3
  str r1, [r9, #0]
isconn:
  bl wframe
  ldr r4, =0x99660020         @ connection status
  bl cmd
  ldr r1, =0x02000100
  ldr r2, [r1]
  tst r2, #0x01000000
  bne isconn
  tst r2, #0x02000000
  bne scan
  mov r2, r2, lsr #16
  and r2, r2, #3
  str r2, [r9, #20]
  mov r1, #4
  str r1, [r9, #0]
cloop:
  bl wframe
  ldr r4, =0x99660026         @ receive data
  bl cmd
  cmp r6, #2
  blt csend
  ldr r1, =0x02000100
  ldr r2, [r1]
  cmp r2, #0
  beq csend
  ldr r2, [r1, #4]
  str r2, [r9, #12]
  ldr r2, [r9, #4]
  add r2, r2, #1
  str r2, [r9, #4]
csend:
  ldr r1, [r9, #16]
  add r1, r1, #1
  str r1, [r9, #16]
  ldr r5, =0x02000080
  orr r1, r1, #0xB0000000
  str r1, [r5, #4]
  ldr r2, [r9, #20]           @ header: 4 bytes << (8 + slot * 5)
  mov r3, #5
  mul r3, r2, r3
  add r3, r3, #8
  mov r2, #4
  mov r2, r2, lsl r3
  str r2, [r5]
  ldr r4, =0x99660224
  bl cmd
  b cloop
.endif

@ cmd: r4 = command header, r5 = argument words. Out: r6 = response words (at
@ 0x02000100), r7 = response header. Uses r0-r3, r8, r10, r11.
cmd:
  mov r11, lr
  mov r0, r4
  bl xfer
  mov r8, r4, lsr #8
  and r8, r8, #0xFF
  mov r10, r5
1:
  cmp r8, #0
  beq 2f
  ldr r0, [r10], #4
  bl xfer
  sub r8, r8, #1
  b 1b
2:
  ldr r0, =0x80000000
  bl xfer
  mov r7, r0
  and r1, r0, #0xFF
  cmp r1, #0xEE
  bne 3f
  ldr r0, =0x80000000         @ error: one code word, no data
  bl xfer
  mov r6, #0
  bx r11
3:
  mov r6, r7, lsr #8
  and r6, r6, #0xFF
  mov r8, #0
  ldr r10, =0x02000100
4:
  cmp r8, r6
  bxeq r11
  ldr r0, =0x80000000
  bl xfer
  str r0, [r10], #4
  add r8, r8, #1
  b 4b

@ xfer: one 32-bit transfer as master (2 MHz). r0 in / out. Uses r1, r2.
xfer:
  ldr r1, =0x04000120
  str r0, [r1]
  ldr r1, =0x04000128
  ldr r2, =0x1083
  strh r2, [r1]
1:
  ldrh r2, [r1]
  tst r2, #0x80
  bne 1b
  ldr r1, =0x04000120
  ldr r0, [r1]
  bx lr

@ wframe: wait for the start of the next vertical blank. Uses r1, r2.
wframe:
  ldr r1, =0x04000006
1:
  ldrh r2, [r1]
  cmp r2, #160
  beq 1b
2:
  ldrh r2, [r1]
  cmp r2, #160
  bne 2b
  bx lr

.ltorg
bdata:
  .word 0x50545254, 0x00000001, 0x00000002, 0x00000003, 0x00000004, TAG
