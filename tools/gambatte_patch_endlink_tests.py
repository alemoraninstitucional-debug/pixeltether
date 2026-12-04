#!/usr/bin/env python3
H = "/root/gbl/v07/tests/gambatte/gb_duo.c"
t = open(H, encoding="utf-8").read()
i = t.index('	if (!strcmp(sc, "protect")) {')
j = t.index('	if (!strcmp(sc, "throttle")) {')
new = r'''	if (!strcmp(sc, "protect")) {
		/* no FF override any more: fast forward is detected through the throttle state */
		check(cmd_R(A, "FF", 5000) && kv(A, "set") == 0 && kv(A, "rel") == 0, "A: no fast-forward override is requested (set=%ld rel=%ld)", kv(A, "set"), kv(A, "rel"));
		check(cmd_R(B, "FF", 5000) && kv(B, "set") == 0 && kv(B, "rel") == 0, "B: no fast-forward override is requested");
		/* each game-altering frontend function ends the link (both sides), then works */
		static const struct { int onB; const char *cmd; const char *what; } fns[5] = {
			{ 0, "SER", "retro_serialize (save state)" }, { 0, "UNSER", "retro_unserialize (load state)" },
			{ 1, "CHEAT", "retro_cheat_set" }, { 0, "CHEATRESET", "retro_cheat_reset" }, { 1, "RESET", "retro_reset" } };
		for (int i = 0; i < 5; i++) {
			Child *X = fns[i].onB ? B : A, *Y = fns[i].onB ? A : B;
			const char *xn = fns[i].onB ? "B" : "A";
			snap(A, "A"); snap(B, "B");
			long okX = kv(X, "ok");
			long okA0 = 0, okB0 = 0; (void)okA0; (void)okB0;
			int r = cmd_R(X, fns[i].cmd, 20000);
			if (!strcmp(fns[i].cmd, "SER")) check(r && kv(X, "ret") == 1 && kv(X, "size") > 1000, "%s: %s succeeds and ends the link", xn, fns[i].what);
			else if (!strcmp(fns[i].cmd, "UNSER")) check(r && kv(X, "ret") == 1, "%s: %s succeeds and ends the link", xn, fns[i].what);
			else if (!strcmp(fns[i].cmd, "CHEAT")) check(r && kv(X, "wr") == 0x42, "%s: %s works (WRAM C300 = 0x42) and ends the link", xn, fns[i].what);
			else if (!strcmp(fns[i].cmd, "RESET")) check(r && kv(X, "ok") < okX, "%s: %s works (transfer count %ld -> %ld) and ends the link", xn, fns[i].what, okX, kv(X, "ok"));
			else check(r, "%s: %s accepted and ends the link", xn, fns[i].what);
			send_cmd(A, "RUN_MS 500"); wait_R(A, 10000);
			long frA1 = kv(A, "fr"), okA1 = kv(A, "ok");
			send_cmd(B, "RUN_MS 500"); wait_R(B, 10000);
			long frB1 = kv(B, "fr"), okB1 = kv(B, "ok");
			check(count_msg(A, aend) == i + 1 && count_msg(B, bend) == i + 1, "%s: link ended on BOTH consoles with the restored-controls notice (A=%d '%s', B=%d)", fns[i].what, count_msg(A, aend), aend, count_msg(B, bend));
			(void)Y;
			send_cmd(A, "RUN_MS 400"); wait_R(A, 10000);
			send_cmd(B, "RUN_MS 400"); wait_R(B, 10000);
			check(kv(A, "ok") == okA1 && kv(B, "ok") == okB1, "%s: no transfers after the end, no silent relink (A ok %ld, B ok %ld)", fns[i].what, okA1, okB1);
			check(kv(A, "fr") > frA1 && kv(B, "fr") > frB1, "%s: both games keep running single-player (fr A %ld->%ld, B %ld->%ld)", fns[i].what, frA1, kv(A, "fr"), frB1, kv(B, "fr"));
			check(cmd_R(A, "FF", 5000) && kv(A, "set") == 0 && kv(A, "rel") == 0, "%s: still no FF override calls", fns[i].what);
			if (i == 4) break;
			/* idle > 3 s (notice rate limit), then link again by re-selecting the mode */
			send_cmd(A, "RUN_MS 3300"); send_cmd(B, "RUN_MS 3300");
			wait_R(A, 30000); wait_R(B, 30000);
			send_cmd(A, "RESELECT"); send_cmd(B, "RESELECT");
			check(wait_R(A, 20000) && wait_R(B, 20000), "re-selected Direct Link Auto on both");
			snap(A, "A"); snap(B, "B");
			snprintf(cmd, sizeof(cmd), "RUN_OK %ld 30000", kv(A, "ok") + 60); send_cmd(A, cmd);
			snprintf(cmd, sizeof(cmd), "RUN_OK %ld 30000", kv(B, "ok") + 60); send_cmd(B, cmd);
			check(wait_R(A, 40000) && !strncmp(A->rline, "reached", 7) && wait_R(B, 40000) && !strncmp(B->rline, "reached", 7), "link works again after re-selection (+60)");
		}
		/* in-game saves are untouched: SRAM written during the links survived the reset */
		cmd_R(A, "SAVE", 10000); long svA = kv(A, "v");
		cmd_R(B, "SAVE", 10000); long svB = kv(B, "v");
		check(svA >= (long)TARGET && svB >= 60, "SRAM kept the transfers made during the links (A=%ld B=%ld)", svA, svB);
		dump_msgs("A", A); dump_msgs("B", B);
		quit_child(A); quit_child(B);
		goto done;
	}

'''
t = t[:i] + new + t[j:]
# throttle: add slow motion, no FF override
t = t.replace('static const struct { unsigned mode; const char *name; } modes[3] = {\n			{ RETRO_THROTTLE_FRAME_STEPPING, "frame stepping" }, { RETRO_THROTTLE_FAST_FORWARD, "fast-forward (not inhibited)" },\n			{ RETRO_THROTTLE_REWINDING, "rewinding" } };\n		for (int i = 0; i < 3; i++) {',
 'static const struct { unsigned mode; const char *name; } modes[4] = {\n			{ RETRO_THROTTLE_FRAME_STEPPING, "frame stepping" }, { RETRO_THROTTLE_FAST_FORWARD, "fast-forward" },\n			{ RETRO_THROTTLE_REWINDING, "rewinding" }, { RETRO_THROTTLE_SLOW_MOTION, "slow motion" } };\n		for (int i = 0; i < 4; i++) {')
assert 'modes[4]' in t
t = t.replace('if (i == 2) break;\n			send_cmd(A, "RESELECT")', 'if (i == 3) break;\n			send_cmd(A, "RESELECT")')
t = t.replace('check(cmd_R(A, "FF", 5000) && kv(A, "rel") == i + 1 && kv(A, "set") == i + 1, "%s: FF override released (set=%ld rel=%ld)"', 'check(cmd_R(A, "FF", 5000) && kv(A, "rel") == 0 && kv(A, "set") == 0, "%s: no FF override involved (set=%ld rel=%ld)"')
t = t.replace('check(cmd_R(A, "FF", 5000) && kv(A, "set") == 1 && kv(A, "rel") == 1, "A: FF override released after the stall ended the link");', 'check(cmd_R(A, "FF", 5000) && kv(A, "set") == 0 && kv(A, "rel") == 0, "A: no FF override calls");')
assert 'rel") == i + 1' not in t and '"A: FF override released' not in t
open(H, "w", encoding="utf-8").write(t)
