#!/usr/bin/env bash
# Compile and link the inherited shim for AArch64 using LLVM tools.
# This is a source/link smoke test only: it does not make a Tucana boot image.
set -euo pipefail
cd "$(dirname "$0")/../shim"

CLANG="${CLANG:-clang}"
OBJCOPY="${LLVM_OBJCOPY:-llvm-objcopy}"
READELF="${LLVM_READELF:-llvm-readelf}"
NM="${LLVM_NM:-llvm-nm}"
OUT="${OUT:-out/clang-aarch64}"

mkdir -p "$OUT"
CFLAGS=(
  --target=aarch64-none-elf
  -O2 -ffreestanding -nostdlib -fno-pic
  -mgeneral-regs-only -mstrict-align -fno-stack-protector
  -Wall -Wextra -Werror
)

for source in start.S shim.c console.c mmu.c fdt.c loader.c ufs.c; do
  echo "[AARCH64] $source"
  "$CLANG" "${CFLAGS[@]}" -c "$source" -o "$OUT/${source%.*}.o"
done

"$CLANG" --target=aarch64-none-elf -nostdlib -fuse-ld=lld \
  -Wl,-T,shim.ld -Wl,--build-id=none -Wl,-N \
  "$OUT/start.o" "$OUT/shim.o" "$OUT/console.o" "$OUT/mmu.o" \
  "$OUT/fdt.o" "$OUT/loader.o" "$OUT/ufs.o" -o "$OUT/shim.elf"

"$OBJCOPY" -O binary "$OUT/shim.elf" "$OUT/Image"
"$READELF" -h "$OUT/shim.elf" | grep -q 'Machine:.*AArch64'
if "$NM" -u "$OUT/shim.elf" | grep -q .; then
  echo "error: unresolved symbols remain in linked shim" >&2
  exit 1
fi

echo "PASS: linked AArch64 shim: $OUT/shim.elf"
echo "PASS: flat image: $OUT/Image"
echo "NOTE: inherited Sweet hardware constants remain; this is not a Tucana boot image."
