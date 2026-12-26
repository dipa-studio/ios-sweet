#!/usr/bin/env python3
"""Validate a SWEETXNU v1 payload for the Tucana headless loader."""
import argparse
import struct
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import adt

HEADER_SIZE = 0x2A8
SEG_SIZE = 32
PAGE_16K = 0x4000
TUCANA_DRAM_BASE = 0x100000000
TUCANA_DRAM_SIZE = 0xFCB00000
MAX_PAYLOAD = 512 * 1024 * 1024
MAX_ADT = 2 * 1024 * 1024


def prop(node, name):
    value = node.prop(name)
    if value is None:
        raise ValueError(f"ADT node {node.name!r} lacks property {name!r}")
    return value


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("payload")
    args = ap.parse_args()
    blob = Path(args.payload).read_bytes()
    if len(blob) > MAX_PAYLOAD or len(blob) < HEADER_SIZE:
        raise SystemExit("payload size outside allowed range")

    magic, version, nsegs = struct.unpack_from("<8sII", blob, 0)
    if magic != b"SWEETXNU" or version != 1 or not 1 <= nsegs <= 64:
        raise SystemExit("unsupported payload magic/version/segment count")
    virt_base, entry, adt_off, adt_tree_size, kernel_end, phys_base, mem_size = struct.unpack_from("<7Q", blob, 0x10)

    table_end = HEADER_SIZE + nsegs * SEG_SIZE
    if table_end > adt_off or adt_off & 7 or not adt_tree_size or adt_tree_size > MAX_ADT:
        raise SystemExit("invalid payload segment table or ADT range")
    if adt_off + adt_tree_size + 7 > len(blob):
        raise SystemExit("payload ADT extends beyond payload")

    if phys_base != TUCANA_DRAM_BASE or mem_size != TUCANA_DRAM_SIZE:
        raise SystemExit("payload RAM map does not match the validated Tucana upper bank")
    ram_end = phys_base + mem_size
    if kernel_end < virt_base or kernel_end & (PAGE_16K - 1):
        raise SystemExit("kernel_end is not a valid 16K-aligned VA")
    kernel_end_off = kernel_end - virt_base
    if kernel_end_off > mem_size:
        raise SystemExit("kernel_end lies outside Tucana RAM")

    root, end = adt.parse(blob[adt_off:adt_off + adt_tree_size])
    if end != adt_tree_size or root.name != "device-tree":
        raise SystemExit("payload ADT is malformed")
    compatible = prop(root, "compatible").split(b"\0")
    if b"qcom,tucana" not in compatible or b"qcom,sm7150" not in compatible:
        raise SystemExit("ADT root is not qcom,tucana / qcom,sm7150")
    chosen = next((c for c in root.children if c.name == "chosen"), None)
    if chosen is None:
        raise SystemExit("ADT has no /chosen node")
    adt_base = int.from_bytes(prop(chosen, "dram-base"), "little")
    adt_dram_size = int.from_bytes(prop(chosen, "dram-size"), "little")
    if (adt_base, adt_dram_size) != (phys_base, mem_size):
        raise SystemExit("payload RAM map differs from ADT /chosen")

    ranges = []
    entry_found = False
    max_end = 0
    for i in range(nsegs):
        vmaddr, vmsize, file_off, file_size = struct.unpack_from(
            "<4Q", blob, HEADER_SIZE + i * SEG_SIZE
        )
        if not vmsize or vmaddr < virt_base or file_size > vmsize:
            raise SystemExit(f"segment {i} has invalid VA/size")
        offset = vmaddr - virt_base
        end_off = offset + vmsize
        file_end = file_off + file_size
        if end_off < offset or end_off > kernel_end_off:
            raise SystemExit(f"segment {i} lies outside the kernel image range")
        if file_end < file_off or file_off < table_end or file_end + 7 > adt_off:
            raise SystemExit(f"segment {i} file range is invalid")
        dst = phys_base + offset
        dst_end = dst + vmsize
        if dst < phys_base or dst_end > ram_end:
            raise SystemExit(f"segment {i} destination is outside Tucana RAM")
        if entry >= vmaddr and entry - vmaddr < file_size:
            entry_found = True
        ranges.append((offset, end_off, i))
        max_end = max(max_end, end_off)

    ranges.sort()
    for left, right in zip(ranges, ranges[1:]):
        if left[1] > right[0]:
            raise SystemExit(f"segments {left[2]} and {right[2]} overlap")
    if not entry_found:
        raise SystemExit("entry point is not inside a file-backed segment")
    if max_end > kernel_end_off:
        raise SystemExit("kernel_end is below the last segment")

    adt_pa = phys_base + kernel_end_off
    adt_end_pa = adt_pa + adt_tree_size
    ba_pa = (adt_end_pa + PAGE_16K - 1) & ~(PAGE_16K - 1)
    top = ba_pa + PAGE_16K
    if adt_end_pa > ram_end or top > ram_end:
        raise SystemExit("ADT/boot_args placement exceeds Tucana RAM")

    cmdline = blob[0x48:0x48 + 608].split(b"\0", 1)[0].decode("ascii", "replace")
    if "Video=0" not in cmdline or "cpus=1" not in cmdline:
        raise SystemExit("first-boot command line must disable video and SMP")

    print(f"OK: {nsegs} Mach-O segments; entry {entry:#x} is file-backed")
    print(f"OK: ADT is Apple format, qcom,tucana / qcom,sm7150")
    print(f"OK: RAM {phys_base:#x}+{mem_size:#x}; ADT/boot_args end {top:#x}")
    print(f"OK: headless command line: {cmdline}")


if __name__ == "__main__":
    main()
