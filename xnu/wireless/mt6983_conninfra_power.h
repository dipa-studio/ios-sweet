#ifndef SWEET_MT6983_CONNINFRA_POWER_H
#define SWEET_MT6983_CONNINFRA_POWER_H

#include <stdint.h>

/* External, current board facts, NOT facts established by this core. In
 * particular, Recovery regulator users/voltage and historical 26MHz logs do
 * not attest these. There is deliberately no backend or startup hook here.
 */
#define MT6983_POWER_BOARD (1u << 0)       /* matisse/MT6983 */
#define MT6983_POWER_PROVIDER (1u << 1)    /* reviewed XNU provider, not Linux PM */
#define MT6983_POWER_PMIC (1u << 2)        /* SID4 rail selectors/mode/handshakes */
#define MT6983_POWER_CLOCK (1u << 3)       /* current RC/LG and 26/52MHz/XO path */
#define MT6983_POWER_PINMUX (1u << 4)
#define MT6983_POWER_SECURITY (1u << 5)   /* AP access and secure ownership */
#define MT6983_POWER_EXCLUSIVE (1u << 6)  /* serialized lifecycle, no radio users */
#define MT6983_POWER_OFF_BASELINE (1u << 7) /* domain off, all protect ACKs set */
#define MT6983_POWER_VOTES (1u << 8)      /* own vote/release and shared policy */
#define MT6983_POWER_REQUIRED 0x1ffu

enum mt6983_power_operation {
    MT6983_POWER_NONE = 0,
    MT6983_POWER_VRFIO18_GET, /* reference common-on target 1.7V, normal mode */
    MT6983_POWER_VCN13_GET,   /* reference common-on target 1.35V, normal mode */
    MT6983_POWER_CLOCK_GET,
    MT6983_POWER_PINMUX_GET,
    MT6983_POWER_DOMAIN_ON,
    MT6983_POWER_PROTECT,
    MT6983_POWER_DOMAIN_OFF,
    MT6983_POWER_PINMUX_PUT,
    MT6983_POWER_CLOCK_PUT,
    MT6983_POWER_VCN13_PUT,
    MT6983_POWER_VRFIO18_PUT
};

#define MT6983_POWER_VRFIO18_VOTE (1u << 0)
#define MT6983_POWER_VCN13_VOTE (1u << 1)
#define MT6983_POWER_CLOCK_VOTE (1u << 2)
#define MT6983_POWER_PINMUX_VOTE (1u << 3)
#define MT6983_POWER_DOMAIN_VOTE (1u << 4)

enum mt6983_power_effect {
    MT6983_POWER_UNKNOWN = 0, /* default for any malformed/error callback */
    MT6983_POWER_NO_EFFECT = 1, /* failure proven to have changed nothing */
    MT6983_POWER_ISSUED = 2 /* request accepted; MUST observe completion */
};

enum mt6983_power_result {
    MT6983_POWER_OK = 0,
    MT6983_POWER_ARGUMENT = -1,
    MT6983_POWER_STATE = -2,
    MT6983_POWER_PREREQUISITE = -3,
    MT6983_POWER_IO = -4,
    MT6983_POWER_TIMEOUT = -5,
    MT6983_POWER_BUDGET = -6,
    MT6983_POWER_TIME = -7,
    MT6983_POWER_PROTOCOL = -8
};

enum mt6983_power_state {
    MT6983_POWER_NEW = 0,
    MT6983_POWER_RUNNING,
    MT6983_POWER_HOST_ON, /* not IP/off-domain/firmware/radio ready */
    MT6983_POWER_CLEAN,   /* own votes released, not all shared rails off */
    MT6983_POWER_RECOVERY_REQUIRED
};

/* Callbacks must return promptly, honor deadline_us, and never retry a
 * possibly issued request. The core cannot preempt a blocked callback.
 * request is invoked ONCE per operation. Zero requires ISSUED; a nonzero
 * error permits NO_EFFECT only if there was no side effect or new vote.
 * Partial operations are UNKNOWN. observe is read-only, returns complete
 * 0/1 on success, and must confirm the entire operation, including ownership
 * and required ACK/settling, not just request register readback.
 *
 * GET acquires a private vote even if another owner already enables a rail;
 * PUT releases only that vote and preserves other users/configuration.
 * DOMAIN_ON/OFF encapsulate one reviewed provider's complete sequence. Do
 * not mix genpd global ACKs with the fallback PWR_CON ACK/order. PROTECT
 * completion means ALL required bus directions have fresh asserted ACKs.
 * DOMAIN_OFF may reset/isolate/gate/remove domain power ONLY after PROTECT;
 * no external actor may invalidate that barrier while this owner runs.
 * No EMI, RF SPI, ADIE, calibration, firmware or radio work belongs here.
 */
struct mt6983_power_io {
    void *context;
    int (*now_us)(void *, uint64_t *);
    int (*request)(void *, enum mt6983_power_operation, uint64_t deadline_us,
        enum mt6983_power_effect *);
    int (*observe)(void *, enum mt6983_power_operation, uint64_t deadline_us,
        int *complete);
};

struct mt6983_power_limits {
    uint32_t timeout_us; /* per phase; independent reserve for cleanup */
    uint32_t max_callbacks; /* request + observe; 1..1024 per phase */
    uint32_t max_polls; /* 1..256 per operation, also bounds stalled clocks */
};

struct mt6983_power_error {
    int result;
    int callback_error;
    enum mt6983_power_operation operation;
};

/* Zero-initialize once. Never reset/reuse this object to recover unknown
 * hardware state. Calls are synchronous, serial, non-reentrant; callbacks
 * must not modify it. io/limits/output must not overlap this storage.
 * held = acquired and not CONFIRMED released (a historical ledger, not a
 * physical-state measurement). uncertain takes precedence: a failed PUT may
 * already have released its vote, so never derive a retry from held. Only
 * held & ~uncertain denotes votes still confirmed owned by this transaction.
 * uncertain also includes possibly acquired votes not yet in held.
 * first_error is sticky; cleanup_error never replaces it. A refused API call
 * leaves the transaction unchanged. No automatic recovery/replay is offered.
 */
struct mt6983_power {
    enum mt6983_power_state state;
    struct mt6983_power_io io;
    struct mt6983_power_limits limits;
    uint32_t held;
    uint32_t uncertain;
    uint32_t attempted; /* operation bits whose request callback was invoked */
    uint32_t completed; /* operation bits confirmed by observe */
    uint32_t forward_callbacks;
    uint32_t cleanup_callbacks;
    struct mt6983_power_error first_error;
    struct mt6983_power_error cleanup_error;
    uint64_t last_time_us;
    int time_valid;
};

/* Checks all prerequisites/arguments before invoking ANY callback. On a
 * known-no-effect failure, unwinds confirmed votes in reverse dependency
 * order with a separate budget. Unknown completion retains all dependencies
 * and requires external recovery. Terminal transactions cannot be restarted.
 */
int mt6983_power_on(struct mt6983_power *, const struct mt6983_power_io *,
    uint32_t prerequisites, const struct mt6983_power_limits *);
/* Allowed only from HOST_ON. Requires quiescent/exclusive ownership to remain
 * valid. Failed protection or cleanup stops immediately, retaining resources.
 */
int mt6983_power_off(struct mt6983_power *);

#endif
