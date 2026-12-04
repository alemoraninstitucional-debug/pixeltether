# AGENTS.md — rules for anyone (human or AI) working on PixelTether

## Read first
`CONTINUITY.md` (current state), `ESTADO-REAL.md` (evidence per feature), `docs/KNOWN-ISSUES.md`,
`DECISIONS.md`, `BLOCKERS.md`, `docs/V07-CONTRACT.md` (interfaces between parts).

## Hard rules
- Never claim a result you did not run. Label evidence: implemented / compiled / local / QEMU /
  loopback / fake firmware / firmware / physical. Nothing has reached firmware or physical yet.
- No games, BIOS images, savestates or RetroArch binaries in the tree, packages or repository.
  Test ROMs are assembled from `tests/roms/*.s`.
- No passwords, tokens or keys in code, logs or commits. Never guess passwords. The session key lives
  only in `session.json` (0600).
- Privileged code: only `backend/broker.py` elevates, through a closed list. Never accept commands
  from the remote console, never `chmod 777`, never edit sudoers globally, never disable PolicyKit,
  never remount or write to read-only filesystems, no `drop_caches`, no permanent swap/VM changes,
  no permanent kernel changes, never replace RetroArch.
- Never "fix" a problem by disabling the DRC; the interpreter stays as a differential reference.
- The quick-menu hotkey is never blocked: opening the menu ends the link on both consoles (400 ms rule,
  intentional). Game-altering frontend functions end a replicated link, then run. Normal game buttons
  and in-game saves are never blocked.
- UI: English first, Spanish optional, language persisted; no technical knobs in normal menus.
- Product name PixelTether; no console-maker marks in product, app or core names.

## Layout
`src/gpsp`, `src/gambatte` (own git: upstream + PixelTether commits), `src/app/pixeltether`
(app), `src/probe` (pt_probe), `tests/` (harnesses, test ROM sources), `tools/` (build/test/patch
scripts), `scripts/` (build_all, test_all, package_all), `packaging/`, `docs/`, `licenses/`.

## Workflow
Patch the cores with a script in `tools/patch_*.py` (idempotent, asserts its anchor), rebuild with
`scripts/build_all.sh`, run `scripts/test_all.sh`, then commit inside the core's repository.
