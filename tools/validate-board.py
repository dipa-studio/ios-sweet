#!/usr/bin/env python3
"""Validate a provisional ios-tucana board profile without inventing hardware data.

This is deliberately a fail-closed reconnaissance check, not an ADT generator.
Unknown boot-critical values must remain null until verified on the target.
"""
import json
import sys
from pathlib import Path

REQUIRED_NULL_PLATFORM_FIELDS = (
    "dram_map",
    "reserved_memory",
    "gicd_base",
    "gicr_base",
    "timer_frequency_hz",
    "virtual_timer_intid",
    "ufs_register_base",
    "splash_framebuffer_base",
)
REQUIRED_SAFETY_FLAGS = (
    "partition_writes_performed",
    "partition_dumps_performed",
    "fastboot_experiments_performed",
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
    for key in REQUIRED_NULL_PLATFORM_FIELDS:
        if key not in constants:
            errors.append(f"platform_constants.{key} is missing")
        elif constants[key] is not None:
            errors.append(f"platform_constants.{key} is unverified; keep it null")

    safety = profile.get("safety", {})
    for key in REQUIRED_SAFETY_FLAGS:
        if safety.get(key) is not False:
            errors.append(f"safety.{key} must remain false until an explicitly recorded action")
    if safety.get("android_preservation_required") is not True:
        errors.append("Android preservation must remain required")

    if errors:
        for error in errors:
            fail(error)
        return False

    print(f"OK: {path} is a valid provisional {EXPECTED_BOARD} reconnaissance profile")
    print("OK: all boot-critical unknowns remain null; no destructive actions are recorded")
    print("NOTE: this profile is NOT sufficient to generate an ADT or boot image")
    return True


if __name__ == "__main__":
    raise SystemExit(0 if validate(sys.argv[1] if len(sys.argv) > 1
                                   else "boards/tucana.json") else 1)
