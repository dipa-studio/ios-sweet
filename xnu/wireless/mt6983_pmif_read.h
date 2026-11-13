#ifndef SWEET_MT6983_PMIF_READ_H
#define SWEET_MT6983_PMIF_READ_H

#include <stddef.h>
#include <stdint.h>

/* This is a semantic, injected PMIF-SWINF2 transaction core. It performs no
 * mapping and knows nothing about XNU's existing SPMI/touch client. The caller
 * must hold the board's one SWINF2/master1 ownership lease for the complete
 * ACC -> RDATA -> VLD_CLR -> IDLE interval.
 */
#define MT6983_PMIF_PRE_BOARD (1u << 0)
#define MT6983_PMIF_PRE_PROVIDER (1u << 1)
#define MT6983_PMIF_PRE_MASTER1 (1u << 2)
#define MT6983_PMIF_PRE_SWINF2 (1u << 3)
#define MT6983_PMIF_PRE_MPU (1u << 4)
#define MT6983_PMIF_PRE_EXCLUSIVE (1u << 5)
#define MT6983_PMIF_PRE_STATUS_SEMANTICS (1u << 6)
#define MT6983_PMIF_PRE_REQUIRED 0x7fu

#define MT6983_PMIF_PA UINT64_C(0x1c015000)
#define MT6983_PMIF_SWINF2_ACC (MT6983_PMIF_PA + 0x880u)
#define MT6983_PMIF_SWINF2_RDATA (MT6983_PMIF_PA + 0x894u)
#define MT6983_PMIF_SWINF2_VLD_CLR (MT6983_PMIF_PA + 0x8a4u)
#define MT6983_PMIF_SWINF2_STA (MT6983_PMIF_PA + 0x8a8u)
#define MT6983_PMIF_SWINF2_STATE_MASK (7u << 1)
#define MT6983_PMIF_SWINF2_ERROR (1u << 18)
#define MT6983_PMIF_SWINF2_IDLE (0u << 1)
#define MT6983_PMIF_SWINF2_WFVLDCLR (6u << 1)
#define MT6983_PMIF_CMD_EXT_REG_LONG 3u

enum mt6983_pmif_target {
    MT6983_PMIF_TARGET_MT6363 = 4,
    MT6983_PMIF_TARGET_MT6685 = 9
};

enum mt6983_pmif_result {
    MT6983_PMIF_OK = 0,
    MT6983_PMIF_ARGUMENT = -1,
    MT6983_PMIF_PREREQUISITE = -2,
    MT6983_PMIF_STATE = -3,
    MT6983_PMIF_IO = -4,
    MT6983_PMIF_TIMEOUT = -5,
    MT6983_PMIF_TIME = -6,
    MT6983_PMIF_BUDGET = -7,
    MT6983_PMIF_POISONED = -8,
    MT6983_PMIF_PROTOCOL = -9
};

enum mt6983_pmif_stage {
    MT6983_PMIF_INITIAL_IDLE = 0,
    MT6983_PMIF_WAIT_DATA = 1,
    MT6983_PMIF_FINAL_IDLE = 2,
    MT6983_PMIF_BEFORE_CLEAR = 3
};

/* Explicit proof output prevents an omitted/zero-initialized guard result
 * from silently granting access. Error evidence includes pending/asynchronous
 * PMIF/MPU/parity errors and their attribution. The known STA err bit18 is
 * always rejected locally; a clear bit does not establish command success.
 */
#define MT6983_PMIF_PROOF_LEASE (1u << 0)
#define MT6983_PMIF_PROOF_TARGET (1u << 1)
#define MT6983_PMIF_PROOF_HEALTH (1u << 2)
#define MT6983_PMIF_PROOF_ERRORS (1u << 3)
#define MT6983_PMIF_PROOF_REQUIRED 0xfu
struct mt6983_pmif_proof {
    uint32_t known;
    uint32_t satisfied;
    uint64_t lease; /* nonzero, continuous and unchanged through publication */
};

struct mt6983_pmif_io {
    void *context;
    int (*now_us)(void *, uint64_t *);
    /* read32 is used only with STA and RDATA, never target MMIO. */
    int (*read32)(void *, uint64_t, uint32_t *);
    /* write32 is used only for ACC and VLD_CLR. A failed write is unknown. */
    int (*write32)(void *, uint64_t, uint32_t);
    /* Must confirm ownership, provider health, channel permission and that no
     * other AP client can touch SWINF2 for the whole transaction. */
    int (*attest)(void *, unsigned target, unsigned address,
        uint64_t deadline_us, struct mt6983_pmif_proof *);
    /* Mandatory independent error/permission validation for EVERY STA value.
     * FSM bits alone do not establish a successful SPMI command. The backend
     * must define/verify completion and asynchronous errors with a reviewed
     * hardware contract. Missing/unknown evidence must return nonzero. This
     * core rejects the source/binary-backed STA err bit18 independently, but
     * that bit's lifetime/clearing/per-command attribution is not established.
     */
    int (*validate)(void *, enum mt6983_pmif_stage, uint32_t status,
        uint64_t deadline_us, struct mt6983_pmif_proof *);
};

struct mt6983_pmif_limits {
    uint32_t timeout_us;
    uint32_t max_polls;
    uint32_t max_callbacks;
};

struct mt6983_pmif {
    struct mt6983_pmif_io io;
    struct mt6983_pmif_limits limits;
    uint32_t prerequisites;
    uint32_t callbacks;
    uint32_t polls;
    uint64_t last_us;
    uint64_t deadline_us;
    uint64_t lease;
    uint32_t last_status;
    int status_valid;
    int command_attempted;
    int data_observed;
    int clear_attempted;
    int time_valid;
    int poisoned;
    int active;
    int busy;
    int last_error;
    int callback_error;
    uint64_t failed_address;
};

/* Zero-initialize once. Open performs no callback or MMIO. All prerequisites
 * and callbacks are mandatory. Serialized, non-reentrant ownership is required;
 * callbacks and argument/output storage must not overlap or modify this object.
 * Callback routines must be bounded and honor deadlines; the core cannot
 * preempt a blocking callback. max_polls is 1..256 per wait; max_callbacks is
 * 1..4096 per read, counting ALL callbacks including the time source. A stalled
 * clock still terminates. The clock remains monotonic across transactions.
 *
 * The session is the ONE lane owner for this entire boot, shared by every AP
 * client. Never create another session, reset this object or open again to
 * recover from failure. No recovery/reclamation API is offered here.
 *
 * All prerequisite bits and callbacks are
 * mandatory. A session is sticky-poisoned after any attempted command whose
 * completion or channel state is uncertain; it cannot be reopened/replayed.
 */
int mt6983_pmif_open(struct mt6983_pmif *, const struct mt6983_pmif_io *,
    uint32_t prerequisites, const struct mt6983_pmif_limits *);

/* One-byte extended-address read. Only the fixed board bytes are accepted:
 * MT6363 SID4 {1bcd,1f2c,1bd1,1d07,1b3f,1d0b};
 * MT6685 SID9 {07f4}. Output is unchanged unless final idle is confirmed.
 * There is no retry or forced clear of an initial non-idle channel. Even
 * pre-command transaction failures poison the lane; the first failure and raw
 * callback code remain sticky. Invalid arguments do not change the session.
 */
int mt6983_pmif_read8(struct mt6983_pmif *, unsigned target, unsigned address,
    uint8_t *value);

#endif
