#include <stdint.h>

#define PSCI_SYSTEM_RESET 0x84000009UL
#define TUCANA_CNTFRQ 19200000UL
#define FDT_MAGIC 0xd00dfeedU
#define FDT_MAX_SIZE (2U * 1024U * 1024U)
#define TEST_POINTS 3
static const uint64_t test_addresses[TEST_POINTS] = {
    0x100100000ULL, /* 1 MiB into upper bank */
    0x180100000ULL, /* middle of upper bank */
    0x1fc900000ULL  /* below the ADT panic-log reservation */
};

static inline uint64_t cntfrq(void)
{
    uint64_t value;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(value));
    return value;
}

static inline uint64_t cntpct(void)
{
    uint64_t value;
    __asm__ volatile("isb; mrs %0, cntpct_el0" : "=r"(value));
    return value;
}

static uint32_t be32(const volatile uint8_t *p)
{
    return ((uint32_t)p[0] << 24) | ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) | (uint32_t)p[3];
}

static int64_t psci_reset(void)
{
    register uint64_t x0 __asm__("x0") = PSCI_SYSTEM_RESET;
    __asm__ volatile("smc #0" : "+r"(x0) : : "x1", "x2", "x3", "x4", "x5", "x6", "x7", "memory");
    return (int64_t)x0;
}

static void __attribute__((noreturn)) reset_after(uint64_t seconds)
{
    uint64_t hz = cntfrq();
    if (hz < 1000000 || hz > 100000000)
        hz = TUCANA_CNTFRQ;
    uint64_t start = cntpct();
    while ((cntpct() - start) < hz * seconds)
        __asm__ volatile("yield");
    (void)psci_reset();
    for (;;)
        __asm__ volatile("wfe");
}

/* Exception vector target: any synchronous abort during the memory probe
 * takes this path and resets rather than leaving the phone parked in limbo. */
void __attribute__((noreturn)) tucana_probe_fault(void)
{
    reset_after(1);
}

void tucana_probe_main(uint64_t fdt)
{
    if (!fdt || be32((const volatile uint8_t *)fdt) != FDT_MAGIC)
        reset_after(1);
    uint32_t total = be32((const volatile uint8_t *)(fdt + 4));
    if (total < 40 || total > FDT_MAX_SIZE)
        reset_after(1);

    uint64_t pattern[8] = {
        0x545543414e410001ULL, 0x71504d454d50524fULL,
        0x0123456789abcdefULL, 0xfedcba9876543210ULL,
        0xaaaaaaaa55555555ULL, 0x55555555aaaaaaaaULL,
        0x00000000ffffffffULL, 0xffffffff00000000ULL
    };
    int good = 1;
    for (unsigned region = 0; region < TEST_POINTS; region++) {
        volatile uint64_t *p = (volatile uint64_t *)test_addresses[region];
        uint64_t saved[8];
        for (unsigned i = 0; i < 8; i++)
            saved[i] = p[i];
        __asm__ volatile("dsb sy" ::: "memory");
        for (unsigned i = 0; i < 8; i++)
            p[i] = pattern[i] ^ ((uint64_t)region << 56);
        __asm__ volatile("dsb sy" ::: "memory");
        for (unsigned i = 0; i < 8; i++)
            if (p[i] != (pattern[i] ^ ((uint64_t)region << 56)))
                good = 0;
        for (unsigned i = 0; i < 8; i++)
            p[i] = saved[i];
        __asm__ volatile("dsb sy" ::: "memory");
        if (!good)
            break;
    }

    /* Success waits 10s; abort or readback failure waits 1s. Host-side ADB
     * return timing distinguishes accessible highmem from a trapped access. */
    reset_after(good ? 10 : 1);
}
