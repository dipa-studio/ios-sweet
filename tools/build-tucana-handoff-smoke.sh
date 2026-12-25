#!/usr/bin/env bash
# Build a fake XNU-shaped Mach-O that validates the Tucana boot_args handoff.
# This is a loader smoke test, never a substitute for an XNU kernel build.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"
OUT="shim/out/tucana-handoff-smoke"
mkdir -p "$OUT"

CC="${CLANG:-clang}"
OBJCOPY="${LLVM_OBJCOPY:-llvm-objcopy}"
LD="${LLD:-ld.lld}"
READELF="${LLVM_READELF:-llvm-readelf}"

python3 tools/mkadt-tucana.py "$OUT/tucana-headless.adt" >/dev/null
HOST_CC="${HOST_CC:-cc}"
"$HOST_CC" -std=c11 -O2 -Wall -Wextra -Werror \
  shim/adt.c shim/adt_host_test.c -o "$OUT/adt-host-test"
"$OUT/adt-host-test" "$OUT/tucana-headless.adt"
"$CC" --target=aarch64-none-elf -march=armv8.2-a \
  -c shim/tucana_handoff_smoke.S -o "$OUT/handoff-smoke.o"
"$LD" -m aarch64elf -static --build-id=none -T shim/tucana_handoff_smoke.ld \
  "$OUT/handoff-smoke.o" -o "$OUT/handoff-smoke.elf"
if "$READELF" -r "$OUT/handoff-smoke.elf" | grep -q 'R_AARCH64_'; then
  echo "unresolved relocation in handoff smoke stub" >&2
  exit 1
fi
"$OBJCOPY" -O binary "$OUT/handoff-smoke.elf" "$OUT/handoff-smoke.bin"
python3 tools/mk-tucana-smoke-macho.py \
  "$OUT/handoff-smoke.bin" "$OUT/handoff-smoke.macho"
python3 tools/mkpayload.py \
  "$OUT/handoff-smoke.macho" "$OUT/tucana-headless.adt" "$OUT/payload.bin" \
  --cmdline "console=null cpus=1 Video=0 keepsyms=1"
bash tools/build-tucana-headless-shim.sh "$OUT/payload.bin"

echo "Handoff smoke image: shim/out/tucana-headless/tucana-headless.img"
echo "Expected behavior: validate boot_args + qcom,tucana ADT, then PSCI reset."
echo "This is a synthetic Mach-O smoke payload, not XNU."
