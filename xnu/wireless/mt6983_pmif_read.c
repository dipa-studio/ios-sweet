/* One bounded PMIF SWINF2 target-read transaction; no direct MMIO or startup.
 * Register/FSM/encoding reference: Xiaomi kernel270b84910b941bf75490fccdb5fb2b3021dd7cbf
 * drivers/spmi/spmi-mtk-pmif-core.c. Error and ownership proof is external.
 */
#include "mt6983_pmif_read.h"

static int
failed(struct mt6983_pmif *s, int result, int raw, uint64_t address)
{
    if (!s->last_error) {
        s->last_error = result;
        s->callback_error = raw;
        s->failed_address = address;
    }
    s->poisoned = 1;
    s->busy = 0;
    return s->last_error;
}

static int
clock_check(struct mt6983_pmif *s, uint64_t address)
{
    uint64_t now = 0;
    int error;
    if (s->callbacks >= s->limits.max_callbacks)
        return failed(s, MT6983_PMIF_BUDGET, 0, address);
    ++s->callbacks;
    error = s->io.now_us(s->io.context, &now);
    if (error)
        return failed(s, MT6983_PMIF_IO, error, address);
    if (now < s->last_us)
        return failed(s, MT6983_PMIF_TIME, 0, address);
    s->last_us = now;
    if (now >= s->deadline_us)
        return failed(s, MT6983_PMIF_TIMEOUT, 0, address);
    return 0;
}

/* Reserve both time checks AND the actual callback before starting it. After
 * every callback check time again before accepting its output.
 */
static int
before(struct mt6983_pmif *s, uint64_t address)
{
    if (s->limits.max_callbacks - s->callbacks < 3)
        return failed(s, MT6983_PMIF_BUDGET, 0, address);
    if (clock_check(s, address))
        return s->last_error;
    ++s->callbacks;
    return 0;
}

static int
read_word(struct mt6983_pmif *s, uint64_t address, uint32_t *value)
{
    int error;
    if (before(s, address))
        return s->last_error;
    error = s->io.read32(s->io.context, address, value);
    if (error)
        return failed(s, MT6983_PMIF_IO, error, address);
    return clock_check(s, address);
}

static int
write_word(struct mt6983_pmif *s, uint64_t address, uint32_t value)
{
    int error;
    if (before(s, address))
        return s->last_error;
    if (address == MT6983_PMIF_SWINF2_ACC)
        s->command_attempted = 1;
    else
        s->clear_attempted = 1;
    error = s->io.write32(s->io.context, address, value);
    if (error)
        return failed(s, MT6983_PMIF_IO, error, address);
    return clock_check(s, address);
}

static int
proof_check(struct mt6983_pmif *s, const struct mt6983_pmif_proof *proof)
{
    if (proof->known != MT6983_PMIF_PROOF_REQUIRED ||
        proof->satisfied != MT6983_PMIF_PROOF_REQUIRED || !proof->lease ||
        (s->lease && s->lease != proof->lease))
        return failed(s, MT6983_PMIF_PREREQUISITE, 0, MT6983_PMIF_SWINF2_STA);
    s->lease = proof->lease;
    return 0;
}

static int
validate_status(struct mt6983_pmif *s, enum mt6983_pmif_stage stage)
{
    struct mt6983_pmif_proof proof = {0};
    int error;
    if (before(s, MT6983_PMIF_SWINF2_STA))
        return s->last_error;
    error = s->io.validate(s->io.context, stage, s->last_status,
        s->deadline_us, &proof);
    if (error)
        return failed(s, MT6983_PMIF_IO, error, MT6983_PMIF_SWINF2_STA);
    if (proof_check(s, &proof))
        return s->last_error;
    return clock_check(s, MT6983_PMIF_SWINF2_STA);
}

static int
status_check(struct mt6983_pmif *s, enum mt6983_pmif_stage stage,
    uint32_t expected, unsigned max_polls)
{
    unsigned i;
    for (i = 0; i < max_polls; ++i) {
        uint32_t status = 0;
        ++s->polls;
        if (read_word(s, MT6983_PMIF_SWINF2_STA, &status))
            return s->last_error;
        s->last_status = status;
        s->status_valid = 1;
        /* Never clear a reported error or let a permissive backend accept it.
         * Its per-command attribution is unknown; zero still needs proof.
         */
        if (status & MT6983_PMIF_SWINF2_ERROR)
            return failed(s, MT6983_PMIF_PROTOCOL, 0, MT6983_PMIF_SWINF2_STA);
        if (validate_status(s, stage))
            return s->last_error;
        if ((status & MT6983_PMIF_SWINF2_STATE_MASK) == expected)
            return 0;
        /* Never clear/steal an old transaction. Even WFVLDCLR is not ours. */
        if (stage == MT6983_PMIF_INITIAL_IDLE)
            return failed(s, MT6983_PMIF_STATE, 0, MT6983_PMIF_SWINF2_STA);
    }
    return failed(s, MT6983_PMIF_TIMEOUT, 0, MT6983_PMIF_SWINF2_STA);
}

static int
allowed_target(unsigned target, unsigned address)
{
    if (target == MT6983_PMIF_TARGET_MT6685)
        return address == 0x07f4u;
    if (target != MT6983_PMIF_TARGET_MT6363)
        return 0;
    switch (address) {
    case 0x1bcdu: case 0x1f2cu: case 0x1bd1u: case 0x1d07u:
    case 0x1b3fu: case 0x1d0bu:
        return 1;
    default:
        return 0;
    }
}

int
mt6983_pmif_open(struct mt6983_pmif *s, const struct mt6983_pmif_io *io,
    uint32_t prerequisites, const struct mt6983_pmif_limits *limits)
{
    if (!s || !io || !limits || !io->now_us || !io->read32 ||
        !io->write32 || !io->attest || !io->validate || !limits->timeout_us ||
        !limits->max_polls || limits->max_polls > 256 ||
        !limits->max_callbacks || limits->max_callbacks > 4096)
        return MT6983_PMIF_ARGUMENT;
    if (prerequisites != MT6983_PMIF_PRE_REQUIRED)
        return MT6983_PMIF_PREREQUISITE;
    if (s->active || s->poisoned)
        return MT6983_PMIF_STATE;
    s->io = *io;
    s->limits = *limits;
    s->prerequisites = prerequisites;
    s->active = 1;
    return MT6983_PMIF_OK;
}

int
mt6983_pmif_read8(struct mt6983_pmif *s, unsigned target, unsigned address,
    uint8_t *value)
{
    uint64_t now = 0;
    uint32_t data = 0;
    struct mt6983_pmif_proof proof = {0};
    int error;

    if (!s || !value || !allowed_target(target, address))
        return MT6983_PMIF_ARGUMENT;
    if (!s->active || s->busy)
        return MT6983_PMIF_STATE;
    if (s->poisoned)
        return MT6983_PMIF_POISONED;
    s->busy = 1;
    s->callbacks = 1;
    s->polls = 0;
    s->last_status = 0;
    s->status_valid = 0;
    s->command_attempted = s->clear_attempted = s->data_observed = 0;
    error = s->io.now_us(s->io.context, &now);
    if (error)
        return failed(s, MT6983_PMIF_IO, error, 0);
    if ((s->time_valid && now < s->last_us) ||
        now > UINT64_MAX - s->limits.timeout_us)
        return failed(s, MT6983_PMIF_TIME, 0, 0);
    s->time_valid = 1;
    s->last_us = now;
    s->deadline_us = now + s->limits.timeout_us;
    if (before(s, 0))
        return s->last_error;
    error = s->io.attest(s->io.context, target, address, s->deadline_us, &proof);
    if (error)
        return failed(s, MT6983_PMIF_PREREQUISITE, error, 0);
    if (proof_check(s, &proof))
        return s->last_error;
    if (clock_check(s, 0))
        return s->last_error;
    if (status_check(s, MT6983_PMIF_INITIAL_IDLE,
        MT6983_PMIF_SWINF2_IDLE, 1))
        return s->last_error;
    /* Only read opcode/type3, one byte, full 16-bit address; never WDATA or
     * write flag bit29. SID/address have passed the exact allowlist above.
     */
    if (write_word(s, MT6983_PMIF_SWINF2_ACC,
        UINT32_C(0xc0000000) | ((uint32_t)target << 24) | address))
        return s->last_error;
    if (status_check(s, MT6983_PMIF_WAIT_DATA,
        MT6983_PMIF_SWINF2_WFVLDCLR, s->limits.max_polls))
        return s->last_error;
    if (read_word(s, MT6983_PMIF_SWINF2_RDATA, &data))
        return s->last_error;
    s->data_observed = 1;
    if (validate_status(s, MT6983_PMIF_BEFORE_CLEAR))
        return s->last_error;
    if (write_word(s, MT6983_PMIF_SWINF2_VLD_CLR, 1))
        return s->last_error;
    if (status_check(s, MT6983_PMIF_FINAL_IDLE,
        MT6983_PMIF_SWINF2_IDLE, s->limits.max_polls))
        return s->last_error;
    /* Every fallible callback has finished before the first output store. */
    *value = (uint8_t)data;
    s->busy = 0;
    return MT6983_PMIF_OK;
}
