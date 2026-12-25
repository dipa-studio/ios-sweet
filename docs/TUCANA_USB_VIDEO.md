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

## Tucana USB hardware research (reference only)

The current Android runtime FDT was captured read-only from `/sys/firmware/fdt` after the active DTBO merge and parsed locally. It confirms the controller topology below. A public downstream FDT blob remains a reference only. The runtime tree describes:

- Qualcomm DWC3 wrapper: `qcom,dwc-usb3-msm` at `0x0a600000`, size `0x100000`.
- DWC3 core: `snps,dwc3` at `0x0a600000`, size `0xcd00`, `dr_mode=otg`, `maximum-speed=high-speed`.
- USB2 PHY: `qcom,qusb2phy-v2` at `0x088e2000`.
- SuperSpeed PHY: `qcom,usb-ssphy-qmp-dp-combo` at `0x088e8000`, marked disabled in that reference FDT.
- Wrapper clock names: `core_clk`, `iface_clk`, `bus_aggr_clk`, `utmi_clk`, `sleep_clk`, `xo`.

This makes a USB2 high-speed CDC-ECM design the sensible first candidate;
it does **not** establish that this is the exact active DTB/DTBO on the phone,
that the controller is in device mode at XNU handoff, or that any clocks/PHY
rails remain enabled. The live-FDT addresses are recorded in `platform_constants` with an explicit caveat: the running Android tree confirms topology, not the pre-kernel ABL clock/PHY state. Do not access DWC3/PHY registers until that handoff state is verified. The
reference FDT's bootargs contain DTB/DTBO indices 14/10. The current phone
reports `ro.boot.dtb_idx=12` and `ro.boot.dtbo_idx=3`, so this public blob is
not the exact active DTB/DTBO variant. A read-only live `getprop` check does
confirm `ro.boot.usbcontroller=a600000.dwc3`; `sys.usb.config` and
`sys.usb.state` are both `adb`. `/sys/class/udc` also lists
`a600000.dwc3`; its child state attributes are not readable to the shell
user. Platform driver links resolve to `msm-dwc3` (Qualcomm wrapper) and
`dwc3` (core). Runtime power attributes are also not readable. This confirms
Android has registered the UDC, not its clock/PHY state or bootloader-to-XNU
handoff state.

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
