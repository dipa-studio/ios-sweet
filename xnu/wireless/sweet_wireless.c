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
#define WIRELESS_PMIF_PAGE_PA 0x1c014000u
#define WIRELESS_MST_PAGE_PA 0x1c800000u
#define WIRELESS_PMIF_INIT_PA 0x1c015000u
#define WIRELESS_PMIF_INF_PA 0x1c015024u
#define WIRELESS_PMIF_ARB_PA 0x1c015150u
#define WIRELESS_PMIF_CMDISSUE_PA 0x1c0153b8u
#define WIRELESS_PMIF_STA_PA 0x1c0158a8u
#define WIRELESS_MST_GRP_PA 0x1c801004u
#define WIRELESS_MST_STA_PA 0x1c801008u
#define WIRELESS_MST_REQ_PA 0x1c801010u
#define WIRELESS_MST_DBG_PA 0x1c8010fcu
#define WIRELESS_PMIF_MPU_RGN_PA 0x1c0159b0u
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

/* Optional passive AP PMIF snapshot, ABI1, after AP cleanup and RC return.
 * Entry(ABI,mode); mappings(PMIF-page bit0 | master-page bit1,0);
 * ten ordered intent(PA,0)/value(PA,u32) pairs; result(valid10,reason);
 * cleanup(page mask whose unmap calls returned,0). Reasons:0 raw complete,
 * 1 unsupported mode/address,2 mapping failure. Default/zero emits nothing.
 * These raw words do not establish clocks, ownership, target permission,
 * PMIC data or radio readiness. No command, RDATA, clear or MPU_CTRL access.
 */
#define WIRELESS_PMIF_ENTRY 464u
#define WIRELESS_PMIF_MAPS 465u
#define WIRELESS_PMIF_READ 466u
#define WIRELESS_PMIF_VALUE 467u
#define WIRELESS_PMIF_RESULT 468u
#define WIRELESS_PMIF_CLEANUP 469u

struct wireless_maps {
    vm_offset_t ap;
    vm_offset_t spm;
};

struct wireless_pmif_maps {
    vm_offset_t pmif;
    vm_offset_t mst;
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

static bool
wireless_pmif_read32(const struct wireless_pmif_maps *maps, uint64_t physical,
    uint32_t *value)
{
    vm_offset_t mapping;
    uint64_t page, offset;

    /* A second allowlist at the MMIO boundary, independent of iteration.
     * The shared PMIF/MPU page is mapped once; only these exact words are read.
     */
    switch (physical) {
    case WIRELESS_PMIF_INIT_PA:
    case WIRELESS_PMIF_INF_PA:
    case WIRELESS_PMIF_ARB_PA:
    case WIRELESS_PMIF_CMDISSUE_PA:
    case WIRELESS_PMIF_STA_PA:
    case WIRELESS_PMIF_MPU_RGN_PA:
        mapping = maps->pmif;
        page = WIRELESS_PMIF_PAGE_PA;
        break;
    case WIRELESS_MST_GRP_PA:
    case WIRELESS_MST_STA_PA:
    case WIRELESS_MST_REQ_PA:
    case WIRELESS_MST_DBG_PA:
        mapping = maps->mst;
        page = WIRELESS_MST_PAGE_PA;
        break;
    default:
        return false;
    }
    offset = physical - page;
    if (mapping == 0 || (offset & 3u) != 0 ||
        offset > WIRELESS_IO_PAGE - sizeof(*value))
        return false;
    sweet_mark(WIRELESS_PMIF_READ, physical, 0);
    *value = wireless_mmio_read32(mapping + (vm_offset_t)offset);
    sweet_mark(WIRELESS_PMIF_VALUE, physical, *value);
    return true;
}

static void
wireless_pmif_snapshot(void)
{
    static const uint64_t addresses[] = {
        WIRELESS_PMIF_INIT_PA, WIRELESS_PMIF_INF_PA, WIRELESS_PMIF_ARB_PA,
        WIRELESS_PMIF_CMDISSUE_PA, WIRELESS_PMIF_STA_PA,
        WIRELESS_MST_GRP_PA, WIRELESS_MST_STA_PA, WIRELESS_MST_REQ_PA,
        WIRELESS_MST_DBG_PA, WIRELESS_PMIF_MPU_RGN_PA
    };
    struct wireless_pmif_maps maps = {0};
    unsigned int mode = 0;
    uint32_t valid = 0, reason = 0, unmapped = 0;

    /* Caller has validated exact sweetconn=1 and matisse/MT6983, returned
     * from both AP unmaps and the independent RC helper. No SPMI init here.
     */
    if (!PE_parse_boot_argn("sweetpmifdiag", &mode, sizeof(mode)) || mode == 0)
        return;
    sweet_mark(WIRELESS_PMIF_ENTRY, 1, mode);
    if (mode != 1) {
        sweet_mark(WIRELESS_PMIF_RESULT, 0, 1);
        sweet_mark(WIRELESS_PMIF_CLEANUP, 0, 0);
        return;
    }
    maps.pmif = ml_io_map_unmappable(WIRELESS_PMIF_PAGE_PA, WIRELESS_IO_PAGE,
        WIRELESS_VM_WIMG_IO);
    maps.mst = ml_io_map_unmappable(WIRELESS_MST_PAGE_PA, WIRELESS_IO_PAGE,
        WIRELESS_VM_WIMG_IO);
    sweet_mark(WIRELESS_PMIF_MAPS, (maps.pmif != 0 ? 1u : 0u) |
        (maps.mst != 0 ? 2u : 0u), 0);
    if (maps.pmif == 0 || maps.mst == 0) {
        reason = 2;
    } else {
        unsigned int i;
        for (i = 0; i < sizeof(addresses) / sizeof(addresses[0]); ++i) {
            uint32_t value;
            if (!wireless_pmif_read32(&maps, addresses[i], &value)) {
                reason = 1;
                break;
            }
            valid |= 1u << i;
        }
    }
    sweet_mark(WIRELESS_PMIF_RESULT, valid, reason);
    if (maps.mst != 0) {
        ml_io_unmap(maps.mst, WIRELESS_IO_PAGE);
        unmapped |= 2u;
    }
    if (maps.pmif != 0) {
        ml_io_unmap(maps.pmif, WIRELESS_IO_PAGE);
        unmapped |= 1u;
    }
    sweet_mark(WIRELESS_PMIF_CLEANUP, unmapped, 0);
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
    if (maps.ap != 0 && maps.spm != 0) {
        wireless_rc_snapshot();
        wireless_pmif_snapshot();
    }
}
#endif
