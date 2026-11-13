/* One opt-in, unvalidated fixed SID4 survey; never a PMIC/radio service.
 * The strict mt6983_pmif_read attest/validate contract is unchanged.
 */
#if defined(ARM64_BOARD_CONFIG_SWEET)
#include <sys/param.h>
#include <sys/systm.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <pexpert/device_tree.h>
#include "sweet_spmi.h"
#include "mt6983_pmif_survey.h"

extern vm_offset_t ml_io_map_unmappable(vm_offset_t, vm_size_t, unsigned int);
extern void ml_io_unmap(vm_offset_t, vm_size_t);
extern void sweet_mark(uint32_t, uint64_t, uint64_t);
void SweetPMIFSurveyStart(void);

#define SURVEY_PAGE 0x4000u
#define SURVEY_PMIF_PAGE 0x1c014000u
#define SURVEY_MST_PAGE 0x1c800000u

/* ABI1, 480..492. Writes have separate intent and returned records. The
 * report is an observation ledger, including on failure; no field certifies
 * target permission, clock frequency or PMIC data validity. The ten config
 * words must match the observed 2607 baseline, not a claimed ready predicate.
 */
enum { SURVEY_ENTRY = 480, SURVEY_GATE, SURVEY_MAPS, SURVEY_CONFIG,
    SURVEY_TARGET, SURVEY_WRITE, SURVEY_WROTE, SURVEY_READ, SURVEY_DATA,
    SURVEY_REPORT, SURVEY_SESSION, SURVEY_CLEANUP, SURVEY_META };
static const uint16_t survey_targets[6] = {
    0x1bcd, 0x1f2c, 0x1bd1, 0x1d07, 0x1b3f, 0x1d0b
};

struct survey_mapping { vm_offset_t pmif, mst; unsigned int index; };
static struct mt6983_pmif_survey survey_session;

static uint32_t
survey_load(vm_offset_t address)
{
    uint32_t value = *(volatile uint32_t *)address;
    __asm__ volatile("dmb oshld" ::: "memory");
    return value;
}

static void
survey_store(vm_offset_t address, uint32_t value)
{
    __asm__ volatile("dmb oshst" ::: "memory");
    *(volatile uint32_t *)address = value;
    __asm__ volatile("dmb oshst" ::: "memory");
}

static bool
survey_board(void)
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
survey_clients_disabled(void)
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
survey_baseline(const struct survey_mapping *maps)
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
        vm_offset_t va = pa < SURVEY_MST_PAGE ?
            maps->pmif + (pa - SURVEY_PMIF_PAGE) :
            maps->mst + (pa - SURVEY_MST_PAGE);
        uint32_t value = survey_load(va);
        sweet_mark(SURVEY_CONFIG, pa, value);
        if (value != baseline[i].value) matches = false;
    }
    return matches;
}

static int
survey_now(void *opaque, uint64_t *value)
{
    uint64_t ns;
    (void)opaque;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns);
    *value = ns / 1000;
    return 0;
}

static int
survey_read(void *opaque, uint64_t pa, uint32_t *value)
{
    const struct survey_mapping *maps = opaque;
    if (!maps->pmif || (pa != 0x1c0158a8 && pa != 0x1c015894))
        return -1;
    if (pa == 0x1c015894) sweet_mark(SURVEY_READ, pa, 0);
    *value = survey_load(maps->pmif + (vm_offset_t)(pa - SURVEY_PMIF_PAGE));
    if (pa == 0x1c015894) sweet_mark(SURVEY_DATA, pa, *value);
    return 0;
}

static int
survey_write(void *opaque, uint64_t pa, uint32_t value)
{
    const struct survey_mapping *maps = opaque;
    if (!maps->pmif || !((pa == 0x1c015880 && maps->index < 6 && value == (0xc4000000u | survey_targets[maps->index])) ||
        (pa == 0x1c0158a4 && value == 1))) return -1;
    sweet_mark(SURVEY_WRITE, pa, value);
    survey_store(maps->pmif + (vm_offset_t)(pa - SURVEY_PMIF_PAGE), value);
    sweet_mark(SURVEY_WROTE, pa, value);
    return 0;
}

static unsigned int
survey_sample_flags(const struct mt6983_pmif_probe_sample *sample)
{
    return (sample->attempted ? 1u : 0u) | (sample->returned ? 2u : 0u) |
        (sample->io_ok ? 4u : 0u) | (sample->timely ? 8u : 0u);
}

static void
survey_event(void *opaque, unsigned int index, int end,
    const struct mt6983_pmif_probe *s)
{
    struct survey_mapping *maps = opaque;
    if (!end) {
        maps->index = index;
        sweet_mark(SURVEY_TARGET, index, survey_targets[index]);
        return;
    }
    uint32_t flags = survey_sample_flags(&s->initial) |
        (survey_sample_flags(&s->response) << 4) |
        (survey_sample_flags(&s->final) << 8) |
        (survey_sample_flags(&s->rdata) << 12) |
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
    sweet_mark(SURVEY_REPORT, (index << 8) | 0, (uint32_t)s->result);
    sweet_mark(SURVEY_REPORT, (index << 8) | 1, flags);
    sweet_mark(SURVEY_REPORT, (index << 8) | 2, s->initial.value);
    sweet_mark(SURVEY_REPORT, (index << 8) | 3, s->response.value);
    sweet_mark(SURVEY_REPORT, (index << 8) | 4, s->final.value);
    sweet_mark(SURVEY_REPORT, (index << 8) | 5, ((uint64_t)s->wait_polls << 32) | s->final_polls);
    sweet_mark(SURVEY_REPORT, (index << 8) | 6, (uint32_t)s->callback_error);
    sweet_mark(SURVEY_REPORT, (index << 8) | 7, s->failed_address);
}

void
SweetPMIFSurveyStart(void)
{
    struct survey_mapping maps = {0};
    struct mt6983_pmif_survey_io io = { &maps, survey_now, survey_read, survey_write, survey_event };
    unsigned int mode = 0, conn = 0;
    unsigned int reason = 0, unmapped = 0;

    if (!PE_parse_boot_argn("sweetpmifsurvey", &mode, sizeof(mode)) || !mode)
        return;
    sweet_mark(SURVEY_ENTRY, 1, mode);
    if (mode != 1) { reason = 1; goto out; }
    if (!PE_parse_boot_argn("sweetconn", &conn, sizeof(conn)) || conn != 1 ||
        !survey_board()) { reason = 2; goto out; }
    if (!survey_clients_disabled()) { reason = 3; goto out; }
    /* Older experiments must be off: they would compete for the lane and
     * exhaust the single 4 KiB diagnostic block. No second claim/release. */
    unsigned int probe = 0, diag = 0;
    (void)PE_parse_boot_argn("sweetpmifprobe", &probe, sizeof(probe));
    (void)PE_parse_boot_argn("sweetpmifdiag", &diag, sizeof(diag));
    if (probe || diag) { reason = 7; goto out; }
    /* Atomic, permanent boot reservation in the shared legacy SPMI entry.
     * An earlier/in-flight legacy init prevents this probe. After reservation
     * every future legacy init returns before mapping or touching any bus.
     * This serializes XNU callers, not other execution environments.
     */
    if (sweet_spmi_probe_reserve() != 0) { reason = 4; goto out; }
    maps.pmif = ml_io_map_unmappable(SURVEY_PMIF_PAGE, SURVEY_PAGE, 7);
    maps.mst = ml_io_map_unmappable(SURVEY_MST_PAGE, SURVEY_PAGE, 7);
    sweet_mark(SURVEY_MAPS, (maps.pmif ? 1u : 0u) | (maps.mst ? 2u : 0u), 0);
    if (!maps.pmif || !maps.mst) { reason = 5; goto out; }
    if (!survey_baseline(&maps)) { reason = 6; goto out; }
    /* Always UNVALIDATED, including the normal OBSERVED return. */
    (void)mt6983_pmif_survey_once(&survey_session, &io);
    sweet_mark(SURVEY_SESSION, ((uint64_t)survey_session.completed_count << 32) |
        (uint32_t)survey_session.result, survey_session.attempted_count);
    sweet_mark(SURVEY_META, 0, ((uint64_t)(uint32_t)survey_session.failed_index << 32) |
        survey_session.stage);
    sweet_mark(SURVEY_META, 1, (uint32_t)survey_session.callback_error);
    sweet_mark(SURVEY_META, 2, survey_session.failed_address);
out:
    if (reason) sweet_mark(SURVEY_GATE, reason, 0);
    if (maps.mst) { ml_io_unmap(maps.mst, SURVEY_PAGE); unmapped |= 2; }
    if (maps.pmif) { ml_io_unmap(maps.pmif, SURVEY_PAGE); unmapped |= 1; }
    sweet_mark(SURVEY_CLEANUP, unmapped, 0);
}
#endif
