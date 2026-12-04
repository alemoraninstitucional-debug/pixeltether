**PixelTether v0.7 — pre-release. Not yet tested on a real console. / Aún sin probar en una consola real.**

Link two Linux retro handhelds by USB-C cable or Wi-Fi so GB/GBC/GBA games can use their link-cable features.
Conecta dos portátiles retro Linux por cable USB-C o Wi-Fi para que los juegos de GB/GBC/GBA usen su cable link.

### Files / Archivos
| File | For / Para |
|---|---|
| `pixeltether.zip` | PortMaster app (most firmwares / la mayoría de firmwares) |
| `PixelTether-v0.7-Universal.muxapp` | muOS app |
| `PixelTether-v0.7-cores-aarch64.zip` | gpSP + Gambatte link cores, ARM64 (glibc ≥ 2.28) |
| `PixelTether-v0.7-cores-armhf.zip` | gpSP + Gambatte link cores, ARM32 hard-float (glibc ≥ 2.28) |
| `SHA256SUMS` | checksums / sumas de verificación |

The two apps already contain both cores for both architectures. / Las dos apps ya incluyen los dos cores para ambas arquitecturas.
No games, BIOS or RetroArch included. / No incluye juegos, BIOS ni RetroArch.

### Verified so far / Verificado hasta ahora
- Builds: x86_64, arm64 (GLIBC_2.27), armhf (GLIBC_2.28).
- App: 351 backend + 126 UI tests (fake firmware trees and network tools).
- Gambatte: 271 tests × 5 builds.
- gpSP link on x86_64 and under QEMU (arm64/armhf): sync, reconnect, security fuzzing, Cable Link protection, and 100 link/unlink cycles with flat memory.

### Not verified / Sin verificar
Real devices, real firmwares, real Wi-Fi Direct/USB gadget drivers. See `docs/KNOWN-ISSUES.md`.
Dispositivos y firmwares reales, drivers reales de Wi-Fi Direct/USB. Ver `docs/KNOWN-ISSUES.md`.
