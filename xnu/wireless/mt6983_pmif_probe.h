#ifndef SWEET_MT6983_PMIF_PROBE_H
#define SWEET_MT6983_PMIF_PROBE_H

#include <stdint.h>

/* UNVALIDATED diagnostic experiment, separate from mt6983_pmif_read.
 * Fixed MT6685 SID9 register07f4, using the pinned MT6983 SWINF2 handshake.
 * No PMIC write opcode, WDATA, IRQ/error clear, reset or recovery is offered.
 * The only writes are one read ACC and one VLD_CLR after its observed RDATA.
 */
#define MT6983_PMIF_PROBE_STA UINT64_C(0x1c0158a8)
#define MT6983_PMIF_PROBE_RDATA UINT64_C(0x1c015894)
#define MT6983_PMIF_PROBE_ACC UINT64_C(0x1c015880)
#define MT6983_PMIF_PROBE_CLR UINT64_C(0x1c0158a4)
#define MT6983_PMIF_PROBE_COMMAND UINT32_C(0xc90007f4)
#define MT6983_PMIF_PROBE_TIMEOUT_US 100000u
#define MT6983_PMIF_PROBE_MAX_POLLS 256u

enum mt6983_pmif_probe_result {
    /* Merely completed the raw observation/handshake; NEVER valid PMIC data. */
    MT6983_PMIF_PROBE_OBSERVED = 1,
    MT6983_PMIF_PROBE_ARGUMENT = -1,
    MT6983_PMIF_PROBE_REUSED = -2,
    MT6983_PMIF_PROBE_IO = -3,
    MT6983_PMIF_PROBE_TIME = -4,
    MT6983_PMIF_PROBE_TIMEOUT = -5,
    MT6983_PMIF_PROBE_INITIAL = -6,
    MT6983_PMIF_PROBE_PROTOCOL = -7
};

struct mt6983_pmif_probe_io {
    void *context;
    int (*now_us)(void *, uint64_t *);
    int (*read32)(void *, uint64_t, uint32_t *);
    int (*write32)(void *, uint64_t, uint32_t);
};

/* Flags describe the most recent attempt for this slot. value retains the last
 * successful read callback's full raw word, including a late word. returned
 * only means the callback returned to C; io_ok means it returned zero; timely
 * additionally means the post-callback clock passed. None is PMIC validity.
 */
struct mt6983_pmif_probe_sample {
    uint32_t value;
    int attempted;
    int returned;
    int io_ok;
    int timely;
};

struct mt6983_pmif_probe {
    struct mt6983_pmif_probe_io io;
    struct mt6983_pmif_probe_sample initial;
    struct mt6983_pmif_probe_sample response;
    struct mt6983_pmif_probe_sample final;
    struct mt6983_pmif_probe_sample rdata;
    uint64_t first_us;
    uint64_t last_us;
    uint64_t deadline_us;
    uint64_t failed_address;
    uint32_t clock_calls;
    uint32_t read_calls;
    uint32_t write_calls;
    uint32_t wait_polls;
    uint32_t final_polls;
    int attempted;
    int time_valid;
    int acc_attempted;
    int acc_returned;
    int acc_io_ok;
    int acc_timely;
    int clear_attempted;
    int clear_returned;
    int clear_io_ok;
    int clear_timely;
    int observed;
    int result;
    int callback_error;
};

/* Zero-initialize ONCE for the whole boot. Every non-NULL call attempt consumes
 * the object, even bad arguments or OBSERVED; all later calls return REUSED
 * without callbacks or ledger changes. Callbacks must be bounded and must not
 * modify or overlap this object; the core cannot preempt a blocking callback.
 * Caller must exclusively serialize every local AP user of SWINF2 throughout
 * this interval. Remote ownership, target permission, noack/parity/MPU error
 * attribution and PMIC data validity remain UNKNOWN. This API grants no proof
 * bits and its raw RDATA must never control rails or establish radio readiness.
 * No hardware backend or startup hook is installed by this file.
 */
int mt6983_pmif_probe_once(struct mt6983_pmif_probe *,
    const struct mt6983_pmif_probe_io *);

#endif
