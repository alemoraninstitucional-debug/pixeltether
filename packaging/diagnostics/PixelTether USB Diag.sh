#!/bin/bash
# PixelTether USB diagnostics: read-only. Writes pixeltether-usb-diag.txt into the pixeltether
# folder (or next to this script if that folder is missing). Changes nothing on the console.
HERE="$(cd "$(dirname "$0")" && pwd)"
DEST="$HERE"
for d in "$HERE/pixeltether" "$HERE/PixelTether"; do [ -d "$d" ] && [ -w "$d" ] && { DEST="$d"; break; }; done
OUT="$DEST/pixeltether-usb-diag.txt"
sec() { echo; echo "===== $1"; }
{
  echo "PixelTether USB diagnostics $(date '+%Y-%m-%d %H:%M:%S')"
  sec "system";        uname -a; cat /etc/os-release 2>/dev/null | head -4; id
  sec "device model";  cat /proc/device-tree/model 2>/dev/null; echo
  sec "udc";           ls -la /sys/class/udc 2>&1
  sec "usb_role";      for r in /sys/class/usb_role/*; do [ -e "$r" ] && echo "$r: $(cat "$r/role" 2>&1)"; done
  sec "configfs";      mount | grep -E "configfs|functionfs" ; ls /sys/kernel/config 2>&1; ls /sys/kernel/config/usb_gadget 2>&1
  sec "dr_mode";       find /proc/device-tree -name dr_mode 2>/dev/null | while read f; do echo "$f = $(tr -d '\0' < "$f")"; done
  sec "dwc / otg";     ls -d /sys/bus/platform/devices/*dwc* /sys/bus/platform/devices/*usb* 2>/dev/null
                       for f in /sys/devices/platform/*/*/otg_mode /sys/devices/platform/*/otg_mode /sys/kernel/debug/*dwc3*/mode; do [ -e "$f" ] && echo "$f = $(cat "$f" 2>&1)"; done
  sec "kernel config"; if [ -r /proc/config.gz ]; then zcat /proc/config.gz | grep -E "USB_GADGET|USB_CONFIGFS|USB_F_|LIBCOMPOSITE|FUNCTIONFS|CONFIG_TUN|DWC2|DWC3|ROLE_SWITCH|USB_OTG"; else echo "no /proc/config.gz"; fi
  sec "modules";       lsmod 2>/dev/null | grep -iE "composite|usb_f|dwc|tun|gadget|ffs"; ls /lib/modules/$(uname -r)/kernel/drivers/usb/gadget 2>&1 | head -40
  sec "tun";           ls -la /dev/net/tun 2>&1
  sec "regulators";    for r in /sys/class/regulator/*; do echo "$(cat $r/name 2>/dev/null) state=$(cat $r/state 2>/dev/null) uV=$(cat $r/microvolts 2>/dev/null)"; done
  sec "sunxi usbc0";   for d in /sys/devices/platform/soc*/usbc0 /sys/devices/platform/soc*/*/usbc0 /sys/bus/platform/devices/*usbc0*; do [ -e "$d" ] && { echo "$d:"; ls -la "$d/" 2>&1; for f in otg_role usb_host usb_device usb_null; do [ -f "$d/$f" ] && echo "  $f = $(cat "$d/$f" 2>&1)"; done; }; done
  sec "platform usb";  ls /sys/bus/platform/devices/ 2>/dev/null | grep -i usb
  sec "drivevbus consumers"; for r in /sys/class/regulator/*; do case "$(cat $r/name 2>/dev/null)" in *drivevbus*) echo "$(cat $r/name) ($r) state=$(cat $r/state 2>/dev/null) num_users=$(cat $r/num_users 2>/dev/null)"; ls -la "$r/" 2>&1 | grep -- "->";; esac; done
  sec "power_supply";  for p in /sys/class/power_supply/*; do echo "$(basename $p) type=$(cat $p/type 2>/dev/null) online=$(cat $p/online 2>/dev/null)"; done
  sec "extcon";        for e in /sys/class/extcon/*; do echo "$(basename $e) $(cat $e/name 2>/dev/null): $(cat $e/state 2>/dev/null | tr '\n' ' ')"; done
  sec "typec";         ls /sys/class/typec 2>&1
  sec "net";           ip -br link 2>&1; ip -br addr 2>&1
  sec "usb devices";   for d in /sys/bus/usb/devices/*; do [ -e "$d/idVendor" ] && echo "$(basename $d) $(cat $d/idVendor):$(cat $d/idProduct) $(cat $d/product 2>/dev/null)"; done
  sec "dmesg usb";     dmesg 2>/dev/null | grep -iE "dwc|udc|gadget|otg|usb_role|configfs" | tail -40
} > "$OUT" 2>&1
sync
echo "Saved: $OUT"
sleep 2
