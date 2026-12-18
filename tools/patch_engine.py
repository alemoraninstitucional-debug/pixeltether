import re
R = '/root/gbl/v07/src/gpsp/libretro/'

def sub(s, old, new, count=1):
    assert s.count(old) >= 1, 'missing: ' + old[:70]
    return s.replace(old, new, count)

# ---- libretro.c: effective engine export
p = R + 'libretro.c'
s = open(p).read()
if 'retro_gpsp_twin_engine' not in s:
    s = sub(s, '/* Value of an emulation option as this GBA actually runs it. */',
            '/* 1 when this GBA really runs on the recompiler (the JIT cache may be\n'
            ' * unavailable, in which case the core silently uses the interpreter). */\n'
            'int retro_gpsp_twin_engine(void)\n{\n   return dynarec_enable ? 1 : 0;\n}\n\n'
            '/* Value of an emulation option as this GBA actually runs it. */')
    open(p, 'w').write(s)

# ---- twin_host.h / twin_host.c: verify the hidden GBA's engine
p = R + 'twin_host.h'
s = open(p).read()
if 'twin_host_engine_failed' not in s:
    s = sub(s, 'bool twin_host_active(void);',
            'bool twin_host_active(void);\n'
            '/* The last open failed because the hidden GBA could not run the engine its\n'
            ' * owner runs (no JIT cache): the session must use the interpreter. */\n'
            'bool twin_host_engine_failed(void);\nint retro_gpsp_twin_engine(void);')
    open(p, 'w').write(s)

p = R + 'twin_host.c'
s = open(p).read()
if 'engine_failed' not in s:
    s = sub(s, '  uint64_t (*thash)(void);\n', '  uint64_t (*thash)(void);\n  int (*tengine)(void);\n')
    s = sub(s, '  RESOLVE(thash, "retro_gpsp_twin_hash");\n',
            '  RESOLVE(thash, "retro_gpsp_twin_hash");\n  RESOLVE(tengine, "retro_gpsp_twin_engine");\n')
    s = sub(s, '  volatile int failed;\n', '  volatile int failed;\n  bool engine_failed;\n')
    s = sub(s, '''  if (spec->own_state && !retro_gpsp_twin_load(spec->own_state, spec->own_state_size)) {''',
'''  /* Both copies of a GBA must run the same engine, or they drift apart.
   * Its owner announced the engine it really runs (gpsp_drc option). */
  if (mode == TWIN_MODE_REPLICA) {
    const char *want = replica_shadow_option("gpsp_drc");
    const int want_drc = want && !strcmp(want, "enabled");
    if (th.tengine() != want_drc) {
      th.engine_failed = true;
      snprintf(th.reason, sizeof(th.reason), "hidden GBA cannot run the %s",
               want_drc ? "recompiler" : "interpreter");
      goto fail;
    }
  }
  if (spec->own_state && !retro_gpsp_twin_load(spec->own_state, spec->own_state_size)) {''')
    s = sub(s, 'bool twin_host_active(void) { return th.open; }',
            'bool twin_host_active(void) { return th.open; }\nbool twin_host_engine_failed(void) { return th.engine_failed; }')
    # reset the flag on every open
    s = sub(s, '  th.hash_checks = 0;\n', '  th.hash_checks = 0;\n  th.engine_failed = false;\n')
    if '#include "replica_net.h"' not in s:
        s = sub(s, '#include "twin_host.h"\n', '#include "twin_host.h"\n#include "replica_net.h"\n')
    open(p, 'w').write(s)

# ---- replica_net.c: force_interp negotiation and one automatic retry
p = R + 'replica_net.c'
s = open(p).read()
if 'force_interp' not in s:
    s = sub(s, '  unsigned port_base;\n  char opts[16][2][48];', '  unsigned port_base;\n  int force_interp;\n  char opts[16][2][48];')
    s = sub(s, '  int ov_builtin_bios, ov_interp;\n',
            '  int ov_builtin_bios, ov_interp;\n  bool force_interp, engine_retry;   /* one automatic retry */\n')
    s = sub(s, '  h->share = allow_rom_share();\n', '  h->share = allow_rom_share();\n  h->force_interp = rp.force_interp;\n')
    s = sub(s, '"rom_sha=%s\\nrom_size=%llu\\nrom_name=%s\\nshare=%d\\nstate_size=%u\\n",',
            '"rom_sha=%s\\nrom_size=%llu\\nrom_name=%s\\nshare=%d\\nstate_size=%u\\nforce_interp=%d\\n",')
    s = sub(s, '    h->share, h->state_size);', '    h->share, h->state_size, h->force_interp);')
    s = sub(s, '    else if (!strcmp(key, "share")) h->share = atoi(val);',
            '    else if (!strcmp(key, "share")) h->share = atoi(val);\n'
            '    else if (!strcmp(key, "force_interp")) h->force_interp = atoi(val);')
    s = sub(s, '  const int interp = strcmp(rp.me.engine, rp.peer.engine) != 0;',
            '  const int interp = strcmp(rp.me.engine, rp.peer.engine) != 0 ||\n'
            '                     rp.me.force_interp || rp.peer.force_interp;')
    s = sub(s, '''  case M_ABORT:
  case M_END_REQ:
    pk.failed = true;''', '''  case M_ABORT:
    if (l >= 1 && d[0] == 'E')
      rp.force_interp = true;      /* the peer's hidden GBA has no recompiler */
    pk.failed = true;
    break;
  case M_END_REQ:
    pk.failed = true;''')
    s = sub(s, '''  if (!wait_main(&rp.install_done, deadline) || !rp.install_ok)
    return fail_with(T_FAILED);''', '''  if (!wait_main(&rp.install_done, deadline))
    return fail_with(T_FAILED);
  if (!rp.install_ok) {
    if (twin_host_engine_failed() && !rp.force_interp) {
      const char e = 'E';
      rp.force_interp = true;
      send_msg(M_ABORT, &e, 1);
      return step_fail(__LINE__);
    }
    return fail_with(T_FAILED);
  }''')
    s = sub(s, '''    if (!run_session()) {
      logf_("session failed in phase %d", rp.phase);''', '''    if (!run_session()) {
      logf_("session failed in phase %d", rp.phase);
      if (rp.force_interp && !rp.engine_retry && !rp.stop_req) {
        /* A hidden GBA could not get the recompiler: both consoles start
         * over at once with the interpreter for both GBAs. */
        logf_("retrying with the interpreter on both consoles");
        rp.engine_retry = true;
        teardown(false, "engine retry");
        rp.phase = RP_IDLE;
        rp.start_req = 1;
        continue;
      }''')
    s = sub(s, '''  rp.stop_req = 0;
  if (!rp.thread_up) {''', '''  rp.stop_req = 0;
  rp.force_interp = rp.engine_retry = false;
  if (!rp.thread_up) {''')
    open(p, 'w').write(s)
print('ok')
