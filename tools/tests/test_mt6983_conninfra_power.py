"""Exercise the actual CONN power lifecycle with a separate resource owner.

ASan/UBSan cover an injected provider only. No MMIO, device power, clock,
firmware, WLAN or Bluetooth readiness is established by these tests.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]

HARNESS = r'''
#include "mt6983_conninfra_power.h"
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

enum request_fault {
    NORMAL, FAIL_NO_EFFECT, FAIL_UNKNOWN, SUCCESS_NO_EFFECT, SUCCESS_UNKNOWN,
    SUCCESS_INVALID, SUCCESS_OMITTED, FAIL_ISSUED, FAIL_INVALID, FAIL_OMITTED
};
enum observe_fault { OBS_NORMAL, OBS_ERROR, OBS_INVALID, OBS_OMITTED, OBS_PENDING };
struct event { char kind; int op; };
struct fixture;
struct model {
    struct fixture *fixture;
    uint32_t own, peers;
    uint64_t peer_configuration[4];
    int domain_active, protected, pending;
    unsigned requests[12], observations[12], waits[12];
    enum request_fault request_fault[12];
    enum observe_fault observe_fault[12];
    struct event trace[2050]; unsigned trace_count;
    uint64_t deadline[12], now, step;
    unsigned now_calls, now_fail_at;
    int request_clock[12], observe_clock[12];
    unsigned reenter_mask, reentries;
};
struct fixture {
    struct mt6983_power power;
    struct mt6983_power_io io;
    struct mt6983_power_limits limits;
    struct model model;
};

static uint32_t resource(int op)
{
    switch (op) {
    case 1: case 11: return 1;
    case 2: case 10: return 2;
    case 3: case 9: return 4;
    case 4: case 8: return 8;
    case 5: case 6: case 7: return 16;
    default: abort();
    }
}
static void peer_integrity(struct model *m)
{
    assert(m->peers == 15);
    for (unsigned i = 0; i < 4; ++i)
        assert(m->peer_configuration[i] == UINT64_C(0x1234567800000000) + i);
    /* Peers remain physically supplied after our vote is released. */
    assert(((m->own | m->peers) & 15) == 15);
}
static void reenter(struct model *m, unsigned kind)
{
    if (!(m->reenter_mask & kind)) return;
    struct fixture *f = m->fixture;
    struct mt6983_power saved = f->power;
    unsigned calls = m->trace_count, clocks = m->now_calls;
    assert(mt6983_power_on(&f->power, &f->io, MT6983_POWER_REQUIRED,
                           &f->limits) == MT6983_POWER_STATE);
    assert(mt6983_power_off(&f->power) == MT6983_POWER_STATE);
    assert(memcmp(&saved, &f->power, sizeof(saved)) == 0);
    assert(m->trace_count == calls && m->now_calls == clocks);
    ++m->reentries;
}
static int now_us(void *opaque, uint64_t *value)
{
    struct model *m = opaque;
    ++m->now_calls;
    reenter(m, 1);
    if (m->now_calls == m->now_fail_at) return -99;
    *value = m->now;
    /* Saturate rather than introducing an accidental test-clock wrap. */
    if (m->step <= UINT64_MAX - m->now) m->now += m->step;
    return 0;
}
static void clock_event(struct model *m, int mode, uint64_t deadline)
{
    if (mode == 1) m->now = 0;
    if (mode == 2) m->now = deadline;
    if (mode == 3) m->now = UINT64_MAX;
}
static void append(struct model *m, char kind, int op)
{
    assert(op >= 1 && op <= 11);
    assert(m->trace_count < sizeof(m->trace) / sizeof(m->trace[0]));
    m->trace[m->trace_count++] = (struct event){kind, op};
    peer_integrity(m);
}
/* This provider owns private votes independently of the transaction's
 * bookkeeping. Request may take effect before returning an error. */
static void issue(struct model *m, int op)
{
    uint32_t bit = resource(op);
    assert(m->pending == 0);
    if (op >= 1 && op <= 5) {
        assert(!(m->own & bit));
        assert((m->own & (bit - 1)) == bit - 1);
        m->own |= bit;
    } else if (op == 6) {
        assert(m->domain_active && m->own == 31);
        m->protected = 0;
    } else if (op == 7) {
        /* Removing power before fresh protection ACKs is forbidden. */
        assert(m->protected && m->domain_active && m->own == 31);
    } else {
        assert(!m->domain_active && !(m->own & 16));
        assert(m->own & bit);
        assert((m->own & ~(bit | (bit - 1))) == 0);
        m->own &= ~bit;
    }
    m->pending = op;
}
static int request(void *opaque, enum mt6983_power_operation operation,
                   uint64_t deadline, enum mt6983_power_effect *effect)
{
    struct model *m = opaque; int op = operation;
    append(m, 'R', op); reenter(m, 2);
    assert(++m->requests[op] == 1); /* Never replay any request. */
    m->deadline[op] = deadline;
    enum request_fault fault = m->request_fault[op];
    if (fault == FAIL_NO_EFFECT || fault == SUCCESS_NO_EFFECT) {
        *effect = MT6983_POWER_NO_EFFECT;
    } else {
        issue(m, op);
        switch (fault) {
        case FAIL_UNKNOWN: case SUCCESS_UNKNOWN: *effect = MT6983_POWER_UNKNOWN; break;
        case FAIL_INVALID: case SUCCESS_INVALID: *effect = (enum mt6983_power_effect)99; break;
        case FAIL_OMITTED: case SUCCESS_OMITTED: break;
        default: *effect = MT6983_POWER_ISSUED; break;
        }
    }
    clock_event(m, m->request_clock[op], deadline);
    peer_integrity(m);
    if (fault == FAIL_NO_EFFECT || fault == FAIL_UNKNOWN || fault == FAIL_ISSUED ||
        fault == FAIL_INVALID || fault == FAIL_OMITTED) return -71;
    return 0;
}
static int observe(void *opaque, enum mt6983_power_operation operation,
                   uint64_t deadline, int *complete)
{
    struct model *m = opaque; int op = operation;
    append(m, 'O', op); reenter(m, 4);
    assert(m->pending == op && deadline == m->deadline[op]);
    ++m->observations[op];
    clock_event(m, m->observe_clock[op], deadline);
    switch (m->observe_fault[op]) {
    case OBS_ERROR: *complete = 1; return -83;
    case OBS_INVALID: *complete = 2; return 0;
    case OBS_OMITTED: return 0;
    case OBS_PENDING: *complete = 0; return 0;
    default: break;
    }
    if (m->observations[op] <= m->waits[op]) { *complete = 0; return 0; }
    *complete = 1;
    m->pending = 0;
    if (op == 5) m->domain_active = 1;
    if (op == 6) m->protected = 1;
    if (op == 7) { m->domain_active = 0; m->own &= ~16u; }
    peer_integrity(m);
    return 0;
}
static void setup(struct fixture *f)
{
    memset(f, 0, sizeof(*f));
    f->model.fixture = f; f->model.peers = 15;
    f->model.now = 100; f->model.step = 1;
    for (unsigned i = 0; i < 4; ++i)
        f->model.peer_configuration[i] = UINT64_C(0x1234567800000000) + i;
    f->io = (struct mt6983_power_io){&f->model, now_us, request, observe};
    f->limits = (struct mt6983_power_limits){10000, 128, 8};
}
static int start(struct fixture *f)
{
    return mt6983_power_on(&f->power, &f->io, MT6983_POWER_REQUIRED, &f->limits);
}
static void error_is(struct mt6983_power_error e, int result, int raw, int op)
{
    if (e.result != result || e.callback_error != raw || (int)e.operation != op)
        fprintf(stderr,"error actual=(%d,%d,%d), expected=(%d,%d,%d)\n",
                e.result,e.callback_error,e.operation,result,raw,op);
    assert(e.result == result && e.callback_error == raw && (int)e.operation == op);
}
static void no_error(struct mt6983_power_error e) { error_is(e, 0, 0, 0); }
static void refused(struct fixture *f)
{
    uint32_t attempted = 0;
    for (int op = 1; op <= 11; ++op)
        if (f->model.requests[op]) attempted |= 1u << op;
    assert(f->power.attempted == attempted);
    assert((f->power.completed & ~attempted) == 0);
    struct mt6983_power saved = f->power;
    unsigned calls = f->model.trace_count, clocks = f->model.now_calls;
    assert(mt6983_power_on(&f->power, &f->io, MT6983_POWER_REQUIRED,
                           &f->limits) == MT6983_POWER_STATE);
    assert(mt6983_power_off(&f->power) == MT6983_POWER_STATE);
    assert(memcmp(&saved, &f->power, sizeof(saved)) == 0);
    assert(calls == f->model.trace_count && clocks == f->model.now_calls);
}
static void trace_is(struct model *m, const int *ops, unsigned count)
{
    assert(m->trace_count == count * 2);
    for (unsigned i = 0; i < count; ++i) {
        assert(m->trace[2*i].kind == 'R' && m->trace[2*i].op == ops[i]);
        assert(m->trace[2*i+1].kind == 'O' && m->trace[2*i+1].op == ops[i]);
    }
}
static void full_trace(void)
{
    struct fixture f; setup(&f);
    static const int operations[] = {1,2,3,4,5,6,7,8,9,10,11};
    assert(start(&f) == 0);
    assert(f.power.state == MT6983_POWER_HOST_ON && f.power.held == 31);
    assert(f.power.uncertain == 0 && f.model.own == 31 && f.model.domain_active);
    assert(f.power.completed == 0x3e && f.power.forward_callbacks == 10);
    no_error(f.power.first_error); no_error(f.power.cleanup_error);
    struct mt6983_power saved = f.power;
    assert(start(&f) == MT6983_POWER_STATE);
    assert(memcmp(&saved, &f.power, sizeof(saved)) == 0);
    assert(mt6983_power_off(&f.power) == 0);
    assert(f.power.state == MT6983_POWER_CLEAN && !f.power.held && !f.power.uncertain);
    assert(f.model.own == 0 && !f.model.domain_active && f.model.protected);
    assert(f.power.completed == 0xffe && f.power.cleanup_callbacks == 12);
    assert(f.model.deadline[6] > f.model.deadline[5]); /* cleanup gets reserve */
    trace_is(&f.model, operations, 11); peer_integrity(&f.model); refused(&f);
}
static void forward_requests(void)
{
    for (int op = 1; op <= 5; ++op) for (int unknown = 0; unknown < 2; ++unknown) {
        struct fixture f; setup(&f);
        f.model.request_fault[op] = unknown ? FAIL_UNKNOWN : FAIL_NO_EFFECT;
        assert(start(&f) == MT6983_POWER_IO);
        error_is(f.power.first_error, MT6983_POWER_IO, -71, op);
        no_error(f.power.cleanup_error);
        uint32_t prior = resource(op) - 1;
        assert(f.power.held == (unknown ? prior : 0));
        assert(f.power.uncertain == (unknown ? resource(op) : 0));
        assert(f.power.state == (unknown ? MT6983_POWER_RECOVERY_REQUIRED : MT6983_POWER_CLEAN));
        assert(f.power.forward_callbacks == (unsigned)(2*op - 1));
        assert(f.power.cleanup_callbacks == (unknown ? 0u : (unsigned)(2*(op-1))));
        assert(f.model.requests[op] == 1 && f.model.observations[op] == 0);
        assert(f.model.own == (unknown ? prior | resource(op) : 0));
        for (int later = op+1; later <= 7; ++later) assert(!f.model.requests[later]);
        peer_integrity(&f.model); refused(&f);
    }
}
static void forward_observations(void)
{
    for (int op = 1; op <= 5; ++op) {
        struct fixture f; setup(&f); f.model.observe_fault[op] = OBS_ERROR;
        assert(start(&f) == MT6983_POWER_IO);
        error_is(f.power.first_error, MT6983_POWER_IO, -83, op);
        no_error(f.power.cleanup_error);
        assert(f.power.state == MT6983_POWER_RECOVERY_REQUIRED);
        assert(f.power.held == resource(op)-1 && f.power.uncertain == resource(op));
        assert(!(f.power.completed & (1u << op)));
        assert(f.power.forward_callbacks == (unsigned)(2*op) && !f.power.cleanup_callbacks);
        assert(f.model.requests[op] == 1 && f.model.observations[op] == 1);
        assert(f.model.own == (resource(op) | (resource(op)-1)));
        refused(&f);
    }
}
static void cleanup_faults(void)
{
    /* Independent dependency cut sets before PROTECT, domain-off, each PUT. */
    static const uint32_t retained[] = {31,31,15,7,3,1};
    for (int op = 6; op <= 11; ++op) for (int mode = 0; mode < 4; ++mode) {
        struct fixture f; setup(&f); assert(start(&f) == 0);
        if (mode < 2) f.model.request_fault[op] = mode ? FAIL_UNKNOWN : FAIL_NO_EFFECT;
        else f.model.observe_fault[op] = mode == 2 ? OBS_ERROR : OBS_PENDING;
        int rc = mode == 3 ? MT6983_POWER_TIMEOUT : MT6983_POWER_IO;
        int raw = mode < 2 ? -71 : mode == 2 ? -83 : 0;
        assert(mt6983_power_off(&f.power) == rc);
        assert(f.power.state == MT6983_POWER_RECOVERY_REQUIRED);
        assert(f.power.held == retained[op-6]);
        assert(f.power.uncertain == (mode == 0 ? 0 : resource(op)));
        error_is(f.power.first_error, rc, raw, op);
        error_is(f.power.cleanup_error, rc, raw, op);
        assert(f.model.requests[op] == 1);
        for (int later = op+1; later <= 11; ++later) assert(!f.model.requests[later]);
        if (op <= 7) {
            assert(f.power.held == 31); /* no lower dependency released */
            assert(!f.model.requests[8]);
        }
        if (op == 6) assert(!f.model.requests[7]); /* no off before ACK barrier */
        assert(f.power.forward_callbacks == 10);
        assert(f.power.cleanup_callbacks <= 2u*(unsigned)(op-6)+1+f.limits.max_polls);
        peer_integrity(&f.model); refused(&f);
    }
}
static void ledger(void)
{
    for (int forward = 2; forward <= 5; ++forward) {
        /* A proven-no-effect acquisition permits reverse unwinding. Fail
         * each possible release and preserve the original acquisition error. */
        for (int put = 13-forward; put <= 11; ++put) {
            struct fixture f; setup(&f);
            f.model.request_fault[forward] = FAIL_NO_EFFECT;
            f.model.observe_fault[put] = OBS_ERROR;
            assert(start(&f) == MT6983_POWER_IO);
            error_is(f.power.first_error, MT6983_POWER_IO, -71, forward);
            error_is(f.power.cleanup_error, MT6983_POWER_IO, -83, put);
            assert(f.power.state == MT6983_POWER_RECOVERY_REQUIRED);
            assert(f.power.held == (resource(put) | (resource(put)-1)));
            assert(f.power.uncertain == resource(put));
            for (int later = put+1; later <= 11; ++later) assert(!f.model.requests[later]);
            refused(&f);
        }
    }
    struct fixture f; setup(&f);
    f.model.request_fault[5] = FAIL_NO_EFFECT;
    f.model.request_clock[5] = 1; /* cleanup sees regressed clock */
    assert(start(&f) == MT6983_POWER_IO);
    error_is(f.power.first_error, MT6983_POWER_IO, -71, 5);
    error_is(f.power.cleanup_error, MT6983_POWER_TIME, 0, 0);
    assert(f.power.held == 15 && !f.power.uncertain && !f.power.cleanup_callbacks);
    refused(&f);
    setup(&f); f.model.request_fault[2] = FAIL_NO_EFFECT;
    /* First cleanup clock callback fails after confirmed VRFIO18_GET. */
    f.model.now_fail_at = 7;
    assert(start(&f) == MT6983_POWER_IO);
    error_is(f.power.first_error, MT6983_POWER_IO, -71, 2);
    error_is(f.power.cleanup_error, MT6983_POWER_IO, -99, 0);
    assert(f.power.held == 1 && !f.power.uncertain && !f.power.cleanup_callbacks);
    refused(&f);
}
static void prerequisites(void)
{
    for (unsigned bit = 0; bit < 9; ++bit) {
        struct fixture f; setup(&f); struct mt6983_power saved = f.power;
        assert(mt6983_power_on(&f.power,&f.io,MT6983_POWER_REQUIRED ^ (1u<<bit),
                              &f.limits) == MT6983_POWER_PREREQUISITE);
        assert(memcmp(&saved,&f.power,sizeof(saved)) == 0);
        assert(!f.model.trace_count && !f.model.now_calls);
    }
    const uint32_t invalid[] = {0, 0x3ff, UINT32_MAX};
    for (unsigned i = 0; i < 3; ++i) {
        struct fixture f; setup(&f); struct mt6983_power saved = f.power;
        assert(mt6983_power_on(&f.power,&f.io,invalid[i],&f.limits) == MT6983_POWER_PREREQUISITE);
        assert(memcmp(&saved,&f.power,sizeof(saved)) == 0);
        assert(!f.model.trace_count && !f.model.now_calls);
    }
}
static void arguments(void)
{
    for (int bad = 0; bad < 12; ++bad) {
        struct fixture f; setup(&f); struct mt6983_power saved = f.power;
        struct mt6983_power *p = &f.power;
        struct mt6983_power_io *io = &f.io;
        struct mt6983_power_limits *limits = &f.limits;
        switch (bad) {
        case 0: p = NULL; break;
        case 1: io = NULL; break;
        case 2: limits = NULL; break;
        case 3: f.io.now_us = NULL; break;
        case 4: f.io.request = NULL; break;
        case 5: f.io.observe = NULL; break;
        case 6: f.limits.timeout_us = 0; break;
        case 7: f.limits.max_callbacks = 0; break;
        case 8: f.limits.max_callbacks = 1025; break;
        case 9: f.limits.max_polls = 0; break;
        case 10: f.limits.max_polls = 257; break;
        case 11: f.limits.max_polls = UINT32_MAX; break;
        }
        assert(mt6983_power_on(p,io,MT6983_POWER_REQUIRED,limits) == MT6983_POWER_ARGUMENT);
        assert(memcmp(&saved,&f.power,sizeof(saved)) == 0);
        assert(!f.model.trace_count && !f.model.now_calls);
    }
    assert(mt6983_power_off(NULL) == MT6983_POWER_ARGUMENT);
    struct fixture f; setup(&f);
    assert(mt6983_power_off(&f.power) == MT6983_POWER_STATE);
    assert(!f.model.trace_count && !f.model.now_calls);
}
static void poll_bounds(void)
{
    for (unsigned limit = 1; limit <= 256; ++limit) {
        struct fixture f; setup(&f); f.model.step = 0;
        f.limits.max_polls = limit; f.limits.max_callbacks = 1024;
        f.model.observe_fault[1] = OBS_PENDING;
        assert(start(&f) == MT6983_POWER_TIMEOUT);
        assert(f.model.requests[1] == 1 && f.model.observations[1] == limit);
        assert(f.power.forward_callbacks == limit+1 && !f.power.cleanup_callbacks);
        assert(f.model.now_calls <= 2*(limit+1)+1);
        error_is(f.power.first_error, MT6983_POWER_TIMEOUT, 0, 1);
        assert(f.power.uncertain == 1 && !f.power.held);
        refused(&f);
    }
    struct fixture f; setup(&f); f.model.step = 0;
    f.limits.max_polls = 256; f.limits.max_callbacks = 1024;
    f.model.waits[1] = 255;
    assert(start(&f) == 0 && f.model.observations[1] == 256);
    assert(mt6983_power_off(&f.power) == 0);
}
static void callback_bounds(void)
{
    for (unsigned limit = 1; limit <= 12; ++limit) {
        struct fixture f; setup(&f); f.limits.max_callbacks = limit;
        int rc = start(&f);
        assert(f.power.forward_callbacks <= limit && f.power.cleanup_callbacks <= limit);
        if (limit < 10) {
            assert(rc == MT6983_POWER_BUDGET);
            assert(f.power.first_error.result == MT6983_POWER_BUDGET);
            assert(f.power.state == ((limit & 1) ? MT6983_POWER_RECOVERY_REQUIRED : MT6983_POWER_CLEAN));
            assert((f.power.uncertain != 0) == ((limit & 1) != 0));
            refused(&f);
        } else {
            assert(rc == 0);
            rc = mt6983_power_off(&f.power);
            assert(rc == (limit < 12 ? MT6983_POWER_BUDGET : 0));
            assert(f.power.cleanup_callbacks == limit);
            if (limit == 10) assert(f.power.held == 1 && !f.power.uncertain);
            if (limit == 11) assert(f.power.held == 1 && f.power.uncertain == 1);
            refused(&f);
        }
        assert(f.model.trace_count <= 2*limit);
    }
    /* Exercise the admitted maximum exactly, independently in both phases.
     * Counts are selected to require1024 request/observe calls, while each
     * individual operation remains within its256 observation ceiling. */
    for (unsigned limit = 1023; limit <= 1024; ++limit) {
        struct fixture f; setup(&f); f.model.step = 0;
        f.limits.max_callbacks = limit; f.limits.max_polls = 256;
        f.model.waits[1] = 255; f.model.waits[2] = 255;
        f.model.waits[3] = 255; f.model.waits[4] = 249;
        if (limit == 1023) {
            assert(start(&f) == MT6983_POWER_BUDGET);
            assert(f.power.held == 15 && f.power.uncertain == 16);
            error_is(f.power.first_error, MT6983_POWER_BUDGET, 0, 5);
        } else {
            assert(start(&f) == 0);
            f.model.waits[6] = 255; f.model.waits[7] = 255;
            f.model.waits[8] = 255; f.model.waits[9] = 247;
            assert(mt6983_power_off(&f.power) == 0);
            assert(f.power.cleanup_callbacks == 1024);
            assert(f.model.now_calls == 4098);
            assert(f.model.trace_count == 2048);
        }
        assert(f.power.forward_callbacks == limit);
        refused(&f);
    }
}
static void clock_errors(void)
{
    /* Fail every clock check in a successful forward phase and in cleanup.
     * The callback error must survive any resulting cleanup. */
    for (unsigned at = 1; at <= 21; ++at) {
        struct fixture f; setup(&f); f.model.now_fail_at = at;
        assert(start(&f) == MT6983_POWER_IO);
        assert(f.power.first_error.result == MT6983_POWER_IO);
        assert(f.power.first_error.callback_error == -99);
        assert(f.power.state == MT6983_POWER_CLEAN || f.power.state == MT6983_POWER_RECOVERY_REQUIRED);
        assert(f.model.trace_count <= 20 && f.model.now_calls <= 42);
        refused(&f);
    }
    for (unsigned at = 1; at <= 25; ++at) {
        struct fixture f; setup(&f); assert(start(&f) == 0);
        f.model.now_fail_at = f.model.now_calls + at;
        assert(mt6983_power_off(&f.power) == MT6983_POWER_IO);
        assert(f.power.cleanup_error.result == MT6983_POWER_IO);
        assert(f.power.cleanup_error.callback_error == -99);
        assert(f.power.first_error.result == MT6983_POWER_IO);
        assert(f.power.state == MT6983_POWER_RECOVERY_REQUIRED);
        assert(f.power.cleanup_callbacks <= 12);
        refused(&f);
    }
}
static void clock_boundaries(void)
{
    struct fixture f;
    for (int callback = 0; callback < 2; ++callback) for (int mode = 1; mode <= 3; ++mode) {
        setup(&f);
        if (callback) f.model.observe_clock[1] = mode;
        else f.model.request_clock[1] = mode;
        int rc = mode == 1 ? MT6983_POWER_TIME : MT6983_POWER_TIMEOUT;
        assert(start(&f) == rc);
        error_is(f.power.first_error, rc, 0, 1);
        assert(!f.power.held && f.power.uncertain == 1);
        assert(!(f.power.completed & 2));
        assert(f.model.observations[1] == (callback ? 1u : 0u));
        refused(&f);
    }
    setup(&f); f.model.now = UINT64_MAX-5; f.limits.timeout_us = 10;
    assert(start(&f) == MT6983_POWER_TIME);
    error_is(f.power.first_error, MT6983_POWER_TIME, 0, 0);
    assert(f.power.state == MT6983_POWER_CLEAN && !f.model.trace_count);
    refused(&f);
    setup(&f); f.model.now = UINT64_MAX-10; f.model.step = 0; f.limits.timeout_us = 10;
    assert(start(&f) == 0); assert(mt6983_power_off(&f.power) == 0);
    setup(&f); assert(start(&f) == 0); f.model.now = 0;
    assert(mt6983_power_off(&f.power) == MT6983_POWER_TIME);
    error_is(f.power.cleanup_error, MT6983_POWER_TIME, 0, 0);
    assert(f.power.held == 31 && !f.power.uncertain && !f.power.cleanup_callbacks);
    refused(&f);
    setup(&f); assert(start(&f) == 0); f.model.now = UINT64_MAX-5;
    assert(mt6983_power_off(&f.power) == MT6983_POWER_TIME);
    assert(f.power.held == 31 && !f.power.cleanup_callbacks);
    refused(&f);
    setup(&f); f.limits.timeout_us = 1;
    assert(start(&f) == MT6983_POWER_TIMEOUT);
    assert(!f.model.trace_count && f.power.state == MT6983_POWER_CLEAN);
}
static void malformed(void)
{
    const enum request_fault faults[] = {SUCCESS_NO_EFFECT,SUCCESS_UNKNOWN,SUCCESS_INVALID,SUCCESS_OMITTED,
                                        FAIL_ISSUED,FAIL_INVALID,FAIL_OMITTED};
    for (int op = 1; op <= 11; ++op) for (unsigned i = 0; i < sizeof(faults)/sizeof(faults[0]); ++i) {
        struct fixture f; setup(&f);
        if (op >= 6) assert(start(&f) == 0);
        f.model.request_fault[op] = faults[i];
        int rc = i < 4 ? MT6983_POWER_PROTOCOL : MT6983_POWER_IO;
        assert((op <= 5 ? start(&f) : mt6983_power_off(&f.power)) == rc);
        error_is(f.power.first_error, rc, i < 4 ? 0 : -71, op);
        assert(f.power.state == MT6983_POWER_RECOVERY_REQUIRED);
        assert(f.power.uncertain == resource(op));
        assert(f.model.observations[op] == 0);
        assert(!(f.power.completed & (1u << op)));
        refused(&f);
    }
    for (int op = 1; op <= 11; ++op) for (int mode = OBS_INVALID; mode <= OBS_OMITTED; ++mode) {
        struct fixture f; setup(&f);
        if (op >= 6) assert(start(&f) == 0);
        f.model.observe_fault[op] = (enum observe_fault)mode;
        assert((op <= 5 ? start(&f) : mt6983_power_off(&f.power)) == MT6983_POWER_PROTOCOL);
        error_is(f.power.first_error, MT6983_POWER_PROTOCOL, 0, op);
        assert(f.power.uncertain == resource(op));
        assert(f.model.observations[op] == 1);
        assert(!(f.power.completed & (1u << op)));
        refused(&f);
    }
}
static void delayed_and_reentrant(void)
{
    struct fixture f; setup(&f); f.model.reenter_mask = 7;
    for (int op = 1; op <= 11; ++op) f.model.waits[op] = (unsigned)(op % 4);
    assert(start(&f) == 0 && mt6983_power_off(&f.power) == 0);
    for (int op = 1; op <= 11; ++op) {
        assert(f.model.requests[op] == 1);
        assert(f.model.observations[op] == 1+f.model.waits[op]);
    }
    assert(f.model.reentries == f.model.now_calls + f.model.trace_count);
    assert(!f.power.held && !f.power.uncertain && f.model.own == 0);
    peer_integrity(&f.model); refused(&f);
}
int main(int argc, char **argv)
{
    assert(argc == 2);
    if (!strcmp(argv[1],"full_trace")) full_trace();
    else if (!strcmp(argv[1],"forward_requests")) forward_requests();
    else if (!strcmp(argv[1],"forward_observations")) forward_observations();
    else if (!strcmp(argv[1],"cleanup_faults")) cleanup_faults();
    else if (!strcmp(argv[1],"ledger")) ledger();
    else if (!strcmp(argv[1],"prerequisites")) prerequisites();
    else if (!strcmp(argv[1],"arguments")) arguments();
    else if (!strcmp(argv[1],"poll_bounds")) poll_bounds();
    else if (!strcmp(argv[1],"callback_bounds")) callback_bounds();
    else if (!strcmp(argv[1],"clock_errors")) clock_errors();
    else if (!strcmp(argv[1],"clock_boundaries")) clock_boundaries();
    else if (!strcmp(argv[1],"malformed")) malformed();
    else if (!strcmp(argv[1],"delayed_and_reentrant")) delayed_and_reentrant();
    else abort();
    puts("PASS"); return 0;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class ConninfraPowerActualCTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='mt6983-power-')
        work = Path(cls.temp.name)
        source = work / 'harness.c'
        source.write_text(HARNESS)
        cls.binary = work / 'power'
        result = subprocess.run([
            'cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
            '-fsanitize=address,undefined', '-fno-omit-frame-pointer',
            '-I', str(ROOT / 'xnu/wireless'), str(source),
            str(ROOT / 'xnu/wireless/mt6983_conninfra_power.c'), '-o', str(cls.binary),
        ], capture_output=True, text=True)
        if result.returncode:
            cls.temp.cleanup()
            raise RuntimeError(result.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_case(self, name):
        result = subprocess.run([str(self.binary), name], capture_output=True,
                                text=True, timeout=15)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout.strip(), 'PASS')

    def test_independent_full_trace_and_shared_vote_preservation(self):
        self.run_case('full_trace')

    def test_each_forward_request_known_or_unknown_failure(self):
        self.run_case('forward_requests')

    def test_each_forward_observe_error_retains_dependencies(self):
        self.run_case('forward_observations')

    def test_all_cleanup_faults_stop_at_protection_and_off_ack_barriers(self):
        self.run_case('cleanup_faults')

    def test_first_error_survives_every_unwind_failure(self):
        self.run_case('ledger')

    def test_missing_or_unrecognized_prerequisites_perform_no_callbacks(self):
        self.run_case('prerequisites')

    def test_invalid_arguments_leave_transaction_unchanged(self):
        self.run_case('arguments')

    def test_all_poll_limits_bound_a_stalled_clock(self):
        self.run_case('poll_bounds')

    def test_per_phase_callback_budgets_and_cleanup_reserve(self):
        self.run_case('callback_bounds')

    def test_every_forward_and_cleanup_clock_error_boundary(self):
        self.run_case('clock_errors')

    def test_deadline_expiry_clock_regression_and_uint64_overflow(self):
        self.run_case('clock_boundaries')

    def test_malformed_and_unwritten_callback_outputs_fail_closed(self):
        self.run_case('malformed')

    def test_delayed_acknowledgements_reentrance_and_terminal_refusal(self):
        self.run_case('delayed_and_reentrant')


if __name__ == '__main__':
    unittest.main()
