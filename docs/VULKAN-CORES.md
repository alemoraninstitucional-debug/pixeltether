# Vulkan cores: N64 and PS1, and both on OpenGL

Source of two emulators that draw with Vulkan, for consoles that have a Vulkan driver, and with OpenGL ES for those that have none.
First released on 2026-12-31; 1.5.0 is the version where PS1 links; the newest are 1.6.6. All four have been run on one
console (RG34XX-SP: H700, Mali-G31), not linked: with 1.6.3 its owner reports much better emulation and no input lag, without figures. None has run on an RK3326. Where nothing else is said, what is below was checked on a PC, on software Vulkan drivers, and on ARM under QEMU.

| Core | Emulator | Link play |
|---|---|---|
| `n64vk` (arm64) | [parallel-n64](https://github.com/libretro/parallel-n64) with GLideN64's Vulkan renderer, GPL-2.0 | yes, the same core for solo and link |
| `n64gl` (arm64) | the same emulator and patches, GLideN64's OpenGL ES renderer | yes, also with `n64vk` (below) |
| `psxvk` (arm64, armhf) | [SwanStation](https://github.com/libretro/swanstation), GPL-3.0, on Vulkan | yes, the same core for solo and link |
| `psxgl` (arm64, armhf) | the same emulator on OpenGL ES; also the phone app's, drawing with the processor | yes, also with `psxvk` |

`src/ptvk` (GPL-2.0-or-later) sits in front of the emulator, in the same file:

- **Finds a driver.** `ptvk_probe`, a separate process, makes a device and draws; a driver that crashes only takes the probe with it.
- **Who draws.** On the frontend's own device when it uses the same driver (no copies: muOS's Pickles, RetroArch with Vulkan);
  else on a device of its own, handing an ordinary picture to any frontend (its format is told for each game: this library stays loaded, `tools/t_two_games.sh`); with no driver, with the processor (slow, and it says so).
- **Plan B.** What is about to be tried is written to `PixelTether/vulkan-*.txt` in the BIOS folder and crossed out once it has drawn. After
  two starts that never drew, the next one tries the next way; three slow starts later Vulkan gets another chance.
- **Speed report** (core option, off): per frame, what the processor, the GPU, the copies and the frontend took, the picture's size and the
  clocks, to `PixelTether-n64-report.txt` next to the game (`PixelTether/meter-*.txt` in the BIOS folder when that place cannot be written to). It
  only reads.
  On ARM, also what the processor counts of the emulator's thread (cycles, instructions, code lines, lines from RAM and pages fetched), if the kernel has perf events.
- **Pictures are shown when they are done.** On our own device a picture used to be waited for on the call after it was drawn. The first report from a console
  (H700, Mali-G31, December 2026) showed games at 37 to 75 % speed with the processor idle for most of it: they draw a picture every two to six calls and the GPU took
  30 to 65 ms for one. Now the call that finds it done shows it, and only the next picture waits for it. With a GPU made as slow on the PC (`PTVK_TEST_GPU=ms`):
  Legacy of Darkness 65 -> 99 %, Conker 65 -> 82 %, Banjo-Kazooie 52 -> 62 %. *Keep Full Speed* had no effect before it. The second report from the same
  console, with this: Legacy of Darkness 95 % and Donkey Kong 64 98 % (Fastest), Conker 84 % and Banjo-Kazooie 84 to 85 % in heavy scenes (Fast).
- **Even Out Slow Frames** (on; `ptvk_ahead.h`). A game's work comes in lumps: one frame with a picture's worth, then short ones. A frontend waits for the screen after
  each, so a late frame was lost for good: Conker ran at 84 % with 14.6 ms of work a frame on average, of the 16.7 there are. While there are slow
  frames, the emulator now runs one to three frames ahead (two or three before 1.6.6) on a thread of its own. Pictures and sound are the same to the bit (16 N64 games, 900 frames, 3 PS1 games,
  1000). The controls answer 17 to 50 ms later for as long. Since 1.6.3 only the core's own work counts as slow: a frontend that waits for its sound or the screen inside the core's calls made
  every frame look slow, and the core ran ahead, with the controls late, for nothing. Off while linked and on the frontend's own device or context. On the PC with a processor made 20 times slower and a 60 Hz
  display, without and with, speed and new pictures a second: Conker 61 -> 83 %, 14.7 -> 18.6; Legacy of Darkness 74 -> 94, 19.7 -> 21.8; Donkey Kong 64 69 -> 96, 16.3 -> 22.6. Not
  measured on a console yet.
- **Shown at once** (1.6.6; `ptvk_soon.h`): a picture was handed over one call after the one it was drawn in at the earliest. Where the emulator is done early, the GPU now has until
  seven tenths of the frame to finish, and the picture is shown in that very call: one frame less from the button to the picture. Two pictures too late in 120 and it is left alone for a
  while, ever longer. Not in fast forward, nor while frames are made ahead. `PTVK_TEST_SOON=0` turns it off for comparisons of pictures.
- **Fill the Height** (on; N64 on a device of our own): the black border a game draws around its picture is left out, so that the picture has the
  whole height of the screen and only the sides are free.
- **Fast** draws at 480x360 and **Fastest** at 320x240: on these GPUs the pixels are most of the work.
- **Picture or Speed** (N64): *Balanced* leaves the options as chosen; *Fast* drops copies and effects, except in the games known to
  need them; *Faithful* is the slowest.

- **Keep Full Speed** (N64): when the device falls behind, the game is told that its graphics chip takes longer, so it draws fewer pictures
  instead of running in slow motion. It is taken away by itself where it does not help. Off while linked.

`n64gl` and `psxgl` have the same options, report and speed control. Since 1.6.0 they draw in an OpenGL ES context of their own (`ptvk_gl.h`): in the frontend's,
a game could only go on once the frontend had shown the picture, and nothing could run ahead. The picture is read back without waiting for it, and handed over as an
ordinary one. A display is looked for without a surface, then the frontend's, the default one and GBM. If none works, or two starts never drew
(`PixelTether/opengl-*.txt`), it is the frontend's context, and with none the processor. The phone app's PS1 is not changed. On a PC the pictures and the
game's memory are the same either way: 16 N64 games, 900 frames, and 5 PS1 games, 1500.

**Where the picture is read from (1.6.3).** Mali's driver makes a buffer that was ever bound as an SSBO uncached for the processor. 1.6.1 handed the compute
shader's own buffer over, and on the RG34XX-SP the frontend took about 45 ms to read a 640x480 picture: a PS1 game ran at about 40 %. Now the GPU copies
it to a second buffer, `GL_DYNAMIC_DRAW` and never an SSBO, which stays cached. The first pictures are timed: under 250 MB a second the core goes on without the
compute shader (`PTVK_TEST_MEMORY=50` forces it).

**Faults (1.6.3).** The emulators catch SIGSEGV on purpose (an N64 register, code written over). In RetroArch, SDL may put its own handler over theirs after the
game is loaded, and that one ends the program. Ours goes back before each frame.

**Detailed log (1.6.3, `ptvk_trace.h`).** With *Write Logs* on: `PixelTether-<core>-debug.txt` next to the game (`<core>`: `n64gl`, `psxgl`, and `n64`, `psx` for Vulkan), with each step of the start, what the GPU's driver says,
threads that stop and where it crashed. Off, nothing is written. `PTVK_TEST_BUILD=1 tools/build_ptvk.sh` makes a core that always writes it, never for a release.

The app offers the Vulkan cores only where a driver works, and the OpenGL cores everywhere (from 0.10.25). With both, Vulkan goes first where the app picks a default.
The cores these replace, `n64` (Mupen64Plus-Next) and `psx` (PCSX-ReARMed), are retired: the app removes them once one of these is installed.

## Link play and GPUs
GLideN64 copies pictures back to the N64's memory, and two kinds of GPU do not draw the same to the bit. With the same 700 to 1000
frames and buttons on two drivers, the N64's memory differed in 13 of 16 games with the copies and in 3 without. So the
GPU and its driver, Vulkan or OpenGL, are part of what both consoles must share, unless both use *Fast*. The games that keep their copies in *Fast*, or
write pictures to memory anyway, always need the same GPU: Banjo-Kazooie, Banjo-Tooie, Conker, Donkey Kong 64, Mario Kart 64, Paper Mario and Perfect Dark.

On Vulkan the driver is told by its build (1.6.4): the GNU build id of the library that draws, never its file name, which SP Kit keeps when it updates it.
malisx2 0.8.1 has the identity it had before, so 1.6.0 to 1.6.3 link with 1.6.4 on it; on another driver both consoles need 1.6.4. On OpenGL only the GPU's name is compared.

`n64vk` and `n64gl` in *Fast*, from one saved state and 700 frames on: the same memory to the bit in the other 10 of 16 games tried, and
a different one in the 6 of that list that were in the test. While linked, those copies land at a fixed moment, not when the GPU is done.

PS1: what a game reads back from the picture is drawn by SwanStation's software renderer while linked, whatever draws the screen. Five games gave the
same states on Vulkan, OpenGL and the processor. It costs processor time, not measured on a console yet.

## Build
`tools/build_ptvk.sh x86_64|arm64|armhf`, then `tools/build_ptlock.sh <arch>` and `scripts/package_core.sh n64vk|n64gl|psxvk|psxgl`. `android-arm64` makes the phone's four, and the probe. Clone the
two emulators with their history into `/root/gbl/stock/parallel_n64` and `/root/gbl/stock/swanstation`, each at the commit named in
the script, first: it copies them from there and applies `src/ptvk/patches`. ARM builds use the Debian 10 chroot of
`scripts/setup_buster_toolchain.sh` (glibc 2.28).

## What the patches change
- N64: pipelines compiled ahead on helper threads and kept on disk; fallback without extended dynamic state; timing step per game;
  NEON maths on arm64, with a fix: a zero vector gave NaN instead of zero (`tools/t_neon.sh`).
- N64: the recompiler has the later work of mupen64plus-core-dento and mupen64plus-pow2 (beebono, GPL-2.0-or-later), and shorter arm64 code for
  storing registers and for comparing with zero.
- N64: a picture the screen has already is neither drawn nor sent again: 0 to 80 % of them, by game, with the same pictures and memory.
- N64: the graphics microcode of Donkey Kong 64, Mario Party, both Castlevanias, Pokemon Stadium, Shadow Man and Nightmare Creatures was taken for
  Gauntlet Legends' and interpreted instruction by instruction; now only Gauntlet Legends' is.
- N64: loading textures and copying pictures and depth back to the N64's memory with NEON; each compared with the plain code, value by value.
- N64: Legacy of Darkness has its pictures copied to the N64's memory without waiting for the GPU at each one (the game's own setting in GLideN64 waited).
- N64: buttons are asked for once a frame, not each time the game reads them (Nightmare Creatures does thousands of times).
- N64, on a device of our own: the GPU leaves the picture in the frontend's order of colours, and it is handed over without a copy.
- N64: audio mixing with NEON on arm64, each function compared with the plain code over 20000 random calls (`tools/t_alist.sh`).
- N64: the recompiler does not compare a block again that nothing can have changed since; Conker 3 % fewer instructions.
- N64: a step of our own for Worms Armageddon and Mission: Impossible (1.75): 9 and 8 % more new pictures a second, and no holes in the sound. Lower
  steps gave Mission: Impossible more pictures and 129 of those.
- N64: modified games the database does not know get the odd cartridge addresses they ask for. A Spanish Super Mario 64 froze after its intro without.
- N64: a saved state has the way of the SI transfer under way (`SI_STATUS`, bits 29 to 31). Without it a link that began during one drifted apart: Mario Kart 64,
  one time in three. States of earlier versions still load; linked consoles all need 1.6.0.
- PS1: `cpu_idle.c` skips loops that only wait. It goes round once by itself, works out how each register and word changes, checks that by induction with the
  changes as symbols, and goes on to the last time round before the next event. Loops that read hardware or move a pointer are left alone. A picture that
  nothing was written to since is not made again (`update_display` in gpu.c). Simulated Cortex-A35-like cores: 21 to 74% fewer cycles of the main thread, without the graphics driver, in 5 games.
- N64: a picture that the game draws in memory itself, or that is kept there, is turned into the GPU's colours eight pixels at a time, and compared with its copy the same way
  (1.6.5, `tools/t_rdram_copy.sh`). Simulated Cortex-A35, main thread, without the graphics driver: Perfect Dark 41 % fewer cycles, Conker 15 %; Ocarina of Time, Smash, Mario Kart 64 and Banjo-Kazooie the same.
- PS1: a game that waits by reading a timer or the GPU's status gets there without the general way to a register (1.6.5), and a timer that reaches nothing is only added to. The same
  simulation: Castlevania 19 % fewer cycles, Crash Team Racing 17, Gran Turismo 14, Tekken 3 the same. Pictures, sound and memory the same in 6 games, 3000 frames on the PC.
- PS1: pipeline cache on disk; a notice when no BIOS is found and the free one built in is used.

Draws on Mali: the ring the GPU reads is written once and never read back (`vkr_values_raw` keeps its own copy). `gli_used_vertices.h` leaves out the vertices a
draw does not use. On Mali v7 malisx2 reads a draw's indices to find their range; the core asks once, when the device is made, for
`vkCmdDrawIndexedRangeMALISX2`, then `vkCmdSetIndexRangeMALISX2` (malisx2 0.7.1 and later), and with neither uses `vkCmdDrawIndexed` alone.
`GLIDEN64_VULKAN_NO_INDEX_RANGE=1` turns both off.

## Checked
- 48 N64 games start and run 1500 frames or more on arm64 (QEMU) or the PC.
- 16 N64 games, 2400 frames each with buttons pressed, and 5 PS1 games: no crash. Conker and others compared by eye with angrylion (exact, by software).
- *Fast* against *Balanced*, 16 games for up to 9000 frames with pauses, a picture every 150 frames: under 1 % of the pixels differ in all of them. That
  run found Conker's pause screen all white and Paper Mario's kerbs with the wrong textures; both are fixed. Earlier, Star Fox 64
  showed a strip of noise at the edge of a menu in *Balanced* only. Deeper into the games nothing has been compared.
- Reference pictures identical on both ways of drawing; the link tests pass on x86_64 and on arm64 (QEMU).
- `n64gl`: 16 games, 900 frames each, on Mesa's GL ES 3.2; by eye the same as `n64vk`. GL ES 2 alone was not tried.
- llvmpipe crashes in 16-bit shader arithmetic of `n64gl`; the test host raises the precision there, the core does not.
- *Keep Full Speed* on a made-up device 12 times slower than the PC, speed without and with: Ocarina 33 to 49 %, Smash 46 to 65, Majora 37 to 52,
  Paper Mario 59 to 77; Conker, Banjo, Donkey Kong 64, Perfect Dark and Turok 2 gain next to nothing. Pictures a second go down (Smash 26 to 16).
- llvmpipe (Mesa 25) drops large triangles close to the camera in Ocarina of Time, Donkey Kong 64 and Castlevania. SwiftShader and angrylion draw them: it is that driver.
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
1. **Recompiled code first**: it is over half of the time. A list of timing steps per game was measured: our default costs about the least already.
2. **Graphics on another thread**: for ten games so far. A list is read by a second thread while the game goes on, and the game is told of its end
   8.5 ms of its own time later, on whatever machine and with a thread or without. Memory and sound are the same to the bit either way (48 games, 5000 frames),
   with saved states and linked too. The pictures are not in every game: Banjo-Kazooie and Diddy Kong Racing move vertices while they are drawn, and in
   Banjo-Tooie, Donkey Kong 64, Conker and Perfect Dark pictures turned up that are not there otherwise. So a game has it only if none did in 2400 frames, not even with every
   list read at the last moment there is (`PTVK_TEST_LATE`), it draws as many pictures a second as before, and it is faster: 007 The World Is Not Enough, All Star
   Tennis 99, Bomberman 64: The Second Attack, Bomberman Hero, Earthworm Jim 3D, FIFA 98, Majora's Mask, Pokemon Stadium, Shadowgate 64 and Yoshi's Story, 5 to 18 % less time on the PC.
   Only the Vulkan layer on another thread would change no picture, and there is little in it: under 1 % of the time, and Conker has 58 draws a frame.
3. **Profile-guided builds**: tried on arm64 with 48 games (`tools/pgo_n64.sh <folder of games>`, then `PTVK_PGO=use`), and not the default: 1 to 2 % more
   instructions, not fewer (Donkey Kong 64 12 %), and a few bytes of the N64's memory differ in 14 of the 48. What it may gain in the processor's caches
   only a console can tell.

Processor instructions on arm64 (QEMU, 1000 frames, drawing nothing), after against before the microcode fix: Nightmare Creatures -58 %, Legacy of Darkness
-53, Castlevania -48, Donkey Kong 64 -46, Pokemon Stadium -43, Shadow Man -18, Mario Party -14. Handing over the picture without a copy: -2 to -5 % in
six other games. Instructions are not time: only a console tells how much faster it is.

Tried and left out: link-time optimization. 1 to 2 % faster on the PC, and it changed 11 pictures of Super Smash Bros. in 1200 frames, the
same ones every time, where the ordinary build repeats itself exactly.
