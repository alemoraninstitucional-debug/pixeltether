# MODEL-USAGE — how work was routed in v0.6

Policy (CLAUDE.md): Haiku for cheap lookups, Sonnet for main development, Opus only for hard
problems. Agent definitions: `.claude/agents/scout-haiku.md`, `dev-sonnet.md`, `specialist-opus.md`.

| Work | Model | Why |
|---|---|---|
| Firmware path / doc research (early) | Haiku (scout) | Read-only lookups |
| SDL2 UI, locales, previews | Sonnet (agent) | Bulk app development |
| Network backend (ptctl, linkd, Wi-Fi Direct / USB / SoftAP / LAN) | Sonnet (agent) | Bulk development |
| Firmware adapters, core installer, packaging | Sonnet (agent) | Bulk development |
| Gambatte Direct Link Auto | Sonnet (agent) | Bulk development |
| gpSP replica protocol, determinism, DRC/JIT placement, lockstep, benchmarks, integration | Opus (main session) | Hard debugging: cross-engine divergence, dlmopen JIT layout, QEMU-only failures |

Honest note: the main orchestrating session ran on Opus throughout, including routine steps
(builds, doc edits) that a cheaper model could have done. Token counts are not recorded here.
