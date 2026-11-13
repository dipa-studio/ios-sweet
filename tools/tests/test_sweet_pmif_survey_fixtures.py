"""Exercise the real board survey and its exact MMIO boundaries without hardware."""
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

from tools.tests.test_sweet_wireless import HEADERS

ROOT = Path(__file__).resolve().parents[2]
HARNESS = r'''
#undef printf
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
static const uint32_t config_pa[] = {0x1c015000,0x1c015024,0x1c015150,
    0x1c0153b8,0x1c0158a8,0x1c801004,0x1c801008,0x1c801010,
    0x1c8010fc,0x1c0159b0};
static const uint32_t config_value[] = {1,0x1fbfff,0x1ebfff,1,0x8441,
    0,0,1,0x100018,0xfdffffff};
static struct {
    unsigned mode, disabled, missing, enabled, map_fail, reserve_fail;
    unsigned claims, maps, unmaps, reads, writes, live, cfg_at, sta_at;
    unsigned count, data_reads, dt_error, bad_board, nonidle, err18;
    unsigned change_cfg, clock_step, old_probe, old_diag, clock_at, force_at;
    uint64_t forced;
    uint64_t ns;
    struct { unsigned code; uint64_t a,b; } marks[180];
} m;

void sweet_mark(uint32_t code,uint64_t a,uint64_t b)
{
    assert(m.count < 180); m.marks[m.count].code=code;
    m.marks[m.count].a=a; m.marks[m.count++].b=b;
}
int PE_parse_boot_argn(const char *key,void *out,int size)
{
    unsigned value=0, bit=0;
    assert(size==(int)sizeof(unsigned));
    if (!strcmp(key,"sweetpmifsurvey")) { if(m.disabled)return 0; value=m.mode; }
    else if (!strcmp(key,"sweetconn")) { bit=1; value=1; }
    else if (!strcmp(key,"sweetkeys")) bit=2;
    else if (!strcmp(key,"sweettouch")) bit=4;
    else if (!strcmp(key,"sweetbattery")) bit=8;
    else if (!strcmp(key,"sweetpmicaudit")) bit=16;
    else if (!strcmp(key,"sweetpmifprobe")) value=m.old_probe;
    else if (!strcmp(key,"sweetpmifdiag")) value=m.old_diag;
    else { assert(!strcmp(key,"sweettouchrails"));bit=32; }
    if (m.missing & bit) return 0;
    if (m.enabled & bit) value=1;
    memcpy(out,&value,sizeof(value)); return 1;
}
int SecureDTLookupEntry(DTEntry parent,const char *path,DTEntry *out)
{ assert(!parent&&!strcmp(path,"/")); *out=&m; return m.dt_error ? -1:0; }
int SecureDTGetProperty(DTEntry e,const char *key,const void **out,unsigned *n)
{
    static const char good[]="xiaomi,matisse\0mediatek,mt6983";
    static const char bad[]="xiaomi,matisse\0mediatek,other";
    assert(e==&m&&!strcmp(key,"compatible"));
    *out=m.bad_board ? bad:good; *n=m.bad_board ? sizeof(bad):sizeof(good);return 0;
}
int sweet_spmi_probe_reserve(void) { ++m.claims; return m.reserve_fail ? -1:0; }
vm_offset_t ml_io_map_unmappable(vm_offset_t pa,vm_size_t n,unsigned flags)
{
    unsigned bit=pa==SURVEY_PMIF_PAGE ? 1:2;
    assert((pa==SURVEY_PMIF_PAGE||pa==SURVEY_MST_PAGE)&&n==SURVEY_PAGE&&flags==7);
    assert(m.claims==1&&!m.reads&&!m.writes); ++m.maps;
    if (m.map_fail & bit)return 0;
    m.live|=bit;return pa+0x100000000ull;
}
void ml_io_unmap(vm_offset_t va,vm_size_t n)
{
    unsigned bit=va==SURVEY_PMIF_PAGE+0x100000000ull ? 1:2;
    assert(n==SURVEY_PAGE&&(m.live&bit));
    if (bit==1)assert(!(m.live&2));
    m.live &= ~bit; ++m.unmaps;
}
static uint32_t model_load(vm_offset_t va)
{
    uint64_t pa=va-0x100000000ull;
    assert(m.live==3);++m.reads;
    if (m.cfg_at<10) {
        unsigned i=m.cfg_at++;
        assert(pa==config_pa[i]);
        return config_value[i] ^ (m.change_cfg==i+1 ? 1:0);
    }
    unsigned target=m.sta_at/3, at=m.sta_at%3;
    if(pa==0x1c015894) {
        assert(m.writes==2*target+1&&at==2&&m.data_reads==target);
        ++m.data_reads;return 0xaabbcc00|target;
    }
    assert(pa==0x1c0158a8&&m.sta_at<18);
    ++m.sta_at;
    if(!at)assert(m.writes==2*target);
    else assert(m.writes==2*target+at);
    if (!at&&m.nonidle==target+1)return 0x844d;
    if (at==1&&m.err18==target+1)return 0x4844d;
    return at==1 ? 0x2844d:0x8441;
}
static void model_store(vm_offset_t va,uint32_t value)
{
    static const uint32_t cmds[]={0xc4001bcd,0xc4001f2c,0xc4001bd1,0xc4001d07,0xc4001b3f,0xc4001d0b};
    uint64_t pa=va-0x100000000ull;
    unsigned i=m.writes/2;
    assert(m.live==3&&m.cfg_at==10&&m.writes<12);
    if(!(m.writes%2))assert(pa==0x1c015880&&value==cmds[i]&&m.sta_at==3*i+1);
    else assert(pa==0x1c0158a4&&value==1&&m.data_reads==i+1);
    ++m.writes;
}
uint64_t mach_absolute_time(void) {
    m.ns+=m.clock_step;
    return ++m.clock_at==m.force_at ? m.forced:m.ns;
}
void absolutetime_to_nanoseconds(uint64_t abs,uint64_t *ns) { *ns=abs; }
static void setup(void) { memset(&m,0,sizeof(m));memset(&survey_session,0,sizeof(survey_session));m.mode=1;m.clock_step=1000; }
static void gate(unsigned reason,unsigned mapped)
{
    SweetPMIFSurveyStart();assert(!m.writes&&!m.live);
    assert(m.marks[m.count-2].code==SURVEY_GATE&&m.marks[m.count-2].a==reason);
    assert(m.marks[m.count-1].code==SURVEY_CLEANUP&&m.marks[m.count-1].a==mapped);
}
static void guards(void)
{
    setup();m.disabled=1;SweetPMIFSurveyStart();assert(!m.count&&!m.maps&&!m.claims);
    setup();m.mode=0;SweetPMIFSurveyStart();assert(!m.count);
    setup();m.mode=2;gate(1,0);assert(!m.claims&&!m.maps);
    setup();m.dt_error=1;gate(2,0);assert(!m.claims&&!m.maps);
    setup();m.bad_board=1;gate(2,0);
    setup();m.missing=1;gate(2,0);
    for(unsigned bit=2;bit<=8;bit<<=1) {setup();m.missing=bit;gate(3,0);assert(!m.claims);}
    for(unsigned bit=2;bit<=32;bit<<=1) {setup();m.enabled=bit;gate(3,0);assert(!m.claims);}
    setup();m.old_probe=1;gate(7,0);assert(!m.claims);
    setup();m.old_diag=1;gate(7,0);assert(!m.claims);
    setup();m.reserve_fail=1;gate(4,0);assert(m.claims==1&&!m.maps);
    for(unsigned fail=1;fail<=3;++fail){setup();m.map_fail=fail;gate(5,3^fail);assert(!m.reads);}
    for(unsigned i=1;i<=10;++i){setup();m.change_cfg=i;gate(6,3);assert(m.cfg_at==10);}
}
static void dump(void) {
    printf("[");for(unsigned i=0;i<m.count;++i)printf("%s[%u,0,%llu,%llu]",i?",":"",m.marks[i].code,
        (unsigned long long)m.marks[i].a,(unsigned long long)m.marks[i].b);puts("]");
}
static void transaction(void)
{
    setup();SweetPMIFSurveyStart();assert(!m.live&&m.writes==12&&m.reads==34);
    assert(m.claims==1&&m.maps==2&&m.unmaps==2&&survey_session.completed_count==6);
    assert(m.count==107&&m.marks[106].code==491&&m.marks[106].a==3);
    assert(m.marks[102].code==490&&m.marks[102].a==((6ull<<32)|1)&&m.marks[102].b==6);
    dump();
    for(unsigned i=1;i<=6;++i){
        setup();m.nonidle=i;SweetPMIFSurveyStart();assert(m.writes==2*(i-1)&&!m.live);dump();
        setup();m.err18=i;SweetPMIFSurveyStart();assert(m.writes==2*(i-1)+1&&!m.live);dump();
    }
    setup();SweetPMIFSurveyStart();unsigned clocks=m.clock_at;
    for(unsigned i=2;i<=clocks;++i)for(unsigned kind=0;kind<2;++kind){
        setup();m.force_at=i;m.forced=kind?100001000:0;
        SweetPMIFSurveyStart();assert(!m.live&&survey_session.result==(kind?-5:-4));dump();
    }
}
static void boundary(void)
{
    setup();struct survey_mapping maps={SURVEY_PMIF_PAGE+0x100000000ull,0,0};
    uint32_t value=0x12345678;
    const uint64_t denied[]={0,0x1c015884,0x1c0158a4,0x1c0158ac,0x1c015894+0x100000000ull};
    for(unsigned i=0;i<sizeof(denied)/sizeof(denied[0]);++i) {
        assert(survey_read(&maps,denied[i],&value)==-1&&value==0x12345678);
        assert(survey_write(&maps,denied[i],2)==-1);
    }
    assert(survey_write(&maps,MT6983_PMIF_PROBE_ACC,0xe4001bcd)==-1);
    assert(survey_write(&maps,MT6983_PMIF_PROBE_ACC,0xc4001bce)==-1);
    assert(survey_write(&maps,MT6983_PMIF_PROBE_CLR,2)==-1);
    maps.pmif=0;assert(survey_read(&maps,MT6983_PMIF_PROBE_RDATA,&value)==-1);
    assert(survey_write(&maps,MT6983_PMIF_PROBE_ACC,0xc4001bcd)==-1);
    assert(!m.count&&!m.reads&&!m.writes);
}
int main(int argc,char **argv) {
    assert(argc==2);
    if(!strcmp(argv[1],"guards"))guards();
    else if(!strcmp(argv[1],"transaction"))transaction();
    else {assert(!strcmp(argv[1],"boundary"));boundary();}
    puts("PASS");return 0;
}
'''


@unittest.skipUnless(shutil.which('cc'), 'needs C compiler')
class SurveyFixtureTests(unittest.TestCase):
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
            p = work / name
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(body)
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

    def test_disabled_args_board_clients_and_all_config_gates(self):
        self.case('guards')

    def test_observed_and_every_clock_failure_ledger_matches_decoder(self):
        import json
        import importlib.util
        spec = importlib.util.spec_from_file_location('survey_marks', ROOT/'tools/sweet-marks.py')
        marks = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(marks)
        result = self.case('transaction')
        fixtures = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('[')]
        self.assertEqual(len(fixtures), 193)
        self.assertEqual(len(fixtures[0]), 107)
        for i, rows in enumerate(fixtures):
            decoded = '\n'.join(marks.decode_pmif_survey(rows))
            with self.subTest(i=i):
                self.assertNotIn('incomplete/unverified', decoded)
                self.assertEqual('raw sequence OBSERVED' in decoded, i == 0)
                self.assertIn('UNVALIDATED', decoded)

    def test_exact_mmio_boundary_rejects_writes_and_aliases(self):
        self.case('boundary')

    @unittest.skipUnless(shutil.which('git'), 'needs git')
    def test_patch_reconstructs_all_three_new_sources(self):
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

    def case(self, name):
        p = subprocess.run([str(self.binary), name], capture_output=True, text=True, timeout=10)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        return p


if __name__ == '__main__':
    unittest.main()
