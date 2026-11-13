/* Opt-in fixed MT6983 common-domain bring-up. No firmware or root writes. */
#if defined(ARM64_BOARD_CONFIG_SWEET)
#include <sys/param.h>
#include <sys/systm.h>
#include <kern/clock.h>
#include <pexpert/pexpert.h>
#include <pexpert/device_tree.h>
#include "sweet_spmi.h"
#include "mt6983_conninfra_bringup.h"
extern vm_offset_t ml_io_map_unmappable(vm_offset_t, vm_size_t, unsigned int);
extern void ml_io_unmap(vm_offset_t, vm_size_t);
extern void sweet_mark(uint32_t, uint64_t, uint64_t);
void SweetConninfraBringupStart(void);
/* 493 entry;494 gate;495 maps;496 config;497 result;498 counters;499 cleanup.
 * 500..503 core events, 504 final PMIF STA+error/address, 505 clock words.
 */
static struct mt6983_bringup bringup_session;
static const uint32_t pages[] = {0x1c014000,0x1c800000,0x1c000000,
    0x10000000,0x10004000,0x11c30000,0x1c010000,0x18020000,0x18010000};
struct bringup_maps { vm_offset_t va[9]; };
static uint32_t bringup_load(vm_offset_t address)
{
    uint32_t value = *(volatile uint32_t *)address;
    __asm__ volatile("dmb oshld" ::: "memory");
    return value;
}
static void bringup_store(vm_offset_t address, uint32_t value)
{
    __asm__ volatile("dmb oshst" ::: "memory");
    *(volatile uint32_t *)address = value;
    __asm__ volatile("dmb oshst" ::: "memory");
}
static bool
bringup_board(void)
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
bringup_clients_disabled(void)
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


static vm_offset_t bringup_va(struct bringup_maps *m, uint64_t pa)
{
    unsigned int i;
    for (i = 0; i < 9; ++i) {
        if (pa < pages[i] || pa - pages[i] >= 0x4000) continue;
        if (!m->va[i]) {
            /* CONN pages are not mapped until the core reaches detector/IP. */
            if (i < 7 || bringup_session.step < 11) return 0;
            m->va[i] = ml_io_map_unmappable(pages[i], 0x4000, 7);
        }
        return m->va[i] ? m->va[i] + (vm_offset_t)(pa - pages[i]) : 0;
    }
    return 0;
}
static int bringup_read(void *opaque, uint64_t pa, uint32_t *value)
{
    static const uint32_t allowed[] = {0x1c0158a8,0x1c015894,0x1c001e04,
        0x1c001f34,0x1c001f38,0x100054a0,0x100054b0,0x11c30000,
        0x10001c9c,0x10001c5c,0x10001c4c,0x18023000,0x18011000};
    unsigned int i;
    vm_offset_t va;
    for (i = 0; i < sizeof(allowed)/sizeof(allowed[0]); ++i) if (pa == allowed[i]) break;
    if (i == sizeof(allowed)/sizeof(allowed[0])) return -1;
    if (pa == 0x18023000 && bringup_session.step != 11) return -1;
    if (pa == 0x18011000 && (!bringup_session.clocks_observed || bringup_session.step != 12)) return -1;
    va = bringup_va(opaque, pa);
    if (!va) return -1;
    *value = bringup_load(va); return 0;
}
static int bringup_write(void *opaque, uint64_t pa, uint32_t value)
{
    vm_offset_t va;
    int allowed = 0;
    if (pa == 0x1c015880) {
        static const uint32_t commands[] = {0xc400000b,0xc4001bcd,0xc4001f2c,
            0xc4001bd1,0xc4001d07,0xc4001b3f,0xc4001d0b,
            0xe4001f2c,0xe4001bcd,0xe4001d07};
        unsigned int i;
        for (i = 0; i < sizeof(commands)/sizeof(commands[0]); ++i)
            if (value == commands[i]) allowed = 1;
    } else if (pa == 0x1c015884) allowed = value == 11 || value == 1;
    else if (pa == 0x1c0158a4) allowed = value == 1;
    else if (pa == 0x10001c48) allowed = value == 0x100;
    else if (pa == 0x10001c98) allowed = value == 1 || value == 2;
    else if (pa == 0x10001c58) allowed = value == 0x1000;
    else if (pa == 0x10000158) allowed = value == 15;
    else if (pa == 0x10000154) allowed = value == 1;
    else if (pa == 0x1000000c) allowed = value == 0x40000;
    else if (pa == 0x11c30038) allowed = value == 12;
    else if (pa == 0x1c001e04) allowed = bringup_session.step == 6 || bringup_session.step == 7;
    else if (pa == 0x100054a0 || pa == 0x100054b0 || pa == 0x11c30000) allowed = bringup_session.step == 5;
    else if (pa == 0x18023000) allowed = bringup_session.step == 11 && (value & 1);
    if (!allowed) return -1;
    va = bringup_va(opaque, pa); if (!va) return -1;
    bringup_store(va, value); return 0;
}
static int bringup_now(void *opaque, uint64_t *value)
{
    uint64_t ns; (void)opaque;
    absolutetime_to_nanoseconds(mach_absolute_time(), &ns); *value = ns / 1000;
    return 0;
}
static void bringup_delay(void *opaque, uint32_t us) { (void)opaque; delay(us); }
static void bringup_event(void *opaque, uint32_t code, uint64_t a, uint64_t b)
{ (void)opaque; sweet_mark(code, a, b); }
void SweetConninfraBringupStart(void)
{
    static const struct {uint32_t pa, value;} baseline[] = {
        {0x1c015000,1},{0x1c015024,0x1fbfff},{0x1c015150,0x1ebfff},
        {0x1c0153b8,1},{0x1c0158a8,0x8441},{0x1c801004,0},
        {0x1c801008,0},{0x1c801010,1},{0x1c8010fc,0x100018},{0x1c0159b0,0xfdffffff}
    };
    static const uint32_t clocks[] = {0x100000a0,0x10000120,0x1c013008,0x1c013014};
    static const char *const conflicting[] = {"sweetpmifprobe","sweetpmifdiag","sweetpmifsurvey"};
    struct bringup_maps maps = {{0}};
    struct mt6983_bringup_io io = {&maps,bringup_read,bringup_write,bringup_now,bringup_delay,bringup_event};
    unsigned int mode = 0, conn = 0, i, bits = 0, unmapped = 0, reason = 0;
    if (!PE_parse_boot_argn("sweetconnboot", &mode, sizeof(mode)) || !mode) return;
    sweet_mark(493, 1, mode);
    if (mode != 1) {reason = 1; goto out;}
    if (!PE_parse_boot_argn("sweetconn", &conn, sizeof(conn)) || conn != 1 || !bringup_board()) {reason = 2; goto out;}
    if (!bringup_clients_disabled()) {reason = 3; goto out;}
    for (i = 0; i < 3; ++i) {
        unsigned int value = 0;
        (void)PE_parse_boot_argn(conflicting[i], &value, sizeof(value));
        if (value) {reason = 7; goto out;}
    }
    if (sweet_spmi_probe_reserve()) {reason = 4; goto out;}
    for (i = 0; i < 7; ++i) {
        maps.va[i] = ml_io_map_unmappable(pages[i], 0x4000, 7);
        if (maps.va[i]) bits |= 1u << i;
    }
    sweet_mark(495, bits, 0);
    if (bits != 127) {reason = 5; goto out;}
    for (i = 0; i < 10; ++i) {
        uint32_t value = bringup_load(bringup_va(&maps, baseline[i].pa));
        sweet_mark(496, baseline[i].pa, value);
        if (value != baseline[i].value) reason = 6;
    }
    if (reason) goto out;
    for (i = 0; i < 4; ++i) sweet_mark(505, clocks[i], bringup_load(bringup_va(&maps, clocks[i])));
    (void)mt6983_conninfra_bringup_once(&bringup_session, &io);
    sweet_mark(497, (uint32_t)bringup_session.result, bringup_session.step);
    sweet_mark(498, ((uint64_t)bringup_session.reads << 32) | bringup_session.writes,
        ((uint64_t)bringup_session.target_writes << 32) | bringup_session.ip_version);
    sweet_mark(504, ((uint64_t)bringup_session.last_status << 32) | (uint32_t)bringup_session.callback_error,
        bringup_session.failed_address);
out:
    if (reason) sweet_mark(494, reason, 0);
    for (i = 9; i > 0; --i) if (maps.va[i-1]) {
        ml_io_unmap(maps.va[i-1], 0x4000); unmapped |= 1u << (i-1);
    }
    sweet_mark(499, unmapped, 0);
}
#endif
