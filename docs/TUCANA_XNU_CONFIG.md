# Tucana XNU target configuration

## Build target

Patch `xnu/patches/0082-tucana-machine-config.patch` adds `MACHINE_CONFIG=TUCANA`. The manual XNU workflow now offers `TUCANA` and `SWEET`; push builds retain the legacy SWEET fallback. The TUCANA machine flags also define `ARM64_BOARD_CONFIG_SWEET` as a transitional compatibility switch so the existing SM7150 port code is available. TUCANA.h provides a distinct compile-time target. SweetPlatformExpert is selected by the qcom,tucana IOKit match; it does not override hw.target or hw.product. Those remain the intended iPhone userland identity (D22AP / iPhone10,3) supplied by the root ADT compatible and model properties, while qcom,tucana and qcom,sm7150 identify the hardware.

This is not a wholesale claim that Sweet peripherals match Tucana. The shared GIC handler assumes the Qualcomm non-secure Group 1 interrupt path used by the Sweet port; the live FDT confirms GICv3 and timer PPI 19, but the GIC security grouping still needs a runtime check. The machine config is a first build target, not a declaration that every compiled Sweet service is safe to attach.

## First Apple Device Tree

Generate a headless, single-core ADT:

```sh
python3 tools/mkadt-tucana.py /tmp/tucana-headless.adt --dump
```

It sets the iOS userland identity to D22AP / iPhone10,3 while adding `qcom,tucana` for the platform expert. It uses the live-FDT-confirmed GIC windows, 19.2 MHz timer and virtual-timer INTID 19. It intentionally omits:

- `sweet-fbcon` and the display-controller node;
- `sweet-ufs` (first root is expected to be a ramdisk);
- buttons, touch and PMIC nodes.

The ADT selects the upper RAM bank at `0x100000000` (minus the panic-log carve-out). Fixed reserved regions are in the low bank and dynamic shared pools have `alloc-ranges` below 4 GiB in the live FDT. A temporary RAM-only probe successfully saved, wrote, read back and restored words at `0x100100000`, `0x180100000` and `0x1fc900000`; the 10-second success path returned to Android and `sys.boot_completed=1`. This establishes access at three points, not a full memory scrub or proof that every page in the bank is safe.

The generator warns if `research/ipsw-x/d22ap.adt` is absent. Without that Apple source tree, `/product` is omitted; extract the D22AP DeviceTree from the matching IPSW before expecting full MobileGestalt behavior.

## Remaining work before an XNU boot

1. Extend highmem coverage if needed and verify GIC non-secure Group 1 behavior with bounded, reset-safe probes.
2. Add a headless Tucana shim build that does not link the inherited framebuffer or UFS takeover code. Pass `Video=0` to XNU.
3. Build the xnu-8796 kernel with the `TUCANA` workflow choice and inspect the generated kernel/ADT compatibility.
4. Package a minimal root ramdisk and the XNU payload. Keep UFS root disabled.
5. Establish USB diagnostics before attempting an XNU handoff. The Android live FDT confirms DWC3 topology, but not the ABL-to-kernel clock/PHY state.

The temporary `tucana-probe.img` test proves the ABL-to-AArch64 entry path only; it does not prove XNU boots.


## Patch application audit

The XNU 8796.141.3 source was freshly checked out and the same ordered patch-application policy used by the CI build was simulated. 84 patches applied; six expected compatibility patches were skipped because their paths are absent or their changes are already upstream. Crucially, 0082-tucana-machine-config.patch applied successfully after the Sweet platform and identity patches. The earlier draft of 0082 incorrectly targeted getTargetName / getProductName methods removed by patch 0059; those nonexistent hunks were removed. The remaining platform match changes only the IOKit match string to qcom,tucana.

The generated headless ADT was also tightened: /arm-io now advertises generic arm-io compatibility and contains only the verified GIC node. The inherited Sweet watchdog nub was removed because SweetPlatformExpert publishes non-GIC /arm-io children as IOKit nubs.

A GIC probe attempt is recorded in boards/tucana.json: it failed to re-enumerate for over 100 seconds and required physical power-button recovery. This is not evidence that the GIC is broken; it means the current probe/recovery path is inadequate.
