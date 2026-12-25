#!/usr/bin/env python3
"""Validate that the TUCANA XNU build target includes all SWEET-derived inputs."""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
patch = (ROOT / "xnu/patches/0082-tucana-machine-config.patch").read_text()
workflow = (ROOT / ".github/workflows/xnu.yml").read_text()
checks = {
    "TUCANA is a supported ARM64 machine config": "SUPPORTED_ARM64_MACHINE_CONFIGS = BCM2837 T6000 T8101 T8103 VMAPPLE SWEET TUCANA" in patch,
    "TUCANA stays plain arm64": "ifneq ($(CURRENT_MACHINE_CONFIG),TUCANA)" in patch,
    "TUCANA board header is installed": "pexpert/pexpert/arm64/TUCANA.h" in patch,
    "TUCANA platform match is distinct": "qcom,tucana" in patch,
    "TUCANA gets its own machine master config": "config/MASTER.arm64.tucana" in patch,
    "machine config retains open-source arm64 pmap/asm": "nos_arm_asm nos_arm_pmap" in patch,
    "machine config includes the HFS feature group": "sweet_hfs" in patch,
    "libpthread staging runs for TUCANA": "== TUCANA ]] || exit 0" in (ROOT / "xnu/patches/0019-stage-libpthread.sh").read_text(),
    "BearSSL staging runs for TUCANA": "== TUCANA ]] || exit 0" in (ROOT / "xnu/patches/0020-stage-bearssl.sh").read_text(),
    "HFS staging runs for TUCANA": "== TUCANA ]] || exit 0" in (ROOT / "xnu/patches/0026-stage-hfs.sh").read_text(),
    "libpthread include paths cover TUCANA": "filter $(CURRENT_MACHINE_CONFIG),SWEET TUCANA" in (ROOT / "xnu/patches/0019-sweet-builtin-pthread.patch").read_text(),
    "BearSSL include paths cover TUCANA": "filter $(CURRENT_MACHINE_CONFIG),SWEET TUCANA" in (ROOT / "xnu/patches/0020-sweet-portable-aes-cbc.patch").read_text(),
    "workflow offers TUCANA by default": "default: TUCANA" in workflow,
}
failed = [name for name, ok in checks.items() if not ok]
for name, ok in checks.items():
    print(("PASS" if ok else "FAIL") + ": " + name)
if failed:
    raise SystemExit(f"{len(failed)} TUCANA XNU build checks failed")
print(f"All {len(checks)} TUCANA XNU build checks passed")
