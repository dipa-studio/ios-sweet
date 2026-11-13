#ifndef SWEET_MTK_WIFI_FIRMWARE_H
#define SWEET_MTK_WIFI_FIRMWARE_H

#include <stddef.h>
#include <stdint.h>

#define MTK_WIFI_COMMON_TAILER_BYTES 36u
#define MTK_WIFI_REGION_TAILER_BYTES 40u
#define MTK_WIFI_MAX_REGIONS 10u
#define MTK_WIFI_ROM_EMI_HEADER_BYTES 48u

/* On-disk feature bits, not DOWNLOAD_CONFIG command bits. */
#define MTK_WIFI_FEATURE_RAM_ENTRY 0x20u
#define MTK_WIFI_FEATURE_NOT_DOWNLOAD 0x40u
#define MTK_WIFI_FEATURE_EMI 0x80u

enum mtk_wifi_firmware_result {
    MTK_WIFI_FIRMWARE_OK = 0,
    MTK_WIFI_FIRMWARE_ARGUMENT = -1,
    MTK_WIFI_FIRMWARE_TRUNCATED = -2,
    MTK_WIFI_FIRMWARE_FORMAT = -3,
    MTK_WIFI_FIRMWARE_UNSUPPORTED = -4,
    MTK_WIFI_FIRMWARE_RANGE = -5
};

struct mtk_wifi_region {
    const uint8_t *data;       /* Borrowed, consecutive bytes in the input. */
    size_t file_offset;
    uint32_t length;
    uint32_t destination;     /* Firmware address; NEVER an AP physical PA. */
    uint32_t emi_offset;      /* Low 24 bits, valid only with FEATURE_EMI. */
    uint32_t unchecked_crc;   /* Raw descriptor field; no CRC is verified. */
    uint8_t features;
};

struct mtk_wifi_firmware {
    struct mtk_wifi_region regions[MTK_WIFI_MAX_REGIONS];
    size_t payload_bytes;
    size_t tailer_offset;
    /* Optional gap between payloads and region tailers. Release-info TLVs
     * remain opaque, bounded bytes; do not print them as a C string. */
    const uint8_t *release_info;
    size_t release_info_bytes;
    uint32_t unchecked_crc;   /* Raw common field, not authentication. */
    uint8_t chip_info;
    uint8_t eco_code;         /* Raw file value; vendor logs eco_code + 1. */
    uint8_t region_count;
    uint8_t format_version;
    uint8_t format_flag;
    uint8_t ram_version[10];  /* Fixed-width bytes, not NUL-terminated. */
    uint8_t build_date[15];
};

struct mtk_wifi_rom_emi {
    const uint8_t *payload;   /* All input bytes after the single 48B header. */
    size_t payload_bytes;
    uint32_t firmware_address;
    uint32_t emi_offset;
    uint32_t patch_type;
    uint8_t datetime[16];     /* Fixed-width bytes, not C strings. */
    uint8_t platform[4];
    uint8_t hardware_version[2];
    uint8_t software_version[2];
    uint8_t unchecked_crc[16];
};

/* Parse the SOC7 Connac normal RAM-code layout (common format version 2).
 * No allocation, file IO, mapping, DMA, commands or firmware selection.
 * Encryption/key/mode bits, compressed images, and nonzero decompression
 * size/block parameters are unsupported. This does not parse legacy Harvard
 * tailers, ROM patches/scatter descriptors or implement scatter transport.
 * NOT_DOWNLOAD regions still consume file bytes, as in the vendor loader.
 * Output is untouched on failure. Input must reference length immutable bytes
 * and must remain alive while its borrowed pointers are used.
 * Success establishes bounded metadata only: no checksums/authentication,
 * current chip/ECO compatibility, destination authorization, EMI allocation,
 * current PA/remap/MPU state or controller readiness is established.
 */
int mtk_wifi_firmware_parse(const uint8_t *, size_t,
    struct mtk_wifi_firmware *);

/* Explicit SOC7 MCU ROM EMI format, distinct from Connac tailers and the BT
 * checksum wrapper. SOC7 uses the complete file length minus 48 for payload;
 * it separately writes a 16B date code, not a second concatenated section.
 * The same metadata-only/borrowed-pointer/failure contract applies. The owner
 * must validate this complete payload against its board-specific EMI window.
 */
int mtk_wifi_rom_emi_parse(const uint8_t *, size_t,
    struct mtk_wifi_rom_emi *);

#endif
