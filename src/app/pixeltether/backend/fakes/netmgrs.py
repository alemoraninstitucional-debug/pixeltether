"""Fake NetworkManager / ConnMan / iwd command line tools (simulation only, no radio involved).

Each script logs its argv to $FAKE_LOG and keeps its state in a directory given by an environment
variable, so tests can inspect what the backend asked for and what is left after a restore.
"""

NMCLI_SCRIPT = r"""#!/bin/bash
# fake nmcli (NetworkManager): state in $FAKE_NM (cons = "name iface cidr mode psk", active = tab list)
echo "nmcli $*" >> "$FAKE_LOG"
d="$FAKE_NM"; mkdir -p "$d"
[ "$1" = "-w" ] && shift 2
case "$*" in
  "-t -f RUNNING general") [ -f "$d/stopped" ] && echo "not running" || echo running; exit 0;;
  "-t -f DEVICE,TYPE,STATE device") printf 'wlan0:wifi:connected\nlo:loopback:unmanaged\n'; exit 0;;
  "-t -f UUID,TYPE,DEVICE connection show --active") [ -f "$d/active" ] && cat "$d/active"; exit 0;;
  "-t -f SSID device wifi list "*) cat "$d/ssids" 2>/dev/null; exit 0;;
  "connection delete "*)
    n="$3"
    if grep -q "^$n " "$d/cons" 2>/dev/null; then
      grep -v "^$n " "$d/cons" > "$d/cons.new"; mv "$d/cons.new" "$d/cons"; echo "Connection '$n' deleted."; exit 0
    fi
    echo "Error: unknown connection '$n'."; exit 10;;
  "connection add "*)
    shift 2; iface=""; name=""; cidr=""; mode="sta"; psk=""
    while [ $# -gt 0 ]; do
      case "$1" in ifname) iface="$2";; con-name) name="$2";; ipv4.addresses) cidr="$2";;
        802-11-wireless.mode) mode="$2";; 802-11-wireless-security.psk) psk="$2";; esac
      shift
    done
    echo "$name $iface $cidr $mode $psk" >> "$d/cons"; echo "Connection '$name' added."; exit 0;;
  "connection up uuid "*) echo "$4:802-11-wireless:wlan0" > "$d/active"; exit 0;;
  "connection up "*)
    if [ -n "$FAKE_NM_UP_RC" ] && [ "$FAKE_NM_UP_RC" != 0 ]; then echo "Error: Connection activation failed."; exit "$FAKE_NM_UP_RC"; fi
    line=$(grep "^$3 " "$d/cons") || { echo "Error: unknown connection"; exit 10; }
    set -- $line
    echo "$2 $3" >> "$FAKE_IP_STATE"
    echo "ffffffff-0000-4000-8000-000000000001:802-11-wireless:$2" > "$d/active"
    exit 0;;
  "connection down "*)
    line=$(grep "^$3 " "$d/cons") || { echo "Error: unknown connection"; exit 10; }
    set -- $line
    grep -vx "$2 $3" "$FAKE_IP_STATE" > "$FAKE_IP_STATE.new" 2>/dev/null; mv "$FAKE_IP_STATE.new" "$FAKE_IP_STATE"
    rm -f "$d/active"; exit 0;;
esac
exit 0
"""

CONNMANCTL_SCRIPT = r"""#!/bin/bash
# fake connmanctl: $FAKE_CM/services (visible services), $FAKE_CM/inrange (SSIDs a provisioned file can
# see), tether, connected, disconnected
echo "connmanctl $*" >> "$FAKE_LOG"
d="$FAKE_CM"; mkdir -p "$d"
hex() { printf %s "$1" | od -An -tx1 | tr -d ' \n'; }
case "$1" in
  technologies) printf '/net/connman/technology/wifi\n  Name = WiFi\n  Type = wifi\n  Powered = True\n  Connected = False\n  Tethering = False\n'; exit 0;;
  enable) echo "Error wifi: Already enabled"; exit 1;;
  scan) echo "Scan completed for wifi"; exit 0;;
  services)
    cat "$d/services" 2>/dev/null
    for f in "$CONNMAN_DIR"/pixeltether-*.config; do
      [ -f "$f" ] || continue
      n=$(sed -n 's/^Name = //p' "$f")
      grep -qx "$n" "$d/inrange" 2>/dev/null && printf '    %-20s wifi_001122334455_%s_managed_psk\n' "$n" "$(hex "$n")"
    done
    exit 0;;
  tether)
    if [ "$3" = on ]; then echo "$4 $5" > "$d/tether"; mkdir -p "$FAKE_SYSFS/tether"; exit 0; fi
    if [ -f "$d/tether" ]; then rm -f "$d/tether"; rmdir "$FAKE_SYSFS/tether" 2>/dev/null; exit 0; fi
    echo "Error: not tethering"; exit 1;;
  connect)
    echo "$2" >> "$d/connected"
    case "$2" in *_001122334455_*) echo "wlan0 192.168.77.2/24" >> "$FAKE_IP_STATE";; esac
    echo "Connected $2"; exit 0;;
  disconnect)
    echo "$2" >> "$d/disconnected"
    grep -vx "wlan0 192.168.77.2/24" "$FAKE_IP_STATE" > "$FAKE_IP_STATE.new" 2>/dev/null; mv "$FAKE_IP_STATE.new" "$FAKE_IP_STATE"
    exit 0;;
esac
exit 0
"""

IWCTL_SCRIPT = r"""#!/bin/bash
# fake iwctl (iwd): state in $FAKE_IWD: mode, ap ("ssid psk"), known, cur (connected network), nets
echo "iwctl $*" >> "$FAKE_LOG"
d="$FAKE_IWD"; mkdir -p "$d"
pass=""
if [ "$1" = "--passphrase" ]; then pass="$2"; shift 2; fi
case "$1" in
  device)
    if [ "$2" = list ]; then
      printf '\033[1;90m                         Devices\033[0m\n----------------------------------------\n'
      printf '  Name   Address            Powered   Adapter   Mode\n----------------------------------------\n'
      printf '  \033[0;37mwlan0\033[0m  aa:bb:cc:dd:ee:ff  on        phy0      %s\n' "$(cat "$d/mode" 2>/dev/null || echo station)"
      exit 0
    fi
    [ "$3" = set-property ] && { echo "$5" > "$d/mode"; exit 0; };;
  ap)
    [ "$3" = start ] && { echo "$4 $5" > "$d/ap"; exit 0; }
    [ "$3" = stop ] && { rm -f "$d/ap"; exit 0; };;
  station)
    case "$3" in
      show) [ -f "$d/cur" ] && printf '  Connected network      %s\n' "$(cat "$d/cur")"; exit 0;;
      get-networks)
        printf '\033[1;90m              Available networks\033[0m\n  Network name   Security   Signal\n'
        while read -r n; do printf '    \033[0m%-16s psk        ****\n' "$n"; done < "$d/nets" 2>/dev/null; exit 0;;
      connect)
        if [ -n "$pass" ]; then echo "$4 $pass" >> "$d/known"; fi
        echo "$4" > "$d/cur"; exit 0;;
      disconnect) rm -f "$d/cur"; exit 0;;
    esac;;
  known-networks)
    [ "$3" = forget ] && { grep -v "^$2 " "$d/known" > "$d/known.new" 2>/dev/null; mv "$d/known.new" "$d/known"; exit 0; };;
esac
exit 0
"""

SCRIPTS = {"nmcli": NMCLI_SCRIPT, "connmanctl": CONNMANCTL_SCRIPT, "iwctl": IWCTL_SCRIPT}
