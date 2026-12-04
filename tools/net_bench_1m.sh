#!/bin/bash
# opt-in 1M packet loopback diag run (UDP echo responder in a separate process)
cd /root/gbl/v07/src/app/pixeltether/backend/tests || exit 1
PT_BENCH_1M=1 python3 -W ignore -m unittest -v test_net_diag.Bench1M 2>&1 | tail -15
