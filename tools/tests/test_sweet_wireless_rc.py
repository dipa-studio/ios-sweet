"""Run the real wireless C entry and RC snapshot with only raw MMIO replaced."""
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
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { EVENT_MARK, EVENT_MAP, EVENT_READ, EVENT_UNMAP };
struct event { unsigned kind; uint64_t a, b, c; };
static struct {
    unsigned conn_present, conn_mode, rc_present, rc_mode;
    unsigned arg_calls, rc_arg_calls, lookup_calls, property_calls;
    unsigned map_calls, reads, unmap_calls, mark_count, event_count;
    unsigned map_fail_mask, live[3];
    const char *compatible;
    unsigned compatible_bytes;
    struct event events[32];
    uint32_t ap[0x4000 / 4], spm[0x4000 / 4], rc[0x4000 / 4];
} model;

static void record(unsigned kind, uint64_t a, uint64_t b, uint64_t c)
{
    assert(model.event_count < sizeof(model.events) / sizeof(model.events[0]));
    model.events[model.event_count++] = (struct event){kind, a, b, c};
}

static void expect(unsigned index, unsigned kind, uint64_t a, uint64_t b, uint64_t c)
{
    const struct event *event;
    assert(index < model.event_count);
    event = &model.events[index];
    assert(event->kind == kind && event->a == a && event->b == b && event->c == c);
}

static void expect_mark(unsigned index, uint32_t code, uint64_t a, uint64_t b)
{
    expect(index, EVENT_MARK, code, a, b);
}

void sweet_mark(uint32_t code, uint64_t a, uint64_t b)
{
    model.mark_count++;
    record(EVENT_MARK, code, a, b);
}

int test_printf(const char *format, ...)
{
    (void)format;
    return 0;
}

int PE_parse_boot_argn(const char *name, void *value, int bytes)
{
    assert(bytes == (int)sizeof(unsigned));
    if (strcmp(name, "sweetpmifdiag") == 0)
        return 0;
    if (strcmp(name, "sweetconn") == 0) {
        model.arg_calls++;
        if (model.conn_present) memcpy(value, &model.conn_mode, sizeof(unsigned));
        return model.conn_present;
    }
    assert(strcmp(name, "sweetconnrc") == 0);
    model.rc_arg_calls++;
    /* RC parsing itself must wait until all AP reads, unmaps and mark456. */
    assert(model.event_count == 17);
    assert(model.map_calls == 2 && model.reads == 3 && model.unmap_calls == 2);
    assert(model.live[0] == 0 && model.live[1] == 0 && model.live[2] == 0);
    expect_mark(16, 456, 0, 0);
    if (model.rc_present) memcpy(value, &model.rc_mode, sizeof(unsigned));
    return model.rc_present;
}

int SecureDTLookupEntry(DTEntry parent, const char *path, DTEntry *out)
{
    assert(parent == NULL && strcmp(path, "/") == 0);
    model.lookup_calls++;
    *out = (DTEntry)&model;
    return 0;
}

int SecureDTGetProperty(DTEntry entry, const char *name,
    const void **value, unsigned int *bytes)
{
    assert(entry == (DTEntry)&model && strcmp(name, "compatible") == 0);
    model.property_calls++;
    *value = model.compatible;
    *bytes = model.compatible_bytes;
    return 0;
}

vm_offset_t ml_io_map_unmappable(vm_offset_t pa, vm_size_t bytes, unsigned flags)
{
    static const uint64_t physical[] = {0x10000000, 0x1c000000, 0x1c00c000};
    const vm_offset_t virtual[] = {
        (vm_offset_t)model.ap, (vm_offset_t)model.spm, (vm_offset_t)model.rc
    };
    unsigned call = model.map_calls++;
    assert(call < 3 && pa == physical[call] && bytes == 0x4000 && flags == 7);
    assert(model.live[call] == 0);
    if (call == 2) {
        assert(model.live[0] == 0 && model.live[1] == 0);
        assert(model.event_count == 18);
        expect_mark(16, 456, 0, 0);
        expect_mark(17, 457, 1, 1);
    }
    record(EVENT_MAP, pa, bytes, flags);
    if (model.map_fail_mask & (1u << call)) return 0;
    model.live[call] = 1;
    return virtual[call];
}

void ml_io_unmap(vm_offset_t address, vm_size_t bytes)
{
    unsigned index;
    assert(bytes == 0x4000);
    if (address == (vm_offset_t)model.spm) {
        index = 1;
        assert(model.live[2] == 0);
        memset(model.spm, 0xa5, sizeof(model.spm));
    } else if (address == (vm_offset_t)model.ap) {
        index = 0;
        assert(model.live[1] == 0 && model.live[2] == 0);
        memset(model.ap, 0xa5, sizeof(model.ap));
    } else {
        assert(address == (vm_offset_t)model.rc);
        index = 2;
        assert(model.live[0] == 0 && model.live[1] == 0);
        memset(model.rc, 0xa5, sizeof(model.rc));
    }
    assert(model.live[index] == 1 && model.unmap_calls++ < 3);
    model.live[index] = 0;
    record(EVENT_UNMAP, address, bytes, 0);
}

static uint32_t model_mmio_read32(vm_offset_t address)
{
    const vm_offset_t expected[] = {
        (vm_offset_t)model.spm + 0x1e04,
        (vm_offset_t)model.ap + 0x1c9c,
        (vm_offset_t)model.ap + 0x1c5c,
        (vm_offset_t)model.rc + 0x1004
    };
    unsigned call = model.reads++;
    uint32_t value;
    assert(call < 4 && address == expected[call]);
    if (call == 3) {
        assert(model.live[0] == 0 && model.live[1] == 0 && model.live[2] == 1);
        assert(model.event_count == 21);
        expect_mark(20, 459, 0x1c00d004, 0);
    } else {
        assert(model.live[0] == 1 && model.live[1] == 1 && model.live[2] == 0);
    }
    value = *(uint32_t *)address;
    record(EVENT_READ, address, value, 0);
    return value;
}

static void expect_ap_trace(unsigned blocked)
{
    static const uint64_t physical[] = {0x1c001e04, 0x10001c9c, 0x10001c5c};
    const vm_offset_t virtual[] = {
        (vm_offset_t)model.spm + 0x1e04,
        (vm_offset_t)model.ap + 0x1c9c,
        (vm_offset_t)model.ap + 0x1c5c
    };
    const uint32_t values[] = {blocked ? 0x12u : 0xc000000du,
        0xfe00fffeu, blocked ? 0xfbfc1080u : 0xfbfc0080u};
    unsigned i;
    expect_mark(0, 450, 1, 1);
    expect(1, EVENT_MAP, 0x10000000, 0x4000, 7);
    expect(2, EVENT_MAP, 0x1c000000, 0x4000, 7);
    expect_mark(3, 452, 3, 0);
    for (i = 0; i < 3; i++) {
        expect_mark(4 + 3 * i, 453, physical[i], 0);
        expect(5 + 3 * i, EVENT_READ, virtual[i], values[i], 0);
        expect_mark(6 + 3 * i, 454, physical[i], values[i]);
    }
    expect_mark(13, 455, (uint64_t)(blocked ? 2u : 3u) << 32,
        (UINT64_C(7) << 32) | (blocked ? 0x2fu : 0u));
    expect(14, EVENT_UNMAP, (vm_offset_t)model.spm, 0x4000, 0);
    expect(15, EVENT_UNMAP, (vm_offset_t)model.ap, 0x4000, 0);
    expect_mark(16, 456, 0, 0);
}

static void expect_no_rc(void)
{
    unsigned i;
    assert(model.map_calls <= 2 && model.reads <= 3 && model.unmap_calls <= 2);
    assert(model.live[2] == 0);
    for (i = 0; i < model.event_count; i++)
        assert(model.events[i].kind != EVENT_MARK || model.events[i].a < 457);
}

int main(int argc, char **argv)
{
    static const char valid[] = "xiaomi,matisse\0mediatek,mt6983";
    static const char wrong_board[] = "xiaomi,sweet\0mediatek,mt6983";
    static const char wrong_soc[] = "xiaomi,matisse\0mediatek,mt6895";
    const char *test;
    uint32_t rc_value = 1;
    unsigned blocked = 1;
    assert(argc == 2);
    test = argv[1];
    if (strcmp(test, "allowlist") == 0) {
        const uint64_t rejected[] = {0x1c00d004, 0x1c00c000, 0x1c00d000,
            0x1c00d008, 0x18000000};
        struct wireless_maps maps = {(vm_offset_t)model.ap, (vm_offset_t)model.spm};
        unsigned i;
        for (i = 0; i < sizeof(rejected) / sizeof(rejected[0]); i++) {
            uint32_t value = 0xdeadbeef;
            assert(wireless_read32(&maps, rejected[i], &value) == -1);
            assert(value == 0xdeadbeef);
        }
        assert(model.reads == 0 && model.event_count == 0 && model.map_calls == 0);
        puts("PASS");
        return 0;
    }
    model.conn_present = model.conn_mode = model.rc_present = model.rc_mode = 1;
    model.compatible = valid;
    model.compatible_bytes = sizeof(valid);
    if (strcmp(test, "legacy") == 0) rc_value = 0;
    else if (strcmp(test, "rc_high_bits") == 0) rc_value = 0x89abcdef;
    else if (strcmp(test, "legacy_high_bits") == 0) rc_value = 0xfffffffe;
    else if (strcmp(test, "ap_open") == 0) blocked = 0;
    else if (strcmp(test, "rc_absent") == 0) model.rc_present = 0;
    else if (strcmp(test, "rc_disabled") == 0) model.rc_mode = 0;
    else if (strcmp(test, "rc_unsupported") == 0) model.rc_mode = 2;
    else if (strcmp(test, "rc_max_mode") == 0) model.rc_mode = 0xffffffff;
    else if (strcmp(test, "rc_map_failure") == 0) model.map_fail_mask = 4;
    else if (strcmp(test, "ap_map_failure") == 0) model.map_fail_mask = 1;
    else if (strcmp(test, "spm_map_failure") == 0) model.map_fail_mask = 2;
    else if (strcmp(test, "both_ap_map_failures") == 0) model.map_fail_mask = 3;
    else if (strcmp(test, "conn_absent") == 0) model.conn_present = 0;
    else if (strcmp(test, "conn_disabled") == 0) model.conn_mode = 0;
    else if (strcmp(test, "conn_unsupported") == 0) model.conn_mode = 2;
    else if (strcmp(test, "wrong_board") == 0) {
        model.compatible = wrong_board;
        model.compatible_bytes = sizeof(wrong_board);
    } else if (strcmp(test, "wrong_soc") == 0) {
        model.compatible = wrong_soc;
        model.compatible_bytes = sizeof(wrong_soc);
    } else assert(strcmp(test, "rc") == 0);
    model.spm[0x1e04 / 4] = blocked ? 0x12u : 0xc000000du;
    model.ap[0x1c9c / 4] = 0xfe00fffe;
    model.ap[0x1c5c / 4] = blocked ? 0xfbfc1080u : 0xfbfc0080u;
    model.rc[0x1004 / 4] = rc_value;
    SweetWirelessStart();
    assert(model.arg_calls == 1);
    assert(model.live[0] == 0 && model.live[1] == 0 && model.live[2] == 0);
    if (!model.conn_present || model.conn_mode != 1) {
        assert(model.rc_arg_calls == 0 && model.map_calls == 0 && model.reads == 0);
        assert(model.unmap_calls == 0 && model.lookup_calls == 0 && model.property_calls == 0);
        if (model.conn_present && model.conn_mode != 0) {
            assert(model.event_count == 2 && model.mark_count == 2);
            expect_mark(0, 450, 1, model.conn_mode);
            expect_mark(1, 451, 1, 0);
        } else assert(model.event_count == 0 && model.mark_count == 0);
        expect_no_rc();
    } else if (model.compatible != valid) {
        assert(model.lookup_calls == 1 && model.property_calls == 1 && model.rc_arg_calls == 0);
        assert(model.map_calls == 0 && model.reads == 0 && model.unmap_calls == 0);
        assert(model.event_count == 2 && model.mark_count == 2);
        expect_mark(0, 450, 1, 1);
        expect_mark(1, 451, 2, 0);
        expect_no_rc();
    } else if (model.map_fail_mask & 3u) {
        unsigned next = 4;
        assert(model.rc_arg_calls == 0 && model.map_calls == 2 && model.reads == 0);
        assert(model.unmap_calls == (model.map_fail_mask == 3 ? 0u : 1u));
        assert(model.mark_count == 3);
        expect_mark(0, 450, 1, 1);
        expect(1, EVENT_MAP, 0x10000000, 0x4000, 7);
        expect(2, EVENT_MAP, 0x1c000000, 0x4000, 7);
        expect_mark(3, 452, (~model.map_fail_mask) & 3u, 0);
        if (!(model.map_fail_mask & 2u)) expect(next++, EVENT_UNMAP, (vm_offset_t)model.spm, 0x4000, 0);
        if (!(model.map_fail_mask & 1u)) expect(next++, EVENT_UNMAP, (vm_offset_t)model.ap, 0x4000, 0);
        expect_mark(next++, 456, 0, 0);
        assert(model.event_count == next);
        expect_no_rc();
    } else {
        assert(model.lookup_calls == 1 && model.property_calls == 1 && model.rc_arg_calls == 1);
        expect_ap_trace(blocked);
        if (!model.rc_present || model.rc_mode == 0) {
            assert(model.map_calls == 2 && model.reads == 3 && model.unmap_calls == 2);
            assert(model.event_count == 17 && model.mark_count == 10);
            expect_no_rc();
        } else if (model.rc_mode != 1) {
            assert(model.map_calls == 2 && model.reads == 3 && model.unmap_calls == 2);
            assert(model.event_count == 19 && model.mark_count == 12);
            expect_mark(17, 457, 1, model.rc_mode);
            expect_mark(18, 461, 0, 0);
        } else if (model.map_fail_mask & 4u) {
            assert(model.map_calls == 3 && model.reads == 3 && model.unmap_calls == 2);
            assert(model.event_count == 21 && model.mark_count == 13);
            expect_mark(17, 457, 1, 1);
            expect(18, EVENT_MAP, 0x1c00c000, 0x4000, 7);
            expect_mark(19, 458, 0, 0);
            expect_mark(20, 461, 0, 0);
        } else {
            /* Complete trace: AP10 + RC5 marks, 3 maps, 4 reads, 3 unmaps. */
            assert(model.map_calls == 3 && model.reads == 4 && model.unmap_calls == 3);
            assert(model.event_count == 25 && model.mark_count == 15);
            expect_mark(17, 457, 1, 1);
            expect(18, EVENT_MAP, 0x1c00c000, 0x4000, 7);
            expect_mark(19, 458, 1, 0);
            expect_mark(20, 459, 0x1c00d004, 0);
            expect(21, EVENT_READ, (vm_offset_t)model.rc + 0x1004, rc_value, 0);
            expect_mark(22, 460, 0x1c00d004, rc_value);
            expect(23, EVENT_UNMAP, (vm_offset_t)model.rc, 0x4000, 0);
            expect_mark(24, 461, 0, 0);
        }
    }
    puts("PASS");
    return 0;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class WirelessRCActualCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='sweet-wireless-rc-')
        work = Path(cls.temp.name)
        for path, body in HEADERS.items():
            header = work / path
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
        subprocess.run([
            'cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
            '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
            '-DARM64_BOARD_CONFIG_SWEET=1', '-I', str(work),
            '-I', str(ROOT / 'xnu/wireless'), str(work / 'wrapper.c'),
            str(ROOT / 'xnu/wireless/mt6983_conninfra.c'), '-o', str(cls.binary),
        ], check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_cases(self, *names):
        for name in names:
            with self.subTest(case=name):
                result = subprocess.run([str(self.binary), name], capture_output=True, text=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout.strip(), 'PASS')

    def test_rc_and_legacy_preserve_the_full_u32_and_exact_trace(self):
        self.run_cases('rc', 'legacy', 'rc_high_bits', 'legacy_high_bits', 'ap_open')

    def test_absent_or_disabled_rc_keeps_the_existing_ap_trace(self):
        self.run_cases('rc_absent', 'rc_disabled')

    def test_unsupported_rc_has_only_entry_and_cleanup(self):
        self.run_cases('rc_unsupported', 'rc_max_mode')

    def test_rc_mapping_failure_never_reads_or_unmaps_failed_mapping(self):
        self.run_cases('rc_map_failure')

    def test_ap_mapping_failure_never_calls_rc(self):
        self.run_cases('ap_map_failure', 'spm_map_failure', 'both_ap_map_failures')

    def test_noarg_disabled_unsupported_or_wrong_board_never_calls_rc(self):
        self.run_cases('conn_absent', 'conn_disabled', 'conn_unsupported',
                       'wrong_board', 'wrong_soc')

    def test_ap_callback_allowlist_still_rejects_rc_and_conn_addresses(self):
        self.run_cases('allowlist')


if __name__ == '__main__':
    unittest.main()
