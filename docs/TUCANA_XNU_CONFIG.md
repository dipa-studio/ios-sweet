# Tucana XNU target configuration

## Build target

Patch `xnu/patches/0082-tucana-machine-config.patch` adds `MACHINE_CONFIG=TUCANA`. The manual XNU workflow offers `TUCANA` and `SWEET`; push builds retain the legacy SWEET fallback. TUCANA machine flags also define `ARM64_BOARD_CONFIG_SWEET` as a transitional compatibility switch so the existing SM7150 CPU/GIC/timer code is available.

`TUCANA.h` provides a distinct compile-time target. `SweetPlatformExpert` is selected by the `qcom,tucana` IOKit match; it does not override `hw.target` or `hw.product`. Those remain the intended iPhone userland identity (`D22AP` / `iPhone10,3`) supplied by the root ADT's `compatible` and `model` properties, while `qcom,tucana` and `qcom,sm7150` identify the hardware.

This is not a wholesale claim that Sweet peripherals match Tucana. The live FDT confirms GICv3 and timer PPI 19, but non-secure Group 1 interrupt delivery is unresolved. A previous temporary GIC probe failed to re-enumerate over USB for more than 100 seconds and required physical power-button recovery. Do not repeat that probe until an external recovery or serial channel is available.

## First Apple Device Tree

Generate a headless, single-core ADT:

```sh
python3 tools/mkadt-tucana.py /tmp/tucana-headless.adt --dump
```

It sets the iOS userland identity to D22AP / iPhone10,3 while adding `qcom,tucana` and `qcom,sm7150` for hardware matching. It uses the live-FDT-confirmed GIC windows, 19.2 MHz timer and virtual-timer INTID 19. Under `/arm-io`, it publishes only the verified GIC node; the inherited Sweet watchdog nub is removed because `SweetPlatformExpert` publishes non-GIC `/arm-io` children as IOKit nubs.

It intentionally omits:

- `sweet-fbcon` and the display-controller node;
- `sweet-ufs` (first root is expected to be a ramdisk);
- buttons, touch and PMIC nodes.

The ADT selects the upper RAM bank at `0x100000000` with a kernel-managed size of `0xfcb00000`. Three temporary RAM-only tests at `0x100100000`, `0x180100000` and `0x1fc900000` saved, overwrote, read back and restored their original words, then returned to Android. This establishes sampled access, not a full memory scrub or proof that every page is safe.

The generator warns if `research/ipsw-x/d22ap.adt` is absent. Without that Apple source tree, `/product` is omitted; extract the D22AP DeviceTree from the matching IPSW before expecting full MobileGestalt behavior.

## Headless loader

`tools/build-tucana-headless-shim.sh` builds a separate loader, not the inherited Sweet shim. It has no framebuffer, UFS, GIC, DWC3, PHY or GPIO MMIO code. It parses ABL's Qualcomm FDT for the initrd location, parses Apple's ADT format separately, validates the ADT hardware identity and RAM map, checks every Mach-O segment against the one confirmed RAM bank, creates XNU boot arguments with the entire Video structure zeroed, and jumps with the MMU still off.

`tools/build-tucana-handoff-smoke.sh` builds a synthetic ARM64 Mach-O payload which checks the boot arguments and `qcom,tucana` ADT identity before returning to Android through PSCI. This is a loader handoff test, not XNU. The host-side FDT and ADT parser tests pass, as do boot-image pack/unpack comparisons.

## Remaining work before an XNU boot

1. Do not retry GIC interrupt tests until there is a reliable external recovery/serial path. The failed probe is documented in `boards/tucana.json` and the active handoff in `NOTES.md`.
2. Obtain a real `DEVELOPMENT_TUCANA` xnu-8796 kernel artifact from the macOS 14 workflow. The Linux workstation lacks Xcode, `xcrun` and the macOS KDK needed for the complete XNU build. The ordered patch preflight currently applies 80 patches and skips only the two documented context mismatches (0031 and 0041); `tools/validate-tucana-xnu.py` checks that target-specific staging and configuration remain enabled.
3. Package the kernel and a minimal root ramdisk with `tools/mkpayload.py`; keep UFS root disabled.
4. Establish USB diagnostics before relying on an XNU boot. The live FDT confirms DWC3 topology, not the ABL-to-kernel clock/PHY state.
5. Only after a real kernel is built and the headless handoff is verified should the port add touch, keys, display power, framebuffer, or storage.

The temporary `tucana-probe.img` test proves ABL-to-AArch64 entry and PSCI reset. The headless handoff smoke image proves the loader's synthetic boot-argument path. Neither is an XNU boot.
