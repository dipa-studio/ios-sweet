#pragma once
#include <stddef.h>
#include <stdint.h>

/* Validate an Apple Device Tree blob and read a u64 property from /chosen. */
int adt_validate(const void *blob, size_t size);
int adt_root_compatible_has(const void *blob, size_t size, const char *compatible);
int adt_chosen_u64(const void *blob, size_t size, const char *property, uint64_t *out);
