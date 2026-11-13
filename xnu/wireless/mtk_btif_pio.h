#ifndef SWEET_MTK_BTIF_PIO_H
#define SWEET_MTK_BTIF_PIO_H

#include <stddef.h>
#include <stdint.h>
#include "mtk_bt_h4.h"

/* Caller attests these prerequisites before begin, after a real transport
 * reset/drain boundary. This engine never establishes them or touches clocks,
 * power, DMA, FIFO configuration, interrupt enables, or GIC state.
 * DMA_STOPPED also attests TX/RX PIO mode (BTIF DMA_EN bits clear), actual
 * APDMA stopped, hardware TX FIFO16 and TX threshold8. THRE=>8 depends on
 * that threshold. No deep idle/FW sleep or clock release while active.
 * RX indication must remain configured as the vendor expects (IER_RXFEN);
 * mask interrupt DELIVERY at GIC. IIR behavior with IER=0 is unverified.
 */
#define MTK_BTIF_PIO_BGF_READY (1u << 0)
#define MTK_BTIF_PIO_CLOCK_HELD (1u << 1)
#define MTK_BTIF_PIO_DRIVER_OWNS (1u << 2)
#define MTK_BTIF_PIO_DMA_STOPPED (1u << 3)
#define MTK_BTIF_PIO_RX_INDICATION (1u << 4)
#define MTK_BTIF_PIO_GIC_MASKED (1u << 5)
#define MTK_BTIF_PIO_PREREQUISITES 0x3fu

enum mtk_btif_pio_result {
    MTK_BTIF_PIO_OK = 0,
    MTK_BTIF_PIO_BUSY = 1,
    MTK_BTIF_PIO_ARGUMENT = -1,
    MTK_BTIF_PIO_INACTIVE = -2,
    MTK_BTIF_PIO_IO = -3,
    MTK_BTIF_PIO_FRAME = -4
};

/* Offsets are relative to the caller's BTIF mapping. No direct MMIO occurs.
 * Return zero only on confirmed completion. A failed byte callback may have
 * consumed/written its byte: that completion is unknown, so the session is
 * poisoned and must never replay/retry it. Counts include confirmed bytes only.
 */
struct mtk_btif_pio_io {
    void *context;
    int (*read32)(void *, uint32_t offset, uint32_t *);
    int (*read8)(void *, uint32_t offset, uint8_t *);
    int (*write8)(void *, uint32_t offset, uint8_t);
};

struct mtk_btif_pio {
    struct mtk_btif_pio_io io;
    struct mtk_bt_h4 *decoder;
    int active;
    int error;
    int io_error;
};

/* decoder must already be initialized by mtk_bt_h4_init. session must be
 * zero-initialized or previously initialized before calling transfer/end.
 * Serial owner only; callbacks must not reenter or mutate this session or its
 * H4 decoder. begin resets H4 state, so call only after underlying hardware is
 * reset/drained and all prerequisites reestablished, never as a byte retry.
 * session/io/decoder and data/output storage must not overlap.
 */
int mtk_btif_pio_begin(struct mtk_btif_pio *,
    const struct mtk_btif_pio_io *, struct mtk_bt_h4 *, unsigned prerequisites);
void mtk_btif_pio_end(struct mtk_btif_pio *);
/* Each call transfers at most budget bytes. TX returns BUSY when a readiness
 * check blocks further work, possibly after confirmed partial progress.
 * Budget exhaustion is OK, with pending bytes owned by the caller.
 */
int mtk_btif_pio_tx(struct mtk_btif_pio *, const uint8_t *, size_t length,
    size_t budget, size_t *written);
/* RX checks IIR before EVERY byte and forwards each confirmed byte to H4.
 * An asserted/stuck IIR cannot exceed budget. Empty RX returns OK/read=0.
 */
int mtk_btif_pio_rx(struct mtk_btif_pio *, size_t budget, size_t *read);
/* PIO TEMT only: this does not establish DMA idle or grant FW ownership. */
int mtk_btif_pio_tx_drained(struct mtk_btif_pio *, int *drained);

#endif
