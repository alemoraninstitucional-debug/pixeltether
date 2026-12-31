# Vulkan cores: N64 and PS1

Source of two emulator cores that draw with Vulkan, for consoles that have a Vulkan driver. **Not released yet, and not run on a
real console yet**: everything below was checked on a PC, on software Vulkan drivers, and on ARM under QEMU.

| Core | Emulator | Link play |
|---|---|---|
| `n64vk` (arm64) | [parallel-n64](https://github.com/libretro/parallel-n64) with GLideN64's Vulkan renderer, GPL-2.0 | yes, the same core for solo and link |
| `psxvk` (arm64, armhf) | [SwanStation](https://github.com/libretro/swanstation), GPL-3.0 | no: linked PS1 play is the `psx` core |

`src/ptvk` (GPL-2.0-or-later) sits in front of the emulator, in the same file:

- **Finds a driver.** `ptvk_probe`, a separate process, makes a device and draws; a driver that crashes only takes the probe with it.
- **Who draws.** On the frontend's own device when it uses the same driver (no copies: muOS's Pickles, RetroArch with Vulkan);
  else on a device of its own, handing an ordinary picture to any frontend; with no driver, with the processor (slow, and it says so).
- **Plan B.** What is about to be tried is written to `PixelTether/vulkan-*.txt` in the BIOS folder and crossed out once it has drawn. After
  two starts that never drew, the next one tries the next way; three slow starts later Vulkan gets another chance.
- **Speed report** (core option, off): per frame, what the processor, the GPU, the copies and the frontend took, to
  `PixelTether/meter-*.txt`. It only reads the clock and the temperature.
- **Picture or Speed** (N64): *Balanced* leaves the options as chosen; *Fast* drops copies and effects, except in the games known to
  need them; *Faithful* is the slowest.

The app offers these cores only where a Vulkan driver works.

## Link play and GPUs
GLideN64 copies pictures back to the N64's memory, and two kinds of GPU do not draw the same to the bit. With the same 700 to 1000
frames and buttons on two drivers, the N64's memory differed in 13 of 16 games with the copies and in 3 without. So the
GPU is part of what both consoles must share, unless both use *Fast*. The games that keep their copies in *Fast*, or
write pictures to memory anyway, always need the same GPU: Banjo-Kazooie, Banjo-Tooie, Conker, Donkey Kong 64, Mario Kart 64, Paper Mario and Perfect Dark.

## Build
`tools/build_ptvk.sh x86_64|arm64|armhf`, then `tools/build_ptlock.sh <arch>` (N64 link) and `scripts/package_core.sh n64vk|psxvk`. Clone the
two emulators with their history into `/root/gbl/stock/parallel_n64` and `/root/gbl/stock/swanstation`, each at the commit named in
the script, first: it copies them from there and applies `src/ptvk/patches`. ARM builds use the Debian 10 chroot of
`scripts/setup_buster_toolchain.sh` (glibc 2.28).

## What the patches change
- N64: pipelines compiled ahead on helper threads and kept on disk; fallback without extended dynamic state; timing step per game;
  NEON maths on arm64, with a fix: a zero vector gave NaN instead of zero (`tools/t_neon.sh`).
- PS1: pipeline cache on disk; a notice when no BIOS is found and the free one built in is used.

## Checked
- 16 N64 games, 2400 frames each with buttons pressed, and 5 PS1 games: no crash. Conker and others compared by eye with angrylion (exact, by software).
- *Fast* against *Balanced*, 16 games for up to 9000 frames with pauses, a picture every 150 frames: under 1 % of the pixels differ in all of them. That
  run found Conker's pause screen all white and Paper Mario's kerbs with the wrong textures; both are fixed. Earlier, Star Fox 64
  showed a strip of noise at the edge of a menu in *Balanced* only. Deeper into the games nothing has been compared.
- Reference pictures identical on both ways of drawing; the link tests pass on x86_64 and on arm64 (QEMU).
- llvmpipe (Mesa 25) drops large triangles close to the camera in Ocarina of Time. SwiftShader and angrylion draw them: it is that driver.
- GLideN64's "N64 Depth Compare" loses objects in Super Smash Bros. on llvmpipe and nearly halves the speed. No mode uses it.

## Where the time goes
Share of the main thread on a PC (x86-64), in Conker, Super Smash Bros. and Mario Kart 64:

| Part | Share |
|---|---|
| The game itself, recompiled | 52 to 57 % |
| GLideN64 above its Vulkan layer | 9 to 15 % |
| C library (memory copies and the like) | 11 to 17 % |
| Recompiler | 4 to 11 % |
| Audio | 3 to 7 % |
| GLideN64's Vulkan layer and the driver | 2 to 4 % |
| Handing over the picture (none on the frontend's own device) | about 3 % |

ARM handhelds will differ: that is what the speed report is for.

## Ideas, by what these numbers say
1. **Recompiled code first**: it is over half of the time. Fewer block checks, and a list of timing steps per game.
2. **Graphics on another thread**: only at the Vulkan layer (`vkr_*`), where just the read-back returns something to the game. That layer
   and the driver are 2 to 4 % of the time, so little to gain; the wider cut would have to copy the N64's memory for each list.
3. **Skipping draws when late**: the final picture only, never lists that are copied to the N64's memory, and never while linked.
4. **Profile-guided builds**: the profile has to be taken on arm64, with real games.

Tried and left out: link-time optimization. 1 to 2 % faster on the PC, and it changed 11 pictures of Super Smash Bros. in 1200 frames, the
same ones every time, where the ordinary build repeats itself exactly.
