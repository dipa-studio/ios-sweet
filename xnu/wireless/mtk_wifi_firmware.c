/* Format reference: OnePlusOSS/android_kernel_modules_oneplus_mt6983,
 * a362bee38655f234d8ba4d5e24ccaa465254aef1, gen4m/include/chips/fw_dl.h,
 * chips/common/fw_dl.c (wlanGetConnacTailerInfo/wlanGetConnacFwInfo), and
 * chips/soc7_0/soc7_0.c and include/chips/soc7_0.h
 * (ROM_EMI_HEADER/download stage).
 * Decode bytes explicitly: no packed/native-endian struct casts or allocation.
 */
#include "mtk_wifi_firmware.h"

static uint32_t
read_le32(const uint8_t *p)
{
    return (uint32_t)p[0] | (uint32_t)p[1] << 8 |
        (uint32_t)p[2] << 16 | (uint32_t)p[3] << 24;
}

int
mtk_wifi_firmware_parse(const uint8_t *image, size_t length,
    struct mtk_wifi_firmware *output)
{
    struct mtk_wifi_firmware result = {0};
    const uint8_t *common;
    size_t common_offset, table_bytes, cursor = 0, i;

    if (!image || !output || length > UINT32_MAX)
        return MTK_WIFI_FIRMWARE_ARGUMENT;
    if (length < MTK_WIFI_COMMON_TAILER_BYTES)
        return MTK_WIFI_FIRMWARE_TRUNCATED;
    common_offset = length - MTK_WIFI_COMMON_TAILER_BYTES;
    common = image + common_offset;
    if (common[3] != 2 || common[4] > 1)
        return MTK_WIFI_FIRMWARE_UNSUPPORTED;
    if (!common[2] || common[2] > MTK_WIFI_MAX_REGIONS)
        return MTK_WIFI_FIRMWARE_FORMAT;
    table_bytes = (size_t)common[2] * MTK_WIFI_REGION_TAILER_BYTES;
    if (table_bytes > common_offset)
        return MTK_WIFI_FIRMWARE_TRUNCATED;
    result.tailer_offset = common_offset - table_bytes;

    for (i = 0; i < common[2]; i++) {
        const uint8_t *descriptor = image + result.tailer_offset +
            i * MTK_WIFI_REGION_TAILER_BYTES;
        struct mtk_wifi_region *region = &result.regions[i];
        region->unchecked_crc = read_le32(descriptor);
        region->destination = read_le32(descriptor + 16);
        region->length = read_le32(descriptor + 20);
        region->features = descriptor[24];
        /* bits0..4: encryption, key index, compression, encryption mode.
         * Even inconsistent key/mode-only flags must not silently pass. */
        if ((region->features & 0x1fu) || read_le32(descriptor + 4) ||
            read_le32(descriptor + 8))
            return MTK_WIFI_FIRMWARE_UNSUPPORTED;
        if (!region->length)
            return MTK_WIFI_FIRMWARE_FORMAT;
        if (region->length > result.tailer_offset - cursor)
            return MTK_WIFI_FIRMWARE_RANGE;
        /* A destination's final byte must fit the firmware's 32-bit space. */
        if (region->length - 1u > UINT32_MAX - region->destination)
            return MTK_WIFI_FIRMWARE_RANGE;
        if (region->features & MTK_WIFI_FEATURE_EMI) {
            /* Vendor masks with 0x00ffffff. Reject unrepresentable aliases
             * instead of silently dropping an unexpected address prefix. */
            if ((region->destination >> 24) != 0xf0u)
                return MTK_WIFI_FIRMWARE_FORMAT;
            region->emi_offset = region->destination & 0x00ffffffu;
            if (region->length > 0x01000000u - region->emi_offset)
                return MTK_WIFI_FIRMWARE_RANGE;
        }
        region->file_offset = cursor;
        region->data = image + cursor;
        /* This advance includes NOT_DOWNLOAD regions, matching SOC7's loop. */
        cursor += region->length;
    }
    result.payload_bytes = cursor;
    if (cursor != result.tailer_offset) {
        if (!common[4])
            return MTK_WIFI_FIRMWARE_FORMAT;
        result.release_info = image + cursor;
        result.release_info_bytes = result.tailer_offset - cursor;
    }
    result.chip_info = common[0];
    result.eco_code = common[1];
    result.region_count = common[2];
    result.format_version = common[3];
    result.format_flag = common[4];
    for (i = 0; i < sizeof(result.ram_version); i++)
        result.ram_version[i] = common[7 + i];
    for (i = 0; i < sizeof(result.build_date); i++)
        result.build_date[i] = common[17 + i];
    result.unchecked_crc = read_le32(common + 32);
    *output = result;
    return MTK_WIFI_FIRMWARE_OK;
}

int
mtk_wifi_rom_emi_parse(const uint8_t *image, size_t length,
    struct mtk_wifi_rom_emi *output)
{
    struct mtk_wifi_rom_emi result = {0};
    size_t i;

    if (!image || !output || length > UINT32_MAX)
        return MTK_WIFI_FIRMWARE_ARGUMENT;
    if (length <= MTK_WIFI_ROM_EMI_HEADER_BYTES)
        return MTK_WIFI_FIRMWARE_TRUNCATED;
    result.firmware_address = read_le32(image + 24);
    if ((result.firmware_address >> 24) != 0xf0u)
        return MTK_WIFI_FIRMWARE_FORMAT;
    result.emi_offset = result.firmware_address & 0x00ffffffu;
    result.payload_bytes = length - MTK_WIFI_ROM_EMI_HEADER_BYTES;
    if (result.payload_bytes > 0x01000000u - result.emi_offset)
        return MTK_WIFI_FIRMWARE_RANGE;
    result.payload = image + MTK_WIFI_ROM_EMI_HEADER_BYTES;
    result.patch_type = read_le32(image + 28);
    for (i = 0; i < sizeof(result.datetime); i++)
        result.datetime[i] = image[i];
    for (i = 0; i < sizeof(result.platform); i++)
        result.platform[i] = image[16 + i];
    for (i = 0; i < sizeof(result.hardware_version); i++) {
        result.hardware_version[i] = image[20 + i];
        result.software_version[i] = image[22 + i];
    }
    for (i = 0; i < sizeof(result.unchecked_crc); i++)
        result.unchecked_crc[i] = image[32 + i];
    *output = result;
    return MTK_WIFI_FIRMWARE_OK;
}
