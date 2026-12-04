PixelTether v0.7 - Diagnostics kit

  pt_collect.sh         run on the console as the normal user:  sh pt_collect.sh /path/to/PixelTether
                        Writes pixeltether-diag-<date>.txt (mode 600) in the current folder with:
                        OS/firmware, kernel, CPU, memory, glibc, mounts (ro/rw), RetroArch version,
                        gpSP/Gambatte core paths + sha256 + pt_probe load result, app status and logs.
                        It never collects ROMs, saves, BIOS, savestates, passwords, Wi-Fi keys or
                        session keys (key/password/token fields are redacted). Read it before sharing.
  KNOWN-ISSUES.md       known problems and devices that have not been tested.
  BENCHMARK-MEMORY.md   memory measurements and how to reproduce them.

Network latency/throughput diagnostics are inside the app (Wi-Fi Direct menu > Diagnostics).
Only reports produced on a real console count as physical evidence.
