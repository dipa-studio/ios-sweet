#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "fdt.h"

int main(int argc, char **argv)
{
    if (argc != 2)
        return 2;
    FILE *f = fopen(argv[1], "rb");
    if (!f)
        return 2;
    if (fseek(f, 0, SEEK_END) || ftell(f) < 0)
        return 2;
    long size = ftell(f);
    rewind(f);
    void *blob = aligned_alloc(16, (size_t)((size + 15) & ~15L));
    if (!blob || fread(blob, 1, (size_t)size, f) != (size_t)size)
        return 2;
    fclose(f);

    uint64_t start = 0, end = 0, missing = 0;
    int a = fdt_chosen_u64((uintptr_t)blob, "linux,initrd-start", &start);
    int b = fdt_chosen_u64((uintptr_t)blob, "linux,initrd-end", &end);
    int c = fdt_chosen_u64((uintptr_t)blob, "property-that-does-not-exist", &missing);
    printf("initrd-start: %d 0x%llx\n", a, (unsigned long long)start);
    printf("initrd-end:   %d 0x%llx\n", b, (unsigned long long)end);
    printf("missing:      %d\n", c);
    free(blob);
    return (a && b && !c && end > start) ? 0 : 1;
}
