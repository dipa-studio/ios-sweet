#!/usr/bin/env python3
"""Inspect a live Tucana flattened device tree without exposing device identity.

Usage: python3 tools/inspect-tucana-fdt.py live.dtb [--json OUT]
The parser extracts only board-level facts useful to early bring-up. It never
prints /chosen bootargs, serial numbers, unique IDs, RNG seeds or AVB digests.
"""
import argparse
import json
import struct
from pathlib import Path


def parse_fdt(blob):
    if len(blob) < 40:
        raise ValueError("FDT is shorter than its header")
    (magic, total, struct_off, strings_off, reserve_off, version, last_comp,
     boot_cpuid, strings_size, struct_size) = struct.unpack_from(">10I", blob)
    if magic != 0xD00DFEED or total > len(blob) or total < 40:
        raise ValueError("invalid FDT header")
    strings = blob[strings_off:strings_off + strings_size]
    end_struct = struct_off + struct_size
    pos = struct_off
    stack, nodes = [], {}
    while pos < end_struct:
        token, = struct.unpack_from(">I", blob, pos)
        pos += 4
        if token == 1:  # FDT_BEGIN_NODE
            end = blob.index(b"\0", pos, end_struct)
            name = blob[pos:end].decode("ascii", "replace")
            pos = (end + 4) & ~3
            path = "/" + "/".join([n for n in stack + [name] if n])
            node = {"name": name, "path": path, "props": {}, "children": []}
            if stack:
                nodes["/" + "/".join(n for n in stack if n)]["children"].append(path)
            stack.append(name)
            nodes[path] = node
        elif token == 2:  # FDT_END_NODE
            if not stack:
                raise ValueError("unbalanced FDT_END_NODE")
            stack.pop()
        elif token == 3:  # FDT_PROP
            length, nameoff = struct.unpack_from(">II", blob, pos)
            pos += 8
            if nameoff >= len(strings):
                raise ValueError("FDT property name offset out of range")
            end = strings.find(b"\0", nameoff)
            if end < 0:
                raise ValueError("unterminated FDT property name")
            key = strings[nameoff:end].decode("ascii", "replace")
            value = blob[pos:pos + length]
            if len(value) != length:
                raise ValueError("truncated FDT property")
            pos = (pos + length + 3) & ~3
            nodes["/" + "/".join(n for n in stack if n)]["props"][key] = value
        elif token == 4:  # FDT_NOP
            continue
        elif token == 9:  # FDT_END
            break
        else:
            raise ValueError(f"unknown FDT token 0x{token:x}")
    if stack or "/" not in nodes:
        raise ValueError("incomplete FDT structure")
    return nodes, {
        "total_size": total, "version": version,
        "last_compatible_version": last_comp, "boot_cpuid": boot_cpuid,
        "reserve_map_offset": reserve_off,
    }


def text(props, key, default=None):
    value = props.get(key)
    return value.rstrip(b"\0").replace(b"\0", b"|").decode("ascii", "replace") if value is not None else default


def u32s(value):
    if value is None:
        return []
    if len(value) % 4:
        raise ValueError("cell property length is not a multiple of 4")
    return list(struct.unpack(">%dI" % (len(value) // 4), value))


def u64_pairs(value):
    cells = u32s(value)
    if len(cells) % 4:
        return []
    return [
        {"base": (cells[i] << 32) | cells[i + 1],
         "size": (cells[i + 2] << 32) | cells[i + 3]}
        for i in range(0, len(cells), 4)
    ]


def reg_entries(value, address_cells=2, size_cells=2):
    cells = u32s(value)
    stride = address_cells + size_cells
    if not stride or len(cells) % stride:
        return []
    def number(part):
        out = 0
        for cell in part:
            out = (out << 32) | cell
        return out
    return [
        {"base": number(cells[i:i + address_cells]),
         "size": number(cells[i + address_cells:i + stride])}
        for i in range(0, len(cells), stride)
    ]


def reg_for(nodes, path, value):
    parent = path.rsplit("/", 1)[0] or "/"
    pp = nodes.get(parent, {}).get("props", {})
    ac = (u32s(pp.get("#address-cells")) or [2])[0]
    sc = (u32s(pp.get("#size-cells")) or [1])[0]
    return reg_entries(value, ac, sc)


def inspect(path):
    blob = Path(path).read_bytes()
    nodes, header = parse_fdt(blob)
    props = lambda p: nodes.get(p, {}).get("props", {})
    root = props("/")
    memory = props("/memory")
    banks = u64_pairs(memory.get("reg"))
    reserved = []
    for p, node in nodes.items():
        if p.startswith("/reserved-memory/") and node["props"].get("reg"):
            reserved.append({
                "node": p.rsplit("/", 1)[-1],
                "regions": u64_pairs(node["props"]["reg"]),
                "no_map": "no-map" in node["props"],
                "reusable": "reusable" in node["props"],
                "status": text(node["props"], "status", "okay"),
            })
    cpus = []
    for p, node in nodes.items():
        if p.startswith("/cpus/cpu@") and p.count("/") == 2:
            cpus.append({
                "node": p.rsplit("/", 1)[-1],
                "mpidr_cells": [hex(x) for x in u32s(node["props"].get("reg"))],
                "enable_method": text(node["props"], "enable-method"),
                "status": text(node["props"], "status", "okay"),
            })
    psci = next((n for n in nodes.values()
                 if "arm,psci" in text(n["props"], "compatible", "")), None)
    gic = next((n for n in nodes.values()
                if text(n["props"], "compatible", "").split("|")[0] == "arm,gic-v3"), None)
    timer = next((n for n in nodes.values()
                  if "arm,armv8-timer" in text(n["props"], "compatible", "")), None)
    ufs = next((n for n in nodes.values()
                if "qcom,ufshc" in text(n["props"], "compatible", "")), None)
    usb = next((n for n in nodes.values()
                if "qcom,dwc-usb3-msm" in text(n["props"], "compatible", "")), None)
    usb_core = next((n for n in nodes.values()
                     if "snps,dwc3" in text(n["props"], "compatible", "")), None)
    qusb = next((n for n in nodes.values()
                 if "qcom,qusb2phy-v2" in text(n["props"], "compatible", "")), None)
    uart = next((n for n in nodes.values()
                 if "qcom,msm-geni-serial-hs" in text(n["props"], "compatible", "")
                 and text(n["props"], "status", "ok") in ("ok", "okay")), None)
    splash = nodes.get("/reserved-memory/cont_splash_region@9c000000", {}).get("props", {})
    timer_cells = u32s(timer["props"].get("interrupts")) if timer else []
    timer_ppis = []
    if len(timer_cells) % 3 == 0:
        for i in range(0, len(timer_cells), 3):
            irq_type, irq_num, flags = timer_cells[i:i + 3]
            timer_ppis.append({
                "type": "PPI" if irq_type == 1 else "SPI" if irq_type == 0 else f"type-{irq_type}",
                "intid": irq_num + (16 if irq_type == 1 else 0),
                "flags": hex(flags),
            })
    result = {
        "source": "live /sys/firmware/fdt captured from running Android; identity-bearing properties omitted",
        "fdt": header,
        "board": {
            "model": text(root, "model"),
            "compatible": text(root, "compatible"),
        },
        "memory_banks": banks,
        "reserved_memory": reserved,
        "cpus": cpus,
        "psci": {"compatible": text(psci["props"], "compatible"),
                 "method": text(psci["props"], "method")} if psci else None,
        "gic": {
            "compatible": text(gic["props"], "compatible"),
            "register_windows": reg_for(nodes, gic["path"], gic["props"].get("reg")),
        } if gic else None,
        "generic_timer": {
            "clock_frequency_hz": (u32s(timer["props"].get("clock-frequency")) or [None])[0],
            "interrupts": timer_ppis,
            "virtual_timer_intid_candidate": timer_ppis[2]["intid"] if len(timer_ppis) > 2 else None,
        } if timer else None,
        "ufs": {
            "compatible": text(ufs["props"], "compatible"),
            "register_windows": reg_for(nodes, ufs["path"], ufs["props"].get("reg")),
            "status": text(ufs["props"], "status", "okay"),
        } if ufs else None,
        "usb": {
            "wrapper_compatible": text(usb["props"], "compatible"),
            "wrapper_register_windows": reg_for(nodes, usb["path"], usb["props"].get("reg")),
            "clock_names": text(usb["props"], "clock-names"),
            "core_compatible": text(usb_core["props"], "compatible") if usb_core else None,
            "core_register_windows": reg_for(nodes, usb_core["path"], usb_core["props"].get("reg")) if usb_core else [],
            "maximum_speed": text(usb_core["props"], "maximum-speed") if usb_core else None,
            "qusb2_phy_register_windows": reg_for(nodes, qusb["path"], qusb["props"].get("reg")) if qusb else [],
        } if usb else None,
        "uart_candidate": {
            "compatible": text(uart["props"], "compatible"),
            "register_windows": reg_for(nodes, uart["path"], uart["props"].get("reg")),
            "status": text(uart["props"], "status", "okay"),
        } if uart else None,
        "splash_reservation": {
            "regions": reg_for(nodes, "/reserved-memory/cont_splash_region@9c000000", splash.get("reg")),
            "format": None,
            "stride": None,
            "note": "Reservation only; no framebuffer writes are authorized by this observation.",
        } if splash else None,
    }
    return result


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("fdt")
    ap.add_argument("--json", metavar="OUT")
    args = ap.parse_args()
    result = inspect(args.fdt)
    rendered = json.dumps(result, indent=2)
    if args.json:
        Path(args.json).write_text(rendered + "\n")
    print(rendered)


if __name__ == "__main__":
    main()
