#ifndef SWEET_MT6983_PMIF_SURVEY_H
#define SWEET_MT6983_PMIF_SURVEY_H
#include "mt6983_pmif_probe.h"

#define MT6983_PMIF_SURVEY_COUNT 6u
/* A separate fixed SID4 experiment; the frozen SID9 probe is not invoked.
 * All results are UNVALIDATED, including OBSERVED. No raw byte grants any
 * strict-reader proof, selects a voltage, or establishes radio readiness.
 */
enum mt6983_pmif_survey_stage {
    MT6983_SURVEY_SETUP, MT6983_SURVEY_BEGIN, MT6983_SURVEY_INITIAL,
    MT6983_SURVEY_ACC, MT6983_SURVEY_RESPONSE, MT6983_SURVEY_RDATA,
    MT6983_SURVEY_CLEAR, MT6983_SURVEY_FINAL, MT6983_SURVEY_END,
    MT6983_SURVEY_DONE
};
struct mt6983_pmif_survey_io {
    void *context;
    int (*now_us)(void *, uint64_t *);
    int (*read32)(void *, uint64_t, uint32_t *);
    int (*write32)(void *, uint64_t, uint32_t);
    /* Diagnostic only, no MMIO or session mutation. end=0 announces a target;
     * end=1 emits its terminal ledger, also on failure. Time spent in these
     * callbacks is included in the single deadline. On failure the final
     * ledger callback is still allowed, but no further transaction callback.
     */
    void (*item_event)(void *, unsigned int, int end,
        const struct mt6983_pmif_probe *);
};
struct mt6983_pmif_survey {
    struct mt6983_pmif_survey_io io;
    /* Reuse the ledger layout only, never probe_once or per-item deadlines. */
    struct mt6983_pmif_probe items[MT6983_PMIF_SURVEY_COUNT];
    uint64_t first_us, last_us, deadline_us, failed_address;
    uint32_t clock_calls, attempted_count, completed_count;
    enum mt6983_pmif_survey_stage stage;
    int consumed, failed_index, result, callback_error;
};
/* Zero initialize ONCE per boot. Any non-NULL attempt permanently consumes
 * the session. One global 100 ms deadline; <=256 polls per phase per target;
 * abort on the first error, never retry, force-clear, recover or reset time.
 * Fixed order SID4: 1bcd,1f2c,1bd1,1d07,1b3f,1d0b. Only read ACC/normal CLR.
 * Caller excludes all local SWINF2 clients. Other EEs, target permission,
 * clock stability and error attribution remain unknown. Callbacks must be
 * bounded: software cannot preempt hung MMIO or a blocking diagnostic write.
 */
int mt6983_pmif_survey_once(struct mt6983_pmif_survey *,
    const struct mt6983_pmif_survey_io *);
#endif
