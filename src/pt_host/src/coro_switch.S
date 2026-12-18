/* pth_ctx_switch(void **save_sp, void *load_sp): save the callee-saved state on the current stack, store
 * the stack pointer in *save_sp, switch to load_sp and restore the state saved there.
 * pth_ctx_boot: first entry of a new coroutine (callee-saved registers prepared by coro.c). */
#if defined(__x86_64__)
  .text
  .globl pth_ctx_switch
  .hidden pth_ctx_switch
  .type pth_ctx_switch,@function
pth_ctx_switch:
  pushq %rbp
  pushq %rbx
  pushq %r12
  pushq %r13
  pushq %r14
  pushq %r15
  subq $8, %rsp
  stmxcsr (%rsp)
  fnstcw 4(%rsp)
  movq %rsp, (%rdi)
  movq %rsi, %rsp
  ldmxcsr (%rsp)
  fldcw 4(%rsp)
  addq $8, %rsp
  popq %r15
  popq %r14
  popq %r13
  popq %r12
  popq %rbx
  popq %rbp
  ret
  .size pth_ctx_switch,.-pth_ctx_switch

  .globl pth_ctx_boot
  .hidden pth_ctx_boot
  .type pth_ctx_boot,@function
pth_ctx_boot:
  movq %r12, %rdi
  call *%r13
  ud2
  .size pth_ctx_boot,.-pth_ctx_boot
#elif defined(__aarch64__)
  .text
  .globl pth_ctx_switch
  .hidden pth_ctx_switch
  .type pth_ctx_switch,%function
pth_ctx_switch:
  sub sp, sp, #176
  stp x19, x20, [sp, #0]
  stp x21, x22, [sp, #16]
  stp x23, x24, [sp, #32]
  stp x25, x26, [sp, #48]
  stp x27, x28, [sp, #64]
  stp x29, x30, [sp, #80]
  stp d8, d9, [sp, #96]
  stp d10, d11, [sp, #112]
  stp d12, d13, [sp, #128]
  stp d14, d15, [sp, #144]
  mov x2, sp
  str x2, [x0]
  mov sp, x1
  ldp x19, x20, [sp, #0]
  ldp x21, x22, [sp, #16]
  ldp x23, x24, [sp, #32]
  ldp x25, x26, [sp, #48]
  ldp x27, x28, [sp, #64]
  ldp x29, x30, [sp, #80]
  ldp d8, d9, [sp, #96]
  ldp d10, d11, [sp, #112]
  ldp d12, d13, [sp, #128]
  ldp d14, d15, [sp, #144]
  add sp, sp, #176
  ret
  .size pth_ctx_switch,.-pth_ctx_switch

  .globl pth_ctx_boot
  .hidden pth_ctx_boot
  .type pth_ctx_boot,%function
pth_ctx_boot:
  mov x0, x19
  blr x20
  brk #0
  .size pth_ctx_boot,.-pth_ctx_boot
#else
#error "pt_host coroutines: add a context switch for this architecture"
#endif
#if defined(__linux__) && defined(__ELF__)
  .section .note.GNU-stack,"",%progbits
#endif
