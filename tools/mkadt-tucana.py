#!/usr/bin/env python3
"""Generate the first headless Apple Device Tree for Tucana.

The tree reuses only the live-FDT-verified SM7150/Kryo-470/GICv3/timer
primitives. It intentionally omits framebuffer, UFS, buttons, touch and
display nodes. The high DDR bank is selected because fixed carve-outs are
in the low bank and dynamic reserved pools are constrained below 4 GiB;
three highmem samples passed save/write/readback/restore; this is not an exhaustive memory or TZ/XPU test.
"""
import argparse
import importlib.util
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
TOOLS = ROOT / "tools"
sys.path.insert(0, str(TOOLS))
import adt  # noqa: E402

spec = importlib.util.spec_from_file_location("mkadt_sweet", TOOLS / "mkadt.py")
mkadt = importlib.util.module_from_spec(spec)
spec.loader.exec_module(mkadt)


def find_child(node, name):
    for child in node.children:
        if child.name == name:
            return child
    raise ValueError(f"missing ADT node {name}")


def set_prop(node, key, value):
    for i, (name, flags, old) in enumerate(node.props):
        if name == key:
            node.props[i] = (name, flags, value)
            return
    node.props.append((key, 0, value))


def remove_children(node, names):
    node.children = [child for child in node.children if child.name not in names]


def build():
    # highmem=True is the conservative candidate: dynamic shared pools are
    # alloc-ranged below 4 GiB in the live FDT, while the upper bank starts at 4 GiB.
    root = mkadt.build(highmem=True)
    root_props = [(k, flags, value) for k, flags, value in root.props if k != "compatible"]
    root_props.append(("compatible", 0, mkadt.cstr("D22AP") + mkadt.cstr("iPhone10,3") + mkadt.cstr("qcom,tucana") + mkadt.cstr("qcom,sm7150") + mkadt.cstr("AppleARM")))
    root.props = root_props

    chosen = find_child(root, "chosen")
    set_prop(chosen, "firmware-version", mkadt.cstr("tucana-shim"))
    set_prop(chosen, "system-firmware-version", mkadt.cstr("tucana-shim"))
    set_prop(chosen, "unique-chip-id", (0x545543414e410001).to_bytes(8, "little"))

    # The first XNU boot is single-core and headless. No unverified device nub
    # should be published merely because the Sweet-derived source has a driver.
    cpus = find_child(root, "cpus")
    cpus.children = cpus.children[:1]

    arm_io = find_child(root, "arm-io")
    # The Sweet template's watchdog nub is not a verified Tucana device.
    # Keep only the GIC node; SweetPlatformExpert will publish every other
    # arm-io child as a nub, so leaving the template WDT here is unsafe.
    arm_io.children = [child for child in arm_io.children if child.name == "gic"]
    set_prop(arm_io, "device_type", mkadt.cstr("arm-io"))
    set_prop(arm_io, "compatible", mkadt.cstr("arm-io"))

    remove_children(root, ("sweet-fbcon", "sweet-ufs", "buttons"))
    return root


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("output", help="output Apple Device Tree")
    ap.add_argument("--dump", action="store_true")
    args = ap.parse_args()
    tree = build()
    blob = adt.serialize(tree)
    Path(args.output).write_bytes(blob)
    parsed, end = adt.parse(blob)
    if end != len(blob):
        raise SystemExit("ADT parser did not consume the generated tree")
    root_props = {k: v for k, flags, v in parsed.props}
    compatible = root_props.get("compatible", b"")
    if b"qcom,tucana\0" not in compatible:
        raise SystemExit("root ADT is missing qcom,tucana identity")
    if any(c.name in ("sweet-fbcon", "sweet-ufs", "buttons") for c in parsed.children):
        raise SystemExit("headless Tucana ADT unexpectedly contains an unverified device")
    cpu_node = next(c for c in parsed.children if c.name == "cpus")
    if len(cpu_node.children) != 1:
        raise SystemExit("first-boot ADT must expose exactly one CPU")
    io_node = next(c for c in parsed.children if c.name == "arm-io")
    if [c.name for c in io_node.children] != ["gic"]:
        raise SystemExit("headless Tucana ADT must publish only the verified GIC node")
    io_props = {k: v for k, flags, v in io_node.props}
    if b"sweet-io\0" in io_props.get("compatible", b""):
        raise SystemExit("headless Tucana ADT must not advertise Sweet arm-io compatibility")
    chosen = next(c for c in parsed.children if c.name == "chosen")
    props = {k: v for k, flags, v in chosen.props}
    base = int.from_bytes(props["dram-base"], "little")
    size = int.from_bytes(props["dram-size"], "little")
    print(f"{args.output}: {len(blob)} bytes")
    print(f"RAM: {base:#x} + {size:#x} (high bank; 3 sampled addresses passed; headless)")
    print("CPU nodes: 1; GICD/GICR: live-FDT verified; vtimer INTID: 19")
    print("Omitted: framebuffer, UFS root, touch, buttons and display nodes")
    if args.dump:
        adt.dump(parsed)


if __name__ == "__main__":
    main()
