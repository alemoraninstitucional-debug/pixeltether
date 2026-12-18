/* ---- negotiation & preparation ---------------------------------------- */

/* Everything the peer may send before the lockstep starts. All waits go
 * through pump(), so no message is ever dropped while waiting for another
 * one, and a ROM request is served whenever it arrives. */
static struct {
  bool hello, rom_status, peer_needs_rom, served, roms_ok, state, ready, installed;
  bool failed;
  bool receiving;
} pk;

static bool serve_rom(void)
{
  if (!rp.me.share)
    return false;
  FILE *f = fopen(rp.path, "rb");
  if (!f)
    return false;
  uint8_t *buf = malloc(ROM_CHUNK);
  size_t n;
  bool ok = buf != NULL;
  while (ok && (n = fread(buf, 1, ROM_CHUNK, f)) > 0)
    ok = send_msg(M_ROM_DATA, buf, (uint32_t)n);
  free(buf);
  fclose(f);
  return ok && send_msg(M_ROM_END, NULL, 0);
}

static void dispatch(unsigned t, const uint8_t *d, uint32_t l)
{
  switch (t) {
  case M_HELLO:
    parse_hello((const char *)d, l, &rp.peer);
    pk.hello = true;
    break;
  case M_ROM_REQ:
    if (!serve_rom())
      pk.failed = true;
    pk.served = true;
    break;
  case M_ROM_DATA:
    if (!pk.receiving || rp.rom_rx + l > rp.peer.rom_size ||
        write(rp.rom_fd, d, l) != (ssize_t)l)
      pk.failed = true;
    else {
      pt_sha256_update(&rp.rom_ctx, d, l);
      rp.rom_rx += l;
    }
    break;
  case M_ROM_END:
    pk.receiving = false;
    break;
  case 100: /* ROM status */
    pk.rom_status = true;
    pk.peer_needs_rom = l >= 1 && d[0];
    break;
  case 101: /* peer has every ROM it needs */
    pk.roms_ok = true;
    break;
  case M_STATE:
    if (l == rp.peer.state_size && !rp.peer_state && (rp.peer_state = malloc(l)))
      memcpy(rp.peer_state, d, l), pk.state = true;
    else
      pk.failed = true;
    break;
  case M_READY: pk.ready = true; break;
  case M_INSTALLED: pk.installed = true; break;
  case M_ABORT:
  case M_END_REQ:
    pk.failed = true;
    break;
  default:
    break;
  }
}

static bool pump(const bool *cond, int64_t deadline)
{
  for (;;) {
    unsigned t;
    uint8_t *d;
    uint32_t l;
    int r;
    while ((r = next_msg(&t, &d, &l)) == 1) {
      dispatch(t, d, l);
      consume_msg(l);
    }
    if (r < 0 || pk.failed)
      return false;
    if (*cond)
      return true;
    if (rp.stop_req || now_ms() > deadline)
      return false;
    struct pollfd pf = { rp.tcp, POLLIN, 0 };
    if (poll(&pf, 1, 20) > 0 && pump_tcp() < 0)
      return false;
  }
}

static bool receive_rom(int64_t deadline)
{
  rp.rom_fd = memfd_create("pixeltether-rom", MFD_CLOEXEC);
  if (rp.rom_fd < 0)
    return false;
  pt_sha256_init(&rp.rom_ctx);
  rp.rom_rx = 0;
  pk.receiving = true;
  if (!send_msg(M_ROM_REQ, NULL, 0))
    return false;
  bool done = false;
  while (!done) {
    if (!pump(&done, deadline) && !(!pk.receiving && !pk.failed))
      return false;
    if (!pk.receiving)
      done = true;
  }
  uint8_t dg[32];
  char hex[65];
  pt_sha256_final(&rp.rom_ctx, dg);
  pt_hex(dg, 32, hex);
  if (rp.rom_rx != rp.peer.rom_size || strcmp(hex, rp.peer.rom_sha))
    return false;
  snprintf(rp.peer_rom_path, sizeof(rp.peer_rom_path), "/proc/self/fd/%d", rp.rom_fd);
  return true;
}

static struct {
  char kv[20][2][48];
  unsigned n;
} shadow_opts;

const char *replica_shadow_option(const char *key)
{
  for (unsigned i = 0; i < shadow_opts.n; i++)
    if (!strcmp(shadow_opts.kv[i][0], key))
      return shadow_opts.kv[i][1];
  return NULL;
}

static void set_shadow_opt(const char *k, const char *v)
{
  for (unsigned i = 0; i < shadow_opts.n; i++)
    if (!strcmp(shadow_opts.kv[i][0], k)) {
      snprintf(shadow_opts.kv[i][1], 48, "%s", v);
      return;
    }
  if (shadow_opts.n < 20) {
    snprintf(shadow_opts.kv[shadow_opts.n][0], 48, "%s", k);
    snprintf(shadow_opts.kv[shadow_opts.n][1], 48, "%s", v);
    shadow_opts.n++;
  }
}

static bool fail_with(unsigned msg_id)
{
  if (msg_id != (unsigned)-1)
    post(msg_id);
  send_msg(M_ABORT, NULL, 0);
  return false;
}

static bool run_session(void)
{
  memset(&pk, 0, sizeof(pk));
  rp.phase = RP_NEGOTIATE;
  build_hello(&rp.me);
  char txt[4096];
  size_t n = hello_text(&rp.me, txt, sizeof(txt));
  n += (size_t)snprintf(txt + n, sizeof(txt) - n, "port_base=%u\n", rp.port_base);
  rp.session = 0;
  if (!send_msg(M_HELLO, txt, (uint32_t)n) || !pump(&pk.hello, now_ms() + 3000))
    return false;
  const int64_t deadline = now_ms() + PREPARE_MS;

  if (rp.peer.proto != RP_PROTO || strcmp(rp.peer.build, rp.me.build) ||
      rp.peer.state_size != rp.me.state_size || !rp.peer.rom_size)
    return fail_with(T_INCOMPATIBLE);
  rp.my_side = (rp.me.nonce < rp.peer.nonce) ? 0 : 1;
  rp.session = (uint32_t)((rp.me.nonce ^ rp.peer.nonce) | 1);

  /* Per-GBA determinism contract: each GBA runs with its owner's options on
   * both consoles. Recompilers differ per CPU architecture, so mixed
   * architectures use the interpreter for both GBAs during the session.
   * Official BIOS images are never sent: a GBA whose BIOS the other console
   * lacks uses the built-in BIOS for the session. */
  const int interp = strcmp(rp.me.engine, rp.peer.engine) != 0;
  const int my_builtin = strcmp(rp.me.bios, "builtin") && strcmp(rp.me.bios, rp.peer.bios_avail);
  const int peer_builtin = strcmp(rp.peer.bios, "builtin") && strcmp(rp.peer.bios, rp.me.bios_avail);
  shadow_opts.n = 0;
  for (unsigned i = 0; i < rp.peer.nopts; i++)
    set_shadow_opt(rp.peer.opts[i][0], rp.peer.opts[i][1]);
  if (interp)
    set_shadow_opt("gpsp_drc", "disabled");
  set_shadow_opt("gpsp_bios", (peer_builtin || !strcmp(rp.peer.bios, "builtin")) ? "builtin" : "official");

  /* Memory: the hidden GBA needs its ROM, emulator buffers and the states
   * in transit. Refuse early rather than risk the visible GBA. */
  const uint64_t need = rp.peer.rom_size + 24ull * 1024 * 1024 + 2ull * rp.me.state_size;
  const uint64_t avail = mem_available();
  if (avail && avail < need + 48ull * 1024 * 1024)
    return fail_with(T_LOW_MEMORY);

  /* ROM of the peer: identical local copy first, then (if its owner allows
   * it) a transfer straight into RAM. Never written to storage. */
  rp.phase = RP_PREPARE;
  post(T_PREPARING);
  bool have_rom = !strcmp(rp.peer.rom_sha, rp.me.rom_sha);
  if (have_rom)
    snprintf(rp.peer_rom_path, sizeof(rp.peer_rom_path), "%s", rp.path);
  else
    have_rom = find_local_rom(rp.peer.rom_sha, rp.peer.rom_size, rp.peer_rom_path,
                              sizeof(rp.peer_rom_path));
  if (!have_rom && !rp.peer.share)
    return fail_with(T_NO_ROM);
  uint8_t need_byte = !have_rom;
  send_msg(100, &need_byte, 1);
  if (!pump(&pk.rom_status, deadline))
    return false;
  if (pk.peer_needs_rom && !rp.me.share)
    return fail_with(T_NO_ROM);

  /* One transfer at a time: side 0 fetches first, side 1 after serving. */
  if (rp.my_side == 1 && pk.peer_needs_rom && !pump(&pk.served, deadline))
    return false;
  if (!have_rom && !receive_rom(deadline))
    return fail_with(T_FAILED);
  send_msg(101, NULL, 0);
  if (!pump(&pk.roms_ok, deadline))
    return false;

  /* Phase 1: snapshot our GBA (it stays frozen until phase 2) and swap. */
  pthread_mutex_lock(&rp.lock);
  rp.ov_builtin_bios = my_builtin;
  rp.ov_interp = interp;
  rp.have_snapshot = false;
  rp.want_snapshot = true;
  pthread_mutex_unlock(&rp.lock);
  if (!wait_main(&rp.have_snapshot, deadline))
    return false;
  if (!send_msg(M_STATE, rp.own_state, rp.me.state_size) || !pump(&pk.state, deadline))
    return false;
  if (!send_msg(M_READY, NULL, 0) || !pump(&pk.ready, deadline))
    return false;

  /* Phase 2: install on the main thread, then confirm to each other. */
  rp.phase = RP_INSTALL;
  rp.udp = udp_bind(rp.port_base + 2, false);
  memset(rp.tx_frame, 0xFF, sizeof(rp.tx_frame));
  memset(rp.rx_have, 0xFF, sizeof(rp.rx_have));
  rp.rx_next = INPUT_DELAY;
  pthread_mutex_lock(&rp.lock);
  rp.install_done = false;
  rp.want_install = true;
  pthread_mutex_unlock(&rp.lock);
  if (!wait_main(&rp.install_done, deadline) || !rp.install_ok)
    return fail_with(T_FAILED);

  /* The hidden GBA holds its own copy of the ROM now: drop every buffer
   * that was only needed to get here. */
  close_fd(&rp.rom_fd);
  free(rp.peer_state);
  rp.peer_state = NULL;
  pthread_mutex_lock(&rp.lock);
  free(rp.own_state);
  rp.own_state = NULL;
  pthread_mutex_unlock(&rp.lock);

  if (!send_msg(M_INSTALLED, NULL, 0) || !pump(&pk.installed, now_ms() + 5000))
    return false;
  rp.peer_installed = true;
  if (rp.tx_any)
    resend_from(INPUT_DELAY);
  post(T_CONNECTED);
  return true;
}

