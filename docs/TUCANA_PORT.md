# ios-tucana port status

**Target:** Xiaomi Mi Note 10 / Mi CC9 Pro family, codename `tucana`.
**Baseline:** `ios-sweet` (Redmi Note 10 Pro, codename `sweet`).
**Status:** a Tucana-specific AArch64 first-entry probe has been built and temporarily booted through ABL; Android returned without any partition writes. XNU itself has not yet been built or booted.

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

1. The captured FDT is the running Android tree after DTBO merge; ABL pre-kernel clock/PHY state is still unverified.
2. No stock boot image or DTBO has been pulled; no per-device backups exist.
3. Exact retail model suffix and active DSI panel variant remain unknown; the framebuffer reservation is not a verified pixel buffer.
4. Physical touch controller remains unconfirmed: Linux reports an active `fts` input node alongside Goodix-related virtual/platform devices.
5. The TUCANA machine config and board identity path now exist, but no macOS CI kernel build has completed yet. The local branch has not been pushed, so the workflow has not run for this target.
6. The XNU patch series still contains many Sweet-named files and board-specific drivers. Only the SM7150/Kryo/GIC/PSCI code is currently shared at compile time; display, touch, power, USB and storage remain gated off in the Tucana ADT.

A machine-readable, explicitly provisional profile is maintained in `boards/tucana.json`. Unknown hardware constants remain `null`; do not fill them from Sweet or guess them.

Run `python3 tools/validate-board.py` to check that the provisional profile remains internally consistent and that boot-critical unknowns have not been filled with guesses. This is a reconnaissance validator only; it intentionally does not generate an ADT or claim the board is bootable.

## Safe next sequence

1. Live Android FDT, GIC, timer, PSCI, UFS, DWC3 and memory-bank topology are now captured in `boards/tucana-live-fdt.json`.
2. The first AArch64 probe image is built by `tools/build-tucana-probe.sh`; it was accepted by ABL via temporary `fastboot boot` and Android returned. No partitions were read or written.
3. Build and inspect a real `DEVELOPMENT_TUCANA` XNU kernel with the dedicated machine master config; then package it with the headless single-core ADT and a minimal ramdisk.
4. Three upper-bank RAM locations passed a temporary save/write/readback/restore test. This is sampled access only, not exhaustive TZ/XPU validation.
5. Do not repeat GIC interrupt tests until a reliable external recovery/serial path exists; the previous probe stalled the phone.
6. Bring up USB diagnostics using DWC3 only after verifying the ABL-to-kernel clock/PHY handoff. Add touch, keys, battery, and display only after each controller and rail is verified.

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
- The exported FDT directory contains `cont_splash_region@9c000000`. Shell access initially denied its properties, but root later read the full live FDT from `/sys/firmware/fdt`; the reservation is `0x9c000000` + `0x01700000`. Pixel format, stride and bootloader framebuffer ownership remain unknown.
- `dumpsys display` reports an active Android display mode of 1440x2880 at approximately 60 Hz. This is not proof of native DSI panel timing or boot framebuffer geometry.
- The DSI connector sysfs attributes and live FDT property contents are permission denied; `/proc/cmdline` is also denied. The active panel node therefore remains unidentified.
- `fts` remains the active Linux touchscreen input, with ABS_MT maxima 1079x2339. This confirms Android's input interface, not yet the physical controller's binding details.
- Battery was 64% while connected; no reboot or bootloader transition was attempted.

No partitions were read or written. No boot image was generated or attempted. All observations are kept separate from verified boot constants.


## Live FDT and first boot probe (2026-12-25)

Root access made `/sys/firmware/fdt` readable from the running Android kernel. The 576,288-byte FDT was captured read-only, sanitized for local build use, and parsed by `tools/inspect-tucana-fdt.py`. The sanitized, identity-free summary is committed as `boards/tucana-live-fdt.json`; the raw and sanitized binary blobs remain under ignored `research/` and `shim/out/`.

Verified from that live FDT:
- Root model `TUCANA`, compatible `qcom,sdmmagpie-qrd` / `qcom,sdmmagpie`.
- RAM banks: `0x80000000 + 0x80000000` and `0x100000000 + 0xfcc00000`.
- GICv3 distributor `0x17a00000` and redistributor window `0x17a60000`.
- Architected timer frequency 19.2 MHz; virtual timer is the third PPI tuple, INTID 19.
- PSCI 1.0 conduit `smc`.
- UFSHCI `0x01d84000`; DWC3 wrapper/core `0x0a600000`; QUSB2 PHY `0x088e2000`; active GENI UART candidate `0x0088c000`.
- `cont_splash_region` reserves `0x9c000000` for `0x01700000` bytes, but a second overlapping display-ramdump reservation exists. Pixel format, stride, and actual framebuffer ownership remain unknown; no framebuffer writes are made.

The live FDT is the Android runtime tree after DTBO merge, not a direct capture of ABL's pre-kernel clock/PHY state. The sanitized copy removes bootargs, Android initrd pointers, RNG/KASLR seeds, AVB metadata and serial identifiers.

### First-entry probe result

`tools/build-tucana-probe.sh` builds a 24 KiB ARM64 Linux Image and packages it as a 610,304-byte Android boot image v2. The probe handles EL1/EL2 entry, validates the FDT header, reads the architected counter, calls PSCI through SMC, waits five seconds, and invokes `PSCI_SYSTEM_RESET`. It does not touch display, UFS, GIC, DWC3, PHY, GPIO, partitions or flash.

2026-12-25: battery 76%; `adb reboot bootloader`; `fastboot boot shim/out/tucana-probe/tucana-probe.img` returned `Sending OKAY` and `Booting OKAY`. ADB returned as `tucana` about 21 seconds later; Android reported `sys.boot_completed=1`, the expected Mi Note 10 fingerprint, and `/proc/uptime` 28.89 seconds. `ro.boot.bootreason` reported `bootloader`. Since the probe's only normal exit path is PSCI system reset, this is strong evidence that ABL entered the image and the probe reached its reset path. There is no serial/USB trace yet, so this is not a kernel/XNU boot. No partition was read or written.


### High-memory access probe (2026-12-25)

A second temporary boot image tested three addresses in the upper RAM bank: `0x100100000`, `0x180100000`, and `0x1fc900000` (below the ADT panic-log reservation). At each address it saved eight 64-bit words, wrote a pattern, read back, and restored the originals. The probe waits 10 seconds on success and 1 second on a trapped/mismatched access. ADB returned after 24 seconds; Android then reported `sys.boot_completed=1`, device `tucana`, uptime 25.02s. This matches the success path and confirms sampled highmem access. It is not an exhaustive memory test. No partition was accessed; original RAM words were restored before the reset.


### GIC / virtual-timer experiment (2026-12-25 — inconclusive, do not rerun)

A separate RAM-only GIC Group 1 / virtual-timer probe was accepted by ABL (`Sending OKAY`, `Booting OKAY`) but the phone did not re-enumerate as ADB or Fastboot for more than 100 seconds. Host USB logs show the Tucana disconnected and no subsequent USB device appeared. The probe did not read or write any partition. It may have stalled during GIC MMIO setup or interrupt delivery; the exact failure point is unknown. The experimental source is archived locally under ignored `research/tucana-gic-probe/` and is not part of the committed build. **Do not run it again.** A physical power-button reset is required before further device tests.


### XNU patch and ADT preflight (2026-12-25)

A clean xnu-8796.141.3 checkout accepted 84 patches in the workflow's ordered patch loop; six compatibility patches were skipped: two Sweet HFS patches target absent files, three Monterey/Sonoma patch contexts do not match xnu-8796, and the TrustCache header already exists. 0082-tucana-machine-config.patch now applies cleanly after patches 0016 and 0059. It no longer attempts to modify getTargetName / getProductName, which patch 0059 removes. The platform expert is selected by the qcom,tucana IOKit match; the Apple userland identity is still D22AP / iPhone10,3 in the root ADT.

The generated headless ADT was tightened to publish only the verified GIC under /arm-io; the template watchdog nub was removed. arm-io no longer advertises sweet-io compatibility. The missing D22AP /product subtree remains an explicit limitation because research/ipsw-x/d22ap.adt is not present.

A separate GIC interrupt probe previously failed to re-enumerate over USB for more than 100 seconds and required physical power-button recovery. GIC non-secure Group 1 delivery is therefore still unresolved; do not repeat this probe until a reliable external recovery/serial channel is available.

### Headless XNU loader preflight (2026-12-25)

A separate Tucana loader was added under `shim/tucana_headless.*`. It has no framebuffer, UFS, GIC, DWC3, PHY or GPIO MMIO code. It parses the ABL FDT for the initrd location, then parses Apple's ADT format independently (ADT is not an FDT). The loader validates `qcom,tucana` and `qcom,sm7150`, checks the ADT RAM base/size against the payload, bounds-checks each Mach-O segment and entry point, copies the kernel/ADT, and creates XNU boot arguments with every Video field zero. It hands off with the MMU still off.

`tools/build-tucana-handoff-smoke.sh` builds a synthetic ARM64 Mach-O payload whose entry checks the boot-argument revision, memory map, zeroed Video fields, ADT pointer and `qcom,tucana` identity before issuing PSCI reset. This tests the loader construction and the intended handoff contract; it is not XNU. The generated Android boot image is `shim/out/tucana-headless/tucana-headless.img` and is only a temporary `fastboot boot` candidate. The phone was not connected to USB during this latest build, so this new headless image has not yet been tested on hardware.

Host tests pass for the captured live Qualcomm FDT and generated Apple ADT, including rejection of a truncated ADT and an incorrect compatible string. The Mach-O smoke stub is linked before extraction (no unresolved relocations); the boot image is unpacked and byte-compared against its kernel, ramdisk and DTB inputs. The complete XNU kernel is still not built: the Linux host lacks Xcode, `xcrun` and the macOS KDK.
