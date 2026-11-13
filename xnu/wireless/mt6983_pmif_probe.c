/* One permanently consumed, UNVALIDATED MT6983 SWINF2 read observation. */
#include "mt6983_pmif_probe.h"

#define STATE_MASK (7u << 1)
#define WFVLDCLR (6u << 1)
#define ERROR (1u << 18)
#define ENABLED (1u << 0)

static int
stop(struct mt6983_pmif_probe *s, int result, int raw, uint64_t address)
{
    s->result = result;
    s->callback_error = raw;
    s->failed_address = address;
    return result;
}

static int
clock_check(struct mt6983_pmif_probe *s, uint64_t address)
{
    uint64_t now = 0;
    int error;

    ++s->clock_calls;
    error = s->io.now_us(s->io.context, &now);
    if (error)
        return stop(s, MT6983_PMIF_PROBE_IO, error, address);
    if (now < s->last_us)
        return stop(s, MT6983_PMIF_PROBE_TIME, 0, address);
    s->last_us = now;
    if (now >= s->deadline_us)
        return stop(s, MT6983_PMIF_PROBE_TIMEOUT, 0, address);
    return 0;
}

static int
read_sample(struct mt6983_pmif_probe *s, uint64_t address,
    struct mt6983_pmif_probe_sample *sample)
{
    uint32_t value = 0;
    int error;

    if (clock_check(s, address))
        return s->result;
    sample->attempted = 1;
    sample->returned = sample->io_ok = sample->timely = 0;
    ++s->read_calls;
    error = s->io.read32(s->io.context, address, &value);
    sample->returned = 1;
    if (error)
        return stop(s, MT6983_PMIF_PROBE_IO, error, address);
    sample->value = value;
    sample->io_ok = 1;
    if (clock_check(s, address))
        return s->result;
    sample->timely = 1;
    return 0;
}

static int
write_word(struct mt6983_pmif_probe *s, uint64_t address, uint32_t value)
{
    int error;
    int *attempted = address == MT6983_PMIF_PROBE_ACC ?
        &s->acc_attempted : &s->clear_attempted;
    int *returned = address == MT6983_PMIF_PROBE_ACC ?
        &s->acc_returned : &s->clear_returned;
    int *io_ok = address == MT6983_PMIF_PROBE_ACC ?
        &s->acc_io_ok : &s->clear_io_ok;
    int *timely = address == MT6983_PMIF_PROBE_ACC ?
        &s->acc_timely : &s->clear_timely;

    if (clock_check(s, address))
        return s->result;
    *attempted = 1;
    ++s->write_calls;
    error = s->io.write32(s->io.context, address, value);
    *returned = 1;
    if (error)
        return stop(s, MT6983_PMIF_PROBE_IO, error, address);
    *io_ok = 1;
    if (clock_check(s, address))
        return s->result;
    *timely = 1;
    return 0;
}

static int
healthy_idle(uint32_t status)
{
    const uint32_t forbidden = STATE_MASK | ERROR | (1u << 17) |
        (0xfu << 11) | (1u << 5) | (1u << 4);
    const uint32_t required = ENABLED | (1u << 6);

    /* Bit15 done may already be set in an idle channel. It proves nothing
     * about this command. qfree is required nonzero, not an invented depth.
     */
    return !(status & forbidden) && (status & required) == required &&
        (status & (0xfu << 7)) != 0;
}

static int
wait_status(struct mt6983_pmif_probe *s, int final)
{
    struct mt6983_pmif_probe_sample *sample = final ? &s->final : &s->response;
    uint32_t *polls = final ? &s->final_polls : &s->wait_polls;
    unsigned i;

    for (i = 0; i < MT6983_PMIF_PROBE_MAX_POLLS; ++i) {
        uint32_t status;
        ++*polls;
        if (read_sample(s, MT6983_PMIF_PROBE_STA, sample))
            return s->result;
        status = sample->value;
        if ((status & ERROR) || !(status & ENABLED))
            return stop(s, MT6983_PMIF_PROBE_PROTOCOL, 0, MT6983_PMIF_PROBE_STA);
        if (!final && (status & STATE_MASK) == WFVLDCLR)
            return 0;
        if (final && (status & STATE_MASK) == 0) {
            if (healthy_idle(status))
                return 0;
            return stop(s, MT6983_PMIF_PROBE_PROTOCOL, 0, MT6983_PMIF_PROBE_STA);
        }
    }
    return stop(s, MT6983_PMIF_PROBE_TIMEOUT, 0, MT6983_PMIF_PROBE_STA);
}

int
mt6983_pmif_probe_once(struct mt6983_pmif_probe *s,
    const struct mt6983_pmif_probe_io *io)
{
    uint64_t now = 0;
    int error;

    if (!s)
        return MT6983_PMIF_PROBE_ARGUMENT;
    if (s->attempted)
        return MT6983_PMIF_PROBE_REUSED;
    /* Set before argument checks and callbacks: even reentry consumes no IO. */
    s->attempted = 1;
    if (!io || !io->now_us || !io->read32 || !io->write32)
        return stop(s, MT6983_PMIF_PROBE_ARGUMENT, 0, 0);
    s->io = *io;
    ++s->clock_calls;
    error = s->io.now_us(s->io.context, &now);
    if (error)
        return stop(s, MT6983_PMIF_PROBE_IO, error, 0);
    s->first_us = s->last_us = now;
    s->time_valid = 1;
    if (now > UINT64_MAX - MT6983_PMIF_PROBE_TIMEOUT_US)
        return stop(s, MT6983_PMIF_PROBE_TIME, 0, 0);
    s->deadline_us = now + MT6983_PMIF_PROBE_TIMEOUT_US;
    if (read_sample(s, MT6983_PMIF_PROBE_STA, &s->initial))
        return s->result;
    if (!healthy_idle(s->initial.value))
        return stop(s, MT6983_PMIF_PROBE_INITIAL, 0, MT6983_PMIF_PROBE_STA);
    if (write_word(s, MT6983_PMIF_PROBE_ACC, MT6983_PMIF_PROBE_COMMAND))
        return s->result;
    if (wait_status(s, 0))
        return s->result;
    if (read_sample(s, MT6983_PMIF_PROBE_RDATA, &s->rdata))
        return s->result;
    if (write_word(s, MT6983_PMIF_PROBE_CLR, 1))
        return s->result;
    if (wait_status(s, 1))
        return s->result;
    s->observed = 1;
    s->result = MT6983_PMIF_PROBE_OBSERVED;
    return s->result;
}
