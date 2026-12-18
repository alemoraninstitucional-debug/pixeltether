# Native games on the phone (Melee first, SpaghettiKart and others later)

Status: design, 2026-12-18. Nothing here is released.

## What the user gets

- In PixelTether Room (Android) a "Native games" section next to the emulated systems. Melee is the first entry.
- It asks only for the user's own game file (Melee: the US 1.02 disc image, GALE01), checks it is the right one
  (header id, no upload, no copy outside the app's storage unless the user picks "copy into the app"), and plays like
  the emulators: on-screen controller or a physical controller (chosen in the game's menu, remembered), the same
  pad editor as the emulators.
- Multiplayer only online: when the phone is a player in a Game room (its own room, "play on this phone" on, or another
  phone's / console's room it joined). No local split-pad multiplayer on one phone.
- No game data is downloaded or shipped; each player brings their own file.

## The protocol: PixelTether Native Game (PTNG)

The same thing the Melee console patch does, made generic so every native port uses one small C library and one app
integration:

- `libptng` (C, our code, built from src/pt_host client sources): join a Game room (address, session id, key from the
  link / app), identity (`sys` = game id like `melee`, `spaghettikart`; core identity = `<game> <binary digest>` so
  only identical builds meet; game hash 0, each player's own file), pad size per game (Melee 8 bytes), per-poll
  input exchange with the room's adaptive delay, Player 1's options blob (seed, save, rules), state-hash reports and
  desync notices. Already implemented and tested for Melee in native/netplay_room.* of the Melee patch; PTNG is that
  code with the Melee specifics moved behind a few callbacks.
- On Android a game is a native module (`lib<game>.so` + small manifest: id, name, file kinds and checks, pad layout
  for the on-screen controller, max players) loaded by one generic `NativeGameActivity` (SDL3 Android activity +
  our overlay controller + PTNG). The room side needs nothing new: the generic Game room already takes any `sys`.
- Consoles use the same library inside each patched port, so console and phone players meet in the same room.

## Determinism between phones and consoles

Phones and consoles must compute the same game: same source, same compiler (clang) and flags, `-ffp-contract=off`,
and the same math library. Upstream links glibc 2.30's libm statically on consoles; bionic (Android) is a different
libm. Plan: both builds use one vendored math library compiled from source into the game (for example glibc's binary32
functions extracted, or correctly rounded implementations), so every device runs identical math; the console patch
switches to it at the same time, so the patched console binary and the APK module are built from one tree and can be
checked frame by frame with the port's determinism test (`[state-hash]` lines) on PC (x86 and aarch64 under qemu).

## Phases

1. Feasibility: build the port for Android arm64 (NDK, SDL3 Android, Aurora + Dawn GLES) as `libmelee.so`, start it
   from a minimal activity on a phone with a disc image (user's own, on the user's phone).
2. Determinism: vendored libm + flags on both builds; PC test that console and Android builds give identical hashes.
3. PTNG library extracted from the Melee room transport; Melee patch moved onto it.
4. APK: Native games section, file picker + check, NativeGameActivity, on-screen controller layout for a GameCube pad
   (stick, C-stick, A big, B, X/Y, Z, L/R analog, Start), physical controller choice, settings like the console menu
   (screen format, dead zone, performance), play-on-phone in the Game room.
5. Second game (SpaghettiKart port) to prove the protocol is generic.
