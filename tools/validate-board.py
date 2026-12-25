#!/usr/bin/env python3
"""Validate a provisional ios-tucana board profile without inventing hardware data.

This is deliberately a fail-closed reconnaissance check, not an ADT generator.
Runtime-FDT facts may be populated; unverified display and handoff values stay null.
"""
import json
import sys
from pathlib import Path

REQUIRED_NULL_PLATFORM_FIELDS = (
    "splash_framebuffer_base",
)
REQUIRED_LIVE_PLATFORM_FIELDS = (
    "dram_map", "reserved_memory", "gicd_base", "gicr_base",
    "timer_frequency_hz", "virtual_timer_intid", "ufs_register_base",
    "usb_controller_base", "usb2_phy_base", "geni_uart_base",
)
REQUIRED_FALSE_SAFETY_FLAGS = (
    "partition_writes_performed",
    "partition_dumps_performed",
)
EXPECTED_BOARD = "tucana"


def fail(message):
    print(f"ERROR: {message}", file=sys.stderr)
    return False


def validate(path):
    try:
        profile = json.loads(Path(path).read_text())
    except (OSError, json.JSONDecodeError) as exc:
        return fail(f"cannot read profile: {exc}")

    errors = []
    if profile.get("schema_version") != 1:
        errors.append("schema_version must be 1")
    if profile.get("board") != EXPECTED_BOARD:
        errors.append(f"board must be {EXPECTED_BOARD!r}")

    device = profile.get("device", {})
    if device.get("codename") != EXPECTED_BOARD:
        errors.append("device.codename must be tucana")
    if device.get("cpu_logical_count") != 8:
        errors.append("observed CPU count must remain 8")

    display = profile.get("display", {})
    candidate = display.get("panel_resolution_candidate")
    if not (isinstance(candidate, list) and len(candidate) == 2
            and all(isinstance(v, int) and v > 0 for v in candidate)):
        errors.append("display.panel_resolution_candidate must be [width, height]")
    if display.get("framebuffer_physical_address") is not None:
        errors.append("framebuffer physical address is not verified; keep it null")
    if display.get("framebuffer_stride_bytes") is not None:
        errors.append("framebuffer stride is not verified; keep it null")
    if display.get("dsi_panel_compatible") is not None:
        errors.append("active DSI panel compatible is not verified; keep it null")

    touch = profile.get("touch", {})
    coords = touch.get("linux_abs_mt_max_observed")
    if not (isinstance(coords, list) and len(coords) == 2
            and all(isinstance(v, int) and v >= 0 for v in coords)):
        errors.append("touch.linux_abs_mt_max_observed must be [x_max, y_max]")
    if touch.get("physical_controller") is not None:
        errors.append("physical touch controller is unverified; keep it null")

    constants = profile.get("platform_constants", {})
    live = profile.get("live_fdt_observations", {})
    if "live /sys/firmware/fdt" not in constants.get("source", ""):
        errors.append("platform constants must cite the live Android FDT source")
    if not live.get("sanitized_fdt_sha256") or not live.get("caveat"):
        errors.append("live_fdt_observations must include a sanitized FDT hash and handoff caveat")
    for key in REQUIRED_LIVE_PLATFORM_FIELDS:
        if key not in constants or constants[key] is None:
            errors.append(f"platform_constants.{key} must come from the captured live FDT")
    if constants.get("gicd_base") != 0x17A00000 or constants.get("gicr_base") != 0x17A60000:
        errors.append("GIC windows do not match the captured Tucana FDT")
    if constants.get("timer_frequency_hz") != 19200000 or constants.get("virtual_timer_intid") != 19:
        errors.append("architected timer values do not match the captured Tucana FDT")
    if constants.get("ufs_register_base") != 0x01D84000:
        errors.append("UFSHCI base does not match the captured Tucana FDT")
    banks = live.get("memory_banks", [])
    points = constants.get("highmem_access_tested_points", [])
    if len(banks) < 2 or len(points) != 3:
        errors.append("three sampled highmem addresses and the upper FDT RAM bank are required")
    else:
        upper = banks[1]
        lo, hi = upper["base"], upper["base"] + upper["size"]
        if any(not isinstance(point, int) or point < lo or point >= hi for point in points):
            errors.append("highmem probe points must lie inside the live-FDT upper RAM bank")
    for key in REQUIRED_NULL_PLATFORM_FIELDS:
        if key not in constants:
            errors.append(f"platform_constants.{key} is missing")
        elif constants[key] is not None:
            errors.append(f"platform_constants.{key} is unverified; keep it null")

    safety = profile.get("safety", {})
    for key in REQUIRED_FALSE_SAFETY_FLAGS:
        if safety.get(key) is not False:
            errors.append(f"safety.{key} must remain false")
    boot_test = safety.get("fastboot_boot_test", {})
    if safety.get("fastboot_experiments_performed") is not True:
        errors.append("fastboot_experiments_performed must reflect the recorded temporary boot test")
    if (boot_test.get("temporary_ram_only") is not True
            or boot_test.get("partition_writes") is not False
            or boot_test.get("partition_reads") is not False):
        errors.append("fastboot test must be recorded as temporary RAM-only with no partition access")
    mem_test = safety.get("highmem_access_test", {})
    if (mem_test.get("result") != "pass" or mem_test.get("temporary_ram_only") is not True
            or mem_test.get("restored_original_words") is not True
            or mem_test.get("partition_reads") is not False
            or mem_test.get("partition_writes") is not False):
        errors.append("highmem access test must be recorded as temporary, restored and partition-free")
    if safety.get("android_preservation_required") is not True:
        errors.append("Android preservation must remain required")

    headless = profile.get("headless_loader", {})
    if not headless.get("status", "").startswith("built;"):
        errors.append("headless_loader status must record a built, untested candidate")
    if headless.get("mmio_access") != [] or headless.get("partition_access") is not False:
        errors.append("headless loader must remain free of MMIO and partition access")
    if headless.get("hardware_smoke_pending") is not True or headless.get("requires_real_xnu_kernel") is not True:
        errors.append("headless loader must not be misreported as a hardware-tested XNU boot")

    if errors:
        for error in errors:
            fail(error)
        return False

    print(f"OK: {path} is a valid provisional {EXPECTED_BOARD} reconnaissance profile")
    print("OK: GIC, timer, RAM, UFS and USB topology are grounded in the live Android FDT")
    print("OK: three highmem samples passed; framebuffer address/stride remain unknown")
    print("OK: no partition reads or writes were performed")
    print("NOTE: live Linux FDT does not prove ABL clock/PHY state or framebuffer handoff")
    return True


if __name__ == "__main__":
    raise SystemExit(0 if validate(sys.argv[1] if len(sys.argv) > 1
                                   else "boards/tucana.json") else 1)
