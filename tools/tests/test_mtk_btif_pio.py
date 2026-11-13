"""Actual BTIF PIO core against injected FIFO I/O, under ASan/UBSan.

These tests verify software bounds and ownership of bytes. They do not prove
MT6983 clocks, IIR behavior, firmware readiness, or hardware communication.
"""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]

HARNESS = r'''
#include <assert.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include "mtk_btif_pio.h"

struct model {
    unsigned calls, fail_at, status_calls, reads, writes;
    uint32_t lsr[32]; size_t lsr_count, lsr_at;
    uint32_t rx_status;
    uint8_t rx[128], tx[128]; size_t rx_len, rx_at, tx_len;
    unsigned always_ready, frames;
    uint8_t captured[128]; size_t captured_len;
};
struct fixture {
    struct model model;
    uint8_t h4_buffer[64];
    struct mtk_bt_h4 decoder;
    struct mtk_btif_pio session;
    struct mtk_btif_pio_io io;
};

static int fail(struct model *model) {
    return ++model->calls == model->fail_at;
}
static int read32(void *opaque,uint32_t offset,uint32_t *value) {
    struct model *model=opaque; ++model->status_calls;
    assert(offset==0x14 || offset==8);
    if(fail(model)) return -77;
    if(offset==0x14) {
        assert(model->lsr_at<model->lsr_count);
        *value=model->lsr[model->lsr_at++];
    } else {
        *value=(model->always_ready || model->rx_at<model->rx_len)?model->rx_status:0;
    }
    return 0;
}
static int read8(void *opaque,uint32_t offset,uint8_t *value) {
    struct model *model=opaque; ++model->reads; assert(offset==0);
    assert(model->rx_at<model->rx_len);
    /* Even failure consumes a byte: completion is unknown to the engine. */
    *value=model->rx[model->rx_at++];
    return fail(model)?-77:0;
}
static int write8(void *opaque,uint32_t offset,uint8_t value) {
    struct model *model=opaque; ++model->writes; assert(offset==0);
    assert(model->tx_len<sizeof(model->tx));
    /* Emulate a store that reaches hardware before its callback fails. */
    model->tx[model->tx_len++]=value;
    return fail(model)?-77:0;
}
static void receive(void *opaque,const uint8_t *bytes,size_t length) {
    struct model *model=opaque; ++model->frames;
    assert(length<=sizeof(model->captured)-model->captured_len);
    memcpy(model->captured+model->captured_len,bytes,length);
    model->captured_len+=length;
}
static void setup(struct fixture *f) {
    memset(f,0,sizeof(*f)); f->model.rx_status=0x44;
    f->io=(struct mtk_btif_pio_io){&f->model,read32,read8,write8};
    assert(mtk_bt_h4_init(&f->decoder,f->h4_buffer,sizeof(f->h4_buffer),receive,&f->model)==0);
    assert(mtk_btif_pio_begin(&f->session,&f->io,&f->decoder,MTK_BTIF_PIO_PREREQUISITES)==0);
}
static void sticky(struct fixture *f,int expected) {
    unsigned calls=f->model.calls; size_t count=99; int drained=99;
    assert(mtk_btif_pio_tx(&f->session,(const uint8_t *)"abc",3,3,&count)==expected && count==0);
    assert(mtk_btif_pio_rx(&f->session,3,&count)==expected && count==0);
    assert(mtk_btif_pio_tx_drained(&f->session,&drained)==expected && drained==0);
    assert(f->model.calls==calls);
}
static void noio(void) {
    struct fixture f; setup(&f); size_t count=99; int drained=99;
    assert(mtk_btif_pio_tx(&f.session,NULL,1,3,&count)==MTK_BTIF_PIO_ARGUMENT && count==0);
    assert(mtk_btif_pio_tx(&f.session,(const uint8_t *)"a",1,1,NULL)==MTK_BTIF_PIO_ARGUMENT);
    assert(mtk_btif_pio_rx(&f.session,1,NULL)==MTK_BTIF_PIO_ARGUMENT);
    assert(mtk_btif_pio_tx_drained(&f.session,NULL)==MTK_BTIF_PIO_ARGUMENT);
    assert(mtk_btif_pio_tx(NULL,(const uint8_t *)"a",1,1,&count)==MTK_BTIF_PIO_ARGUMENT && count==0);
    assert(mtk_btif_pio_rx(NULL,1,&count)==MTK_BTIF_PIO_ARGUMENT && count==0);
    assert(mtk_btif_pio_tx_drained(NULL,&drained)==MTK_BTIF_PIO_ARGUMENT && drained==0);
    assert(mtk_btif_pio_tx(&f.session,NULL,0,10,&count)==0 && count==0);
    assert(mtk_btif_pio_tx(&f.session,(const uint8_t *)"a",1,0,&count)==0 && count==0);
    assert(mtk_btif_pio_rx(&f.session,0,&count)==0 && count==0);
    assert(f.model.calls==0);
    mtk_btif_pio_end(&f.session); sticky(&f,MTK_BTIF_PIO_INACTIVE);
    mtk_btif_pio_end(NULL);
    for(unsigned bit=1;bit<=32;bit<<=1) {
        assert(mtk_btif_pio_begin(&f.session,&f.io,&f.decoder,0x3f^bit)==MTK_BTIF_PIO_ARGUMENT);
        sticky(&f,MTK_BTIF_PIO_INACTIVE);
    }
    assert(mtk_btif_pio_begin(&f.session,&f.io,&f.decoder,0x7f)==MTK_BTIF_PIO_ARGUMENT);
    assert(mtk_btif_pio_begin(NULL,&f.io,&f.decoder,0x3f)==MTK_BTIF_PIO_ARGUMENT);
    assert(mtk_btif_pio_begin(&f.session,NULL,&f.decoder,0x3f)==MTK_BTIF_PIO_ARGUMENT);
    assert(mtk_btif_pio_begin(&f.session,&f.io,NULL,0x3f)==MTK_BTIF_PIO_ARGUMENT);
    struct mtk_btif_pio_io bad=f.io; bad.read8=NULL;
    assert(mtk_btif_pio_begin(&f.session,&bad,&f.decoder,0x3f)==MTK_BTIF_PIO_ARGUMENT);
    bad=f.io; bad.read32=NULL;
    assert(mtk_btif_pio_begin(&f.session,&bad,&f.decoder,0x3f)==MTK_BTIF_PIO_ARGUMENT);
    bad=f.io; bad.write8=NULL;
    assert(mtk_btif_pio_begin(&f.session,&bad,&f.decoder,0x3f)==MTK_BTIF_PIO_ARGUMENT);
    assert(f.model.calls==0);
}
static void fifo(void) {
    uint8_t data[40]; for(unsigned i=0;i<40;i++) data[i]=(uint8_t)i;
    for(unsigned kind=0;kind<3;kind++) {
        struct fixture f; setup(&f); size_t count=99;
        f.model.lsr_count=2; f.model.lsr[0]=kind==0?0x60:kind==1?0x20:0;
        f.model.lsr[1]=0;
        assert(mtk_btif_pio_tx(&f.session,data,sizeof(data),sizeof(data),&count)==MTK_BTIF_PIO_BUSY);
        size_t expected=kind==0?16:kind==1?8:0;
        assert(count==expected && f.model.tx_len==expected);
        assert(f.model.status_calls==(expected?2u:1u));
        assert(memcmp(data,f.model.tx,expected)==0);
    }
}
static void budgets(void) {
    uint8_t data[40]; for(unsigned i=0;i<40;i++) data[i]=(uint8_t)(i+1);
    for(size_t budget=0;budget<=40;budget++) {
        struct fixture f; setup(&f); size_t count;
        f.model.lsr_count=32; for(unsigned i=0;i<32;i++) f.model.lsr[i]=0x40;
        assert(mtk_btif_pio_tx(&f.session,data,40,budget,&count)==0 && count==budget);
        assert(f.model.tx_len==budget && f.model.status_calls==(budget+15)/16);
        assert(memcmp(data,f.model.tx,budget)==0);
        /* Resume only from confirmed count; exact full order after two steps. */
        size_t rest;
        assert(mtk_btif_pio_tx(&f.session,data+count,40-count,40,&rest)==0 && rest==40-count);
        assert(f.model.tx_len==40 && memcmp(data,f.model.tx,40)==0);
    }
}
static void txfault(void) {
    uint8_t data[24]; memset(data,0x5a,sizeof(data));
    /* Two status reads +24 byte writes. Failure at each individual operation. */
    for(unsigned at=1;at<=26;at++) {
        struct fixture f; setup(&f); size_t count;
        f.model.lsr_count=2; f.model.lsr[0]=f.model.lsr[1]=0x40;
        f.model.fail_at=at;
        assert(mtk_btif_pio_tx(&f.session,data,24,24,&count)==MTK_BTIF_PIO_IO);
        unsigned attempts=f.model.writes;
        unsigned last_was_status=(at==1 || at==18);
        assert(count==attempts-(last_was_status?0:1));
        assert(f.model.calls==at && f.session.io_error==-77);
        sticky(&f,MTK_BTIF_PIO_IO);
    }
}
static const uint8_t h4[]={4,0xe4,5,2,6,1,0,0,4,0x0e,0};
static void rxfault(void) {
    for(unsigned at=1;at<=2*sizeof(h4);at++) {
        struct fixture f; setup(&f); size_t count;
        memcpy(f.model.rx,h4,sizeof(h4)); f.model.rx_len=sizeof(h4);
        f.model.fail_at=at;
        assert(mtk_btif_pio_rx(&f.session,sizeof(h4),&count)==MTK_BTIF_PIO_IO);
        assert(count==(at-1)/2 && f.model.calls==at);
        assert(f.model.status_calls==(at+1)/2 && f.model.reads==at/2);
        sticky(&f,MTK_BTIF_PIO_IO);
    }
}
static void rxh4(void) {
    /* RX and timeout each work alone; NINT is not an invented veto. */
    const uint32_t indications[]={4,0x40,0x44,5};
    for(unsigned mode=0;mode<4;mode++) for(size_t budget=1;budget<=sizeof(h4)+1;budget++) {
        struct fixture f; setup(&f); size_t total=0,count;
        f.model.rx_status=indications[mode];
        memcpy(f.model.rx,h4,sizeof(h4)); f.model.rx_len=sizeof(h4);
        while(total<sizeof(h4)) {
            assert(mtk_btif_pio_rx(&f.session,budget,&count)==0);
            assert(count>0 && count<=budget); total+=count;
        }
        assert(f.model.frames==2 && f.model.captured_len==sizeof(h4));
        assert(memcmp(f.model.captured,h4,sizeof(h4))==0);
        assert(mtk_btif_pio_rx(&f.session,1,&count)==0 && count==0);
        assert(f.model.reads==sizeof(h4));
    }
    /* A permanently asserted indication is bounded by caller's budget. */
    struct fixture f; setup(&f); size_t count;
    f.model.always_ready=1; f.model.rx_len=sizeof(h4); memcpy(f.model.rx,h4,sizeof(h4));
    assert(mtk_btif_pio_rx(&f.session,5,&count)==0 && count==5);
    assert(f.model.status_calls==5 && f.model.reads==5 && f.model.frames==0);
    /* A framing error locks the session before reading a possible new frame. */
    setup(&f); f.model.rx[0]=0xff; memcpy(f.model.rx+1,h4,sizeof(h4)); f.model.rx_len=1+sizeof(h4);
    assert(mtk_btif_pio_rx(&f.session,64,&count)==MTK_BTIF_PIO_FRAME && count==1);
    assert(f.model.status_calls==1 && f.model.reads==1 && f.model.frames==0);
    sticky(&f,MTK_BTIF_PIO_FRAME);
    /* Caller simulates hardware reset+drain; begin may now discard H4 state. */
    f.model.rx_at=0; f.model.rx_len=sizeof(h4); memcpy(f.model.rx,h4,sizeof(h4));
    assert(mtk_btif_pio_begin(&f.session,&f.io,&f.decoder,0x3f)==0);
    assert(mtk_btif_pio_rx(&f.session,sizeof(h4),&count)==0 && count==sizeof(h4));
    assert(f.model.frames==2);
}
static void drain(void) {
    const uint32_t statuses[]={0,0x20,0x40,0x60};
    for(unsigned i=0;i<4;i++) {
        struct fixture f; setup(&f); int drained=99;
        f.model.lsr[0]=statuses[i]; f.model.lsr_count=1;
        assert(mtk_btif_pio_tx_drained(&f.session,&drained)==0);
        assert(drained==((statuses[i]&0x40)!=0));
        assert(f.model.calls==1 && f.model.status_calls==1 && f.model.reads==0 && f.model.writes==0);
    }
    struct fixture f; setup(&f); int drained=99;
    f.model.fail_at=1;
    assert(mtk_btif_pio_tx_drained(&f.session,&drained)==MTK_BTIF_PIO_IO && drained==0);
    sticky(&f,MTK_BTIF_PIO_IO);
}
int main(int argc,char **argv) {
    assert(argc==2);
    if(!strcmp(argv[1],"noio")) noio();
    else if(!strcmp(argv[1],"fifo")) fifo();
    else if(!strcmp(argv[1],"budgets")) budgets();
    else if(!strcmp(argv[1],"txfault")) txfault();
    else if(!strcmp(argv[1],"rxfault")) rxfault();
    else if(!strcmp(argv[1],"rxh4")) rxh4();
    else if(!strcmp(argv[1],"drain")) drain();
    else assert(0);
    return 0;
}
'''


class BluetoothPioTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which("clang")
        if not compiler:
            raise unittest.SkipTest("clang is required")
        cls.temp = tempfile.TemporaryDirectory(prefix="mtk-btif-pio-")
        work = Path(cls.temp.name)
        (work / "harness.c").write_text(HARNESS)
        cls.binary = work / "test"
        subprocess.run([
            compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-g", "-O1",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
            "-I", str(ROOT / "xnu/wireless"), str(work / "harness.c"),
            str(ROOT / "xnu/wireless/mtk_btif_pio.c"),
            str(ROOT / "xnu/wireless/mtk_bt_h4.c"), "-o", str(cls.binary),
        ], check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_case(self, name):
        result = subprocess.run([str(self.binary), name], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_invalid_inactive_and_zero_budget_never_do_io(self):
        self.run_case("noio")

    def test_temt_16_thre_8_and_busy(self):
        self.run_case("fifo")

    def test_every_tx_budget_and_confirmed_partial_resume(self):
        self.run_case("budgets")

    def test_every_tx_io_failure_reports_only_confirmed_bytes_and_is_sticky(self):
        self.run_case("txfault")

    def test_every_rx_io_failure_reports_only_confirmed_bytes_and_is_sticky(self):
        self.run_case("rxfault")

    def test_h4_fragmentation_rx_indications_stuck_status_and_reset(self):
        self.run_case("rxh4")

    def test_tx_drained_requires_temt_and_read_failure_is_sticky(self):
        self.run_case("drain")


if __name__ == "__main__":
    unittest.main()
