/* PTH1: PixelTether phone-room protocol (console <-> link server), version 2. Documented in
 * docs/ARCHITECTURE.md "Phone rooms (PTH1 v2)".
 *
 * Transport: one TCP connection per console to the server, port 47775 (TCP_NODELAY), after PTC7 pairing on
 * UDP 47771 gave both sides a 32-byte session key.
 * Handshake (PTH2, default): the console sends a 12-byte cleartext preamble "PTH2" + the 8-byte session id;
 * the server replies with 20 bytes "PTH2" + a random 16-byte nonce and both sides derive a per-connection
 * 32-byte subkey HKDF-SHA256(key, salt=nonce, info="PTH2 conn"). Legacy PTH1 consoles ("PTH1" + 8-byte sid
 * with the static pairing key) remain accepted once per pairing for backwards compatibility (replays refused).
 * Everything after the preamble is sealed messages:
 *   u32 len (big endian, bytes that follow) | u8 type | u8 flags | u16 0 | u64 seq | body | tag[16]
 *   tag = HMAC-SHA256(key, dir || len..body)[:16], dir = 'C' (console -> server) or 'H' (server -> console);
 *   seq starts at 0 and grows by 1 per direction (replay / reorder / drop = connection closed).
 * Direction rule: games, states and core libraries go console -> server only. The server can only send
 * types >= 0x80 and none of them carries a game (pth_seal refuses anything else; checked by the tests).
 * A RESYNC carries the console's OWN game state back (its slot only). */
#ifndef PTH_PROTO_H
#define PTH_PROTO_H
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#define PTH_PORT 47775
#define PTH_PAIR_PORT 47771
#define PTH_VERSION 2
#define PTH_MAX_BODY (1u << 20)
#define PTH_OVERHEAD (4 + 12 + 16)
#define PTH_MAX_ROM (32u << 20)
#define PTH_MAX_CORE (16u << 20)
#define PTH_MAX_STATE (2u << 20)
#define PTH_LS_MAX_STATE (24u << 20)
#define PTH_LS_MAX_OPTS (256u << 10)
#define PTH_LS_MAX_PAD 16u
#define PTH_CHUNK 65536

enum pth_type {
  /* console -> server */
  PTH_HELLO = 0x01,      /* u16 ver | str name | str build_id | u32 link_abi | sha[32] core (Android twin, 0 = none) | u32 core_size */
  PTH_ROM_OFFER = 0x02,  /* sha[32] | u32 size | str title */
  PTH_ROM_CHUNK = 0x03,  /* u32 offset | data */
  PTH_STATE = 0x04,      /* u32 total | u32 offset | data   (twin state: machine + save memory, RTC pinned) */
  PTH_READY = 0x05,      /* (empty): uploads done, waiting for START */
  PTH_INPUT = 0x06,      /* u32 first_frame | u8 n | n x u16 buttons (bit = RETRO_DEVICE_ID_JOYPAD_*) */
  PTH_HASH = 0x07,       /* u32 frame | u64 twin hash at the end of that frame */
  PTH_CORE_CHUNK = 0x08, /* u32 offset | data (only after CORE_NEED) */
  PTH_BYE = 0x09,
  PTH_PONG = 0x0A,       /* u64 t (echo of PING) */
  PTH_LS_OPTS_UP = 0x0B,  /* u32 total | u32 offset | bytes (lockstep P1 core options "key=value\n", <=64 KiB) */
  PTH_LS_STATE_UP = 0x0C, /* u32 frame | u32 total | u32 offset | bytes (lockstep P1 state; 0=start, >0=resync) */
  PTH_LS_INPUT = 0x0D,    /* u32 first_frame | u8 n | u8 pad_bytes | n * pad_bytes (lockstep TCP fallback) */
  PTH_LS_STATE_ACK = 0x0E,/* u32 frame (lockstep client finished unserialize; ready for frame / frame+1) */
  PTH_SER_DATA = 0x0F,    /* u8 kind (PTH_SER_*) | bytes (GB/GBC serial cable/IR frames or PTID text) */
  /* server -> console */
  PTH_WELCOME = 0x81,    /* u16 ver | u8 slot | u8 max_players | str server name */
  PTH_ROM_NEED = 0x82,   /* u32 offset (resume point) */
  PTH_ROM_HAVE = 0x83,
  PTH_NOTICE = 0x84,     /* u16 code | str text_en */
  PTH_START = 0x85,      /* u8 players | u8 slot | u8 delay | u16 hash_every | u8 active mask */
  PTH_TRANSCRIPT = 0x86, /* u32 frame | records (twin_link.c "link transcripts") */
  PTH_CORE_NEED = 0x87,  /* (empty): upload the Android twin core */
  PTH_RESYNC = 0x88,     /* u32 frame | u32 total | u32 offset | data: this console's own state + link position */
  PTH_END = 0x89,        /* u16 reason */
  PTH_ROSTER = 0x8A,     /* u8 n | n x (u8 slot | u8 state | str name) */
  PTH_REFUSE = 0x8B,     /* u16 code | str text_en */
  PTH_PING = 0x8C,       /* u64 t */
  PTH_CORE_HAVE = 0x8D,
  PTH_STATE_HAVE = 0x8E, /* state received and usable */
  PTH_DELAY = 0x8F,      /* u32 at_frame | u8 new_delay (shared adaptive input delay update) */
  PTH_UDP = 0x90,        /* u64 token | u16 port: this connection's PTU1 side channel (only after PTH_CAP_UDP) */
  PTH_LS_OPTS = 0x91,    /* u32 total | u32 offset | bytes (P1's core options forwarded to slots 1..N-1) */
  PTH_LS_STATE = 0x92,   /* u32 frame | u32 total | u32 offset | bytes (P1's state forwarded to slots 1..N-1) */
  PTH_LS_INPUTS = 0x93,  /* u32 frame | u8 nplayers | u8 pad_bytes | nplayers * pad_bytes (merged pads, TCP) */
  PTH_LS_STATE_REQ = 0x94,/* u32 at_frame | u8 reason (0=start, 1=resync; sent to P1 / slot 0 only) */
  PTH_SER_RELAY = 0x95,   /* u8 kind (PTH_SER_*) | bytes (relayed immediately from the other GB/GBC slot) */
};

#define PTH_CAP_DYN_DELAY 0x01u
#define PTH_CAP_UDP 0x02u      /* the console speaks PTU1 (UDP side channel for inputs / transcripts) */
#define PTH_CAP_LOCKSTEP 0x04u /* the console speaks lockstep rooms (PTH_LS_* / PTU_LS_*) */
#define PTH_CAP_SERIAL 0x08u   /* the console speaks GB/GBC serial relay (PTH_SER_DATA / PTH_SER_RELAY) */

enum pth_ls_req_reason { PTH_LS_REQ_START = 0, PTH_LS_REQ_RESYNC = 1 };

/* GB/GBC serial relay frame kinds (payload after u8 kind):
 *   PTH_SER_CABLE / PTH_SER_IR: one or more 2-byte Gambatte link frames {data, flag} (IR flags 0x40..0x5F)
 *   PTH_SER_PTID: UTF-8 identity text (notice / GBC IR negotiation only; different ROMs are always allowed) */
enum pth_ser_kind { PTH_SER_CABLE = 0, PTH_SER_IR = 1, PTH_SER_PTID = 2 };
#define PTH_SER_MAX_DATA 1024u

/* PTU1: per-frame traffic also goes over UDP, to the same address and port number as the TCP game port, so a lost
 * Wi-Fi packet does not stall the game behind TCP's retransmission (head-of-line blocking; Linux RTO_MIN 200 ms).
 * Every datagram repeats the last frames (inputs: up to 32; transcripts: up to 8 that fit), so the next datagram
 * fills a loss; TCP keeps carrying the same messages as the fallback, and both receivers ignore what they have.
 * Datagram: "PTU1" | u64 token | u64 seq | u8 type | body | tag[16]
 *   tag = HMAC-SHA256(ukey, dir || "PTU1".. body)[:16], dir 'c' (console -> server) or 'h' (server -> console),
 *   ukey = HKDF-SHA256(the connection's PTH2 subkey, info "PTU1 udp"); seq grows per direction and a receiver
 *   takes only a seq above the highest it accepted (replays / late datagrams dropped). */
#define PTU_MAX 1400
#define PTU_OVERHEAD (4 + 8 + 8 + 1 + 16)
enum ptu_type {
  PTU_HELLO = 0x01,      /* console -> server, empty: here is my address (sent until the game starts, then 1/s) */
  PTU_INPUT = 0x06,      /* console -> server: as PTH_INPUT (u32 first_frame | u8 n<=32 | n x u16) */
  PTU_LS_INPUT = 0x0D,   /* console -> server: u32 first_frame | u8 n<=32 | u8 pad_bytes | n * pad_bytes */
  PTU_TRANSCRIPT = 0x86, /* server -> console: u8 flags (1: delay follows) [u32 at | u8 delay] | u8 count |
                            count x (u32 frame | u16 len | bytes), newest first */
  PTU_LS_INPUTS = 0x93,  /* server -> console: u8 flags (1: delay follows) [u32 at | u8 delay] | u8 nplayers |
                            u8 pad_bytes | u8 count | count x (u32 frame | nplayers * pad_bytes), newest first */
};
void pth_udp_key(const uint8_t conn_key[32], uint8_t ukey[32]);
size_t pth_udp_seal(const uint8_t ukey[32], char dir, uint64_t token, uint64_t seq, uint8_t type,
                    const void *body, size_t blen, uint8_t *out, size_t cap);
/* 0 = authentic (fields set), -1 = not PTU1 / bad tag / bad size */
int pth_udp_open(const uint8_t ukey[32], char dir, const uint8_t *buf, size_t n, uint64_t *seq, uint8_t *type,
                 const uint8_t **body, size_t *blen);
uint64_t pth_udp_token(const uint8_t *buf, size_t n);   /* the cleartext token, 0 when not a PTU1 datagram */

enum pth_notice {
  PTH_N_ROM_DIFFERS = 1,       /* players run different games (version / region) */
  PTH_N_STATE_FALLBACK = 2,    /* (reserved) */
  PTH_N_RESYNC = 3,            /* your game was resynchronized */
  PTH_N_PLAYER_LEFT = 4,       /* text = name */
  PTH_N_WAITING = 5,           /* text = name of slower player everyone is waiting for */
  PTH_N_DESYNC = 6,            /* hash mismatch reported without resync (no_resync lockstep) */
};
enum pth_refuse { PTH_R_FULL = 1, PTH_R_VERSION = 2, PTH_R_BAD_ROM = 3, PTH_R_TOO_BIG = 4, PTH_R_STARTED = 5,
                  PTH_R_CORE = 6, PTH_R_LINK_ABI = 7, PTH_R_BAD_STATE = 8, PTH_R_DECLINED = 9, PTH_R_TIMEOUT = 10,
                  PTH_R_SYSTEM = 11, PTH_R_CORE_MISMATCH = 12, PTH_R_ROM_MISMATCH = 13, PTH_R_BIOS_MISMATCH = 14 };
enum pth_end { PTH_E_HOST = 1, PTH_E_ERROR = 2, PTH_E_DESYNC = 3 };

struct pth_chan {
  uint8_t key[32];
  uint64_t tx_seq, rx_seq;
  char tx_dir, rx_dir;          /* 'C' / 'H' */
  int host_side;                /* 1: may only send server -> console types */
};

void pth_chan_init(struct pth_chan *c, const uint8_t key[32], int host_side);
/* Seal one message into out. Returns its size, 0 on error (too big, or a type this side may not send). */
size_t pth_seal(struct pth_chan *c, uint8_t type, const void *body, size_t blen, uint8_t *out, size_t cap);
/* Open one message at the start of buf. 1 = got one (*used bytes consumed), 0 = need more, -1 = bad. */
int pth_open(struct pth_chan *c, const uint8_t *buf, size_t avail, size_t *used, uint8_t *type,
             const uint8_t **body, size_t *blen);

/* body helpers (big endian) */
struct pth_w { uint8_t *p; size_t n, cap; int err; };
struct pth_r { const uint8_t *p; size_t n, i; int err; };
void pth_w_u8(struct pth_w *w, unsigned v);
void pth_w_u16(struct pth_w *w, unsigned v);
void pth_w_u32(struct pth_w *w, uint32_t v);
void pth_w_u64(struct pth_w *w, uint64_t v);
void pth_w_bytes(struct pth_w *w, const void *d, size_t n);
void pth_w_str(struct pth_w *w, const char *s);          /* u8 length + bytes (max 255) */
unsigned pth_r_u8(struct pth_r *r);
unsigned pth_r_u16(struct pth_r *r);
uint32_t pth_r_u32(struct pth_r *r);
uint64_t pth_r_u64(struct pth_r *r);
const uint8_t *pth_r_bytes(struct pth_r *r, size_t n);
int pth_r_str(struct pth_r *r, char *out, size_t cap);   /* printable ASCII + 2/3-byte UTF-8, no controls/4-byte */

/* GBA cartridge header check: size, fixed byte 0x96 at 0xB2, header complement checksum at 0xBD (no logo bytes are
 * embedded). 0 = looks like a GBA game. */
int pth_gba_header_ok(const uint8_t *rom, size_t size);

/* Per-system player cap table (design §3.1: gba 4, gb 2, nes 2, snes 2, neogeo 2, psx 2, n64 4; unknown -> 2).
 * When label != NULL, stores a human-readable system name (e.g. "NES", "N64"). */
int pth_sys_max_players(const char *sys_id, const char **label);

#ifdef __cplusplus
}
#endif

#endif
