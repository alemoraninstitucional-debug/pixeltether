PixelTether v0.8 - Diagnostics kit

  pt_collect.sh         run on the console as the normal user:  sh pt_collect.sh /path/to/PixelTether
                        Writes pixeltether-diag-<date>.txt (mode 600) in the current folder with:
                        OS/firmware, kernel, CPU, memory, glibc, mounts (ro/rw), RetroArch version,
                        gpSP/Gambatte core paths + sha256 + pt_probe load result, app status and logs.
                        It never collects ROMs, saves, BIOS, savestates, passwords, Wi-Fi keys or
                        session keys (key/password/token fields are redacted). Read it before sharing.
  KNOWN-ISSUES.md       known problems and devices that have not been tested.
  BENCHMARK-MEMORY.md   memory measurements and how to reproduce them.

  PixelTether Diagnostics.sh  copy into ports/ and run it from the Ports menu: writes ports/pixeltether/pixeltether-diag.txt,
                        a read-only, anonymised system report (device, display, input, audio, power, Wi-Fi, USB,
                        kernel, software, privileges, app). Same report as the app's Tools > Diagnostics.
                        Attach pixeltether-diag.txt when you open an issue.

Network latency/throughput diagnostics are inside the app (Wi-Fi Direct menu > Diagnostics).
Only reports produced on a real console count as physical evidence.
