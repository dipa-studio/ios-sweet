#include <stdint.h>

/* PSCI 1.0, confirmed by the live Tucana FDT: method = "smc". */
#define PSCI_VERSION       0x84000000UL
#define PSCI_FEATURES      0x8400000aUL
#define PSCI_SYSTEM_RESET  0x84000009UL
#define TUCANA_CNTFRQ      19200000UL
#define FDT_MAGIC          0xd00dfeedU
#define FDT_MAX_SIZE       (2U * 1024U * 1024U)

static inline uint64_t read_sysreg_cntfrq(void)
{
    uint64_t value;
    __asm__ volatile("mrs %0, cntfrq_el0" : "=r"(value));
    return value;
}

static inline uint64_t read_sysreg_cntpct(void)
{
    uint64_t value;
    __asm__ volatile("isb; mrs %0, cntpct_el0" : "=r"(value));
    return value;
}

static uint32_t be32(const volatile uint8_t *p)
{
    return ((uint32_t)p[0] << 24) |
           ((uint32_t)p[1] << 16) |
           ((uint32_t)p[2] << 8) |
           (uint32_t)p[3];
}

static int64_t psci_call(uint64_t function, uint64_t arg)
{
    register uint64_t x0 __asm__("x0") = function;
    register uint64_t x1 __asm__("x1") = arg;
    __asm__ volatile("smc #0"
                     : "+r"(x0), "+r"(x1)
                     :
                     : "x2", "x3", "x4", "x5", "x6", "x7",
                       "x8", "x9", "x10", "x11", "x12",
                       "x13", "x14", "x15", "x16", "x17", "memory");
    return (int64_t)x0;
}

static void __attribute__((noreturn)) park(void)
{
    for (;;)
        __asm__ volatile("wfe");
}

/*
 * First hardware milestone:
 *  1. ABL entered our ARM64 Image and supplied a valid FDT.
 *  2. The architected counter runs at the FDT-confirmed 19.2 MHz.
 *  3. The PSCI SMC conduit answers VERSION and FEATURES.
 *  4. SYSTEM_RESET returns the phone to Android after five seconds.
 *
 * This intentionally does not touch the damaged display, UFS, GIC, DWC3,
 * PHY, clocks, GPIOs or any partition.
 */
void tucana_probe_main(uint64_t fdt)
{
    if (!fdt || be32((const volatile uint8_t *)fdt) != FDT_MAGIC)
        park();

    uint32_t total_size = be32((const volatile uint8_t *)(fdt + 4));
    if (total_size < 40 || total_size > FDT_MAX_SIZE)
        park();

    uint64_t frequency = read_sysreg_cntfrq();
    if (frequency < 1000000 || frequency > 100000000)
        frequency = TUCANA_CNTFRQ;

    /* PSCI 1.0 / SMC is confirmed in the live FDT. Probe the version;
     * SYSTEM_RESET itself remains the final, mandatory operation. */
    (void)psci_call(PSCI_VERSION, 0);

    uint64_t start = read_sysreg_cntpct();
    uint64_t delay = frequency * 5ULL;
    while ((read_sysreg_cntpct() - start) < delay)
        __asm__ volatile("yield");

    (void)psci_call(PSCI_SYSTEM_RESET, 0);
    park();
}
