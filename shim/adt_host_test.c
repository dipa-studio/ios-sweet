#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include "adt.h"

int main(int argc, char **argv)
{
    if (argc != 2)
        return 2;
    FILE *f = fopen(argv[1], "rb");
    if (!f || fseek(f, 0, SEEK_END))
        return 2;
    long size = ftell(f);
    if (size <= 0)
        return 2;
    rewind(f);
    void *blob = malloc((size_t)size);
    if (!blob || fread(blob, 1, (size_t)size, f) != (size_t)size)
        return 2;
    fclose(f);

    uint64_t base = 0, length = 0;
    int valid = adt_validate(blob, (size_t)size);
    int truncated_rejected = !adt_validate(blob, (size_t)size - 1);
    int wrong_compatible = !adt_root_compatible_has(blob, (size_t)size, "qcom,sweet");
    int tucana = adt_root_compatible_has(blob, (size_t)size, "qcom,tucana");
    int sm7150 = adt_root_compatible_has(blob, (size_t)size, "qcom,sm7150");
    int have_base = adt_chosen_u64(blob, (size_t)size, "dram-base", &base);
    int have_length = adt_chosen_u64(blob, (size_t)size, "dram-size", &length);
    printf("ADT valid=%d truncated-rejected=%d wrong-compatible-rejected=%d tucana=%d sm7150=%d dram-base=%d:%#llx dram-size=%d:%#llx\n",
           valid, truncated_rejected, wrong_compatible, tucana, sm7150,
           have_base, (unsigned long long)base, have_length, (unsigned long long)length);
    free(blob);
    return valid && truncated_rejected && wrong_compatible && tucana && sm7150 && have_base && have_length &&
           base == 0x100000000ULL && length == 0xfcb00000ULL ? 0 : 1;
}
