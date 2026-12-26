#!/usr/bin/env python3
"""Wrap a tiny AArch64 reset stub in the Mach-O shape consumed by mkpayload.py.

This is a loader-handoff test payload, not an XNU kernel.
"""
import argparse
import struct
from pathlib import Path

VMADDR = 0xFFFFFFF007004000
VMSIZE = 0x4000
ENTRY_OFFSET = 0x1000
MACH_HEADER_64 = 32
LC_SEGMENT_64_SIZE = 72
LC_UNIXTHREAD_SIZE = 288


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("stub")
    ap.add_argument("output")
    args = ap.parse_args()
    stub = Path(args.stub).read_bytes()
    if len(stub) > VMSIZE - ENTRY_OFFSET:
        raise SystemExit("smoke stub is too large")

    header = struct.pack("<IiiIIIII", 0xFEEDFACF, 0x0100000C, 0, 2, 2,
                         LC_SEGMENT_64_SIZE + LC_UNIXTHREAD_SIZE, 0, 0)
    segment = struct.pack("<II16sQQQQiiII", 0x19, LC_SEGMENT_64_SIZE,
                          b"__TEXT", VMADDR, VMSIZE, 0, VMSIZE, 7, 5, 0, 0)
    regs = [0] * 34
    regs[32] = VMADDR + ENTRY_OFFSET
    thread = struct.pack("<IIII", 0x5, LC_UNIXTHREAD_SIZE, 6, 68)
    thread += struct.pack("<34Q", *regs)
    image = bytearray(VMSIZE)
    image[:len(header + segment + thread)] = header + segment + thread
    image[ENTRY_OFFSET:ENTRY_OFFSET + len(stub)] = stub
    Path(args.output).write_bytes(image)
    print(f"Mach-O arm64 MH_EXECUTE: {len(image)} bytes")
    print(f"__TEXT vmaddr={VMADDR:#x}, entry={VMADDR + ENTRY_OFFSET:#x}")


if __name__ == "__main__":
    main()
