# Vulkan driver offered by PixelTether

`libvulkan_malisx2.so.gz.driver` is the `libvulkan_malisx2.so` of the official release
[malisx2 v0.8.1](https://github.com/bmdhacks/malisx2/releases/tag/v0.8.1) (`malisx2-0.8.1-aarch64.tar.gz`), not changed, only compressed (gzip).
SHA-256 unpacked: `910481a961bbb50bfac5996ceeb0bfe95d930097383b23728f00f7709e13dd3e`.

- malisx2: MIT, `LICENSE-malisx2.txt`. Source: commit `62af14b8d4261a481ffad920789edbf94a1e792c` of that repository.
- It has parts of Mesa (MIT and compatible licenses): branch `malisx2` of https://github.com/bmdhacks/armsx2-turnip, commit
  `d0364bdf33542e372a6233e6582bf3c5061dcc7e`.
- `libgbm_stub.driver`: ours, GPL-2.0-or-later, source in `src/vkdriver/gbm_stub.c`. For systems without libgbm.

What it needs, and what the app checks before it offers it: `docs/VULKAN-DRIVER.md`.
