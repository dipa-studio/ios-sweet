/*
 * Tiny ARM64 Mach-O payload used only to validate the Tucana loader handoff.
 * It checks boot_args, zero Video fields, the ADT pointer and qcom,tucana,
 * then returns to Android via PSCI. It is NOT an XNU kernel.
 */
.text
.globl _entry
_entry:
    msr daifset, #0xf
    cbz x0, fail

    ldrh w1, [x0, #0]
    cmp w1, #2
    b.ne fail
    ldrh w1, [x0, #2]
    cmp w1, #2
    b.ne fail

    ldr x1, [x0, #16]
    ldr x2, =0x100000000
    cmp x1, x2
    b.ne fail
    ldr x1, [x0, #24]
    ldr x2, =0xfcb00000
    cmp x1, x2
    b.ne fail

    /* Video must be entirely zero on this headless target. */
    ldr x1, [x0, #40]
    cbnz x1, fail
    ldr x1, [x0, #48]
    cbnz x1, fail
    ldr x1, [x0, #56]
    cbnz x1, fail
    ldr x1, [x0, #64]
    cbnz x1, fail
    ldr x1, [x0, #72]
    cbnz x1, fail
    ldr x1, [x0, #80]
    cbnz x1, fail

    /* Translate the ADT VA through boot_args physBase/virtBase. */
    ldr x1, [x0, #96]
    ldr w4, [x0, #104]
    cmp w4, #40
    b.lo fail
    ldr x2, [x0, #8]
    ldr x3, [x0, #16]
    cmp x1, x2
    b.lo fail
    sub x1, x1, x2
    add x1, x1, x3
    ldr w5, [x1]
    movz w6, #0x0dd0
    movk w6, #0xedfe, lsl #16
    cmp w5, w6
    b.ne fail

    /* The ADT must contain the Tucana hardware identity. */
    adr x10, tucana_string
    mov x11, #12
    mov x12, x1
    add x13, x1, x4
search:
    cmp x12, x13
    b.hs fail
    mov x14, x12
    mov x15, x10
    mov x16, x11
compare:
    ldrb w17, [x14], #1
    ldrb w18, [x15], #1
    cmp w17, w18
    b.ne next_byte
    subs x16, x16, #1
    b.ne compare
    b success
next_byte:
    add x12, x12, #1
    b search

success:
    mov x6, #8
    b reset_delay
fail:
    mov x6, #1
reset_delay:
    mrs x5, cntfrq_el0
    ldr x19, =1000000
    cmp x5, x19
    b.lo fallback_frequency
    ldr x19, =100000000
    cmp x5, x19
    b.ls have_frequency
fallback_frequency:
    ldr x5, =19200000
have_frequency:
    mul x5, x5, x6
    mrs x7, cntpct_el0
    add x8, x7, x5
wait:
    isb
    mrs x9, cntpct_el0
    cmp x9, x8
    b.lo wait
    movz x0, #0x0009
    movk x0, #0x8400, lsl #16
    smc #0
park:
    wfe
    b park

.section .rodata
.balign 4
tucana_string:
    .asciz "qcom,tucana"
