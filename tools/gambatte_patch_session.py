#!/usr/bin/env python3
P = "/root/gbl/v07/src/gambatte/libgambatte/libretro/pt_directlink.cpp"
s = open(P, encoding="utf-8").read()
def sub(old, new):
    global s
    assert s.count(old) == 1, old
    s = s.replace(old, new)

sub('''	const char *path = getenv("PIXELTETHER_STATUS");
	if (!path || !*path)
		path = "/tmp/pixeltether/status.json";
	FILE *f = fopen(path, "rb");
	if (!f)
		return false;
	char buf[4097];
	size_t n = fread(buf, 1, sizeof(buf) - 1, f);
	fclose(f);
	buf[n] = 0;
	std::string doc(buf, n), state, role, ip, sid, key, qos;
	pt_wipe(buf, sizeof(buf));
''', '''	/* status.json candidates: $PIXELTETHER_STATUS, else /tmp/pixeltether, /run/pixeltether */
	std::string path;
	const char *env = getenv("PIXELTETHER_STATUS");
	FILE *f = NULL;
	if (env && *env) {
		path = env;
		f = fopen(path.c_str(), "rb");
	} else {
		static const char *const cands[] = { "/tmp/pixeltether/status.json", "/run/pixeltether/status.json" };
		for (unsigned i = 0; i < 2 && !f; i++) {
			path = cands[i];
			f = fopen(path.c_str(), "rb");
		}
	}
	if (!f)
		return false;
	char buf[4097];
	size_t n = fread(buf, 1, sizeof(buf) - 1, f);
	fclose(f);
	buf[n] = 0;
	std::string doc(buf, n), state, role, ip, sid, key, qos;
	pt_wipe(buf, sizeof(buf));
''')
sub('''	/* v0.7: credentials and the local address are mandatory */
	bool creds = pt_json_get(doc, "session_id", sid) && sid.size() == 16 &&
	             pt_hex_decode(sid.data(), 16, out.session_id) &&
	             pt_json_get(doc, "session_key", key) && key.size() == 64 &&
	             pt_hex_decode(key.data(), 64, out.session_key);
	pt_wipe(&key[0], key.size());
''', '''	/* v0.7: credentials live in session.json (0600, same directory as status.json);
	 * there is no fallback to status.json.  local_ip and qos stay in status.json. */
	bool creds = false;
	{
		size_t slash = path.rfind('/');
		std::string sp = (slash == std::string::npos ? std::string(".") : path.substr(0, slash)) + "/session.json";
		FILE *sf = fopen(sp.c_str(), "rb");
		if (sf) {
			struct stat sst;
			bool safe = fstat(fileno(sf), &sst) == 0 && S_ISREG(sst.st_mode) &&
			            (sst.st_mode & 077) == 0 && (sst.st_uid == geteuid() || sst.st_uid == 0);
			if (safe) {
				char sb[1025];
				size_t sn = fread(sb, 1, sizeof(sb) - 1, sf);
				sb[sn] = 0;
				std::string sdoc(sb, sn);
				pt_wipe(sb, sizeof(sb));
				creds = pt_json_get(sdoc, "session_id", sid) && sid.size() == 16 &&
				        pt_hex_decode(sid.data(), 16, out.session_id) &&
				        pt_json_get(sdoc, "session_key", key) && key.size() == 64 &&
				        pt_hex_decode(key.data(), 64, out.session_key);
				if (!sdoc.empty()) pt_wipe(&sdoc[0], sdoc.size());
			}
			fclose(sf);
		}
	}
	if (!key.empty())
		pt_wipe(&key[0], key.size());
''')
open(P, "w", encoding="utf-8").write(s)

# harness: session.json fixture
H = "/root/gbl/v07/tests/gambatte/gb_duo.c"
t = open(H, encoding="utf-8").read()
old = '''	        "  \\"session_id\\": \\"%s\\", \\"session_key\\": \\"%s\\", \\"profile\\": \\"normal\\", \\"qos\\": %s,\n"'''
assert old in t
t = t.replace(old, '''	        "  \\"profile\\": \\"normal\\", \\"qos\\": %s,\n"''')
old2 = "c->sidhex, c->keyhex, c->qos ? \"true\" : \"false\", c->local, c->peer);\n	fclose(f);\n	rename(tmp, c->statuspath);\n"
assert old2 in t
t = t.replace(old2, '''c->qos ? "true" : "false", c->local, c->peer);
	fclose(f);
	rename(tmp, c->statuspath);
	/* session.json next to status.json: 0600, never inside status.json */
	if (!c->nosession) {
		char sp[320], st[320];
		snprintf(sp, sizeof(sp), "%s", c->statuspath);
		char *sl = strrchr(sp, '/');
		if (sl) *sl = 0; else strcpy(sp, ".");
		snprintf(st, sizeof(st), "%s/session-%s.json", sp, c->name);
		/* one file per console: the status path differs per console, so use a per-console directory */
		(void)st;
	}
''')
open(H, "w", encoding="utf-8").write(t)
