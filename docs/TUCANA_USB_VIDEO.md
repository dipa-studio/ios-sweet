# Tucana headless USB video plan

## Goal

Keep the damaged AMOLED completely unused during early bring-up. The first
diagnostic path is USB device mode plus a host-side viewer. This is a planned
architecture, not a claim that the Tucana USB controller is initialized.

## Transport choice

Prefer USB CDC-ECM (USB Ethernet) as the first video transport if the
bootloader leaves the DWC3 controller and PHY in a usable state. XNU would
expose a small point-to-point network interface and send JPEG frames as UDP
datagrams to host address `192.168.7.1:5150`; the phone endpoint is planned as
`192.168.7.2`.

This reuses the proven *concept* from the Sweet project (CDC-ECM + UDP logs),
but does not reuse Sweet MMIO addresses, clock assumptions, PHY overrides,
DMA addresses, or endpoint setup. Those require independent Tucana evidence.
The existing Sweet USB patches are gated by `ARM64_BOARD_CONFIG_SWEET` and
must not be enabled in a Tucana build.

## Host-side implementation

- `tools/tucana_usb_video.py`: UDP receiver, bounded frame reassembly, CRC32
  verification, optional Tk/Pillow live viewer, and headless latest-JPEG mode.
- `tools/test_tucana_usb_video.py`: regression tests for out-of-order
  datagrams, duplicate chunks, corruption, malformed headers, valid JPEG
  decoding, and an actual localhost UDP round trip (Pillow is needed for the
  JPEG decode test).
- `tools/tucana-usb-video.sh INTERFACE`: configures the host USB Ethernet
  interface as `192.168.7.1/24` and launches the viewer.

## Datagram protocol v1

All integers are network byte order. Header is 26 bytes:

| Field | Type | Meaning |
|---|---:|---|
| magic | 4 bytes | ASCII `TUCV` |
| version | u8 | 1 |
| flags | u8 | 0 (reserved) |
| frame_id | u32 | wrapping frame sequence |
| chunk_index | u16 | zero-based chunk index |
| chunk_count | u16 | total chunks in frame |
| frame_size | u32 | total JPEG bytes |
| chunk_offset | u32 | byte offset in JPEG |
| frame_crc32 | u32 | CRC32 of complete JPEG |

Payload chunks are at most 1200 bytes to avoid IP fragmentation on the USB
Ethernet link. The receiver accepts out-of-order chunks, ignores identical
duplicates, bounds in-flight frames and frame size, expires incomplete frames,
and only publishes a frame after length and CRC verification. The initial
implementation is intentionally simple; no retransmission or adaptive bitrate.

## Test

Run from the repository root:

```sh
python3 tools/test_tucana_usb_video.py
```

Optional GUI dependencies: Python Tkinter and Pillow. Headless receiver:

```sh
python3 tools/tucana_usb_video.py --headless --output /tmp/tucana-latest.jpg
```

## QEMU strategy and limits

QEMU's generic ARM `virt` machine can validate generic AArch64 code and
virtual USB/network behavior, but it is not a Tucana/SM7150 emulator. The
existing `tools/qemu-sweet.py` assumes Sweet physical memory and framebuffer
addresses and is not a Tucana test harness. Do not feed it a Tucana profile or
a Sweet payload and interpret a successful run as Tucana compatibility.

The current workstation has `qemu-system-x86_64`, but not
`qemu-system-aarch64`; therefore the first executable test here is the
host-side localhost transport suite. Add an ARM64 QEMU test once the
AArch64 QEMU binary and a generic, hardware-independent test guest are
available.

## Safety boundary

- No DSI/panel initialization, framebuffer access, or display modeset.
- No phone reboot, fastboot, flash, erase, partition access, or controller
  takeover as part of host protocol tests.
- Do not reuse Sweet DWC3/QSCRATCH/PHY register values on Tucana.
- Before real USB gadget work, establish Tucana's USB controller base,
  clocks, PHY/role state, DMA coherency and bootloader handoff from target
  device-tree/firmware evidence.
- First device milestone is a read-only diagnostic channel; video follows
  only after stable USB transport and memory allocation are established.
