"""Run the actual passive PMIF snapshot C with only raw loads substituted.

The model checks the independent physical address list and the complete event
order, including AP/RC cleanup, both mapping failures and every value marker.
No device is opened and no PMIF transport backend is installed.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

try:
    from test_sweet_wireless import HEADERS
except ModuleNotFoundError:
    from tools.tests.test_sweet_wireless import HEADERS


ROOT = Path(__file__).resolve().parents[2]
HARNESS = r'''
#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { MARK, MAP, READ, UNMAP };
enum { AP, SPM, RC, PMIF, MST, PAGES };
struct event { unsigned kind; uint64_t a, b, c; };
static const uint64_t page_pa[PAGES] = {
    0x10000000,0x1c000000,0x1c00c000,0x1c014000,0x1c800000
};
static const uint64_t pmif_pa[10] = {
    0x1c015000,0x1c015024,0x1c015150,0x1c0153b8,0x1c0158a8,
    0x1c801004,0x1c801008,0x1c801010,0x1c8010fc,0x1c0159b0
};
static const uint64_t ap_pa[3] = {0x1c001e04,0x10001c9c,0x10001c5c};
static const char valid[] = "xiaomi,matisse\0mediatek,mt6983";
static const char reversed[] = "mediatek,mt6983\0other,board\0xiaomi,matisse";
static struct {
    unsigned conn_present, conn_mode, rc_present, rc_mode, pmif_present, pmif_mode;
    unsigned conn_calls, rc_calls, pmif_calls, lookup_calls, property_calls;
    unsigned lookup_error, property_error, compatible_bytes;
    const char *compatible;
    unsigned fail_mask, mapped, live, map_calls, unmap_calls, read_count;
    unsigned ap_reads, rc_reads, pmif_reads, direct, blocked;
    unsigned pmif_start, event_count, mark_count;
    uint32_t pages[PAGES][0x4000 / 4];
    uint32_t values[10], ap_values[3], rc_value;
    struct event events[100];
} model;

static vm_offset_t base(unsigned page) { return (vm_offset_t)model.pages[page]; }

static void record(unsigned kind, uint64_t a, uint64_t b, uint64_t c)
{
    assert(model.event_count < sizeof(model.events)/sizeof(model.events[0]));
    model.events[model.event_count++] = (struct event){kind,a,b,c};
}

static void expect(unsigned at, unsigned kind, uint64_t a, uint64_t b, uint64_t c)
{
    const struct event *event;
    assert(at < model.event_count);
    event = &model.events[at];
    assert(event->kind == kind && event->a == a && event->b == b && event->c == c);
}

static void mark(unsigned at, uint64_t code, uint64_t a, uint64_t b)
{
    expect(at,MARK,code,a,b);
}

void sweet_mark(uint32_t code, uint64_t a, uint64_t b)
{
    ++model.mark_count;
    record(MARK,code,a,b);
}

int test_printf(const char *format, ...) { (void)format; return 0; }

int PE_parse_boot_argn(const char *name, void *out, int bytes)
{
    assert(bytes == (int)sizeof(unsigned));
    if (!strcmp(name,"sweetconn")) {
        assert(!model.event_count && !model.conn_calls++);
        if (model.conn_present) memcpy(out,&model.conn_mode,sizeof(unsigned));
        return model.conn_present;
    }
    /* Neither helper may be parsed until AP reads and both unmaps finish. */
    assert(model.ap_reads == 3 && !(model.live & 7u));
    assert(model.conn_calls == 1 && model.lookup_calls == 1 && model.property_calls == 1);
    mark(16,456,0,0);
    if (!strcmp(name,"sweetconnrc")) {
        assert(model.event_count == 17 && !model.rc_calls++);
        if (model.rc_present) memcpy(out,&model.rc_mode,sizeof(unsigned));
        return model.rc_present;
    }
    assert(!strcmp(name,"sweetpmifdiag") && model.rc_calls == 1 && !model.pmif_calls++);
    if (model.rc_present && model.rc_mode != 0)
        mark(model.event_count - 1,461,0,0);
    else assert(model.event_count == 17);
    model.pmif_start = model.event_count;
    if (model.pmif_present) memcpy(out,&model.pmif_mode,sizeof(unsigned));
    return model.pmif_present;
}

int SecureDTLookupEntry(DTEntry parent, const char *path, DTEntry *out)
{
    assert(!parent && !strcmp(path,"/")); ++model.lookup_calls;
    if (model.lookup_error) return -1;
    *out = (DTEntry)&model; return 0;
}

int SecureDTGetProperty(DTEntry entry, const char *name,
    const void **out, unsigned int *bytes)
{
    assert(entry == (DTEntry)&model && !strcmp(name,"compatible"));
    ++model.property_calls;
    if (model.property_error) return -1;
    *out = model.compatible; *bytes = model.compatible_bytes; return 0;
}

vm_offset_t ml_io_map_unmappable(vm_offset_t pa, vm_size_t bytes, unsigned flags)
{
    unsigned page;
    assert(bytes == 0x4000 && flags == 7);
    for (page = 0; page < PAGES && pa != page_pa[page]; ++page) {}
    assert(page < PAGES && !(model.mapped & (1u << page)));
    if (page == AP) assert(!model.map_calls && model.event_count == 1);
    else if (page == SPM) assert(model.map_calls == 1);
    else if (page == RC) assert(model.rc_calls == 1 && !model.pmif_calls && !model.live);
    else {
        assert(model.pmif_calls == 1 && model.pmif_present && model.pmif_mode == 1);
        assert(!(model.live & 7u));
        if (page == PMIF) assert(!(model.mapped & ((1u << PMIF) | (1u << MST))));
        else assert(model.mapped & (1u << PMIF));
    }
    ++model.map_calls; model.mapped |= 1u << page;
    record(MAP,pa,bytes,flags);
    if (model.fail_mask & (1u << page)) return 0;
    model.live |= 1u << page;
    return base(page);
}

void ml_io_unmap(vm_offset_t address, vm_size_t bytes)
{
    unsigned page;
    assert(bytes == 0x4000);
    for (page = 0; page < PAGES && address != base(page); ++page) {}
    assert(page < PAGES && (model.live & (1u << page)));
    if (page == AP) assert(!(model.live & (1u << SPM)));
    if (page == PMIF) assert(!(model.live & (1u << MST)));
    model.live &= ~(1u << page); ++model.unmap_calls;
    record(UNMAP,page_pa[page],bytes,0);
    memset(model.pages[page],0xa5,sizeof(model.pages[page]));
}

static uint32_t model_mmio_read32(vm_offset_t address)
{
    unsigned page;
    uint64_t physical;
    uint32_t value;
    for (page = 0; page < PAGES; ++page)
        if (address >= base(page) && address - base(page) < 0x4000) break;
    assert(page < PAGES && (model.live & (1u << page)));
    assert((address & 3u) == 0);
    physical = page_pa[page] + (address - base(page));
    value = *(uint32_t *)address;
    if (!model.direct) {
        if (page == AP || page == SPM) {
            assert((model.live & 3u) == 3 && model.ap_reads < 3);
            assert(physical == ap_pa[model.ap_reads++]);
        } else if (page == RC) {
            assert(!(model.live & 3u) && physical == 0x1c00d004 && !model.rc_reads++);
        } else {
            assert((model.live & 24u) == 24 && !(model.live & 7u));
            assert(model.pmif_reads < 10 && physical == pmif_pa[model.pmif_reads++]);
        }
    }
    ++model.read_count;
    record(READ,physical,value,0);
    return value;
}

static void store(uint64_t physical, uint32_t value)
{
    unsigned page;
    for (page = 0; page < PAGES; ++page)
        if (physical >= page_pa[page] && physical - page_pa[page] < 0x4000) break;
    assert(page < PAGES && !(physical & 3u));
    model.pages[page][(physical - page_pa[page])/4] = value;
}

static void setup(void)
{
    memset(&model,0,sizeof(model));
    model.conn_present = model.rc_present = model.pmif_present = 1;
    model.conn_mode = model.rc_mode = model.pmif_mode = 1;
    model.compatible = valid; model.compatible_bytes = sizeof(valid);
    model.blocked = 1; model.rc_value = 0x104014e5;
    for (unsigned i = 0; i < 10; ++i) model.values[i] = 0x80010000u | ((i + 1) * 0x101u);
}

static void populate(void)
{
    model.ap_values[0] = model.blocked ? 0x12 : 0xc000000d;
    model.ap_values[1] = model.blocked ? 1 : 0x2468;
    model.ap_values[2] = model.blocked ? 0x1000 : 0xabc;
    for (unsigned i = 0; i < 3; ++i) store(ap_pa[i],model.ap_values[i]);
    for (unsigned i = 0; i < 10; ++i) store(pmif_pa[i],model.values[i]);
    store(0x1c00d004,model.rc_value);
}

static unsigned expect_ap(void)
{
    mark(0,450,1,1);
    expect(1,MAP,page_pa[AP],0x4000,7); expect(2,MAP,page_pa[SPM],0x4000,7);
    mark(3,452,3,0);
    for (unsigned i = 0; i < 3; ++i) {
        mark(4 + 3*i,453,ap_pa[i],0);
        expect(5 + 3*i,READ,ap_pa[i],model.ap_values[i],0);
        mark(6 + 3*i,454,ap_pa[i],model.ap_values[i]);
    }
    mark(13,455,(uint64_t)(model.blocked ? 2u : 3u) << 32,
        (UINT64_C(7) << 32) | (model.blocked ? 0x3fu : 0u));
    expect(14,UNMAP,page_pa[SPM],0x4000,0);
    expect(15,UNMAP,page_pa[AP],0x4000,0); mark(16,456,0,0);
    return 17;
}

static unsigned expect_rc(unsigned at)
{
    if (!model.rc_present || !model.rc_mode) return at;
    mark(at++,457,1,model.rc_mode);
    if (model.rc_mode != 1) { mark(at++,461,0,0); return at; }
    expect(at++,MAP,page_pa[RC],0x4000,7);
    mark(at++,458,(model.fail_mask & 4u) ? 0 : 1,0);
    if (!(model.fail_mask & 4u)) {
        mark(at++,459,0x1c00d004,0);
        expect(at++,READ,0x1c00d004,model.rc_value,0);
        mark(at++,460,0x1c00d004,model.rc_value);
        expect(at++,UNMAP,page_pa[RC],0x4000,0);
    }
    mark(at++,461,0,0); return at;
}

static unsigned expect_pmif(unsigned at)
{
    unsigned mask = (~(model.fail_mask >> PMIF)) & 3u;
    assert(model.pmif_start == at);
    if (!model.pmif_present || !model.pmif_mode) return at;
    mark(at++,464,1,model.pmif_mode);
    if (model.pmif_mode != 1) {
        mark(at++,468,0,1); mark(at++,469,0,0); return at;
    }
    expect(at++,MAP,page_pa[PMIF],0x4000,7);
    expect(at++,MAP,page_pa[MST],0x4000,7); mark(at++,465,mask,0);
    if (mask == 3)
        for (unsigned i = 0; i < 10; ++i) {
            mark(at++,466,pmif_pa[i],0);
            expect(at++,READ,pmif_pa[i],model.values[i],0);
            mark(at++,467,pmif_pa[i],model.values[i]);
        }
    mark(at++,468,mask == 3 ? 0x3ff : 0,mask == 3 ? 0 : 2);
    if (mask & 2u) expect(at++,UNMAP,page_pa[MST],0x4000,0);
    if (mask & 1u) expect(at++,UNMAP,page_pa[PMIF],0x4000,0);
    mark(at++,469,mask,0); return at;
}

static void full_run(void)
{
    unsigned next, expected_maps, expected_reads;
    populate(); SweetWirelessStart();
    assert(model.conn_calls == 1 && model.rc_calls == 1 && model.pmif_calls == 1);
    assert(!model.live && model.lookup_calls == 1 && model.property_calls == 1);
    next = expect_pmif(expect_rc(expect_ap()));
    assert(next == model.event_count);
    expected_maps = 2 + (model.rc_present && model.rc_mode == 1) +
        2 * (model.pmif_present && model.pmif_mode == 1);
    expected_reads = 3 + (model.rc_present && model.rc_mode == 1 && !(model.fail_mask & 4u)) +
        10 * (model.pmif_present && model.pmif_mode == 1 && !(model.fail_mask & 24u));
    assert(model.map_calls == expected_maps && model.read_count == expected_reads);
    assert(model.pmif_reads == (expected_reads == 14 || expected_reads == 13 ? 10u : 0u));
    {
        unsigned marks = 0, maps = 0, reads = 0, unmaps = 0;
        for (unsigned i = 0; i < model.event_count; ++i) {
            marks += model.events[i].kind == MARK; maps += model.events[i].kind == MAP;
            reads += model.events[i].kind == READ; unmaps += model.events[i].kind == UNMAP;
        }
        assert(marks == model.mark_count && maps == model.map_calls);
        assert(reads == model.read_count && unmaps == model.unmap_calls);
    }
}

static void no_pmif_records(void)
{
    assert(!model.pmif_calls && !model.rc_calls && !model.pmif_reads && !model.rc_reads);
    assert(!(model.mapped & 28u) && !model.live);
    for (unsigned i = 0; i < model.event_count; ++i)
        if (model.events[i].kind == MARK)
            assert(model.events[i].a < 457 || model.events[i].a > 469);
}

static void disabled_and_invalid(void)
{
    static const unsigned modes[] = {0,1,2,3,0x80000000,UINT_MAX};
    for (unsigned present = 0; present <= 1; ++present)
        for (unsigned i = 0; i < sizeof(modes)/sizeof(modes[0]); ++i) {
            setup(); model.pmif_present = present; model.pmif_mode = modes[i]; full_run();
            if (!present || !modes[i]) {
                assert(model.event_count == 25 && model.mark_count == 15 && !model.pmif_reads);
            } else if (modes[i] != 1) {
                assert(model.event_count == 28 && model.mark_count == 18 && !model.pmif_reads);
            } else assert(model.event_count == 63 && model.mark_count == 39 && model.pmif_reads == 10);
        }
}

static void mapping_combinations(void)
{
    for (unsigned mask = 0; mask < 8; ++mask) {
        setup(); model.fail_mask = mask << RC; full_run();
        assert(!model.live && model.pmif_reads == ((mask & 6u) ? 0u : 10u));
    }
}

static void rc_variants(void)
{
    static const unsigned modes[] = {0,1,2,UINT_MAX};
    static const uint32_t values[] = {0,1,0xfffffffe,UINT32_MAX,0x104014e5};
    for (unsigned present = 0; present <= 1; ++present)
        for (unsigned mi = 0; mi < 4; ++mi)
            for (unsigned vi = 0; vi < 5; ++vi) {
                setup(); model.rc_present = present; model.rc_mode = modes[mi];
                model.rc_value = values[vi]; full_run(); assert(model.pmif_reads == 10);
            }
}

static void ap_mapping_failures(void)
{
    for (unsigned mask = 1; mask <= 3; ++mask) {
        unsigned next = 4;
        setup(); model.fail_mask = mask; populate(); SweetWirelessStart(); no_pmif_records();
        assert(model.conn_calls == 1 && model.lookup_calls == 1 && model.property_calls == 1);
        assert(model.map_calls == 2 && !model.read_count);
        mark(0,450,1,1); expect(1,MAP,page_pa[AP],0x4000,7);
        expect(2,MAP,page_pa[SPM],0x4000,7); mark(3,452,(~mask) & 3u,0);
        if (!(mask & 2u)) expect(next++,UNMAP,page_pa[SPM],0x4000,0);
        if (!(mask & 1u)) expect(next++,UNMAP,page_pa[AP],0x4000,0);
        mark(next++,456,0,0); assert(next == model.event_count);
    }
}

static void conn_arguments(void)
{
    static const unsigned modes[] = {0,1,2,UINT_MAX};
    for (unsigned present = 0; present <= 1; ++present)
        for (unsigned i = 0; i < 4; ++i) {
            setup(); model.conn_present = present; model.conn_mode = modes[i];
            if (present && modes[i] == 1) { full_run(); continue; }
            populate(); SweetWirelessStart(); no_pmif_records();
            assert(model.conn_calls == 1 && !model.lookup_calls && !model.property_calls);
            assert(!model.map_calls && !model.unmap_calls && !model.read_count);
            if (present && modes[i]) {
                assert(model.event_count == 2); mark(0,450,1,modes[i]); mark(1,451,1,0);
            } else assert(!model.event_count);
        }
}

static void board_rejections(void)
{
    static const char wrong_board[] = "xiaomi,sweet\0mediatek,mt6983";
    static const char wrong_soc[] = "xiaomi,matisse\0mediatek,mt6895";
    static const char board_only[] = "xiaomi,matisse";
    static const char soc_only[] = "mediatek,mt6983";
    static const char partial[] = "xiaomi,matisseX\0mediatek,mt6983";
    static const char prefix[] = "xiaomi,matisse\0mediatek,mt6983extra";
    static const char malformed[] = "xiaomi,matisse\0mediatek,mt6983\0unfinished";
    static const struct { const char *text; unsigned size; } bad[] = {
        {wrong_board,sizeof(wrong_board)},{wrong_soc,sizeof(wrong_soc)},
        {board_only,sizeof(board_only)},{soc_only,sizeof(soc_only)},
        {partial,sizeof(partial)},{prefix,sizeof(prefix)},
        {valid,sizeof(valid) - 1},{malformed,sizeof(malformed) - 1},
        {valid,0},{valid,513}
    };
    for (unsigned i = 0; i < sizeof(bad)/sizeof(bad[0]); ++i) {
        setup(); model.compatible = bad[i].text; model.compatible_bytes = bad[i].size;
        populate(); SweetWirelessStart(); no_pmif_records();
        assert(model.lookup_calls == 1 && model.property_calls == 1 && !model.map_calls);
        assert(model.event_count == 2); mark(0,450,1,1); mark(1,451,2,0);
    }
}

static void device_tree_failures(void)
{
    for (unsigned which = 0; which < 2; ++which) {
        setup(); model.lookup_error = !which; model.property_error = which;
        populate(); SweetWirelessStart(); no_pmif_records();
        assert(model.lookup_calls == 1 && model.property_calls == which && !model.map_calls);
        assert(model.event_count == 2); mark(0,450,1,1); mark(1,451,2,0);
    }
}

static void full_u32_values(void)
{
    static const uint32_t values[] = {0,UINT32_MAX,0x80000000,0x7fffffff,0x0004000c};
    for (unsigned vi = 0; vi < sizeof(values)/sizeof(values[0]); ++vi)
        for (unsigned ri = 0; ri < 10; ++ri) {
            setup(); model.values[ri] = values[vi]; full_run();
            assert(model.pmif_reads == 10);
        }
}

static void open_and_blocked(void)
{
    for (unsigned blocked = 0; blocked <= 1; ++blocked) {
        setup(); model.blocked = blocked; full_run();
        assert(model.pmif_reads == 10 && model.mark_count == 39);
    }
    setup(); model.compatible = reversed; model.compatible_bytes = sizeof(reversed); full_run();
}

static int is_allowed(uint64_t physical)
{
    for (unsigned i = 0; i < 10; ++i) if (physical == pmif_pa[i]) return 1;
    return 0;
}

static void direct_reject(uint64_t physical, const struct wireless_pmif_maps *maps)
{
    uint32_t value = 0xdeadbeef;
    unsigned events = model.event_count, reads = model.read_count;
    assert(!wireless_pmif_read32(maps,physical,&value));
    assert(value == 0xdeadbeef && model.event_count == events && model.read_count == reads);
}

static void boundary_allowlist(void)
{
    static const uint64_t forbidden[] = {
        0,UINT64_MAX,0x10001c9c,0x10001c5c,0x1c001e04,0x1c00d004,
        0x18000000,0x18011000,0x1c014000,0x1c015880,0x1c015884,
        0x1c015894,0x1c0158a4,0x1c0159a0,0x1c0159a4,0x1c0159b4,
        0x11c015000,0x11c801004,0x1c018000,0x1c804000
    };
    struct wireless_pmif_maps maps;
    setup(); populate(); model.direct = 1; model.live = 24;
    maps = (struct wireless_pmif_maps){base(PMIF),base(MST)};
    for (unsigned i = 0; i < sizeof(forbidden)/sizeof(forbidden[0]); ++i)
        direct_reject(forbidden[i],&maps);
    for (unsigned i = 0; i < 10; ++i) {
        static const int deltas[] = {-4,-1,1,4};
        uint32_t value = 0xdeadbeef;
        unsigned at = model.event_count;
        for (unsigned d = 0; d < 4; ++d) {
            uint64_t physical = pmif_pa[i] + deltas[d];
            if (!is_allowed(physical)) direct_reject(physical,&maps);
        }
        assert(wireless_pmif_read32(&maps,pmif_pa[i],&value));
        assert(value == model.values[i]);
        mark(at,466,pmif_pa[i],0); expect(at + 1,READ,pmif_pa[i],value,0);
        mark(at + 2,467,pmif_pa[i],value);
    }
    assert(model.read_count == 10 && model.event_count == 30);
}

static void missing_map_boundary(void)
{
    for (unsigned mask = 0; mask < 4; ++mask) {
        struct wireless_pmif_maps maps;
        setup(); populate(); model.direct = 1; model.live = mask << PMIF;
        maps = (struct wireless_pmif_maps){mask & 1u ? base(PMIF) : 0,mask & 2u ? base(MST) : 0};
        for (unsigned i = 0; i < 10; ++i) {
            unsigned page = i >= 5 && i <= 8 ? 2u : 1u;
            if (!(mask & page)) direct_reject(pmif_pa[i],&maps);
        }
        assert(!model.event_count && !model.read_count && !model.map_calls);
    }
}

static void ap_boundary_is_separate(void)
{
    struct wireless_maps maps;
    uint32_t value = 0xdeadbeef;
    setup(); maps = (struct wireless_maps){base(AP),base(SPM)};
    for (unsigned i = 0; i < 10; ++i) {
        assert(wireless_read32(&maps,pmif_pa[i],&value) == -1);
        assert(value == 0xdeadbeef && !model.event_count && !model.read_count);
    }
    assert(wireless_read32(&maps,0x1c00d004,&value) == -1);
    assert(wireless_read32(&maps,0x18011000,&value) == -1);
    assert(value == 0xdeadbeef && !model.event_count && !model.read_count);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
#define CASE(name) if (!strcmp(argv[1],#name)) { name(); puts("PASS"); return 0; }
    CASE(disabled_and_invalid) CASE(mapping_combinations) CASE(rc_variants)
    CASE(ap_mapping_failures) CASE(conn_arguments) CASE(board_rejections)
    CASE(device_tree_failures) CASE(full_u32_values) CASE(open_and_blocked)
    CASE(boundary_allowlist) CASE(missing_map_boundary) CASE(ap_boundary_is_separate)
    return 2;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class WirelessPMIFSnapshotActualCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='sweet-wireless-pmif-')
        work = Path(cls.temp.name)
        for name, body in HEADERS.items():
            header = work / name
            header.parent.mkdir(parents=True, exist_ok=True)
            header.write_text(body)
        source = (ROOT / 'xnu/wireless/sweet_wireless.c').read_text()
        expression = (r'static uint32_t\s+wireless_mmio_read32\(vm_offset_t address\)'
                      r'\s*\{[^}]*\}')
        source, count = re.subn(expression, '''static uint32_t
wireless_mmio_read32(vm_offset_t address)
{
    return model_mmio_read32(address);
}''', source)
        if count != 1:
            raise AssertionError('raw MMIO boundary was not found exactly once')
        preamble = ('#include <sys/param.h>\n'
                    'static uint32_t model_mmio_read32(vm_offset_t address);\n')
        (work / 'wrapper.c').write_text(preamble + source + '\n' + HARNESS)
        cls.binary = work / 'wrapper'
        command = [
            'cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
            '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
            '-DARM64_BOARD_CONFIG_SWEET=1', '-I', str(work),
            '-I', str(ROOT / 'xnu/wireless'), str(work / 'wrapper.c'),
            str(ROOT / 'xnu/wireless/mt6983_conninfra.c'), '-o', str(cls.binary),
        ]
        process = subprocess.run(command, capture_output=True, text=True)
        if process.returncode:
            cls.temp.cleanup()
            raise RuntimeError(process.stdout + process.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def case(self, name):
        process = subprocess.run([str(self.binary), name], capture_output=True, text=True, timeout=10)
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(process.stdout.strip(), 'PASS')

    def test_default_zero_and_all_unsupported_modes_have_exact_trace(self): self.case('disabled_and_invalid')
    def test_all_eight_rc_pmif_master_mapping_combinations(self): self.case('mapping_combinations')
    def test_rc_absent_zero_invalid_and_selector_values_finish_first(self): self.case('rc_variants')
    def test_ap_mapping_failure_never_parses_pmif_or_rc(self): self.case('ap_mapping_failures')
    def test_conn_missing_disabled_or_invalid_never_reaches_pmif(self): self.case('conn_arguments')
    def test_wrong_malformed_and_incomplete_boards_never_reach_pmif(self): self.case('board_rejections')
    def test_device_tree_failure_never_reaches_pmif(self): self.case('device_tree_failures')
    def test_all_ten_values_preserve_every_u32_bit_including_status_errors(self): self.case('full_u32_values')
    def test_ap_open_blocked_and_reordered_compatible_all_snapshot(self): self.case('open_and_blocked')
    def test_boundary_rejects_neighbor_command_data_clear_and_alias_addresses(self): self.case('boundary_allowlist')
    def test_missing_mapping_rejects_before_intent_or_load(self): self.case('missing_map_boundary')
    def test_ap_callback_cannot_access_any_pmif_master_or_rc_word(self): self.case('ap_boundary_is_separate')


if __name__ == '__main__':
    unittest.main()
