#ifndef SWEET_MT6983_CONNINFRA_BRINGUP_H
#define SWEET_MT6983_CONNINFRA_BRINGUP_H
#include <stdint.h>

/* Fixed board experiment, not the validated PMIF/provider API. The backend
 * reserves the AP lane for this boot. No firmware, EMI or radio operation.
 * Failure leaves hardware as recorded until a board reset; it never guesses
 * a rollback of an operation whose completion is unknown. */
struct mt6983_bringup_io {
    void *context;
    int (*read32)(void *, uint64_t, uint32_t *);
    int (*write32)(void *, uint64_t, uint32_t);
    int (*now_us)(void *, uint64_t *);
    void (*delay_us)(void *, uint32_t);
    void (*event)(void *, uint32_t, uint64_t, uint64_t);
};
enum { MT6983_BRINGUP_OK = 1, MT6983_BRINGUP_ARGUMENT = -1,
    MT6983_BRINGUP_REUSED = -2, MT6983_BRINGUP_IO = -3,
    MT6983_BRINGUP_TIME = -4, MT6983_BRINGUP_TIMEOUT = -5,
    MT6983_BRINGUP_BASELINE = -6, MT6983_BRINGUP_PROTOCOL = -7,
    MT6983_BRINGUP_READBACK = -8 };
/* Marker ABI1: 500 step, 501 raw read, 502 write intent, 503 write returned.
 * PMIC read/write events use (4<<32)|register as address; AP uses PA.
 * a step is announced before any IO, even a potentially blocking MMIO.
 */
struct mt6983_bringup {
    struct mt6983_bringup_io io;
    uint64_t deadline, last_us, failed_address;
    uint32_t step, last_status, reads, writes, clock_calls, ip_version;
    uint32_t target_writes, domain_requested, clocks_observed;
    int consumed, result, callback_error;
};
/* One attempt. Global 1 s deadline includes diagnostics. Each poll <=256;
 * callbacks must be bounded because software cannot preempt a hung MMIO.
 * Success means fresh detector6 and IP02050100, not WLAN/BT readiness. */
int mt6983_conninfra_bringup_once(struct mt6983_bringup *,
    const struct mt6983_bringup_io *);
#endif
