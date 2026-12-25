#!/usr/bin/env bash
# Build a Tucana-specific headless loader. No display, UFS, GIC or USB MMIO.
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

OUT="shim/out/tucana-headless"
mkdir -p "$OUT"
rm -f "$OUT"/*.o "$OUT"/Image "$OUT"/*.elf "$OUT"/*.img "$OUT"/*.dtb "$OUT"/*.gz

CC="${CLANG:-clang}"
LD="${LLD:-ld.lld}"
OBJCOPY="${LLVM_OBJCOPY:-llvm-objcopy}"
NM="${LLVM_NM:-llvm-nm}"
READELF="${LLVM_READELF:-llvm-readelf}"

CFLAGS=(
  --target=aarch64-none-elf
  -march=armv8.2-a
  -O2 -ffreestanding -nostdlib -fno-builtin
  -fno-pic -fno-stack-protector -mgeneral-regs-only
  -mstrict-align -Wall -Wextra -Werror
)

"$CC" "${CFLAGS[@]}" -c shim/tucana_headless.S -o "$OUT/start.o"
"$CC" "${CFLAGS[@]}" -c shim/tucana_headless.c -o "$OUT/loader.o"
"$CC" "${CFLAGS[@]}" -c shim/fdt.c -o "$OUT/fdt.o"
"$CC" "${CFLAGS[@]}" -c shim/adt.c -o "$OUT/adt.o"

for obj in "$OUT/loader.o" "$OUT/fdt.o" "$OUT/adt.o"; do
  if "$READELF" -r "$obj" | grep -q 'R_AARCH64_ABS64'; then
    echo "absolute relocation found in $obj" >&2
    exit 1
  fi
done

"$LD" -m aarch64elf -static --build-id=none -T shim/tucana_headless.ld \
  "$OUT/start.o" "$OUT/loader.o" "$OUT/fdt.o" "$OUT/adt.o" -o "$OUT/tucana-headless.elf"
if "$READELF" -r "$OUT/tucana-headless.elf" | grep -q 'Relocation section'; then
  echo "unresolved relocation in final Tucana loader ELF" >&2
  exit 1
fi
"$OBJCOPY" -O binary "$OUT/tucana-headless.elf" "$OUT/Image"
IMAGE_END_HEX="$("$NM" -n "$OUT/tucana-headless.elf" | awk '$3 == "_image_end" {print $1}')"
[[ -n "$IMAGE_END_HEX" ]] || { echo "missing _image_end symbol" >&2; exit 1; }
IMAGE_END=$((16#$IMAGE_END_HEX))
truncate -s "$IMAGE_END" "$OUT/Image"

LIVE_FDT="research/tucana-live/live.dtb"
[[ -s "$LIVE_FDT" ]] || {
  echo "missing $LIVE_FDT; capture /sys/firmware/fdt read-only first" >&2
  exit 1
}
python3 tools/sanitize-tucana-fdt.py "$LIVE_FDT" "$OUT/tucana.dtb"

# Exercise the exact C FDT parser against the captured live Android tree.
HOST_CC="${HOST_CC:-cc}"
"$HOST_CC" -std=c11 -D_POSIX_C_SOURCE=200112L -O2 -Wall -Wextra -Werror \
  shim/fdt.c shim/fdt_host_test.c -o "$OUT/fdt-host-test"
"$OUT/fdt-host-test" "$LIVE_FDT"

if [[ -n "${1:-}" ]]; then
  PAYLOAD="$1"
  [[ -s "$PAYLOAD" ]] || { echo "payload not found: $PAYLOAD" >&2; exit 1; }
  python3 tools/validate-tucana-payload.py "$PAYLOAD"
  cp "$PAYLOAD" "$OUT/ramdisk.payload"
  python3 - "$OUT/ramdisk.payload" "$OUT/payload.adt" <<'PY'
import struct, sys
blob = open(sys.argv[1], "rb").read()
if blob[:8] != b"SWEETXNU":
    raise SystemExit("invalid XNU payload magic")
adt_off, adt_size = struct.unpack_from("<QQ", blob, 0x20)
if adt_off + adt_size > len(blob):
    raise SystemExit("payload ADT range is out of bounds")
open(sys.argv[2], "wb").write(blob[adt_off:adt_off + adt_size])
PY
  "$HOST_CC" -std=c11 -O2 -Wall -Wextra -Werror \
    shim/adt.c shim/adt_host_test.c -o "$OUT/adt-host-test"
  "$OUT/adt-host-test" "$OUT/payload.adt"
  MODE="XNU payload"
else
  # Deliberately invalid empty newc archive: the shim must detect the absence
  # of a TUCANA XNU payload and return to Android through PSCI after 5 seconds.
  mkdir -p "$OUT/empty-root"
  (cd "$OUT/empty-root" && find . -print0 | cpio --null -o -H newc --quiet) | gzip -9n > "$OUT/ramdisk.payload"
  MODE="no-payload safety smoke test"
fi

python3 tools/mkbootimg-v2.py \
  --kernel "$OUT/Image" \
  --ramdisk "$OUT/ramdisk.payload" \
  --dtb "$OUT/tucana.dtb" \
  --out "$OUT/tucana-headless.img" \
  --cmdline "console=null cpus=1 Video=0 keepsyms=1"

python3 tools/unpack_bootv2.py "$OUT/tucana-headless.img" "$OUT/unpacked" > "$OUT/header.txt"
cmp "$OUT/Image" "$OUT/unpacked/kernel"
cmp "$OUT/ramdisk.payload" "$OUT/unpacked/ramdisk"
cmp "$OUT/tucana.dtb" "$OUT/unpacked/dtb"

python3 - "$OUT/Image" "$OUT/tucana-headless.img" <<'PY'
import struct, sys
image = open(sys.argv[1], "rb").read()
boot = open(sys.argv[2], "rb").read()
assert image[56:60] == b"ARMd"
assert struct.unpack_from("<Q", image, 16)[0] == len(image)
assert boot[:8] == b"ANDROID!"
assert struct.unpack_from("<I", boot, 40)[0] == 2
assert b"androidboot.serialno" not in boot
assert b"vbmeta.digest" not in boot
print(f"ARM64 loader: {len(image)} bytes; Android boot v2: {len(boot)} bytes")
PY

echo "Built $OUT/tucana-headless.img ($MODE)"
echo "Video boot_args are all-zero. No framebuffer, UFS, GIC, DWC3, PHY or GPIO access."
echo "XNU payloads are supplied as the boot ramdisk; no partitions are read or written."
sha256sum "$OUT/Image" "$OUT/tucana.dtb" "$OUT/tucana-headless.img"
