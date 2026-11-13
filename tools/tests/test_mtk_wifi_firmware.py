"""Exercise actual bounded Wi-Fi metadata parsers under ASan and UBSan."""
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
#include "mtk_wifi_firmware.h"

/* Independent fixed fixture: 3 payloads (4/3/5B), 3B release metadata,
 * 3 descriptors and the 36B common tailer. Use an unaligned input address. */
#define IMAGE_BYTES 171u
#define TABLE 15u
#define COMMON 135u
static void le32(uint8_t *p, uint32_t v) {
    p[0]=(uint8_t)v; p[1]=(uint8_t)(v>>8);
    p[2]=(uint8_t)(v>>16); p[3]=(uint8_t)(v>>24);
}
static void fixture(uint8_t *image) {
    memset(image,0,IMAGE_BYTES);
    memcpy(image,"abcdEFG12345rel",15);
    const uint32_t addresses[]={0x00904000,0x02201c00,0xf04ad400};
    const uint32_t lengths[]={4,3,5};
    const uint8_t features[]={0x20,0x40,0x80};
    for (size_t i=0;i<3;i++) {
        uint8_t *d=image+TABLE+40*i;
        le32(d,0x12345678u+(uint32_t)i);
        le32(d+16,addresses[i]);le32(d+20,lengths[i]);d[24]=features[i];
    }
    uint8_t *c=image+COMMON;
    c[0]=0x12;c[1]=0;c[2]=3;c[3]=2;c[4]=1;
    memcpy(c+7,"____000000",10);memcpy(c+17,"20240109112047",15);
    le32(c+32,0xc20472a6);
}
static void failure(const uint8_t *image,size_t length,int expected) {
    struct mtk_wifi_firmware result,before;
    memset(&result,0xa5,sizeof(result));memcpy(&before,&result,sizeof(result));
    assert(mtk_wifi_firmware_parse(image,length,&result)==expected);
    assert(memcmp(&result,&before,sizeof(result))==0);
}
static void normal_test(void) {
    uint8_t storage[IMAGE_BYTES+1],*image=storage+1;
    struct mtk_wifi_firmware result;
    fixture(image);
    assert(mtk_wifi_firmware_parse(image,IMAGE_BYTES,&result)==0);
    assert(result.region_count==3 && result.chip_info==0x12 && result.eco_code==0);
    assert(result.format_version==2 && result.format_flag==1);
    assert(result.payload_bytes==12 && result.tailer_offset==15);
    assert(result.release_info==image+12 && result.release_info_bytes==3);
    assert(memcmp(result.release_info,"rel",3)==0);
    assert(result.unchecked_crc==0xc20472a6);
    assert(memcmp(result.ram_version,"____000000",10)==0);
    assert(memcmp(result.build_date,"20240109112047",15)==0);
    assert(result.regions[0].data==image && result.regions[0].length==4);
    assert(result.regions[0].features==MTK_WIFI_FEATURE_RAM_ENTRY);
    assert(result.regions[1].data==image+4 && result.regions[1].file_offset==4);
    assert(result.regions[1].features==MTK_WIFI_FEATURE_NOT_DOWNLOAD);
    assert(result.regions[2].data==image+7 && result.regions[2].file_offset==7);
    assert(result.regions[2].length==5 && result.regions[2].destination==0xf04ad400);
    assert(result.regions[2].emi_offset==0x4ad400 && result.regions[2].features==0x80);
    assert(result.regions[1].unchecked_crc==0x12345679);
    /* A parsed CRC is explicitly unchecked; metadata parsing is not integrity. */
    image[0]^=0xff;
    assert(mtk_wifi_firmware_parse(image,IMAGE_BYTES,&result)==0);
}
static void truncated_test(void) {
    uint8_t image[IMAGE_BYTES];fixture(image);
    for(size_t n=0;n<36;n++) failure(image,n,MTK_WIFI_FIRMWARE_TRUNCATED);
    /* A complete common tailer declaring a table larger than its prefix. */
    for(size_t n=36;n<120+36;n++) {
        uint8_t short_image[156]={0};
        memcpy(short_image+n-36,image+COMMON,36);
        failure(short_image,n,MTK_WIFI_FIRMWARE_TRUNCATED);
    }
    failure(NULL,0,MTK_WIFI_FIRMWARE_ARGUMENT);
    failure(image,SIZE_MAX,MTK_WIFI_FIRMWARE_ARGUMENT);
    assert(mtk_wifi_firmware_parse(image,IMAGE_BYTES,NULL)==MTK_WIFI_FIRMWARE_ARGUMENT);
}
static void format_test(void) {
    uint8_t image[IMAGE_BYTES];fixture(image);
    image[COMMON+2]=0;failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_FORMAT);
    image[COMMON+2]=11;failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_FORMAT);
    fixture(image);image[COMMON+3]=1;
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_UNSUPPORTED);
    fixture(image);image[COMMON+4]=2;
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_UNSUPPORTED);
    fixture(image);image[COMMON+4]=0;
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_FORMAT);
    fixture(image);le32(image+TABLE+20,0);
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_FORMAT);
    /* A ROM-patch/scatter-style header is not accepted as Connac RAM code. */
    memset(image,0xff,sizeof(image));
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_UNSUPPORTED);
}
static void range_test(void) {
    uint8_t image[IMAGE_BYTES];fixture(image);
    le32(image+TABLE+20,UINT32_MAX);
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_RANGE);
    fixture(image);le32(image+TABLE+40+20,12);
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_RANGE);
    fixture(image);le32(image+TABLE+16,0xfffffffe);
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_RANGE);
    fixture(image);le32(image+TABLE+80+16,0xf0fffffd);
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_RANGE);
    fixture(image);le32(image+TABLE+80+16,0x704ad400);
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_FORMAT);
    /* Last destination byte 0xffffffff is representable. */
    fixture(image);le32(image+TABLE+16,0xfffffffc);
    struct mtk_wifi_firmware result;
    assert(mtk_wifi_firmware_parse(image,IMAGE_BYTES,&result)==0);
}
static void feature_test(void) {
    uint8_t image[IMAGE_BYTES];
    /* Each encryption, key, compression and scramble bit is unsupported,
     * including on a NOT_DOWNLOAD region; malformed flags cannot hide. */
    for(unsigned bit=0;bit<5;bit++) {
        fixture(image);image[TABLE+40+24]|=(uint8_t)(1u<<bit);
        failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_UNSUPPORTED);
    }
    fixture(image);le32(image+TABLE+4,1);
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_UNSUPPORTED);
    fixture(image);le32(image+TABLE+8,UINT32_MAX);
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_UNSUPPORTED);
    fixture(image);image[TABLE+24]=0xe0;
    /* Bit7 still requires a representable EMI firmware address. */
    failure(image,IMAGE_BYTES,MTK_WIFI_FIRMWARE_FORMAT);
    le32(image+TABLE+16,0xf0000100);
    struct mtk_wifi_firmware result;
    assert(mtk_wifi_firmware_parse(image,IMAGE_BYTES,&result)==0);
    assert(result.regions[0].features==0xe0 && result.regions[1].file_offset==4);
}
static void plain_test(void) {
    uint8_t original[IMAGE_BYTES],image[IMAGE_BYTES-3];fixture(original);
    memcpy(image,original,12);memcpy(image+12,original+15,156);
    image[132+4]=0;
    struct mtk_wifi_firmware result;
    assert(mtk_wifi_firmware_parse(image,sizeof(image),&result)==0);
    assert(result.release_info==NULL && result.release_info_bytes==0);
    assert(result.payload_bytes==12 && result.tailer_offset==12);
}
static void rom_fixture(uint8_t *image) {
    memset(image,0,56);memcpy(image,"20240109111959a\nALPS",20);
    image[20]=0x8a;image[21]=0x10;image[22]=0x8a;image[23]=0x10;
    le32(image+24,0xf0380001);le32(image+28,0x04000000);
    for(size_t i=32;i<56;i++)image[i]=(uint8_t)i;
}
static void rom_failure(const uint8_t *image,size_t length,int expected) {
    struct mtk_wifi_rom_emi result,before;
    memset(&result,0xa5,sizeof(result));memcpy(&before,&result,sizeof(result));
    assert(mtk_wifi_rom_emi_parse(image,length,&result)==expected);
    assert(memcmp(&result,&before,sizeof(result))==0);
}
static void rom_test(void) {
    uint8_t storage[57],*image=storage+1;rom_fixture(image);
    struct mtk_wifi_rom_emi result;
    assert(mtk_wifi_rom_emi_parse(image,56,&result)==0);
    assert(result.payload==image+48 && result.payload_bytes==8);
    assert(result.firmware_address==0xf0380001 && result.emi_offset==0x380001);
    assert(result.patch_type==0x04000000);
    assert(memcmp(result.datetime,"20240109111959a\n",16)==0);
    assert(memcmp(result.platform,"ALPS",4)==0);
    assert(result.hardware_version[0]==0x8a && result.software_version[1]==0x10);
    assert(memcmp(result.unchecked_crc,image+32,16)==0);
    /* File total length supplies payload length; no trailing bytes ignored. */
    assert(mtk_wifi_rom_emi_parse(image,55,&result)==0 && result.payload_bytes==7);
    for(size_t n=0;n<=48;n++)rom_failure(image,n,MTK_WIFI_FIRMWARE_TRUNCATED);
    rom_failure(NULL,56,MTK_WIFI_FIRMWARE_ARGUMENT);
    rom_failure(image,SIZE_MAX,MTK_WIFI_FIRMWARE_ARGUMENT);
    assert(mtk_wifi_rom_emi_parse(image,56,NULL)==MTK_WIFI_FIRMWARE_ARGUMENT);
    image[27]=0x70;rom_failure(image,56,MTK_WIFI_FIRMWARE_FORMAT);
    image[27]=0xf0;le32(image+24,0xf0fffff9);
    rom_failure(image,56,MTK_WIFI_FIRMWARE_RANGE);
    le32(image+24,0xf0fffff8);
    assert(mtk_wifi_rom_emi_parse(image,56,&result)==0);
}
static void mutations_test(void) {
    uint32_t state=0x69837961;
    for(unsigned iteration=0;iteration<3000;iteration++) {
        uint8_t image[IMAGE_BYTES];fixture(image);
        state=state*1664525u+1013904223u;
        size_t index=(state>>8)%sizeof(image);
        image[index]^=(uint8_t)((state>>24)|1);
        struct mtk_wifi_firmware result,before;
        memset(&result,0xa5,sizeof(result));memcpy(&before,&result,sizeof(result));
        int status=mtk_wifi_firmware_parse(image,sizeof(image),&result);
        if(status)assert(memcmp(&result,&before,sizeof(result))==0);
        else {
            size_t cursor=0;
            for(size_t i=0;i<result.region_count;i++) {
                assert(result.regions[i].file_offset==cursor);
                assert(result.regions[i].data==image+cursor);
                assert(result.regions[i].length<=result.tailer_offset-cursor);
                cursor+=result.regions[i].length;
            }
            assert(cursor==result.payload_bytes && cursor<=result.tailer_offset);
        }
        struct mtk_wifi_rom_emi rom,prior;
        memset(&rom,0xa5,sizeof(rom));memcpy(&prior,&rom,sizeof(rom));
        status=mtk_wifi_rom_emi_parse(image,sizeof(image),&rom);
        if(status)assert(memcmp(&rom,&prior,sizeof(rom))==0);
        else assert(rom.payload==image+48 && rom.payload_bytes==sizeof(image)-48);
    }
}
int main(int argc,char **argv) {
    assert(argc==2);
    if(!strcmp(argv[1],"normal"))normal_test();
    else if(!strcmp(argv[1],"truncated"))truncated_test();
    else if(!strcmp(argv[1],"format"))format_test();
    else if(!strcmp(argv[1],"range"))range_test();
    else if(!strcmp(argv[1],"features"))feature_test();
    else if(!strcmp(argv[1],"plain"))plain_test();
    else if(!strcmp(argv[1],"rom"))rom_test();
    else if(!strcmp(argv[1],"mutations"))mutations_test();
    else assert(0);
    return 0;
}
'''


class WifiFirmwareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        compiler = shutil.which("clang")
        if not compiler:
            raise unittest.SkipTest("clang is required")
        cls.temp = tempfile.TemporaryDirectory(prefix="mtk-wifi-firmware-test-")
        directory = Path(cls.temp.name)
        harness = directory / "harness.c"
        harness.write_text(HARNESS)
        cls.executable = directory / "test"
        subprocess.run([
            compiler, "-std=c11", "-Wall", "-Wextra", "-Werror", "-g", "-O1",
            "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
            "-I", str(ROOT / "xnu/wireless"), str(harness),
            str(ROOT / "xnu/wireless/mtk_wifi_firmware.c"),
            "-o", str(cls.executable),
        ], check=True, capture_output=True, text=True)

    @classmethod
    def tearDownClass(cls):
        cls.temp.cleanup()

    def run_case(self, case):
        result = subprocess.run([str(self.executable), case], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_fixed_metadata_and_consecutive_regions(self):
        self.run_case("normal")

    def test_truncated_tables_and_arguments(self):
        self.run_case("truncated")

    def test_bad_formats_counts_and_unsupported_layouts(self):
        self.run_case("format")

    def test_payload_destination_and_emi_ranges(self):
        self.run_case("range")

    def test_reject_crypto_compression_preserve_semantic_flags(self):
        self.run_case("features")

    def test_plain_layout_without_release_metadata(self):
        self.run_case("plain")

    def test_explicit_single_header_rom_emi_format(self):
        self.run_case("rom")

    def test_bounded_metadata_mutations(self):
        self.run_case("mutations")


if __name__ == "__main__":
    unittest.main()
