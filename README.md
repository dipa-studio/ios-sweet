# ios-tucana

**An experimental XNU port targeting the Xiaomi Mi Note 10 / Mi CC9 Pro (`tucana`, Qualcomm SM7150).**

This repository is a hardware-specific porting effort based on the open-source XNU kernel and the earlier `ios-sweet` project. The goal is to bring up an XNU kernel on Tucana first; an iOS userland is a later, separate milestone.

> **Current status (2026-12-25): early bring-up, not bootable yet.** A small AArch64 probe image was accepted by Xiaomi's bootloader through temporary `fastboot boot` and returned control to Android. A separate headless loader and synthetic Mach-O handoff smoke test pass host-side checks, but the headless image has not yet been tested on the phone. **No XNU kernel has completed a build, been booted, or run on Tucana.** No partitions have been flashed or modified as part of this port.

## Target device

- Xiaomi Mi Note 10 / Mi CC9 Pro, codename `tucana` (tested handset reports Mi Note 10).
- Qualcomm SM7150 / SDM730G family, Kryo 470 CPU, Adreno 618.
- Android 11 / MIUI 13 was the running environment during the latest read-only reconnaissance.
- Bootloader is unlocked. The handset's AMOLED display is damaged; current work therefore prioritizes a conservative headless kernel handoff.

Do not assume that the Redmi Note 10 Pro (`sweet`) is the same board. Shared SoC-family code is only a reuse candidate; board peripherals and initialization must be independently verified.

## Status at a glance

| Area | Status |
| --- | --- |
| Device identification and live FDT | Captured and parsed; sanitized summary in `boards/tucana-live-fdt.json` |
| ABL → AArch64 entry | Demonstrated with a minimal temporary probe image |
| Sampled upper-RAM access | Three save/write/read/restore tests passed; not an exhaustive memory test |
| Tucana XNU machine target | Added to the patch series; configuration and staging validators pass |
| Patch application | Clean-source preflight completed with documented compatibility skips |
| Headless ADT and loader | Implemented; host-side parser and synthetic handoff tests pass |
| macOS XNU CI build | Pending; latest run is queued |
| XNU boot on the phone | **Not yet achieved** |
| Display, touch, USB, storage drivers | Not enabled for the initial headless target |

The current GitHub Actions run is [run 51833059315](https://github.com/CodyCoding27/ios-tucana/actions/runs/51833059315). It is queued, so no compilation result is available yet.

## Verified hardware observations

The live Android FDT confirms, among other items:

- Board identity: `TUCANA`, compatible with `qcom,sdmmagpie-qrd` / `qcom,sdmmagpie`.
- RAM banks at `0x80000000` and `0x100000000`; the upper bank is `0xfcc00000` bytes.
- GICv3 distributor at `0x17a00000`, redistributor window at `0x17a60000`.
- Architected timer frequency 19.2 MHz; virtual timer PPI candidate/tuple is INTID 19.
- PSCI 1.0 using the SMC conduit.
- UFSHCI at `0x01d84000`; DWC3 wrapper/core at `0x0a600000`; QUSB2 PHY at `0x088e2000`.
- Splash reservation at `0x9c000000` with size `0x01700000`; pixel format, stride and actual framebuffer ownership are still unknown.

These are observations from the Android runtime FDT, not proof that ABL leaves every controller initialized and ready for XNU. See [the port status and hardware audit](docs/TUCANA_PORT.md) and [the XNU target configuration](docs/TUCANA_XNU_CONFIG.md) for qualifications and unresolved details.

## Important safety constraints

- **Do not flash partitions.** Current bring-up uses temporary `fastboot boot` only. Preserve the existing Android installation.
- Do not use the inherited Sweet instructions to write `userdata`, boot, recovery, DTBO, or other partitions.
- Do not enable UFS, display, touch, GPIO, DWC3 or PHY access in the initial headless kernel without verifying the relevant handoff and hardware state.
- A prior experimental GIC interrupt probe left the phone unresponsive over USB and required a physical power-button recovery. **Do not repeat GIC interrupt experiments** until a reliable external recovery or serial-debug path exists.
- The headless loader deliberately avoids framebuffer, UFS, GIC, DWC3, PHY and GPIO MMIO. Keep that conservative boundary until a real kernel handoff and diagnostics are established.

## Build the XNU target

The complete XNU build requires Apple's macOS/Xcode toolchain and runs in GitHub Actions. The workflow fetches the pinned `blacktop/darwin-xnu-build` helper, applies the ordered patches under `xnu/patches/`, stages the required open-source dependencies, and builds the selected machine target.

This repository's development branch is `tucana-port`. To start a build from a fork:

```sh
gh workflow run xnu.yml \
  --repo YOUR_ACCOUNT/ios-tucana \
  -f macos_version=13.5 \
  -f kernel_config=DEVELOPMENT \
  -f machine_config=TUCANA

gh run list --repo YOUR_ACCOUNT/ios-tucana --workflow xnu.yml
gh run download RUN_ID --repo YOUR_ACCOUNT/ios-tucana -n xnu-kernel -D xnu/out
```

The workflow's push trigger also builds when XNU patches or the workflow itself change on `tucana-port`. A successful patch/preflight check is not a successful kernel build; inspect the Actions result and artifact contents before proceeding.

## Local preflight checks

Run these from the repository root:

```sh
python3 tools/validate-repo.py
python3 tools/validate-board.py
python3 tools/validate-tucana-xnu.py
git diff --check
```

The board validator checks the provisional hardware profile; it does not prove the device is bootable. The Tucana XNU validator checks target-specific configuration and dependency staging. The headless loader's host-side smoke test can be built with:

```sh
tools/build-tucana-handoff-smoke.sh
```

That test uses a synthetic Mach-O payload to validate the loader handoff contract. **It is not an XNU kernel and does not establish that XNU boots.** The Linux workstation does not have Xcode, `xcrun`, or the macOS Kernel Debug Kit needed for the full build.

## Repository map

| Path | Purpose |
| --- | --- |
| `boards/tucana.json` | Provisional, machine-readable board profile; unknown values remain unset |
| `boards/tucana-live-fdt.json` | Sanitized summary of the captured Android runtime FDT |
| `docs/TUCANA_PORT.md` | Hardware audit, bring-up history, evidence and blockers |
| `docs/TUCANA_CODE_AUDIT.md` | Audit of inherited Sweet assumptions and Tucana porting gates |
| `docs/TUCANA_XNU_CONFIG.md` | Tucana XNU machine target and headless ADT/loader design |
| `xnu/patches/` | Ordered XNU patch series and dependency staging scripts |
| `.github/workflows/xnu.yml` | macOS XNU build workflow |
| `shim/tucana_headless.*` | Conservative headless XNU payload loader |
| `tools/validate-tucana-xnu.py` | Tucana target configuration validator |
| `tools/inspect-tucana-fdt.py` | Live FDT inspection helper |
| `tools/mkadt-tucana.py` | Headless Tucana Apple Device Tree generator |
| `tools/build-tucana-handoff-smoke.sh` | Synthetic loader handoff smoke test |
| `NOTES.md` | Detailed engineering log and current handoff |

Device backups, raw live device trees, recovery images, Apple firmware, root images and generated build trees are intentionally kept out of Git. Do not commit device-unique calibration data or copyrighted firmware.

## Upstream and references

- [Original ios-sweet project](https://github.com/dipa-studio/ios-sweet) — source baseline, not a description of Tucana's current capabilities.
- [LineageOS Tucana device tree](https://github.com/LineageOS/android_device_xiaomi_tucana)
- [LineageOS SM6150 common device tree](https://github.com/LineageOS/android_device_xiaomi_sm6150-common)
- [LineageOS SM6150 kernel sources](https://github.com/LineageOS/android_kernel_xiaomi_sm6150)
- [blacktop/darwin-xnu-build](https://github.com/blacktop/darwin-xnu-build)

See [NOTES.md](NOTES.md) for the active engineering handoff. This README intentionally documents only the Tucana port; inherited Sweet bring-up instructions are not safe to follow on this device.
