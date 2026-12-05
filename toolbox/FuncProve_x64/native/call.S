/* void replay_call(struct callregs *r)
 * struct callregs { u64 fn, rdi, rsi, rdx, rcx, r8, r9; u64 xmm[8]; u64 out_rax, out_rdx, out_xmm0, out_xmm1; }
 * Offsets: fn 0, rdi 8, rsi 16, rdx 24, rcx 32, r8 40, r9 48, xmm 56..119, out_rax 120, out_rdx 128,
 *          out_xmm0 136, out_xmm1 144.
 * Calls r->fn with the SysV argument registers loaded; rsp is 16-byte aligned at the call.
 * rbp is set to a recognisable garbage value, all other caller registers zeroed (al = 8: upper bound
 * of vector registers used, for variadic callees).
 */
    .text
    .globl replay_call
    .type replay_call, @function
replay_call:
    push %rbp
    push %rbx
    push %r12
    push %r13
    push %r14
    push %r15
    mov %rsp, %r15          /* saved rsp */
    mov %rdi, %r14          /* struct pointer */
    and $-16, %rsp
    sub $256, %rsp          /* scratch for the callee's red zone / args area, keeps alignment */
    movq 56(%r14), %xmm0
    movq 64(%r14), %xmm1
    movq 72(%r14), %xmm2
    movq 80(%r14), %xmm3
    movq 88(%r14), %xmm4
    movq 96(%r14), %xmm5
    movq 104(%r14), %xmm6
    movq 112(%r14), %xmm7
    mov 8(%r14), %rdi
    mov 16(%r14), %rsi
    mov 24(%r14), %rdx
    mov 32(%r14), %rcx
    mov 40(%r14), %r8
    mov 48(%r14), %r9
    mov 0(%r14), %r11
    xor %ebx, %ebx
    xor %r12d, %r12d
    xor %r13d, %r13d
    mov $0x5a5a5a5a5a5a5a5a, %rbp
    mov $8, %eax
    call *%r11
    mov %rax, 120(%r14)
    mov %rdx, 128(%r14)
    movq %xmm0, 136(%r14)
    movq %xmm1, 144(%r14)
    mov %r15, %rsp
    pop %r15
    pop %r14
    pop %r13
    pop %r12
    pop %rbx
    pop %rbp
    ret
    .size replay_call, .-replay_call
    .section .note.GNU-stack,"",@progbits
