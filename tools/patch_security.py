"""gpSP replica link: wire security + configurable input buffer (docs/V07-CONTRACT.md §4, §8).

 - every TCP frame, UDP input/NACK datagram and discovery beacon carries a 16-byte
   trailer: session_id (8) + HMAC-SHA256(session_key, dom||seq||header||payload)[0:8];
   TCP frames use an implicit per-direction sequence number (no replay/reorder);
 - per-type length limits, unknown types rejected, bad frames counted and never parsed;
 - ROM <= 32 MiB, savestate <= 1 MiB;
 - sockets bound to local_ip when the service gives one (no broadcast then);
   UDP accepted only from the session peer; TCP accepted only from the hinted peer;
 - optional QoS marking (IP_TOS 0xB8 / SO_PRIORITY 6);
 - gpsp_link_buffer 0..3 / auto, negotiated once per session.
"""
p = '/root/gbl/v07/src/gpsp/libretro/replica_net.c'
s = open(p).read()
def rep(old, new, cnt=1):
    global s
    assert s.count(old) == cnt, (old[:70], s.count(old))
    s = s.replace(old, new)

rep('#define RP_PROTO          1\n', '#define RP_PROTO          2   /* v0.7: authenticated framing */\n')
rep('#define INPUT_DELAY       2\n', '#define INPUT_DELAY       ((uint32_t)rp.delay)   /* negotiated per session */\n')
rep('#define ROM_CHUNK         65536\n', '''#define ROM_CHUNK         65536
#define RP_TAG            16                /* session_id(8) + truncated HMAC(8) */
#define MAX_ROM           (32u << 20)
#define MAX_STATE         (1u << 20)
#define FRAME_US          16743             /* 59.73 Hz */
''')
rep('       M_ABORT, M_INPUT, M_USE_TCP };\n',
    '       M_ABORT, M_INPUT, M_USE_TCP,\n'
    '       M_PROBE = 30, M_PROBE_ACK, M_BUFSET };\n')

# --- security state + HMAC helpers, after the phase enum
rep('/* exports of the visible instance (libretro.c) */\n', r'''/* ---- wire security ----------------------------------------------------- */
/* Key material comes from the PixelTether service (status.json, written after
 * pairing) and is never logged. Without it the link does not start. */
static struct {
  bool have;
  uint8_t key[32], id[8];
  uint64_t tx_seq, rx_seq;
  unsigned bad;
  char local_ip[64];
  bool qos;
} sec;

static void hmac8(uint8_t dom, uint64_t seq, const void *a, size_t al,
                  const void *b, size_t bl, uint8_t out[8])
{
  uint8_t k[64], d[32], pre[9];
  pt_sha256 c;
  unsigned i;
  memset(k, 0, sizeof(k));
  memcpy(k, sec.key, 32);
  pre[0] = dom;
  for (i = 0; i < 8; i++)
    pre[1 + i] = (uint8_t)(seq >> (56 - 8 * i));
  for (i = 0; i < 64; i++) k[i] ^= 0x36;
  pt_sha256_init(&c);
  pt_sha256_update(&c, k, 64);
  pt_sha256_update(&c, pre, sizeof(pre));
  if (al) pt_sha256_update(&c, a, al);
  if (bl) pt_sha256_update(&c, b, bl);
  pt_sha256_final(&c, d);
  for (i = 0; i < 64; i++) k[i] ^= 0x36 ^ 0x5c;
  pt_sha256_init(&c);
  pt_sha256_update(&c, k, 64);
  pt_sha256_update(&c, d, 32);
  pt_sha256_final(&c, d);
  memcpy(out, d, 8);
}

static void tag_make(uint8_t dom, uint64_t seq, const void *a, size_t al,
                     const void *b, size_t bl, uint8_t tag[RP_TAG])
{
  memcpy(tag, sec.id, 8);
  hmac8(dom, seq, a, al, b, bl, tag + 8);
}

static bool tag_ok(uint8_t dom, uint64_t seq, const void *a, size_t al,
                   const void *b, size_t bl, const uint8_t tag[RP_TAG])
{
  uint8_t want[RP_TAG], diff = 0;
  unsigned i;
  if (!sec.have)
    return false;
  tag_make(dom, seq, a, al, b, bl, want);
  for (i = 0; i < RP_TAG; i++)
    diff |= want[i] ^ tag[i];       /* constant time */
  return diff == 0;
}

static bool unhex(const char *h, uint8_t *out, size_t n)
{
  size_t i;
  if (strlen(h) != 2 * n)
    return false;
  for (i = 0; i < n; i++) {
    unsigned v;
    if (sscanf(h + 2 * i, "%2x", &v) != 1)
      return false;
    out[i] = (uint8_t)v;
  }
  return true;
}

/* Upper bound for every message type; unknown types are protocol errors. */
static long max_len(unsigned t)
{
  switch (t) {
  case M_HELLO: return 4096;
  case M_ROM_DATA: return ROM_CHUNK;
  case M_STATE: return MAX_STATE;
  case M_HASH: return 16;
  case M_END_REQ: case M_END_ACK: case M_END_COMMIT: case M_BUFSET: return 4;
  case M_ABORT: case 100: return 1;
  case M_INPUT: return 16 + 2 * 12 /* INPUT_REDUNDANCY */;
  case M_PROBE: case M_PROBE_ACK: return 8;
  case M_ROM_REQ: case M_ROM_END: case M_READY: case M_INSTALLED: case M_PING:
  case M_USE_TCP: case 101: return 0;
  default: return -1;
  }
}

/* exports of the visible instance (libretro.c) */
''')

rep('  int force_interp;\n  char opts[16][2][48];', '  int force_interp;\n  int buf;                 /* gpsp_link_buffer: 0..3, -1 = auto */\n  char opts[16][2][48];')
rep('  bool restore_overrides;\n} rp =', '  bool restore_overrides;\n  int my_buf;              /* option read on the main thread */\n  unsigned delay;          /* input delay of the running session */\n} rp =')
rep('.listener = -1, .rom_fd = -1 };', '.listener = -1, .rom_fd = -1,\n         .my_buf = 2, .delay = 2 };')

# --- messages (spec §13 / §8 texts)
rep('"Cable Link connected.", "Cable Link disconnected. Continuing in single-player mode.",',
    '"Cable Link connected.", "Cable Link disconnected. Normal controls restored.",')
rep('"Not enough memory for Cable Link.", "Cable Link could not start." };',
    '"Insufficient memory for replicated Cable Link.", "Cable Link could not start." };')
rep('"Cable Link conectado.", "Cable Link desconectado. Continuando en modo individual.",',
    '"Cable Link conectado.", "Cable Link desconectado. Funciones normales restauradas.",')
rep('"No hay memoria suficiente para Cable Link.", "No se pudo iniciar Cable Link." };',
    '"Memoria insuficiente para iniciar Cable Link replicado.", "No se pudo iniciar Cable Link." };')

# --- framing
rep('''  uint32_t h[4] = { htonl(RP_MAGIC_TCP), htonl(type), htonl(rp.session), htonl(len) };
  bool ok;
  if (rp.tcp < 0)
    return false;
  pthread_mutex_lock(&rp.tx_lock);
  ok = write_all(rp.tcp, h, sizeof(h)) && (!len || write_all(rp.tcp, data, len));
  pthread_mutex_unlock(&rp.tx_lock);
  return ok;''', '''  uint32_t h[4] = { htonl(RP_MAGIC_TCP), htonl(type), htonl(rp.session), htonl(len) };
  uint8_t tag[RP_TAG];
  bool ok;
  if (rp.tcp < 0 || !sec.have)
    return false;
  pthread_mutex_lock(&rp.tx_lock);
  tag_make('T', sec.tx_seq++, h, sizeof(h), data, len, tag);
  ok = write_all(rp.tcp, h, sizeof(h)) && (!len || write_all(rp.tcp, data, len)) &&
       write_all(rp.tcp, tag, RP_TAG);
  pthread_mutex_unlock(&rp.tx_lock);
  return ok;''')
rep('    if (ncap > MAX_MSG + 65536 + 16) ncap = MAX_MSG + 65536 + 16;',
    '    if (ncap > MAX_MSG + 65536 + 16 + RP_TAG) ncap = MAX_MSG + 65536 + 16 + RP_TAG;')
rep('''  if (ntohl(h[0]) != RP_MAGIC_TCP)
    return -1;
  uint32_t l = ntohl(h[3]);
  if (l > MAX_MSG)
    return -1;
  if (rx.have < 16 + l)
    return 0;
  if (rp.session && ntohl(h[2]) != rp.session && ntohl(h[1]) != M_HELLO)
    return -1;
  *type = ntohl(h[1]);''', '''  const uint32_t l = ntohl(h[3]);
  const long lim = max_len(ntohl(h[1]));
  if (ntohl(h[0]) != RP_MAGIC_TCP || lim < 0 || l > (uint32_t)lim) {
    sec.bad++;
    logf_("rejected frame: type %u len %u", ntohl(h[1]), l);
    return -1;                       /* the stream cannot be resynchronised */
  }
  if (rx.have < 16 + l + RP_TAG)
    return 0;
  if (!tag_ok('T', sec.rx_seq, rx.buf, 16, rx.buf + 16, l, rx.buf + 16 + l)) {
    sec.bad++;
    logf_("rejected frame: bad authentication tag (type %u)", ntohl(h[1]));
    return -1;
  }
  if (rp.session && ntohl(h[2]) != rp.session && ntohl(h[1]) != M_HELLO) {
    sec.bad++;
    return -1;
  }
  sec.rx_seq++;
  *type = ntohl(h[1]);''')
rep('''  memmove(rx.buf, rx.buf + 16 + len, rx.have - 16 - len);
  rx.have -= 16 + len;''', '''  memmove(rx.buf, rx.buf + 16 + len + RP_TAG, rx.have - 16 - len - RP_TAG);
  rx.have -= 16 + len + RP_TAG;''')

# --- HELLO
rep('  snprintf(h->build, sizeof(h->build), "gpsp-pt0.6/state%u", h->state_size);',
    '  snprintf(h->build, sizeof(h->build), "gpsp-pt0.7/state%u", h->state_size);\n  h->buf = rp.my_buf;')
rep('"rom_sha=%s\\nrom_size=%llu\\nrom_name=%s\\nshare=%d\\nstate_size=%u\\nforce_interp=%d\\n",',
    '"rom_sha=%s\\nrom_size=%llu\\nrom_name=%s\\nshare=%d\\nstate_size=%u\\nforce_interp=%d\\nbuf=%d\\n",')
rep('    h->share, h->state_size, h->force_interp);',
    '    h->share, h->state_size, h->force_interp, h->buf);')
rep('''  memset(h, 0, sizeof(*h));
  char line[256];''', '''  memset(h, 0, sizeof(*h));
  h->buf = 2;
  char line[256];''')
rep('''    else if (!strcmp(key, "force_interp")) h->force_interp = atoi(val);''',
    '''    else if (!strcmp(key, "force_interp")) h->force_interp = atoi(val);
    else if (!strcmp(key, "buf")) {
      h->buf = atoi(val);
      if (h->buf < -1 || h->buf > 3) h->buf = 2;
    }''')

# --- sockets: local_ip binding, QoS
rep('''static int udp_bind(unsigned port, bool broadcast)
{''', '''static void bind_addr(struct sockaddr_in *a, unsigned port)
{
  memset(a, 0, sizeof(*a));
  a->sin_family = AF_INET;
  a->sin_port = htons(port);
  if (!sec.local_ip[0] || inet_pton(AF_INET, sec.local_ip, &a->sin_addr) != 1)
    a->sin_addr.s_addr = htonl(INADDR_ANY);
}

static void set_qos(int fd)
{
  int tos = 0xB8, prio = 6;          /* DSCP EF; best effort if refused */
  if (!sec.qos || fd < 0)
    return;
  setsockopt(fd, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
  setsockopt(fd, SOL_SOCKET, SO_PRIORITY, &prio, sizeof(prio));
}

static int udp_bind(unsigned port, bool broadcast)
{''')
rep('''  if (broadcast)
    setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &one, sizeof(one));
  struct sockaddr_in a = { 0 };
  a.sin_family = AF_INET;
  a.sin_port = htons(port);
  a.sin_addr.s_addr = htonl(INADDR_ANY);
  if (bind(fd, (struct sockaddr *)&a, sizeof(a))) { close(fd); return -1; }''',
'''  if (broadcast && !sec.local_ip[0])
    setsockopt(fd, SOL_SOCKET, SO_BROADCAST, &one, sizeof(one));
  struct sockaddr_in a;
  bind_addr(&a, port);
  if (bind(fd, (struct sockaddr *)&a, sizeof(a))) { close(fd); return -1; }
  set_qos(fd);''')
rep('''  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  struct sockaddr_in a = { 0 };
  a.sin_family = AF_INET;
  a.sin_port = htons(port);
  a.sin_addr.s_addr = htonl(INADDR_ANY);
  if (bind(fd, (struct sockaddr *)&a, sizeof(a)) || listen(fd, 2)) { close(fd); return -1; }''',
'''  setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
  struct sockaddr_in a;
  bind_addr(&a, port);
  if (bind(fd, (struct sockaddr *)&a, sizeof(a)) || listen(fd, 2)) { close(fd); return -1; }''')
rep('''  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  fcntl(fd, F_SETFL, O_NONBLOCK);''', '''  setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
  set_qos(fd);
  fcntl(fd, F_SETFL, O_NONBLOCK);''')

# --- UDP inputs / NACK with tags
rep('  uint8_t pkt[16 + INPUT_REDUNDANCY * 2];', '  uint8_t pkt[16 + INPUT_REDUNDANCY * 2 + RP_TAG];')
rep('''    to.sin_port = htons((rp.peer.port_base ? rp.peer.port_base : PORT_DISCOVERY) + 2);
    sendto(rp.udp, pkt, 16 + count * 2, MSG_DONTWAIT, (struct sockaddr *)&to, sizeof(to));''',
'''    to.sin_port = htons((rp.peer.port_base ? rp.peer.port_base : PORT_DISCOVERY) + 2);
    tag_make('U', 0, pkt, 16 + count * 2, NULL, 0, pkt + 16 + count * 2);
    sendto(rp.udp, pkt, 16 + count * 2 + RP_TAG, MSG_DONTWAIT, (struct sockaddr *)&to, sizeof(to));''')
rep('''  uint32_t p[3] = { htonl(RP_MAGIC_NACK), htonl(rp.session), htonl(rp.rx_next) };
  if (rp.use_tcp_inputs || rp.udp < 0)
    return;
  struct sockaddr_in to = rp.peer_addr;
  to.sin_port = htons((rp.peer.port_base ? rp.peer.port_base : PORT_DISCOVERY) + 2);
  sendto(rp.udp, p, sizeof(p), MSG_DONTWAIT, (struct sockaddr *)&to, sizeof(to));''',
'''  uint32_t p[3] = { htonl(RP_MAGIC_NACK), htonl(rp.session), htonl(rp.rx_next) };
  uint8_t pkt[12 + RP_TAG];
  if (rp.use_tcp_inputs || rp.udp < 0)
    return;
  memcpy(pkt, p, 12);
  tag_make('N', 0, pkt, 12, NULL, 0, pkt + 12);
  struct sockaddr_in to = rp.peer_addr;
  to.sin_port = htons((rp.peer.port_base ? rp.peer.port_base : PORT_DISCOVERY) + 2);
  sendto(rp.udp, pkt, sizeof(pkt), MSG_DONTWAIT, (struct sockaddr *)&to, sizeof(to));''')
rep('''      uint8_t pkt[2048];
      ssize_t n;
      while ((n = recv(rp.udp, pkt, sizeof(pkt), MSG_DONTWAIT)) > 0) {
        uint32_t m;
        memcpy(&m, pkt, 4);
        if (ntohl(m) == RP_MAGIC_INPUT) {
          handle_input_packet(pkt, (size_t)n);
        } else if (ntohl(m) == RP_MAGIC_NACK && n >= 12) {''',
'''      uint8_t pkt[2048];
      ssize_t n;
      struct sockaddr_in from;
      socklen_t fl = sizeof(from);
      while ((n = recvfrom(rp.udp, pkt, sizeof(pkt), MSG_DONTWAIT,
                           (struct sockaddr *)&from, &fl)) > 0) {
        uint32_t m;
        fl = sizeof(from);
        /* only the session peer, only authenticated, only sane sizes */
        if (from.sin_addr.s_addr != rp.peer_addr.sin_addr.s_addr || n < 4 + RP_TAG ||
            n > 16 + INPUT_REDUNDANCY * 2 + RP_TAG) {
          sec.bad++;
          continue;
        }
        memcpy(&m, pkt, 4);
        n -= RP_TAG;
        if (ntohl(m) == RP_MAGIC_INPUT && tag_ok('U', 0, pkt, (size_t)n, NULL, 0, pkt + n)) {
          handle_input_packet(pkt, (size_t)n);
        } else if (ntohl(m) == RP_MAGIC_NACK && n == 12 &&
                   tag_ok('N', 0, pkt, 12, NULL, 0, pkt + 12)) {''')
rep('''          if (ntohl(p[1]) == rp.session)
            resend_from(ntohl(p[2]));
        }
      }''', '''          if (ntohl(p[1]) == rp.session)
            resend_from(ntohl(p[2]));
        } else {
          sec.bad++;
        }
      }''')
# handle_input_packet: exact length, no count overflow
rep('''  if (side != (rp.my_side ^ 1) || len < 16 + count * 2u)
    return;''', '''  if (side != (rp.my_side ^ 1) || count > INPUT_REDUNDANCY || len != 16 + count * 2u) {
    sec.bad++;
    return;
  }''')

# --- discovery: key required, authenticated beacons, bound peer
rep('''static bool discover(void)
{
  char peer_ip[64] = "";''', '''/* Key, id, local address and QoS flag from the service (env overrides for tests). */
static bool load_security(void)
{
  char k[80] = "", id[40] = "", q[16] = "";
  const char *e;
  memset(&sec, 0, sizeof(sec));
  if ((e = getenv("PIXELTETHER_SESSION_KEY")) && *e) snprintf(k, sizeof(k), "%s", e);
  else status_value("session_key", k, sizeof(k));
  if ((e = getenv("PIXELTETHER_SESSION_ID")) && *e) snprintf(id, sizeof(id), "%s", e);
  else status_value("session_id", id, sizeof(id));
  if ((e = getenv("PIXELTETHER_LOCAL_IP")) && *e) snprintf(sec.local_ip, sizeof(sec.local_ip), "%s", e);
  else status_value("local_ip", sec.local_ip, sizeof(sec.local_ip));
  if ((e = getenv("PIXELTETHER_QOS")) && *e) snprintf(q, sizeof(q), "%s", e);
  else status_value("qos", q, sizeof(q));
  sec.qos = !strcmp(q, "1") || !strcmp(q, "true");
  sec.have = unhex(k, sec.key, 32) && unhex(id, sec.id, 8);
  memset(k, 0, sizeof(k));
  return sec.have;
}

static bool discover(void)
{
  char peer_ip[64] = "";
  if (!load_security()) {
    logf_("no paired session key: link not started");
    return false;
  }''')
rep('''      uint32_t b[5] = { htonl(RP_MAGIC_BEACON), htonl(RP_PROTO),
                        htonl((uint32_t)(rp.nonce >> 32)), htonl((uint32_t)rp.nonce),
                        htonl(rp.port_base) };''', '''      uint32_t b[5 + RP_TAG / 4] = { htonl(RP_MAGIC_BEACON), htonl(RP_PROTO),
                        htonl((uint32_t)(rp.nonce >> 32)), htonl((uint32_t)rp.nonce),
                        htonl(rp.port_base) };
      tag_make('B', 0, b, 20, NULL, 0, (uint8_t *)(b + 5));''')
rep('''      if (!rp.peer_override[0]) {
        to.sin_addr.s_addr = htonl(INADDR_BROADCAST);''', '''      if (!rp.peer_override[0] && !sec.local_ip[0]) {
        to.sin_addr.s_addr = htonl(INADDR_BROADCAST);''')
rep('''      uint32_t b[5];
      struct sockaddr_in from;
      socklen_t fl = sizeof(from);
      ssize_t n = recvfrom(rp.beacon, b, sizeof(b), 0, (struct sockaddr *)&from, &fl);
      if (n == sizeof(b) && ntohl(b[0]) == RP_MAGIC_BEACON && ntohl(b[1]) == RP_PROTO) {''',
'''      uint32_t b[5 + RP_TAG / 4];
      struct sockaddr_in from;
      socklen_t fl = sizeof(from);
      ssize_t n = recvfrom(rp.beacon, b, sizeof(b), 0, (struct sockaddr *)&from, &fl);
      struct in_addr hint;
      const bool from_ok = !have_hint || inet_pton(AF_INET, peer_ip, &hint) != 1 ||
                           hint.s_addr == from.sin_addr.s_addr;
      if (n != sizeof(b) || !from_ok || !tag_ok('B', 0, b, 20, NULL, 0, (uint8_t *)(b + 5)))
        sec.bad += n > 0;
      else if (ntohl(b[0]) == RP_MAGIC_BEACON && ntohl(b[1]) == RP_PROTO) {''')
rep('''      int fd = accept(rp.listener, (struct sockaddr *)&from, &fl);
      if (fd >= 0) {''', '''      int fd = accept(rp.listener, (struct sockaddr *)&from, &fl);
      struct in_addr hint;
      if (fd >= 0 && have_hint && inet_pton(AF_INET, peer_ip, &hint) == 1 &&
          hint.s_addr != from.sin_addr.s_addr) {
        logf_("refused a connection from an unexpected address");
        close(fd);
        fd = -1;
      }
      if (fd >= 0) {''')
rep('''      int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
      if (fd >= 0 && connect(fd, (struct sockaddr *)&cand, sizeof(cand)) == 0) {''',
'''      int fd = socket(AF_INET, SOCK_STREAM | SOCK_CLOEXEC, 0);
      struct sockaddr_in me;
      bind_addr(&me, 0);
      if (fd >= 0 && sec.local_ip[0])
        bind(fd, (struct sockaddr *)&me, sizeof(me));
      if (fd >= 0 && connect(fd, (struct sockaddr *)&cand, sizeof(cand)) == 0) {''')

# --- buffer negotiation state + dispatch
rep('''  bool receiving, rom_done;
} pk;''', '''  bool receiving, rom_done;
  bool bufset, probes_done;
  uint32_t bufset_val;
  unsigned nprobe;
  int64_t rtt[8];
} pk;''')
rep('''  case M_END_REQ:
    pk.failed = true;
    break;
  default:
    break;''', '''  case M_END_REQ:
    pk.failed = true;
    break;
  case M_PROBE:                      /* echo for the RTT measurement */
    send_msg(M_PROBE_ACK, d, l);
    break;
  case M_PROBE_ACK:
    if (l == 8 && pk.nprobe < 8) {
      uint64_t t0;
      memcpy(&t0, d, 8);
      pk.rtt[pk.nprobe++] = now_us() - (int64_t)t0;
      if (pk.nprobe >= 5)
        pk.probes_done = true;
    }
    break;
  case M_BUFSET:
    if (l == 4) {
      uint32_t v;
      memcpy(&v, d, 4);
      pk.bufset_val = ntohl(v);
      pk.bufset = pk.bufset_val <= 3;
      if (!pk.bufset)
        pk.failed = true;
    }
    break;
  default:                           /* PING/HASH/INPUT of a peer already running */
    break;''')

rep('''  rp.session = 0;
  if (!send_msg(M_HELLO, txt, (uint32_t)n) || !pump(&pk.hello, now_ms() + 3000))''',
'''  rp.session = 0;
  sec.tx_seq = sec.rx_seq = 0;
  if (!send_msg(M_HELLO, txt, (uint32_t)n) || !pump(&pk.hello, now_ms() + 3000))''')
rep('''      rp.peer.state_size != rp.me.state_size || !rp.peer.rom_size)
    return fail_with(T_INCOMPATIBLE);
  rp.my_side = (rp.me.nonce < rp.peer.nonce) ? 0 : 1;
  rp.session = (uint32_t)((rp.me.nonce ^ rp.peer.nonce) | 1);''',
'''      rp.peer.state_size != rp.me.state_size || !rp.peer.rom_size ||
      rp.peer.rom_size > MAX_ROM || rp.me.state_size > MAX_STATE)
    return fail_with(T_INCOMPATIBLE);
  rp.my_side = (rp.me.nonce < rp.peer.nonce) ? 0 : 1;
  rp.session = (uint32_t)((rp.me.nonce ^ rp.peer.nonce) | 1);

  /* Input buffer, fixed for the whole session. Both fixed: the larger one.
   * Any side on auto: side 0 measures the round trip and announces it. */
  if (rp.me.buf >= 0 && rp.peer.buf >= 0) {
    rp.delay = (unsigned)(rp.me.buf > rp.peer.buf ? rp.me.buf : rp.peer.buf);
  } else if (rp.my_side == 0) {
    for (unsigned i = 0; i < 5; i++) {
      uint64_t t0 = (uint64_t)now_us();
      send_msg(M_PROBE, &t0, 8);
    }
    if (!pump(&pk.probes_done, now_ms() + 2000))
      return step_fail(__LINE__);
    int64_t worst = 0;
    for (unsigned i = 0; i < pk.nprobe; i++)
      if (pk.rtt[i] > worst) worst = pk.rtt[i];
    unsigned d = (unsigned)((worst / 2 + 4000 + FRAME_US - 1) / FRAME_US);
    const int fixed = rp.me.buf >= 0 ? rp.me.buf : rp.peer.buf;
    if (d < 1) d = 1;
    if (d > 3) d = 3;
    if (fixed >= 0 && (unsigned)fixed > d) d = (unsigned)fixed;
    rp.delay = d;
    uint32_t v = htonl(d);
    send_msg(M_BUFSET, &v, 4);
    logf_("auto buffer: rtt %lld us -> %u frames", (long long)worst, d);
  } else {
    if (!pump(&pk.bufset, now_ms() + 3000))
      return step_fail(__LINE__);
    rp.delay = pk.bufset_val;
  }
  logf_("input buffer %u frames", rp.delay);''')

# --- main thread: buffer option, protection query
rep('''  if (rp.phase != RP_IDLE)
    return;
  rp.stop_req = 0;''', '''  if (rp.phase != RP_IDLE)
    return;
  {
    char v[16];
    rp.my_buf = 2;                    /* Balanced */
    if (env_var("gpsp_link_buffer", v, sizeof(v)))
      rp.my_buf = !strcmp(v, "auto") ? -1 : (atoi(v) >= 0 && atoi(v) <= 3 ? atoi(v) : 2);
  }
  rp.stop_req = 0;''')
rep('''bool replica_is_frozen(void)
{''', '''/* Cable Link Session Protection applies from the moment the session starts
 * preparing (before the initial states are taken) until it has ended. */
bool replica_session_protected(void)
{
  const enum rp_phase ph = rp.phase;
  return ph >= RP_PREPARE && ph <= RP_ENDING;
}

unsigned replica_bad_frames(void)
{
  return sec.bad;
}

bool replica_is_frozen(void)
{''')
open(p, 'w').write(s)

h = '/root/gbl/v07/src/gpsp/libretro/replica_net.h'
t = open(h).read()
if 'replica_session_protected' not in t:
    t = t.replace('bool replica_is_frozen(void);\n',
                  'bool replica_is_frozen(void);\nbool replica_session_protected(void);\nunsigned replica_bad_frames(void);\n')
    open(h, 'w').write(t)
print('replica_net.c patched')
