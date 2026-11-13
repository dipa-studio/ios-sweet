"""Actual-C fault injection for the fixed SID4 survey; no hardware access."""
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
HARNESS = r'''
#include "mt6983_pmif_survey.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define STA 0x1c0158a8ull
#define ACC 0x1c015880ull
#define DATA 0x1c015894ull
#define CLR 0x1c0158a4ull
static const unsigned commands[] = {0xc4001bcd,0xc4001f2c,0xc4001bd1,0xc4001d07,0xc4001b3f,0xc4001d0b};
struct model {
 struct mt6983_pmif_survey s;
 struct mt6983_pmif_survey_io io;
 unsigned callbacks, fail, force, reenter, phase, index, data, acc, clear;
 unsigned begin, end, stalled, late_event, busy_polls, bad_at, bad_phase;
 unsigned kinds[10000], times, force_kind, saw_failure, step;
 uint64_t time, forced;
};
static int trace(struct model *m,unsigned kind) {
 assert(m->callbacks<10000 && !m->saw_failure);
 m->kinds[++m->callbacks]=kind;
 if(m->callbacks==m->reenter) {
  struct mt6983_pmif_survey saved=m->s;
  assert(mt6983_pmif_survey_once(&m->s,&m->io)==-2);
  assert(!memcmp(&saved,&m->s,sizeof(saved)));
 }
 if(m->callbacks==m->fail) {m->saw_failure=1;return -71;}
 return 0;
}
static int now(void *ctx,uint64_t *out) {
 struct model *m=ctx;int rc=trace(m,1);if(rc)return rc;
 ++m->times;
 *out=m->callbacks==m->force ? m->forced:m->time;
 m->time+=m->step;return 0;
}
static int read32(void *ctx,uint64_t pa,uint32_t *out) {
 struct model *m=ctx;assert(pa==STA || pa==DATA);
 assert(m->begin==m->end+1);
 int rc=trace(m,2);if(rc)return rc;
 if(pa==DATA) {assert(m->phase==1&&!m->data);m->data=1;*out=0xabc00000|m->index;return 0;}
 assert(m->phase<3);
 if(m->bad_at==m->index+1 && m->bad_phase==m->phase) {*out=0x48441;return 0;}
 if(m->stalled && m->phase==m->stalled) {*out=m->phase==1 ? 0x8443:0x2844d;return 0;}
 if(m->busy_polls && m->phase && m->busy_polls-->1) {*out=0x8443;return 0;}
 *out=m->phase==1 ? 0x2844d:0x8441;return 0;
}
static int write32(void *ctx,uint64_t pa,uint32_t value) {
 struct model *m=ctx;
 assert(m->begin==m->end+1);
 if(pa==ACC)assert(m->phase==0&&value==commands[m->index]);
 else assert(pa==CLR&&value==1&&m->phase==1&&m->data);
 int rc=trace(m,3);if(rc)return rc;
 if(pa==ACC){++m->acc;m->phase=1;}else{++m->clear;m->phase=2;}
 return 0;
}
static void event(void *ctx,unsigned index,int end,const struct mt6983_pmif_probe *item) {
 struct model *m=ctx;assert(index<6&&item==&m->s.items[index]);
 if(!end){assert(!m->saw_failure&&m->begin==m->end&&index==m->begin);++m->begin;m->index=index;m->phase=0;m->data=0;}
 else {assert(m->begin==m->end+1&&index==m->end);++m->end;}
 if(m->late_event==m->begin*2-(end?0:1))m->time=100100;
 struct mt6983_pmif_survey saved=m->s;
 assert(mt6983_pmif_survey_once(&m->s,&m->io)==-2);
 assert(!memcmp(&saved,&m->s,sizeof(saved)));
}
static void setup(struct model *m) {
 memset(m,0,sizeof(*m));m->time=100;m->step=1;
 m->io=(struct mt6983_pmif_survey_io){m,now,read32,write32,event};
}
static int run(struct model *m){return mt6983_pmif_survey_once(&m->s,&m->io);}
static void sticky(struct model *m) {
 struct mt6983_pmif_survey saved=m->s;unsigned count=m->callbacks;
 assert(run(m)==-2&&m->callbacks==count&&!memcmp(&saved,&m->s,sizeof(saved)));
 assert(m->s.consumed&&m->begin==m->end&&m->acc<=6&&m->clear<=m->acc);
 for(unsigned i=m->s.completed_count+1;i<6;++i)assert(!m->s.items[i].attempted);
}
static void success(void){struct model m;setup(&m);assert(run(&m)==1);
 assert(m.acc==6&&m.clear==6&&m.begin==6&&m.end==6&&m.s.completed_count==6);
 assert(m.s.stage==9&&m.s.failed_index==-1&&m.s.deadline_us==100100);
 for(unsigned i=0;i<6;++i){assert(m.s.items[i].observed&&m.s.items[i].rdata.value==(0xabc00000|i));
 assert(m.s.items[i].wait_polls==1&&m.s.items[i].final_polls==1);}
 sticky(&m);printf("%u\n",m.callbacks);
}
static void failures(void){struct model baseline,m;setup(&baseline);assert(run(&baseline)==1);
 for(unsigned i=1;i<=baseline.callbacks;++i){setup(&m);m.fail=i;assert(run(&m)==-3);
 assert(m.callbacks==i&&m.s.callback_error==-71&&m.s.completed_count<6+1);sticky(&m);}
}
static void clocks(void){struct model b,m;setup(&b);assert(run(&b)==1);
 for(unsigned i=2;i<=b.callbacks;++i)if(b.kinds[i]==1){
 for(unsigned kind=0;kind<3;++kind){setup(&m);m.force=i;m.forced=kind==0?99:kind==1?100100:100101;
 assert(run(&m)==(kind==0?-4:-5));assert(m.callbacks==i);sticky(&m);}}
 setup(&m);m.time=UINT64_MAX-99999;m.step=0;assert(run(&m)==-4&&m.callbacks==1);sticky(&m);
 setup(&m);m.time=UINT64_MAX-100000;m.step=0;assert(run(&m)==1);sticky(&m);
 for(unsigned i=1;i<=12;++i){setup(&m);m.late_event=i;assert(run(&m)==-5);
 assert(m.s.stage==(i%2?1:8));assert(m.begin==(i+1)/2);sticky(&m);}
 setup(&m);m.step=1000;assert(run(&m)==1); /* 91 total clocks */
 setup(&m);m.step=2000;assert(run(&m)==-5&&m.s.completed_count>0&&m.s.completed_count<6);sticky(&m);
}
static void statuses(void){struct model m;
 for(unsigned i=1;i<=6;++i)for(unsigned p=0;p<3;++p){setup(&m);m.bad_at=i;m.bad_phase=p;
 assert(run(&m)==(p==0?-6:-7));assert(m.begin==i&&m.s.completed_count==i-1);
 assert(m.acc==i-(p==0)&&m.clear==i-(p!=2));sticky(&m);}
 for(unsigned p=1;p<=2;++p){setup(&m);m.step=0;m.stalled=p;assert(run(&m)==-5);
 assert(m.s.items[0].wait_polls==(p==1?256:1));assert(m.s.items[0].final_polls==(p==2?256:0));
 assert(m.acc==1&&m.clear==(p==2)&&m.begin==1);sticky(&m);}
}
static void reentry(void){struct model b,m;setup(&b);assert(run(&b)==1);
 for(unsigned i=1;i<=b.callbacks;++i){setup(&m);m.reenter=i;assert(run(&m)==1);sticky(&m);}}
static void arguments(void){struct model m;setup(&m);assert(mt6983_pmif_survey_once(0,&m.io)==-1);
 for(unsigned i=0;i<6;++i){setup(&m);switch(i){case 1:m.io.now_us=0;break;case 2:m.io.read32=0;break;
 case 3:m.io.write32=0;break;case 4:m.io.item_event=0;break;default:break;}
 if(i==5)continue;
 assert(mt6983_pmif_survey_once(&m.s,i?&m.io:0)==-1&&!m.callbacks);sticky(&m);}}
int main(int argc,char **argv){assert(argc==2);
#define CASE(n) if(!strcmp(argv[1],#n)){n();return 0;}
 CASE(success)CASE(failures)CASE(clocks)CASE(statuses)CASE(reentry)CASE(arguments)
 return 2;}
'''

@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class SurveyCoreTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='pmif-survey-')
        cls.addClassCleanup(cls.temp.cleanup)
        p = Path(cls.temp.name)
        (p / 'test.c').write_text(HARNESS)
        cls.binary = p / 'test'
        result = subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
            '-fsanitize=address,undefined', '-fno-omit-frame-pointer', '-I', str(ROOT/'xnu/wireless'),
            str(p/'test.c'), str(ROOT/'xnu/wireless/mt6983_pmif_survey.c'), '-o', str(cls.binary)],
            capture_output=True, text=True)
        if result.returncode: raise RuntimeError(result.stderr)
    def case(self, name):
        r = subprocess.run([str(self.binary), name], capture_output=True, text=True, timeout=20)
        self.assertEqual(r.returncode, 0, r.stdout+r.stderr)
    def test_six_literal_commands_and_single_consumed_session(self): self.case('success')
    def test_every_callback_failure_stops_prefix_without_retry(self): self.case('failures')
    def test_global_deadline_regression_overflow_and_marker_time(self): self.case('clocks')
    def test_every_target_status_failure_and_stalled_poll_bound(self): self.case('statuses')
    def test_callback_reentry_is_inert(self): self.case('reentry')
    def test_invalid_arguments_consume_session(self): self.case('arguments')

if __name__ == '__main__': unittest.main()
