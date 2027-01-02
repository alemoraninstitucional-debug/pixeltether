# Changelog

## v0.10.28 — 2027-01-02 (tested on PC, not run on a console)

The main loop draws only frames that differ from the one on the screen (ui/render.py FrameCanvas), and looks at a still screen less often (ui/runner.py Pace); the controls are read every 25 ms as before. Menu, on the PC: 7.5 -> 1.8 % of a core.

## n64gl-v1.6.6 — 2027-01-02 (tested on PC, not run on a console)

Fewer calls to the graphics driver. Drawings that follow each other with nothing changed between are sent as one, and texture units the game never used are left alone. Calls in a frame, with the real Mali driver emulated on the PC: Star Fox 64 553 to 237 (its drawings, 163 to 22), Banjo-Kazooie 244 to 189, Conker 283 to 228, GoldenEye 410 to 345. Pictures are the same in 19 games, eight of them Rare's. Light shaders for nearly all that is drawn (about 97 %), instead of the one that can do everything. The picture comes one frame sooner (about 17 ms) where the console has time to spare: it used to wait for the next frame even when the GPU was done. Measured on the PC from a button to the picture it changes: GoldenEye, Super Smash Bros. and Kirby 64. With a GPU too slow for it, all stays as it was. Not while slow frames are being evened out. *Even Out Slow Frames* delays the controls less: it starts one frame ahead, not two, and stops about two seconds after the heavy scene, not fifteen.

## n64vk-v1.6.6 — 2027-01-02 (tested on PC, not run on a console)

Light shaders for nearly all that is drawn: the heavy one that can do everything went from almost all drawings to 0 to 2 % in most games tested (Yoshi's Story 58 %). In eight games a few pixels differ. The picture comes one frame sooner (about 17 ms) where the console has time to spare: it used to wait for the next frame even when the GPU was done. Measured on the PC from a button to the picture it changes: GoldenEye. With a GPU too slow for it, all stays as it was. Not while slow frames are being evened out. *Even Out Slow Frames* delays the controls less: it starts one frame ahead, not two, and stops about two seconds after the heavy scene, not fifteen.

## psxvk-v1.6.6 — 2027-01-02 (tested on PC, not run on a console)

Less memory traffic for the GPU: in the games tested, what it loads for each submission fell from 0.73-1.58 MB to 0.12-0.20, and what it stores from 1.05-1.96 to 0.47-0.72 (worked out on the PC). The pictures are the same. The picture comes one frame sooner (about 17 ms) where the console has time to spare: it used to wait for the next frame even when the GPU was done. Measured on the PC from a button to the picture it changes: Tekken 3. With a GPU too slow for it, all stays as it was. Not while slow frames are being evened out. *Even Out Slow Frames* delays the controls less: it starts one frame ahead, not two, and stops about two seconds after the heavy scene, not fifteen.

## psxgl-v1.6.6 — 2027-01-02 (tested on PC, not run on a console)

No hitch from the second start on: the half second it stopped when new effects appeared is 0.06 to 0.07 s; starting takes about 0.4 s more (on the PC). The pictures are the same in six games. The picture comes one frame sooner (about 17 ms) where the console has time to spare: it used to wait for the next frame even when the GPU was done. Measured on the PC from a button to the picture it changes: Tekken 3. With a GPU too slow for it, all stays as it was. Not while slow frames are being evened out. *Even Out Slow Frames* delays the controls less: it starts one frame ahead, not two, and stops about two seconds after the heavy scene, not fifteen.

## n64vk-v1.6.5 — 2027-01-01 (tested on PC, not run on a console)

gli_r2c_copy_image and gli_fb_rdram_copy_valid with NEON, the same results as the plain code in 40000 random calls (tools/t_rdram_copy.sh). Simulated Cortex-A35 cycles of the main thread: Perfect Dark -41 %, Conker -15 %, four other games the same. The pixel format is told for each game (tools/t_two_games.sh).

## n64gl-v1.6.5 — 2027-01-01 (tested on PC, not run on a console)

gli_r2c_copy_image and gli_fb_rdram_copy_valid with NEON, the same results as the plain code in 40000 random calls (tools/t_rdram_copy.sh). Simulated Cortex-A35 cycles of the main thread: Perfect Dark -41 %, Conker -15 %, four other games the same. The pixel format is told for each game (tools/t_two_games.sh).

## psxvk-v1.6.5 — 2027-01-01 (tested on PC, not run on a console)

Reads of the timers and of GPUSTAT skip read_io, and a timer that only counts on is not looked at twice. Six games: the same pictures, sound and memory. Simulated Cortex-A35 cycles of the main thread: Castlevania -19 %, Crash Team Racing -17, Gran Turismo -14, Tekken 3 the same. The pixel format is told for each game (tools/t_two_games.sh).

## psxgl-v1.6.5 — 2027-01-01 (tested on PC, not run on a console)

Reads of the timers and of GPUSTAT skip read_io, and a timer that only counts on is not looked at twice. Six games: the same pictures, sound and memory. Simulated Cortex-A35 cycles of the main thread: Castlevania -19 %, Crash Team Racing -17, Gran Turismo -14, Tekken 3 the same. The pixel format is told for each game (tools/t_two_games.sh).

## android-v0.4.30 — 2027-01-01 (tested on PC and on an Android emulator, not on a real phone)

The second N64 or PS1 game opened without ending the app was yellow and stretched: the core told the pixel format only once, and the app forgets it with each game. It is told for each game now, on Vulkan and on OpenGL. New test: tests/ptvk/two_games.c fails with the four former cores and passes with the new ones.

## android-v0.4.29 — 2027-01-01 (tested on PC and, against GitHub, on an Android emulator; not on a real phone)

The app said it was up to date: it read the first 30 releases, and GitHub puts one day's releases in order of name, so 0.4.28 was 32nd. The newest is found by its android-v tag now.

## n64gl-v1.6.4 — 2027-01-01 (tested on PC, not run on a console)

On GPUs without OpenGL ES 3.2 and buffer storage (Mesa's Panfrost: ES 3.1) objects with fog could be black: the vertex colour array was off where the combiner does not use it, but fog reads its alpha.
Ten games draw the same as 1.6.3 on ES 3.2, and the same on 3.1 as on 3.2 (Diddy Kong Racing did not). Both linked consoles need 1.6.4 on such GPUs.

## android-v0.4.28 — 2027-01-01 (tested on PC and on an Android emulator, not on a real phone)

N64 plays on the phone, alone or as a player of its own room. N64 and PS1 draw with the GPU: Vulkan and OpenGL ES cores inside, with Settings > Graphics (Automatic / Vulkan / OpenGL).
Automatic runs ptvk_probe once per app and system version. A start with Vulkan that ends the app is remembered, and the next one uses OpenGL.
N64: on-screen stick and C buttons, gamepad sticks, .zip games, the direct memory window on Android 11+. N64 and PS1 pictures fill the space, filtered.
Shared with the consoles (n64gl-v1.6.4): GLideN64 without buffer storage or OpenGL ES 3.2 left the vertex colour array off where the combiner does not use it, but fog reads its alpha: black objects.
vk_device.c asks for extended dynamic state 3 and fragment shader interlock only where the driver lists them.

## v0.10.27 — 2027-01-01 (tested on PC, not run on a console)

Install screen and README: SP Kit 1.1.4 does not need PixelTether first; after adding cores, its "Instalar marcos" again. ptvk_probe also says the driver's build. Documents up to date.

## n64vk-v1.6.4 — 2027-01-01 (tested on PC, not run on a console)

ptvk_probe reads the GNU build id of the library that vkCmdDraw is in (driverVersion if it has none); it goes into what linked N64 consoles compare and into the record of failed starts.
SP Kit 1.1.4 can change its driver and keep the file's name. malisx2 0.8.1 (build ebed737b) keeps the identity it had, so 1.6.0 to 1.6.3 still link with it; other drivers need 1.6.4 on both.

## psxvk-v1.6.4 — 2027-01-01 (tested on PC, not run on a console)

The record of failed starts tells drivers apart by their build, as in n64vk-v1.6.4. Emulation and link unchanged.

## psxgl-v1.6.3 — 2027-01-01 (1.6.2 was a test build, never published. Tested on PC and, under QEMU, with muOS's own Pickles and RetroArch; then run on an RG34XX-SP: its owner reports much better emulation, no input lag, no figures)

Mali's driver makes a buffer bound as SSBO uncached for the CPU, for good (kbase flags 0x280f): the frontend took ~45 ms to read a 640x480 picture. The shader writes one buffer and the GPU copies it to another, GL_DYNAMIC_DRAW and never an SSBO (0x300f).
The first pictures' reading is timed: below 250 MB/s the core goes on without the compute shader. Test: PTVK_TEST_MEMORY=50.
ptvk_ahead.h: time inside the frontend's sound and picture callbacks is not our work; it kept games 2-3 frames ahead for nothing. ptvk_trace.h: a detailed log with Write Logs on.

## n64gl-v1.6.3 — 2027-01-01 (tested on PC and, under QEMU, with muOS's own Pickles and RetroArch; then run on an RG34XX-SP, as psxgl-v1.6.3)

The same as psxgl-v1.6.3. And SDL in RetroArch put its SIGSEGV handler over the dynarec's after the game was loaded, and ended the program at the first N64 register access: ours goes back before each frame (1.6.0 and 1.6.1 had it too).

## psxvk-v1.6.3 — 2027-01-01 (tested on PC; then run on an RG34XX-SP, as psxgl-v1.6.3)

Frames ahead, the log and the fault handlers as in psxgl-v1.6.3; link core: the copy of the last picture no longer goes past its end when its left edge was cut. Emulation unchanged.

## n64vk-v1.6.3 — 2027-01-01 (tested on PC; then run on an RG34XX-SP, as psxgl-v1.6.3)

As psxvk-v1.6.3, and the SIGSEGV handler put back in RetroArch as in n64gl-v1.6.3. Emulation unchanged.

## psxgl-v1.6.1 — 2027-01-01 (tested on PC and, under QEMU, with the RG34XX-SP's Mali driver; not run on a console)

1.6.0 crashed the frontend on a RG34XX-SP: the link core asks for the save memory each frame, which took the OpenGL context from the thread that makes frames ahead; the refusal
was taken for a lost context and everything was made again, on both threads. Those calls no longer want the context, and a context in use elsewhere is waited for. Test: tools/t_gl_threads.sh.
Mali's driver waits for the GPU in glReadPixels into a buffer and at the next framebuffer: a compute shader copies the picture instead, from VRAM itself (one pass less). OpenGL ES 3.0 reads it once it is there.
Programs are kept between starts, batches' are made before the first one. The record of failed starts begins afresh.

## n64gl-v1.6.1 — 2027-01-01 (tested on PC and, under QEMU, with the RG34XX-SP's Mali driver; not run on a console)

The same as psxgl-v1.6.1 but for VRAM (some waiting for the GPU is left: it draws in several framebuffers). Link core: the copy of the last picture went past its end by as much as its left edge had been cut (a crash where the buffer ends with a page).

## v0.10.26 — 2027-01-01 (tested on PC, not run on a console)

Cores > Restore original cores: "Remove the Vulkan driver" (with the Vulkan cores this app installed and all they came with) and "Uninstall PixelTether
cores". Only what this app installed, never SP Kit's; nothing changes while muOS still assigns one of those cores. Works after app updates too.

## v0.10.25 — 2027-01-01 (tested on PC, not run on a console)

With a Vulkan driver the app also offers, installs and updates the OpenGL cores (N64, PS1): the update check used to leave them out. Vulkan stays the default.
A Vulkan driver (malisx2 0.8.1, MIT) is offered where no installed one draws and the console has what it needs (kbase 11.7+, Mali v7 or v9, glibc 2.34,
64-bit); kept only if it draws right, in the app's own folders. See docs/VULKAN-DRIVER.md.

## n64vk-v1.6.1 — 2027-01-01 (tested on PC and under QEMU, not run on a console)

The search for a driver also tries each one registered in icd.d, any version of SP Kit's, and the one the app brings. Emulation unchanged: links with 1.6.0.

## psxvk-v1.6.1 — 2027-01-01 (tested on PC and under QEMU, not run on a console)

The search for a driver also tries each one registered in icd.d, any version of SP Kit's, and the one the app brings. Emulation unchanged: links with 1.6.0.

## v0.10.24 — 2027-01-01 (tested on PC and under QEMU, not run on a console)

A core's manifest may have a "title": the name shown in the frontend's lists. The label stays as the key of muOS's entry, so choices by folder are kept.

## n64gl-v1.6.0 — 2027-01-01 (tested on PC and under QEMU, not run on a console)

ptvk_gl.h: an EGL context of our own, pictures read back with a fence and shown when done, run ahead on a thread (ptvk_ahead.h), a lost context made again,
the frontend's context put back around each call to it. Falls back to the frontend's context, then to the processor. 16 games, 900 frames: same pictures and RAM as in the frontend's context.
N64 fixes: see n64vk-v1.6.0.

## n64vk-v1.6.0 — 2027-01-01 (tested on PC and under QEMU, not run on a console)

PI: a cartridge the database does not know gets the odd addresses it asks for (a Super Mario 64 hack froze after the intro).
Saved states have the way of the SI transfer under way, in unused bits of SI_STATUS: without it a link begun during one drifted apart (Mario Kart 64, 1 in 3; then none in 17).
The link identity says so ("/t2"): 1.6.0 does not link with earlier versions, and says why.

## psxgl-v1.6.0 — 2027-01-01 (tested on PC and under QEMU, not run on a console)

The same context of our own as n64gl. 5 games, 1500 frames: same pictures and RAM.

## psxvk-v1.6.0 — 2027-01-01 (tested on PC and under QEMU, not run on a console)

Name in the lists of cores. Nothing else changes.

## v0.10.23 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

PS1 converges on SwanStation: psxvk and psxgl (new) are link cores over one emulator object that draws with Vulkan, OpenGL ES or the
processor and links across the three: what is read back from the picture comes from the software renderer on all of them. psx (PCSX-ReARMed) and n64
(Mupen64Plus-Next) are retired: corecatalog.RETIRED and the "retired" list of updates.json. cores install removes a retired core once a successor is installed
(files, frontend entries, defaults, the app's copy), copies its .srm files, and keeps it while muOS still assigns it. A core whose library name
changed gets its saves copied as well. DriverScreen shows what wifi_driver.py writes to driver-progress.json.
All cores: option pixeltether_logs ("PixelTether: Write Logs"), off: pt_linkinfo.h writes no file (next to the game, in the state directory, divergence dumps).
PS1: the largest picture is 576 lines (was 512: PAL games with 536, as Tekken 3, went over it). ptlock: a pointer freed unset when the link broke during the greeting.
Link cores: pt_policy.h (nothing but playing while linked: states, reset, cheats, other speeds), L2 fast forward without the frontend's help.

## psxvk-v1.5.0 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

Link play (it was for one console), also with psxgl. See v0.10.23.
Less CPU: cpu_idle.c (a loop that waits is proven to repeat and skipped to the next event), voices that are off are left out, unchanged pictures are handed
over as NULL, pictures come as BGRA. Same state, RAM and sound as before (5 games, 12000 frames; ARM under QEMU, 1500).

## psxgl-v1.5.0 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

First release: PS1 for consoles without a Vulkan driver. See v0.10.23.

## gpsp-v2.3.14 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

L2 fast forward in Pickles; while linked only playing is possible, in Pickles too.

## gambatte-v1.4.1 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

As gpsp-v2.3.14.

## nes-v1.5.0 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

As gpsp-v2.3.14.

## snes-v1.5.0 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

As gpsp-v2.3.14.

## neogeo-v1.5.0 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

As gpsp-v2.3.14.

## n64vk-v1.5.0 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

While linked only playing is possible, in Pickles too. The emulator is that of 1.4.2.

## n64gl-v1.5.0 — 2026-12-31 (tested on PC and under QEMU, not run on a console)

As n64vk-v1.5.0.

## android-v0.4.27 — 2026-12-31 (built and unit-tested on PC, not run on a phone)

PS1 is psxgl (SwanStation, drawing with the processor) in place of PCSX-ReARMed. gpSP 2.3.14, Gambatte 1.4.1, NES and SNES 1.5.0.

## android-v0.4.26 — 2026-12-31 (built and unit-tested on PC, not run on a phone)

The N64 room says which N64 cores link with each other. Everything inside (cores, Melee, room server) is as in 0.4.25; the N64 Vulkan and OpenGL cores
pass the phone room tests with that server as it is.

## n64vk-v1.4.2 — 2026-12-31 (N64 Vulkan; run on an RG34XX-SP, not on an RK3326)

First release: see v0.10.22.

## n64gl-v1.4.2 — 2026-12-31 (N64 OpenGL ES; tested on PC only)

First release: the emulator of n64vk for consoles without a Vulkan driver. See v0.10.22.

## psxvk-v1.0.1 — 2026-12-31 (PS1 Vulkan, solo; tested on PC only)

First release: see v0.10.22.

## v0.10.22 — 2026-12-31 (N64 Vulkan run on an RG34XX-SP; the last fixes, N64 OpenGL and PS1 Vulkan tested on PC only)

Two Vulkan cores: N64 (n64vk: parallel-n64 with GLideN64 on Vulkan, solo and link) and PS1 (psxvk: SwanStation). src/ptvk finds
a driver in a separate process, draws on the frontend's device or on its own, and steps down by itself when a driver fails twice in
a row. Options of our own: Picture or Speed (N64) and a speed report. The link core also compares the GPU: pictures copied to the N64's
memory differ between GPUs. The app (0.10.21) offers these cores only where a Vulkan driver works. See docs/VULKAN-CORES.md.
n64gl: the same N64 emulator on OpenGL ES for consoles without a Vulkan driver; in Fast the two link with each other in most games. N64: newer
recompiler (mupen64plus-core-dento), pictures already on screen are not sent again, "Keep Full Speed" for devices that fall behind. Seven games
(Donkey Kong 64, both Castlevanias, Pokemon Stadium, Nightmare Creatures, Mario Party, Shadow Man) no longer have their graphics microcode interpreted: 14 to
58 % fewer processor instructions.
First speed report from a console: the GPU was the limit, and the core stood waiting for it. Pictures are now shown when they are done instead of waited for on the
next call; Fast draws at 480x360, Fastest (new) at 320x240. The speed report is written next to the game.
Second report: 95 to 100 % speed in most scenes, but Conker 84 % with 14.6 ms of work a frame of the 16.7 there are. The work comes in lumps and a late frame was
lost for good. "Even Out Slow Frames" (new, on): while there are slow frames the emulator runs two or three frames ahead on a thread of its own. Legacy of
Darkness no longer waits for the GPU at every picture.
Third console test: no visual defects, and the picture did not reach the top and bottom of a 3:2 screen. "Fill the Height" (new, on; n64vk on a device of its
own) leaves out the black border a game draws around its picture. Our own device now comes first. Fixed: Bomberman 64's opening, and pictures missing in Rayman 2,
Donald Duck and Castlevania in Fast. Faster, with the N64's memory and sound the same to the bit: audio mixing with NEON, fewer checks of code already checked
(Conker 3 % fewer instructions), quicker copies (Carmageddon 15 %, Ocarina 11 %, Shadow Man 10 %). Ten games have their lists drawn by another core while the game
goes on (5 to 18 % less time on the PC, the same pictures): only those where that changes nothing. Worms Armageddon and Mission: Impossible run at a better step.
Then for the RK3326, whose second cache (256 KB) does not hold a game's translated code: that code is 10 to 12 % shorter (addresses already known to
be aligned are not tested again, one branch for alignment and mapping, 64-bit write backs in two instructions, which was meant to be there and never matched),
and the jumps of Conker's Bad Fur Day stay linked when it changes its TLB. In a simulation of those caches: Conker 13 % less time, Banjo-Kazooie, Donkey Kong 64
and Ocarina 3 to 4 %. Same memory and sound in 48 games. The speed report shows what the processor counts (cycles, instructions, fetches from RAM) where the kernel lets it.
All of it measured on a PC and under QEMU only.
Heavy games (measured on PC and in a simulator, not on a console yet): a draw sends the GPU only the vertices it uses, a quarter to a half of those sent before in
the heaviest; the values of a draw are no longer read back from memory the GPU shares, which Mali does not cache; malisx2 from 0.7.1 on is told each draw's index
range instead of reading it back, and every other driver is used as before. Texture and palette loads, screen fills and system register moves cost the processor
less. Same pictures to the pixel in 11 games on Vulkan and 7 on OpenGL. Battle for Naboo and Rogue Squadron draw through GLideN64 and no longer depend on the clock.
Seventh console test, at 1416 MHz in Fastest: Conker 96 to 97 % with its slow starts counted, Mario Kart 64, Majora's Mask and Perfect Dark 98 %, Kirby 64 99 %. Fixed after it: Kirby 64's
map of a level was black in Fast and Fastest (it still is while linked); pieces of ground and sky missing, black, in Kirby 64 and Banjo-Tooie, where a driver drops what is cut
right on the edge of the picture (seen with the PC's driver). Pictures copied into the N64's memory no longer read what they overwrite. 0.10.21 was a test build, not released.

## v0.10.20 — 2026-12-30 (tested on PC, not run on a console)

Core updater. updates.json in the repository lists the newest app and the newest release of each core (link, size, sha256,
manifest); the app reads that one 13 KB file instead of the whole release list (1.3 MB, API limits), which is kept only as a
fallback. "Install and update cores" now looks there too: it offers the cores the app does not carry (NES, SNES, N64, Neo
Geo, PS1) and newer versions, downloads and installs them in one go, and says so when it cannot (before, it silently
installed only gpSP and Gambatte). One failed download no longer cancels the others. An app update keeps the downloaded
cores (it used to drop them) and asks to reinstall cores only when a core version changed. App releases no longer repeat the
core zips; publish_core.sh / publish_release.sh update the catalog. Cores unchanged (gpSP 2.3.13, Gambatte 1.4.0).

## v0.10.19 — 2026-12-29 (tested on PC, not run on a console)

muOS 2612 (RG34XX-SP) and cores that vanish after a reboot. cores.persistence() works out where the cores folder really
is (symlinks, tmpfs/ramfs, RAM disk, overlay upperdir); a folder in memory is replaced by the permanent MUOS/port/core
only when that muOS links it at boot (checked in its own scripts), else nothing is installed or assigned
(msg.core_dir_not_persistent). At start the app says when an installed core is missing and offers Repair. Launcher works
without stage.sh; 2612 controller maps, muxretro path and one-JSON-per-system definitions (a leftover 2606 core.json is
ignored). Uninstall takes only our entries out of muOS's definitions and is refused while muOS still assigns the core.
Governor, control and content profiles are never written. Install screen and README: cores first, then SP Kit overlays.
Cores unchanged (gpSP 2.3.13, Gambatte 1.4.0). Evidence: backend 1286, UI 463, core batteries (Gambatte 330 x 5 builds, gpSP
100 cycles x 4, mixed versions; t_mixver.sh expected a fixed 0.8.2 label, now any version). The packaged app on a
copy-on-write layer over the real RG34XX-SP 2612 image: install, simulated reboot, repair, update, uninstall, hashes of
.gov/.con/.rac, info/content, device/config and stock definitions identical; and over a real R36S 2606.0 port image with
its own boot linker.

## v0.10.18 — 2026-12-18 (pre-release, AI-generated, tested on PC)

Melee (PortMaster port, EXPERIMENTAL): patch manager under Cores (find the port, list the disc by name only, apply /
re-apply / remove the `melee-vX.Y.Z` patch release, `Melee.sh` hook, original kept as melee.aarch64.orig), pre-launch
menu (mode, screen format, controls, sticks, triggers, volume, performance, 8 s auto-start; link mode points to the
port's own lobby). Generic Game room in pt_host (inputs only, up to 4 players) with desync notices to the players.
Cores unchanged (gpSP 2.3.13, Gambatte 1.4.0). Evidence: backend 1270, UI 459, room suite 47 results (45 PASS, untrusted
core refused as designed, relisten OK), packaging check. Repair for cores without their handheld options was already in
v0.10.17.

## android-v0.4.25 — 2026-12-18 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Game room system in CREATE ROOM; Super Smash Bros. Melee on the phone (EXPERIMENTAL): disc via SAF (header check only),
GameCube on-screen / physical pad, GPU always. libmelee.so now ships INSIDE the APK as a jniLib (arm64-v8a, loaded by
name through SDLActivity; the writable-folder loading path is gone), +12 MB. Lint: room snapshot receiver registered
NOT_EXPORTED. Evidence: unit tests 17, lint 0 errors, release-signed APK (apksigner), libmelee.so byte-checked in the APK.

## melee-v1.0.0 — 2026-12-18 (patch release for the PortMaster Melee port, EXPERIMENTAL, pre-release, AI-generated, not run on hardware)

First patch release: PixelTether build of melee.aarch64 for portmaster-20261022-f95da42 (sources: Melee port commit
90bdaf9): options module (pad processing, dead zone, rumble, volume), adaptive screen format (EXPERIMENTAL), Game room
transport (up to 4 consoles through the phone), one portable math library and a simulation independent of render timing.
Needs the PortMaster port and the user's own disc; no game data. Evidence: host tests 39/39 (render-stall test with a
real disc on PC), Android and PortMaster builds, PortMaster package test 34, app-side check of the real zip (manifest in
the notes, verify_zip, min_app, apply / remove on a fake PortMaster folder).

## n64-v1.4.1 — 2026-12-18 (core release, EXPERIMENTAL, pre-release, AI-generated, not run on hardware)

Pinned Mupen64Plus-Next 8623e49 rebuilt with platform=arm64_cortex_a53_gles3 WITH_DYNAREC=aarch64 HAVE_LTCG=1 (muOS
H700 recipe, MustardOS/roux), asm_defines generated before LTO; library_version unchanged. Evidence: arm64 build, loads
under qemu with the same identity.

## v0.10.17 — 2026-12-18 (pre-release, AI-generated, tested on PC)

cores.RA_CORE_OPTS: <config>/<library_name>/<library_name>.opt for the link cores, from MustardOS/internal
share/info/config (Mupen64Plus-Next: 43screensize 320x240, ThreadedRenderer, dynamic_recompiler, HLE RSP, FrameDuping...;
PCSX-ReARMed speed values without the keys the link core forces; FBNeo audio), missing keys only, undone on uninstall.
Field: N64 link core very slow on an RG34XXSP. Cores unchanged. Evidence: backend 1226.

## android-v0.4.24 — 2026-12-17 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

CREATE ROOM redesigned (system tiles, name plate, option tiles, lobby slots); rooms for GB/GBC (serial relay), PS1
(lockstep) and N64 (relay host only); PS1 local play (PCSX-ReARMed e18c5746, pad layout, BIOS picker, JIT fallback to
interpreter); Neo Geo download skips releases without Android files. Evidence: room / lock suites, APK build, emulator
screenshots.

## v0.10.16 — 2026-12-17 (pre-release, AI-generated, tested on PC)

Start-up splash (ui/splash.py). Core installer: pinned stock emulator per link core (<id>_pixeltether_stock.so,
manifest stock_so / files[arch].stock, installed / verified / uninstalled with the core). gpSP unchanged. Evidence:
backend 1221, UI 396.

## gambatte-v1.4.0 — 2026-12-17 (core release for PixelTether 0.10.x, pre-release, AI-generated, not run on hardware)

pt_host serial relay room mode (peer_kind android_host), direct link unchanged. Evidence: room_serial, t_gambatte 330.

## nes-v1.4.0 — 2026-12-17 (core release, pre-release, AI-generated, not run on hardware)

Pinned FCEUmm fb919fb. Evidence: t_lock.

## snes-v1.4.0 — 2026-12-17 (core release, pre-release, AI-generated, not run on hardware)

Pinned Snes9x 204ea1c. Evidence: t_lock.

## neogeo-v1.4.0 — 2026-12-17 (core release, pre-release, AI-generated, not run on hardware)

Pinned FBNeo 7d4e059; Android files again (PT_NEO_ANDROID=1). Evidence: build.

## psx-v1.4.0 — 2026-12-17 (core release, pre-release, AI-generated, not run on hardware)

New: PCSX-ReARMed e18c5746 lockstep, 2 players, dynarec in the identity. Evidence: t_lock psx.

## n64-v1.4.0 — 2026-12-17 (core release, EXPERIMENTAL, pre-release, AI-generated, not run on hardware)

New: Mupen64Plus-Next 8623e49 lockstep, aarch64 only, 4 players in phone rooms. Evidence: t_lock n64 (x86_64, software RDP).

## android-v0.4.23 — 2026-12-17 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Multi-system rooms (pt_host PTH_KIND_LOCKSTEP): CREATE ROOM system picker (GBA / NES / SNES / Neo Geo; GB/GBC, PS1,
N64 coming soon), per-system caps, phone plays in its own lockstep room as a loopback player (pth_host_local_key,
127.0.0.1 only, static @pixeltether-link), Search room joins console rooms (PixelTether-*); grid v2 (2 / 3 columns, console-style menus). Evidence: room suite
(room_lockstep incl. localkey), lock suite (lock_room), APK build, emulator screenshots of the room page.

## v0.10.15 — 2026-12-17 (pre-release, AI-generated, tested on PC)

net_dhcp: one-lease DHCP (guest address only, room interface only) while a console hosts its own AP room, so a phone
can join it like a console; linkd starts / stops it around the hosted session. Lockstep cores 1.3.0. gpSP / Gambatte
unchanged. Evidence: backend suite (1211 + test_net_dhcp), veth + udhcpc end-to-end lease.

## nes-v1.3.0 — 2026-12-17 (core release for PixelTether 0.10.x, pre-release, AI-generated, not run on hardware)

ptlock room mode (peer_kind android_host -> pth_client lockstep room, N players) chosen automatically; peer mode wire
unchanged; options applied before the host state. Evidence: PC (t_lock incl. lock_room, arm64 peer under qemu).

## snes-v1.3.0 — 2026-12-17 (core release for PixelTether 0.10.x, pre-release, AI-generated, not run on hardware)

Same ptlock 1.3.0 as nes-v1.3.0. Evidence: PC (t_lock).

## neogeo-v1.3.0 — 2026-12-17 (core release for PixelTether 0.10.x, pre-release, AI-generated, not run on hardware)

Same ptlock 1.3.0 as nes-v1.3.0 (no free Neo Geo test content: BIOS notice checked only). Evidence: PC build.

## android-v0.4.22 — 2026-12-17 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

TileGrid (columns from width) for home, multiplayer, play, settings and the in-game menus; Search room asks
ACCESS_FINE_LOCATION (getScanResults needs it on 13+), Location / Wi-Fi off messages, 8 s scan timeout; Link with a
console tile hidden. Same gpSP 2.3.13, room server unchanged. Evidence: APK build (lint clean), Android emulator
screenshots 1080x2400, 2400x1080, 1024x768, 768x1024 and D-pad navigation.

## android-v0.4.21 — 2026-12-12 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

server.c PTH_AUTO_DELAY_MAX 4 (was 6 since 0.4.17): the phone measured rtt 108 / jitter 69 ms for an RG353V whose
transcripts were 23-33 ms late (p95 ~55 ms). Same gpSP 2.3.13. Evidence: room suite, APK build.

## android-v0.4.20 — 2026-12-12 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

server.c compute_adaptive_delay budget rtt/2 + 1.25 x jitter + 2 ms (was 2 x jitter). Same gpSP 2.3.13. Evidence:
room suite, APK build.

## v0.10.14 — 2026-12-12 (pre-release, AI-generated, being tested on real consoles)

wifi_driver_swap: mac80211 beacon_loss_count 30 / probe_wait_ms 1500 / max_probe_tries 10 / max_nullfunc_tries 10
while a downloaded driver is loaded (previous values kept and restored); field: CTRL-EVENT-BEACON-LOSS -> reason 4
reconnects (5-7 s). linkd RoomGoneWatch: ping the phone every 5 s, 20 s without answer ends the link (giveup).
net_wfd: one fresh scan + retry when a phone room refuses the key. linkd waits up to 20 s for NetworkManager before
the restore when the link used it. Cores unchanged (no gpSP / Gambatte release). Evidence: PC suites, field logs.

## android-v0.4.19 — 2026-12-12 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

pt_host: pth_host_solo (query / pause / speed 1-4, no audio above 1 / retro_reset) and pth_host_solo_state
(retro_serialize to a file, between frames), allowed only while the phone's slot is the only active one (no C_PLAY
console, no rejoin); reset to normal when someone joins. GameActivity: fast-forward icon, menu Pause / Save state /
Load state / Reset; Controls: shortcuts HK_FF / HK_SAVE / HK_LOAD. Bundles gpSP 2.3.13 + twins 2.3.12..2.0.0.
Evidence: room_local (explicit and paced) solo checks, room suite, APK build.

## gpsp-v2.3.13 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.13 (PT_APP_VERSION only).

## gambatte-v1.3.14 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.13 (PT_GB_APP_VERSION only).

## v0.10.13 — 2026-12-12 (pre-release, AI-generated, being tested on real consoles)

net_wfd._country_for_join: broker.room_country (scan dump Country IE of the room's SSID) set with iw reg set before
the join whenever the domain differs (journal "regdomain" -> 00 at the end); field cause: cfg80211
REG_ENFORCE_GRACE_MS 60 s after the phone's SV country IE made the 80 MHz channel invalid (rtw88 obeys cfg80211).
UI: Wi-Fi entry loads the driver when the start-up status is unknown; leaving Wi-Fi marks the driver inactive at
once. wifi_driver gates for newer catalog entries (needs_app, dt_any, kallsyms_present/absent; old apps see a
suffixed "kernel"); 8 Realtek vendor USB packages (morrownr, CONFIG_POWER_SAVING=n, rtw_usb_rxagg_mode=0) for
dArkOS RK3326 4.4.189 rg351 / odroidgoA (NL80211_TESTMODE differs); ids from the modules' alias tables; ambiguous
ids dropped. sysreport: NM / wpa_supplicant journal. Evidence: PC suites, field logs (RG353V).

## android-v0.4.18 — 2026-12-12 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Bundles gpSP 2.3.12 + twins 2.3.11..2.0.0. Evidence: APK build.

## gpsp-v2.3.12 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.12 (PT_APP_VERSION only).

## gambatte-v1.3.13 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.12 (PT_GB_APP_VERSION only).

## v0.10.12 — 2026-12-12 (pre-release, AI-generated, being tested on real consoles)

backend/wifi_driver.py: catalog (backend/wifi_drivers.json, refreshed from drivers/catalog.json at each update
check) of driver packages per firmware/SoC/kernel release+vermagic/chip (SDIO+USB ids) with SHA-256 per file; the
app picks the match, downloads it to conf/wifi-drivers/ on one yes, loads it on entering Wi-Fi (broker op
wifi_driver_swap: rmmod the loaded vendor module, insmod, firmware_class.path in /tmp), releases it on leaving Wi-Fi
or at the link end (marker + holder pid; crash recovery at app start). 13 rtw88 packages for dArkOS RK3566 5.10.226
(lwfinger/rtw88 f1dd7c3 + compat.h, Module.symvers checked); RTL8821CS hand-tested on an RG353V (refreshes lost
269-307 -> 23-26 per 600 frames). Evidence: PC suites (fake sysfs/insmod/catalog), one manual hardware run.

## android-v0.4.17 — 2026-12-12 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

server.c PTH_AUTO_DELAY_MAX 6 (was 4) for the adaptive and the fixed delay. room_local --vsync + netem: 30+-25 ms
57 -> 60 fps, slot 60-90 ms 32 -> 46 fps. Clients since gpSP 2.0.0 accept delays up to 8. Bundles the same gpSP
2.3.11 build as 0.4.16. Evidence: room suite, APK build.

## android-v0.4.16 — 2026-12-12 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Room log shared as a file (cache/share, FileProvider); server keeps link-resync.rec for a game with >= 3 resyncs and
"share recording" sends both. Bundles gpSP 2.3.11 + twins 2.3.10..2.0.0. Evidence: room suite, APK build.

## gpsp-v2.3.11 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.11 (PT_APP_VERSION only).

## gambatte-v1.3.12 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.11 (PT_GB_APP_VERSION only).

## v0.10.11 — 2026-12-12 (pre-release, AI-generated, being tested on real consoles)

net_profile: power_save off (journaled) also on every interface of the same phy80211 (RG353V: p2p0 kept power saving
on; 79 ms rtt / 75 ms jitter vs 16 ms on an RG34XXSP with the same rtl8821cs). sysreport: built-in driver module
parameters (/sys/module/<driver without rtl>). Bundles gpSP 2.3.11, Gambatte 1.3.12. Evidence: PC suites.

## android-v0.4.15 — 2026-12-12 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Bundles gpSP 2.3.10 (3-4 player Multi-Play timing) + twins 2.3.9..2.0.0; includes 0.4.14. Evidence: APK build.

## gpsp-v2.3.10 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

twin_link: Multi-Play transfer duration = 2 units regardless of the GBA count (was units x count). Field 3-player
Four Swords recording replayed (room_replay, PT_NOCMP) with the duration varied: parent joined its lobby at <= 2.75
units (1939/3668 packets), never at 3 or 4 (0/1706). 2-player unchanged.

## gambatte-v1.3.11 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.10 (PT_GB_APP_VERSION only).

## v0.10.10 — 2026-12-12 (pre-release, AI-generated, being tested on real consoles)

Bundles gpSP 2.3.10 (3-4 player Multi-Play timing), Gambatte 1.3.11. Evidence: PC suites.

## android-v0.4.14 — 2026-12-12 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

GameActivity: join requests (RoomState.asks) answered in the game screen while paused; a toast while playing.
MainActivity drops its dialog when the request was answered elsewhere. Bundles the same gpSP 2.3.9 build as 0.4.13.
Evidence: APK build.

## android-v0.4.13 — 2026-12-12 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Bundles gpSP 2.3.9 + twins 2.3.8..2.0.0. Evidence: APK build.

## gpsp-v2.3.9 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

phone_room.c: a missing transcript is waited for up to PR_TX_WAIT_MS (8) with pth_client_poll(1) before
PHONE_STEP_STALL; log adds waited= and a "phone room timing" line per 600 frames. room_local --vsync (frontend-like 60 Hz consoles) + netem: 52 -> 57 fps (D=2,
15+-15 ms), 60 fps at D=3.

## gambatte-v1.3.10 — 2026-12-12 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.9 (PT_GB_APP_VERSION only).

## v0.10.9 — 2026-12-12 (pre-release, AI-generated, being tested on real consoles)

net_profile: power_save off on every Wi-Fi link in every profile (journaled, restored); USB never touches Wi-Fi.
broker._nm_add_once: station connections get 802-11-wireless.powersave 2. sysreport: Wi-Fi driver
power/aggregation module parameters + iw get power_save (read-only). Turbo field test (power_save off) still slow:
not the whole cause. Field: rtl8821cs consoles at ~41 fps
in a phone room with power saving on; PC model with 100 ms bursts: 25 fps. Bundles gpSP 2.3.9, Gambatte 1.3.10.
Evidence: PC suites.

## android-v0.4.12 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

server.c: phone = Player 1 (slot 0), consoles in arrival order (user's choice); seats kept across a pause (seat_sid/seat_name recorded at start_game; seat_for gives a returning console
its old slot and reserves the others while rejoin). Field 3-GBA log: slots 0/1 swapped after a pause. Adaptive
shared delay on the phone (NativeHost.start delay 0; JNI no longer maps 0 to 2). Game sockets: IP_TOS 0xB8,
SO_PRIORITY 6, TCP_THIN_LINEAR_TIMEOUTS. PTU1 UDP side channel on the game port (PTH_CAP_UDP / PTH_UDP offer,
HKDF per-connection key, HMAC tags, seq replay window; inputs x32 / transcripts x8 repeated, 20 ms idle resend; TCP
copies kept; old peers TCP only). New room_udp test: UDP only, 30% loss both ways. Bundles gpSP 2.3.8 + twins 2.3.7..2.0.0. Evidence: room suite incl. new
room_local seats check (old server.c: 0<->2 swapped), APK build.

## gpsp-v2.3.8 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

pt_host client.c (phone room): PTU1 UDP side channel (PTH_CAP_UDP), IP_TOS 0xB8, SO_PRIORITY 6, TCP_THIN_LINEAR_TIMEOUTS.

## gambatte-v1.3.9 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.8 (PT_GB_APP_VERSION only).

## v0.10.8 — 2026-12-11 (pre-release, AI-generated, being tested on real consoles)

Bundles gpSP 2.3.8 (phone room packet priority), Gambatte 1.3.9. Evidence: PC suites.

## android-v0.4.11 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Bundles gpSP 2.3.7 + twins 2.3.6..2.0.0. Evidence: APK build.

## gpsp-v2.3.7 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.7 (PT_APP_VERSION only).

## gambatte-v1.3.8 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.7 (PT_GB_APP_VERSION only).

## v0.10.7 — 2026-12-11 (pre-release, AI-generated, being tested on real consoles)

net_hotspot.pause_muos_keepalive (setup_guest, muOS only): SIGSTOP /opt/muos/script/web/keepalive.sh (found by exact
cmdline path; broker PAUSABLE_SCRIPTS), journaled proc_cont resumes it. Field 0.10.6 log: supplicant socket gone
64 s after joining the phone room (keepalive: 3 x 20 s checks, then S02network.sh connect). Bundles gpSP 2.3.7,
Gambatte 1.3.8. Evidence: PC suites (test_muos_keepalive).

## android-v0.4.10 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

WifiDirectRoom health check is log-only (0.4.7's re-create dropped the consoles: field log shows it 30 s after
opening with the group fine). Bundles gpSP 2.3.6 + twins 2.3.5..2.0.0. Evidence: APK build.

## gpsp-v2.3.6 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.6 (PT_APP_VERSION only).

## gambatte-v1.3.7 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.6 (PT_GB_APP_VERSION only).

## v0.10.6 — 2026-12-11 (pre-release, AI-generated, being tested on real consoles)

linkd.RoomWifiWatch: phone room joined through the station supplicant (muOS): STATUS every 2 s; off the room ->
log state/SSID/id, SELECT_NETWORK the journaled room network (every 4 s while off), re-add the room address.
Field: RG34XXSP on muOS 2606 left the room ~55 s after joining, every game. Bundles gpSP 2.3.6, Gambatte 1.3.7.
Evidence: PC suites (test_room_wifi_watch).

## android-v0.4.9 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Field fix: Open room fell back the first time. pthost_jni start clears the event queue (the last room's
"6|-1|-1|room closed" closed the new room on its first poll); RoomService.onRoomUp ignores a call after close;
WifiDirectRoom.queryInfo stops when closed. Bundles gpSP 2.3.5. Evidence: APK build (not reproducible in the emulator: no Wi-Fi Direct).

## android-v0.4.8 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Field fix: consoles paired but got "cannot reach the phone (Connection refused)". server.c: listener_check every
second and on poll/accept errors (SO_ACCEPTCONN): a game-port listener killed by the system (netd SOCK_DESTROY when
the Wi-Fi Direct group's address goes away) is reopened. WifiDirectRoom health check: 3 misses + requestConnectionInfo
says not formed before re-creating. New test room_relisten (old server.c: port never back; new: back < 1 s).
Bundles gpSP 2.3.5. Evidence: PC room suite, APK build.

## android-v0.4.7 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Main screen as pages (Play solo / Multiplayer -> Create, Find, Link with a console), dark theme, pixel tiles,
Pixelthe duo; join another phone (RoomJoin: network request + NetLink guest; pt_netlink guest takes the room kind
from the pairing and counts a paired game room as connected); server keeps the phone's game when consoles leave;
consoles come back while the phone plays alone (state saved, session paused, continued); in-game Pause and wait for players / Resume (pth_host_pause_for_players); Wi-Fi Direct group health check / re-create; saves only in <folder>/saves; Link button held 1.1 s. Bundles gpSP
2.3.5 + twins 2.3.4..2.0.0. Evidence: PC room suite incl. room_join, API 34 emulator (portrait, landscape, 4:3).

## gpsp-v2.3.5 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.5 (PT_APP_VERSION only).

## gambatte-v1.3.6 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.5 (PT_GB_APP_VERSION only).

## v0.10.5 — 2026-12-11 (pre-release, AI-generated, being tested on real consoles)

broker.nm_list_rooms: no room in a scan -> probe "DIRECT-" and list again. Bundles gpSP 2.3.5, Gambatte 1.3.6.
Evidence: PC suites.

## android-v0.4.6 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Room: a new game starts from the last game's battery memory (save_out), not the opening save. App-private save is
per ROM (files/room/saves/<sha16>.sav) instead of one shared local.sav. PixelTether folder (SAF tree grant):
saves/<ROM>.srm read/written by the room and solo play, roms/ for the ROM picker; private copy always kept. Room log
notes phone Wi-Fi scan completions. Bundles gpSP 2.3.4 + twins 2.3.3..2.0.0. Evidence: PC room suite, APK build.

## gpsp-v2.3.4 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.4 (PT_APP_VERSION only).

## gambatte-v1.3.5 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

R2 must be held 60 frames to leave a running link (as gpSP 2.3.3); only a press that starts while linked counts;
PIXELTETHER_R2_HOLD for tests. Evidence: PC (t_gambatte l2 link 54/54).

## v0.10.4 — 2026-12-11 (pre-release, AI-generated, being tested on real consoles)

Bundles gpSP 2.3.4 and Gambatte 1.3.5 (hold R2 to leave a GB link). Evidence: PC suites.

## android-v0.4.5 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Bundles gpSP 2.3.3 + twins 2.3.2..2.0.0. Evidence: PC suites.

## gpsp-v2.3.3 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

R2 must be held 60 frames to leave a running link (phone room playing or console link up); only a press that starts
while linked counts; PIXELTETHER_R2_HOLD for tests. Field: stray R2 ended a Four Swords room. Evidence: PC (l2, room).

## gambatte-v1.3.4 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.3 (PT_GB_APP_VERSION only).

## v0.10.3 — 2026-12-11 (pre-release, AI-generated, being tested on real consoles)

Bundles gpSP 2.3.3 (hold R2 to leave a link) and Gambatte 1.3.4. Evidence: PC suites.

## android-v0.4.4 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Phone's player = last cable end (consoles first); pth_host_local_slot() + app re-reads it after start. Field Four
Swords recording replayed MATCH on PC and linked with the ends swapped. Evidence: PC room suites, FS repro.

## gpsp-v2.3.2 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.2 (PT_APP_VERSION only).

## gambatte-v1.3.3 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.2 (PT_GB_APP_VERSION only).

## v0.10.2 — 2026-12-11 (pre-release, AI-generated, being tested on real consoles)

NetworkManager station joins lock the BSSID (nm-supplicant-config: no bgscan with a BSSID) — field RG353V 2 s freezes
every ~20 s. Bundles gpSP 2.3.2, Gambatte 1.3.3. Evidence: PC suites.

## android-v0.4.3 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Server link recording (PTREC1: start states, inputs, per-frame cable CRC, hashes) + Settings share via
FileProvider; pt_host tests/room_replay.c replays it (PC Four Swords recording replays MATCH). Evidence: PC.

## android-v0.4.2 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Wi-Fi Direct BUSY retried (8 x 1 s); WIFI_MODE_FULL_LOW_LATENCY for the default quality on API 29+; room log
adds phone emulation time per room frame. Evidence: PC room suites, APK built.

## android-v0.4.1 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Stalls no longer raise the shared delay (network budget only); room log + share; battery button when already
exempt (vivo/iQOO steps); bundles gpSP 2.3.1 + twins 2.3.0/2.2.0/2.1.0/2.0.1/2.0.0. Evidence: PC suites.

## gpsp-v2.3.1 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Link diag line: thread CPU time, arch, bits, real DRC state. Emulation unchanged.

## gambatte-v1.3.2 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.1 (PT_GB_APP_VERSION only).

## v0.10.1 — 2026-12-11 (pre-release, AI-generated, being tested on real consoles)

muOS Wi-Fi: restore/repair/manager start muOS' S02network.sh when its supplicant is down (field crash fixed); muOS
2606 lowercase core keys (launch mu-<key>), old keys migrated; RetroArch per-core low-latency overrides for our
cores (audio_latency 64, video_threaded false), undone on uninstall; Start+Select keeps an established link.
Bundles gpSP 2.3.1, Gambatte 1.3.2. Evidence: PC suites.

## android-v0.4.0 — 2026-12-11 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Low-latency video/audio/input, adaptive shared delay (start + mid-game, PTH_DELAY), headless non-local instances,
Four Swords / Multi-Play timing fixes, core options fixed (lobby too), on-screen controls editor, security fixes
(PTH2), bundles gpSP 2.3.0 + twins 2.2.0/2.1.0/2.0.1/2.0.0. Evidence: PC suites; APK built and verified.

## gpsp-v2.3.0 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated, not run on hardware)

Adaptive shared delay followed mid-game (pth_client_delay_at), Four Swords fixes (serial mode, busy bit on resync,
sound rate), PTH2 per-connection keys, UTF-8 names. Evidence: PC (l2 x86_64, room + room_sec).

## gambatte-v1.3.1 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated)

Rebuilt for app 0.10.0 (PT_GB_APP_VERSION only).

## nes-v1.2.0 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated, not run on hardware)

Shared ptlock update (stock core lookup on Android). Evidence: PC (t_lock incl. slow peer).

## snes-v1.2.0 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated, not run on hardware)

Shared ptlock update (stock core lookup on Android). Evidence: PC (t_lock incl. slow peer).

## neogeo-v1.2.0 — 2026-12-11 (core release for PixelTether 0.10.x, pre-release, AI-generated, not run on hardware)

Shared ptlock update (stock core lookup on Android). Evidence: PC (t_lock incl. slow peer). Android files are opt-in (PT_NEO_ANDROID=1) until FBNeo's licence text and source offer ship with them.

## v0.10.0 — 2026-12-11 (pre-release, AI-generated, being tested on real consoles)

Install and update cores (old PixelTether builds detected and reported as updated); muOS 2606 core.json; muOS
Pickles: no RetroArch override scripts, old ones retired; Wi-Fi original-state journal + Repair Wi-Fi; security
fixes (pairing, PTH2, UDP echo). Bundles gpSP 2.3.0, Gambatte 1.3.1. Evidence: PC suites.

## android-v0.3.0 — 2026-12-10 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

In-app libretro frontend (pt_frontend.c): offline play of gpSP, Gambatte, NES/SNES lock cores (+ FCEUmm/Snes9x as
lib*.so); per-game SRAM, 3 state slots, non-pausing menu; animated Pixelthe intro; gamepad focus everywhere; Exit.
Evidence: t_frontend.sh PASS (gpsp, gambatte, nes, snes on x86_64); Android UI compiled only.

## gpsp-v2.2.0 — 2026-12-10 (core release for PixelTether 0.9.x, pre-release, AI-generated, not run on hardware)

One console can play in a phone room with the phone only as the server (twin replay with 1 side; resync from an
unlinked host instance). Evidence: PC (t_room single 1 console + corruption resync, all room cases, l2 x86_64 + arm64 QEMU).

## android-v0.2.3 — 2026-12-10 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Start with one ready player (phone not playing); bundles gpSP 2.2.0 / 2.1.0 / 2.0.1 / 2.0.0. READMEs brought up to date.

## gpsp-v2.1.0 — 2026-12-10 (core release for PixelTether 0.9.x, pre-release, AI-generated, not run on hardware)

Own library_name "gpSP PixelTether" when loaded from gpsp_pixeltether_libretro.so (stock name kept when it replaced
gpsp_libretro.so); .srm copied (never moved) from the stock-named per-core save folder; Android twin + pt-trust in the
release. Evidence: PC (t_corename, l2 x86_64 + arm64 QEMU, t_room).

## gambatte-v1.3.0 — 2026-12-10 (core release for PixelTether 0.9.x, pre-release, AI-generated, not run on hardware)

Own library_name "Gambatte PixelTether" (same rules as gpSP 2.1.0); .srm continuity. Evidence: PC.

## android-v0.2.2 — 2026-12-10 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Downloads official Android twins listed in core releases (pt-trust; verified), bundles gpSP 2.1.0 / 2.0.1 / 2.0.0.

## v0.9.1 — 2026-12-10 (pre-release, AI-generated, being tested on real consoles)

Diagnostics -> "upload it?" -> QR to a pre-filled GitHub Discussion (category Diagnósticos, anonymized summary <= 2300
bytes URL, vendored qrcodegen 1.8.0 MIT); phone-room "phone did not answer / battery saving" message; CI: package layout
test skipped without ARM builds, session.json owner under sudo. Bundles gpSP 2.0.1. Evidence: PC suites.

## gpsp-v2.0.1 — 2026-12-10 (core release for PixelTether 0.9.x, pre-release, AI-generated, not run on hardware)

Phone room close reasons shown on the console (pt_host client). Emulation unchanged.

## android-v0.2.1 — 2026-12-10 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Field fixes: bundled cores were stripped by the Android build (trust check failed: nothing could play) -> kept
byte-exact + build check; reusable pairing keys; PT1 probes ignored; refusal reasons delivered; phone = Player 1; start
alone; different ROMs per player; Update official cores feedback. Evidence: PC x86_64 (room_sess, solo, diff, mixed).

## android-v0.2.0 — 2026-12-10 (PixelTether Room for Android, pre-release, AI-generated, not run on a phone)

Phone as a player (GBA, own screen/audio, on-screen or gamepad controls), in-game menu without pause (core options with
link-unsafe ones locked), main-screen options (band, quality, background players video/audio off by default), control
mapping (Nintendo/Xbox), battery keep-alive, capability warning; bundles the gpSP 2.0.0 twin (src:d1405bc3116f) and the
current one (src:473dccb5b2d0). Evidence: native parts PC x86_64 (room_local, mixed room); app compiled only.

## v0.9.0 — 2026-12-10 (pre-release, AI-generated, first test of phone rooms)

- Phone rooms: an Android phone with PixelTether Room (android-v0.1.0) is the link server for 2-4 consoles (GBA, gpSP
  2.0.0). Consoles join "DIRECT-PT-*" rooms with a fixed 192.168.49.100-249 address (no gateway, no DNS), pair with
  the phone (PTC7), and R2 in gpSP uploads game + state and plays.
- Evidence: PC only (real core vs real server on 127.0.0.1, 2/4 consoles, resync, untrusted refusal; arm64 QEMU
  bit-exact replay). Not on a phone or console.

## gpsp-v2.0.0 — 2026-12-10 (core release for PixelTether 0.9.x, pre-release, AI-generated, not run on hardware)

Phone rooms (see v0.9.0). Console-to-console links unchanged. Evidence: as v0.9.0.

## android-v0.1.0 — 2026-12-10 (PixelTether Room for Android, pre-release, AI-generated, never run on a phone)

Wi-Fi Direct room "DIRECT-PT-<name>", link server for 2-4 GBA consoles, trusted official cores only, self-update from
android-v* releases (SHA-256 + same signing key, Android confirms). Release-signed.

## v0.8.5 — 2026-12-10 (pre-release, AI-generated, being tested on real consoles)

- ArkOS / dArkOS: installing a PixelTether core adds it to EmulationStation's core list (last retroarch entry, default
  unchanged); uninstall removes only that line; the core check reports a missing entry (Repair re-adds it). Field
  cause: RG353V diagnostics showed snes_pixeltether installed but "registered": [] (never selectable).
- dArkOS has two systems named "snes": the block whose <path> matches is used (also for Set as default).
- Bundled cores: gpSP 1.2.0 / Gambatte 1.2.0 (R2 link button, L2 fast forward). CI workflow added.
- Evidence: backend + UI suites on PC, simulated dArkOS tree with the real es_systems.cfg excerpt. Not on hardware.

## gpsp-v1.2.0 — 2026-12-10 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

The link button is now **R2** (same start / cancel / end behavior L2 had) and **L2 held = fast forward** when there is no link (off and blocked from the moment a link starts until it ends). Save states, cheats and reset are unchanged: free with no link, during a link they end it first. Why: N64 games use L2 as Z on these handhelds, so R2 can be the link button in every core. Older cores still use L2; mixed versions still link.
- Evidence: x86_64 (l2 scenario PASS) and arm64 under QEMU (l2 scenario PASS). Not run on a console or in RetroArch.

## gambatte-v1.2.0 — 2026-12-10 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

The link button is now **R2** (same start / cancel / end behavior L2 had) and **L2 held = fast forward** when there is no link (off and blocked from the moment a link starts until it ends). Save states, cheats and reset are unchanged: free with no link, during a link they end it first. Why: N64 games use L2 as Z on these handhelds, so R2 can be the link button in every core. Older cores still use L2; mixed versions still link.
- Evidence: x86_64: l2, protect, throttle, stall, link scenarios (183+27 checks, 0 failed). Not run on a console or in RetroArch.

## nes-v1.1.0 — 2026-12-10 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

The link button is now **R2** (same start / cancel / end behavior L2 had) and **L2 held = fast forward** when there is no link (off and blocked from the moment a link starts until it ends). Save states, cheats and reset are unchanged: free with no link, during a link they end it first. Why: N64 games use L2 as Z on these handhelds, so R2 can be the link button in every core. Older cores still use L2; mixed versions still link.
- Evidence: x86_64 lock tests with FCEUmm and Snes9x built from libretro source (run, diffrom, menu, nostock: PASS); arm64/armhf builds compiled, not run. Not run on a console or in RetroArch.

## snes-v1.1.0 — 2026-12-10 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

The link button is now **R2** (same start / cancel / end behavior L2 had) and **L2 held = fast forward** when there is no link (off and blocked from the moment a link starts until it ends). Save states, cheats and reset are unchanged: free with no link, during a link they end it first. Why: N64 games use L2 as Z on these handhelds, so R2 can be the link button in every core. Older cores still use L2; mixed versions still link.
- Evidence: x86_64 lock tests with FCEUmm and Snes9x built from libretro source (run, diffrom, menu, nostock: PASS); arm64/armhf builds compiled, not run. Not run on a console or in RetroArch.

## neogeo-v1.1.0 — 2026-12-10 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

The link button is now **R2** (same start / cancel / end behavior L2 had) and **L2 held = fast forward** when there is no link (off and blocked from the moment a link starts until it ends). Save states, cheats and reset are unchanged: free with no link, during a link they end it first. Why: N64 games use L2 as Z on these handhelds, so R2 can be the link button in every core. Older cores still use L2; mixed versions still link.
- Evidence: x86_64 lock tests with FCEUmm and Snes9x built from libretro source (run, diffrom, menu, nostock: PASS); arm64/armhf builds compiled, not run. Not run on a console or in RetroArch.

## v0.8.4 — 2026-12-06 (pre-release, AI-generated, being tested on real consoles)

Hotfix for Wi-Fi rooms (field logs: RG35XX-H muOS, Miyoo Flip Knulli, RG353V dArkOS). Checked on PC (test suite,
fake backends), not on hardware.

- Room torn down right after opening: the room screen judged the attempt from when `listen` was sent and read the
  stale idle status after it returned (4-18 s later), re-issued `listen`, and the new start stopped the room that was
  still coming up. Now judged from when `listen` returned; connecting/searching/pairing are healthy; idle only after a
  live state or 25 s; `wifi-direct listen --ask` keeps an alive listen that is still starting.
- Join: muOS has no station supplicant: the app starts its own temporary wpa_supplicant (nl80211, else wext; private
  control directory; stopped and removed when the link ends). ConnMan "In progress" is not a failure.
- Rooms are 2.4 GHz only (channel 6); the Wi-Fi country no longer affects rooms.
- One country list in ISO-code order on every console and language; no "pending country" line.
- Join-only chips: "This chip can only join"; the wpa_supplicant access point is tried even when `iw list` shows no
  AP mode (out-of-tree Realtek drivers), then verified.

## v0.8.3 — 2026-12-06 (pre-release, AI-generated, being tested on real consoles)

Automatic Wi-Fi country for 5 GHz rooms, *Status & diagnostics* renamed **Settings & status**, and a new **Wi-Fi**
section with an on-screen keyboard. Everything below was checked locally (PC, fixture outputs of `iw`, `nmcli`,
`connmanctl`, `iwctl`, wpa_supplicant, fake backend for the UI), not on hardware.

### 5 GHz rooms: automatic Wi-Fi country
- Field log (RG353V, dArkOS): the country learned from the router (MX) is dropped by cfg80211 at
  `nmcli device disconnect` and the kernel falls back to the world domain 00 (no-IR on 5 GHz), so the room was refused.
- `backend/wifi_country.py`: the country comes from, in this order, an optional override (*Wi-Fi > Advanced > Wi-Fi
  country*, never prompted), the country learned while associated (`iw reg get` not 00/99; recorded at app start, in
  Settings & status and before the Wi-Fi preparation disconnects), or the majority Country IE of nearby access points
  (`iw dev X scan dump`, one active scan when nothing is cached; a tie or no IE = no evidence; cached 7 days with the
  timestamp). Stored per console in `conf/wifi_country.json`. A country is never guessed.
- Before a 5 GHz room and only when the domain is 00/99: broker op `reg_set` (`iw reg set CC`, `^[A-Z]{2}$` / 00),
  journaled as `regdomain` (undone first at teardown and by the crash recovery), then `iw reg get` polled for up to 2 s.
  Rooms still use only non-DFS, non-no-IR, non-radar channels.
- Reasons: `no_country` (*"Could not determine the Wi-Fi country (no nearby network advertises it): room on 2.4
  GHz"*), `ignored` (the set did not take; the detail names crda on kernels < 4.15 or a self-managed wiphy), `region`,
  `unknown`, `no_5ghz`. The log records regdomain before/after, the country source, the channel and the station state.
- Per-wiphy check (RG35XX-H: two radios, `iw list` starts at phy1): `band5_room(phy=)` reads only the hosting radio and
  a self-managed wiphy's own country; `net_wfd.room_iface()` picks the second radio like the hostapd path. The 5 GHz
  option is greyed out only when the radio has no 5 GHz AP channel.

### Settings & status
- *Status & diagnostics* / *Diagnóstico y estado* renamed **Settings & status** / **Configuración y estado** (grid
  short label *Config. y estado* where a word would break at 320x240) in the UI, README, MANUAL and templates.

### Wi-Fi section
- Wi-Fi on/off, the current network (SSID, IP, signal), **Search networks** (sorted, signal bars, padlock, band from
  `iw scan dump`), *Other network...* (hidden), join, **Forget network**, the room band, *Advanced*.
- Backends: NetworkManager (`nmcli connection add` + `connection up passwd-file` with a 0600 file deleted right after;
  a failed new profile is removed), ConnMan (0600 provisioning file `pixeltether-wifi-<hex>.config`), iwd (0600
  `.psk`), wpa_supplicant (control socket only; the closed command list gains user ssid/psk/key_mgmt/scan_ssid and
  SAVE_CONFIG). Networks are stored the firmware's way; no credential store of our own.
- The request reaches `ptctl wifi connect|forget` as JSON on stdin (never argv); `broker.masked()` hides the SSID
  (and its hex form) in the exec log; the password is never logged.
- Precise errors: wrong password, out of range, timeout, no IP (DHCP). Joining or forgetting updates the Wi-Fi
  baseline. Unsupported stacks: *"Use your system's Wi-Fi settings"*.
- `ui/keyboard.py`: reusable on-screen keyboard (abc / ABC / 123 / #+=, all printable ASCII; D-pad, A types, B deletes,
  X shows / hides, Y layout, Start confirms, Select cancels via `Pad.raw_keys`); fits 320x240 to 1920x1080 in EN/ES.

### Updater `.bak/`
- Checked against a field report: `updater.py` deliberately leaves `.so` / `.info` out of the `.bak/` copy (cores
  have their own updater and backups), so a `.bak/` without them is expected.

### Tests
- Backend: `test_v083_country.py` (scan-dump parsing, source order, MX -> 00 sequence, nearby, override, driver
  ignores, restore at teardown and crash, validation, per-phy), `test_v083_wifi.py` (scan parsing per backend, connect
  commands with the secret never in argv or logs, wrong password cleanup, DHCP, busy, ptctl stdin, baseline).
- UI: `test_ui_wifi_manager.py` (keyboard navigation / layouts / masking / fit, network list, join, errors, forget,
  country override). Full suites run once before publishing.

## nes-v1.0.1 — 2026-12-06 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

Fix for **PixelTether Link (FCEUmm)**: RetroArch keeps the save memory pointer it gets when the game loads (its
SRAM autosave thread writes from it). In 1.0.0 that pointer was the stock core's own save memory, which on the guest
holds the host's save memory during a link, so an autosave (or a save written at that moment) could put the host's save memory into the
guest's .srm file. Now the core always hands RetroArch a buffer of its own: it mirrors the game's save memory, stays
frozen at the guest's own save memory while linked, and follows the guest's game again when the link ends. A .srm
loaded by RetroArch after the game starts is passed to the stock core. The link protocol is unchanged (1.0.0 and 1.0.1
consoles link with each other).
- Evidence: x86_64 and arm64 (buster build, QEMU) with FCEUmm built from libretro source and a homebrew test ROM. The test now keeps the pointer from load time like RetroArch: with 1.0.0 the guest's kept pointer
  showed the host's save memory (FAIL), with 1.0.1 it keeps the guest's own and a .srm written after load reaches the
  game (PASS). RetroArch itself was not run.

## snes-v1.0.1 — 2026-12-06 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

Fix for **PixelTether Link (Snes9x)**: RetroArch keeps the save memory pointer it gets when the game loads (its
SRAM autosave thread writes from it). In 1.0.0 that pointer was the stock core's own save memory, which on the guest
holds the host's save memory during a link, so an autosave (or a save written at that moment) could put the host's save memory into the
guest's .srm file. Now the core always hands RetroArch a buffer of its own: it mirrors the game's save memory, stays
frozen at the guest's own save memory while linked, and follows the guest's game again when the link ends. A .srm
loaded by RetroArch after the game starts is passed to the stock core. The link protocol is unchanged (1.0.0 and 1.0.1
consoles link with each other).
- Evidence: x86_64 with Snes9x built from libretro source and a homebrew test ROM (this core was not run on arm64; the shared link code was, with the NES core). The test now keeps the pointer from load time like RetroArch: with 1.0.0 the guest's kept pointer
  showed the host's save memory (FAIL), with 1.0.1 it keeps the guest's own and a .srm written after load reaches the
  game (PASS). RetroArch itself was not run.

## neogeo-v1.0.1 — 2026-12-06 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

Fix for **PixelTether Link (FBNeo)**: RetroArch keeps the save memory pointer it gets when the game loads (its
SRAM autosave thread writes from it). In 1.0.0 that pointer was the stock core's own save memory, which on the guest
holds the host's save memory during a link, so an autosave (or a save written at that moment) could put the host's save memory into the
guest's .srm file. Now the core always hands RetroArch a buffer of its own: it mirrors the game's save memory, stays
frozen at the guest's own save memory while linked, and follows the guest's game again when the link ends. A .srm
loaded by RetroArch after the game starts is passed to the stock core. The link protocol is unchanged (1.0.0 and 1.0.1
consoles link with each other).
- Evidence: x86_64 only with the NES stock core standing in for FBNeo; NOT run with FBNeo or any Neo Geo game. The test now keeps the pointer from load time like RetroArch: with 1.0.0 the guest's kept pointer
  showed the host's save memory (FAIL), with 1.0.1 it keeps the guest's own and a .srm written after load reaches the
  game (PASS). RetroArch itself was not run.

## neogeo-v1.0.0 — 2026-12-06 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

New link core **PixelTether Link (FBNeo)** for two-player Neo Geo games (core id `neogeo`, capability
`link-serial`, installed by the 0.8.2 app through *Check for update*). It loads the stock core
FBNeo (`fbneo_libretro.so`; Geolith if FBNeo is missing) from the same folder and plays it in lockstep: pads only, 2 frames of input delay, host = Player 1,
guest = Player 2; the host's state, save memory and core options are copied to the guest at link start; a state hash
is compared every 120 frames; same system / emulator core + version / ROM sha256 required (clear EN/ES refusals);
L2 link flow like gpSP; menu, reset, load state and cheats end the link on both; the guest gets its own game back and
RetroArch keeps seeing the guest's own save memory during the link. Neo Geo: your own `neogeo.zip` (never shipped), detected and compared. Transport: the PixelTether link session on
TCP 56400 (same port as the Gambatte link), pt7-style mutual authentication ("PL" magic), HMAC-SHA256 on every
message. Code: `src/ptlock/` (shared by nes/snes/neogeo), tests `tests/ptlock/`, `tools/t_lock.sh`.
- Evidence: NOT run with FBNeo or any Neo Geo game: no free Neo Geo content exists (the BIOS is copyrighted). Checked on x86_64 with the NES stock core standing in for FBNeo: missing neogeo.zip notice, different neogeo.zip refused, same neogeo.zip links (identical state hashes). Treat it as untested with real games.

## snes-v1.0.0 — 2026-12-06 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

New link core **PixelTether Link (Snes9x)** for two-player SNES / Super Famicom games (core id `snes`, capability
`link-serial`, installed by the 0.8.2 app through *Check for update*). It loads the stock core
Snes9x (`snes9x_libretro.so`; snes9x2010 / snes9x2005 if missing) from the same folder and plays it in lockstep: pads only, 2 frames of input delay, host = Player 1,
guest = Player 2; the host's state, save memory and core options are copied to the guest at link start; a state hash
is compared every 120 frames; same system / emulator core + version / ROM sha256 required (clear EN/ES refusals);
L2 link flow like gpSP; menu, reset, load state and cheats end the link on both; the guest gets its own game back and
RetroArch keeps seeing the guest's own save memory during the link. Transport: the PixelTether link session on
TCP 56400 (same port as the Gambatte link), pt7-style mutual authentication ("PL" magic), HMAC-SHA256 on every
message. Code: `src/ptlock/` (shared by nes/snes/neogeo), tests `tests/ptlock/`, `tools/t_lock.sh`.
- Evidence: x86_64 with Snes9x built from libretro source and a homebrew test ROM: link, Player 1/2 pads, identical RAM and state hashes, end with L2, the guest back in its own game. The link code is the same as the NES core (also checked on arm64 under QEMU); this core itself was not run on arm64.

## nes-v1.0.0 — 2026-12-06 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

New link core **PixelTether Link (FCEUmm)** for two-player NES / Famicom games (core id `nes`, capability
`link-serial`, installed by the 0.8.2 app through *Check for update*). It loads the stock core
FCEUmm (`fceumm_libretro.so`; Nestopia if FCEUmm is missing) from the same folder and plays it in lockstep: pads only, 2 frames of input delay, host = Player 1,
guest = Player 2; the host's state, save memory and core options are copied to the guest at link start; a state hash
is compared every 120 frames; same system / emulator core + version / ROM sha256 required (clear EN/ES refusals);
L2 link flow like gpSP; menu, reset, load state and cheats end the link on both; the guest gets its own game back and
RetroArch keeps seeing the guest's own save memory during the link. Transport: the PixelTether link session on
TCP 56400 (same port as the Gambatte link), pt7-style mutual authentication ("PL" magic), HMAC-SHA256 on every
message. Code: `src/ptlock/` (shared by nes/snes/neogeo), tests `tests/ptlock/`, `tools/t_lock.sh`.
- Evidence: x86_64 and arm64 (buster build, QEMU) with FCEUmm built from libretro source and a homebrew test ROM: link, Player 1/2 pads, identical RAM and state hashes on both, end with L2, the guest back in its own game, different ROM refused, menu opened ends the link, missing stock core notice.

## gpsp-v1.1.0 — 2026-12-06 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

gpSP link core 1.1.0: the GBA Wireless Adapter as a second link method of "Two local GBAs". The app stays v0.8.2 and
installs it with *Status & diagnostics > Check for update* (core-only update). Checked on PC (x86_64) and arm64
under QEMU with homebrew test ROMs; not with commercial games and not on a physical console.

- New value of *Link Cable Mode*: **Two local GBAs (Wireless Adapter)** (`rfu_twin`). Same session as *Two local
  GBAs* (each console also runs the other player's GBA, only buttons travel), but each GBA has a Wireless Adapter
  instead of the cable. Choose it on both consoles. **L2** uses the adapter when *Link Cable Mode* is *GBA Wireless
  Adapter* or *Two local GBAs (Wireless Adapter)*, otherwise the cable (as in 1.0.x).
- The adapter is upstream gpSP's emulation (`rfu.c`). Its packets no longer go to RetroArch netplay: they cross the
  deterministic twin link in a mailbox and are delivered at the next boundary (one scanline while the adapter is in
  use), so every copy of a GBA receives them at the same emulated instant and the state hashes keep matching.
- The adapter state travels inside the session's starting states (only in adapter sessions; frontend savestates are
  unchanged), so a game that already set up its adapter keeps it. When the session ends, the other adapter is gone
  at once (as if out of range).
- Different methods on the two consoles (or a 1.0.x core on the other one, which only has the cable) are refused with
  *"The consoles use different link methods: ..."* (EN/ES). Cable sessions are unchanged and still link with 1.0.x.
- Credit: Squirbie/handheld-link-cores (gba-gpsp-rfu) did earlier Wireless Adapter link work for gpSP. No code was
  taken from it: the adapter is upstream gpSP's `rfu.c` (David Guillen Fandos, GPL-2.0-or-later) carried over the
  PixelTether twin link.
- Tests (`tools/t_rfu_gpsp.sh`, test ROM `tests/roms/rfulink.s`: host + client doing the adapter handshake,
  broadcast, connect and one word each way per frame): x86_64 adapter session (four GBAs identical, ~880 words each
  way), mismatch refused on both consoles, adapter vs the released 1.0.0 core refused, cable 1.1.0 vs 1.0.0 still
  links; arm64 (buster build, QEMU) adapter session + mismatch. Cable `run` and `l2` scenarios unchanged. Evidence:
  local only.
- Known limits: games that use the adapter were not tried; only two adapters (two consoles); the Spanish notice
  "este núcleo" became "este core".

## gambatte-v1.1.0 — 2026-12-05 (core release for PixelTether 0.8.x, pre-release, AI-generated, not run on hardware)

Gambatte link core 1.1.0: the Game Boy Color infrared port over the same connection as the cable. The app stays
v0.8.2 and installs it with *Status & diagnostics > Check for update* (core-only update). Checked on PC (x86_64) and
arm64 under QEMU with test ROMs; not with commercial games and not on a physical console.

- New core options (Game Link category): **Infrared (GBC)** (ES: *Infrarrojo (GBC)*, default off) and **Link Cable
  (PixelTether)** (ES: *Cable de enlace (PixelTether)*, default on). Both on: cable and infrared in the same session.
  Infrared on + cable off: the link carries infrared only (notice *"Link connected (infrared only)."*). Both off:
  the cable is used. Infrared off: the core behaves exactly as 1.0.x.
- One L2 connection, one TCP port (56400), the same authenticated pt7 frames: infrared messages are multiplexed with
  their own frame flags and are sent only to a console whose identity says `ir=1`. A 1.0.x console never receives
  one; a console with infrared on and a peer without it shows *"Infrared is off on the other console (or its core
  is older than 1.1.0)."* and the cable keeps working.
- Timing: game-time stamped reports of the port (LED, listening), one meet that ties the two timelines, a fixed
  visibility lag of 4096/2^22 s (about 1 ms); a read whose data has not arrived pauses that game until the other
  console catches up (3 s limit, then infrared is untied and logged). Waiting never blocks the cable: a cable request
  that arrives while waiting is answered first. With the cable off, cable requests from the other console get 0xFF
  at once and the link stays up.
- Logs (`core-gambatte.log`): infrared on/off per console, meet, untie with the reason, totals at close (messages,
  meets, waits and their time, timeouts, lit reads).
- Credit: the approach follows Squirbie/handheld-link-cores (gb-gambatte-link patches 0002-0005, GPL-2.0); the code
  is a separate implementation over the PixelTether transport.
- Tests (`tools/t_ir_gambatte.sh`, scenario `ir` of `tests/gambatte/gb_duo.c`, CGB test ROMs `ir_tx.gbc` /
  `ir_rx.gbc` from `gen_link_roms.py`): x86_64, all combinations (infrared on/on, off/off, on/off, cable off on both,
  cable off on one) and the 16 earlier scenarios unchanged (321 checks); arm64 (buster build, QEMU): on/on and 1.1.0
  against the released 1.0.0 core (cable works, infrared stays off with the notice). Evidence: local only.
- Known limits: the waits pause the game, so infrared screens can stutter on slow or distant Wi-Fi; only games that
  use the RP register are affected (other games never read it). Not yet checked with commercial games.

## v0.8.2 — 2026-12-05 (pre-release, AI-generated, being tested on real consoles)

Wi-Fi rooms, a floating Pixelthe, a bigger scared popup, the duplicate-cores cleanup, versioned cores with their own
updater, a connection-mode popup after a Wi-Fi link and a Wi-Fi band choice. Everything below was checked locally (PC,
fakes, simulated firmware trees, virtual radios), not on hardware.

### Wi-Fi: explicit roles ("rooms") are the default
- Wi-Fi Direct opens on a role choice: **Create room (be found)** / **Search rooms** (ES: *Crear sala* / *Buscar
  salas*). The v0.8.1 automatic mode (both consoles searching and announcing in turns) and its tests are removed.
- **Create room**: `ptctl wifi-direct listen --ask`. The access point stays up until a console joins or the user
  presses B (the room is relaunched 1 s after each attempt ends; 3 quick failures within 10 s stop it). The screen
  shows *"Waiting... I'm <name>"* with the hint *"On the other console choose Search rooms."* When someone joins, the
  room asks *"<name> wants to link. Accept? A=Yes B=No"*: the pairing is non-automatic on the room only (`ask` in the
  linkd request); B sends the authenticated decline.
- **Search rooms**: scans continuously (1 s between scans), the list fills live, a room disappears 45 s after its
  last sighting, the first room found is selected. Joining is the guest's consent (automatic pairing); no answer in
  60 s shows *"<name> did not answer."* and stops the attempt. No code screen.
- The console name travels in the pairing hello (`nm`, checked against `^[0-9A-Za-z][0-9A-Za-z _.-]{0,23}$`); older
  peers ignore it and are shown as *"Another console"*.
- Join-only radios (no access point): *Create room* is disabled with the reason, and the screen goes straight to the
  search.
- The room's NetworkManager access point asks for 2.4 GHz channel 6 (`802-11-wireless.band bg`,
  `802-11-wireless.channel 6`: never DFS, allowed in every regulatory domain); when NetworkManager refuses, one
  retry without a fixed channel. Station connections never set a channel. Fixed IPs unchanged (192.168.77.1/.2).
  Wi-Fi power save is no longer switched off by default: see *Connection mode* below.
- Every step is in the app log (`wifi room: ...`, `pairing: asking the user ...`).
- Measured on virtual radios only (mac80211_hwsim, two network namespaces, hostapd 2.10 + wpa_supplicant 2.10 on
  channel 6 / 2437 MHz, 5 runs): access point up in 25-42 ms; a full scan found the room in 3.7-4.3 s; WPA2 join
  4.0 s; ping RTT avg 0.04 ms. These numbers show software/protocol time, not real radios.

### Floating Pixelthe
- `ui/buddy.py`: new modes `float` (slow sine bob, two sparkles) and `look` (looks left / right).
- *Search rooms* draws one floating Pixelthe per room with its name, the selected one on a glow panel with sparkles;
  with no rooms yet, and on the room's waiting screen, Pixelthe looks around. 640x480 and 320x240, EN/ES.

### Bigger scared popup
- The cable warning's scared Pixelthe is 3-4x bigger: beside the text at 640x480 (112-128 px wide, was 32 px on
  some layouts), above it at 320x240 in one panel. The warning texts are shorter (EN/ES). The no-cut test covers both
  layouts.

### Duplicate cores from older versions (field report: "six cores after a few updates")
- Cause, reproduced in a simulated muOS tree with the real released v0.7 / v0.8.0 / v0.8.1 backends (not on a
  console): (a) v0.7 wrote its `.info` files to `/opt/muos/share/info/core_info`, v0.8.0+ to
  `/opt/muos/share/emulator/retroarch/info`, and nothing removed the old ones: after v0.7 → v0.8.x the firmware tree
  held 2 `.so` + 4 `.info` of ours; (b) the installer forgot older install paths without deleting the files;
  (c) the in-app updater kept the previous version, cores included, in `<app>/.bak` (8 core / info files). muOS's
  core list itself cannot hold our entries twice (its manifests are keyed by core id; read-only review), so what a
  given console's picker counted is unconfirmed.
- New `cores tidy` (after every install / uninstall and once per app start) and `cores census` (read-only). They look
  in every core and info folder of every firmware profile, plus the folders older versions used. A file is removed
  only when it is provably ours: our file name **and** (the SHA-256 of a version we installed or shipped, recorded in
  the install history, or an ELF / `.info` with the PixelTether marker). Stock cores (`gpsp_libretro.so`...) are not
  even looked at; a file with our name but without the proof is left alone and reported. Overlay / tmpfs views of the
  installed core (Knulli) are not removed. Removals are journaled (rename, then delete; rolled back on error) and each
  one is logged in `cores.log`. Read-only folders are reported, not cleaned. Running it twice changes nothing.
- The updater strips cores from `<app>/.bak` after a successful update (logged); uninstall removes every file of
  ours, leftovers included.
- *Diagnostics* shows **Cores installed: N** (*Cores instalados: N*) and lists duplicates and files that are not ours.
- Tests: muOS / ArkOS / Knulli trees with leftovers of 0.6, 0.7, 0.8.0 and 0.8.1 (old info folder, another cores
  folder, temp file of an interrupted install, `.bak` copies, a foreign file with our name, a stock core): after the
  install exactly one core + one info per core remain, foreign and stock files are byte-identical, a second run
  changes nothing, a failure mid-tidy rolls back. The v0.6 installer itself could not be replayed (it needs another
  package layout), so its leftovers are seeded by name and marker.

### Versioned cores and a core updater
- Each core has its own semantic version, starting at **1.0.0**: the string `PixelTether-core <id> X.Y.Z` is compiled
  into the `.so` (`pt_version.h` / `pt_directlink.h`) and is the `.info` `display_version`. The packager refuses a
  stale build (embedded version different from the source) and writes `cores/components.json` (app manifest: core
  versions, per-architecture SHA-256 and size). The app release notes list the bundled core versions.
- Core releases are separate GitHub pre-releases, never marked *Latest*: tag `<id>-vX.Y.Z` (e.g. `gambatte-v1.1.0`),
  title *"Gambatte 1.1.0 — core for PixelTether 0.8.x"*, exactly two assets (core zip + source zip), the component
  manifest in the notes (`json pixeltether-components` block) and a copy inside the zip. `scripts/package_core.sh`
  builds them, `tools/publish_core.sh` publishes them (refuses an existing tag, needs a CHANGELOG `## <id>-vX.Y.Z`
  section, never touches app releases).
- The updater lists releases page by page (100 per page, at most 5 pages; never relies on "latest"), considers only
  `v*` tags for the app and `<id>-vX.Y.Z` tags for cores, and picks per core the newest version whose `min_app` is at
  most the installed app. A core-only update downloads **only the changed core zip(s)** (*"Only cores: Gambatte
  1.0.1, 480 KB. Update?"* / *"Solo cores: ..."*, with Pixelthe); an app update keeps the app flow and never downloads
  cores separately. Same safety as the app updater: size limit, SHA-256 of the API digest, zip test, safe paths, one
  top folder, per-file SHA-256 / size from the manifest, ELF check and embedded version, staging, journaled swap with
  rollback, TLS always verified, no personal data in requests. After a core update the usual core install runs (no
  restart).
- Data-driven catalog: a core release may bring a core this app has never heard of (id, name, file names, systems,
  playlists, ROM folder patterns, ES extensions, `min_app`, capability). It is validated strictly (schema, ids
  `[a-z0-9_-]`, file names fixed to `<id>_pixeltether_libretro.so/.info`, no paths, a systems allowlist where unknown
  systems are ignored, size limits, nothing in a manifest is ever executed), offered as *"New core available: SNES
  (1.0.0)"*, and installed / assigned through the same safe install path. A capability this app does not support
  (e.g. `netplay-lockstep`) shows *"... requires updating PixelTether"* and is never downloaded. Ids `nes`, `snes`,
  `neogeo`, `n64` are reserved (not shown to users until a release exists). Built-in cores can never be overridden
  by a catalog entry.
- `cores check` (offline, at start and after core changes): per core *ok / outdated / modified / corrupt / missing /
  differs / not installed* plus duplicates. Status & diagnostics shows *"Cores: gpSP 1.0.0 OK / Gambatte 1.0.0 !
  update 1.0.1"* (the font has no check / warning glyphs, hence OK / !) and a **Repair cores** item that runs the
  normal install (a modified or corrupt installed copy of ours is replaced by `install`; `update` still refuses it).
- Tests (local, fakes): only gpSP newer, only Gambatte newer, newest of several wins, everything current, app newer
  with the same cores, core tags never change the app offer, paging, offline, corrupt download and a failure mid-swap
  (rollback, tree byte-identical), `min_app` too new, unknown capability refused without a download, malicious
  manifests (path traversal, absolute paths, huge size, bad id / arch / sha, over 64 KiB) rejected, a fake `snes`
  core installed and assigned on simulated muOS / ArkOS / Knulli trees through the 0.8.2 updater with no app change,
  and `cores check` for every state.

### Connection mode after a Wi-Fi link
- As soon as both consoles are linked over Wi-Fi (rooms, SoftAP, LAN; never USB) a small **Connection mode** popup
  (*Modo de conexión*) offers **Normal** / **Optimized** / **Turbo**. The cursor starts on the last mode chosen
  (Optimized the first time); A applies the highlighted mode, **B also keeps the highlighted mode**. Each console
  chooses for itself; the mode can still be changed in Status & diagnostics. The choice is saved in the app settings.
- Normal: no change. **Optimized** (default): game-packet QoS marking and background scans suspended; Wi-Fi power
  saving is **not** touched any more (v0.8.1's *Low latency* / *auto* turned it off). **Turbo**: Optimized + Wi-Fi
  power saving off (broker operation, read back, journaled, restored on disconnect and by crash recovery) + 0.5 s
  keepalive; it asks first, because it uses more battery.
- *Automatic* is gone from the UI; a stored `auto` (v0.8.1) means Optimized. The fixed channel 6 of the room is not
  part of the modes.
- Tests: the popup only after a Wi-Fi link (rooms, SoftAP, LAN) and never after USB or for a link that already
  existed at start, once per link, Optimized by default, B keeps the highlighted option, Turbo confirmation, the choice
  persisted across launches, `auto` migrated; backend: Optimized never touches power saving, Turbo turns it off and
  it is restored on disconnect and after a simulated crash (journal only).

### Wi-Fi band (2.4 / 5 GHz)
- *Status & diagnostics* has a **Wi-Fi band: 2.4 GHz / 5 GHz** row (*Banda Wi-Fi*). Default 2.4 GHz, the most
  compatible; the choice is saved. 5 GHz usually has less interference and latency but a shorter range through walls.
- Before 5 GHz is saved, `ptctl wifi band` checks read-only (`iw list`, `iw reg get`) that the radio lists 5 GHz and
  AP mode and that at least one of channels 36 / 40 / 44 / 48 is usable: not no-IR, not radar / DFS, not passive or
  disabled, covered by a regulatory rule without NO-IR / PASSIVE-SCAN / DFS, and a real country (never the world
  domain 00 / 99). Otherwise the row is disabled with the reason: *"Your Wi-Fi does not support 5 GHz"* / *"Tu Wi-Fi
  no soporta 5 GHz"*, *"Your Wi-Fi region does not allow creating a room on 5 GHz"* / *"Tu región Wi-Fi no permite
  crear una sala en 5 GHz"*. The regulatory domain is never changed.
- A room created with 5 GHz uses the first usable of 36-48 (NetworkManager `band a`, re-checked inside the broker; the
  hostapd / wpa_supplicant fallback uses channel 36 only when allowed). If 5 GHz does not start, the room falls back
  to 2.4 GHz channel 6 by itself, says so on screen (*"Room on 2.4 GHz (5 GHz: radio refused)."*) and in the log; the
  link is never failed because of the band. ConnMan / iwd cannot choose the band: reported as such.
- The searcher scans every band its radio supports, so it finds 2.4 and 5 GHz rooms whatever its own setting; the
  room list shows the band from the scan frequency (*"Join blue123  5 GHz"*). A host on 5 GHz shows *"Some consoles
  only see 2.4 GHz: if they cannot find you, change the band in Diagnostics."*; a 2.4-only searcher that finds
  nothing for 15 s is told to set the other console to 2.4 GHz.
- Tests: capability matrix (no 5 GHz radio, no AP mode, world domain 00, no country, no-IR only, DFS rule, some
  channels blocked, iw missing, OK), channels never DFS / no-IR (only 36-48 accepted by the broker), fallback to
  2.4 GHz, the setting persisted, the searcher sees both bands with the badge, ptctl arguments. Not tested on real
  radios: whether a given handheld's driver really starts a 5 GHz AP is unknown until someone tries.

### Other
- App version 0.8.2 everywhere (gpSP session log `build=gpsp-pt0.8.2`); the cores now carry their own version (see
  below), so their `.info` `display_version` is the core version (1.0.0), not the app version. Link compatibility
  labels unchanged on purpose.
- Docs: README (EN/ES), MANUAL, KNOWN-ISSUES, release notes; new previews in `docs/screenshots/v082/`, Wi-Fi
  animations and `assets/wifi-rooms.gif`.

## v0.8.1 — 2026-12-05 (pre-release, AI-generated, being tested on real consoles)

Fix release from the first field reports. Field result (physical, v0.8.0): gpSP link play worked between an RG353V
(dArkOS, utun) and an RG35XX-H (stock muOS Device Link, PixelTether core), ~4 and ~2 minute sessions, no divergence,
v0.8.0's R2 link button working. Everything below was checked locally (PC, fakes) and under QEMU, not yet on hardware.

### Link button: L2 in both cores, R2 left to RetroArch
- **gpSP:** the v0.8.0 R2 link hotkey is removed. The core no longer intercepts or swallows R2: R2 reaches the
  frontend and the game unchanged, and the upstream fast-forward override on R2 is back. **L2** is the link button
  (input descriptor *Link: start / cancel / end*): idle → sets *Two local GBAs* if needed, starts and waits; waiting →
  cancel; linked → ends the link on both consoles. All on-screen texts say L2 (EN/ES). `pt_duo SCENARIO=l2` checks the
  descriptors, that R2 toggles fast-forward with no link, that L2 never does, and that no message mentions R2.
- **Gambatte:** the same L2 button (new): sets *Direct Link Auto* through the core option if needed and pauses the
  game while waiting (*Waiting for the other console... Press L2 on the other console too. L2 = cancel.*), L2 again
  cancels (*Link cancelled.*), L2 while linked ends the link; the previous link mode comes back. R2 is not touched.

### Gambatte link diagnostics
- Every close is logged with its reason (`closed: <why>; bad_frames, bad_bytes, tx/rx, up X s, transfers,
  unanswered, bytes`): L2, the other console closing, frontend functions, fast-forward / rewinding / slow motion,
  link mode switched off, content unloaded, frontend not running the game > 400 ms, timeout (more than 8 transfers
  unanswered), send errors, bad frames / invalid data.
- A stats line every 30 s while linked; the link options (`gb_hwmode`, `gb_bootloader`, `gb_link_mode`) at start.
- Identity exchange on a small authenticated side channel (TCP 56401, HMAC-SHA256 with the session key, 6 s
  deadline): both logs show the other console's core, game name, size and SHA-256, *same game on both consoles* or a
  WARNING, and the screen shows *The other console is running a different game: <name>* (EN/ES). The serial link
  protocol is unchanged: a v0.8.0 Gambatte core still links and the log says its identity was not received
  (`tools/t_mixver_gambatte.sh`: both directions, x86_64 local and aarch64 under QEMU against the released v0.8.0
  cores). The port is in `contract.PORT_TABLE`, the utun relay and docs/PROTOCOL.md.
- Field note (v0.8.0): a Gambatte link that closed after about 10 s was closed on purpose by the tester; code review
  found no 10 s timeout in the core (the limits are 400 ms frontend stall, 250 ms reply, 20 s connect window, 3 s
  handshake; the utun `STATS_PERIOD` of 10 s only writes a stats line).

### Risky cable ports (R36S family and RK3326 legacy ports)
- `board.legacy_port()` reads only facts (Type-C class, bound TCPC drivers such as fusb302 / husb311, enabled
  `usb-c-connector` / TCPC device-tree nodes, the OTG controller, ID-pin extcon) and reports the port as `usb-c`,
  `legacy` or `unknown`; `rk3326_legacy()` names the family (R36S family, Anbernic RG351, ODROID-GO Advance / Super,
  Powkiddy RGB10 / RGB20 / RK2020, K36, MagicX XU10, other RK3326 handhelds). New `ptctl board` command.
- Host-only OTG handling is never applied to a port that has USB-C negotiation.
- USB diagnostics: a *Port type* row (*USB-C with negotiation* / *legacy wiring (no CC controller)*) and a "port
  type (read-only facts)" section in the saved report.
- RK3326 legacy-port warning (EN/ES) on the Cable screen and before the cable starts: two such consoles port to port
  may possibly damage the ports; use Wi-Fi, or give power toward a console with a proper DC / USB-C input.
- Main menu: a yellow pixel-art caution badge on the Cable tile, only on these consoles.
- The cable warnings (R36S, RK3326 and the OTG ↔ OTG warning on every console) open as a popup with a scared
  Pixelthe on the left (new buddy face: wide eyes, "o" mouth, sweat drop, slight shiver; animated only while the
  popup is open) and the whole text on the right; Pixelthe shrinks, then stacks above the text on small screens.
  A = continue, B = back. Shorter popup texts so nothing is cut at 320x240.

### Pixelthe, the mascot
- The bouncing purple handheld of the updater is now **Pixelthe**. It says hello on the *Connection status* screen
  while nothing is linked (drawn only while that screen is visible) and keeps its update-screen role.
- `tools/render_gifs.py` (standard library only) draws the README pictures with the app's `ui/buddy.py` /
  `ui/art.py`: the Pixelthe logo (PNG 176 px and 512 px, small GIF), bouncing and scared Pixelthe, two cable GIFs
  (OTG → DC, OTG adapter + USB-A to USB-C) and the L2 in-game GIF; every file is under 300 KB (`--verify` decodes
  them again). New app previews in `docs/screenshots/v081/` (badge, popups EN/ES at 640x480 and 320x240).

### Cable
- Drop pattern on the host side: the peer enumerates and vanishes within 10 s, 3 times in 60 s (seen with the RG353V
  OTG port giving power into the RG35XX-H DC port; the other direction was stable). The Cable screen shows *"The
  cable keeps dropping. Try it the other way round..."* and the log records a power-drop suspicion. The cause is a
  hypothesis (the receiving console charging from VBUS may brown out / current-limit the OTG 5 V); charger,
  regulator and GPIO files are never written. The hint clears after a link holds for 60 s.
- Side-flip debounce: after "usb link gone" while host, wait ~5 s for the peer to re-enumerate before tearing down
  and presenting our gadget (and 5 instead of 3 no-host polls right after such a loss).
- Log spam: "usb otg: extcon ignored for the ID pin" is logged once per session and again only when it changes
  (`ptlog.log_changed`); the other per-poll lines were already change-only.
- Host-only OTG ports (Rockchip phy `otg_mode`, DWC2 controller, no usb_role / typec / ID-pin extcon, e.g. RK3326
  R36S): never the gadget role (otg / receive / device refused with `msg.usb_host_only`; power-off and the
  both-powered guard write the neutral `otg` instead of `peripheral`); the host role only through the confirmed
  "this console gives power" flow (transmit), journaled and restored; when neither VBUS comes up nor a device
  enumerates within 10 s the role is restored with `msg.usb_host_no_power`. Untested on R36S hardware.
- R36S family detection from the device tree (RK3326 + an R3x name: R33S/R35S/R36S/R36H/R36 Max..., or the only
  RK3326 dtb in /boot; never RG351*, ODROID-GO, RGB10): one warning before the cable starts (it must give power;
  R36S to R36S by cable is impossible; the OTG port holds the cable or the Wi-Fi adapter) and a Wi-Fi line (a USB
  adapter is the only way to link two R36S). New status field `usb_hint`, caps `board` and `usb_roles.host_only`.

### gpSP
- The session identity log carries the app version: `build=gpsp-pt0.8.1 compat=gpsp-pt0.7/state<N>`; HELLO has an
  informational `version=`. The compatibility label compared between the consoles (`gpsp-pt0.7/state<N>`) is
  unchanged on purpose, so 0.8.0 and 0.8.1 cores link (tools/t_mixver.sh: x86_64 local, aarch64 under QEMU with the
  released 0.8.0 core). `src/gpsp/libretro/pt_version.h` must match the package VERSION (build_package checks it).

### Docs and packaging
- README (EN/ES): Pixelthe logo and introduction, a table of contents, the "⚠️ WARNING: R36S USERS" section near the
  top, an install guide per firmware (paths from `backend/firmware.py`; untested where there is no field report),
  the RK3326 family warning, L2 everywhere, Gambatte identity / close-reason logs, cable and L2 GIFs; "if the cable
  keeps dropping, swap the direction"; R36S warning block and table; Wi-Fi note.
- KNOWN-ISSUES, ARCHITECTURE, BUILD, COMPATIBILITY, MANUAL, PROTOCOL, PortMaster README / port.json and
  `src/gambatte/PIXELTETHER.md` updated to v0.8.1 (no R2 hotkey left).
- Version 0.8.1 everywhere (package VERSION, APP_VERSION, core info files, Gambatte `PT_GB_APP_VERSION`); release
  assets named v0.8.1.

## v0.8.0 "Cable, Permissions & muOS Device Link" — 2026-12-04 (pre-release, AI-generated, being tested on real consoles)

Honest status: everything below was built and checked on PC, under QEMU emulation and with simulated firmware.
No real console has run it yet, so please treat it as a pre-release and tell us what you see.

### In-app updater
- *Status & diagnostics > Check for update* (also on the Connection status screen), plus a quiet check of about
  5 s at every start when the console already has internet (never changes the network; silent when up to date,
  offline or on error; offers a version once per launch). Uses the GitHub releases list (pre-releases included)
  and compares semantic versions; the build id (`BUILD-ID`) is only a diagnostic line.
- Downloads `pixeltether.zip` (PortMaster) or the `.muxapp` (muOS, installed into the app's own folder, never
  through the muOS installer), checks size, SHA-256 (from the API when given), zip CRC, layout, no unsafe paths and
  the package's own version, keeps `conf/` and the logs, keeps the previous version in `.bak/`, swaps with
  rollback, and restarts through the launchers (exit code 77, relaunched once). New cores are offered after the
  restart, never installed silently. HTTPS with certificate checks only (python ssl, else curl / GNU wget).
- A small pixel-art console bounces (squash and stretch, shadow, sparkles) above the offer, works during the
  download with a progress bar and does a high happy jump before *Restarting...*.
- Versioning: the app now reports its full version (`0.8.0`) in the Connection status screen and the log header.
  From now on every publish is a new version (0.8.1, 0.8.2... for fixes); releases are no longer replaced.

### gpSP link: divergence fix, R2 shortcut, logs next to the game
- Fixed "divergence: gba N frame 60" (field report: RG35XX-H on muOS ↔ RG353V on dArkOS). Reproduced on PC and
  under QEMU (aarch64, recompiler on) by making the two consoles differ one factor at a time (not yet confirmed on the two real consoles). Causes found:
  - the cartridge save memory (.srm / EEPROM / Flash) was not part of the state sent at session start, so the hidden
    copy of the other GBA ran with a blank save: any game with a save diverged at the first check, even with the same
    .srm on both consoles;
  - the sound resampler's fractional position was not part of the state, so a different sound rate on each console
    (32768 vs 65536 Hz) diverged;
  - an option a frontend does not report fell back to the local value in the hidden copy; each console now announces
    the values its GBA really runs with.
  Different BIOS (official vs built-in), frameskip, color correction / frame mixing, sprite limit, turbo, boot mode and
  the RTC system clock did **not** reproduce it; the RTC is pinned to a deterministic clock during a session anyway.
- Link start over slow cable paths (USB relay, userspace TCP/IP): both consoles send their GBA state at the same
  time; a console now keeps reading while it sends, so the two transfers can no longer wait for each other until
  the 30 s setup limit (local test with 5 % loss and reordering: 6 of 6 starts, before 3 of 5).
- First-divergence dump: on a divergence both consoles write both GBAs at the failing frame and at the previous check
  to `<ROM folder>/pixeltether-logs/divergence/`; `tools/pt_divdiff.py` compares two consoles' dumps per state section.
- **R2** is the link button in the gpSP core (never game input; no longer fast-forward): R2 while idle starts the link
  connection (sets *Two local GBAs* if needed) and waits; R2 while waiting cancels; R2 while linked ends the link
  cleanly on both consoles. The waiting message says "R2 = cancel". Not in Gambatte (no wait/pause model there).
- Core logs next to the game: `<ROM folder>/pixeltether-logs/core-gpsp.log` and `core-gambatte.log`, truncated at
  game load and capped at about 512 KB, with the session identity (build, recompiler, BIOS and game checksums, options
  of both consoles, save memory size and checksum). The `/tmp/pixeltether` copy stays; a read-only ROM folder is
  skipped silently. Nothing else is ever written there and games are never modified.

### Permissions
- Elevation now works like the firmware's own Wi-Fi app: as root when already root, otherwise PortMaster's `$ESUDO`, otherwise `sudo -n`.
- exFAT/vfat integrity fix for the "no permission" report on the RG353V / dArkOS (those filesystems have no Unix permissions, so the checks no longer trip on them).

### Wi-Fi
- Simpler pairing: opening Wi-Fi searches and announces by itself (random scan / access-point windows, no
  "search" vs "wait"); "Found: <name>"; picking one asks the other console "<name> wants to link. Accept?"
  (the request travels in the access point's SSID); Yes links with automatic pairing, No sends an
  authenticated reject ("<name> declined"); 60 s without answer, "<name> did not answer"; both asking each
  other: the lower id joins. Manual search / wait under Advanced. Not real Wi-Fi P2P.
- Leaving the Cable / Wi-Fi screen with B, or quitting with Start+Select, ends an attempt at once (no lingering
  "in progress"); an established link asks "Disconnect the active link?" first.
- Wi-Fi restore = exactly the launch state: `ptctl wifi baseline` at app start (radio, network, the user's
  tethering); leaving restores it on ConnMan / NetworkManager / iwd / wpa_supplicant. Status & diagnostics has
  "Wi-Fi: on/off" and "Tethering / hotspot: on/off"; a change there becomes the new baseline (logged).
- "Fake Wi-Fi Direct": when the console has no P2P support, one console starts an access point and the other joins it,
  using nmcli, connman, iwd or hostapd, whichever the firmware has.
- Fixed addresses 192.168.77.1 and 192.168.77.2.
- Your own Wi-Fi connection is restored afterwards.
- Radios without an AP+station combination (Miyoo Flip rtl8733bu) skip the virtual interface and use the station
  interface directly; a real second Wi-Fi interface on another radio (RG35XX-H rtl8821cs wlan1) hosts the access
  point while wlan0 keeps its network. Never 5 GHz with the world regulatory domain (country 00) or no-IR channels.

### Cores
- Updating replaces an older PixelTether core in place (stock backups stay the true originals); stale copies in
  the Knulli tmpfs overlay are refreshed even while RetroArch holds them open.

### Diagnostics
- Report fixes from the field: version numbers are no longer taken for IP addresses, IPv6 addresses are removed
  whole, board names and config file paths are kept, terminal escape codes are removed, quieter kernel section,
  cores marked pixeltether=yes / yes (older build) / no, and the shell fallback says why it ran and includes the
  app logs.

### Cable / USB
- Recommended cable: **OTG adapter on one console plus a USB-A to C data cable to the other**. It is now the first
  option; nobody is asked who has the adapter: each console detects its role (ID pin: usb_role, extcon, typec, or
  the other console appearing on the bus) and the screen shows "This console is powering the cable" / "This console
  is receiving". The port role is never forced while the controller is in OTG/auto mode (RK3566 fallback logged).
- The device side offers both transports in one USB configuration (Device Link ff/4d/4c + PixelTether relay
  ff/4d/52); the host logs every 1d6b:0110 device with its interfaces and the transport it chose and why.
- "Cable connected, negotiating..." as soon as the host configures the gadget; choosing the same option again or
  re-entering the screen keeps a running session; a hint after 15 s with no USB contact.
- Cores find the link through linkd's socket (`link.sock`, SO_PEERCRED: root or the player) with the files as
  fallback; a core running as root accepts the player's session file; precise EN/ES "no link" reasons (service
  not running / not linked / link lost / session not readable) and always-on `core-gpsp.log` / `core-gambatte.log`
  (included, redacted, in Diagnostics). Fixes "No link yet" on dArkOS (app as root through sudo, RetroArch as ark).
- One cable option, **USB cable**: no role questions. The screen shows "Waiting for the other console…", the
  port rule (DC of one console ↔ OTG of the other; an OTG adapter with a USB-A → USB-C cable also works) and then
  this console's detected role ("Giving power" / "Receiving power"). A plain USB-C cable from one console's OTG port
  to the other's DC/charging port is enough on two-port consoles; an OTG adapter is only needed when both consoles
  have a single port. Port table in the README (RG353V, RG35XX-H, TrimUI Brick / Smart Pro, R36S, single-port).
- Manual give / receive power only under *Advanced (diagnostics)*; the one-time notice is gone.
- B on the Cable / Wi-Fi screen and Start+Select tear the link or attempt down at once, linked or not (no question).
- Stock muOS Device Link peer (PixelTether not running there) recognised from its beacons: linked without the
  pairing screen ("Linked with muOS (Device Link)"), with the address-derived key the muOS side's cores use; a
  PixelTether peer on muOS still pairs normally. Every decision and the record counters are logged.
- Built-in USB devices on a host-only controller (the Flip's USB Wi-Fi) never count as the other console, also in
  the attach detection.
- Live OTG power indicator and a "Turn off port power" action.
- Both-powered guard: if both ports give power the app warns and goes back to receiving.
- Transmit is refused when incoming power cannot be read (R36S family).
- Hot-plug relink: unplug and plug again and the link comes back.
- OTG adapter option.
- Link-local addresses 169.254.N.1 / .2, the same scheme as muOS.

### muOS Device Link compatibility
- On muOS the app uses muOS's native Device Link.
- On other firmwares, an independent clean-room implementation of the Device Link USB protocol (in testing).
  It needs TUN plus FunctionFS (to receive) or usbfs (to give power).
- The gpSP and Gambatte cores read the muOS link status (or the `usblink` interface) and link with no PixelTether session,
  so two muOS consoles only need the cable plus the cores.
- This cable-only mode uses a key derived from the link addresses: it protects integrity only, it is not a secret.

### Cores
- Install updates an older PixelTether build found at our own core name (it was refused as "foreign");
  "Replace stock cores" asks once for every folder outside the app partition instead of once per file.
- Installed per firmware: overlay firmwares, the muOS manifest, and the Knulli boot overlay via `custom.sh`.
- The default core is assigned automatically only when the stock core could not be replaced; "Set default cores" is gone from the menu.

### App
- New grid main menu: Wi-Fi, Cable, AP & LAN, Status & diagnostics, Cores, Exit, with animated icons.
- Bigger connection scenes at 640x480 and up.
- The Y button toggles the language.
- Random fun console names ("Your console is called blue123") and a "New console name" action.
- Controls follow PortMaster's SDL mapping with no first-run question; calibration is optional.
- Menu lock audit.
- Real logging to `pixeltether.log`.

### Known limits / needs testers
- Being tested on real consoles (RG353V, Miyoo Flip, RG35XX-H). Cable power control (OTG regulators, role switches) is the riskiest part.
- muOS Device Link on non-muOS firmwares is still in testing: TUN/FunctionFS/usbfs behaviour varies between kernels,
  and which side muOS picks as host is up to muOS.
- Some consoles cannot read incoming USB power or switch roles; the app refuses to give power there.
- Testers wanted: R36S OTG power (see the release notes), RG353V/dArkOS permissions, Knulli boot overlay, muOS ↔ muOS cable-only link.

### Field fixes (first real-hardware report, Miyoo Flip / Knulli)
- USB: mounts configfs when the firmware has not (cause of "gadget mode unavailable"); generic OTG port,
  VBUS-regulator and incoming-power detection for every console (usb_role, Rockchip otg_mode, musb, dwc3).
- A leftover, never-connected session no longer blocks Wi-Fi/Cable ("connection already active").
- USB relay transport (pure userspace: functionfs device side, usbfs host side, loopback tunnel for the cores)
  for kernels without ECM/NCM/RNDIS or TUN (RG353V dArkOS). Device order: mulink (TAP) -> ECM/NCM -> relay.
- Allwinner sunxi (RG35XX-H/H700) role control and AXP drivevbus/power-in detection (read-only regulators).
- Wi-Fi: radio on + leave current network on entry (journaled, restored); AP verified before use; join-only mode with
  msg.wifi_ap_unsupported; tool errors printed with exit 0 now fail.
- USB diag: report saved into the app folder; muOS native verdict; functionfs detected without /proc/filesystems.
- Tools > "Diagnostics" (was "USB diagnostics"): USB checklist + Wi-Fi verdict + "Save full report" to
  pixeltether-diag.txt: a read-only, anonymised system report (`ptctl diag full`; standalone
  "PixelTether Diagnostics.sh" with the same sections replaces "PixelTether USB Diag.sh").
- Cable falls back to plain USB networking if the muOS-compatible mode fails to start.
- muOS app: no Cable tile (muOS has its own Device Link); USB diagnostics kept.
- gpSP: new core option "Start Link Connection" (first, above Link Cable Mode and Input Buffer) to start or retry the link: the console pauses and waits until the other console also chooses it, then both resume linked. Change it again to cancel.
- gpSP: ROM sharing on by default: if the other console lacks the game it is sent into its RAM only (never stored), with progress; option "Share my ROM for the link" to turn it off.
- Removed leftover options (restore cores inside Wi-Fi, set-default flow). Faster power/caps checks.

## Earlier development (v0.6, v0.7 — no longer published)
Not released any more; v0.8 replaces them. Main steps: gpSP "Two local GBAs" between two consoles (replica session,
recompiler on every copy, hidden copy parked between sessions so memory stays flat); Gambatte Direct Link Auto;
protocol v2 (session id + HMAC-SHA256 on every packet, size limits, peer filtering, session key only in a 0600 file);
Cable Link protection (quick menu and game-altering functions end the link on both consoles); ARM cores built against
glibc 2.28 with a load probe; core installer that replaces the system's gpSP/Gambatte in place with backup and restore;
privileged broker with a closed list of operations; SDL2 app (EN/ES) with pixel-art scenes; PortMaster and muOS packages.
