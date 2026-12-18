# Melee on PixelTether: the patch model

Status: design, 2026-12-18. Nothing here is released.

## What it is

The native Melee port for PortMaster (github.com/zalo/melee, branch `release`) is installed by PortMaster as usual.
PixelTether then applies its own patch: our build of `melee.aarch64` from the same source plus a small patch set,
which replaces the port's binary (the original is kept as `melee.aarch64.orig`) and adds our launcher hook. The game
data stays the user's own disc image (Melee US 1.02, GALE01) in the port's `assets` folder; PixelTether never
downloads, ships or touches game data.

Why a rebuild and not an injected library: the release binary is a stripped PIE whose netplay and pad functions
(`MeleeNativeNetplayPads`, `MeleeNativePADRead`) are internal, so they cannot be interposed with LD_PRELOAD.

## Versions

- A patch release names the upstream tag it was built from (e.g. `portmaster-20261022-f95da42`) and that tag's
  `melee/version.txt` and the SHA-256 of the original `melee.aarch64`.
- The console app applies the patch only when the installed port matches that tag. After a PortMaster update the
  binary is the original again: the app shows "patch not applied" and offers a re-apply once a patch for the new tag
  is published.
- Our changes live as a patch series on top of the upstream tag (`third_party/melee-patches/*.patch`); a new upstream
  tag means rebasing the series, rebuilding and publishing only the Melee component.

## One binary for every console

Every console in a match must run the same binary: different compiler flags (FMA contraction, vectorisation) can change
float results and desync the lockstep. Upstream already builds for `-mcpu=cortex-a35+nocrypto` (ARMv8.0, the
RK3326's A35), which runs unchanged on the H700 (A53) and RK3566 (A55), and links the sysroot's libm statically so
every firmware runs identical math. We keep that: per-device tuning happens at run time (internal resolution, effects),
never in the simulation.

## Multiplayer

- Console to console (2 players): the port's own lockstep (`native/netplay_session.*`), driven by our launcher with
  `MELEE_ONLINE_ROLE/PEER/PORT/DELAY/MELEE_TEST_SEED` from the PixelTether link (no in-game lobby needed).
- Phone game room (up to 4 players): a new session transport that speaks the pt_host generic lockstep room (the
  Android "Game room": inputs only, no ROM, no state upload) instead of one UDP peer; each console plays its own port
  (0..3) and receives the merged four-port input per poll. Seed and the host's save travel as Player 1's options blob.
- Phase 1: the phone only hosts the game room. Later phase: the phone joins as one more player (Melee running in the
  APK with its own controller), which needs an Android build of the port with the same determinism (static libm,
  same compiler flags) as the consoles. In that phase other phones can also join the room (the same way they join
  console rooms today) and play from their own Melee APK, mixed with consoles, up to 4 players in total.
- Same determinism requirements as upstream: same binary, same seed, same save, deterministic I/O.

## Screen shapes (3:2, 4:3, 16:9)

Upstream renders 4:3 and pillarboxes. The patch adds render-only widescreen:

- The simulation keeps 4:3: `cm_803BCB64.aspect` (camera targeting and bounds in `cm/camera.c`) is not changed, so
  consoles with different screens stay in sync.
- The 3D projection is widened only when the GX projection matrix is built (`makeProjectionMtx`, `cobj.c`): the
  perspective aspect is multiplied by `screen_aspect / (4/3)`, showing more of the stage at the sides instead of
  stretching.
- 2D (ortho) cameras keep their height and grow in width around the centre, so menus and text are not stretched.
- The in-match HUD (player damage/stock panels, timer) is spread towards the screen edges by the same factor
  (positions only, cosmetic, never read by the simulation).
- Known limits: stages cull for 4:3, so objects can pop in at the extreme edges; full-screen 2D backgrounds of some
  menus stay 4:3 with borders.
- Per screen: 4:3 (640x480, 320x240) unchanged; 3:2 (480x320) factor 1.125; 16:9 (1280x720, 854x480) factor 1.333.

### Choosing the format before the game starts

Opening Melee from Ports first shows a small PixelTether menu (our console UI in a pre-launch mode, gamepad driven,
same look as the app), before the game binary starts:

- **Screen format:** *Original 4:3* (default) or *Adaptive (EXPERIMENTAL)*, with one line saying what adaptive does
  and that edges may pop in. On a 4:3 screen the choice is shown but has no effect.
- **Play:** *Solo (this console only)* / *Link with a console (2P)* / *Phone game room (up to 4P)*; the last two
  only when a link or room is up, otherwise shown greyed with why.
- **Controls:** layout preset (*GameCube-like* default, *Face buttons swapped (A/B, X/Y)*, *Jump on shoulder*) or
  *Custom*: press each GameCube button in turn to map it; a test screen shows the pad live. Stored per console model.
  Applied before the pad reaches the game, so it is local and never affects other players.
- **Sticks:** dead zone (0-30 %, default 10 %), outer range (handheld sticks rarely reach a GameCube stick's full
  throw: scale so a full push reads as full, default auto from a quick calibration), *D-pad as main stick* on/off
  (for consoles without sticks), C-stick source (*right stick* / *face buttons with a modifier*), shown live on the
  pad test screen with the raw and the result. Calibration: rotate the stick once, release.
- **Triggers:** digital-trigger consoles send L/R as *full press* (default) or *light shield* value; analog triggers
  get a threshold slider.
- All pad processing happens on this console before the pad is sent, so it is local and the shared input stays
  identical on every console.
- **Audio:** volume of music and effects.
- **Performance:** *Auto (by console)* default, *Quality*, *Performance*. Auto picks internal resolution and effects
  from the detected SoC (RK3326 lowest, H700 middle, RK3566 highest). Render-only.
- **Show FPS / ping:** on/off.
- **Rumble:** on/off (where the console has a motor).
- **Online input delay:** *Auto* (default, from the measured round trip) or 1..8 frames; only for the room host /
  link host, the others follow it.
- **Gameplay options that change the simulation** (e.g. UCF) are taken from the host in a match and shown read-only to
  the others, so everyone runs the same rules.
- **Auto-start:** a countdown (8 s) starts with the remembered choices; any button press stops the countdown so the
  user can browse; *Start game* launches; B quits back to Ports.
- All choices are remembered (in the app's own settings, not in the port's files).
- The choice reaches the game as an environment variable (`PT_MELEE_SCREEN=original|adaptive`); the game reads it once
  at boot. It is purely visual, so two consoles in a match may choose differently.

## Console app implementation (v0.11, 2026-12-18)

- `backend/melee.py` (`ptctl melee status [--check] | apply | remove`, `ptctl melee-prelaunch --env-file F`): finds the
  port (`<ports>/melee/melee.aarch64`, the ports folder next to the app first, then the known firmware roots; the
  launcher `Melee.sh` next to it or in the muOS `ROMS/Ports`), reports `not_installed | original | patched |
  patch_outdated` (marker `melee/.pixeltether-patch` + SHA-256 of the binary), downloads the patch release
  (`melee-vX.Y.Z`, manifest kind `patch`, validated by `corecatalog.validate_patch`), verifies it, keeps the original as
  `melee.aarch64.orig`, installs our binary + `melee/pixeltether/prelaunch.sh`, and adds ONE line (marker comment
  `# PixelTether-melee-hook`) before the line of `Melee.sh` that starts the binary; a copy of the stock script is kept as
  `Melee.sh.pixeltether-orig`. Remove restores everything. Disc images are only listed by name, never read.
- Patch release manifest (release notes, block ```json pixeltether-components): `schema 1, kind "patch", core "melee",
  name, version, min_app, asset (zip), upstream_tag, orig_sha256, orig_size, binary "melee.aarch64", files
  {"melee.aarch64": {sha256, size}}`. The zip holds `melee.aarch64` (optionally inside one folder).
- Pre-launch menu (`ui/melee_screens.py`, choices in `ui/melee_menu.py`, saved in the app's settings.json "melee"; the
  controls per console model). The helper runs `ptctl melee-prelaunch`, which starts the app with
  `--melee-prelaunch --melee-env F`; the app writes F (`export NAME='value'` lines, strictly sanitised) and exits: 0 start,
  1 back to Ports (F then holds `PT_MELEE_BACK=1`), anything else = the helper starts the game as stock.
- Env contract with the game (see the docstring of `ui/melee_menu.py`): `PT_MELEE_MODE solo|link|room`, `PT_MELEE_SCREEN
  original|adaptive`, `PT_MELEE_PERF auto|quality|performance`, `PT_MELEE_DEADZONE 0-30`, `PT_MELEE_STICK_RANGE 0.5-1.0`,
  `PT_MELEE_DPAD_STICK 0|1`, `PT_MELEE_CSTICK right|buttons`, `PT_MELEE_TRIGGER full|light`,
  `PT_MELEE_TRIGGER_THRESHOLD 0-255`, `PT_MELEE_MAP "A=A,B=B,...,RIGHT=RIGHT"` (GameCube button = physical source),
  `PT_MELEE_RUMBLE`, `PT_MELEE_SHOW_FPS`, `PT_MELEE_VOLUME_MUSIC`, `PT_MELEE_VOLUME_SFX`; link / room also
  `MELEE_ONLINE_ROLE host|guest|room`, `MELEE_ONLINE_PEER`, `MELEE_ONLINE_PORT`, `MELEE_ONLINE_DELAY` (host / room
  only), `MELEE_TEST_SEED` (link host only). `link_session_env()` is the TODO hook that will carry the seed (and the
  host's save) to the guest over our link; it returns `{}` for now.
