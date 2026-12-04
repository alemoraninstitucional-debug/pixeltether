#!/bin/bash
cd /root/gbl/v07/src/gambatte || exit 1
git config --global --add safe.directory /root/gbl/v07/src/gambatte 2>/dev/null
C="git -c user.name=pixeltether -c user.email=dev@pixeltether.local commit -q"
git add libgambatte/libretro/pt_wire.h libgambatte/libretro/pt_sha256.h libgambatte/libretro/pt_directlink.h libgambatte/libretro/pt_directlink.cpp
$C -m "Direct Link: pt7 wire security (mutual HMAC-SHA256 auth, framed traffic)

Bind to status.json local_ip, session_id/session_key handshake with version
byte, 23-byte authenticated frames (bad frames dropped and counted),
TCP_NODELAY verified, IP_TOS 0xB8 when qos.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git add libgambatte/libretro/libretro.cpp
$C -m "Cable Link Session Protection while Direct Link is connected

FF override inhibit, serialize/unserialize/cheats/reset refused, throttle
state ends the link, EN/ES notices (rate limited), everything restored on
disconnect. Game saves unaffected.

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git add PIXELTETHER.md
$C -m "Document v0.7 wire security and session protection (PIXELTETHER.md)

Co-Authored-By: Claude Opus 5.5 <noreply@anthropic.com>"
git status --short | head; git log --format='%h %an <%ae> %s' | head -4
