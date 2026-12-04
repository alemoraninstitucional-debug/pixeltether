#!/bin/sh
# PixelTether v0.8 diagnostics collector (POSIX sh, runs as the normal user, needs no root).
# Usage: sh pt_collect.sh [app_dir]     Output: ./pixeltether-diag-<date>.txt
# Collects: OS/firmware, kernel, CPU, memory, glibc, mounts (ro/rw), RetroArch version,
# installed libretro core names + sha256 + pt_probe result, PixelTether status and recent log lines.
# Never collects: ROMs, saves, BIOS, savestates, passwords, Wi-Fi keys, session keys.
# Read the file before sharing it.
APP=${1:-$(cd "$(dirname "$0")/.." 2>/dev/null && pwd)}
OUT="./pixeltether-diag-$(date +%Y%m%d-%H%M%S).txt"
redact() { sed -E 's/("?(psk|password|passphrase|session_key|key|token|secret)"?[[:space:]]*[:=][[:space:]]*)"?[^",[:space:]]+"?/\1"<redacted>"/Ig'; }
sec() { printf '\n===== %s =====\n' "$1"; }
{
  echo "PixelTether diagnostics v0.8  $(date -u +%Y-%m-%dT%H:%M:%SZ)"
  sec "os"; cat /etc/os-release 2>/dev/null; cat /etc/version /usr/share/version 2>/dev/null | head -3
  sec "kernel"; uname -a
  sec "cpu"; grep -m4 -E 'model name|Hardware|CPU part|Features' /proc/cpuinfo 2>/dev/null; nproc 2>/dev/null
  sec "memory"; grep -E 'MemTotal|MemAvailable|SwapTotal' /proc/meminfo
  sec "glibc"; (ldd --version 2>&1 || true) | head -1
  sec "mounts"; grep -vE ' (proc|sysfs|devpts|cgroup2?|tmpfs|debugfs|tracefs|securityfs|pstore|configfs) ' /proc/mounts | awk '{print $2, $3, $4}' | cut -c1-160
  sec "retroarch"; for r in retroarch /usr/bin/retroarch /opt/muos/bin/retroarch; do command -v "$r" >/dev/null 2>&1 && { "$r" --version 2>&1 | head -2; break; }; done
  sec "libretro cores (names, sha256, load probe)"
  for d in /usr/lib/libretro /usr/lib64/libretro /opt/muos/core /mnt/mmc/MUOS/core /storage/.config/retroarch/cores \
           "$HOME/.config/retroarch/cores" /usr/share/libretro/cores "$APP/cores"; do
    [ -d "$d" ] || continue
    find "$d" -maxdepth 3 \( -iname 'gpsp*.so' -o -iname 'gambatte*.so' \) 2>/dev/null | while read -r f; do
      s=$(sha256sum "$f" 2>/dev/null | cut -c1-16)
      p=""; arch=$(uname -m); [ "$arch" = armv7l ] && arch=armhf
      [ -x "$APP/bin/$arch/pt_probe" ] && p=$("$APP/bin/$arch/pt_probe" "$f" 2>&1 | head -c 300)
      echo "$f sha256=$s $p"
    done
  done
  sec "pixeltether status"; for f in "$APP/conf/status.json" "${XDG_RUNTIME_DIR:-/tmp}/pixeltether/status.json"; do [ -r "$f" ] && redact < "$f"; done
  sec "pixeltether logs (last 200 lines each)"
  for f in "$APP"/conf/*.log "$APP"/logs/*.log; do [ -r "$f" ] && { echo "--- $f"; tail -n 200 "$f" | redact; }; done
} > "$OUT" 2>&1
chmod 600 "$OUT"
echo "written: $OUT (review it before sharing)"
