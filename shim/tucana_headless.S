/*
 * Tucana headless XNU loader entry. ARM64 Linux Image header for Qualcomm ABL.
 * No framebuffer, UFS, GIC, USB or board MMIO access.
 */
	.section .text.head, "ax"
	.globl _head
_head:
	b	_start
	.long	0
	.quad	0
	.quad	_image_end
	.quad	0xa
	.quad	0
	.quad	0
	.quad	0
	.ascii	"ARM\x64"
	.long	0

	.text
	.globl _start
_start:
	msr	daifset, #0xf
	mov	x19, x0
	mrs	x1, CurrentEL
	cmp	x1, #0x8
	b.eq	_enter_from_el2
	cmp	x1, #0x4
	b.ne	_fault_reset

_enter_el1:
	msr	spsel, #1
	adr	x1, _stack_top
	mov	sp, x1
	adr	x1, vectors
	msr	vbar_el1, x1
	isb
	adr	x1, _bss_start
	adr	x2, _bss_end
1:
	cmp	x1, x2
	b.hs	2f
	str	xzr, [x1], #8
	b	1b
2:
	mov	x0, x19
	bl	tucana_shim_main
	b	_fault_reset

_enter_from_el2:
	adr	x1, _stack_top
	msr	sp_el1, x1
	mov	x1, #0x80000000
	msr	hcr_el2, x1
	mov	x1, #3
	msr	cnthctl_el2, x1
	msr	cntvoff_el2, xzr
	mov	x1, #0x3c5
	msr	spsr_el2, x1
	adr	x1, _enter_el1
	msr	elr_el2, x1
	isb
	eret

	.balign 0x800
	.globl vectors
vectors:
.rept 16
	b	_fault_reset
	.space 124
.endr

_fault_reset:
	bl	tucana_reset_now
3:
	wfe
	b	3b
