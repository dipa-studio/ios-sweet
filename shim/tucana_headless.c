#include <stdint.h>
#include <stddef.h>
#include "fdt.h"
#include "adt.h"

#define PAGE_16K 0x4000ULL
#define BOOT_LINE_LENGTH 608U
#define FDT_MAGIC 0xd00dfeedU
#define MAX_TREE_SIZE (2U * 1024U * 1024U)
#define MAX_SEGMENTS 64U
#define MAX_PAYLOAD_SIZE (512ULL * 1024ULL * 1024ULL)
#define PSCI_SYSTEM_RESET 0x84000009ULL
#define FALLBACK_CNTFRQ 19200000ULL
#define TUCANA_DRAM_BASE 0x100000000ULL
#define TUCANA_DRAM_SIZE 0xfcb00000ULL

struct payload_seg {
    uint64_t vmaddr, vmsize, file_off, file_size;
};

struct payload {
    char magic[8];
    uint32_t version, nsegs;
    uint64_t virt_base, entry_va, adt_off, adt_size, kernel_end;
    uint64_t phys_base, mem_size;
    char cmdline[BOOT_LINE_LENGTH];
    struct payload_seg segs[];
};

struct boot_video {
    uint64_t v_baseAddr, v_display, v_rowBytes, v_width, v_height, v_depth;
};

struct boot_args {
    uint16_t Revision, Version;
    uint64_t virtBase, physBase, memSize, topOfKernelData;
    struct boot_video Video;
    uint32_t machineType;
    uint64_t deviceTreeP;
    uint32_t deviceTreeLength;
    char CommandLine[BOOT_LINE_LENGTH];
    uint64_t bootFlags, memSizeActual;
};

_Static_assert(__builtin_offsetof(struct payload, segs) == 0x2a8, "payload header layout");
_Static_assert(__builtin_offsetof(struct boot_args, Video) == 40, "boot_args layout");
_Static_assert(__builtin_offsetof(struct boot_args, CommandLine) == 108, "boot_args layout");
_Static_assert(sizeof(struct boot_args) == 736, "boot_args layout");

static inline uint64_t read_cntfrq(void)
{
    uint64_t value;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(value));
    return value;
}

static inline uint64_t read_cntpct(void)
{
    uint64_t value;
    __asm__ volatile("isb; mrs %0, cntpct_el0" : "=r"(value));
    return value;
}

static inline void copy64(uintptr_t dst, uintptr_t src, uint64_t n)
{
    volatile uint64_t *d = (volatile uint64_t *)dst;
    volatile const uint64_t *s = (volatile const uint64_t *)src;
    for (uint64_t i = 0; i < (n + 7) / 8; i++)
        d[i] = s[i];
}

static inline void zero64(uintptr_t dst, uint64_t n)
{
    volatile uint64_t *d = (volatile uint64_t *)dst;
    for (uint64_t i = 0; i < n / 8; i++)
        d[i] = 0;
}

static int magic_ok(const char *m)
{
    static const char want[8] = {'S','W','E','E','T','X','N','U'};
    for (unsigned i = 0; i < 8; i++)
        if (m[i] != want[i])
            return 0;
    return 1;
}

static int add_overflow_u64(uint64_t a, uint64_t b, uint64_t *out)
{
    *out = a + b;
    return *out < a;
}

static int valid_fdt(uintptr_t fdt)
{
    if (!fdt || __builtin_bswap32(*(volatile uint32_t *)fdt) != FDT_MAGIC)
        return 0;
    uint32_t total = __builtin_bswap32(*(volatile uint32_t *)(fdt + 4));
    return total >= 40 && total <= MAX_TREE_SIZE;
}

static void __attribute__((noreturn)) reset_after(uint64_t seconds)
{
    uint64_t hz = read_cntfrq();
    if (hz < 1000000 || hz > 100000000)
        hz = FALLBACK_CNTFRQ;
    uint64_t start = read_cntpct();
    uint64_t ticks = hz * seconds;
    while ((read_cntpct() - start) < ticks)
        __asm__ volatile("yield");
    register uint64_t x0 __asm__("x0") = PSCI_SYSTEM_RESET;
    __asm__ volatile("smc #0" : "+r"(x0) : :
                     "x1", "x2", "x3", "x4", "x5", "x6", "x7", "memory");
    for (;;)
        __asm__ volatile("wfe");
}

void __attribute__((noreturn)) tucana_reset_now(void)
{
    reset_after(1);
}

static int load_payload(uintptr_t fdt)
{
    uint64_t rd_start = 0, rd_end = 0;
    if (!fdt_chosen_u64(fdt, "linux,initrd-start", &rd_start) ||
        !fdt_chosen_u64(fdt, "linux,initrd-end", &rd_end) ||
        rd_end <= rd_start || (rd_start & 7))
        return 0;

    uint64_t rd_size = rd_end - rd_start;
    if (rd_size > MAX_PAYLOAD_SIZE || rd_size < sizeof(struct payload))
        return 0;

    const struct payload *p = (const struct payload *)rd_start;
    if (!magic_ok(p->magic) || p->version != 1 ||
        !p->nsegs || p->nsegs > MAX_SEGMENTS ||
        (p->adt_off & 7) || !p->adt_size ||
        p->adt_size > MAX_TREE_SIZE)
        return 0;

    uint64_t table_end = sizeof(struct payload) +
                         (uint64_t)p->nsegs * sizeof(struct payload_seg);
    uint64_t adt_end = 0;
    if (table_end > p->adt_off ||
        add_overflow_u64(p->adt_off, p->adt_size, &adt_end) ||
        adt_end > rd_size || rd_size - adt_end < 7)
        return 0;

    uintptr_t payload_adt = (uintptr_t)(rd_start + p->adt_off);
    uint64_t adt_base = 0, adt_mem_size = 0;
    if (!adt_validate((const void *)payload_adt, (size_t)p->adt_size) ||
        !adt_root_compatible_has((const void *)payload_adt, (size_t)p->adt_size,
                                 "qcom,tucana") ||
        !adt_root_compatible_has((const void *)payload_adt, (size_t)p->adt_size,
                                 "qcom,sm7150") ||
        !adt_chosen_u64((const void *)payload_adt, (size_t)p->adt_size,
                        "dram-base", &adt_base) ||
        !adt_chosen_u64((const void *)payload_adt, (size_t)p->adt_size,
                        "dram-size", &adt_mem_size) ||
        adt_base != p->phys_base || adt_mem_size != p->mem_size)
        return 0;

    uint64_t ram_end = 0;
    if (p->phys_base != TUCANA_DRAM_BASE ||
        p->mem_size != TUCANA_DRAM_SIZE ||
        add_overflow_u64(p->phys_base, p->mem_size, &ram_end) ||
        p->kernel_end < p->virt_base ||
        p->kernel_end - p->virt_base > p->mem_size ||
        (p->kernel_end & (PAGE_16K - 1)))
        return 0;

    uint64_t kernel_end_offset = p->kernel_end - p->virt_base;
    uint64_t adt_pa64 = 0, adt_end_pa = 0;
    if (add_overflow_u64(p->phys_base, kernel_end_offset, &adt_pa64) ||
        add_overflow_u64(adt_pa64, p->adt_size, &adt_end_pa) ||
        adt_end_pa > ram_end)
        return 0;

    uint64_t ba_round = 0, ba_pa64 = 0, top64 = 0;
    if (add_overflow_u64(adt_end_pa, PAGE_16K - 1, &ba_round))
        return 0;
    ba_pa64 = ba_round & ~(PAGE_16K - 1);
    if (add_overflow_u64(ba_pa64, PAGE_16K, &top64) || top64 > ram_end)
        return 0;

    int entry_found = 0;
    uint64_t entry_offset = p->entry_va >= p->virt_base ?
                            p->entry_va - p->virt_base : UINT64_MAX;

    /* Validate every file range and physical destination before any RAM writes. */
    for (uint32_t i = 0; i < p->nsegs; i++) {
        const struct payload_seg *s = &p->segs[i];
        uint64_t offset = 0, end = 0, file_end = 0;
        if (!s->vmsize || s->vmaddr < p->virt_base ||
            add_overflow_u64(s->vmaddr - p->virt_base, s->vmsize, &end) ||
            end > kernel_end_offset ||
            add_overflow_u64(s->file_off, s->file_size, &file_end) ||
            s->file_off < table_end || file_end > p->adt_off ||
            p->adt_off - file_end < 7 || s->file_size > s->vmsize)
            return 0;

        offset = s->vmaddr - p->virt_base;
        if (entry_offset >= offset && entry_offset - offset < s->file_size)
            entry_found = 1;

        uint64_t dst = 0, dst_end = 0;
        if (add_overflow_u64(p->phys_base, offset, &dst) ||
            add_overflow_u64(dst, s->vmsize, &dst_end) ||
            dst < p->phys_base || dst_end > ram_end)
            return 0;
    }

    if (entry_offset >= kernel_end_offset || !entry_found)
        return 0;

    /* All validation is complete. Copy flat Mach-O segments and zero their BSS. */
    for (uint32_t i = 0; i < p->nsegs; i++) {
        const struct payload_seg *s = &p->segs[i];
        uintptr_t dst = (uintptr_t)(p->phys_base + (s->vmaddr - p->virt_base));
        copy64(dst, (uintptr_t)(rd_start + s->file_off), s->file_size);
        uint64_t copied = (s->file_size + 7) & ~7ULL;
        if (s->vmsize > copied)
            zero64(dst + copied, s->vmsize - copied);
    }

    uintptr_t adt_pa = (uintptr_t)adt_pa64;
    uintptr_t ba_pa = (uintptr_t)ba_pa64;
    uintptr_t top = (uintptr_t)top64;
    copy64(adt_pa, payload_adt, p->adt_size);
    zero64(ba_pa, PAGE_16K);

    volatile struct boot_args *ba = (volatile struct boot_args *)ba_pa;
    ba->Revision = 2;
    ba->Version = 2;
    ba->virtBase = p->virt_base;
    ba->physBase = p->phys_base;
    ba->memSize = p->mem_size;
    ba->topOfKernelData = top;
    /* Video remains all-zero: the damaged AMOLED is never touched. */
    ba->machineType = 0;
    ba->deviceTreeP = p->kernel_end; /* ADT VA after the kernel image */
    ba->deviceTreeLength = (uint32_t)p->adt_size;
    for (unsigned i = 0; i < BOOT_LINE_LENGTH; i++)
        ba->CommandLine[i] = p->cmdline[i];
    ba->memSizeActual = p->mem_size;

    uintptr_t entry_pa = (uintptr_t)(p->phys_base + entry_offset);
    __asm__ volatile("dsb sy; ic iallu; dsb sy; isb" ::: "memory");
    ((void (*)(uint64_t))entry_pa)(ba_pa);
    return 0;
}

void __attribute__((noreturn)) tucana_shim_main(uint64_t fdt)
{
    if (!valid_fdt((uintptr_t)fdt))
        reset_after(3);
    if (!load_payload((uintptr_t)fdt))
        reset_after(5);
    reset_after(2);
}
