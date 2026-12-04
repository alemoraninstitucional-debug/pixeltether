#!/bin/bash
cd /root/gbl/v07/src/gambatte || exit 1
git add libgambatte/libretro/libretro.cpp PIXELTETHER.md
git -c user.name=pixeltether -c user.email=dev@pixeltether.local commit -q -m "Session protection: game-altering functions end the link, then run

retro_serialize/unserialize, cheat set/reset and reset called by the frontend
during a connected Direct Link now close the link cleanly (both consoles
notified, restored-controls notice) and then execute normally. The FF override
is dropped; fast-forward, slow motion, frame stepping and rewinding are caught
by the per-frame GET_THROTTLE_STATE check. 400 ms rule, SRAM saves and the
no-relink rule are unchanged.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git status --short | head -3; git log --format='%h %an <%ae> %s' | head -2
