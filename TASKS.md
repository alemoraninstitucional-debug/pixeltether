# TASKS — PixelTether v0.7

Status: done (with the evidence level reached) · partial · pending · blocked (needs hardware).

## P0
| Task | Status | Evidence |
|---|---|---|
| ABI: ARM cores for glibc ≥ 2.28, packager ABI gate | done (compiled, QEMU) | `scripts/build_all.sh` output, `packaging/build_package.py` |
| Dual DRC (both GBAs on the recompiler, both consoles) | done (local, QEMU) | `logs/t_sec/*` with `DRC=enabled` |
| Determinism (state hashes, lockstep, deterministic RTC) | done (local, QEMU) | pt_duo run/reconnect, `bad=0` |
| Protocol security v2 (HMAC tags, limits, peer filter, session.json 0600) | done (local, QEMU, loopback) | fuzz ~1400–1900 forged datagrams, wrong key → "Connection not found." |
| Cable Link protection (quick menu, game-altering functions end the link) | done (local, QEMU) | savestate/loadstate/cheat/reset scenarios, link ends in 14–85 ms |
| Core installer (replace anywhere, backup, restore, "already installed") | done (fake firmware trees) | `backend/tests/test_cores_replace.py` |
| Save protection (in-game saves never blocked; frontend protection restores settings) | done (local) | `test_protection_apply.py` |
| Full source + licenses | done | `licenses/`, `PixelTether-v0.7-Source.zip`, GitHub (private) |

## P1
| Task | Status | Evidence |
|---|---|---|
| Memory stable across link/unlink cycles | done (x86_64 local; ARM guest-only under QEMU) | `docs/BENCHMARK-MEMORY.md` |
| Input buffer 0–3 / automatic | done (local) | buf0/buf3/bufauto scenarios |
| Hidden copy skips video and audio output | done (since v0.6) | `suppress_video_output` via `GET_AUDIO_VIDEO_ENABLE = 0` |
| Broker closed privilege list | done (local) | `test_broker_ops.test_elevate_allow_list` |
| Diagnostics kit | done | `packaging/diagnostics/pt_collect.sh` |
| Docs §33 | done | README, AGENTS, TASKS, CHANGELOG, docs/* |

## Pending / not done
| Task | Status | Note |
|---|---|---|
| RWX / W^X study for the JIT on hardened kernels | pending | the JIT maps RWX; no W^X device was available to test |
| Resync after a hash mismatch (instead of ending the link) | pending | current behaviour: end the link cleanly on both consoles |
| Mixed ARM32 ↔ ARM64 pair on two devices | blocked (B1) | only x86_64 ↔ QEMU runs |
| Benchmarks A–G on devices (CPU, latency, battery, temperature) | blocked (B1) | only x86_64 relative numbers |
| Intermittent arm64 QEMU stall (1/383) | open | diagnostics added; see KNOWN-ISSUES |
| Physical tests: H700, RK3326, RK3566 | blocked (B1) | needs the user's devices |
| Verify firmware paths on real firmwares | blocked (B5) | |
| Validate port.json with PortMaster tooling, real screenshots | pending | before a public release |
