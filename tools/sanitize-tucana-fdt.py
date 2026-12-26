#!/usr/bin/env python3
"""Create a local, identity-scrubbed copy of the live Tucana FDT.

This preserves hardware topology and reserved-memory data while removing
Android boot arguments, initrd pointers, RNG/KASLR seeds and AVB metadata.
The original FDT must remain local and ignored; never commit either blob.
"""
import argparse
import importlib.util
import struct
from pathlib import Path

HERE = Path(__file__).resolve().parent
spec = importlib.util.spec_from_file_location("tucana_fdt", HERE / "inspect-tucana-fdt.py")
fdt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(fdt)


def serialize(nodes, original):
    strings = bytearray()
    name_offsets = {}

    def nameoff(name):
        if name not in name_offsets:
            name_offsets[name] = len(strings)
            strings.extend(name.encode("ascii") + b"\0")
        return name_offsets[name]

    structure = bytearray()

    def word(value):
        structure.extend(struct.pack(">I", value))

    def emit(path):
        node = nodes[path]
        word(1)
        structure.extend(node["name"].encode("ascii") + b"\0")
        structure.extend(b"\0" * (-len(structure) & 3))
        for key, value in node["props"].items():
            word(3)
            word(len(value))
            word(nameoff(key))
            structure.extend(value)
            structure.extend(b"\0" * (-len(structure) & 3))
        for child in node["children"]:
            if child in nodes:
                emit(child)
        word(2)

    emit("/")
    word(9)
    _, total, struct_off_old, strings_off_old, reserve_off, version, last_comp, boot_cpu, _, _ = struct.unpack_from(">10I", original)
    reserve = original[reserve_off:struct_off_old]
    struct_off = (40 + len(reserve) + 7) & ~7
    reserve = reserve + b"\0" * (struct_off - 40 - len(reserve))
    strings_off = struct_off + len(structure)
    total_new = strings_off + len(strings)
    header = struct.pack(">10I", 0xD00DFEED, total_new, struct_off, strings_off,
                         40, version, last_comp, boot_cpu, len(strings), len(structure))
    return header + reserve + structure + strings


def scrub(source, destination):
    original = Path(source).read_bytes()
    nodes, _ = fdt.parse_fdt(original)

    # Android's live initrd pointers refer to the currently running OS, not
    # the new boot image. The bootloader supplies fresh values for its ramdisk.
    chosen = nodes.get("/chosen")
    if chosen:
        for key in list(chosen["props"]):
            lower = key.lower()
            if (key in ("bootargs", "linux,initrd-start", "linux,initrd-end",
                        "rng-seed", "kaslr-seed")
                    or "serialno" in lower or "vbmeta" in lower
                    or "digest" in lower or "unique-chip-id" in lower):
                del chosen["props"][key]
        chosen["props"]["bootargs"] = b"tucana_probe=1 console=null\0"

    # These are identity / verified-boot metadata, not hardware description.
    for path in ("/firmware/android/vbmeta",):
        if path in nodes:
            del nodes[path]
            parent = path.rsplit("/", 1)[0]
            if parent in nodes:
                nodes[parent]["children"] = [p for p in nodes[parent]["children"] if p != path]

    root = nodes["/"]["props"]
    for key in list(root):
        if "serial-number" in key.lower() or "serialno" in key.lower():
            del root[key]

    result = serialize(nodes, original)
    # Validate the generated tree with the same strict parser.
    Path(destination).write_bytes(result)
    fdt.parse_fdt(result)
    return len(original), len(result)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("source")
    ap.add_argument("destination")
    args = ap.parse_args()
    old, new = scrub(args.source, args.destination)
    print(f"sanitized live Tucana FDT: {old} -> {new} bytes")
    print("removed: Android bootargs/initrd pointers, RNG/KASLR seeds, AVB metadata and serial identifiers")


if __name__ == "__main__":
    main()
