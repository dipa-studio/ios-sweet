# ios-tucana port status

**Target:** Xiaomi Mi Note 10 / Mi CC9 Pro family, codename `tucana`.
**Baseline:** `ios-sweet` (Redmi Note 10 Pro, codename `sweet`).
**Status:** live Android-side reconnaissance complete; no Tucana kernel or boot image has been built or tested.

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

1. Live FDT property reads and `/proc/iomem` are permission-restricted in the current Android shell.
2. No stock boot image or DTBO has been pulled; no per-device backups exist.
3. Exact retail model suffix and active DSI panel variant remain unknown.
4. Physical touch controller remains unconfirmed: Linux reports an active `fts` input node alongside Goodix-related virtual/platform devices.
4. The XNU workflow currently hardcodes `MACHINE_CONFIG=SWEET`; machine config and platform matching must be made target-aware before a Tucana kernel build.
5. The XNU patch series has many Sweet-named files and board-specific drivers. Preserve generic work; isolate or parameterize the hardware-specific pieces rather than blindly renaming every string.

A machine-readable, explicitly provisional profile is maintained in `boards/tucana.json`. Unknown hardware constants remain `null`; do not fill them from Sweet or guess them.

Run `python3 tools/validate-board.py` to check that the provisional profile remains internally consistent and that boot-critical unknowns have not been filled with guesses. This is a reconnaissance validator only; it intentionally does not generate an ADT or claim the board is bootable.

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


## Control and display strategy

The inherited project has two separate display dimensions: the Android-side physical panel/framebuffer and the iPhone X logical display identity exposed to SpringBoard. The latter is a userland compatibility choice; it does not establish the physical panel mode. Tucana's public device tree suggests a 1080x2340 panel, while the live Linux touchscreen coordinate maxima are 1079x2339. SurfaceFlinger reported 1440x2880 composition dimensions, which must not be substituted for DSI timings.

Control path to port:

1. **Early diagnostics:** keep the boot shim's framebuffer console, but parameterize its base, width, height and stride. Do not enable it on Tucana until the live splash framebuffer reservation is known.
2. **Display output:** initially reuse the bootloader handoff framebuffer, avoiding a new DSI modeset. Later identify the active panel node, rails, reset sequence and DSI timings before implementing native panel power/modesetting.
3. **Touch input:** port the verified physical controller path into the existing HID digitizer service. Preserve coordinate range/orientation and validate touch-to-display scaling; do not assume the Goodix path merely because a virtual Goodix device exists.
4. **Recovery/debug:** retain persistent kernel logging and USB diagnostics. ADB is available only while Android is running; it is not automatically an iOS control channel after XNU takes over.

SpringBoard/backboardd are already part of the inherited iOS userland experiment. The intended user interaction is the Tucana touchscreen feeding HID digitizer events, with framebuffer presentation carrying the rendered UI. No GUI has been booted on Tucana yet.

## Live Android reconnaissance refresh (2026-12-25)

ADB reconnected to `tucana` (`Mi Note 10`, Android 11, build `V13.0.2.0.RFDMIXM`). Read-only observations:

- Android reports 5,702,060 KiB total RAM; 2,797,384 KiB available at capture time.
- The exported FDT directory contains a reserved-memory node named `cont_splash_region@9c000000`. This is a **base-address lead only**: Android denies reads of the node's `reg`, flags, and other FDT properties. Its size, ownership, pixel format, stride, and bootloader handoff remain unknown.
- `dumpsys display` reports an active Android display mode of 1440x2880 at approximately 60 Hz. This is not proof of native DSI panel timing or boot framebuffer geometry.
- The DSI connector sysfs attributes and live FDT property contents are permission denied; `/proc/cmdline` is also denied. The active panel node therefore remains unidentified.
- `fts` remains the active Linux touchscreen input, with ABS_MT maxima 1079x2339. This confirms Android's input interface, not yet the physical controller's binding details.
- Battery was 64% while connected; no reboot or bootloader transition was attempted.

No partitions were read or written. No boot image was generated or attempted. All observations are kept separate from verified boot constants.
