/* PixelTether app version this core ships with (informational: logs and HELLO "version=").
 * packaging/build_package.py refuses a mismatch with its VERSION. The link compatibility check
 * uses the separate protocol label in replica_net.c (PT_LINK_COMPAT), not this. */
#ifndef PT_VERSION_H
#define PT_VERSION_H
#define PT_APP_VERSION "0.10.10"
/* This core's own version (v0.8.2+), independent of the app version: the in-app core updater compares it with
 * the release's component manifest. Embedded as "PixelTether-core gpsp X.Y.Z" (backend/coreversion.py reads it;
 * packaging/build_package.py checks it against the built .so). Bump it whenever the core changes. */
#define PT_CORE_VERSION "2.3.10"
#define PT_CORE_ID "PixelTether-core gpsp " PT_CORE_VERSION
#endif
