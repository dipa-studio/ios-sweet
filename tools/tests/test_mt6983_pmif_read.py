"""Exercise the real PMIF C core against a bounded, independent lane model.

The model supplies explicit ownership/error evidence; it does not emulate PMIC
electrical behavior or access a device. Every callback observes the caller's
unpublished output, and every injected failure must stop at that callback.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HARNESS = r'''
#include "mt6983_pmif_read.h"
#include <assert.h>
#include <limits.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

#define SENTINEL 0xa5u
#define TRACE_MAX 4096u
#define SCRIPT_MAX 520u
#define LEASE UINT64_C(0x12345678)
#define ERR18 (UINT32_C(1) << 18)

enum kind { CLOCK, ATTEST, READ, WRITE, VALIDATE };
struct event {
    enum kind kind;
    uint64_t address;
    uint32_t value;
    enum mt6983_pmif_stage stage;
};
struct model {
    struct mt6983_pmif *session;
    uint8_t *output;
    struct event trace[TRACE_MAX];
    unsigned count, status_count, status_at, target, address;
    uint32_t status[SCRIPT_MAX], last_status, data;
    unsigned reads, writes, acc, clear, attest, validate, clocks;
    unsigned phase, data_read, before_clear, reenter_at, reentered;
    unsigned fail_at, proof_at, proof_mode, proof_bit, force_clock_at;
    int fail_raw;
    uint64_t next_time, step, forced_time, lease;
};

static uint64_t context_at(unsigned event)
{
    if (event <= 4) return 0;
    if (event <= 10) return MT6983_PMIF_SWINF2_STA;
    if (event <= 13) return MT6983_PMIF_SWINF2_ACC;
    if (event <= 19) return MT6983_PMIF_SWINF2_STA;
    if (event <= 22) return MT6983_PMIF_SWINF2_RDATA;
    if (event <= 25) return MT6983_PMIF_SWINF2_STA;
    if (event <= 28) return MT6983_PMIF_SWINF2_VLD_CLR;
    return MT6983_PMIF_SWINF2_STA;
}

static int record(struct model *m, enum kind kind, uint64_t address,
    uint32_t value, enum mt6983_pmif_stage stage)
{
    assert(m->count < TRACE_MAX);
    assert(m->output && *m->output == SENTINEL);
    m->trace[m->count++] = (struct event){kind,address,value,stage};
    if (m->count == m->reenter_at) {
        uint8_t inner = 0x69;
        unsigned count = m->count;
        assert(!m->reentered);
        m->reentered = 1;
        assert(mt6983_pmif_read8(m->session,9,0x07f4,&inner) == MT6983_PMIF_STATE);
        assert(inner == 0x69 && m->count == count);
    }
    return m->count == m->fail_at ? m->fail_raw : 0;
}

static void give_proof(struct model *m, struct mt6983_pmif_proof *p)
{
    if (m->count == m->proof_at && m->proof_mode == 7) return;
    *p = (struct mt6983_pmif_proof){0xf,0xf,m->lease};
    if (m->count != m->proof_at) return;
    switch (m->proof_mode) {
    case 1: p->known &= ~(1u << m->proof_bit); break;
    case 2: p->satisfied &= ~(1u << m->proof_bit); break;
    case 3: p->known |= 0x10u; break;
    case 4: p->satisfied |= 0x10u; break;
    case 5: p->lease = 0; break;
    case 6: ++p->lease; break;
    default: assert(0);
    }
}

static int now_us(void *opaque, uint64_t *out)
{
    struct model *m = opaque;
    int error;
    ++m->clocks;
    error = record(m,CLOCK,0,0,MT6983_PMIF_INITIAL_IDLE);
    if (error) return error;
    if (m->count == m->force_clock_at) *out = m->forced_time;
    else *out = m->next_time;
    assert(m->next_time <= UINT64_MAX - m->step);
    m->next_time += m->step;
    return 0;
}

static int attest(void *opaque, unsigned target, unsigned address,
    uint64_t deadline, struct mt6983_pmif_proof *proof)
{
    struct model *m = opaque;
    int error;
    assert(target == m->target && address == m->address);
    assert(!m->phase && !m->acc && !m->clear);
    assert(deadline == m->session->deadline_us);
    ++m->attest;
    error = record(m,ATTEST,0,0,MT6983_PMIF_INITIAL_IDLE);
    if (error) return error;
    give_proof(m,proof);
    return 0;
}

static int read32(void *opaque, uint64_t address, uint32_t *out)
{
    struct model *m = opaque;
    int error;
    assert(address == MT6983_PMIF_SWINF2_STA ||
        address == MT6983_PMIF_SWINF2_RDATA);
    ++m->reads;
    error = record(m,READ,address,0,MT6983_PMIF_INITIAL_IDLE);
    if (error) return error;
    if (address == MT6983_PMIF_SWINF2_RDATA) {
        assert(m->phase == 1 && m->acc == 1 && !m->data_read && !m->clear);
        assert((m->last_status & 14u) == 12u && !(m->last_status & ERR18));
        m->data_read = 1;
        *out = m->data;
    } else {
        assert(m->status_at < m->status_count);
        /* After RDATA there is no extra STA read before VLD_CLR. */
        assert(!(m->phase == 1 && m->data_read));
        m->last_status = *out = m->status[m->status_at++];
    }
    return 0;
}

static int write32(void *opaque, uint64_t address, uint32_t value)
{
    struct model *m = opaque;
    int error;
    assert(address == MT6983_PMIF_SWINF2_ACC ||
        address == MT6983_PMIF_SWINF2_VLD_CLR);
    if (address == MT6983_PMIF_SWINF2_ACC) {
        assert(!m->phase && !m->acc && !m->clear && m->attest == 1);
        assert(m->status_at == 1 && (m->last_status & 14u) == 0);
        assert(value == (UINT32_C(0xc0000000) | (m->target << 24) | m->address));
        ++m->acc;
    } else {
        assert(m->phase == 1 && m->acc == 1 && m->data_read);
        assert(m->before_clear && !m->clear && value == 1);
        ++m->clear;
    }
    ++m->writes;
    error = record(m,WRITE,address,value,MT6983_PMIF_INITIAL_IDLE);
    if (error) return error;
    m->phase = address == MT6983_PMIF_SWINF2_ACC ? 1 : 2;
    return 0;
}

static int validate(void *opaque, enum mt6983_pmif_stage stage, uint32_t status,
    uint64_t deadline, struct mt6983_pmif_proof *proof)
{
    struct model *m = opaque;
    int error;
    assert(deadline == m->session->deadline_us);
    assert(m->session->status_valid && m->session->last_status == status);
    assert(status == m->last_status && !(status & ERR18));
    if (stage == MT6983_PMIF_INITIAL_IDLE) assert(!m->phase && !m->acc);
    else if (stage == MT6983_PMIF_WAIT_DATA) assert(m->phase == 1 && !m->data_read);
    else if (stage == MT6983_PMIF_BEFORE_CLEAR) {
        assert(m->phase == 1 && m->data_read && !m->clear && !m->before_clear);
    } else {
        assert(stage == MT6983_PMIF_FINAL_IDLE && m->phase == 2 && m->clear == 1);
    }
    ++m->validate;
    error = record(m,VALIDATE,MT6983_PMIF_SWINF2_STA,status,stage);
    if (error) return error;
    give_proof(m,proof);
    if (stage == MT6983_PMIF_BEFORE_CLEAR) m->before_clear = 1;
    return 0;
}

static void reset_model(struct model *m, struct mt6983_pmif *s, uint8_t *out,
    unsigned target, unsigned address, uint64_t time)
{
    memset(m,0,sizeof(*m));
    m->session = s; m->output = out; m->target = target; m->address = address;
    m->next_time = time; m->step = 1; m->lease = LEASE;
    m->data = 0x7e135a; m->status[0] = 0; m->status[1] = 12; m->status[2] = 0;
    m->status_count = 3; m->fail_raw = -71; *out = SENTINEL;
}

static void setup(struct mt6983_pmif *s, struct model *m, uint8_t *out)
{
    struct mt6983_pmif_io io;
    struct mt6983_pmif_limits limits = {1000,4,256};
    memset(s,0,sizeof(*s));
    reset_model(m,s,out,4,0x1bcd,10);
    io = (struct mt6983_pmif_io){m,now_us,read32,write32,attest,validate};
    assert(mt6983_pmif_open(s,&io,0x7f,&limits) == MT6983_PMIF_OK);
    assert(!m->count);
}

static int run(struct mt6983_pmif *s, struct model *m)
{
    return mt6983_pmif_read8(s,m->target,m->address,m->output);
}

static void success_state(struct mt6983_pmif *s, struct model *m)
{
    assert(*m->output == 0x5a && !s->poisoned && !s->busy && s->active);
    assert(s->command_attempted && s->clear_attempted && s->data_observed);
    assert(s->status_valid && s->last_status == m->status[m->status_count - 1]);
    assert(!s->last_error && !s->callback_error && !s->failed_address);
    assert(m->acc == 1 && m->clear == 1 && m->writes == 2 && m->phase == 2);
    assert(m->status_at == m->status_count && s->callbacks == m->count);
}

static void failure_state(struct mt6983_pmif *s, struct model *m,
    int result, int raw, uint64_t address)
{
    assert(*m->output == SENTINEL && s->poisoned && !s->busy && s->active);
    assert(s->last_error == result && s->callback_error == raw);
    assert(s->failed_address == address && s->callbacks == m->count);
    assert(s->command_attempted == (m->acc != 0));
    assert(s->clear_attempted == (m->clear != 0));
    assert(m->acc <= 1 && m->clear <= 1);
}

static void sticky(struct mt6983_pmif *s, struct model *m)
{
    struct mt6983_pmif saved = *s;
    uint8_t second = SENTINEL;
    unsigned count = m->count;
    for (unsigned i = 0; i < 3; ++i) {
        assert(mt6983_pmif_read8(s,4,0x1bcd,&second) == MT6983_PMIF_POISONED);
        assert(mt6983_pmif_read8(s,9,0x07f4,&second) == MT6983_PMIF_POISONED);
        assert(mt6983_pmif_read8(s,4,0x1f2b,&second) == MT6983_PMIF_ARGUMENT);
        assert(mt6983_pmif_read8(s,9,0x07f5,&second) == MT6983_PMIF_ARGUMENT);
        assert(mt6983_pmif_open(s,&s->io,0x7f,&s->limits) == MT6983_PMIF_STATE);
        assert(second == SENTINEL && m->count == count);
        assert(!memcmp(s,&saved,sizeof(*s)));
    }
}

static void success_trace(void)
{
    static const enum kind expected[] = {
        CLOCK,CLOCK,ATTEST,CLOCK,CLOCK,READ,CLOCK,CLOCK,VALIDATE,CLOCK,
        CLOCK,WRITE,CLOCK,CLOCK,READ,CLOCK,CLOCK,VALIDATE,CLOCK,
        CLOCK,READ,CLOCK,CLOCK,VALIDATE,CLOCK,CLOCK,WRITE,CLOCK,
        CLOCK,READ,CLOCK,CLOCK,VALIDATE,CLOCK
    };
    struct mt6983_pmif s; struct model m; uint8_t out;
    setup(&s,&m,&out);
    assert(run(&s,&m) == 0); success_state(&s,&m);
    assert(m.count == 34 && m.clocks == 23 && m.reads == 4 && m.validate == 4);
    assert(s.polls == 3 && s.lease == LEASE);
    for (unsigned i = 0; i < 34; ++i) {
        assert(m.trace[i].kind == expected[i]);
        if (expected[i] == READ || expected[i] == WRITE || expected[i] == VALIDATE)
            assert(m.trace[i].address == context_at(i + 1));
    }
    assert(m.trace[8].stage == MT6983_PMIF_INITIAL_IDLE);
    assert(m.trace[17].stage == MT6983_PMIF_WAIT_DATA);
    assert(m.trace[23].stage == MT6983_PMIF_BEFORE_CLEAR);
    assert(m.trace[32].stage == MT6983_PMIF_FINAL_IDLE);
}

static void success_reuse(void)
{
    struct mt6983_pmif s; struct model m; uint8_t out;
    setup(&s,&m,&out);
    for (unsigned i = 0; i < 4; ++i) {
        uint64_t time = m.next_time;
        reset_model(&m,&s,&out,i % 2 ? 9 : 4,i % 2 ? 0x07f4 : 0x1bcd,time);
        assert(run(&s,&m) == 0); success_state(&s,&m);
        assert(m.count == 34 && s.polls == 3);
    }
}

static void open_contract(void)
{
    struct mt6983_pmif s, fresh = {0}; struct model m; uint8_t out;
    struct mt6983_pmif_io io;
    struct mt6983_pmif_limits limits;
    setup(&s,&m,&out); io = s.io; limits = s.limits;
    assert(mt6983_pmif_open(NULL,&io,0x7f,&limits) == MT6983_PMIF_ARGUMENT);
    assert(mt6983_pmif_open(&fresh,NULL,0x7f,&limits) == MT6983_PMIF_ARGUMENT);
    assert(mt6983_pmif_open(&fresh,&io,0x7f,NULL) == MT6983_PMIF_ARGUMENT);
    for (unsigned i = 0; i < 5; ++i) {
        struct mt6983_pmif_io bad = io;
        if (i == 0) bad.now_us = NULL;
        if (i == 1) bad.read32 = NULL;
        if (i == 2) bad.write32 = NULL;
        if (i == 3) bad.attest = NULL;
        if (i == 4) bad.validate = NULL;
        assert(mt6983_pmif_open(&fresh,&bad,0x7f,&limits) == MT6983_PMIF_ARGUMENT);
    }
    for (unsigned i = 0; i < 5; ++i) {
        struct mt6983_pmif_limits bad = limits;
        if (i == 0) bad.timeout_us = 0;
        if (i == 1) bad.max_polls = 0;
        if (i == 2) bad.max_polls = 257;
        if (i == 3) bad.max_callbacks = 0;
        if (i == 4) bad.max_callbacks = 4097;
        assert(mt6983_pmif_open(&fresh,&io,0x7f,&bad) == MT6983_PMIF_ARGUMENT);
    }
    for (unsigned bit = 0; bit < 7; ++bit)
        assert(mt6983_pmif_open(&fresh,&io,0x7f ^ (1u << bit),&limits) == MT6983_PMIF_PREREQUISITE);
    assert(mt6983_pmif_open(&fresh,&io,0xff,&limits) == MT6983_PMIF_PREREQUISITE);
    assert(!fresh.active && !fresh.poisoned && !m.count);
    assert(mt6983_pmif_open(&s,&io,0x7f,&limits) == MT6983_PMIF_STATE);
    fresh.poisoned = 1;
    assert(mt6983_pmif_open(&fresh,&io,0x7f,&limits) == MT6983_PMIF_STATE);
    fresh.poisoned = 0; limits.max_polls = 256; limits.max_callbacks = 4096;
    assert(mt6983_pmif_open(&fresh,&io,0x7f,&limits) == 0 && !m.count);
}

static int allowed(unsigned target, unsigned address)
{
    static const unsigned sid4[] = {0x1bcd,0x1f2c,0x1bd1,0x1d07,0x1b3f,0x1d0b};
    if (target == 9) return address == 0x07f4;
    if (target == 4)
        for (unsigned i = 0; i < 6; ++i) if (address == sid4[i]) return 1;
    return 0;
}

static void exact_allowlist(void)
{
    static const unsigned addresses[] = {0x1bcd,0x1f2c,0x1bd1,0x1d07,0x1b3f,0x1d0b,0x07f4,0x1f2b,0x1f88};
    static const unsigned targets[] = {0,3,4,5,8,9,10,UINT_MAX};
    for (unsigned ti = 0; ti < sizeof(targets)/sizeof(targets[0]); ++ti)
        for (unsigned ai = 0; ai < sizeof(addresses)/sizeof(addresses[0]); ++ai)
            for (int delta = -1; delta <= 1; ++delta) {
                struct mt6983_pmif s, saved; struct model m; uint8_t out;
                unsigned address = addresses[ai] + delta;
                setup(&s,&m,&out); m.target = targets[ti]; m.address = address; saved = s;
                if (allowed(m.target,m.address)) {
                    assert(run(&s,&m) == 0); success_state(&s,&m);
                } else {
                    assert(run(&s,&m) == MT6983_PMIF_ARGUMENT);
                    assert(!m.count && out == SENTINEL && !memcmp(&s,&saved,sizeof(s)));
                }
            }
}

static void invalid_arguments(void)
{
    static const unsigned bad[] = {0,0xffff,0x10000,UINT_MAX};
    struct mt6983_pmif s, saved; struct model m; uint8_t out;
    setup(&s,&m,&out); saved = s;
    assert(mt6983_pmif_read8(NULL,4,0x1bcd,&out) == MT6983_PMIF_ARGUMENT);
    assert(mt6983_pmif_read8(&s,4,0x1bcd,NULL) == MT6983_PMIF_ARGUMENT);
    for (unsigned i = 0; i < sizeof(bad)/sizeof(bad[0]); ++i)
        assert(mt6983_pmif_read8(&s,4,bad[i],&out) == MT6983_PMIF_ARGUMENT);
    assert(!m.count && out == SENTINEL && !memcmp(&s,&saved,sizeof(s)));
    s.active = 0;
    assert(run(&s,&m) == MT6983_PMIF_STATE && !m.count && !s.poisoned);
    s.active = 1; s.busy = 1;
    assert(run(&s,&m) == MT6983_PMIF_STATE && !m.count && !s.poisoned);
}

static void initial_nonidle(void)
{
    for (unsigned state = 1; state < 8; ++state) {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); m.status[0] = state << 1;
        assert(run(&s,&m) == MT6983_PMIF_STATE);
        failure_state(&s,&m,MT6983_PMIF_STATE,0,MT6983_PMIF_SWINF2_STA);
        assert(m.count == 10 && m.status_at == 1 && !m.acc && !m.clear);
        assert(s.status_valid && s.last_status == state << 1);
        sticky(&s,&m);
    }
}

static void wait_poll_bounds(void)
{
    for (unsigned max = 1; max <= 256; max = max == 1 ? 4 : 256) {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); s.limits.max_polls = max; s.limits.max_callbacks = 4096;
        m.step = 0; m.status_count = max + 1;
        for (unsigned i = 1; i <= max; ++i) m.status[i] = 2;
        assert(run(&s,&m) == MT6983_PMIF_TIMEOUT);
        failure_state(&s,&m,MT6983_PMIF_TIMEOUT,0,MT6983_PMIF_SWINF2_STA);
        assert(s.polls == max + 1 && m.status_at == max + 1);
        assert(m.acc == 1 && !m.clear && !m.data_read && !s.data_observed);
        sticky(&s,&m);
        if (max == 256) break;
    }
}

static void final_poll_bounds(void)
{
    for (unsigned max = 1; max <= 256; max = max == 1 ? 4 : 256) {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); s.limits.max_polls = max; s.limits.max_callbacks = 4096;
        m.step = 0; m.status_count = max + 2;
        for (unsigned i = 2; i < m.status_count; ++i) m.status[i] = 12;
        assert(run(&s,&m) == MT6983_PMIF_TIMEOUT);
        failure_state(&s,&m,MT6983_PMIF_TIMEOUT,0,MT6983_PMIF_SWINF2_STA);
        assert(s.polls == max + 2 && m.status_at == max + 2);
        assert(m.acc == 1 && m.clear == 1 && s.data_observed);
        sticky(&s,&m);
        if (max == 256) break;
    }
}

static void eventual_completion(void)
{
    struct mt6983_pmif s; struct model m; uint8_t out;
    setup(&s,&m,&out); s.limits.max_polls = 4;
    m.status_count = 9;
    m.status[0] = 0; m.status[1] = 0; m.status[2] = 2; m.status[3] = 4;
    m.status[4] = 12; m.status[5] = 12; m.status[6] = 10; m.status[7] = 2;
    m.status[8] = 0x80000001u; /* Non-FSM bits are passed to the external proof. */
    assert(run(&s,&m) == 0); success_state(&s,&m);
    assert(m.acc == 1 && m.clear == 1 && s.polls == 9 && m.validate == 10);
}

static void callback_faults(void)
{
    for (unsigned event = 1; event <= 34; ++event) {
        struct mt6983_pmif s; struct model m; uint8_t out;
        int result = event == 3 ? MT6983_PMIF_PREREQUISITE : MT6983_PMIF_IO;
        setup(&s,&m,&out); m.fail_at = event; m.fail_raw = event % 2 ? -71 : 71;
        assert(run(&s,&m) == result);
        failure_state(&s,&m,result,m.fail_raw,context_at(event));
        assert(m.count == event && m.acc == (event >= 12) && m.clear == (event >= 27));
        assert(s.data_observed == (event >= 23));
        assert(s.status_valid == (event >= 8));
        if (event >= 8) assert(s.last_status == (event >= 32 ? 0u : event >= 17 ? 12u : 0u));
        sticky(&s,&m);
    }
}

static void proof_bits(void)
{
    static const unsigned events[] = {3,9,18,24,33};
    for (unsigned i = 0; i < 5; ++i)
        for (unsigned mode = 1; mode <= 2; ++mode)
            for (unsigned bit = 0; bit < 4; ++bit) {
                struct mt6983_pmif s; struct model m; uint8_t out;
                setup(&s,&m,&out); m.proof_at = events[i]; m.proof_mode = mode; m.proof_bit = bit;
                assert(run(&s,&m) == MT6983_PMIF_PREREQUISITE);
                failure_state(&s,&m,MT6983_PMIF_PREREQUISITE,0,MT6983_PMIF_SWINF2_STA);
                assert(m.count == events[i] && m.acc == (i >= 2) && m.clear == (i == 4));
                sticky(&s,&m);
            }
}

static void proof_shape(void)
{
    static const unsigned events[] = {3,9,18,24,33};
    static const unsigned modes[] = {3,4,5,7};
    for (unsigned i = 0; i < 5; ++i)
        for (unsigned j = 0; j < 4; ++j) {
            struct mt6983_pmif s; struct model m; uint8_t out;
            setup(&s,&m,&out); m.proof_at = events[i]; m.proof_mode = modes[j];
            assert(run(&s,&m) == MT6983_PMIF_PREREQUISITE);
            failure_state(&s,&m,MT6983_PMIF_PREREQUISITE,0,MT6983_PMIF_SWINF2_STA);
            assert(m.count == events[i]); sticky(&s,&m);
        }
}

static void lease_continuity(void)
{
    static const unsigned events[] = {9,18,24,33};
    for (unsigned i = 0; i < 4; ++i) {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); m.proof_at = events[i]; m.proof_mode = 6;
        assert(run(&s,&m) == MT6983_PMIF_PREREQUISITE);
        failure_state(&s,&m,MT6983_PMIF_PREREQUISITE,0,MT6983_PMIF_SWINF2_STA);
        assert(m.count == events[i] && s.lease == LEASE); sticky(&s,&m);
    }
    {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); assert(run(&s,&m) == 0);
        reset_model(&m,&s,&out,9,0x07f4,m.next_time); ++m.lease;
        assert(run(&s,&m) == MT6983_PMIF_PREREQUISITE);
        failure_state(&s,&m,MT6983_PMIF_PREREQUISITE,0,MT6983_PMIF_SWINF2_STA);
        assert(m.count == 3 && !m.acc && !s.status_valid && !s.last_status);
        sticky(&s,&m);
    }
}

static void error_bit18(void)
{
    assert(MT6983_PMIF_SWINF2_ERROR == ERR18);
    for (unsigned stage = 0; stage < 3; ++stage)
        for (unsigned state = 0; state < 8; ++state) {
            struct mt6983_pmif s; struct model m; uint8_t out;
            setup(&s,&m,&out); m.status[stage] = ERR18 | (state << 1);
            assert(run(&s,&m) == MT6983_PMIF_PROTOCOL);
            failure_state(&s,&m,MT6983_PMIF_PROTOCOL,0,MT6983_PMIF_SWINF2_STA);
            assert(m.count == (stage == 0 ? 7u : stage == 1 ? 16u : 31u));
            assert(s.status_valid && s.last_status == m.status[stage]);
            assert(m.validate == (stage == 0 ? 0u : stage == 1 ? 1u : 3u));
            assert(m.acc == (stage != 0) && m.clear == (stage == 2));
            sticky(&s,&m);
        }
}

static void callback_budget(void)
{
    for (unsigned budget = 1; budget <= 35; ++budget) {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); s.limits.max_callbacks = budget;
        if (budget >= 34) {
            assert(run(&s,&m) == 0); success_state(&s,&m); assert(m.count == 34);
        } else {
            unsigned count = 1 + 3 * ((budget - 1) / 3);
            assert(run(&s,&m) == MT6983_PMIF_BUDGET);
            failure_state(&s,&m,MT6983_PMIF_BUDGET,0,context_at(count + 1));
            assert(m.count == count && m.count <= budget);
            assert(m.acc == (count >= 13) && m.clear == (count >= 28));
            sticky(&s,&m);
        }
    }
}

static int is_clock(unsigned event)
{
    static const unsigned clocks[] = {1,2,4,5,7,8,10,11,13,14,16,17,19,20,22,23,25,26,28,29,31,32,34};
    for (unsigned i = 0; i < sizeof(clocks)/sizeof(clocks[0]); ++i)
        if (clocks[i] == event) return 1;
    return 0;
}

static void clock_regression(void)
{
    for (unsigned event = 2; event <= 34; ++event) if (is_clock(event)) {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); m.force_clock_at = event; m.forced_time = 0;
        assert(run(&s,&m) == MT6983_PMIF_TIME);
        failure_state(&s,&m,MT6983_PMIF_TIME,0,context_at(event));
        assert(m.count == event); sticky(&s,&m);
    }
}

static void clock_deadline(void)
{
    for (unsigned event = 2; event <= 34; ++event) if (is_clock(event))
        for (unsigned beyond = 0; beyond < 2; ++beyond) {
            struct mt6983_pmif s; struct model m; uint8_t out;
            setup(&s,&m,&out); m.force_clock_at = event; m.forced_time = 1010 + beyond;
            assert(run(&s,&m) == MT6983_PMIF_TIMEOUT);
            failure_state(&s,&m,MT6983_PMIF_TIMEOUT,0,context_at(event));
            assert(m.count == event); sticky(&s,&m);
        }
    {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); m.force_clock_at = 34; m.forced_time = 1009;
        assert(run(&s,&m) == 0); success_state(&s,&m);
    }
}

static void clock_overflow(void)
{
    struct mt6983_pmif s; struct model m; uint8_t out;
    setup(&s,&m,&out); m.next_time = UINT64_MAX - 999; m.step = 0;
    assert(run(&s,&m) == MT6983_PMIF_TIME);
    failure_state(&s,&m,MT6983_PMIF_TIME,0,0);
    assert(m.count == 1 && !s.time_valid && !s.status_valid); sticky(&s,&m);
    setup(&s,&m,&out); m.next_time = UINT64_MAX - 1000; m.step = 0;
    assert(run(&s,&m) == 0); success_state(&s,&m);
    assert(s.deadline_us == UINT64_MAX);
    setup(&s,&m,&out); s.limits.timeout_us = 1; m.step = 0;
    assert(run(&s,&m) == 0); success_state(&s,&m);
    setup(&s,&m,&out); s.limits.timeout_us = 1;
    assert(run(&s,&m) == MT6983_PMIF_TIMEOUT && m.count == 2);
    failure_state(&s,&m,MT6983_PMIF_TIMEOUT,0,0);
}

static void cross_transaction_time(void)
{
    struct mt6983_pmif s; struct model m; uint8_t out; uint64_t last;
    setup(&s,&m,&out); assert(run(&s,&m) == 0); last = s.last_us;
    reset_model(&m,&s,&out,9,0x07f4,last); m.step = 0;
    assert(run(&s,&m) == 0); success_state(&s,&m); assert(s.last_us == last);
    reset_model(&m,&s,&out,4,0x1bcd,last - 1);
    assert(run(&s,&m) == MT6983_PMIF_TIME);
    failure_state(&s,&m,MT6983_PMIF_TIME,0,0);
    assert(m.count == 1 && !s.command_attempted && !s.status_valid && !s.last_status);
    sticky(&s,&m);
}

static void reentrancy(void)
{
    for (unsigned event = 1; event <= 34; ++event) {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); m.reenter_at = event;
        assert(run(&s,&m) == 0); success_state(&s,&m);
        assert(m.reentered && m.count == 34);
    }
}

static void status_validity(void)
{
    static const unsigned events[] = {1,3,6,7,15,16,21,22,30,31};
    for (unsigned i = 0; i < sizeof(events)/sizeof(events[0]); ++i) {
        struct mt6983_pmif s; struct model m; uint8_t out;
        unsigned event = events[i];
        setup(&s,&m,&out); m.fail_at = event;
        assert(run(&s,&m) < 0);
        assert(s.status_valid == (event > 7));
        assert(s.last_status == (event > 16 ? 12u : 0u));
    }
    {
        struct mt6983_pmif s; struct model m; uint8_t out;
        setup(&s,&m,&out); m.status[2] = 0x200;
        assert(run(&s,&m) == 0 && s.last_status == 0x200 && s.status_valid);
        reset_model(&m,&s,&out,9,0x07f4,m.next_time); m.fail_at = 1;
        assert(run(&s,&m) == MT6983_PMIF_IO);
        assert(!s.status_valid && !s.last_status && !s.data_observed);
        assert(!s.command_attempted && !s.clear_attempted); sticky(&s,&m);
    }
}

static void stalled_clock_budget(void)
{
    struct mt6983_pmif s; struct model m; uint8_t out;
    setup(&s,&m,&out); s.limits.max_polls = 256; s.limits.max_callbacks = 25;
    m.step = 0; m.status_count = 257;
    for (unsigned i = 1; i < m.status_count; ++i) m.status[i] = 2;
    assert(run(&s,&m) == MT6983_PMIF_BUDGET);
    failure_state(&s,&m,MT6983_PMIF_BUDGET,0,MT6983_PMIF_SWINF2_STA);
    assert(m.count == 25 && m.acc == 1 && !m.clear && !m.data_read);
    sticky(&s,&m);
}

int main(int argc, char **argv)
{
    assert(argc == 2);
#define CASE(name) if (!strcmp(argv[1],#name)) { name(); puts("PASS"); return 0; }
    CASE(success_trace) CASE(success_reuse) CASE(open_contract) CASE(exact_allowlist)
    CASE(invalid_arguments) CASE(initial_nonidle) CASE(wait_poll_bounds)
    CASE(final_poll_bounds) CASE(eventual_completion) CASE(callback_faults)
    CASE(proof_bits) CASE(proof_shape) CASE(lease_continuity) CASE(error_bit18)
    CASE(callback_budget) CASE(clock_regression) CASE(clock_deadline)
    CASE(clock_overflow) CASE(cross_transaction_time) CASE(reentrancy)
    CASE(status_validity) CASE(stalled_clock_budget)
    return 2;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class PMIFActualCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='mt6983-pmif-')
        workspace = Path(cls.temp.name)
        (workspace / 'harness.c').write_text(HARNESS)
        cls.bin = workspace / 'pmif'
        command = [
            'cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
            '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
            '-I', str(ROOT / 'xnu/wireless'), str(workspace / 'harness.c'),
            str(ROOT / 'xnu/wireless/mt6983_pmif_read.c'), '-o', str(cls.bin),
        ]
        process = subprocess.run(command, capture_output=True, text=True)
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

    def test_success_exact_trace_and_delayed_publication(self): self.case('success_trace')
    def test_successful_session_can_read_both_targets(self): self.case('success_reuse')
    def test_open_requires_all_callbacks_proofs_and_valid_limits(self): self.case('open_contract')
    def test_allowlist_exact_bytes_neighbors_and_removed_vocal(self): self.case('exact_allowlist')
    def test_invalid_arguments_do_not_touch_session(self): self.case('invalid_arguments')
    def test_every_initial_nonidle_state_stops_without_clear(self): self.case('initial_nonidle')
    def test_wait_data_poll_bound_one_four_and_256(self): self.case('wait_poll_bounds')
    def test_final_idle_poll_bound_never_publishes(self): self.case('final_poll_bounds')
    def test_delayed_data_and_final_idle_complete_once(self): self.case('eventual_completion')
    def test_each_of_34_callback_failures_stops_and_poison_is_sticky(self): self.case('callback_faults')
    def test_every_missing_proof_bit_at_every_guard(self): self.case('proof_bits')
    def test_extra_unknown_zero_and_omitted_proof(self): self.case('proof_shape')
    def test_lease_stays_identical_through_clear_and_publication(self): self.case('lease_continuity')
    def test_bit18_at_all_fsm_states_and_all_status_stages(self): self.case('error_bit18')
    def test_every_callback_budget_reserves_both_clocks(self): self.case('callback_budget')
    def test_regression_at_every_clock_check(self): self.case('clock_regression')
    def test_exact_and_exceeded_deadline_at_every_clock_check(self): self.case('clock_deadline')
    def test_deadline_overflow_and_minimum_timeout(self): self.case('clock_overflow')
    def test_clock_monotonic_across_targets(self): self.case('cross_transaction_time')
    def test_reentrancy_from_every_callback_leaves_outer_read_intact(self): self.case('reentrancy')
    def test_status_validity_and_previous_transaction_reset(self): self.case('status_validity')
    def test_stalled_clock_still_stops_at_callback_budget(self): self.case('stalled_clock_budget')


class PMIFPatchTests(unittest.TestCase):
    def test_patch_reconstructs_both_canonical_sources(self):
        patch = ROOT / 'xnu/patches/0222-matisse-pmif-bounded-read.patch'
        text = patch.read_text()
        for name in ('mt6983_pmif_read.c', 'mt6983_pmif_read.h'):
            marker = f'+++ b/bsd/dev/{name}\n'
            self.assertEqual(text.count(marker), 1)
            section = text.split(marker, 1)[1].split('--- ', 1)[0]
            lines = section.splitlines(keepends=True)
            self.assertTrue(lines[0].startswith('@@ -0,0 +1,'))
            self.assertTrue(all(line.startswith('+') for line in lines[1:]))
            reconstructed = ''.join(line[1:] for line in lines[1:])
            self.assertEqual(reconstructed, (ROOT / 'xnu/wireless' / name).read_text())
        self.assertEqual(text.count('+bsd/dev/mt6983_pmif_read.c\t\tstandard\n'), 1)


if __name__ == '__main__':
    unittest.main()
