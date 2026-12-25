#!/usr/bin/env bash
# Build a no-MMIO Tucana boot probe and wrap it in Android boot image v2.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

OUT="${OUT:-shim/out/tucana-probe}"
PROBE_ASM="${PROBE_ASM:-shim/tucana_probe.S}"
PROBE_C="${PROBE_C:-shim/tucana_probe.c}"
PROBE_NAME="${PROBE_NAME:-tucana-probe}"
mkdir -p "$OUT/ramdisk-root"
rm -f "$OUT"/*.o "$OUT"/Image "$OUT"/*.elf "$OUT"/*.img "$OUT"/*.dtb "$OUT"/*.gz

CC="${CLANG:-clang}"
LD="${LLD:-ld.lld}"
OBJCOPY="${LLVM_OBJCOPY:-llvm-objcopy}"
NM="${LLVM_NM:-llvm-nm}"

CFLAGS=(
  --target=aarch64-none-elf
  -march=armv8.2-a
  -O2 -ffreestanding -nostdlib -fno-builtin
  -fno-pic -fno-stack-protector -mgeneral-regs-only
  -mstrict-align -Wall -Wextra -Werror
)

"$CC" "${CFLAGS[@]}" -c "$PROBE_ASM" -o "$OUT/tucana_probe_start.o"
"$CC" "${CFLAGS[@]}" -c "$PROBE_C" -o "$OUT/tucana_probe.o"
"$LD" -m aarch64elf -static --build-id=none -T shim/tucana_probe.ld \
  "$OUT/tucana_probe_start.o" "$OUT/tucana_probe.o" -o "$OUT/tucana_probe.elf"

"$OBJCOPY" -O binary "$OUT/tucana_probe.elf" "$OUT/Image"
IMAGE_END_HEX="$("$NM" -n "$OUT/tucana_probe.elf" | awk '$3 == "_image_end" {print $1}')"
[[ -n "$IMAGE_END_HEX" ]] || { echo "missing _image_end symbol" >&2; exit 1; }
IMAGE_END=$((16#$IMAGE_END_HEX))
truncate -s "$IMAGE_END" "$OUT/Image"

# Use the active Android FDT captured from RAM, after removing identity-bearing
# values and stale Android initrd pointers. No partition is read or modified.
LIVE_FDT="research/tucana-live/live.dtb"
[[ -s "$LIVE_FDT" ]] || {
  echo "missing $LIVE_FDT; capture /sys/firmware/fdt read-only first" >&2
  exit 1
}
python3 tools/sanitize-tucana-fdt.py "$LIVE_FDT" "$OUT/tucana.dtb"

# A minimal valid newc ramdisk. The probe never executes it; ABL expects a
# non-empty ramdisk on some builds and supplies its address in /chosen.
(
  cd "$OUT/ramdisk-root"
  find . -print0 | cpio --null -o -H newc --quiet
) | gzip -9n > "$OUT/ramdisk.cpio.gz"

python3 tools/mkbootimg-v2.py \
  --kernel "$OUT/Image" \
  --ramdisk "$OUT/ramdisk.cpio.gz" \
  --dtb "$OUT/tucana.dtb" \
  --out "$OUT/$PROBE_NAME.img" \
  --cmdline "console=null tucana_probe=1"

# Structural round-trip: the Android v2 header must reproduce all three blobs.
python3 tools/unpack_bootv2.py "$OUT/$PROBE_NAME.img" "$OUT/unpacked" > "$OUT/header.txt"
cmp "$OUT/Image" "$OUT/unpacked/kernel"
cmp "$OUT/ramdisk.cpio.gz" "$OUT/unpacked/ramdisk"
cmp "$OUT/tucana.dtb" "$OUT/unpacked/dtb"
python3 tools/inspect-tucana-fdt.py "$OUT/unpacked/dtb" --json "$OUT/fdt-summary.json" >/dev/null

# ARM64 Image header checks. The target probe is deliberately not the Sweet shim.
python3 - "$OUT/Image" "$OUT/$PROBE_NAME.img" <<'PY'
import struct, sys
image = open(sys.argv[1], "rb").read()
boot = open(sys.argv[2], "rb").read()
assert image[56:60] == b"ARMd", image[56:60]
assert struct.unpack_from("<Q", image, 16)[0] == len(image)
assert boot[:8] == b"ANDROID!"
assert struct.unpack_from("<I", boot, 40)[0] == 2
assert b"androidboot.serialno" not in boot
assert b"vbmeta.digest" not in boot
print(f"ARM64 Image: {len(image)} bytes; Android boot v2: {len(boot)} bytes")
PY

echo "Built $OUT/$PROBE_NAME.img"
echo "Probe actions: $PROBE_NAME (temporary RAM-only hardware test)."
echo "No display, UFS, GIC, DWC3, PHY, GPIO, partition or flash operations."
sha256sum "$OUT/Image" "$OUT/tucana.dtb" "$OUT/$PROBE_NAME.img"
