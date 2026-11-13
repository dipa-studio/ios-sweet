"""Execute the XNU wireless wrapper; replace only its raw MMIO boundary."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]

HEADERS = {
    'sys/param.h': r'''
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
typedef uintptr_t vm_offset_t;
typedef size_t vm_size_t;
''',
    'sys/systm.h': r'''
#include <string.h>
int test_printf(const char *, ...);
#define printf test_printf
''',
    'pexpert/pexpert.h': r'''
int PE_parse_boot_argn(const char *, void *, int);
''',
    'pexpert/device_tree.h': r'''
typedef void *DTEntry;
enum { kSuccess = 0 };
int SecureDTLookupEntry(DTEntry, const char *, DTEntry *);
int SecureDTGetProperty(DTEntry, const char *, const void **, unsigned int *);
''',
}

HARNESS = r'''
#include <assert.h>
#include <stdarg.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum { EVENT_MARK, EVENT_MAP, EVENT_READ, EVENT_UNMAP };
struct event {
    unsigned kind;
    uint64_t a, b, c;
};

static struct {
    int arg_present;
    unsigned mode;
    int dt_lookup_error, dt_property_error;
    const char *compatible;
    unsigned compatible_bytes;
    unsigned arg_calls, rc_arg_calls, lookup_calls, property_calls, map_calls, unmap_calls, reads;
    unsigned live_ap, live_spm, map_fail_mask;
    unsigned event_count, mark_count;
    struct event events[24];
    uint32_t ap[0x4000 / 4], spm[0x4000 / 4];
    char log[2048];
} model;

static void record_event(unsigned kind, uint64_t a, uint64_t b, uint64_t c)
{
    struct event *event;
    assert(model.event_count < sizeof(model.events) / sizeof(model.events[0]));
    event = &model.events[model.event_count++];
    *event = (struct event){kind, a, b, c};
}

void sweet_mark(uint32_t code, uint64_t a, uint64_t b)
{
    model.mark_count++;
    record_event(EVENT_MARK, code, a, b);
}

static void expect_event(unsigned index, unsigned kind,
    uint64_t a, uint64_t b, uint64_t c)
{
    const struct event *event;
    assert(index < model.event_count);
    event = &model.events[index];
    assert(event->kind == kind && event->a == a && event->b == b && event->c == c);
}

static void expect_mark(unsigned index, uint32_t code, uint64_t a, uint64_t b)
{
    expect_event(index, EVENT_MARK, code, a, b);
}

int test_printf(const char *format, ...)
{
    size_t used = strlen(model.log);
    va_list args;
    int result;
    assert(used < sizeof(model.log));
    va_start(args, format);
    result = vsnprintf(model.log + used, sizeof(model.log) - used, format, args);
    va_end(args);
    assert(result >= 0 && (size_t)result < sizeof(model.log) - used);
    return result;
}

int PE_parse_boot_argn(const char *name, void *value, int bytes)
{
    if (strcmp(name, "sweetpmifdiag") == 0)
        return 0;
    if (strcmp(name, "sweetconnrc") == 0) {
        model.rc_arg_calls++;
        return 0;
    }
    assert(strcmp(name, "sweetconn") == 0);
    assert(bytes == (int)sizeof(unsigned));
    model.arg_calls++;
    if (model.arg_present)
        memcpy(value, &model.mode, sizeof(unsigned));
    return model.arg_present;
}

int SecureDTLookupEntry(DTEntry parent, const char *path, DTEntry *out)
{
    assert(parent == NULL && strcmp(path, "/") == 0);
    model.lookup_calls++;
    if (model.dt_lookup_error)
        return -1;
    *out = (DTEntry)&model;
    return 0;
}

int SecureDTGetProperty(DTEntry entry, const char *name,
    const void **value, unsigned int *bytes)
{
    assert(entry == (DTEntry)&model);
    assert(strcmp(name, "compatible") == 0);
    model.property_calls++;
    if (model.dt_property_error)
        return -1;
    *value = model.compatible;
    *bytes = model.compatible_bytes;
    return 0;
}

vm_offset_t ml_io_map_unmappable(vm_offset_t pa, vm_size_t bytes, unsigned flags)
{
    unsigned call = model.map_calls++;
    assert(call < 2);
    assert(bytes == 0x4000 && flags == 7);
    assert(pa == (call == 0 ? 0x10000000u : 0x1c000000u));
    record_event(EVENT_MAP, pa, bytes, flags);
    if (model.map_fail_mask & (1u << call))
        return 0;
    if (call == 0) {
        assert(model.live_ap == 0);
        model.live_ap = 1;
        return (vm_offset_t)model.ap;
    }
    assert(model.live_spm == 0);
    model.live_spm = 1;
    return (vm_offset_t)model.spm;
}

void ml_io_unmap(vm_offset_t address, vm_size_t bytes)
{
    assert(bytes == 0x4000);
    assert(model.unmap_calls++ < 2);
    if (address == (vm_offset_t)model.spm) {
        assert(model.live_spm == 1);
        model.live_spm = 0;
        memset(model.spm, 0xa5, sizeof(model.spm));
    } else {
        assert(address == (vm_offset_t)model.ap);
        assert(model.live_ap == 1 && model.live_spm == 0);
        model.live_ap = 0;
        memset(model.ap, 0xa5, sizeof(model.ap));
    }
    record_event(EVENT_UNMAP, address, bytes, 0);
}

static uint32_t model_mmio_read32(vm_offset_t address)
{
    unsigned call = model.reads++;
    const vm_offset_t expected[] = {
        (vm_offset_t)model.spm + 0x1e04,
        (vm_offset_t)model.ap + 0x1c9c,
        (vm_offset_t)model.ap + 0x1c5c
    };
    /* This asserts the exact physical offsets after the real wrapper's
     * mappings and allowlist have translated them into virtual addresses.
     */
    assert(model.live_ap == 1 && model.live_spm == 1);
    assert(call < 3 && address == expected[call]);
    uint32_t value = *(uint32_t *)address;
    record_event(EVENT_READ, address, value, 0);
    return value;
}

static void no_hardware(void)
{
    assert(model.arg_calls == 1);
    assert(model.map_calls == 0 && model.unmap_calls == 0 && model.reads == 0);
    assert(model.live_ap == 0 && model.live_spm == 0);
}

static void expect_map_events(void)
{
    expect_mark(0, 450, 1, 1);
    expect_event(1, EVENT_MAP, 0x10000000, 0x4000, 7);
    expect_event(2, EVENT_MAP, 0x1c000000, 0x4000, 7);
}

static void expect_capture_events(const uint32_t values[3],
    uint32_t state, uint32_t blockers)
{
    static const uint64_t physical[] = {0x1c001e04, 0x10001c9c, 0x10001c5c};
    const vm_offset_t virtual[] = {
        (vm_offset_t)model.spm + 0x1e04,
        (vm_offset_t)model.ap + 0x1c9c,
        (vm_offset_t)model.ap + 0x1c5c
    };
    unsigned i;
    assert(model.mark_count == 10 && model.event_count == 17);
    expect_map_events();
    expect_mark(3, 452, 3, 0);
    for (i = 0; i < 3; i++) {
        /* Intent must immediately precede the actual MMIO access, and the
         * completed-value marker must immediately follow that same access.
         */
        expect_mark(4 + 3 * i, 453, physical[i], 0);
        expect_event(5 + 3 * i, EVENT_READ, virtual[i], values[i], 0);
        expect_mark(6 + 3 * i, 454, physical[i], values[i]);
    }
    /* rc is zero for both open and blocked complete snapshots. */
    expect_mark(13, 455, (uint64_t)state << 32,
        (UINT64_C(7) << 32) | blockers);
    expect_event(14, EVENT_UNMAP, (vm_offset_t)model.spm, 0x4000, 0);
    expect_event(15, EVENT_UNMAP, (vm_offset_t)model.ap, 0x4000, 0);
    expect_mark(16, 456, 0, 0);
}

int main(int argc, char **argv)
{
    static const char valid[] = "xiaomi,matisse\0mediatek,mt6983";
    static const char wrong_board[] = "xiaomi,sweet\0mediatek,mt6983";
    static const char wrong_soc[] = "xiaomi,matisse\0mediatek,mt6895";
    static const char only_board[] = "xiaomi,matisse";
    static const char only_soc[] = "mediatek,mt6983";
    static const char malformed[] = "xiaomi,matisse\0mediatek,mt6983\0unfinished";
    static const char reversed[] = "mediatek,mt6983\0other,board\0xiaomi,matisse";
    uint32_t values[] = {0xc000000d, 0x2468, 0xabc};
    const char *test;
    assert(argc == 2);
    test = argv[1];
    if (strcmp(test, "reject_address") == 0) {
        struct wireless_maps maps = {(vm_offset_t)model.ap, (vm_offset_t)model.spm};
        uint32_t value = 0xdeadbeef;
        assert(wireless_read32(&maps, 0x18011000, &value) == -1);
        assert(value == 0xdeadbeef && model.reads == 0 && model.map_calls == 0);
        assert(model.mark_count == 0 && model.event_count == 0);
        puts("PASS");
        return 0;
    }
    model.arg_present = 1;
    model.mode = 1;
    model.compatible = valid;
    model.compatible_bytes = sizeof(valid);

    if (strcmp(test, "absent") == 0)
        model.arg_present = 0;
    else if (strcmp(test, "disabled") == 0)
        model.mode = 0;
    else if (strcmp(test, "unsupported") == 0)
        model.mode = 2;
    else if (strcmp(test, "wrong_board") == 0) {
        model.compatible = wrong_board;
        model.compatible_bytes = sizeof(wrong_board);
    } else if (strcmp(test, "wrong_soc") == 0) {
        model.compatible = wrong_soc;
        model.compatible_bytes = sizeof(wrong_soc);
    } else if (strcmp(test, "only_board") == 0) {
        model.compatible = only_board;
        model.compatible_bytes = sizeof(only_board);
    } else if (strcmp(test, "only_soc") == 0) {
        model.compatible = only_soc;
        model.compatible_bytes = sizeof(only_soc);
    } else if (strcmp(test, "unterminated") == 0)
        model.compatible_bytes--;
    else if (strcmp(test, "malformed_suffix") == 0) {
        model.compatible = malformed;
        model.compatible_bytes = sizeof(malformed) - 1;
    } else if (strcmp(test, "empty") == 0)
        model.compatible_bytes = 0;
    else if (strcmp(test, "oversized") == 0)
        model.compatible_bytes = 513;
    else if (strcmp(test, "lookup_error") == 0)
        model.dt_lookup_error = 1;
    else if (strcmp(test, "property_error") == 0)
        model.dt_property_error = 1;
    else if (strcmp(test, "ap_map_failure") == 0)
        model.map_fail_mask = 1;
    else if (strcmp(test, "spm_map_failure") == 0)
        model.map_fail_mask = 2;
    else if (strcmp(test, "both_map_failures") == 0)
        model.map_fail_mask = 3;
    else if (strcmp(test, "reversed") == 0) {
        model.compatible = reversed;
        model.compatible_bytes = sizeof(reversed);
    } else if (strcmp(test, "blocked") == 0) {
        values[0] = 0x12;
        values[1] = 1;
        values[2] = 0x1000;
    } else
        assert(strcmp(test, "success") == 0);

    model.spm[0x1e04 / 4] = values[0];
    model.ap[0x1c9c / 4] = values[1];
    model.ap[0x1c5c / 4] = values[2];
    SweetWirelessStart();
    if (!model.arg_present || model.mode != 1) {
        no_hardware();
        assert(model.lookup_calls == 0 && model.property_calls == 0);
        if (!model.arg_present || model.mode == 0) {
            assert(model.mark_count == 0 && model.event_count == 0);
        } else {
            assert(model.mark_count == 2 && model.event_count == 2);
            expect_mark(0, 450, 1, model.mode);
            expect_mark(1, 451, 1, 0);
        }
    } else if (model.map_fail_mask) {
        unsigned next = 4;
        assert(model.lookup_calls == 1 && model.property_calls == 1);
        assert(model.map_calls == 2 && model.reads == 0);
        assert(model.unmap_calls == (model.map_fail_mask == 3 ? 0u : 1u));
        assert(model.live_ap == 0 && model.live_spm == 0);
        assert(strstr(model.log, "AP register mapping failed") != NULL);
        assert(model.mark_count == 3);
        expect_map_events();
        expect_mark(3, 452, (~model.map_fail_mask) & 3u, 0);
        if ((model.map_fail_mask & 2u) == 0)
            expect_event(next++, EVENT_UNMAP, (vm_offset_t)model.spm, 0x4000, 0);
        if ((model.map_fail_mask & 1u) == 0)
            expect_event(next++, EVENT_UNMAP, (vm_offset_t)model.ap, 0x4000, 0);
        expect_mark(next++, 456, 0, 0);
        assert(model.event_count == next);
    } else if (strcmp(test, "success") == 0 || strcmp(test, "reversed") == 0 ||
        strcmp(test, "blocked") == 0) {
        assert(model.lookup_calls == 1 && model.property_calls == 1);
        assert(model.map_calls == 2 && model.reads == 3 && model.unmap_calls == 2);
        assert(model.live_ap == 0 && model.live_spm == 0);
        assert(strstr(model.log, "firmware=unprobed") != NULL);
        if (strcmp(test, "blocked") == 0) {
            assert(strstr(model.log, "rc=0 state=2 valid=7 blockers=3f") != NULL);
            assert(strstr(model.log, "pwr=00000012 rx=00000001 tx=00001000") != NULL);
            expect_capture_events(values, 2, 0x3f);
        } else {
            assert(strstr(model.log, "rc=0 state=3 valid=7 blockers=0") != NULL);
            assert(strstr(model.log, "pwr=c000000d rx=00002468 tx=00000abc") != NULL);
            expect_capture_events(values, 3, 0);
        }
    } else {
        no_hardware();
        assert(model.lookup_calls == 1);
        assert(model.property_calls == (model.dt_lookup_error ? 0u : 1u));
        assert(strstr(model.log, "unsupported diagnostic mode/board") != NULL);
        assert(model.mark_count == 2 && model.event_count == 2);
        expect_mark(0, 450, 1, 1);
        expect_mark(1, 451, 2, 0);
    }
    puts("PASS");
    return 0;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class WirelessWrapperActualCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='sweet-wireless-wrapper-')
        work = Path(cls.temp.name)
        for path, body in HEADERS.items():
            header = work / path
            header.parent.mkdir(parents=True, exist_ok=True)
            header.write_text(body)
        source = (ROOT / 'xnu/wireless/sweet_wireless.c').read_text()
        # Only the physical load plus ARM barrier changes. Platform entry,
        # board parsing, mappings, callback allowlist and report core run as C.
        expression = (r'static uint32_t\s+wireless_mmio_read32\(vm_offset_t address\)'
                      r'\s*\{[^}]*\}')
        source, count = re.subn(expression, r'''static uint32_t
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

    def test_absent_disabled_and_unsupported_arguments_never_touch_hardware(self):
        self.run_cases('absent', 'disabled', 'unsupported')

    def test_exact_board_and_soc_must_both_be_present(self):
        self.run_cases('wrong_board', 'wrong_soc', 'only_board', 'only_soc')

    def test_malformed_compatible_lists_never_map_or_read(self):
        self.run_cases('unterminated', 'malformed_suffix', 'empty', 'oversized')

    def test_device_tree_failures_never_map_or_read(self):
        self.run_cases('lookup_error', 'property_error')

    def test_partial_mapping_failure_unmaps_each_success_and_never_reads(self):
        self.run_cases('ap_map_failure', 'spm_map_failure', 'both_map_failures')

    def test_success_has_exactly_three_ap_reads_and_releases_both_mappings(self):
        self.run_cases('success', 'reversed')

    def test_blocked_snapshot_records_all_registers_and_exact_blocker_bits(self):
        self.run_cases('blocked')

    def test_mmio_allowlist_rejects_conn_domain_without_loading(self):
        self.run_cases('reject_address')


if __name__ == '__main__':
    unittest.main()
