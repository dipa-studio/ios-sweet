"""Exercise the real unvalidated, fixed-target PMIF experiment under sanitizers.

This independent lane model checks literal bus addresses, command, sequencing,
finite polling and every callback boundary. It provides no hardware or PMIC
validity evidence and never opens a device.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HARNESS = r'''
#include "mt6983_pmif_probe.h"
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define STA UINT64_C(0x1c0158a8)
#define RDATA UINT64_C(0x1c015894)
#define ACC UINT64_C(0x1c015880)
#define CLR UINT64_C(0x1c0158a4)
#define IDLE UINT32_C(0x8441)
#define WAIT UINT32_C(0x844d)
#define ERR18 (UINT32_C(1) << 18)
#define TRACE_MAX 1600u
#define SCRIPT_MAX 520u

enum kind { CLOCK, READ, WRITE };
enum slot { INITIAL, RESPONSE, FINAL, DATA, NONE };
struct event {
    enum kind kind;
    enum slot slot;
    uint64_t address, time;
    uint32_t value;
    int error;
};
struct model {
    struct mt6983_pmif_probe *session;
    struct mt6983_pmif_probe_io io;
    struct event trace[TRACE_MAX];
    uint32_t status[SCRIPT_MAX], last_status, data;
    unsigned count, status_at, status_count, phase, data_seen;
    unsigned clocks, reads, writes, acc, clear;
    unsigned fail_at, force_at, reenter_at, reentered;
    int fail_raw;
    uint64_t next_time, step, forced_time;
};

static int record(struct model *m, enum kind kind, enum slot slot,
    uint64_t address, uint32_t value)
{
    struct event *e;
    assert(m->count < TRACE_MAX && m->session->attempted);
    /* Publication is forbidden even while the final clock callback runs. */
    assert(!m->session->observed);
    e = &m->trace[m->count++];
    *e = (struct event){kind,slot,address,0,value,0};
    if (m->count == m->reenter_at) {
        struct mt6983_pmif_probe saved = *m->session;
        unsigned count = m->count;
        assert(!m->reentered);
        m->reentered = 1;
        assert(mt6983_pmif_probe_once(m->session,&m->io) ==
            MT6983_PMIF_PROBE_REUSED);
        assert(m->count == count && !memcmp(&saved,m->session,sizeof(saved)));
    }
    if (m->count == m->fail_at) e->error = m->fail_raw;
    return e->error;
}

static int now_us(void *opaque, uint64_t *out)
{
    struct model *m = opaque;
    int error;
    ++m->clocks;
    error = record(m,CLOCK,NONE,0,0);
    if (error) return error;
    *out = m->count == m->force_at ? m->forced_time : m->next_time;
    m->trace[m->count - 1].time = *out;
    assert(m->next_time <= UINT64_MAX - m->step);
    m->next_time += m->step;
    return 0;
}

static int read32(void *opaque, uint64_t address, uint32_t *out)
{
    struct model *m = opaque;
    enum slot slot;
    int error;
    /* Literal independent allowlist: no WDATA, IRQ, MPU or monitor access. */
    assert(address == STA || address == RDATA);
    if (address == RDATA) {
        assert(m->phase == 1 && m->acc == 1 && !m->clear && !m->data_seen);
        assert((m->last_status & 14u) == 12u && !(m->last_status & ERR18));
        slot = DATA;
    } else {
        assert(m->phase <= 2 && !(m->phase == 1 && m->data_seen));
        if (!m->phase) assert(m->status_at == 0);
        slot = !m->phase ? INITIAL : (m->phase == 1 ? RESPONSE : FINAL);
    }
    ++m->reads;
    error = record(m,READ,slot,address,0);
    *out = UINT32_C(0xdeadbeef); /* A failed callback may still touch output. */
    if (error) return error;
    if (slot == DATA) {
        m->data_seen = 1;
        *out = m->data;
    } else {
        assert(m->status_at < m->status_count);
        m->last_status = *out = m->status[m->status_at++];
    }
    m->trace[m->count - 1].value = *out;
    return 0;
}

static int write32(void *opaque, uint64_t address, uint32_t value)
{
    struct model *m = opaque;
    int error;
    assert(address == ACC || address == CLR);
    if (address == ACC) {
        assert(!m->phase && !m->acc && !m->clear && m->status_at == 1);
        assert(value == UINT32_C(0xc90007f4));
        ++m->acc;
    } else {
        assert(m->phase == 1 && m->acc == 1 && m->data_seen && !m->clear);
        assert(value == 1);
        ++m->clear;
    }
    ++m->writes;
    error = record(m,WRITE,NONE,address,value);
    if (error) return error;
    m->phase = address == ACC ? 1 : 2;
    return 0;
}

static void setup(struct mt6983_pmif_probe *s, struct model *m)
{
    memset(s,0,sizeof(*s)); memset(m,0,sizeof(*m));
    m->session = s; m->io = (struct mt6983_pmif_probe_io){m,now_us,read32,write32};
    m->status[0] = IDLE; m->status[1] = WAIT; m->status[2] = IDLE;
    m->status_count = 3; m->data = UINT32_C(0xff7e13a5);
    m->next_time = 100; m->step = 1; m->fail_raw = -71;
}

static int run(struct mt6983_pmif_probe *s, struct model *m)
{
    return mt6983_pmif_probe_once(s,&m->io);
}

static void sticky(struct mt6983_pmif_probe *s, struct model *m)
{
    struct mt6983_pmif_probe saved = *s;
    unsigned count = m->count;
    for (unsigned i = 0; i < 3; ++i) {
        assert(mt6983_pmif_probe_once(s,&m->io) == MT6983_PMIF_PROBE_REUSED);
        assert(mt6983_pmif_probe_once(s,NULL) == MT6983_PMIF_PROBE_REUSED);
        assert(!memcmp(s,&saved,sizeof(saved)) && m->count == count);
    }
}

static int post_clock_passed(const struct model *m, unsigned i)
{
    const struct event *e = &m->trace[i];
    assert(e->kind != CLOCK && i && m->trace[i - 1].kind == CLOCK);
    if (e->error || i + 1 >= m->count) return 0;
    e = &m->trace[i + 1];
    assert(e->kind == CLOCK);
    return !e->error && e->time >= m->trace[i - 1].time &&
        e->time < m->trace[0].time + UINT64_C(100000);
}

static void ledger(const struct mt6983_pmif_probe *s, const struct model *m)
{
    const struct mt6983_pmif_probe_sample *sample[] = {
        &s->initial,&s->response,&s->final,&s->rdata
    };
    unsigned at[4] = {0}, found[4] = {0}, acc = 0, clear = 0;
    uint32_t last_raw[4] = {0};
    assert(s->attempted && s->clock_calls == m->clocks);
    assert(s->read_calls == m->reads && s->write_calls == m->writes);
    assert(m->acc <= 1 && m->clear <= 1);
    for (unsigned i = 0; i < m->count; ++i) {
        const struct event *e = &m->trace[i];
        if (e->kind == READ) {
            assert(e->slot < NONE);
            at[e->slot] = i; found[e->slot] = 1;
            if (!e->error) last_raw[e->slot] = e->value;
        } else if (e->kind == WRITE) {
            if (e->address == ACC) acc = i;
            else { assert(e->address == CLR); clear = i; }
        }
    }
    for (unsigned k = 0; k < 4; ++k) {
        const struct mt6983_pmif_probe_sample *p = sample[k];
        assert(p->value == last_raw[k]);
        assert(p->attempted == (int)found[k] && p->returned == (int)found[k]);
        assert(p->io_ok == (int)(found[k] && !m->trace[at[k]].error));
        assert(p->timely == (int)(found[k] && post_clock_passed(m,at[k])));
    }
    assert(s->acc_attempted == (acc != 0) && s->acc_returned == (acc != 0));
    assert(s->acc_io_ok == (acc != 0 && !m->trace[acc].error));
    assert(s->acc_timely == (acc != 0 && post_clock_passed(m,acc)));
    assert(s->clear_attempted == (clear != 0) && s->clear_returned == (clear != 0));
    assert(s->clear_io_ok == (clear != 0 && !m->trace[clear].error));
    assert(s->clear_timely == (clear != 0 && post_clock_passed(m,clear)));
}

static void observed(struct mt6983_pmif_probe *s, struct model *m)
{
    assert(s->result == MT6983_PMIF_PROBE_OBSERVED && s->result != 0);
    assert(s->observed && s->time_valid && !s->callback_error && !s->failed_address);
    assert(m->acc == 1 && m->clear == 1 && m->phase == 2 && m->data_seen);
    assert(s->rdata.value == m->data && s->deadline_us - s->first_us == 100000);
    assert(s->last_us < s->deadline_us);
    ledger(s,m); sticky(s,m);
}

static uint64_t address_at(unsigned at)
{
    if (at == 1) return 0;
    if (at <= 4) return STA;
    if (at <= 7) return ACC;
    if (at <= 10) return STA;
    if (at <= 13) return RDATA;
    if (at <= 16) return CLR;
    return STA;
}

static void success_trace(void)
{
    static const enum kind kinds[] = {
        CLOCK,CLOCK,READ,CLOCK,CLOCK,WRITE,CLOCK,CLOCK,READ,CLOCK,
        CLOCK,READ,CLOCK,CLOCK,WRITE,CLOCK,CLOCK,READ,CLOCK
    };
    struct mt6983_pmif_probe s; struct model m;
    setup(&s,&m); assert(run(&s,&m) == MT6983_PMIF_PROBE_OBSERVED); observed(&s,&m);
    assert(m.count == 19 && m.clocks == 13 && m.reads == 4 && m.writes == 2);
    assert(s.wait_polls == 1 && s.final_polls == 1 && s.first_us == 100 && s.last_us == 112);
    for (unsigned i = 0; i < 19; ++i) {
        assert(m.trace[i].kind == kinds[i]);
        if (kinds[i] != CLOCK) assert(m.trace[i].address == address_at(i + 1));
    }
}

static void raw_words(void)
{
    static const uint32_t words[] = {0,0xff,0xffffffff,0x80000000,0x12345678};
    struct mt6983_pmif_probe s; struct model m;
    for (unsigned i = 0; i < sizeof(words)/sizeof(words[0]); ++i) {
        setup(&s,&m); m.data = words[i];
        assert(run(&s,&m) == MT6983_PMIF_PROBE_OBSERVED); observed(&s,&m);
        assert(s.rdata.value == words[i]);
    }
}

static void argument_consumption(void)
{
    struct mt6983_pmif_probe s; struct model m;
    assert(mt6983_pmif_probe_once(NULL,NULL) == MT6983_PMIF_PROBE_ARGUMENT);
    for (unsigned which = 0; which < 4; ++which) {
        setup(&s,&m);
        if (which == 1) m.io.now_us = NULL;
        if (which == 2) m.io.read32 = NULL;
        if (which == 3) m.io.write32 = NULL;
        assert(mt6983_pmif_probe_once(&s,which ? &m.io : NULL) == MT6983_PMIF_PROBE_ARGUMENT);
        assert(s.attempted && !s.observed && !m.count && !s.time_valid);
        ledger(&s,&m); sticky(&s,&m);
    }
}

static void callback_failures(void)
{
    struct mt6983_pmif_probe s; struct model m;
    for (unsigned at = 1; at <= 19; ++at) {
        for (unsigned sign = 0; sign < 2; ++sign) {
            setup(&s,&m); m.fail_at = at; m.fail_raw = sign ? 47 : -71;
            assert(run(&s,&m) == MT6983_PMIF_PROBE_IO);
            assert(m.count == at && s.result == MT6983_PMIF_PROBE_IO && !s.observed);
            assert(s.failed_address == address_at(at) && s.callback_error == m.fail_raw);
            ledger(&s,&m); sticky(&s,&m);
        }
    }
}

static void reentry(void)
{
    struct mt6983_pmif_probe s; struct model m;
    for (unsigned at = 1; at <= 19; ++at) {
        setup(&s,&m); m.reenter_at = at;
        assert(run(&s,&m) == MT6983_PMIF_PROBE_OBSERVED); observed(&s,&m);
        assert(m.reentered && m.count == 19);
    }
}

static void deadline(void)
{
    struct mt6983_pmif_probe s; struct model m;
    static const unsigned clocks[] = {2,4,5,7,8,10,11,13,14,16,17,19};
    for (unsigned i = 0; i < sizeof(clocks)/sizeof(clocks[0]); ++i) {
        for (unsigned late = 0; late < 2; ++late) {
            setup(&s,&m); m.force_at = clocks[i]; m.forced_time = 100100 + late;
            assert(run(&s,&m) == MT6983_PMIF_PROBE_TIMEOUT);
            assert(m.count == clocks[i] && !s.observed && !s.callback_error);
            assert(s.failed_address == address_at(clocks[i]));
            ledger(&s,&m); sticky(&s,&m);
        }
    }
}

static void regression(void)
{
    struct mt6983_pmif_probe s; struct model m;
    static const unsigned clocks[] = {2,4,5,7,8,10,11,13,14,16,17,19};
    for (unsigned i = 0; i < sizeof(clocks)/sizeof(clocks[0]); ++i) {
        setup(&s,&m); m.force_at = clocks[i]; m.forced_time = 99;
        assert(run(&s,&m) == MT6983_PMIF_PROBE_TIME);
        assert(m.count == clocks[i] && !s.observed && !s.callback_error);
        assert(s.failed_address == address_at(clocks[i]));
        ledger(&s,&m); sticky(&s,&m);
    }
}

static void overflow(void)
{
    struct mt6983_pmif_probe s; struct model m;
    static const uint64_t times[] = {UINT64_MAX,UINT64_MAX - 99999};
    for (unsigned i = 0; i < 2; ++i) {
        setup(&s,&m); m.next_time = times[i]; m.step = 0;
        assert(run(&s,&m) == MT6983_PMIF_PROBE_TIME);
        assert(m.count == 1 && !s.observed && s.time_valid && !s.deadline_us);
        assert(s.first_us == times[i] && !s.failed_address);
        ledger(&s,&m); sticky(&s,&m);
    }
    setup(&s,&m); m.next_time = UINT64_MAX - 100000; m.step = 0;
    assert(run(&s,&m) == MT6983_PMIF_PROBE_OBSERVED); observed(&s,&m);
    assert(s.deadline_us == UINT64_MAX);
    setup(&s,&m); m.next_time = 0; m.step = 0;
    assert(run(&s,&m) == MT6983_PMIF_PROBE_OBSERVED); observed(&s,&m);
    assert(s.first_us == 0 && s.time_valid);
}

static void initial_health(void)
{
    struct mt6983_pmif_probe s; struct model m;
    static const uint32_t set[] = {ERR18,1u<<17,1u<<11,1u<<12,1u<<13,1u<<14,1u<<5,1u<<4};
    for (unsigned i = 0; i < 18; ++i) {
        setup(&s,&m);
        if (i < 8) m.status[0] |= set[i];
        else if (i < 15) m.status[0] |= (i - 7) << 1;
        else if (i == 15) m.status[0] &= ~1u;
        else if (i == 16) m.status[0] &= ~(1u << 6);
        else m.status[0] &= ~(15u << 7);
        assert(run(&s,&m) == MT6983_PMIF_PROBE_INITIAL);
        assert(m.count == 4 && m.reads == 1 && !m.writes && !s.observed);
        assert(s.failed_address == STA && !s.wait_polls && !s.final_polls);
        ledger(&s,&m); sticky(&s,&m);
    }
}

static void idle_raw_fields(void)
{
    struct mt6983_pmif_probe s; struct model m;
    for (unsigned free = 1; free <= 15; ++free) {
        for (unsigned reserved = 0; reserved < 2; ++reserved) {
            setup(&s,&m);
            m.status[0] = m.status[2] = 0x41u | (free << 7) |
                (reserved ? UINT32_C(0xfff98000) : 0);
            assert(run(&s,&m) == MT6983_PMIF_PROBE_OBSERVED); observed(&s,&m);
            assert(s.initial.value == m.status[0] && s.final.value == m.status[2]);
        }
    }
}

static void wait_states(void)
{
    struct mt6983_pmif_probe s; struct model m;
    for (unsigned state = 0; state < 8; ++state) {
        if (state == 6) continue;
        setup(&s,&m); m.status_count = 4;
        m.status[1] = (IDLE & ~14u) | (state << 1); m.status[2] = WAIT; m.status[3] = IDLE;
        assert(run(&s,&m) == MT6983_PMIF_PROBE_OBSERVED); observed(&s,&m);
        assert(s.wait_polls == 2 && s.response.value == WAIT);
    }
}

static void final_states(void)
{
    struct mt6983_pmif_probe s; struct model m;
    for (unsigned state = 1; state < 8; ++state) {
        setup(&s,&m); m.status_count = 4;
        m.status[2] = (IDLE & ~14u) | (state << 1); m.status[3] = IDLE;
        assert(run(&s,&m) == MT6983_PMIF_PROBE_OBSERVED); observed(&s,&m);
        assert(s.final_polls == 2);
    }
    for (unsigned i = 0; i < 7; ++i) {
        static const uint32_t set[] = {1u<<17,1u<<11,1u<<5,1u<<4};
        setup(&s,&m);
        if (i < 4) m.status[2] |= set[i];
        else if (i == 4) m.status[2] &= ~(1u << 6);
        else if (i == 5) m.status[2] &= ~(15u << 7);
        else m.status[2] |= 15u << 11;
        assert(run(&s,&m) == MT6983_PMIF_PROBE_PROTOCOL);
        assert(m.count == 19 && s.final_polls == 1 && !s.observed && m.clear == 1);
        ledger(&s,&m); sticky(&s,&m);
    }
}

static void status_errors(void)
{
    struct mt6983_pmif_probe s; struct model m;
    for (unsigned stage = 1; stage <= 2; ++stage) {
        for (unsigned state = 0; state < 8; ++state) {
            for (unsigned error = 0; error < 2; ++error) {
                setup(&s,&m); m.status[stage] = (IDLE & ~14u) | (state << 1);
                if (error) m.status[stage] |= ERR18;
                else m.status[stage] &= ~1u;
                assert(run(&s,&m) == MT6983_PMIF_PROBE_PROTOCOL);
                assert(m.count == (stage == 1 ? 10u : 19u) && !s.observed);
                assert(s.failed_address == STA && m.clear == (stage == 2));
                ledger(&s,&m); sticky(&s,&m);
            }
        }
    }
}

static void wait_bound(void)
{
    struct mt6983_pmif_probe s; struct model m;
    setup(&s,&m); m.step = 0; m.status_count = 257;
    for (unsigned i = 1; i < m.status_count; ++i) m.status[i] = 0x8443;
    assert(run(&s,&m) == MT6983_PMIF_PROBE_TIMEOUT);
    assert(s.wait_polls == 256 && !s.final_polls && m.reads == 257 && m.writes == 1);
    assert(m.count == 775 && m.clocks == 517 && !m.data_seen && !m.clear && !s.observed);
    ledger(&s,&m); sticky(&s,&m);
}

static void final_bound(void)
{
    struct mt6983_pmif_probe s; struct model m;
    setup(&s,&m); m.step = 0; m.status_count = 258;
    for (unsigned i = 2; i < m.status_count; ++i) m.status[i] = WAIT;
    assert(run(&s,&m) == MT6983_PMIF_PROBE_TIMEOUT);
    assert(s.wait_polls == 1 && s.final_polls == 256 && m.reads == 259 && m.writes == 2);
    assert(m.count == 784 && m.clocks == 523 && m.data_seen && m.clear == 1 && !s.observed);
    ledger(&s,&m); sticky(&s,&m);
}

static void last_poll_success(void)
{
    struct mt6983_pmif_probe s; struct model m;
    setup(&s,&m); m.step = 0; m.status_count = 513;
    for (unsigned i = 1; i < 256; ++i) m.status[i] = 0x8443;
    m.status[256] = WAIT;
    for (unsigned i = 257; i < 512; ++i) m.status[i] = WAIT;
    m.status[512] = IDLE;
    assert(run(&s,&m) == MT6983_PMIF_PROBE_OBSERVED); observed(&s,&m);
    assert(s.wait_polls == 256 && s.final_polls == 256);
    assert(m.count == 1549 && m.clocks == 1033 && m.reads == 514 && m.writes == 2);
}

static void total_deadline(void)
{
    struct mt6983_pmif_probe s; struct model m;
    setup(&s,&m); m.step = 9000;
    assert(run(&s,&m) == MT6983_PMIF_PROBE_TIMEOUT);
    assert(m.count == 18 + 1 && m.clear == 1 && s.final.io_ok && !s.final.timely && !s.observed);
    assert(s.last_us == 108100 && s.deadline_us == 100100);
    ledger(&s,&m); sticky(&s,&m);
}

static void retained_raw(void)
{
    struct mt6983_pmif_probe s; struct model m;
    /* Late RDATA is retained, explicitly marked untimely, and never cleared. */
    setup(&s,&m); m.force_at = 13; m.forced_time = 100100;
    assert(run(&s,&m) == MT6983_PMIF_PROBE_TIMEOUT);
    assert(s.rdata.value == m.data && s.rdata.io_ok && !s.rdata.timely && !m.clear);
    ledger(&s,&m); sticky(&s,&m);
    /* A second failed poll retains prior raw but resets attempt flags. */
    setup(&s,&m); m.status[1] = 0x8443; m.fail_at = 12;
    assert(run(&s,&m) == MT6983_PMIF_PROBE_IO);
    assert(s.wait_polls == 2 && s.response.value == 0x8443 && s.response.returned);
    assert(!s.response.io_ok && !s.response.timely && !m.clear && !m.data_seen);
    ledger(&s,&m); sticky(&s,&m);
    /* A failed pre-poll clock preserves the previous actual attempt flags. */
    setup(&s,&m); m.status[1] = 0x8443; m.fail_at = 11;
    assert(run(&s,&m) == MT6983_PMIF_PROBE_IO);
    assert(s.wait_polls == 2 && s.response.value == 0x8443 && s.response.timely);
    ledger(&s,&m); sticky(&s,&m);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
#define CASE(name) if (!strcmp(argv[1],#name)) { name(); puts("PASS"); return 0; }
    CASE(success_trace) CASE(raw_words) CASE(argument_consumption)
    CASE(callback_failures) CASE(reentry) CASE(deadline) CASE(regression)
    CASE(overflow) CASE(initial_health) CASE(idle_raw_fields) CASE(wait_states)
    CASE(final_states) CASE(status_errors) CASE(wait_bound) CASE(final_bound)
    CASE(last_poll_success) CASE(total_deadline) CASE(retained_raw)
    return 2;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class PMIFProbeActualCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='mt6983-pmif-probe-')
        workspace = Path(cls.temp.name)
        (workspace / 'harness.c').write_text(HARNESS)
        cls.bin = workspace / 'probe'
        process = subprocess.run([
            'cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
            '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
            '-I', str(ROOT / 'xnu/wireless'), str(workspace / 'harness.c'),
            str(ROOT / 'xnu/wireless/mt6983_pmif_probe.c'), '-o', str(cls.bin),
        ], capture_output=True, text=True)
        if process.returncode:
            cls.temp.cleanup()
            raise RuntimeError(process.stdout + process.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def case(self, name):
        process = subprocess.run(
            [str(self.bin), name], capture_output=True, text=True, timeout=10,
        )
        self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
        self.assertEqual(process.stdout.strip(), 'PASS')

    def test_fixed_command_exact_sequence_and_delayed_observed(self): self.case('success_trace')
    def test_full_raw_words_including_ff_are_only_observations(self): self.case('raw_words')
    def test_any_nonnull_attempt_consumes_object_even_bad_arguments(self): self.case('argument_consumption')
    def test_every_callback_failure_stops_without_retry_or_cleanup(self): self.case('callback_failures')
    def test_reentry_at_each_callback_leaves_ledger_unchanged(self): self.case('reentry')
    def test_equal_or_exceeded_deadline_at_each_clock_boundary(self): self.case('deadline')
    def test_regression_at_each_clock_boundary(self): self.case('regression')
    def test_overflow_exact_max_boundary_and_zero_time(self): self.case('overflow')
    def test_initial_error_queue_and_state_rejections_write_nothing(self): self.case('initial_health')
    def test_qfree_all_nonzero_depths_done_and_reserved_are_raw(self): self.case('idle_raw_fields')
    def test_wait_all_other_states_are_bounded_intermediate_samples(self): self.case('wait_states')
    def test_final_all_states_and_bad_idle_queue_rejection(self): self.case('final_states')
    def test_bit18_and_disabled_at_each_state_in_both_polls(self): self.case('status_errors')
    def test_wait_256_bound_even_with_stalled_clock(self): self.case('wait_bound')
    def test_final_256_bound_even_with_stalled_clock(self): self.case('final_bound')
    def test_last_allowed_poll_success_has_finite_callback_bound(self): self.case('last_poll_success')
    def test_deadline_is_total_and_not_restarted_between_phases(self): self.case('total_deadline')
    def test_late_and_previous_raw_words_have_accurate_attempt_flags(self): self.case('retained_raw')


if __name__ == '__main__':
    unittest.main()
