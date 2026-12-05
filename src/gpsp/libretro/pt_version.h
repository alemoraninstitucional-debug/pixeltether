/* PixelTether app version this core ships with (informational: logs and HELLO "version=").
 * packaging/build_package.py refuses a mismatch with its VERSION. The link compatibility check
 * uses the separate protocol label in replica_net.c (PT_LINK_COMPAT), not this. */
#ifndef PT_VERSION_H
#define PT_VERSION_H
#define PT_APP_VERSION "0.8.1"
#endif
