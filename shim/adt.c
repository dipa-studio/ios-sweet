#include "adt.h"

#define ADT_MAX_DEPTH 32U

static uint32_t le32(const uint8_t *p)
{
    return (uint32_t)p[0] |
           ((uint32_t)p[1] << 8) |
           ((uint32_t)p[2] << 16) |
           ((uint32_t)p[3] << 24);
}

static uint64_t le64(const uint8_t *p)
{
    return (uint64_t)le32(p) | ((uint64_t)le32(p + 4) << 32);
}

static int name_equal(const uint8_t *p, size_t n, const char *s)
{
    size_t i = 0;
    while (i < n && s[i] && p[i] == (uint8_t)s[i])
        i++;
    return i < n && p[i] == 0 && s[i] == 0;
}

static int node_end(const uint8_t *node, const uint8_t *limit,
                    const uint8_t **out, unsigned depth)
{
    if (depth > ADT_MAX_DEPTH || node > limit || (size_t)(limit - node) < 8)
        return 0;

    uint32_t nprops = le32(node);
    uint32_t nchildren = le32(node + 4);
    const uint8_t *p = node + 8;

    if (nprops > 4096 || nchildren > 4096)
        return 0;

    for (uint32_t i = 0; i < nprops; i++) {
        if (p > limit || (size_t)(limit - p) < 36)
            return 0;
        uint32_t raw_size = le32(p + 32);
        uint32_t length = raw_size & 0x7fffffffU;
        uint32_t padded = (length + 3U) & ~3U;
        if (padded < length || (size_t)(limit - (p + 36)) < padded)
            return 0;
        p += 36 + padded;
    }

    for (uint32_t i = 0; i < nchildren; i++) {
        const uint8_t *child_end = 0;
        if (!node_end(p, limit, &child_end, depth + 1) || child_end <= p)
            return 0;
        p = child_end;
    }

    *out = p;
    return 1;
}

static int find_prop(const uint8_t *node, const uint8_t *limit,
                     const char *wanted, const uint8_t **value,
                     uint32_t *length, const uint8_t **children)
{
    if (node > limit || (size_t)(limit - node) < 8)
        return 0;
    uint32_t nprops = le32(node);
    uint32_t nchildren = le32(node + 4);
    const uint8_t *p = node + 8;

    for (uint32_t i = 0; i < nprops; i++) {
        if (p > limit || (size_t)(limit - p) < 36)
            return 0;
        uint32_t raw_size = le32(p + 32);
        uint32_t len = raw_size & 0x7fffffffU;
        uint32_t padded = (len + 3U) & ~3U;
        if (padded < len || (size_t)(limit - (p + 36)) < padded)
            return 0;
        if (name_equal(p, 32, wanted)) {
            if (value)
                *value = p + 36;
            if (length)
                *length = len;
        }
        p += 36 + padded;
    }
    if (children)
        *children = p;
    (void)nchildren;
    return 1;
}

static int find_child(const uint8_t *parent, const uint8_t *limit,
                      const char *wanted, const uint8_t **found)
{
    const uint8_t *child = 0;
    if (!find_prop(parent, limit, "name", 0, 0, &child))
        return 0;

    uint32_t nchildren = le32(parent + 4);
    for (uint32_t i = 0; i < nchildren; i++) {
        const uint8_t *child_end = 0;
        const uint8_t *name = 0;
        uint32_t name_len = 0;
        if (!node_end(child, limit, &child_end, 1) ||
            !find_prop(child, child_end, "name", &name, &name_len, 0))
            return 0;
        if (name && name_equal(name, name_len, wanted)) {
            *found = child;
            return 1;
        }
        child = child_end;
    }
    return 0;
}

int adt_validate(const void *blob, size_t size)
{
    if (!blob || size < 8 || size > 2U * 1024U * 1024U)
        return 0;
    const uint8_t *start = (const uint8_t *)blob;
    const uint8_t *end = 0;
    if (!node_end(start, start + size, &end, 0) || end != start + size)
        return 0;
    const uint8_t *root_name = 0;
    uint32_t root_name_len = 0;
    if (!find_prop(start, end, "name", &root_name, &root_name_len, 0) ||
        !root_name || !name_equal(root_name, root_name_len, "device-tree"))
        return 0;
    const uint8_t *chosen = 0;
    return find_child(start, end, "chosen", &chosen);
}

int adt_root_compatible_has(const void *blob, size_t size, const char *wanted)
{
    if (!blob || !wanted || !adt_validate(blob, size))
        return 0;
    const uint8_t *start = (const uint8_t *)blob;
    const uint8_t *end = start + size;
    const uint8_t *value = 0;
    uint32_t length = 0;
    if (!find_prop(start, end, "compatible", &value, &length, 0) || !value)
        return 0;
    uint32_t off = 0;
    while (off < length) {
        uint32_t n = off;
        while (n < length && value[n])
            n++;
        if (n == length)
            return 0;
        if (name_equal(value + off, n - off + 1, wanted))
            return 1;
        off = n + 1;
    }
    return 0;
}

int adt_chosen_u64(const void *blob, size_t size, const char *property, uint64_t *out)
{
    if (!out || !adt_validate(blob, size))
        return 0;
    const uint8_t *start = (const uint8_t *)blob;
    const uint8_t *end = start + size;
    const uint8_t *chosen = 0;
    if (!find_child(start, end, "chosen", &chosen))
        return 0;
    const uint8_t *value = 0;
    uint32_t length = 0;
    if (!find_prop(chosen, end, property, &value, &length, 0) ||
        !value || length != 8)
        return 0;
    *out = le64(value);
    return 1;
}
