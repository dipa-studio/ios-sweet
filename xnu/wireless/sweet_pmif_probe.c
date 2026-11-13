/* One opt-in, unvalidated PMIF experiment; never a PMIC/radio service.
 * The strict mt6983_pmif_read attest/validate contract is unchanged.
 */
#if defined(ARM64_BOARD_CONFIG_SWEET)
#include <sys/param.h>
#include <sys/systm.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <pexpert/device_tree.h>
#include "sweet_spmi.h"
#include "mt6983_pmif_probe.h"

extern vm_offset_t ml_io_map_unmappable(vm_offset_t, vm_size_t, unsigned int);
extern void ml_io_unmap(vm_offset_t, vm_size_t);
extern void sweet_mark(uint32_t, uint64_t, uint64_t);
void SweetPMIFProbeStart(void);

#define PROBE_PAGE 0x4000u
#define PROBE_PMIF_PAGE 0x1c014000u
#define PROBE_MST_PAGE 0x1c800000u

/* ABI1, 470..479. Writes have separate intent and returned records. The
 * report is an observation ledger, including on failure; no field certifies
 * target permission, clock frequency or PMIC data validity. The ten config
 * words must match the observed 2607 baseline, not a claimed ready predicate.
 */
enum { PROBE_ENTRY = 470, PROBE_GATE, PROBE_MAPS, PROBE_CONFIG,
    PROBE_WRITE, PROBE_WROTE, PROBE_READ, PROBE_DATA, PROBE_REPORT,
    PROBE_CLEANUP };

struct probe_mapping { vm_offset_t pmif, mst; };
static struct mt6983_pmif_probe probe_session;

static uint32_t
probe_load(vm_offset_t address)
{
    uint32_t value = *(volatile uint32_t *)address;
    __asm__ volatile("dmb oshld" ::: "memory");
    return value;
}

static void
probe_store(vm_offset_t address, uint32_t value)
{
    __asm__ volatile("dmb oshst" ::: "memory");
    *(volatile uint32_t *)address = value;
    __asm__ volatile("dmb oshst" ::: "memory");
}

static bool
probe_board(void)
{
    DTEntry root;
    const char *list;
    unsigned int bytes;
    bool board = false, soc = false;
    if (SecureDTLookupEntry(NULL, "/", &root) != kSuccess ||
        SecureDTGetProperty(root, "compatible", (const void **)&list,
        &bytes) != kSuccess || bytes == 0 || bytes > 512)
        return false;
    while (bytes != 0) {
        size_t n = strnlen(list, bytes);
        if (n == bytes) return false;
        if (n == sizeof("xiaomi,matisse") - 1 &&
            memcmp(list, "xiaomi,matisse", n) == 0) board = true;
        if (n == sizeof("mediatek,mt6983") - 1 &&
            memcmp(list, "mediatek,mt6983", n) == 0) soc = true;
        list += n + 1;
        bytes -= (unsigned int)(n + 1);
    }
    return board && soc;
}

static bool
probe_clients_disabled(void)
{
    static const char * const required[] = {
        "sweetkeys", "sweettouch", "sweetbattery"
    };
    static const char * const optional[] = {
        "sweetpmicaudit", "sweettouchrails"
    };
    unsigned int i, value;
    for (i = 0; i < sizeof(required) / sizeof(required[0]); ++i) {
        value = 1;
        if (!PE_parse_boot_argn(required[i], &value, sizeof(value)) || value)
            return false;
    }
    for (i = 0; i < sizeof(optional) / sizeof(optional[0]); ++i) {
        value = 0;
        (void)PE_parse_boot_argn(optional[i], &value, sizeof(value));
        if (value) return false;
    }
    return true;
}

static bool
probe_baseline(const struct probe_mapping *maps)
{
    static const struct { uint32_t pa, value; } baseline[] = {
        { 0x1c015000, 0x1 }, { 0x1c015024, 0x1fbfff },
        { 0x1c015150, 0x1ebfff }, { 0x1c0153b8, 0x1 },
        { 0x1c0158a8, 0x8441 }, { 0x1c801004, 0x0 },
        { 0x1c801008, 0x0 }, { 0x1c801010, 0x1 },
        { 0x1c8010fc, 0x100018 }, { 0x1c0159b0, 0xfdffffff }
    };
    unsigned int i;
    bool matches = true;
    for (i = 0; i < sizeof(baseline) / sizeof(baseline[0]); ++i) {
        uint32_t pa = baseline[i].pa;
        vm_offset_t va = pa < PROBE_MST_PAGE ?
            maps->pmif + (pa - PROBE_PMIF_PAGE) :
            maps->mst + (pa - PROBE_MST_PAGE);
        uint32_t value = probe_load(va);
        sweet_mark(PROBE_CONFIG, pa, value);
        if (value != baseline[i].value) matches = false;
    }
    return matches;
}

static int
probe_now(void *opaque, uint64_t *value)
{
    uint64_t ns;
    (void)opaque;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    *value = ns / 1000;
    return 0;
}

static int
probe_read(void *opaque, uint64_t pa, uint32_t *value)
{
    const struct probe_mapping *maps = opaque;
    if (!maps->pmif || (pa != 0x1c0158a8 && pa != 0x1c015894))
        return -1;
    if (pa == 0x1c015894) sweet_mark(PROBE_READ, pa, 0);
    *value = probe_load(maps->pmif + (vm_offset_t)(pa - PROBE_PMIF_PAGE));
    if (pa == 0x1c015894) sweet_mark(PROBE_DATA, pa, *value);
    return 0;
}

static int
probe_write(void *opaque, uint64_t pa, uint32_t value)
{
    const struct probe_mapping *maps = opaque;
    if (!maps->pmif || !((pa == 0x1c015880 && value == 0xc90007f4u) ||
        (pa == 0x1c0158a4 && value == 1))) return -1;
    sweet_mark(PROBE_WRITE, pa, value);
    probe_store(maps->pmif + (vm_offset_t)(pa - PROBE_PMIF_PAGE), value);
    sweet_mark(PROBE_WROTE, pa, value);
    return 0;
}

static unsigned int
probe_sample_flags(const struct mt6983_pmif_probe_sample *sample)
{
    return (sample->attempted ? 1u : 0u) | (sample->returned ? 2u : 0u) |
        (sample->io_ok ? 4u : 0u) | (sample->timely ? 8u : 0u);
}

static void
probe_report(void)
{
    const struct mt6983_pmif_probe *s = &probe_session;
    uint32_t flags = probe_sample_flags(&s->initial) |
        (probe_sample_flags(&s->response) << 4) |
        (probe_sample_flags(&s->final) << 8) |
        (probe_sample_flags(&s->rdata) << 12) |
        ((s->acc_attempted ? 1u : 0u) << 16) |
        ((s->acc_returned ? 1u : 0u) << 17) |
        ((s->acc_io_ok ? 1u : 0u) << 18) |
        ((s->acc_timely ? 1u : 0u) << 19) |
        ((s->clear_attempted ? 1u : 0u) << 20) |
        ((s->clear_returned ? 1u : 0u) << 21) |
        ((s->clear_io_ok ? 1u : 0u) << 22) |
        ((s->clear_timely ? 1u : 0u) << 23) |
        ((s->attempted ? 1u : 0u) << 24) |
        ((s->time_valid ? 1u : 0u) << 25) |
        ((s->observed ? 1u : 0u) << 26);
    sweet_mark(PROBE_REPORT, 0, (uint32_t)s->result);
    sweet_mark(PROBE_REPORT, 1, flags);
    sweet_mark(PROBE_REPORT, 2, s->initial.value);
    sweet_mark(PROBE_REPORT, 3, s->response.value);
    sweet_mark(PROBE_REPORT, 4, s->final.value);
    sweet_mark(PROBE_REPORT, 5, ((uint64_t)s->wait_polls << 32) | s->final_polls);
    sweet_mark(PROBE_REPORT, 6, (uint32_t)s->callback_error);
    sweet_mark(PROBE_REPORT, 7, s->failed_address);
}

void
SweetPMIFProbeStart(void)
{
    struct probe_mapping maps = {0};
    struct mt6983_pmif_probe_io io = { &maps, probe_now, probe_read, probe_write };
    unsigned int mode = 0, conn = 0;
    unsigned int reason = 0, unmapped = 0;

    if (!PE_parse_boot_argn("sweetpmifprobe", &mode, sizeof(mode)) || !mode)
        return;
    sweet_mark(PROBE_ENTRY, 1, mode);
    if (mode != 1) { reason = 1; goto out; }
    if (!PE_parse_boot_argn("sweetconn", &conn, sizeof(conn)) || conn != 1 ||
        !probe_board()) { reason = 2; goto out; }
    if (!probe_clients_disabled()) { reason = 3; goto out; }
    /* Atomic, permanent boot reservation in the shared legacy SPMI entry.
     * An earlier/in-flight legacy init prevents this probe. After reservation
     * every future legacy init returns before mapping or touching any bus.
     * This serializes XNU callers, not other execution environments.
     */
    if (sweet_spmi_probe_reserve() != 0) { reason = 4; goto out; }
    maps.pmif = ml_io_map_unmappable(PROBE_PMIF_PAGE, PROBE_PAGE, 7);
    maps.mst = ml_io_map_unmappable(PROBE_MST_PAGE, PROBE_PAGE, 7);
    sweet_mark(PROBE_MAPS, (maps.pmif ? 1u : 0u) | (maps.mst ? 2u : 0u), 0);
    if (!maps.pmif || !maps.mst) { reason = 5; goto out; }
    if (!probe_baseline(&maps)) { reason = 6; goto out; }
    /* Always UNVALIDATED, including the normal OBSERVED return. */
    (void)mt6983_pmif_probe_once(&probe_session, &io);
    probe_report();
out:
    if (reason) sweet_mark(PROBE_GATE, reason, 0);
    if (maps.mst) { ml_io_unmap(maps.mst, PROBE_PAGE); unmapped |= 2; }
    if (maps.pmif) { ml_io_unmap(maps.pmif, PROBE_PAGE); unmapped |= 1; }
    sweet_mark(PROBE_CLEANUP, unmapped, 0);
}
#endif
