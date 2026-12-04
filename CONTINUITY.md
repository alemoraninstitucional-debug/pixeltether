# CONTINUITY — PixelTether v0.7 (updated 2026-12-03, evening)

## Request
Full v0.7 spec (§1-37), then upload everything to GitHub (private) with a bilingual README,
artwork (generic handhelds + USB-C cable link + Wi-Fi) and a release with the compiled output:
both cores (gpSP, Gambatte; aarch64 + armhf) and both apps (PortMaster zip, muOS muxapp).
Replies to the user in Spanish. Never invent results; nothing has run on real hardware.

## Done
- Everything in ESTADO-REAL.md. gpSP committed locally (6bd3e02). Gambatte commits up to 4adaa43.
- ARM memory: growth under QEMU is QEMU itself; guest-only (MEM=guest) 100 cycles flat on armhf/arm64.
- Broker elevation allow-list; packager ABI gate (it used to pick the glibc 2.38 Gambatte build).
- scripts/build_all.sh, test_all.sh, package_all.sh; packaging/diagnostics/pt_collect.sh;
  licenses/ (GPL-2.0, Terminus OFL 1.1); docs README (EN/ES), AGENTS, TASKS, CHANGELOG, BUILD,
  ARCHITECTURE, KNOWN-ISSUES, BENCHMARK-MEMORY; assets/ from tools/make_art.py.
- tools/make_repo.sh -> /root/gbl/repo-v07 (clean export + patches/); tools/publish_github.sh.

## Next
1. test_all full run result (logs/test_all/) -> fix anything failing.
2. scripts/package_all.sh -> dist/v0.7; copy to C:\IA\gbl\PixelTether-v0.7.
3. User runs `gh auth login` (WSL, root); then tools/publish_github.sh (private repo "pixeltether",
   release v0.7.0 pre-release with the 2 apps + 2 core zips + SHA256SUMS).
