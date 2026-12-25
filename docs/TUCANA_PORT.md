# ios-tucana port status

**Target:** Xiaomi Mi Note 10 / Mi CC9 Pro family, codename `tucana`.
**Baseline:** `ios-sweet` (Redmi Note 10 Pro, codename `sweet`).
**Status:** hardware reconnaissance only; no Tucana boot image has been built or tested.

## Confirmed from public device trees

The LineageOS device configuration identifies Tucana as Qualcomm SDM730G / Snapdragon 730G (SM7150-AB), Kryo 470 (2x 2.2 GHz + 6x 1.8 GHz), Adreno 618, 6/8 GB LPDDR4x, UFS 2.1, and a 1080x2340 AMOLED panel. Device models include M1910F4G (Mi Note 10), M1910F4S (Mi Note 10 Pro), and M1910F4E (Mi CC9 Pro).

The LineageOS 4.14 kernel device tree is in:
- `research/tucana-reference/device`
- `research/tucana-reference/common`
- `research/tucana-reference/kernel` (sparse checkout of `arch/arm64/boot/dts/qcom` and selected driver trees)

The Tucana DTS overlay is `arch/arm64/boot/dts/qcom/tucana-sdmmagpie-overlay.dts`, with board details in `arch/arm64/boot/dts/qcom/xiaomi/tucana/tucana-sdmmagpie.dtsi`.

### Hardware facts worth carrying forward

- Same Qualcomm SM7150 platform family as Sweet; CPU cluster is Kryo 470 (2x Gold + 6x Silver). This makes the generic XNU/arm64, GICv3, PSCI, and much of the Qualcomm platform work a plausible reuse candidate, **not yet a verified drop-in**.
- Display is 1080x2340, not Sweet's 1080x2400. The Tucana DTS describes several panel variants; panel selection and splash framebuffer address/stride must come from the target phone's live FDT.
- Touch is not Sweet's GT9896. The Tucana DTS contains a Goodix GT9886 at I²C 0x5d (IRQ GPIO 9, reset GPIO 8, vtouch PM6150L L6, I/O rail via GPIO 72). It also contains an FTS touchscreen node for a panel variant. The actual controller must be identified from the device's live FDT / running Android properties before adapting the driver.
- The common SM6150 DTS uses the UFS controller at 0x1d84000. Treat that as a reference only until confirmed from Tucana's live FDT and boot logs.
- Public device-tree model list: M1910F4G, M1910F4S, M1910F4E. Confirm the exact model / panel variant before writing board-specific constants.

## Sweet-specific assumptions that must not leak into Tucana

- Sweet display canvas 1080x2400, framebuffer 0x9c000000, 4320-byte stride.
- Sweet's GT9896 touchscreen driver and touch power sequence.
- Sweet's PM6150L GPIO/PMIC button mapping.
- Sweet's RAM map, XPU carve-outs, GIC redistributor layout, MPIDRs, PSCI details, USB PHY state and bootloader framebuffer handoff.
- Sweet's board compatible string, synthetic ECID, CPU clock table and identity assumptions.
- Any fixed UFS address, register setup, or storage topology until independently verified.

## Current blockers / required evidence

1. The target phone is not connected to the workstation (ADB and fastboot both report no devices).
2. No Tucana boot image, DTB/DTBO, live FDT, partition map, or per-device backup exists in this checkout.
3. Exact model / RAM / firmware / panel revision is unknown.
4. The XNU workflow currently hardcodes `MACHINE_CONFIG=SWEET`; machine config and platform matching must be made target-aware before a Tucana kernel build.
5. The XNU patch series has many Sweet-named files and board-specific drivers. Preserve generic work; isolate or parameterize the hardware-specific pieces rather than blindly renaming every string.

## Safe next sequence

1. Connect the actual Tucana phone in Android with USB debugging enabled; collect read-only properties, live FDT, boot image and DTBO metadata, partition map and memory map.
2. Back up critical calibration / identity partitions (persist, modemst1/2, fsg, fsc, plus boot-related partitions) and verify hashes. Keep all dumps outside git.
3. Compare live FDT and bootloader handoff against the public DTS. Resolve memory, carve-outs, GIC, PSCI conduit, timer PPI, framebuffer, UFS, USB and touch controller.
4. Create a Tucana board profile and parameterize the ADT generator / boot shim. Do not use guessed addresses.
5. Build the first kernel with conservative single-core and framebuffer-only diagnostics. Test with temporary `fastboot boot`; do not flash partitions during bring-up.
6. Add Tucana touch, keys, battery, display power and USB only after each controller and rail is verified.

## Reference sources

- LineageOS Tucana device tree: https://github.com/LineageOS/android_device_xiaomi_tucana
- LineageOS SM6150 common tree: https://github.com/LineageOS/android_device_xiaomi_sm6150-common
- LineageOS SM6150 kernel: https://github.com/LineageOS/android_kernel_xiaomi_sm6150
- LineageOS device specifications: https://github.com/LineageOS/lineage_wiki/blob/main/_data/devices/tucana_variant1.yml
