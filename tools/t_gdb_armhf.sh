#!/bin/bash
V=/root/gbl/v07; B=$V/build; L=$V/logs/t_sec
python3 $V/tools/patch_dbgbase.py || exit 1
bash $V/tools/build_gpsp.sh armhf | tail -1
cd $B/tests
cat > /tmp/gdbcmds <<'G'
set pagination off
set confirm off
set architecture arm
file ./pt_duo_armhf
set sysroot /opt/pt-buster/usr/arm-linux-gnueabihf
target remote :12399
handle SIGSEGV stop print
handle SIGUSR1 SIGUSR2 SIGPIPE SIGCHLD nostop noprint pass
continue
info registers
x/6i $pc-12
bt 12
info threads
G
env PIXELTETHER_DEBUG=1 PROC=1 SCENARIO=reconnect FRAMES=600 DRC=disabled \
  qemu-arm -g 12399 -L /opt/pt-buster/usr/arm-linux-gnueabihf ./pt_duo_armhf $B/gpsp-armhf/gpsp_libretro.so > $L/gdb_run.log 2>&1 &
QP=$!
sleep 2
timeout 1200 gdb-multiarch -batch -x /tmp/gdbcmds > $L/gdb_out.log 2>&1
kill $QP 2>/dev/null; pkill -f pt_duo_armhf
grep -n 'hidden copy base\|parked' $L/gdb_run.log | tail -6
grep -vE '^\[New|^$' $L/gdb_out.log | tail -45
