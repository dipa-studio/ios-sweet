/* PIO transfer semantics: MiCode/Xiaomi_Kernel_OpenSource,
 * 270b84910b941bf75490fccdb5fb2b3021dd7cbf,
 * drivers/misc/mediatek/btif/common/{btif_plat.c,plat_inc/btif_priv.h}.
 * This bounded core contains no hardware initialization or direct mappings.
 */
#include "mtk_btif_pio.h"

#define BTIF_DATA 0x00u
#define BTIF_IIR 0x08u
#define BTIF_LSR 0x14u
#define BTIF_IIR_RX_MASK 0x44u /* RX=1<<2, timeout=0x11<<2 */
#define BTIF_LSR_THRE 0x20u
#define BTIF_LSR_TEMT 0x40u

static int
ready(struct mtk_btif_pio *session)
{
    if (!session)
        return MTK_BTIF_PIO_ARGUMENT;
    if (!session->active)
        return MTK_BTIF_PIO_INACTIVE;
    return session->error;
}

static int
io_failed(struct mtk_btif_pio *session, int error)
{
    session->io_error = error;
    session->error = MTK_BTIF_PIO_IO;
    return session->error;
}

int
mtk_btif_pio_begin(struct mtk_btif_pio *session,
    const struct mtk_btif_pio_io *io, struct mtk_bt_h4 *decoder,
    unsigned prerequisites)
{
    if (!session)
        return MTK_BTIF_PIO_ARGUMENT;
    session->active = 0;
    session->error = 0;
    session->io_error = 0;
    if (!io || !io->read32 || !io->read8 || !io->write8 || !decoder ||
        prerequisites != MTK_BTIF_PIO_PREREQUISITES)
        return MTK_BTIF_PIO_ARGUMENT;
    mtk_bt_h4_reset(decoder);
    if (decoder->error)
        return MTK_BTIF_PIO_ARGUMENT;
    session->io = *io;
    session->decoder = decoder;
    session->active = 1;
    return MTK_BTIF_PIO_OK;
}

void
mtk_btif_pio_end(struct mtk_btif_pio *session)
{
    if (session)
        session->active = 0;
}

int
mtk_btif_pio_tx(struct mtk_btif_pio *session, const uint8_t *bytes,
    size_t length, size_t budget, size_t *written)
{
    size_t count = 0;
    int result;
    if (!written)
        return MTK_BTIF_PIO_ARGUMENT;
    *written = 0;
    if (!bytes && length)
        return MTK_BTIF_PIO_ARGUMENT;
    result = ready(session);
    if (result)
        return result;
    while (count < length && count < budget) {
        uint32_t status;
        size_t room, i;
        int error = session->io.read32(session->io.context, BTIF_LSR, &status);
        if (error)
            return io_failed(session, error);
        if (status & BTIF_LSR_TEMT)
            room = 16;
        else if (status & BTIF_LSR_THRE)
            room = 8;
        else
            return MTK_BTIF_PIO_BUSY;
        if (room > length - count)
            room = length - count;
        if (room > budget - count)
            room = budget - count;
        for (i = 0; i < room; i++) {
            error = session->io.write8(session->io.context, BTIF_DATA,
                bytes[count]);
            if (error)
                return io_failed(session, error);
            count++;
            *written = count;
        }
    }
    return MTK_BTIF_PIO_OK;
}

int
mtk_btif_pio_rx(struct mtk_btif_pio *session, size_t budget, size_t *read)
{
    size_t count = 0;
    int result;
    if (!read)
        return MTK_BTIF_PIO_ARGUMENT;
    *read = 0;
    result = ready(session);
    if (result)
        return result;
    while (count < budget) {
        uint32_t status;
        uint8_t byte;
        int error = session->io.read32(session->io.context, BTIF_IIR, &status);
        if (error)
            return io_failed(session, error);
        /* Follow the vendor's indication bits; no invented NINT gate. */
        if (!(status & BTIF_IIR_RX_MASK))
            break;
        error = session->io.read8(session->io.context, BTIF_DATA, &byte);
        if (error)
            return io_failed(session, error);
        count++;
        *read = count;
        if (mtk_bt_h4_feed(session->decoder, &byte, 1, 0)) {
            session->error = MTK_BTIF_PIO_FRAME;
            return session->error;
        }
    }
    return MTK_BTIF_PIO_OK;
}

int
mtk_btif_pio_tx_drained(struct mtk_btif_pio *session, int *drained)
{
    uint32_t status;
    int error, result;
    if (!drained)
        return MTK_BTIF_PIO_ARGUMENT;
    *drained = 0;
    result = ready(session);
    if (result)
        return result;
    error = session->io.read32(session->io.context, BTIF_LSR, &status);
    if (error)
        return io_failed(session, error);
    *drained = (status & BTIF_LSR_TEMT) != 0;
    return MTK_BTIF_PIO_OK;
}
