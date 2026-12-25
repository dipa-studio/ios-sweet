# Tucana first-entry boot probe

This is the first temporary boot image for the Xiaomi Mi Note 10 (`tucana`). It is a **bring-up probe**, not XNU and not an operating system.

## Build

The raw live FDT is captured read-only from the running Android kernel and kept under ignored `research/`:

```sh
adb -s <serial> exec-out su -c 'cat /sys/firmware/fdt' > research/tucana-live/live.dtb
bash tools/build-tucana-probe.sh
```

Output: `shim/out/tucana-probe/tucana-probe.img`.

The build sanitizes the FDT (Android bootargs, stale initrd pointers, random seeds, AVB metadata and serial identifiers), builds an ARM64 Linux Image with Clang/LLD, wraps it in Android boot image v2, unpacks it again, and byte-compares the kernel, ramdisk and DTB.

## Probe behavior

- Accepts ABL entry at EL1 or EL2; drops EL2 to AArch64 EL1 when needed.
- Validates the FDT magic and total size.
- Reads the architected counter; uses the live-FDT-confirmed 19.2 MHz frequency when the counter frequency register is outside a sane range.
- Calls PSCI through the live-FDT-confirmed SMC conduit.
- Waits five seconds and calls `PSCI_SYSTEM_RESET`, returning the device to Android.

It performs no framebuffer writes, no UFS access, no GIC/DWC3/PHY/GPIO MMIO, and no partition or flash operation. It does not load XNU.

## Temporary boot test

With battery comfortably above 60% and Android visible over ADB:

```sh
adb -s <serial> reboot bootloader
fastboot boot shim/out/tucana-probe/tucana-probe.img
adb wait-for-device
adb -s <serial> shell getprop sys.boot_completed
```

Use `fastboot boot`, never `fastboot flash`, for this test. If the image does not return to Android, stop and recover with the normal bootloader controls; do not flash anything.

## Recorded result (2026-12-25)

- Battery: 76%.
- ABL accepted the image: `Sending OKAY`, `Booting OKAY`.
- ADB returned as `tucana` about 21 seconds after the boot command.
- Android reported `sys.boot_completed=1`, the expected Mi Note 10 fingerprint, and `/proc/uptime` 28.89 seconds.
- Boot reason property: `bootloader`.
- No partition reads or writes occurred.

This is strong evidence that the image entered and reached its PSCI reset path, because the probe's only normal exit is `PSCI_SYSTEM_RESET`. No serial or USB telemetry is available yet, so this does not establish XNU bootability.


## High-memory sample test (2026-12-25)

`tools/build-tucana-mem-probe.sh` built a second temporary image. It tested read/write/readback/restore at `0x100100000`, `0x180100000`, and `0x1fc900000`, using a 10-second success delay and a 1-second exception/failure delay. ADB returned after 30 seconds; Android subsequently reported `sys.boot_completed=1`, `tucana`, and uptime 27.82 seconds. This is strong evidence all three samples were accessible. The probe restored all original words and did not access partitions. This does not replace a full memory scrub.
