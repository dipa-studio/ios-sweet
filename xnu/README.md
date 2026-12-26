# XNU for sweet and Tucana

Built on GitHub's macOS arm64 runners by `.github/workflows/xnu.yml`, using
[blacktop/darwin-xnu-build](https://github.com/blacktop/darwin-xnu-build) (MIT) at a pinned commit.

- `MACOS_VERSION=13.5` -> xnu-8796 (same generation as iOS 16.6/16.7, the last iOS for iPhone 8).
- `patches/*.patch` are copied into the build script's patch dir and applied to the xnu tree with `git apply`.
- Output: `kernel.<config>.vmapple` as a workflow artifact.

## TUCANA target

Run the workflow manually with `MACHINE_CONFIG=TUCANA`. Patch `0082-tucana-machine-config.patch` adds a distinct TUCANA target, a dedicated `MASTER.arm64.tucana`, and reports `tucana` / `Mi Note 10` through the platform expert. The libpthread, BearSSL and HFS source-staging steps are enabled for TUCANA as well as SWEET. It reuses only the SM7150/Kryo-470/GICv3/architected-timer code paths that match the captured live Tucana FDT. It is a transitional compile-time compatibility layer (`ARM64_BOARD_CONFIG_SWEET` remains enabled for shared code), not permission to publish Sweet display, touch, PMIC or UFS nodes. The first Tucana ADT is generated headless and single-core by `tools/mkadt-tucana.py`; highmem remains a candidate until TZ/XPU access is tested.

Fetch the latest build: `gh run download -R dipa-studio/ios-sweet -n xnu-kernel -D xnu/out`
