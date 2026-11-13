"""Run the actual fixed SID4 board survey with counted host MMIO boundaries.

The real core remains linked. Gates, exact command order, sticky failure
prefixes, marker values, the single deadline and cleanup execute as shipped.
The raw experiment never supplies PMIC validity or strict-reader proof bits.
"""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from tools.tests.test_sweet_wireless import HEADERS


ROOT = Path(__file__).resolve().parents[2]
HARNESS = r'''
#include <assert.h>
#include <limits.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static const uint32_t config_pa[] = {0x1c015000,0x1c015024,0x1c015150,
    0x1c0153b8,0x1c0158a8,0x1c801004,0x1c801008,0x1c801010,
    0x1c8010fc,0x1c0159b0};
static const uint32_t config_value[] = {1,0x1fbfff,0x1ebfff,1,0x8441,
    0,0,1,0x100018,0xfdffffff};
static const uint16_t expected_targets[] = {0x1bcd,0x1f2c,0x1bd1,0x1d07,0x1b3f,0x1d0b};
static const char compatible[] = "xiaomi,matisse\0mediatek,mt6983";
static const char *const argnames[] = {"sweetpmifsurvey","sweetconn","sweetkeys",
    "sweettouch","sweetbattery","sweetpmicaudit","sweettouchrails",
    "sweetpmifprobe","sweetpmifdiag"};
enum { NONE, INITIAL_BUSY, RESPONSE_ERROR, RESPONSE_TIMEOUT, FINAL_BAD, FINAL_TIMEOUT };
static struct {
    unsigned args[9], absent, arg_calls[9], lookup_error, property_error;
    const char *compatible;
    unsigned compatible_bytes;
    unsigned reserve_fail, claims, reservation, map_fail, maps, unmaps, live;
    unsigned cfg_at, change_cfg, reads, stores, data_reads, sta_reads;
    unsigned count, active, targets, reports, phase, poll, fail_item, failure;
    unsigned time_reads, regress_at, jump_at, mark_jump_at;
    uint64_t ns, clock_step;
    uint32_t values[6];
    struct { unsigned code; uint64_t a,b; } marks[128];
    struct { uint64_t pa; uint32_t value; } writes[12];
} m;

static void mark(unsigned at, unsigned code, uint64_t a, uint64_t b)
{
    assert(at < m.count);
    assert(m.marks[at].code == code && m.marks[at].a == a && m.marks[at].b == b);
}

void sweet_mark(uint32_t code,uint64_t a,uint64_t b)
{
    assert(code >= 480 && code <= 492 && m.count < 128);
    if (code == 484) {
        assert(a == m.targets && a < 6 && b == expected_targets[a]);
        assert(m.reports == 8 * m.targets && !m.phase);
        m.active = (unsigned)a; ++m.targets;
    }
    if (code == 489) {
        assert((a >> 8) == m.active && (a & 255) == m.reports % 8);
        ++m.reports;
    }
    m.marks[m.count].code=code; m.marks[m.count].a=a; m.marks[m.count++].b=b;
    if (m.mark_jump_at && m.count == m.mark_jump_at) m.ns += 1000000000ull;
}

int PE_parse_boot_argn(const char *key,void *out,int size)
{
    unsigned i;
    assert(size == (int)sizeof(unsigned));
    for(i=0;i<9&&strcmp(key,argnames[i]);++i) {}
    assert(i<9); ++m.arg_calls[i];
    if (m.absent & (1u << i)) return 0;
    memcpy(out,&m.args[i],sizeof(unsigned)); return 1;
}
int SecureDTLookupEntry(DTEntry parent,const char *path,DTEntry *out)
{ assert(!parent&&!strcmp(path,"/")); *out=&m; return m.lookup_error ? -1:0; }
int SecureDTGetProperty(DTEntry entry,const char *key,const void **out,unsigned *n)
{
    assert(entry==&m&&!strcmp(key,"compatible"));
    if(m.property_error)return -1;
    *out=m.compatible; *n=m.compatible_bytes; return 0;
}
int sweet_spmi_probe_reserve(void)
{
    ++m.claims;
    if(m.claims==1)assert(!m.maps&&!m.reads&&!m.stores);
    if(m.reserve_fail||m.reservation)return -1;
    m.reservation=1; return 0;
}
vm_offset_t ml_io_map_unmappable(vm_offset_t pa,vm_size_t bytes,unsigned flags)
{
    unsigned bit=pa==0x1c014000 ? 1:2;
    assert((pa==0x1c014000||pa==0x1c800000)&&bytes==0x4000&&flags==7);
    assert(m.claims==1&&m.reservation&&!m.reads&&!m.stores);
    assert(m.maps++==(bit==1?0u:1u));
    if(m.map_fail&bit)return 0;
    m.live|=bit; return pa+0x100000000ull;
}
void ml_io_unmap(vm_offset_t va,vm_size_t bytes)
{
    unsigned bit=va==0x1c014000+0x100000000ull ? 1:2;
    assert((va==0x1c014000+0x100000000ull||va==0x1c800000+0x100000000ull)&&
        bytes==0x4000&&(m.live&bit));
    if(bit==1)assert(!(m.live&2));
    m.live&=~bit; ++m.unmaps;
}

static uint32_t model_load(vm_offset_t va)
{
    uint64_t pa=va-0x100000000ull;
    assert(m.live==3&&m.reservation); ++m.reads;
    if(m.cfg_at<10) {
        unsigned i=m.cfg_at++; assert(pa==config_pa[i]);
        return config_value[i]^(m.change_cfg==i+1 ? 1:0);
    }
    assert(m.targets&&m.active<6);
    if(pa==0x1c015894) {
        assert(m.phase==2); m.phase=3; ++m.data_reads;
        return m.values[m.active];
    }
    assert(pa==0x1c0158a8); ++m.sta_reads;
    if(m.phase==0) {
        m.phase=1;
        if(m.active==m.fail_item&&m.failure==INITIAL_BUSY)return 0x844d;
        return 0x8441;
    }
    if(m.phase==2) {
        if(m.active==m.fail_item) {
            if(m.failure==RESPONSE_ERROR)return 0x4844d;
            if(m.failure==RESPONSE_TIMEOUT){++m.poll;return 0x8441;}
        }
        return 0x2844d;
    }
    assert(m.phase==4);
    if(m.active==m.fail_item) {
        if(m.failure==FINAL_BAD)return 0x28441;
        if(m.failure==FINAL_TIMEOUT){++m.poll;return 0x844d;}
    }
    m.phase=0; return 0x8441;
}
static void model_store(vm_offset_t va,uint32_t value)
{
    uint64_t pa=va-0x100000000ull;
    assert(m.live==3&&m.cfg_at==10&&m.stores<12);
    if(pa==0x1c015880) {
        assert(m.phase==1&&value==(0xc4000000u|expected_targets[m.active]));
        m.phase=2;
    } else {
        assert(pa==0x1c0158a4&&value==1&&m.phase==3); m.phase=4;
    }
    m.writes[m.stores].pa=pa; m.writes[m.stores++].value=value;
}
uint64_t mach_absolute_time(void)
{
    ++m.time_reads;
    if(m.regress_at==m.time_reads)return 0;
    if(m.jump_at==m.time_reads)m.ns+=1000000000ull;
    m.ns+=m.clock_step; return m.ns;
}
void absolutetime_to_nanoseconds(uint64_t abs,uint64_t *ns){*ns=abs;}

static void setup(void)
{
    memset(&m,0,sizeof(m)); memset(&survey_session,0,sizeof(survey_session));
    m.args[0]=m.args[1]=1; m.compatible=compatible; m.compatible_bytes=sizeof(compatible);
    m.clock_step=1000; m.fail_item=UINT_MAX;
    for(unsigned i=0;i<6;++i)m.values[i]=0xaabbcc00u+i;
}
static void after_run(void)
{
    assert(!m.live&&m.count<=107&&49+m.count<=160);
    assert(m.reports==m.targets*8);
    if(m.count)assert(m.marks[m.count-1].code==491);
    assert(m.unmaps==((m.map_fail&1)?0u:m.maps>=1)+((m.map_fail&2)?0u:m.maps>=2));
    for(unsigned i=0;i<m.stores;++i) {
        if(!(i&1))assert(m.writes[i].pa==0x1c015880&&m.writes[i].value==(0xc4000000u|expected_targets[i/2]));
        else assert(m.writes[i].pa==0x1c0158a4&&m.writes[i].value==1);
    }
}
static void gate(unsigned reason,unsigned unmapped)
{
    SweetPMIFSurveyStart(); after_run();
    assert(!m.stores&&!m.targets&&!survey_session.consumed);
    mark(m.count-2,481,reason,0); mark(m.count-1,491,unmapped,0);
}
static void guards(void)
{
    setup();m.absent=1;SweetPMIFSurveyStart();assert(!m.count&&!m.claims&&!m.maps);
    setup();m.args[0]=0;SweetPMIFSurveyStart();assert(!m.count&&!m.claims&&!m.maps);
    const unsigned bad_modes[]={2,3,0x80000000u,UINT_MAX};
    for(unsigned i=0;i<4;++i){setup();m.args[0]=bad_modes[i];gate(1,0);assert(!m.claims);}
    setup();m.lookup_error=1;gate(2,0);
    setup();m.property_error=1;gate(2,0);
    setup();m.absent=2;gate(2,0);
    for(unsigned i=0;i<4;++i){setup();m.args[1]=bad_modes[i];gate(2,0);}
    setup();m.args[1]=0;gate(2,0);
    static const char *const bad[]={"xiaomi,matisse","mediatek,mt6983","xiaomi,other\0mediatek,mt6983","xiaomi,matisse\0mediatek,other","xiaomi,matisseX\0mediatek,mt6983"};
    static const unsigned sizes[]={15,16,29,29,31};
    for(unsigned i=0;i<5;++i){setup();m.compatible=bad[i];m.compatible_bytes=sizes[i];gate(2,0);}
    setup();m.compatible_bytes=0;gate(2,0);
    setup();m.compatible_bytes=513;gate(2,0);
    setup();m.compatible_bytes=sizeof(compatible)-1;gate(2,0);
    for(unsigned i=2;i<=4;++i){setup();m.absent=1u<<i;gate(3,0);assert(!m.claims&&!m.maps);}
    for(unsigned i=2;i<=6;++i){setup();m.args[i]=1;gate(3,0);assert(!m.claims&&!m.maps);}
    for(unsigned i=7;i<=8;++i)for(unsigned j=0;j<4;++j){setup();m.args[i]=bad_modes[j];gate(7,0);assert(!m.claims&&!m.maps);}
    for(unsigned i=7;i<=8;++i){setup();m.args[i]=1;gate(7,0);assert(!m.claims&&!m.maps);}
    setup();m.reserve_fail=1;gate(4,0);assert(m.claims==1&&!m.maps);
    for(unsigned fail=1;fail<=3;++fail){setup();m.map_fail=fail;gate(5,3^fail);assert(!m.reads&&m.maps==2);}
    for(unsigned i=1;i<=10;++i){setup();m.change_cfg=i;gate(6,3);assert(m.cfg_at==10&&m.reads==10&&!m.time_reads);}
}
static void transaction(void)
{
    setup();SweetPMIFSurveyStart();after_run();
    assert(m.count==107&&m.reads==34&&m.stores==12&&m.data_reads==6&&m.sta_reads==18);
    assert(m.maps==2&&m.unmaps==2&&m.claims==1&&m.cfg_at==10);
    assert(survey_session.completed_count==6&&survey_session.attempted_count==6&&survey_session.result==1);
    mark(0,480,1,1);mark(1,482,3,0);
    for(unsigned i=0;i<10;++i)mark(2+i,483,config_pa[i],config_value[i]);
    for(unsigned i=0;i<6;++i) {
        unsigned at=12+15*i; uint32_t cmd=0xc4000000u|expected_targets[i];
        mark(at,484,i,expected_targets[i]);mark(at+1,485,0x1c015880,cmd);
        mark(at+2,486,0x1c015880,cmd);mark(at+3,487,0x1c015894,0);
        mark(at+4,488,0x1c015894,m.values[i]);mark(at+5,485,0x1c0158a4,1);
        mark(at+6,486,0x1c0158a4,1);
        const uint64_t report[]={1,0x7ffffff,0x8441,0x2844d,0x8441,0x100000001ull,0,0};
        for(unsigned field=0;field<8;++field)mark(at+7+field,489,(i<<8)|field,report[field]);
    }
    mark(102,490,0x600000001ull,6);mark(103,492,0,0xffffffff00000009ull);
    mark(104,492,1,0);mark(105,492,2,0);mark(106,491,3,0);
    unsigned reads=m.reads,stores=m.stores,count=m.count;
    SweetPMIFSurveyStart();assert(m.claims==2&&m.reads==reads&&m.stores==stores&&m.maps==2);
    assert(m.count==count+3);mark(count,480,1,1);mark(count+1,481,4,0);mark(count+2,491,0,0);
    setup();m.absent=(1u<<5)|(1u<<6)|(1u<<7)|(1u<<8);
    SweetPMIFSurveyStart();after_run();assert(m.stores==12&&survey_session.result==1);
}
static void failures(void)
{
    for(unsigned item=0;item<6;++item)for(unsigned failure=1;failure<=5;++failure) {
        setup();m.fail_item=item;m.failure=failure;SweetPMIFSurveyStart();after_run();
        unsigned extra=failure==INITIAL_BUSY?0:failure==RESPONSE_ERROR||failure==RESPONSE_TIMEOUT?1:2;
        assert(m.targets==item+1&&m.stores==item*2+extra);
        assert(survey_session.attempted_count==item+1&&survey_session.completed_count==item);
        assert(survey_session.result<0&&survey_session.failed_index==(int)item);
        assert(survey_session.items[item].result==survey_session.result);
        if(failure==RESPONSE_TIMEOUT||failure==FINAL_TIMEOUT)assert(m.poll==256);
        for(unsigned i=item+1;i<6;++i)assert(!survey_session.items[i].attempted);
    }
}
static void timing(void)
{
    setup();SweetPMIFSurveyStart();assert(survey_session.result==1);
    unsigned calls=m.time_reads;
    for(unsigned at=2;at<=calls;++at) {
        setup();m.jump_at=at;SweetPMIFSurveyStart();after_run();
        assert(survey_session.result==MT6983_PMIF_PROBE_TIMEOUT);
        assert(survey_session.completed_count<=6&&m.stores<=12);
        setup();m.regress_at=at;SweetPMIFSurveyStart();after_run();
        assert(survey_session.result==MT6983_PMIF_PROBE_TIME);
    }
    for(unsigned at=13;at<=102;++at) {
        setup();m.mark_jump_at=at;SweetPMIFSurveyStart();after_run();
        assert(survey_session.result==MT6983_PMIF_PROBE_TIMEOUT);
        assert(survey_session.attempted_count<=6&&survey_session.completed_count<=6);
    }
    setup();m.ns=UINT64_MAX-50000;SweetPMIFSurveyStart();after_run();
    /* A simulated wrapping nanosecond counter becomes a regressing us clock,
     * not a fabricated uint64-us deadline overflow. */
    assert(survey_session.result==MT6983_PMIF_PROBE_TIME);
}
static void boundary(void)
{
    setup();struct survey_mapping maps={0x1c014000+0x100000000ull,0,0};
    uint32_t value=0x12345678;
    const uint64_t denied[]={0,0x1c015884,0x1c0158a4,0x1c0158ac,0x1c0159b0,
        0x1c015894+0x100000000ull,0x1c801008,0x1c015000,0x10000000};
    for(unsigned i=0;i<sizeof(denied)/sizeof(denied[0]);++i) {
        assert(survey_read(&maps,denied[i],&value)==-1&&value==0x12345678);
        assert(survey_write(&maps,denied[i],2)==-1);
    }
    for(unsigned index=0;index<6;++index) {
        maps.index=index;
        for(unsigned i=0;i<6;++i)if(i!=index)
            assert(survey_write(&maps,0x1c015880,0xc4000000u|expected_targets[i])==-1);
        const uint32_t mutation[]={1,0x10000,0x1000000,0x20000000,0x80000000};
        for(unsigned i=0;i<5;++i)
            assert(survey_write(&maps,0x1c015880,(0xc4000000u|expected_targets[index])^mutation[i])==-1);
    }
    maps.index=6;assert(survey_write(&maps,0x1c015880,0xc4001bcdu)==-1);
    maps.index=UINT_MAX;assert(survey_write(&maps,0x1c015880,0xc4001bcdu)==-1);
    assert(survey_write(&maps,0x1c0158a4,0)==-1&&survey_write(&maps,0x1c0158a4,2)==-1);
    maps.pmif=0;assert(survey_read(&maps,0x1c015894,&value)==-1);
    assert(survey_write(&maps,0x1c015880,0xc4001bcdu)==-1);
    assert(!m.count&&!m.reads&&!m.stores&&!m.claims);
}
int main(int argc,char **argv)
{
    assert(argc==2);
    if(!strcmp(argv[1],"guards"))guards();
    else if(!strcmp(argv[1],"transaction"))transaction();
    else if(!strcmp(argv[1],"failures"))failures();
    else if(!strcmp(argv[1],"timing"))timing();
    else {assert(!strcmp(argv[1],"boundary"));boundary();}
    puts("PASS");return 0;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class BoardSurveyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.temp = tempfile.TemporaryDirectory(prefix='board-pmif-survey-')
        cls.addClassCleanup(cls.temp.cleanup)
        work = Path(cls.temp.name)
        headers = dict(HEADERS)
        headers['kern/clock.h'] = ('#include <stdint.h>\nuint64_t mach_absolute_time(void);\n'
                                  'void absolutetime_to_nanoseconds(uint64_t,uint64_t *);\n')
        headers['sweet_spmi.h'] = 'int sweet_spmi_probe_reserve(void);\n'
        for name, body in headers.items():
            path = work / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(body)
        source = (ROOT / 'xnu/wireless/sweet_pmif_survey.c').read_text()
        source, count = re.subn(r'static uint32_t\s+survey_load\(vm_offset_t address\)\s*\{[^}]*\}',
                               'static uint32_t survey_load(vm_offset_t address) { return model_load(address); }', source)
        assert count == 1
        source, count = re.subn(r'static void\s+survey_store\(vm_offset_t address, uint32_t value\)\s*\{[^}]*\}',
                               'static void survey_store(vm_offset_t address, uint32_t value) { model_store(address,value); }', source)
        assert count == 1
        preamble = ('#include <sys/param.h>\nstatic uint32_t model_load(vm_offset_t);\n'
                    'static void model_store(vm_offset_t,uint32_t);\n')
        (work / 'wrapper.c').write_text(preamble + source + HARNESS)
        cls.binary = work / 'test'
        result = subprocess.run(['cc', '-std=c11', '-Wall', '-Wextra', '-Werror',
                                 '-fsanitize=address,undefined', '-DARM64_BOARD_CONFIG_SWEET=1',
                                 '-I', str(work), '-I', str(ROOT / 'xnu/wireless'),
                                 str(work / 'wrapper.c'), str(ROOT / 'xnu/wireless/mt6983_pmif_survey.c'),
                                 '-o', str(cls.binary)], capture_output=True, text=True)
        if result.returncode:
            raise RuntimeError(result.stdout + result.stderr)

    def case(self, name):
        result = subprocess.run([str(self.binary), name], capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_disabled_board_clients_legacy_modes_and_all_config_gates(self):
        self.case('guards')

    def test_six_exact_targets_full_u32_ledger_and_permanent_reservation(self):
        self.case('transaction')

    def test_each_target_failure_aborts_remaining_prefix_without_recovery(self):
        self.case('failures')

    def test_clock_and_mark_delays_share_one_whole_survey_deadline(self):
        self.case('timing')

    def test_mmio_boundary_rejects_target_writes_addresses_and_aliases(self):
        self.case('boundary')

    @unittest.skipUnless(shutil.which('git'), 'needs git')
    def test_patch_reconstructs_all_three_survey_sources(self):
        names = ('mt6983_pmif_survey.c', 'mt6983_pmif_survey.h', 'sweet_pmif_survey.c')
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(['git', 'apply', '--whitespace=nowarn',
                                     *['--include=bsd/dev/' + name for name in names],
                                     str(ROOT / 'xnu/patches/0225-matisse-pmif-rail-survey.patch')],
                                    cwd=directory, capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            for name in names:
                self.assertEqual((Path(directory) / 'bsd/dev' / name).read_bytes(),
                                 (ROOT / 'xnu/wireless' / name).read_bytes(), name)


if __name__ == '__main__':
    unittest.main()
