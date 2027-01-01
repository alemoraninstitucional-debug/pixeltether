#!/bin/bash
# Core <-> PixelTether link info across uids (dArkOS: the app and linkd run as root through sudo,
# RetroArch runs as the player, uid 1000). Run as root in WSL. Prints ok:/FAIL: lines, exit 0 = all ok.
#   probe   pt_linkinfo.h (shared by gpSP and Gambatte) file trust matrix: core root/1000/1001,
#           session.json owned 1000/root, bad modes, world-writable dir, symlink, no service
#   linkd   real linkd as root with SUDO_UID=1000 (then without SUDO_UID: player found from a running
#           "retroarch" of uid 1000): owners/modes, link.sock for root / 1000 / refused 1001, survives the
#           app's process group being killed, link lost, service stopped, idle CPU
#   gpsp    real gpSP core (pt_duo): core root + files of uid 1000; core 1000 + root files via link.sock;
#           core 1000 + root files without link.sock (precise reason)
#   gambatte real Gambatte core (gb_duo): the same three
# usage: t_coreipc.sh [x86_64] [probe linkd gpsp gambatte]
export PIXELTETHER_LOGS=1     # core logs are off otherwise (core option "Write Logs")
ARCH=${1:-x86_64}; shift
PHASES=${*:-probe linkd gpsp gambatte}
V=/root/gbl/v07; BK=$V/src/app/pixeltether/backend; BLD=$V/build
T=/tmp/ptipc; rm -rf $T; mkdir -p $T; chmod 755 $T
P=1000; O=1001
AS() { local u=$1; shift; setpriv --reuid=$u --regid=$u --clear-groups "$@"; }
fail=0
ok() { echo "ok:   $*"; }
bad() { echo "FAIL: $*"; fail=1; }
chk() { if eval "$2"; then ok "$1"; else bad "$1 -- ${3:-}"; fi; }

gcc -O1 -Wall -I$V/src/gpsp/libretro -o $T/probe $V/tests/pt_linkinfo_probe.c -pthread || { echo "probe build failed"; exit 2; }
cmp -s $V/src/gpsp/libretro/pt_linkinfo.h $V/src/gambatte/libgambatte/libretro/pt_linkinfo.h \
  && ok "pt_linkinfo.h identical in the gpSP and Gambatte trees" || bad "pt_linkinfo.h copies differ"

KEY=5d1f0c7e2a9b4c3d8e7f6a5b4c3d2e1f0a9b8c7d6e5f4a3b2c1d0e9f8a7b6c5d; SID=a1b2c3d4e5f60718
mkfiles() {  # DIR OWNER_DIR OWNER_SESSION STATE [ROLE LOCAL PEER]
  local d=$1; rm -rf $d; mkdir -p $d; chmod 755 $d
  printf '{"state": "%s", "message": null, "transport": "lan", "role": "%s", "local_ip": "%s", "peer_ip": "%s", "qos": false, "rom_share": true}\n' \
    "$4" "${5:-host}" "${6:-127.0.0.1}" "${7:-127.0.0.1}" > $d/status.json; chmod 644 $d/status.json
  printf '{"session_id": "%s", "session_key": "%s"}\n' $SID $KEY > $d/session.json; chmod 600 $d/session.json
  chown $2:$2 $d $d/status.json; chown $3:$3 $d/session.json
}
probe() {  # UID DIR -> probe output
  if [ "$1" = 0 ]; then PIXELTETHER_STATUS=$2/status.json $T/probe t; else AS $1 env PIXELTETHER_STATUS=$2/status.json $T/probe t; fi
}

# ------------------------------------------------------------------ probe: file trust matrix
if [[ " $PHASES " == *" probe "* ]]; then
  D=$T/m
  mkfiles $D $P $P connected; o=$(probe 0 $D)
  chk "files: core ROOT, session.json of uid 1000 (0600) -> linked (the dArkOS case the old rule refused)" 'grep -q "REASON=0 .*KEYLEN=64" <<<"$o"' "$o"
  chk "  log names owner/mode and the core euid" 'grep -q "session.json uid 1000 mode 0600: trusted (core euid 0)" <<<"$o"' "$o"
  o=$(probe $P $D); chk "files: core 1000, session.json of 1000 -> linked" 'grep -q "REASON=0 .*KEYLEN=64" <<<"$o"' "$o"
  mkfiles $D 0 0 connected; o=$(probe $P $D)
  chk "files: core 1000, session.json of root (0600) -> 'session not readable' with the reason" \
      'grep -q "REASON=4" <<<"$o" && grep -q "uid 0 mode 0600: cannot open (Permission denied; core euid 1000)" <<<"$o"' "$o"
  o=$(probe 0 $D); chk "files: core root, session.json of root -> linked" 'grep -q "REASON=0 .*KEYLEN=64" <<<"$o"' "$o"
  mkfiles $D $P $O connected; o=$(probe $P $D)
  chk "files: core 1000, session.json of another user 1001 -> refused" 'grep -q "REASON=4" <<<"$o"' "$o"
  mkfiles $D $P $P connected; chmod 644 $D/session.json; o=$(probe $P $D)
  chk "files: session.json 0644 -> refused (readable by others)" 'grep -q "REASON=4" <<<"$o" && grep -q "readable by others" <<<"$o"' "$o"
  o=$(probe 0 $D); chk "files: session.json 0644 refused for root too" 'grep -q "REASON=4" <<<"$o"' "$o"
  mkfiles $D $P $P connected; chmod 777 $D; o=$(probe 0 $D)
  chk "files: world-writable directory -> refused" 'grep -q "REASON=4" <<<"$o" && grep -q "world-writable" <<<"$o"' "$o"
  mkfiles $D $P $P connected; mv $D/session.json $T/real.json; ln -s $T/real.json $D/session.json; o=$(probe 0 $D)
  chk "files: session.json symlink -> refused (O_NOFOLLOW)" 'grep -q "REASON=4" <<<"$o"' "$o"; rm -f $T/real.json
  rm -rf $D; mkdir -p $D; chmod 755 $D; o=$(probe $P $D)
  chk "nothing at all -> 'service not running'" 'grep -q "REASON=3" <<<"$o"' "$o"
  mkfiles $D $P $P idle; o=$(probe $P $D)
  chk "status idle and no link.sock -> 'service not running'" 'grep -q "REASON=3" <<<"$o"' "$o"
  mkfiles $D $P $P connected; rm $D/status.json; o=$(probe $P $D)
  chk "session.json without status.json (older test harnesses) -> linked" 'grep -q "REASON=0 .*KEYLEN=64" <<<"$o"' "$o"
  mkfiles $D $P $P connected; o=$(probe $P $D); ls -l $D/core-t.log > /dev/null 2>&1
  chk "core log: core-t.log written in the state dir (no key in it)" \
      '[ -f $D/core-t.log ] && grep -q "link source" $D/core-t.log && ! grep -q $KEY $D/core-t.log'
fi

# ------------------------------------------------------------------ linkd: dArkOS simulation
st() { python3 -c "import json,sys; print(json.load(open(sys.argv[1])).get('state'))" $1/status.json 2>/dev/null; }
waitst() { for i in $(seq ${3:-100}); do [ "$(st $1)" = "$2" ] && return 0; sleep 0.1; done; return 1; }
own() { stat -c '%u %a' $1 2>/dev/null; }
if [[ " $PHASES " == *" linkd "* ]]; then
  S=$T/state; mkdir -p $S; chmod 755 $S
  PORT=$(python3 -c "import socket; s=socket.socket(socket.AF_INET, socket.SOCK_DGRAM); s.bind(('127.0.0.1',0)); print(s.getsockname()[1])")
  ENVS="PT_ALLOW_TEST=1 PT_NO_PAIR=1 PT_STATE_DIR=$S PIXELTETHER_STATUS=$S/status.json PT_PROBE_INTERVAL=0.2 PT_PEER_TIMEOUT=1.5 PT_PORT_DIAG=$PORT PT_LINK_ABSTRACT=0 PT_PROTECTION_FAKE=/nonexistent"
  echo '{"transport": "test-loopback", "action": "start", "local": "127.0.0.1", "peer": "127.0.0.2"}' > $T/req.json
  python3 -c "
import sys, time; sys.path.insert(0, '$BK')
from fakes import EchoPeer
e = EchoPeer('127.0.0.2', $PORT); print('ECHO', flush=True); time.sleep(600)" > $T/echo.log 2>&1 & ECHO=$!
  # the "app": its own session/process group, starts linkd like ptctl (daemonize) then keeps running
  setsid bash -c "env SUDO_UID=$P SUDO_GID=$P $ENVS python3 $BK/linkd.py --request $T/req.json --daemonize; sleep 300" & APP=$!
  chk "linkd (root, SUDO_UID=1000) connected" 'waitst $S connected 150' "$(cat $S/linkd.log 2>/dev/null | tail -5)"
  LPID=$(cat $S/linkd.pid 2>/dev/null)
  chk "state dir owned by the player, 0755" '[ "$(own $S)" = "1000 755" ]' "$(own $S)"
  chk "status.json 1000 0644" '[ "$(own $S/status.json)" = "1000 644" ]' "$(own $S/status.json)"
  chk "session.json 1000 0600" '[ "$(own $S/session.json)" = "1000 600" ]' "$(own $S/session.json)"
  chk "link.sock is a socket next to status.json" '[ -S $S/link.sock ]'
  o=$(probe $P $S); chk "core as 1000 -> linked through link.sock (key 64 hex)" 'grep -q "REASON=0 .*SOURCE=link.sock KEYLEN=64" <<<"$o"' "$o"
  o=$(probe 0 $S); chk "core as root -> linked through link.sock" 'grep -q "REASON=0 .*SOURCE=link.sock KEYLEN=64" <<<"$o"' "$o"
  o=$(probe $O $S); chk "core as 1001 (not the player) -> link.sock refused, files unreadable: no key" \
      'grep -q "KEYLEN=0" <<<"$o" && grep -q "refused" <<<"$o"' "$o"
  chk "linkd logged the refused uid" 'grep -q "refused uid 1001" $S/linkd.log'
  # the app exits / is killed with its whole process group and session: linkd stays
  kill -HUP -- -$APP 2>/dev/null; kill -KILL -- -$APP 2>/dev/null; wait $APP 2>/dev/null; sleep 1
  chk "app process group killed (SIGHUP + SIGKILL): linkd still running" '[ -n "$LPID" ] && kill -0 $LPID 2>/dev/null'
  chk "  still connected, link.sock still answers" 'waitst $S connected 20 && probe $P $S | grep -q "REASON=0"'
  t0=$(awk '{print $14+$15}' /proc/$LPID/stat); sleep 5; t1=$(awk '{print $14+$15}' /proc/$LPID/stat)
  echo "info: linkd CPU while connected (test probe interval 0.2 s): $((t1-t0)) ticks in 5 s"
  for i in $(seq 20); do probe $P $S > /dev/null; done
  t2=$(awk '{print $14+$15}' /proc/$LPID/stat); sleep 5; t3=$(awk '{print $14+$15}' /proc/$LPID/stat)
  chk "link.sock thread blocks in select (no extra CPU after 20 queries: $((t3-t2)) vs $((t1-t0)) ticks/5 s)" '[ $((t3-t2)) -le $((t1-t0+5)) ]'
  kill $ECHO; wait $ECHO 2>/dev/null
  chk "peer gone -> state error" 'waitst $S error 60'
  o=$(probe $P $S); chk "core as 1000 -> 'link lost' through link.sock" 'grep -q "REASON=2 .*SOURCE=link.sock" <<<"$o"' "$o"
  kill -TERM $LPID; for i in $(seq 100); do kill -0 $LPID 2>/dev/null || break; sleep 0.1; done
  chk "SIGTERM: linkd gone, link.sock removed, session.json removed" '! kill -0 $LPID 2>/dev/null && [ ! -e $S/link.sock ] && [ ! -e $S/session.json ]'
  o=$(probe $P $S); chk "core as 1000 -> 'service not running'" 'grep -q "REASON=3" <<<"$o"' "$o"
  # round 2: no SUDO_UID (launcher did not keep it): the player is the uid of the running RetroArch
  rm -rf $S; mkdir -p $S; chmod 755 $S
  cp /bin/sleep $T/retroarch; AS $P $T/retroarch 120 & RA=$!
  python3 -c "
import sys, time; sys.path.insert(0, '$BK')
from fakes import EchoPeer
e = EchoPeer('127.0.0.2', $PORT); time.sleep(600)" > $T/echo2.log 2>&1 & ECHO=$!
  echo '{"transport": "test-loopback", "action": "start", "local": "127.0.0.1", "peer": "127.0.0.2"}' > $T/req2.json
  env -u SUDO_UID -u SUDO_GID $ENVS PT_PLAYER_SCAN=1 python3 $BK/linkd.py --request $T/req2.json --daemonize
  chk "round 2 (no SUDO_UID, RetroArch running as 1000): connected" 'waitst $S connected 150'
  LPID=$(cat $S/linkd.pid 2>/dev/null)
  chk "  files owned by the RetroArch user: dir, status.json, session.json" \
      '[ "$(own $S)" = "1000 755" ] && [ "$(own $S/status.json)" = "1000 644" ] && [ "$(own $S/session.json)" = "1000 600" ]' \
      "$(own $S) / $(own $S/status.json) / $(own $S/session.json)"
  o=$(probe $P $S); chk "  core as 1000 -> linked through link.sock" 'grep -q "REASON=0 .*SOURCE=link.sock KEYLEN=64" <<<"$o"' "$o"
  kill -TERM $LPID 2>/dev/null; kill $ECHO $RA 2>/dev/null; wait $ECHO $RA 2>/dev/null
  for i in $(seq 100); do kill -0 $LPID 2>/dev/null || break; sleep 0.1; done
fi

# ------------------------------------------------------------------ real cores
serve() { env PT_ALLOW_TEST=1 PT_PLAYER_UID=$P python3 $V/tools/linksock_serve.py "$@" > $T/serve.log 2>&1 & SRV=$!
          for i in $(seq 50); do grep -q READY $T/serve.log && return 0; sleep 0.1; done; return 1; }
unserve() { kill $SRV 2>/dev/null; wait $SRV 2>/dev/null; }
if [[ " $PHASES " == *" gpsp "* ]]; then
  # everything the player must read lives outside /root (0700): binaries, core, ROMs
  G=$T/g; mkdir -p $G; cp -r $BLD/tests/pt_duo_$ARCH $BLD/tests/a $BLD/tests/b $BLD/gpsp-$ARCH/gpsp_libretro.so $G/
  chmod -R a+rX $G; cd $G || exit 2
  X="./pt_duo_$ARCH $G/gpsp_libretro.so"
  GA=$T/ga; GB=$T/gb
  RUNG() { env PT_DUO_FILES=1 PIXELTETHER_DEBUG=1 PT_MUOS_LINK_FILE=/nonexistent PIXELTETHER_STATUS=$GA/status.json STATUS_B=$GB/status.json \
           PROC=1 SCENARIO=run FRAMES=300 DRC=disabled timeout 300 "$@" $X 2>&1; }
  mkfiles $GA $P $P connected host; mkfiles $GB $P $P connected guest
  o=$(RUNG); echo "$o" > $T/gpsp1.log
  chk "gpSP: core ROOT, files of uid 1000 -> RESULT run=PASS" 'grep -q "RESULT run=PASS" <<<"$o"' "$(grep -E "RESULT|link source" <<<"$o" | head -5)"
  chk "  core-gpsp.log written, says trusted (core euid 0), no key" \
      'grep -q "trusted (core euid 0)" $GA/core-gpsp.log && ! grep -q $KEY $GA/core-gpsp.log'
  mkfiles $GA 0 0 connected host; mkfiles $GB 0 0 connected guest
  serve $GA $GB || bad "link.sock helper did not start"
  o=$(RUNG setpriv --reuid=$P --regid=$P --clear-groups); echo "$o" > $T/gpsp2.log; unserve
  chk "gpSP: core as 1000, root-owned 0600 files, link.sock -> RESULT run=PASS" 'grep -q "RESULT run=PASS" <<<"$o"' "$(grep -E "RESULT|link source" <<<"$o" | head -5)"
  chk "  source was link.sock" 'grep -q "link source: linked via link.sock" <<<"$o"'
  o=$(RUNG setpriv --reuid=$P --regid=$P --clear-groups); echo "$o" > $T/gpsp3.log
  chk "gpSP: core as 1000, root-owned files, NO link.sock -> no link, reason logged" \
      'grep -q "RESULT link=FAIL\|RESULT run=FAIL" <<<"$o" && grep -q "cannot open (Permission denied; core euid 1000)" <<<"$o"' "$(grep -E "RESULT|link source" <<<"$o" | head -5)"
  cd - > /dev/null
fi
if [[ " $PHASES " == *" gambatte "* ]]; then
  W=$T/gbw; L=$T/gblogs; mkdir -p $L $W; chmod 755 $W; chmod 1777 $L   # saves of the uid-1000 cores
  cp $BLD/gambatte-$ARCH/gambatte_pixeltether_libretro.so $W/; CORE=$W/gambatte_pixeltether_libretro.so
  gcc -std=gnu99 -O1 -Wall -I$V/src/gambatte/libgambatte/libretro-common/include -I$V/src/gambatte/libgambatte/libretro \
      -o $W/gb_duo $V/tests/gambatte/gb_duo.c -ldl || bad "gb_duo build"
  python3 $V/tests/gambatte/gen_link_roms.py $W/roms > /dev/null
  RUNB() { local tag=$1; shift; (cd $L && env "$@" $W/gb_duo $CORE $W/roms $L $tag link 2>&1); }
  o=$(RUNB root1000 GB_SESS_UID=$P); echo "$o" > $T/gb1.log
  chk "Gambatte: core ROOT, session.json of uid 1000 -> link scenario passes" 'grep -q " 0 failed" <<<"$o"' "$(grep -E "passed|FAIL" <<<"$o" | head -5)"
  chk "  core-gambatte.log written, trusted (core euid 0)" 'grep -q "trusted (core euid 0)" $L/status-link-root1000-A/core-gambatte.log'
  for x in A B; do mkdir -p $L/status-link-sock-$x; chmod 755 $L/status-link-sock-$x; done
  serve $L/status-link-sock-A $L/status-link-sock-B || bad "link.sock helper did not start"
  o=$(RUNB sock GB_CHILD_UID=$P); echo "$o" > $T/gb2.log; unserve
  chk "Gambatte: core as 1000, root-owned 0600 files, link.sock -> link scenario passes" 'grep -q " 0 failed" <<<"$o"' "$(grep -E "passed|FAIL" <<<"$o" | head -5)"
  chk "  source was link.sock" 'grep -q "linked via link.sock" $L/gambatte-link-sock-A.log'
  o=$(RUNB nosock GB_CHILD_UID=$P); echo "$o" > $T/gb3.log
  chk "Gambatte: core as 1000, root-owned files, no link.sock -> precise notice + reason in the log" \
      'grep -q "session not readable" $L/gambatte-link-nosock-A.log && grep -q "cannot open (Permission denied; core euid 1000)" $L/gambatte-link-nosock-A.log' \
      "$(grep -h "PixelTether link" $L/gambatte-link-nosock-A.log | head -3)"
fi
echo "RESULT coreipc $([ $fail = 0 ] && echo PASS || echo FAIL)"
exit $fail
