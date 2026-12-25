# Tucana source-port audit

This audit records the first source-level pass after the live Android reconnaissance.
It is an inventory, not permission to run the inherited shim on Tucana.

## Immediate conclusion

**Do not build or boot the inherited Sweet shim for Tucana.** The active low-level code still contains Sweet-specific physical addresses and dimensions. The phone's AMOLED damage does not make those constants safer to guess; early framebuffer and MMIO access can still hang or destabilize the device.

## Hard-coded hardware dependencies

| Source | Current Sweet assumption | Tucana requirement |
|---|---|---|
| `shim/console.h` | framebuffer `0x9c000000`, 1080x2400, 4320-byte stride | Keep disabled until ABL splash region, pixel format, dimensions and stride are verified |
| `shim/mmu.h` | framebuffer physical base `0x9c000000` | Board-provided value; no default for Tucana |
| `shim/shim.c` | GICD `0x17a00000`, GICR `0x17a60000` | Read from Tucana live FDT / trusted kernel sources, then validate against hardware |
| `shim/ufs.c` | UFS host `0x01d84000` | Verify register base and controller state before any access |
| `tools/mkadt.py` | Sweet RAM map, GIC, timer, framebuffer, UFS, CPU topology, board compatible and synthetic identity | Split into board profile + iPhone userland identity; fail closed when required platform facts are unknown |
| `.github/workflows/xnu.yml` | TUCANA is now the default on `tucana-port`; SWEET remains available | Keep the separate TUCANA machine master/config and its source-staging dependencies in sync; do not enable unverified peripheral drivers |

## Important behavior hidden behind "read-only"

`shim/ufs.c` contains no SCSI WRITE command, but it does more than passive inspection:
it stops the UFS transfer-request list, redirects it to shim-owned memory, restarts
the list and issues SCSI READ commands. That is controller takeover. Do not run it
on Tucana until the UFS base, clocks, power state, DMA addressability and ABL handoff
have been independently established. A read-only data command is not the same as
a no-side-effect hardware experiment.

## Display strategy

The AMOLED artifacts are visible before Android and remain fixed as brightness
changes. Treat the physical display output as unreliable. The safe first-stage
strategy remains external USB logging and no display modeset. Reusing the ABL
framebuffer is only a future option after its physical reservation and format are
verified; do not assume that drawing into an inherited framebuffer is harmless
when the panel itself is damaged.

Touch is a separate path. Android reports an active Linux input device named
`fts`, with maxima 1079x2339, but the physical controller is not identified.
A Goodix platform/virtual device was also observed. Do not choose FTS or Goodix
driver code until the active device's driver binding and live device-tree node
are matched.

## Additional public-DTS candidates (not live-confirmed)

A second pass through the checked-out public SM6150/Tucana DTS identified useful
candidates now recorded under `reference_candidates` in `boards/tucana.json`:

- GICv3 distributor `0x17a00000` and redistributor `0x17a60000` (SM6150 common DTS).
- Generic timer frequency 19.2 MHz and virtual timer PPI candidate INTID 19
  (SM6150 common DTS interrupt tuple order).
- UFSHCI register window `0x01d84000` / `0x3000` (SM6150 common DTS).
- Tucana overlay includes both `st,fts` at I2C `0x49` and `goodix,gt9886`
  at `0x5d`, sharing GPIO 9 IRQ / GPIO 8 reset in the listed nodes. The Android
  input name `fts` makes the FTS node a stronger lead, but does not alone prove
  its physical binding.
- Several panel variants are declared, so the exact active AMOLED panel is
  still unknown without the live FDT/DTBO selection.

These are reference candidates, not board-profile boot constants. The verified
`platform_constants` remain null until checked against the actual running
phone/bootloader handoff. The public DTS does not supply a safe substitute for
the phone's actual RAM map, reserved-memory layout, or boot framebuffer address.

## Build smoke-test result (2026-12-25)

The inherited shim sources now compile and link as an AArch64 ELF with the
workstation's Clang/LLD toolchain using `tools/check-shim-aarch64.sh`. The
host framebuffer renderer also produced a correctly sized 1080x2400 PPM, and
`tools/validate-repo.py` plus `tools/validate-board.py` pass.

This is **not a Tucana boot image**. It only verifies that the inherited source
is syntactically and link-time coherent. The generated shim still contains the
Sweet GIC, framebuffer, RAM, timer, and UFS assumptions listed above. No
Tucana ADT can be safely generated from the currently known facts, and no
phone boot test was possible because the device was not connected during this
work session.

## Next implementation gates

1. Introduce an explicit board configuration layer for the shim and ADT generator.
2. Keep Sweet values in a Sweet-only profile; Tucana must fail compilation/generation
   while any required hardware constants remain unknown.
3. Separate physical panel geometry from the iPhone X logical display identity
   used by the inherited userland.
4. Identify the physical touchscreen controller and map its events into the
   existing HID digitizer service.
5. Add a Tucana XNU machine configuration only after the board's CPU, interrupt,
   timer, memory and power interfaces are evidenced.

No phone reboot, fastboot transition, partition read/write, or display/USB/UFS
controller experiment was performed during this audit.
