/* Pinned vendor MT6983 genpd first-on order; hardware experiment only.
 * MT6363: VRFIO18 selector11 then EN; VCN13 selector4 preserved because the
 * production consumer's 1.35V request is rejected by its voltage table.
 * No fabricated proof flags are passed to the separate strict APIs.
 */
#include "mt6983_conninfra_bringup.h"
#define STA UINT64_C(0x1c0158a8)
#define ACC UINT64_C(0x1c015880)
#define DATA UINT64_C(0x1c015894)
#define WDATA UINT64_C(0x1c015884)
#define CLR UINT64_C(0x1c0158a4)
#define PWR UINT64_C(0x1c001e04)
#define ERR (1u << 18)
#define PMIC(reg) (UINT64_C(0x400000000) | (reg))

static int fail(struct mt6983_bringup *s, int result, int raw, uint64_t pa)
{
    if (!s->result) {
        s->result = result; s->callback_error = raw; s->failed_address = pa;
    }
    return s->result;
}
static int tick(struct mt6983_bringup *s, uint64_t pa)
{
    uint64_t now = 0;
    int rc;
    ++s->clock_calls;
    rc = s->io.now_us(s->io.context, &now);
    if (rc) return fail(s, MT6983_BRINGUP_IO, rc, pa);
    if (now < s->last_us) return fail(s, MT6983_BRINGUP_TIME, 0, pa);
    s->last_us = now;
    if (now >= s->deadline) return fail(s, MT6983_BRINGUP_TIMEOUT, 0, pa);
    return 0;
}
static void event(struct mt6983_bringup *s, uint32_t code, uint64_t a, uint64_t b)
{ s->io.event(s->io.context, code, a, b); }
static int step(struct mt6983_bringup *s, unsigned int n)
{ s->step = n; event(s, 500, n, 0); return tick(s, 0); }
static int rd(struct mt6983_bringup *s, uint64_t pa, uint32_t *out)
{
    int rc;
    if (tick(s, pa)) return s->result;
    ++s->reads; rc = s->io.read32(s->io.context, pa, out);
    if (rc) return fail(s, MT6983_BRINGUP_IO, rc, pa);
    return tick(s, pa);
}
static int wr(struct mt6983_bringup *s, uint64_t pa, uint32_t value)
{
    int rc;
    if (tick(s, pa)) return s->result;
    ++s->writes; rc = s->io.write32(s->io.context, pa, value);
    if (rc) return fail(s, MT6983_BRINGUP_IO, rc, pa);
    return tick(s, pa);
}
static int pause_us(struct mt6983_bringup *s, uint32_t us)
{
    if (tick(s, 0)) return s->result;
    s->io.delay_us(s->io.context, us);
    return tick(s, 0);
}
static int sample(struct mt6983_bringup *s, uint64_t pa, uint32_t *v)
{
    if (rd(s, pa, v)) return s->result;
    event(s, 501, pa, *v); return tick(s, pa);
}
static int write_record(struct mt6983_bringup *s, uint64_t pa, uint32_t value)
{
    event(s, 502, pa, value);
    if (wr(s, pa, value)) return s->result;
    event(s, 503, pa, value); return tick(s, pa);
}
static int healthy_idle(uint32_t v)
{
    return !(v & (14u | ERR | (1u << 17) | (15u << 11) | 0x30u)) &&
        (v & 0x41u) == 0x41u && (v & 0x780u);
}
static int pmif_wait(struct mt6983_bringup *s, int response)
{
    unsigned int i;
    for (i = 0; i < 256; ++i) {
        if (rd(s, STA, &s->last_status)) return s->result;
        if ((s->last_status & ERR) || !(s->last_status & 1))
            return fail(s, MT6983_BRINGUP_PROTOCOL, 0, STA);
        if (response && (s->last_status & 14) == 12) return 0;
        if (!response && (s->last_status & 14) == 0) {
            if (healthy_idle(s->last_status)) return 0;
            /* The FSM can reach idle before s_busy drops (2611:0x28441).
             * Wait for the complete idle condition, without clearing again
             * or issuing another command. Error/disable still stops above. */
        }
        if (pause_us(s, 2)) return s->result;
    }
    return fail(s, MT6983_BRINGUP_TIMEOUT, 0, STA);
}
static int pmic_read(struct mt6983_bringup *s, uint16_t addr, uint32_t *value)
{
    if (rd(s, STA, &s->last_status)) return s->result;
    if (!healthy_idle(s->last_status)) return fail(s, MT6983_BRINGUP_PROTOCOL, 0, STA);
    if (wr(s, ACC, 0xc4000000u | addr) || pmif_wait(s, 1) ||
        rd(s, DATA, value) || wr(s, CLR, 1) || pmif_wait(s, 0)) return s->result;
    event(s, 501, PMIC(addr), *value);
    return tick(s, PMIC(addr));
}
static int pmic_expect(struct mt6983_bringup *s, uint16_t addr, uint32_t want)
{
    uint32_t value;
    if (pmic_read(s, addr, &value)) return s->result;
    return value == want ? 0 : fail(s, MT6983_BRINGUP_READBACK, 0, PMIC(addr));
}
static int pmic_write(struct mt6983_bringup *s, uint16_t addr, uint8_t value)
{
    /* Separate fixed write allowlist: no trim, OC/IRQ, SET/CLR or PMIC unlock. */
    if (!((addr == 0x1f2c && value == 11) ||
        ((addr == 0x1bcd || addr == 0x1d07) && value == 1)))
        return fail(s, MT6983_BRINGUP_ARGUMENT, 0, PMIC(addr));
    if (rd(s, STA, &s->last_status)) return s->result;
    if (!healthy_idle(s->last_status)) return fail(s, MT6983_BRINGUP_PROTOCOL, 0, STA);
    event(s, 502, PMIC(addr), value);
    if (wr(s, WDATA, value)) return s->result;
    ++s->target_writes; /* Attempted command; even failure may have side effects. */
    if (wr(s, ACC, 0xe4000000u | addr) || pause_us(s, 2) || pmif_wait(s, 0)) return s->result;
    /* Write-idle alone is not a target acknowledgement. Separate readback. */
    if (pmic_expect(s, addr, value)) return s->result;
    event(s, 503, PMIC(addr), value); return tick(s, PMIC(addr));
}
static int rmw(struct mt6983_bringup *s, uint64_t pa, uint32_t mask, uint32_t value)
{
    uint32_t old, actual;
    if (rd(s, pa, &old) || write_record(s, pa, (old & ~mask) | value) ||
        sample(s, pa, &actual)) return s->result;
    return (actual & mask) == value ? 0 : fail(s, MT6983_BRINGUP_READBACK, 0, pa);
}
static int poll(struct mt6983_bringup *s, uint64_t pa, uint32_t mask, uint32_t want)
{
    uint32_t value = 0;
    unsigned int i;
    for (i = 0; i < 256; ++i) {
        if (rd(s, pa, &value)) return s->result;
        if ((value & mask) == want) {
            event(s, 501, pa, value); return tick(s, pa);
        }
        if (pause_us(s, 20)) return s->result;
    }
    event(s, 501, pa, value);
    return fail(s, MT6983_BRINGUP_TIMEOUT, 0, pa);
}
int mt6983_conninfra_bringup_once(struct mt6983_bringup *s,
    const struct mt6983_bringup_io *io)
{
    uint32_t value;
    uint64_t now = 0;
    unsigned int i;
    int rc;
    static const uint16_t regs[] = {0x1bcd,0x1f2c,0x1bd1,0x1d07,0x1b3f,0x1d0b};
    static const uint8_t cold[] = {0,12,0,0,4,0};
    if (!s) return MT6983_BRINGUP_ARGUMENT;
    if (s->consumed) return MT6983_BRINGUP_REUSED;
    s->consumed = 1;
    if (!io || !io->read32 || !io->write32 || !io->now_us || !io->delay_us || !io->event)
        return fail(s, MT6983_BRINGUP_ARGUMENT, 0, 0);
    s->io = *io; ++s->clock_calls; rc = io->now_us(io->context, &now);
    if (rc) return fail(s, MT6983_BRINGUP_IO, rc, 0);
    if (now > UINT64_MAX - 1000000) return fail(s, MT6983_BRINGUP_TIME, 0, 0);
    s->last_us = now; s->deadline = now + 1000000;
    if (step(s, 1) || sample(s, PWR, &value)) return s->result;
    if ((value & 0xc000001f) != 0x12) return fail(s, MT6983_BRINGUP_BASELINE, 0, PWR);
    if (sample(s, 0x1c001f34, &value)) return s->result;
    if (value & 2) return fail(s, MT6983_BRINGUP_BASELINE, 0, 0x1c001f34);
    if (sample(s, 0x1c001f38, &value)) return s->result;
    if (value & 2) return fail(s, MT6983_BRINGUP_BASELINE, 0, 0x1c001f38);
    if (step(s, 2)) return s->result;
    /* Vendor mtk-spmi-pmic reads PMIC_SWCID at 0x0b without an ID-value
     * check. Record it; do not invent an expected revision byte. */
    if (pmic_read(s, 0x000b, &value)) return s->result;
    for (i = 0; i < sizeof(regs)/sizeof(regs[0]); ++i)
        if (pmic_expect(s, regs[i], cold[i])) return s->result;
    /* Program only the disabled rail. LP is already zero in both baselines. */
    if (step(s, 3) || pmic_write(s, 0x1f2c, 11) || pmic_write(s, 0x1bcd, 1) ||
        pause_us(s, 1000) || pmic_read(s, 0x1bd1, &value)) return s->result;
    if (step(s, 4) || pmic_write(s, 0x1d07, 1) || pause_us(s, 1000) ||
        pmic_read(s, 0x1d0b, &value) || pmic_expect(s, 0x1b3f, 4)) return s->result;
    /* Co-clock board: no TCXO GPIO or physical26/52MHz assertion. */
    if (step(s, 5) || rmw(s, 0x100054a0, 0x77777000, 0x11111000) ||
        rmw(s, 0x100054b0, 0x777777, 0x111111) ||
        rmw(s, 0x11c30000, 0x7ff8, 0x1248) || write_record(s, 0x11c30038, 12)) return s->result;
    /* Matched genpd backend: two requests, BOTH global ACKs before clocks/reset.
     * No invented SPM key write and no fallback PWR_CON ACK polling. */
    if (step(s, 6)) return s->result;
    s->domain_requested = 1;
    if (rmw(s, PWR, 4, 4) || rmw(s, PWR, 8, 8) ||
        poll(s, 0x1c001f34, 2, 2) || poll(s, 0x1c001f38, 2, 2)) return s->result;
    if (step(s, 7) || rmw(s, PWR, 16, 0) || rmw(s, PWR, 2, 0) || rmw(s, PWR, 1, 1)) return s->result;
    /* Four BUS_PROT_IGN entries in reverse order, as genpd. Direct alias writes. */
    if (step(s, 8) || write_record(s, 0x10001c48, 0x100) ||
        write_record(s, 0x10001c98, 1) || write_record(s, 0x10001c58, 0x1000) ||
        write_record(s, 0x10001c98, 2)) return s->result;
    if (step(s, 9) || write_record(s, 0x10000158, 15) ||
        write_record(s, 0x10000154, 1) || write_record(s, 0x1000000c, 0x40000) ||
        pause_us(s, 5000)) return s->result;
    /* Vendor consys_check_conninfra_on_domain gates RX bit0 and TX bit12.
     * genpd BUS_PROT_IGN explicitly skips clear ACKs: c9c bit1 remained set
     * in trial2610 despite completed power ACKs. Record the other status,
     * but do not invent an additional clear-ACK requirement. */
    if (step(s, 10) || poll(s, 0x10001c9c, 1, 0) ||
        poll(s, 0x10001c5c, 0x1000, 0) || sample(s, 0x10001c4c, &value) ||
        poll(s, PWR, 0x1f, 13)) return s->result;
    if (step(s, 11)) return s->result;
    for (i = 0; i < 4; ++i) {
        if (rd(s, 0x18023000, &value) || write_record(s, 0x18023000, value | 1) ||
            pause_us(s, 20) || sample(s, 0x18023000, &value)) return s->result;
        if ((value & 6) == 6) break;
        if (pause_us(s, 1000)) return s->result;
    }
    if ((value & 6) != 6) return fail(s, MT6983_BRINGUP_TIMEOUT, 0, 0x18023000);
    s->clocks_observed = 1;
    if (step(s, 12) || poll(s, 0x18011000, UINT32_MAX, 0x02050100)) return s->result;
    s->ip_version = 0x02050100;
    if (step(s, 13)) return s->result;
    s->result = MT6983_BRINGUP_OK;
    return s->result;
}
