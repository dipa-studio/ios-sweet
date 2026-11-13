/* MT6983 wireless bring-up entry. No power/clock/EMI or radio writes. */
#if defined(ARM64_BOARD_CONFIG_SWEET)
#include <sys/param.h>
#include <sys/systm.h>
#include <pexpert/pexpert.h>
#include <pexpert/device_tree.h>
#include "mt6983_conninfra.h"

extern vm_offset_t ml_io_map_unmappable(vm_offset_t, vm_size_t, unsigned int);
extern void ml_io_unmap(vm_offset_t, vm_size_t);
extern void sweet_mark(uint32_t, uint64_t, uint64_t);
void SweetWirelessStart(void);

#define WIRELESS_IO_PAGE 0x4000u
#define WIRELESS_AP_PA 0x10000000u
#define WIRELESS_SPM_PA 0x1c000000u
#define WIRELESS_RC_PAGE_PA 0x1c00c000u
#define WIRELESS_RC_CFG_PA 0x1c00d004u
#define WIRELESS_VM_WIMG_IO 0x7u

/* Persist before the optional GPU/CSF report can exhaust the mark block.
 * 450..456 are outside that report's 320..447 range. ABI 1:
 * entry(version,mode), skip(reason,0), mappings(AP|SPM mask,0),
 * read intent(PA,0), read value(PA,u32),
 * result(state<<32|u32 rc,valid<<32|blockers), cleanup(0,0).
 * A value is evidence of a completed read; an intent alone is not.
 */
#define WIRELESS_MARK_ENTRY 450u
#define WIRELESS_MARK_SKIP 451u
#define WIRELESS_MARK_MAPS 452u
#define WIRELESS_MARK_READ 453u
#define WIRELESS_MARK_VALUE 454u
#define WIRELESS_MARK_RESULT 455u
#define WIRELESS_MARK_CLEANUP 456u

/* Independent optional RC snapshot, ABI1. Keep the existing AP protocol
 * unchanged. Current RC/LG selection only; this cannot establish frequency,
 * rail state, ownership or CONN readiness. No PMIF command is issued.
 * Pinned mt6983_pos.c consys_is_rc_mode_enable_mt6983() reads bit0 here;
 * the current DT srclken-rc AP register region covers this address.
 */
#define WIRELESS_RC_ENTRY 457u
#define WIRELESS_RC_MAP 458u
#define WIRELESS_RC_READ 459u
#define WIRELESS_RC_VALUE 460u
#define WIRELESS_RC_CLEANUP 461u

struct wireless_maps {
    vm_offset_t ap;
    vm_offset_t spm;
};

static uint32_t
wireless_mmio_read32(vm_offset_t address)
{
    uint32_t value = *(volatile uint32_t *)address;
    __asm__ volatile("dmb oshld" ::: "memory");
    return value;
}

static void
wireless_rc_snapshot(void)
{
    unsigned int mode = 0;
    vm_offset_t mapping;
    uint32_t value;

    /* Called only after exact matisse/MT6983 validation, and after the AP
     * mappings are released. Disabled by default, independently of AP mode.
     */
    if (!PE_parse_boot_argn("sweetconnrc", &mode, sizeof(mode)) || mode == 0)
        return;
    sweet_mark(WIRELESS_RC_ENTRY, 1, mode);
    if (mode != 1) {
        sweet_mark(WIRELESS_RC_CLEANUP, 0, 0);
        return;
    }
    mapping = ml_io_map_unmappable(WIRELESS_RC_PAGE_PA, WIRELESS_IO_PAGE,
        WIRELESS_VM_WIMG_IO);
    sweet_mark(WIRELESS_RC_MAP, mapping != 0 ? 1 : 0, 0);
    if (mapping != 0) {
        sweet_mark(WIRELESS_RC_READ, WIRELESS_RC_CFG_PA, 0);
        value = wireless_mmio_read32(mapping +
            (WIRELESS_RC_CFG_PA - WIRELESS_RC_PAGE_PA));
        sweet_mark(WIRELESS_RC_VALUE, WIRELESS_RC_CFG_PA, value);
        ml_io_unmap(mapping, WIRELESS_IO_PAGE);
    }
    sweet_mark(WIRELESS_RC_CLEANUP, 0, 0);
}

static int
wireless_read32(void *opaque, uint64_t physical, uint32_t *value)
{
    struct wireless_maps *maps = opaque;
    vm_offset_t address;

    /* A second allowlist at the MMIO boundary. No CONN bus mapping exists. */
    switch (physical) {
    case MT6983_CONNINFRA_PWR_CON_PA:
        address = maps->spm + (physical - WIRELESS_SPM_PA);
        break;
    case MT6983_CONNINFRA_RX_PROTECT_PA:
    case MT6983_CONNINFRA_TX_PROTECT_PA:
        address = maps->ap + (physical - WIRELESS_AP_PA);
        break;
    default:
        return -1;
    }
    sweet_mark(WIRELESS_MARK_READ, physical, 0);
    *value = wireless_mmio_read32(address);
    sweet_mark(WIRELESS_MARK_VALUE, physical, *value);
    return 0;
}

static bool
wireless_is_matisse(void)
{
    DTEntry root;
    const char *list;
    unsigned int bytes;
    bool board = false, soc = false;

    if (SecureDTLookupEntry(NULL, "/", &root) != kSuccess ||
        SecureDTGetProperty(root, "compatible", (const void **)&list,
        &bytes) != kSuccess || bytes == 0 || bytes > 512) {
        return false;
    }
    while (bytes != 0) {
        size_t length = strnlen(list, bytes);
        if (length == bytes) {
            return false;
        }
        if (length == sizeof("xiaomi,matisse") - 1 &&
            memcmp(list, "xiaomi,matisse", length) == 0) {
            board = true;
        }
        if (length == sizeof("mediatek,mt6983") - 1 &&
            memcmp(list, "mediatek,mt6983", length) == 0) {
            soc = true;
        }
        list += length + 1;
        bytes -= (unsigned int)(length + 1);
    }
    return board && soc;
}

void
SweetWirelessStart(void)
{
    unsigned int mode = 0;
    struct wireless_maps maps = {0};
    struct mt6983_conninfra_report report;
    struct mt6983_conninfra_io io = { &maps, wireless_read32 };
    int error;

    /* Called by successful UFS initialization, after mark99, outside its lock.
     * The old platform-expert hook ran before persistent marks were usable.
     */
    if (!PE_parse_boot_argn("sweetconn", &mode, sizeof(mode)) || mode == 0) {
        return;
    }
    sweet_mark(WIRELESS_MARK_ENTRY, 1, mode);
    if (mode != 1 || !wireless_is_matisse()) {
        sweet_mark(WIRELESS_MARK_SKIP, mode != 1 ? 1 : 2, 0);
        printf("SWEET CONN: unsupported diagnostic mode/board\n");
        return;
    }
    maps.ap = ml_io_map_unmappable(WIRELESS_AP_PA, WIRELESS_IO_PAGE,
        WIRELESS_VM_WIMG_IO);
    maps.spm = ml_io_map_unmappable(WIRELESS_SPM_PA, WIRELESS_IO_PAGE,
        WIRELESS_VM_WIMG_IO);
    sweet_mark(WIRELESS_MARK_MAPS, (maps.ap != 0 ? 1u : 0u) |
        (maps.spm != 0 ? 2u : 0u), 0);
    if (maps.ap == 0 || maps.spm == 0) {
        printf("SWEET CONN: AP register mapping failed\n");
    } else {
        error = mt6983_conninfra_capture(&io, &report);
        sweet_mark(WIRELESS_MARK_RESULT,
            ((uint64_t)report.state << 32) | (uint32_t)error,
            ((uint64_t)report.valid_mask << 32) | report.blockers);
        printf("SWEET CONN: AP-only rc=%d state=%u valid=%x blockers=%x "
            "pwr=%08x rx=%08x tx=%08x firmware=unprobed\n", error,
            report.state, report.valid_mask, report.blockers,
            report.conn_pwr_con, report.rx_protect, report.tx_protect);
    }
    if (maps.spm != 0) {
        ml_io_unmap(maps.spm, WIRELESS_IO_PAGE);
    }
    if (maps.ap != 0) {
        ml_io_unmap(maps.ap, WIRELESS_IO_PAGE);
    }
    sweet_mark(WIRELESS_MARK_CLEANUP, 0, 0);
    if (maps.ap != 0 && maps.spm != 0)
        wireless_rc_snapshot();
}
#endif
