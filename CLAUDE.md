# PixelTether — essential rules (v0.7)

Product: **PixelTether** — "Plug & Play & Transfer". (Formerly "Game Boy Link"; renamed to avoid trademarks. Never use Nintendo marks in product/app/core names; describe compatibility only nominatively, e.g. "for GB/GBC/GBA games".)

- Work tree: WSL distro `Ubuntu-24.04-SOD-Recovery`, `/root/gbl/v07` (Windows: `\\wsl.localhost\Ubuntu-24.04-SOD-Recovery\root\gbl\v07`). Deliverables are copied to `C:\IA\gbl`.
- Drive C: is not auto-mounted there: `mount -t drvfs 'C:\' /mnt/cc` (root).
- Run bash through script files in `tools/` (PowerShell→wsl quoting breaks `|`, `$`).
- gpSP tree `src/gpsp` has its own git: base commits = upstream + v0.5 generic + headless patches; everything after is v0.6.
- Never claim physical/H700/firmware results without hardware evidence. Label: implemented / compiled / local test / QEMU / simulated network / firmware / physical.
- Keep the interpreter path intact as differential reference. Never "fix" by disabling DRC.
- UI: English first, Spanish optional, language persisted. No technical knobs in normal menus.
- Publish only what the user authorized (2026-12-03: private GitHub repo + v0.7 pre-release). No ROM/BIOS distribution.
- Model routing: see MODEL-USAGE.md. Continuity: CHECKPOINT.md first.
