"""Replay the shared SPMI patches and exercise their whole-boot exclusion.

The actual driver is compiled with counted host MMIO and lock boundaries.
This checks exclusion of XNU clients; it makes no claim about secure/MD/SCP
masters, PMIF permissions, serial clocks, or real hardware completion.
"""
from pathlib import Path
import os
import re
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[2]
FILES = ('bsd/dev/sweet_spmi.c', 'bsd/dev/sweet_spmi.h')


def function(source, name):
    start = source.index('\n' + name + '(') + 1
    start = source.rfind('\n', 0, start - 1) + 1
    return source[start:source.index('\n}\n', start) + 3]


PREAMBLE = r'''
#include <assert.h>
#include <pthread.h>
#include <sched.h>
#include <stdarg.h>
#include <stdatomic.h>
#include <stdbool.h>
#include <stddef.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
typedef uintptr_t vm_offset_t;
typedef size_t vm_size_t;
typedef struct { unsigned token; } IOLock;
static uint32_t mock_read(vm_offset_t, unsigned);
static void mock_write(vm_offset_t, unsigned, uint32_t);
static void mock_observer_write(vm_offset_t, uint32_t);
static int test_printf(const char *, ...);
#define printf test_printf
'''


HARNESS = r'''
#undef printf
enum { ALLOC, MAP, READ, WRITE, LOCK, UNLOCK, DELAY, OPERATIONS };
enum { PMIF_OK, OLD_OK, ALLOC_FAIL, MAP_CORE_FAIL, MAP_CFG_FAIL, MAP_OBS_FAIL,
       VERSION_LOW, VERSION_HIGH, COUNT_ZERO, COUNT_LARGE, PMIF_UNINIT };
static struct {
    unsigned scenario;
    _Atomic unsigned calls[OPERATIONS];
    unsigned check_reentry, reentries;
    _Atomic unsigned ready, go;
    unsigned wait_alloc, allocated, release_alloc;
    pthread_mutex_t mutex;
    pthread_cond_t cond;
} model;
static IOLock fake_lock;

static unsigned operations(void)
{
    unsigned total = 0;
    for (unsigned i = 0; i < OPERATIONS; ++i) total += model.calls[i];
    return total;
}

static void boundary(unsigned kind)
{
    ++model.calls[kind];
    if (model.check_reentry) {
        unsigned before = operations();
        /* During any allocation/MMIO callback a second initializer must
         * neither reserve the probe nor enter the old initialization. */
        ++model.reentries;
        assert(sweet_spmi_probe_reserve() == -1);
        assert(sweet_spmi_init() == -1);
        assert(operations() == before);
    }
}

IOLock *IOLockAlloc(void)
{
    boundary(ALLOC);
    if (model.wait_alloc) {
        assert(!pthread_mutex_lock(&model.mutex));
        model.allocated = 1;
        assert(!pthread_cond_broadcast(&model.cond));
        while (!model.release_alloc)
            assert(!pthread_cond_wait(&model.cond, &model.mutex));
        assert(!pthread_mutex_unlock(&model.mutex));
    }
    return model.scenario == ALLOC_FAIL ? NULL : &fake_lock;
}

void IOLockLock(IOLock *lock) { assert(lock == &fake_lock); boundary(LOCK); }
void IOLockUnlock(IOLock *lock) { assert(lock == &fake_lock); boundary(UNLOCK); }
void delay(unsigned us) { assert(us); boundary(DELAY); }
static int test_printf(const char *format, ...) { assert(format); return 0; }

vm_offset_t ml_io_map(vm_offset_t physical, vm_size_t size)
{
    boundary(MAP);
    if (physical == SP_PMIF_PA) {
        assert(size == 0x1000);
        return model.scenario == PMIF_OK || model.scenario == PMIF_UNINIT ?
            physical : 0;
    }
    if (physical == SP_MST_PA) { assert(size == 0x100); return physical; }
    if (physical == SP_CORE_PA) {
        assert(size == 0x2000);
        return model.scenario == MAP_CORE_FAIL ? 0 : physical;
    }
    if (physical == SP_CFG_PA) {
        assert(size == 0x1000);
        return model.scenario == MAP_CFG_FAIL ? 0 : physical;
    }
    assert(physical == SP_OBS_PA && size == 0x10000);
    return model.scenario == MAP_OBS_FAIL ? 0 : physical;
}

static uint32_t mock_read(vm_offset_t base, unsigned off)
{
    boundary(READ);
    if (base == SP_PMIF_PA) {
        if (off == PMIF_INIT_DONE) return model.scenario == PMIF_OK;
        assert(off == PMIF_INF_EN || off == PMIF_ARB_EN);
        return 0;
    }
    assert(base == SP_CORE_PA);
    if (!off) {
        if (model.scenario == VERSION_LOW) return 0x4fffffffu;
        if (model.scenario == VERSION_HIGH) return 0x70000000u;
        return 0x50000000u;
    }
    assert(off == 4);
    if (model.scenario == COUNT_ZERO) return 0;
    if (model.scenario == COUNT_LARGE) return 513;
    return 64;
}

static void mock_write(vm_offset_t base, unsigned off, uint32_t value)
{
    (void)base; (void)off; (void)value;
    boundary(WRITE);
    assert(!"blocked client reached an MMIO write");
}

static void mock_observer_write(vm_offset_t address, uint32_t value)
{
    (void)address; (void)value;
    boundary(WRITE);
    assert(!"blocked client reached the observer write");
}

/* Each call starts a new simulated boot after all previous threads exit. */
static void reboot(unsigned scenario)
{
    memset(&model, 0, sizeof(model));
    model.scenario = scenario;
    sp_core = sp_obs = sp_cfg = sp_pmif = sp_mst = 0;
    sp_pmif_ok = sp_old_ok = sp_ready = false;
    sp_last_sta = sp_sta_pre = sp_sta_post = sp_sta_clear = 0;
    sp_lock = NULL;
    sp_count = 0;
    memset(sp_poisoned, 0, sizeof(sp_poisoned));
    __atomic_store_n(&sp_boot_owner, 0, __ATOMIC_RELAXED);
}

static void check_all_blocked(void)
{
    static const unsigned targets[][2] = {
        {4, 0x0009}, {4, 0x001e}, {4, 0x1000}, {4, 0x1100},
        {4, 0x1200}, {4, 0x1300}, {4, 0x4800}, {0, 0x1000},
        {5, 0x0009}, {5, 0x1bbf}, {5, 0x1d23}, {5, 0x1e8d}, {5, 0x1e35}
    };
    static const unsigned rails[] = {0x1bbf, 0x1d23, 0x1e8d, 0x1e35};
    unsigned before = operations();
    for (unsigned repeat = 0; repeat < 32; ++repeat) {
        assert(sweet_spmi_init() == -1);
        assert(sweet_spmi_probe_reserve() == -1);
        for (unsigned i = 0; i < sizeof(targets)/sizeof(targets[0]); ++i) {
            uint8_t value = 0xa5;
            assert(sweet_spmi_read(targets[i][0], targets[i][1], &value) == -1);
            assert(value == 0xa5);
            assert(sweet_spmi_write(targets[i][0], targets[i][1], 1) == -1);
        }
        for (unsigned i = 0; i < sizeof(rails)/sizeof(rails[0]); ++i)
            assert(sweet_spmi_touch_configure(rails[i]) == -1);
        uint32_t arb = 0xa5, map = 0xa5, fields[5] = {1,2,3,4,5};
        unsigned count = 0xa5, apid = 0xa5, owner = 0xa5;
        sweet_spmi_info(&arb, &count);
        assert(!arb && !count);
        assert(sweet_spmi_lane(4, 0x10, &map, &apid, &owner) == -1);
        assert(map == 0xa5 && apid == 0xa5 && owner == 0xa5);
        sweet_spmi_pmif(&fields[0], &fields[1], &fields[2], &fields[3], &fields[4]);
        for (unsigned i = 0; i < 5; ++i) assert(fields[i] == i + 1);
        sweet_spmi_mst(&fields[0], &fields[1]);
        assert(fields[0] == 1 && fields[1] == 2);
        sweet_spmi_sta3(&fields[0], &fields[1], &fields[2]);
        assert(!fields[0] && !fields[1] && !fields[2]);
        assert(!sweet_spmi_last_sta());
        /* All public null-output variants must also remain passive. */
        sweet_spmi_info(NULL, NULL);
        sweet_spmi_pmif(NULL, NULL, NULL, NULL, NULL);
        sweet_spmi_mst(NULL, NULL);
        sweet_spmi_sta3(NULL, NULL, NULL);
        assert(sweet_spmi_lane(4, 0x10, NULL, NULL, NULL) == -1);
        assert(sweet_spmi_read(4, 0x1000, NULL) == -1);
        assert(operations() == before);
    }
}

static int legacy_result, probe_result, peer_result;
static void start_gate(void)
{
    atomic_fetch_add_explicit(&model.ready, 1, memory_order_release);
    while (!atomic_load_explicit(&model.go, memory_order_acquire)) sched_yield();
}
static void *legacy_thread(void *unused)
{
    (void)unused; start_gate(); legacy_result = sweet_spmi_init(); return NULL;
}
static void *probe_thread(void *unused)
{
    (void)unused; start_gate(); probe_result = sweet_spmi_probe_reserve(); return NULL;
}
static void *probe_peer(void *unused)
{
    (void)unused; start_gate(); peer_result = sweet_spmi_probe_reserve(); return NULL;
}
static void *legacy_peer(void *unused)
{
    (void)unused; start_gate(); peer_result = sweet_spmi_init(); return NULL;
}

static void race(unsigned two_probes)
{
    for (unsigned round = 0; round < 512; ++round) {
        pthread_t a, b;
        reboot(PMIF_OK);
        assert(!pthread_create(&a, NULL, probe_thread, NULL));
        assert(!pthread_create(&b, NULL, two_probes ? probe_peer : legacy_thread, NULL));
        while (atomic_load_explicit(&model.ready, memory_order_acquire) != 2)
            sched_yield();
        atomic_store_explicit(&model.go, 1, memory_order_release);
        assert(!pthread_join(a, NULL)); assert(!pthread_join(b, NULL));
        int other = two_probes ? peer_result : legacy_result;
        assert((probe_result == 0) != (other == 0));
        assert(probe_result == 0 || probe_result == -1);
        assert(other == 0 || other == -1);
        if (probe_result == 0 || two_probes) {
            assert(!operations());
            check_all_blocked();
        } else {
            assert(model.calls[ALLOC] == 1 && model.calls[MAP] == 2);
            assert(model.calls[READ] == 3);
            unsigned before = operations();
            assert(sweet_spmi_init() == 0 && sweet_spmi_probe_reserve() == -1);
            assert(operations() == before);
        }
    }
}

static void inflight_peer(unsigned scenario)
{
    pthread_t a, b;
    reboot(scenario);
    model.wait_alloc = 1;
    assert(!pthread_mutex_init(&model.mutex, NULL));
    assert(!pthread_cond_init(&model.cond, NULL));
    assert(!pthread_create(&a, NULL, legacy_thread, NULL));
    atomic_store_explicit(&model.go, 1, memory_order_release);
    assert(!pthread_mutex_lock(&model.mutex));
    while (!model.allocated) assert(!pthread_cond_wait(&model.cond, &model.mutex));
    assert(!pthread_mutex_unlock(&model.mutex));
    unsigned before = operations();
    assert(sweet_spmi_probe_reserve() == -1);
    assert(!pthread_create(&b, NULL, legacy_peer, NULL));
    assert(!pthread_join(b, NULL));
    assert(peer_result == -1 && operations() == before);
    assert(!pthread_mutex_lock(&model.mutex));
    model.release_alloc = 1;
    assert(!pthread_cond_broadcast(&model.cond));
    assert(!pthread_mutex_unlock(&model.mutex));
    assert(!pthread_join(a, NULL));
    int expected = scenario == ALLOC_FAIL ? -1 : 0;
    assert(legacy_result == expected);
    before = operations();
    assert(sweet_spmi_init() == expected && sweet_spmi_probe_reserve() == -1);
    assert(operations() == before);
    assert(!pthread_cond_destroy(&model.cond));
    assert(!pthread_mutex_destroy(&model.mutex));
}

int main(int argc, char **argv)
{
    assert(argc >= 2);
    if (!strcmp(argv[1], "reserved")) {
        reboot(PMIF_OK);
        assert(sweet_spmi_probe_reserve() == 0 && !operations());
        check_all_blocked();
    } else if (!strcmp(argv[1], "legacy")) {
        assert(argc == 3);
        unsigned scenario = (unsigned)strtoul(argv[2], NULL, 0);
        reboot(scenario);
        int expected = scenario == PMIF_OK || scenario == OLD_OK ||
            scenario == PMIF_UNINIT ? 0 : -1;
        assert(sweet_spmi_init() == expected);
        assert(model.calls[ALLOC] == 1);
        assert(model.calls[MAP] == (scenario == ALLOC_FAIL ? 0u :
            scenario == PMIF_OK ? 2u : 5u));
        assert(!model.calls[WRITE] && !model.calls[LOCK]);
        unsigned before = operations();
        for (unsigned i = 0; i < 32; ++i) {
            assert(sweet_spmi_init() == expected);
            assert(sweet_spmi_probe_reserve() == -1);
            assert(operations() == before);
        }
    } else if (!strcmp(argv[1], "reentry")) {
        for (unsigned scenario = 0; scenario <= PMIF_UNINIT; ++scenario) {
            reboot(scenario); model.check_reentry = 1;
            (void)sweet_spmi_init();
            assert(model.reentries == operations());
            assert(sweet_spmi_probe_reserve() == -1);
        }
    } else if (!strcmp(argv[1], "race")) race(0);
    else if (!strcmp(argv[1], "probe_race")) race(1);
    else if (!strcmp(argv[1], "inflight_success")) inflight_peer(PMIF_OK);
    else if (!strcmp(argv[1], "inflight_failure")) inflight_peer(ALLOC_FAIL);
    else assert(!"unknown case");
    return 0;
}
'''


@unittest.skipUnless(shutil.which('cc') and shutil.which('git'), 'needs cc and git')
class MatissePMIFReservationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory(prefix='matisse-pmif-reservation-')
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.work = Path(cls.tmp.name)
        for patch in sorted((ROOT / 'xnu/patches').glob('*.patch')):
            subprocess.run(['git', 'apply', '--whitespace=nowarn',
                            *['--include=' + p for p in FILES], str(patch)],
                           cwd=cls.work, check=True, capture_output=True)
        cls.source = (cls.work / FILES[0]).read_text()
        cls.header = (cls.work / FILES[1]).read_text()
        source = cls.source
        source = source.replace(function(source, 'sp_rd'),
                                'static uint32_t sp_rd(vm_offset_t b, unsigned o) '
                                '{ return mock_read(b, o); }\n')
        source = source.replace(function(source, 'sp_wr'),
                                'static void sp_wr(vm_offset_t b, unsigned o, uint32_t v) '
                                '{ mock_write(b, o, v); }\n')
        observer = '*(volatile uint32_t *)(sp_obs + off) = cmd;'
        assert source.count(observer) == 1
        source = source.replace(observer, 'mock_observer_write(sp_obs + off, cmd);')
        source = re.sub(r'__asm__ volatile\("(?:dmb oshst|dsb osh)" ::: "memory"\);',
                        '(void)0;', source)
        assert '__asm__' not in source
        headers = {
            'sys/param.h': '',
            'sys/systm.h': 'void delay(unsigned);\n',
            'machine/machine_routines.h': '',
            'IOKit/IOLocks.h': ('IOLock *IOLockAlloc(void);\n'
                               'void IOLockLock(IOLock *);\n'
                               'void IOLockUnlock(IOLock *);\n'),
        }
        for relative, content in headers.items():
            path = cls.work / 'include' / relative
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        path = cls.work / 'reservation.c'
        path.write_text(PREAMBLE + source + HARNESS)
        cls.binary = cls.work / 'reservation'
        subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                        '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
                        '-pthread', '-DARM64_BOARD_CONFIG_SWEET',
                        '-I', str(cls.work / 'include'), '-I', str(cls.work / 'bsd/dev'),
                        str(path), '-o', str(cls.binary)], check=True, capture_output=True)

    def case(self, *args):
        env = dict(os.environ, ASAN_OPTIONS='detect_leaks=0:abort_on_error=1',
                   UBSAN_OPTIONS='halt_on_error=1')
        result = subprocess.run([str(self.binary), *args], capture_output=True,
                                text=True, timeout=45, env=env)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_probe_is_permanent_and_all_legacy_apis_remain_passive(self):
        self.case('reserved')

    def test_pmif_and_fallback_success_publish_one_reusable_init_result(self):
        for scenario in (0, 1, 10):
            with self.subTest(scenario=scenario): self.case('legacy', str(scenario))

    def test_every_init_failure_permanently_excludes_probe_and_retry(self):
        for scenario in range(2, 10):
            with self.subTest(scenario=scenario): self.case('legacy', str(scenario))

    def test_reentrant_callbacks_cannot_reserve_or_initialize_again(self):
        self.case('reentry')

    def test_two_atomic_contenders_have_one_winner(self):
        self.case('race')

    def test_two_probe_contenders_have_one_winner(self):
        self.case('probe_race')

    def test_inflight_success_blocks_both_peer_types_and_publishes_ready(self):
        self.case('inflight_success')

    def test_inflight_failure_blocks_both_peer_types_and_publishes_failure(self):
        self.case('inflight_failure')


if __name__ == '__main__':
    unittest.main()
