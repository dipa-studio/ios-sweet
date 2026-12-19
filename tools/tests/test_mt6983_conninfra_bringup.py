"""Execute the bring-up core and board wrapper against a fault-injected bus."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest
from tools.tests.test_sweet_wireless import HEADERS

ROOT = Path(__file__).resolve().parents[2]
MODEL = r'''
#include "mt6983_conninfra_bringup.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#define STA 0x1c0158a8ull
#define ACC 0x1c015880ull
#define DATA 0x1c015894ull
#define WD 0x1c015884ull
#define CLR 0x1c0158a4ull
#define PWR 0x1c001e04ull
static struct {
 struct mt6983_bringup own, *s;
 struct mt6983_bringup_io io;
 unsigned calls, fail, failed, kinds[10000], jump, regress, marks, late;
 unsigned phase, target, data, wdata, targets, reads, writes, conn, ip, settling, settle;
 unsigned bad_read, pmic_reads, stall, bad_status, noack, protect, detector, ignored;
 unsigned detector_tries, ack_reads, protection_writes, pwr_writes;
 uint64_t now;
 uint32_t pmic[8192], pwr, pins[3], prot[3];
 struct {unsigned code; uint64_t a,b;} events[160];
} m;
static int call(unsigned kind) {
 assert(!m.failed && m.calls+1<10000);m.kinds[++m.calls]=kind;
 if(m.calls==m.fail){m.failed=1;return -71;}return 0;
}
static int model_now(void *ctx,uint64_t *out) {
 (void)ctx;int rc=call(1);if(rc)return rc;
 *out=m.calls==m.jump?1000100:m.calls==m.regress?0:m.now++;return 0;
}
static int model_read(void *ctx,uint64_t pa,uint32_t *out) {
 (void)ctx;int rc=call(2);if(rc)return rc;++m.reads;
 if(pa==STA){*out=m.bad_status?0x48441:(m.stall==1||(m.stall==2&&m.phase)||(m.stall==3&&!m.phase&&m.pmic_reads))?0x8443:m.phase?0x2844d:m.settling--?0x28441:0x8441;
  if(m.settling==UINT32_MAX)m.settling=0;return 0;}
 if(pa==DATA){assert(m.phase==1&&!m.data);m.data=1;++m.pmic_reads;
  *out=m.pmic[m.target]^(m.bad_read==m.pmic_reads?1:0);return 0;}
 if(pa==PWR){*out=m.pwr;return 0;}
 if(pa==0x1c001f34||pa==0x1c001f38){
  *out=!m.noack&&(m.pwr&12)==12?2:0;if(*out)m.ack_reads++;return 0;}
 if(pa==0x100054a0||pa==0x100054b0||pa==0x11c30000){
  *out=m.pins[pa==0x100054a0?0:pa==0x100054b0?1:2];return 0;}
 if(pa==0x10001c9c||pa==0x10001c5c||pa==0x10001c4c){
  *out=m.prot[pa==0x10001c9c?0:pa==0x10001c5c?1:2];return 0;}
 assert(pa==0x18023000||pa==0x18011000);
 assert(m.ack_reads==2 && (m.pwr&31)==13 && m.protection_writes==4);
 assert(!(m.prot[0]&1)&&!(m.prot[1]&0x1000)&&m.targets==3);
 ++m.conn;
 if(pa==0x18023000){assert(m.s->step==11);*out=m.detector_tries>m.detector?6:0;}
 else {assert(m.s->step==12&&m.s->clocks_observed);m.ip++;*out=0x02050100;}
 return 0;
}
static int model_write(void *ctx,uint64_t pa,uint32_t value) {
 (void)ctx;int rc=call(3);if(rc)return rc;++m.writes;
 if(pa==WD){assert(!m.phase&&(value==1||value==11));m.wdata=value;return 0;}
 if(pa==ACC){assert(!m.phase);m.target=value&65535;assert(m.target<8192);
  if((value&0xffff0000)==0xe4000000){
   static const unsigned a[]={0x1f2c,0x1bcd,0x1d07},v[]={11,1,1};
   assert(m.targets<3&&m.target==a[m.targets]&&m.wdata==v[m.targets]);
   assert(m.pwr==0x12);m.pmic[m.target]=m.wdata;m.targets++;
  }else{assert((value&0xffff0000)==0xc4000000);m.phase=1;m.data=0;}
  return 0;
 }
 if(pa==CLR){assert(value==1&&m.phase==1&&m.data);m.phase=0;m.settling=m.settle;return 0;}
 if(pa==PWR){static const unsigned sequence[]={0x16,0x1e,0x0e,0x0c,0x0d};
  assert(m.pwr_writes<5&&value==sequence[m.pwr_writes]);
  if(m.pwr_writes>=2)assert(m.ack_reads==2);
  m.pwr=value;m.pwr_writes++;return 0;}
 if(pa==0x100054a0||pa==0x100054b0||pa==0x11c30000){
  assert(m.targets==3&&m.s->step==5);
  m.pins[pa==0x100054a0?0:pa==0x100054b0?1:2]=value;return 0;}
 if(pa==0x11c30038){assert(value==12);return 0;}
 if(pa==0x10001c48||pa==0x10001c98||pa==0x10001c58){
  static const uint64_t a[]={0x10001c48,0x10001c98,0x10001c58,0x10001c98};
  static const unsigned v[]={0x100,1,0x1000,2};
  assert(m.protection_writes<4&&pa==a[m.protection_writes]&&value==v[m.protection_writes]);
  assert(m.ack_reads==2&&(m.pwr&31)==13);m.protection_writes++;
  if(!m.protect&&!(m.ignored&&(value==2||value==0x100)))
   m.prot[pa==0x10001c98?0:pa==0x10001c58?1:2]&=~value;return 0;}
 if(pa==0x10000158||pa==0x10000154||pa==0x1000000c){assert(m.protection_writes==4);return 0;}
 assert(pa==0x18023000&&(value&1)&&m.conn&&m.s->step==11);m.detector_tries++;return 0;
}
static void model_delay(void *ctx,uint32_t us){(void)ctx;assert(!m.failed);m.now+=us;}
static void model_event(void *ctx,uint32_t c,uint64_t a,uint64_t b){
 (void)ctx;assert(m.marks<160);m.events[m.marks].code=c;
 m.events[m.marks].a=a;m.events[m.marks++].b=b;
 if(m.marks==m.late)m.now=1000100;
}
static void setup(void){memset(&m,0,sizeof(m));m.s=&m.own;m.now=100;m.pwr=0x12;
 m.pmic[11]=0x30;m.pmic[0x1f2c]=12;m.pmic[0x1b3f]=4;
 m.prot[0]=3;m.prot[1]=0x1000;m.prot[2]=0x100;
 m.io=(struct mt6983_bringup_io){0,model_read,model_write,model_now,model_delay,model_event};}
static int run(void){return mt6983_conninfra_bringup_once(m.s,&m.io);}
static void sticky(void){struct mt6983_bringup saved=*m.s;unsigned calls=m.calls;
 assert(run()==-2&&m.calls==calls&&!memcmp(&saved,m.s,sizeof(saved)));}
'''
CORE = r'''
static void success(void){setup();assert(run()==1&&m.ip==1&&m.targets==3&&m.s->step==13);
 assert(m.s->ip_version==0x02050100&&m.pmic[0x1b3f]==4);sticky();
 printf("callbacks=%u core_marks=%u\n",m.calls,m.marks);
 setup();m.detector=3;assert(run()==1&&m.detector_tries==4);
 /* Full boot with RC disabled has 50 records plus 20 wrapper records. */
 assert(m.marks+50+20<=170);sticky();}
static void failures(void){setup();assert(run()==1);unsigned count=m.calls;
 for(unsigned i=1;i<=count;++i){setup();m.fail=i;assert(run()==-3&&m.calls==i&&m.s->callback_error==-71);sticky();}}
static void timeouts(void){setup();assert(run()==1);unsigned count=m.calls,kinds[10000],marks=m.marks;
 memcpy(kinds,m.kinds,sizeof(kinds));
 for(unsigned i=2;i<=count;++i)if(kinds[i]==1){
  setup();m.jump=i;assert(run()==-5&&m.calls==i);sticky();
  setup();m.regress=i;assert(run()==-4&&m.calls==i);sticky();}
 for(unsigned i=1;i<=marks;++i){setup();m.late=i;assert(run()==-5);sticky();}
 setup();m.now=UINT64_MAX-999999;assert(run()==-4);sticky();
}
static void hardware(void){
 setup();m.settle=3;assert(run()==1&&m.targets==3&&m.ip);
 setup();m.settle=256;assert(run()==-5&&!m.targets&&!m.conn);sticky();
 setup();m.ignored=1;assert(run()==1&&m.ip&&m.prot[0]==2&&m.prot[2]==0x100);
 for(unsigned i=2;i<=7;++i){setup();m.bad_read=i;assert(run()==-8&&!m.targets&&!m.conn);sticky();}
 /* SWCID is raw metadata; no revision fabricated. */
 setup();m.bad_read=1;assert(run()==1);
 unsigned readbacks[]={8,9,11,13};
 for(unsigned n=0;n<4;++n){setup();m.bad_read=readbacks[n];assert(run()==-8&&!m.conn);sticky();}
 setup();m.bad_status=1;assert(run()==-7&&!m.targets&&!m.conn);
 setup();m.stall=1;assert(run()==-7&&!m.targets&&!m.conn);
 for(unsigned mode=2;mode<=3;++mode){setup();m.stall=mode;assert(run()==-5&&!m.targets&&!m.conn&&m.reads<270);sticky();}
 setup();m.noack=1;assert(run()==-5&&!m.conn&&m.pwr_writes==2&&!m.protection_writes);
 setup();m.protect=1;assert(run()==-5&&!m.conn);
 setup();m.detector=4;assert(run()==-5&&!m.ip&&m.detector_tries==4);
}
int main(int argc,char **argv){assert(argc==2);
 if(!strcmp(argv[1],"success"))success();else if(!strcmp(argv[1],"failures"))failures();
 else if(!strcmp(argv[1],"timeouts"))timeouts();else hardware();return 0;}
'''
BOARD = r'''
static unsigned args[10],absent,claimed,mapfail,live,maps,unmaps,cfg,badcfg,badboard,claimfail;
static const char *argnames[]={"sweetconnboot","sweetconn","sweetkeys","sweettouch","sweetbattery",
 "sweetpmicaudit","sweettouchrails","sweetpmifprobe","sweetpmifdiag","sweetpmifsurvey"};
int PE_parse_boot_argn(const char *name,void *out,int size){unsigned i;
 assert(size==4);for(i=0;i<10&&strcmp(name,argnames[i]);++i){}assert(i<10);
 if(absent&(1u<<i))return 0;memcpy(out,&args[i],4);return 1;}
int SecureDTLookupEntry(DTEntry a,const char *b,DTEntry *c){(void)a;(void)b;*c=&m;return 0;}
int SecureDTGetProperty(DTEntry a,const char *b,const void **c,unsigned *d){
 static const char compat[]="xiaomi,matisse\0mediatek,mt6983";(void)a;(void)b;
 *c=compat;*d=badboard?4:sizeof(compat);return 0;}
int sweet_spmi_probe_reserve(void){if(claimed||claimfail)return -1;claimed=1;return 0;}
vm_offset_t ml_io_map_unmappable(vm_offset_t pa,vm_size_t size,unsigned flags){unsigned i;
 assert(size==0x4000&&flags==7&&claimed);
 for(i=0;i<9&&pa!=pages[i];++i){}assert(i<9);maps++;
 if(i>=7)assert(bringup_session.step>=11&&!(m.prot[0]&1)&&!(m.prot[1]&0x1000));
 if(mapfail&(1u<<i))return 0;live|=1u<<i;return pa+0x100000000ull;}
void ml_io_unmap(vm_offset_t va,vm_size_t size){unsigned i;
 for(i=0;i<9&&va!=pages[i]+0x100000000ull;++i){}assert(i<9&&size==0x4000);
 assert(live&(1u<<i));assert(!(live&~((1u<<(i+1))-1)));live&=~(1u<<i);unmaps++;}
static uint32_t board_load(vm_offset_t va){uint64_t pa=va-0x100000000ull;uint32_t v;
 static const uint32_t a[]={0x1c015000,0x1c015024,0x1c015150,0x1c0153b8,0x1c0158a8,
  0x1c801004,0x1c801008,0x1c801010,0x1c8010fc,0x1c0159b0};
 static const uint32_t b[]={1,0x1fbfff,0x1ebfff,1,0x8441,0,0,1,0x100018,0xfdffffff};
 if(cfg<10){unsigned i=cfg++;assert(pa==a[i]);return b[i]^(badcfg==i+1);}
 if(pa==0x100000a0||pa==0x10000120||pa==0x1c013008||pa==0x1c013014)return 0;
 assert(!model_read(0,pa,&v));return v;}
static void board_store(vm_offset_t va,uint32_t value){assert(!model_write(0,va-0x100000000ull,value));}
uint64_t mach_absolute_time(void){uint64_t us;assert(!model_now(0,&us));return us*1000;}
void absolutetime_to_nanoseconds(uint64_t t,uint64_t *out){*out=t;}
void delay(unsigned us){model_delay(0,us);}
void sweet_mark(uint32_t c,uint64_t a,uint64_t b){model_event(0,c,a,b);}
static void reset(void){setup();memset(&bringup_session,0,sizeof(bringup_session));m.s=&bringup_session;
 memset(args,0,sizeof(args));args[0]=args[1]=1;absent=claimed=mapfail=live=maps=unmaps=cfg=badcfg=badboard=claimfail=0;}
static void board_success(void){reset();SweetConninfraBringupStart();assert(m.s->result==1&&m.ip&&maps==9&&unmaps==9&&!live);
 assert(m.marks+50<=170);printf("board_marks=%u projected=%u\n",m.marks,m.marks+50);
 reset();m.detector=3;SweetConninfraBringupStart();assert(m.s->result==1&&m.marks+50<=170);
 reset();m.ignored=1;SweetConninfraBringupStart();assert(m.s->result==1&&m.ip&&!live);
 reset();m.settle=3;SweetConninfraBringupStart();assert(m.s->result==1&&m.ip&&!live);
}
static void board_gates(void){for(unsigned i=0;i<10;++i){reset();args[i]=i<2?2:1;
 SweetConninfraBringupStart();assert(!maps&&!m.calls&&!m.writes);}
 for(unsigned i=0;i<5;++i){reset();absent=1u<<i;SweetConninfraBringupStart();assert(!maps&&!m.calls);}
 reset();badboard=1;SweetConninfraBringupStart();assert(!maps);
 reset();claimfail=1;SweetConninfraBringupStart();assert(!maps);
 for(unsigned i=0;i<9;++i){reset();mapfail=1u<<i;SweetConninfraBringupStart();assert(!live&&unmaps==maps-1);
  if(i<7)assert(!m.calls&&!m.writes);else assert(!m.ip&&m.s->result==-3);}
 for(unsigned i=1;i<=10;++i){reset();badcfg=i;SweetConninfraBringupStart();assert(!m.calls&&!live&&!m.writes&&unmaps==7);}
 reset();m.noack=1;SweetConninfraBringupStart();assert(m.s->result==-5&&maps==7&&!live&&!m.conn);
 reset();m.protect=1;SweetConninfraBringupStart();assert(m.s->result==-5&&maps==7&&!live&&!m.conn);
 reset();m.detector=4;SweetConninfraBringupStart();assert(m.s->result==-5&&maps==8&&!live&&!m.ip);
}
static void boundary(void){reset();struct bringup_maps map={{0}};uint32_t v;
 uint64_t denied[]={0,0x18000000,0x1c015888,0x1c015900,0x1c001000,0x10001c94};
 for(unsigned i=0;i<sizeof(denied)/sizeof(denied[0]);++i){assert(bringup_read(&map,denied[i],&v)==-1);
 assert(bringup_write(&map,denied[i],1)==-1);}
 assert(bringup_write(&map,ACC,0xe4001b3f)==-1);
 assert(bringup_write(&map,ACC,0xc900000b)==-1);
 assert(bringup_read(&map,0x18023000,&v)==-1&&bringup_read(&map,0x18011000,&v)==-1);
 assert(!maps&&!m.calls);}
int main(int argc,char **argv){assert(argc==2);if(!strcmp(argv[1],"success"))board_success();
 else if(!strcmp(argv[1],"gates"))board_gates();else boundary();return 0;}
'''

@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class BringupTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='conn-bringup-')
        cls.addClassCleanup(cls.temp.cleanup)
        w = Path(cls.temp.name)
        headers = dict(HEADERS)
        headers['kern/clock.h'] = '#include <stdint.h>\nuint64_t mach_absolute_time(void);\nvoid absolutetime_to_nanoseconds(uint64_t,uint64_t *);\n'
        headers['sys/systm.h'] = '#include <string.h>\nvoid delay(unsigned);\n'
        headers['sweet_spmi.h'] = 'int sweet_spmi_probe_reserve(void);\n'
        for name, body in headers.items():
            p = w/name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body)
        source = (ROOT/'xnu/wireless/sweet_conninfra_bringup.c').read_text()
        for typ, name, args, body in [
            ('uint32_t','bringup_load','vm_offset_t address','return board_load(address);'),
            ('void','bringup_store','vm_offset_t address, uint32_t value','board_store(address,value);')]:
            source, n = re.subn(r'static '+typ+r'\s+'+name+r'\([^)]*\)\s*\{[^}]*\}',
                'static '+typ+' '+name+'('+args+') {'+body+'}',source)
            assert n == 1
        pre = '#include <sys/param.h>\nstatic uint32_t board_load(vm_offset_t);\nstatic void board_store(vm_offset_t,uint32_t);\n'
        for name, body in [('core', MODEL+CORE),('board',pre+source+MODEL+BOARD)]:
            (w/(name+'.c')).write_text(body)
            r = subprocess.run(['cc','-std=c11','-Wall','-Wextra','-Werror','-Wno-unused-function',
                '-fsanitize=address,undefined','-fno-omit-frame-pointer','-DARM64_BOARD_CONFIG_SWEET=1',
                '-I',str(w),'-I',str(ROOT/'xnu/wireless'),str(w/(name+'.c')),
                str(ROOT/'xnu/wireless/mt6983_conninfra_bringup.c'),'-o',str(w/name)],capture_output=True,text=True)
            if r.returncode: raise RuntimeError(r.stdout+r.stderr)
        cls.work = w
    def case(self, binary, name):
        r = subprocess.run([str(self.work/binary),name],capture_output=True,text=True,timeout=30)
        self.assertEqual(r.returncode,0,r.stdout+r.stderr)
    def test_source_order_and_mark_budget(self): self.case('core','success')
    def test_every_callback_failure_stops_without_rollback(self): self.case('core','failures')
    def test_deadline_regression_and_marker_latency(self): self.case('core','timeouts')
    def test_bad_rails_ack_protection_and_detector(self): self.case('core','hardware')
    def test_board_success_and_mark_budget(self): self.case('board','success')
    def test_board_arguments_maps_config_and_domain_failures(self): self.case('board','gates')
    def test_board_address_and_command_allowlist(self): self.case('board','boundary')

if __name__ == '__main__': unittest.main()
