#!/bin/bash
cd /root/gbl/v07/src/gambatte || exit 1
git add libgambatte/libretro/pt_directlink.cpp PIXELTETHER.md
git -c user.name=pixeltether -c user.email=dev@pixeltether.local commit -q -m "Direct Link: read session_id/session_key only from session.json

session.json (0600, owned by the user or root) next to the status.json in
use; no fallback to status.json; missing or permissive file = not connected.
Never logged. status.json candidates: \$PIXELTETHER_STATUS, /tmp/pixeltether,
/run/pixeltether.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git status --short | head -3; git log --format='%h %an <%ae> %s' | head -2
