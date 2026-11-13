/* Lifecycle only: platform operations and their electrical proof belong to
 * an independently reviewed board provider. This file performs no MMIO.
 */
#include "mt6983_conninfra_power.h"

struct phase {
    struct mt6983_power *power;
    uint64_t deadline;
    uint64_t last;
    uint32_t *callbacks;
    struct mt6983_power_error error;
};

static int
fail(struct phase *p, int result, int raw, enum mt6983_power_operation op)
{
    if (!p->error.result) {
        p->error.result = result;
        p->error.callback_error = raw;
        p->error.operation = op;
    }
    return result;
}

static int
phase_begin(struct phase *p, struct mt6983_power *power, uint32_t *count)
{
    int error;
    *p = (struct phase){0};
    p->power = power;
    p->callbacks = count;
    error = power->io.now_us(power->io.context, &p->last);
    if (error)
        return fail(p, MT6983_POWER_IO, error, MT6983_POWER_NONE);
    if (power->time_valid && p->last < power->last_time_us)
        return fail(p, MT6983_POWER_TIME, 0, MT6983_POWER_NONE);
    power->time_valid = 1;
    power->last_time_us = p->last;
    if (p->last > UINT64_MAX - power->limits.timeout_us)
        return fail(p, MT6983_POWER_TIME, 0, MT6983_POWER_NONE);
    p->deadline = p->last + power->limits.timeout_us;
    return 0;
}

static int
time_check(struct phase *p, enum mt6983_power_operation op)
{
    uint64_t now = 0;
    int error = p->power->io.now_us(p->power->io.context, &now);
    if (error)
        return fail(p, MT6983_POWER_IO, error, op);
    if (now < p->last)
        return fail(p, MT6983_POWER_TIME, 0, op);
    p->last = now;
    p->power->last_time_us = now;
    if (now >= p->deadline)
        return fail(p, MT6983_POWER_TIMEOUT, 0, op);
    return 0;
}

static int
before_callback(struct phase *p, enum mt6983_power_operation op)
{
    if (*p->callbacks >= p->power->limits.max_callbacks)
        return fail(p, MT6983_POWER_BUDGET, 0, op);
    if (time_check(p, op))
        return p->error.result;
    ++*p->callbacks;
    return 0;
}

static int
operation(struct phase *p, enum mt6983_power_operation op, uint32_t resource)
{
    struct mt6983_power *s = p->power;
    enum mt6983_power_effect effect = MT6983_POWER_UNKNOWN;
    uint32_t poll;
    int error;

    if (before_callback(p, op))
        return p->error.result;
    s->attempted |= 1u << op;
    error = s->io.request(s->io.context, op, p->deadline, &effect);
    if (error) {
        if (effect != MT6983_POWER_NO_EFFECT)
            s->uncertain |= resource;
        /* Preserve the request error even if time/cleanup also fails. */
        return fail(p, MT6983_POWER_IO, error, op);
    }
    s->uncertain |= resource;
    if (effect != MT6983_POWER_ISSUED)
        return fail(p, MT6983_POWER_PROTOCOL, 0, op);
    if (time_check(p, op))
        return p->error.result;

    for (poll = 0; poll < s->limits.max_polls; poll++) {
        int complete = -1;
        if (before_callback(p, op))
            return p->error.result;
        error = s->io.observe(s->io.context, op, p->deadline, &complete);
        if (error)
            return fail(p, MT6983_POWER_IO, error, op);
        if (complete != 0 && complete != 1)
            return fail(p, MT6983_POWER_PROTOCOL, 0, op);
        if (time_check(p, op))
            return p->error.result;
        if (complete) {
            s->uncertain &= ~resource;
            s->completed |= 1u << op;
            return 0;
        }
    }
    return fail(p, MT6983_POWER_TIMEOUT, 0, op);
}

/* Stop at the first cleanup fault. In particular no dependent vote is
 * released after an uncertain PUT or unconfirmed domain-off acknowledgement.
 */
static int
cleanup(struct mt6983_power *s)
{
    static const enum mt6983_power_operation put[] = {
        MT6983_POWER_PINMUX_PUT, MT6983_POWER_CLOCK_PUT,
        MT6983_POWER_VCN13_PUT, MT6983_POWER_VRFIO18_PUT
    };
    static const uint32_t resources[] = {
        MT6983_POWER_PINMUX_VOTE, MT6983_POWER_CLOCK_VOTE,
        MT6983_POWER_VCN13_VOTE, MT6983_POWER_VRFIO18_VOTE
    };
    struct phase p;
    unsigned i;

    if (phase_begin(&p, s, &s->cleanup_callbacks))
        goto failed;
    if (s->held & MT6983_POWER_DOMAIN_VOTE) {
        if (operation(&p, MT6983_POWER_PROTECT, MT6983_POWER_DOMAIN_VOTE))
            goto failed;
        if (operation(&p, MT6983_POWER_DOMAIN_OFF, MT6983_POWER_DOMAIN_VOTE))
            goto failed;
        s->held &= ~MT6983_POWER_DOMAIN_VOTE;
    }
    for (i = 0; i < sizeof(put) / sizeof(put[0]); i++) {
        if (!(s->held & resources[i]))
            continue;
        if (operation(&p, put[i], resources[i]))
            goto failed;
        s->held &= ~resources[i];
    }
    s->state = MT6983_POWER_CLEAN;
    return 0;

failed:
    s->cleanup_error = p.error;
    if (!s->first_error.result)
        s->first_error = p.error;
    s->state = MT6983_POWER_RECOVERY_REQUIRED;
    return p.error.result;
}

int
mt6983_power_on(struct mt6983_power *s, const struct mt6983_power_io *io,
    uint32_t prerequisites, const struct mt6983_power_limits *limits)
{
    static const enum mt6983_power_operation get[] = {
        MT6983_POWER_VRFIO18_GET, MT6983_POWER_VCN13_GET,
        MT6983_POWER_CLOCK_GET, MT6983_POWER_PINMUX_GET,
        MT6983_POWER_DOMAIN_ON
    };
    struct phase p;
    unsigned i;

    if (!s || !io || !limits || !io->now_us || !io->request || !io->observe ||
        !limits->timeout_us || !limits->max_callbacks ||
        limits->max_callbacks > 1024 || !limits->max_polls ||
        limits->max_polls > 256)
        return MT6983_POWER_ARGUMENT;
    if (s->state != MT6983_POWER_NEW)
        return MT6983_POWER_STATE;
    if (prerequisites != MT6983_POWER_REQUIRED)
        return MT6983_POWER_PREREQUISITE;

    s->io = *io;
    s->limits = *limits;
    s->state = MT6983_POWER_RUNNING;
    if (phase_begin(&p, s, &s->forward_callbacks))
        goto failed;
    for (i = 0; i < sizeof(get) / sizeof(get[0]); i++) {
        uint32_t resource = 1u << i;
        if (operation(&p, get[i], resource))
            goto failed;
        s->held |= resource;
    }
    s->state = MT6983_POWER_HOST_ON;
    return MT6983_POWER_OK;

failed:
    s->first_error = p.error;
    if (s->uncertain)
        s->state = MT6983_POWER_RECOVERY_REQUIRED;
    else if (s->held)
        (void)cleanup(s);
    else
        s->state = MT6983_POWER_CLEAN;
    return s->first_error.result;
}

int
mt6983_power_off(struct mt6983_power *s)
{
    if (!s)
        return MT6983_POWER_ARGUMENT;
    if (s->state != MT6983_POWER_HOST_ON)
        return MT6983_POWER_STATE;
    s->state = MT6983_POWER_RUNNING;
    return cleanup(s);
}
