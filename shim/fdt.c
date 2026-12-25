/*
 * Minimal flattened-device-tree parsing to find /chosen initrd addresses.
 * Big-endian, 4-byte aligned tokens; bounds are checked against totalsize.
 */
#include "fdt.h"

#define FDT_MAGIC 0xd00dfeedU
#define FDT_BEGIN_NODE 1U
#define FDT_END_NODE 2U
#define FDT_PROP 3U
#define FDT_NOP 4U
#define FDT_END 9U

static uint32_t be32(uintptr_t a)
{
    return __builtin_bswap32(*(volatile uint32_t *)a);
}

static int streq(const char *a, const char *b)
{
    while (*a && *a == *b)
        a++, b++;
    return *a == *b;
}

static uintptr_t align4(uintptr_t a)
{
    return (a + 3) & ~3UL;
}

static uintptr_t skip_str(uintptr_t p, uintptr_t limit)
{
    while (p < limit && *(volatile char *)p)
        p++;
    return p < limit ? p + 1 : 0;
}

int fdt_chosen_u64(uintptr_t fdt, const char *prop, uint64_t *out)
{
    if (!fdt || be32(fdt) != FDT_MAGIC)
        return 0;

    uint32_t total = be32(fdt + 4);
    uint32_t struct_off = be32(fdt + 8);
    uint32_t strings_off = be32(fdt + 12);
    uint32_t struct_size = be32(fdt + 36);
    uint32_t strings_size = be32(fdt + 32);
    if (total < 40 || struct_off > total || struct_size > total - struct_off ||
        strings_off > total || strings_size > total - strings_off)
        return 0;

    uintptr_t p = fdt + struct_off;
    uintptr_t end = p + struct_size;
    uintptr_t strings = fdt + strings_off;
    uintptr_t strings_end = strings + strings_size;
    int depth = 0;
    int chosen_depth = -1;

    while (p + 4 <= end) {
        uint32_t tok = be32(p);
        p += 4;
        switch (tok) {
        case FDT_BEGIN_NODE: {
            uintptr_t name_end = skip_str(p, end);
            if (!name_end)
                return 0;
            if (depth == 1 && streq((const char *)p, "chosen"))
                chosen_depth = 2;
            depth++;
            p = align4(name_end);
            break;
        }
        case FDT_END_NODE:
            if (depth == chosen_depth)
                return 0;
            depth--;
            if (depth < 0)
                return 0;
            break;
        case FDT_PROP: {
            if (p + 8 > end)
                return 0;
            uint32_t len = be32(p), nameoff = be32(p + 4);
            p += 8;
            if (len > (uint32_t)(end - p) || nameoff >= strings_size)
                return 0;
            uintptr_t name = strings + nameoff;
            uintptr_t name_end = skip_str(name, strings_end);
            if (!name_end)
                return 0;
            if (depth == chosen_depth && streq((const char *)name, prop)) {
                if (len == 4)
                    *out = be32(p);
                else if (len == 8)
                    *out = (uint64_t)be32(p) << 32 | be32(p + 4);
                else
                    return 0;
                return 1;
            }
            p = align4(p + len);
            break;
        }
        case FDT_NOP:
            break;
        case FDT_END:
            return 0;
        default:
            return 0;
        }
    }
    return 0;
}
