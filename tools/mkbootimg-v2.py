#!/usr/bin/env python3
"""Pack a minimal Android boot image v2 for the Tucana first-entry probe.

Offsets mirror the Qualcomm ABL boot-image layout used by the inherited
SM7150 workflow. This tool never flashes a partition.
"""
import argparse
import hashlib
import struct
from pathlib import Path

PAGE = 4096
KERNEL_ADDR = 0x8000
RAMDISK_ADDR = 0x01000000
TAGS_ADDR = 0x100
DTB_ADDR = 0x01F00000


def align(value):
    return (value + PAGE - 1) & ~(PAGE - 1)


def pack(kernel_path, ramdisk_path, dtb_path, output_path, cmdline):
    kernel = Path(kernel_path).read_bytes()
    ramdisk = Path(ramdisk_path).read_bytes()
    dtb = Path(dtb_path).read_bytes()
    if not kernel or not ramdisk or dtb[:4] != bytes.fromhex("d00dfeed"):
        raise ValueError("kernel/ramdisk must be non-empty and DTB must be valid FDT")

    header = bytearray(PAGE)
    struct.pack_into("<8s10I", header, 0, b"ANDROID!", len(kernel), KERNEL_ADDR,
                     len(ramdisk), RAMDISK_ADDR, 0, 0, TAGS_ADDR, PAGE, 2, 0)
    header[48:64] = b"TUCANA-PROBE\0\0\0\0"
    encoded = cmdline.encode("ascii")
    if len(encoded) > 1535:
        raise ValueError("boot command line is too long")
    header[64:64 + min(len(encoded), 511)] = encoded[:511]
    if len(encoded) > 511:
        header[608:608 + len(encoded) - 511] = encoded[511:]

    # Header v1 extension (empty recovery DTBO), followed by v2 DTB fields.
    struct.pack_into("<IQI", header, 1632, 0, 0, 1660)
    struct.pack_into("<IQ", header, 1648, len(dtb), DTB_ADDR)

    # The legacy boot-image ID is informational on this ABL path. Populate it
    # deterministically rather than leaving an uninitialized header region.
    digest = hashlib.sha1(kernel + ramdisk + dtb).digest()
    header[576:596] = digest

    image = bytearray(header)
    for part in (kernel, ramdisk, dtb):
        image.extend(part)
        image.extend(b"\0" * (align(len(image)) - len(image)))
    Path(output_path).write_bytes(image)
    return {
        "kernel_size": len(kernel),
        "ramdisk_size": len(ramdisk),
        "dtb_size": len(dtb),
        "boot_image_size": len(image),
        "header_version": 2,
        "page_size": PAGE,
        "kernel_addr": hex(KERNEL_ADDR),
        "ramdisk_addr": hex(RAMDISK_ADDR),
        "dtb_addr": hex(DTB_ADDR),
        "sha1": digest.hex(),
    }


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--kernel", required=True)
    ap.add_argument("--ramdisk", required=True)
    ap.add_argument("--dtb", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--cmdline", default="console=null tucana_probe=1")
    args = ap.parse_args()
    for key, value in pack(args.kernel, args.ramdisk, args.dtb, args.out, args.cmdline).items():
        print(f"{key}: {value}")


if __name__ == "__main__":
    main()
