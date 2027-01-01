/* PixelTether "Direct Link Auto" for Gambatte. See pt_directlink.h. GPLv2. */
#include "pt_directlink.h"

/* the core-version string the updater reads from the .so (also logged at connect) */
const char pt_gb_core_id[] __attribute__((used)) = PT_GB_CORE_ID;
#include "pt_muos_link.h"

#if defined(PT_DIRECTLINK)

#include "gambatte_log.h"
#include "libretro.h"
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <errno.h>
#include <unistd.h>
#include <fcntl.h>
#include <time.h>
#include <poll.h>
#include <sys/types.h>
#include <sys/socket.h>
#include <sys/stat.h>
#include <netinet/in.h>
#include <netinet/tcp.h>
#include <arpa/inet.h>
#include <stdarg.h>
#include "pt_linkinfo.h"
#include "pth_client.h"
#include "pth_proto.h"

/* Frontend log + always-on core-gambatte.log (pt_linkinfo.h). */
static void pt_glog(enum retro_log_level level, const char *fmt, ...)
{
	char line[600];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(line, sizeof(line), fmt, ap);
	va_end(ap);
	gambatte_log(level, "%s", line);
	size_t n = strlen(line);
	while (n && (line[n - 1] == '\n' || line[n - 1] == '\r'))
		line[--n] = 0;
	pt_li_filef("%s", line);
}

void pt_link_note(const char *fmt, ...)
{
	char line[520];
	va_list ap;
	va_start(ap, fmt);
	vsnprintf(line, sizeof(line), fmt, ap);
	va_end(ap);
	pt_glog(RETRO_LOG_INFO, "PixelTether link: %s\n", line);
}

static void pt_li_gambatte_hook(const char *line)
{
	gambatte_log(RETRO_LOG_INFO, "PixelTether link: %s\n", line);
}

static void pt_li_setup()
{
	static bool done = false;
	if (done)
		return;
	done = true;
	snprintf(pt_li_name, sizeof(pt_li_name), "gambatte");
	pt_li_hook = pt_li_gambatte_hook;
	pt_li_filef("Gambatte link: uid %u euid %u, PIXELTETHER_STATUS %s", (unsigned)getuid(), (unsigned)geteuid(),
	            getenv("PIXELTETHER_STATUS") ? "set" : "not set");
}

int pt_link_reason()
{
	return pt_li_last();
}

/* Core log next to the game (<rom dir>/pixeltether-logs/core-gambatte.log,
 * truncated here; silently off when the ROM folder is not writable) and the
 * identity lines that let two consoles' logs be compared. */
/* identity of the loaded content (v0.8.1 identity exchange) */
static std::string g_id_rom, g_id_sha, g_id_version;
static uint8_t g_id_sha_raw[32];
static size_t g_id_size;

/* printable, one line, bounded: names come from file names and the other console */
static std::string pt_clean(const std::string &s, size_t max)
{
	std::string o;
	for (size_t i = 0; i < s.size() && o.size() < max; i++) {
		unsigned char ch = (unsigned char)s[i];
		o += (ch < 0x20 || ch == 0x7f) ? '?' : (char)ch;
	}
	return o;
}

void pt_set_logs(bool on)
{
	pt_li_setup();
	pt_li_set_logs(on);
}

void pt_log_content(const char *rom_path, const void *rom, size_t rom_size, const char *version)
{
	pt_sha256 s;
	uint8_t d[32];
	char hex[65];
	const char *base = rom_path ? strrchr(rom_path, '/') : NULL;
	pt_li_setup();
	pt_li_set_rom(rom_path);
	pt_sha256_init(&s);
	pt_sha256_update(&s, rom, rom_size);
	pt_sha256_final(&s, d);
	for (int i = 0; i < 32; i++)
		snprintf(hex + 2 * i, 3, "%02x", d[i]);
	pt_li_filef("identity: core gambatte %s, rom=%s size=%zu sha256=%s", version ? version : "",
	            base ? base + 1 : (rom_path ? rom_path : "?"), rom_size, hex);
	g_id_rom = pt_clean(base ? base + 1 : (rom_path ? rom_path : "?"), 120);
	g_id_sha = hex;
	memcpy(g_id_sha_raw, d, 32);
	g_id_size = rom_size;
	g_id_version = pt_clean(version ? version : "", 40);
}

void pt_log_save_memory(const char *when, const void *p, size_t n)
{
	const unsigned char *b = (const unsigned char *)p;
	unsigned long long h = 0xcbf29ce484222325ULL;
	size_t used = 0;
	for (size_t i = 0; b && i < n; i++) {
		if (b[i] != 0xFF && b[i] != 0x00)
			used = i + 1;
		h ^= b[i];
		h *= 0x100000001b3ULL;
	}
	pt_li_filef("identity: save memory %s: %zu bytes, last non-blank byte at %zu, fnv64=%016llx",
	            when, n, used, h);
}

static unsigned long long pt_now_ms()
{
	struct timespec ts;
	clock_gettime(CLOCK_MONOTONIC, &ts);
	return (unsigned long long)ts.tv_sec * 1000ULL + (unsigned long long)(ts.tv_nsec / 1000000);
}

static void pt_wipe(void *p, size_t n)
{
	volatile unsigned char *v = static_cast<volatile unsigned char *>(p);
	while (n--)
		*v++ = 0;
}

static bool pt_random(uint8_t *p, size_t n)
{
	int fd = open("/dev/urandom", O_RDONLY);
	if (fd < 0)
		return false;
	size_t got = 0;
	while (got < n) {
		ssize_t r = read(fd, p + got, n - got);
		if (r <= 0) {
			if (r < 0 && errno == EINTR)
				continue;
			close(fd);
			return false;
		}
		got += (size_t)r;
	}
	close(fd);
	return true;
}

void PtStatus::wipe()
{
	pt_wipe(session_key, sizeof(session_key));
}

/* ---- status.json (tiny tolerant extractor for flat string fields) ---- */

static bool pt_json_get(const std::string &doc, const char *key, std::string &out)
{
	std::string pat = std::string("\"") + key + "\"";
	size_t p = doc.find(pat);
	out.clear();
	if (p == std::string::npos)
		return false;
	p += pat.size();
	while (p < doc.size() && (doc[p] == ' ' || doc[p] == '\t' || doc[p] == '\n' || doc[p] == '\r'))
		p++;
	if (p >= doc.size() || doc[p] != ':')
		return false;
	p++;
	while (p < doc.size() && (doc[p] == ' ' || doc[p] == '\t' || doc[p] == '\n' || doc[p] == '\r'))
		p++;
	if (p >= doc.size())
		return false;
	if (doc[p] == '"') {
		size_t e = doc.find('"', p + 1);
		if (e == std::string::npos)
			return false;
		out = doc.substr(p + 1, e - p - 1);
		return true;
	}
	size_t e = p;
	while (e < doc.size() && doc[e] != ',' && doc[e] != '}' && doc[e] != ' ' && doc[e] != '\n' && doc[e] != '\r')
		e++;
	out = doc.substr(p, e - p);
	if (out == "null")
		out.clear();
	return true;
}

static bool pt_valid_ipv4(const std::string &s)
{
	struct in_addr a;
	return !s.empty() && inet_pton(AF_INET, s.c_str(), &a) == 1;
}

bool pt_relay_local_ip(std::string &ip)
{
	ip.clear();
	pt_li_setup();
	static char buf[PT_LI_DOC];
	pt_li_get(buf, sizeof(buf));
	std::string doc(buf), via, local;
	pt_wipe(buf, sizeof(buf));
	if (!pt_json_get(doc, "usb_via", via) || via != "relay")
		return false;
	if (!pt_json_get(doc, "local_ip", local) || !pt_valid_ipv4(local))
		return false;
	ip = local;
	return true;
}

static bool pt_parse_phone_test(const char *s, PtStatus &out)
{
	/* Format: "host:port:sid_hex:key_hex:peer_kind" (shared with ptlock / gpSP tests) */
	if (!s || !*s)
		return false;
	const char *p1 = strchr(s, ':');
	const char *p2 = p1 ? strchr(p1 + 1, ':') : NULL;
	const char *p3 = p2 ? strchr(p2 + 1, ':') : NULL;
	const char *p4 = p3 ? strchr(p3 + 1, ':') : NULL;
	if (!p1 || !p2 || !p3 || !p4)
		return false;
	std::string host(s, (size_t)(p1 - s));
	std::string port_s(p1 + 1, (size_t)(p2 - (p1 + 1)));
	std::string sid(p2 + 1, (size_t)(p3 - (p2 + 1)));
	std::string key(p3 + 1, (size_t)(p4 - (p3 + 1)));
	std::string pkind(p4 + 1);
	bool ok = (pkind == "android_host") && pt_valid_ipv4(host) &&
	          sid.size() == 16 && pt_hex_decode(sid.data(), 16, out.session_id) &&
	          key.size() == 64 && pt_hex_decode(key.data(), 64, out.session_key);
	if (!key.empty())
		pt_wipe(&key[0], key.size());
	if (!ok) {
		out.wipe();
		return false;
	}
	int port = atoi(port_s.c_str());
	out.phone_room = true;
	out.host = false;
	out.peer_ip = host;
	out.server_port = (port > 0 && port <= 65535) ? port : PTH_PORT;
	out.transport = "phone_room";
	out.connected = true;
	return true;
}

static bool pt_read_session(PtStatus &out)
{
	out.wipe();
	out = PtStatus();
	pt_li_setup();
	const char *test_env = getenv("PT_PHONE_TEST");
	if (test_env && *test_env)
		return pt_parse_phone_test(test_env, out);
	/* linkd's link.sock first, else status.json + session.json (trust rule,
	 * candidates and logging: pt_linkinfo.h) */
	pt_li_invalidate();
	static char buf[PT_LI_DOC];
	int why = pt_li_get(buf, sizeof(buf));
	std::string doc(buf), state, role, ip, sid, key, qos;
	pt_wipe(buf, sizeof(buf));
	if (why != PT_LI_LINKED || !pt_json_get(doc, "state", state) || state != "connected") {
		if (!doc.empty()) pt_wipe(&doc[0], doc.size());
		return false;
	}
	/* Automatic mode: peer_kind "android_host" -> phone room serial relay;
	 * anything else -> direct 2-player Gambatte link on TCP 56400 / 56401. */
	struct pt_li_phone_info pi;
	if (pt_li_phone_extract(doc.c_str(), &pi) && strcmp(pi.peer_kind, "android_host") == 0) {
		pt_json_get(doc, "transport", out.transport);
		pt_json_get(doc, "qos", qos);
		out.qos = (qos == "true");
		if (!doc.empty()) pt_wipe(&doc[0], doc.size());
		std::string pip(pi.peer_ip);
		std::string dname(pi.device_name);
		bool ok = pt_valid_ipv4(pip) &&
		          strlen(pi.session_id) == 16 && pt_hex_decode(pi.session_id, 16, out.session_id) &&
		          strlen(pi.session_key) == 64 && pt_hex_decode(pi.session_key, 64, out.session_key);
		int sport = pi.server_port ? pi.server_port : PTH_PORT;
		pt_wipe(&pi, sizeof(pi));
		if (!ok) {
			out.wipe();
			return false;
		}
		out.phone_room = true;
		out.host = false;
		out.peer_ip = pip;
		out.server_port = sport;
		out.device_name = dname;
		out.connected = true;
		return true;
	}
	pt_wipe(&pi, sizeof(pi));
	pt_json_get(doc, "role", role);
	pt_json_get(doc, "peer_ip", ip);
	pt_json_get(doc, "local_ip", out.local_ip);
	pt_json_get(doc, "transport", out.transport);
	pt_json_get(doc, "qos", qos);
	out.qos = (qos == "true");
	/* v0.7: credentials come from session.json (0600) or link.sock, never from
	 * status.json; pt_li_get only puts them in the document when trusted. */
	bool creds = pt_json_get(doc, "session_id", sid) && sid.size() == 16 &&
	             pt_hex_decode(sid.data(), 16, out.session_id) &&
	             pt_json_get(doc, "session_key", key) && key.size() == 64 &&
	             pt_hex_decode(key.data(), 64, out.session_key);
	if (!doc.empty()) pt_wipe(&doc[0], doc.size());
	if (!key.empty())
		pt_wipe(&key[0], key.size());
	if (!creds || !pt_valid_ipv4(out.local_ip)) {
		out.wipe();
		return false;
	}
	if (role == "host") {
		out.host = true;
		if (pt_valid_ipv4(ip))
			out.peer_ip = ip; /* optional accept filter */
	} else if (role == "guest") {
		out.host = false;
		if (!pt_valid_ipv4(ip)) {
			out.wipe();
			return false;
		}
		out.peer_ip = ip;
	} else {
		out.wipe();
		return false;
	}
	out.connected = true;
	return true;
}

/* Order: PixelTether session (status.json + session.json) first, then the muOS
 * Device Link file (lower address = host), else not connected. */
bool pt_read_status(PtStatus &out)
{
	if (pt_read_session(out))
		return true;
	pt_muos_link ml;
	if (!pt_muos_get(&ml))
		return false;
	out.wipe();
	out = PtStatus();
	out.host = ml.host != 0;
	out.local_ip = ml.local_ip;
	out.peer_ip = ml.peer_ip;
	out.transport = "muos";
	memcpy(out.session_key, ml.key, sizeof(out.session_key));
	memcpy(out.session_id, ml.id, sizeof(out.session_id));
	out.connected = true;
	return true;
}

/* ---- PtLink ---- */

PtLink::PtLink()
: state_(ST_IDLE), is_server_(false), qos_(false), listen_fd_(-1), sock_(-1), connecting_fd_(-1)
, window_end_(0), attempt_start_(0), next_attempt_(0), outstanding_(0), event_(EV_NONE)
, role_('G'), hs_step_(0), hs_deadline_(0), auth_fails_(0), auth_failed_shown_(false), last_connect_err_(0)
, rxlen_(0), tx_seq_(0), rx_seq_(0), bad_frames_(0), bad_bytes_(0), bad_run_(0), garbage_run_(0)
, in_garbage_(false)
, thread_running_(false), quit_(false), in_run_(false), last_exit_ms_(0), stalled_(false)
, linked_at_ms_(0), last_stats_ms_(0), stats_ms_(PT_STATS_MS), transfers_(0), unanswered_(0)
, id_running_(false), id_quit_(false), id_state_(0), id_peer_addr_(0), other_game_new_(false)
, cable_(true), ir_on_(false), ir_peer_(false), ir_missing_new_(false), ir_rp_(0x3E), sq_n_(0), sq_popped_(0), ir_bounce_mark_(~0u)
, room_mode_(false), room_port_(0), room_cl_(NULL), room_fd_(-1), room_ptid_done_(false)
{
	irReset();
	memset(id_key_, 0, sizeof(id_key_));
	memset(key_, 0, sizeof(key_));
	memset(sid_, 0, sizeof(sid_));
	memset(nonce_own_, 0, sizeof(nonce_own_));
	memset(nonce_peer_, 0, sizeof(nonce_peer_));
	memset(rx_, 0, sizeof(rx_));
	pthread_mutex_init(&lock_, NULL);
}

PtLink::~PtLink()
{
	stop();
	pthread_mutex_destroy(&lock_);
}

void PtLink::wipeSecrets()
{
	pt_wipe(key_, sizeof(key_));
	pt_wipe(nonce_own_, sizeof(nonce_own_));
	pt_wipe(nonce_peer_, sizeof(nonce_peer_));
	pt_wipe(rx_, sizeof(rx_));
	rxlen_ = 0;
}

void PtLink::closeSock()
{
	pthread_mutex_lock(&lock_);
	if (sock_ >= 0) {
		close(sock_);
		sock_ = -1;
	}
	pthread_mutex_unlock(&lock_);
}

void PtLink::closeRoom()
{
	pthread_mutex_lock(&lock_);
	room_fd_ = -1;
	pthread_mutex_unlock(&lock_);
	if (room_cl_) {
		pth_client_free(room_cl_);
		room_cl_ = NULL;
	}
	room_ptid_done_ = false;
}

int PtLink::roomPoll(int timeout_ms)
{
	if (!room_cl_)
		return PTH_C_FAILED;
	int ph = pth_client_poll(room_cl_, timeout_ms);
	int fd = pth_client_fd(room_cl_);
	pthread_mutex_lock(&lock_);
	room_fd_ = fd;
	pthread_mutex_unlock(&lock_);
	return ph;
}

void PtLink::stop(const char *why)
{
	if (thread_running_) {
		quit_ = true;
		pthread_join(thread_, NULL);
		thread_running_ = false;
	}
	if (state_ == ST_LINKED)
		logClose(why);
	idJoin();
	closeSock();
	closeRoom();
	if (listen_fd_ >= 0) { close(listen_fd_); listen_fd_ = -1; }
	if (connecting_fd_ >= 0) { close(connecting_fd_); connecting_fd_ = -1; }
	state_ = ST_IDLE;
	event_ = EV_NONE;
	outstanding_ = 0;
	stalled_ = false;
	wipeSecrets();
}

/* Totals when a connected link ends: why it ended first (a voluntary close reads as one). */
void PtLink::logClose(const char *why)
{
	irLogTotals();
	unsigned long long up = linked_at_ms_ ? pt_now_ms() - linked_at_ms_ : 0;
	unsigned frame_sz = room_mode_ ? 2u : (unsigned)PT_FRAME_LEN;
	pt_glog(RETRO_LOG_INFO, "PixelTether link: closed: %s; bad_frames=%u bad_bytes=%u tx=%u rx=%u, "
	        "up %llu.%llu s, transfers=%u unanswered=%u, bytes tx=%u rx=%u\n",
	        why, bad_frames_, bad_bytes_, (unsigned)tx_seq_, (unsigned)rx_seq_, up / 1000, (up % 1000) / 100,
	        transfers_, unanswered_, (unsigned)tx_seq_ * frame_sz, (unsigned)rx_seq_ * frame_sz);
}

void PtLink::logStats()
{
	unsigned long long up = pt_now_ms() - linked_at_ms_;
	pt_glog(RETRO_LOG_INFO, "PixelTether link: stats: up %llu s, transfers=%u unanswered=%u tx=%u rx=%u bad_frames=%u\n",
	        up / 1000, transfers_, unanswered_, (unsigned)tx_seq_, (unsigned)rx_seq_, bad_frames_);
}

bool PtLink::bindLocal(int fd, unsigned port)
{
	struct sockaddr_in a;
	memset(&a, 0, sizeof(a));
	a.sin_family = AF_INET;
	a.sin_port = htons((unsigned short)port);
	if (inet_pton(AF_INET, local_ip_.c_str(), &a.sin_addr) != 1)
		return false;
	return bind(fd, (struct sockaddr *)&a, sizeof(a)) == 0;
}

/* TCP_NODELAY (verified with getsockopt) and, when status.json asks for it,
 * IP_TOS 0xB8 / SO_PRIORITY 6.  Returns false if NODELAY could not be set. */
bool PtLink::configureSocket(int fd)
{
	int one = 1;
	setsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &one, sizeof(one));
	int nd = 0; socklen_t l = sizeof(nd);
	if (getsockopt(fd, IPPROTO_TCP, TCP_NODELAY, &nd, &l) < 0 || !nd) {
		pt_glog(RETRO_LOG_ERROR, "PixelTether link: TCP_NODELAY not active\n");
		return false;
	}
	if (qos_) {
		int tos = PT_IP_TOS_EF, prio = 6;
		setsockopt(fd, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
		setsockopt(fd, SOL_SOCKET, SO_PRIORITY, &prio, sizeof(prio));
	}
	return true;
}

bool PtLink::start(const PtStatus &st)
{
	stop();
	if (!st.connected)
		return false;

	unsigned window = PT_DEFAULT_WINDOW_MS;
	const char *w = getenv("PIXELTETHER_LINK_WINDOW_MS"); /* test hook */
	if (w && atoi(w) > 0)
		window = (unsigned)atoi(w);

	room_mode_ = st.phone_room;
	room_port_ = st.server_port ? st.server_port : PTH_PORT;
	room_name_ = st.device_name;
	room_err_logged_.clear();
	is_server_ = room_mode_ ? false : st.host;
	role_ = is_server_ ? 'H' : 'G';
	qos_ = st.qos;
	peer_ip_ = st.peer_ip;
	local_ip_ = st.local_ip;
	memcpy(key_, st.session_key, sizeof(key_));
	memcpy(sid_, st.session_id, sizeof(sid_));
	auth_fails_ = 0;
	auth_failed_shown_ = false;
	bad_frames_ = bad_bytes_ = 0;
	transfers_ = unanswered_ = 0;
	linked_at_ms_ = 0;
	other_game_new_ = false;
	stats_ms_ = PT_STATS_MS;
	const char *sm = getenv("PIXELTETHER_LINK_STATS_MS"); /* test hook */
	if (sm && atoi(sm) > 0)
		stats_ms_ = (unsigned)atoi(sm);
	if (room_mode_) {
		pt_glog(RETRO_LOG_INFO, "PixelTether link: connecting to phone room %s:%d (GB/GBC serial relay)\n",
		        peer_ip_.c_str(), room_port_);
	} else if (is_server_) {
		int fd = socket(AF_INET, SOCK_STREAM, 0);
		if (fd < 0) {
			wipeSecrets();
			return false;
		}
		int one = 1;
		setsockopt(fd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
		if (qos_) {
			int tos = PT_IP_TOS_EF;
			setsockopt(fd, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
		}
		if (!bindLocal(fd, PT_LINK_PORT) || listen(fd, 1) < 0) {
			pt_glog(RETRO_LOG_ERROR, "PixelTether link: server bind/listen on %s failed: %s\n", local_ip_.c_str(), strerror(errno));
			close(fd);
			wipeSecrets();
			return false;
		}
		fcntl(fd, F_SETFL, fcntl(fd, F_GETFL, 0) | O_NONBLOCK);
		listen_fd_ = fd;
		pt_glog(RETRO_LOG_INFO, "PixelTether link: listening on %s:%d\n", local_ip_.c_str(), PT_LINK_PORT);
	} else {
		pt_glog(RETRO_LOG_INFO, "PixelTether link: connecting from %s to %s:%d\n", local_ip_.c_str(), peer_ip_.c_str(), PT_LINK_PORT);
	}
	last_connect_err_ = 0;
	unsigned long long now = pt_now_ms();
	window_end_ = now + window;
	next_attempt_ = now;
	attempt_start_ = 0;
	quit_ = false;
	stalled_ = false;
	in_run_ = false;
	last_exit_ms_ = 0;
	rxlen_ = 0;
	state_ = ST_PENDING;
	if (pthread_create(&thread_, NULL, &PtLink::watchdogMain, this) == 0) {
		thread_running_ = true;
	} else {
		pt_glog(RETRO_LOG_WARN, "PixelTether link: watchdog thread unavailable; stall is detected at resume only\n");
	}
	return true;
}

void *PtLink::watchdogMain(void *arg)
{
	static_cast<PtLink *>(arg)->watchdog();
	return NULL;
}

void PtLink::watchdog()
{
	while (!quit_) {
		usleep(25000);
		pthread_mutex_lock(&lock_);
		int wfd = room_mode_ ? room_fd_ : sock_;
		if (state_ == ST_LINKED && wfd >= 0 && !in_run_ && last_exit_ms_ &&
				pt_now_ms() - last_exit_ms_ > PT_STALL_MS && !stalled_) {
			stalled_ = true;
			shutdown(wfd, SHUT_RDWR); /* peer sees EOF; fd is closed by main thread */
		}
		pthread_mutex_unlock(&lock_);
	}
}

void PtLink::runBegin()
{
	if (state_ == ST_IDLE)
		return;
	pthread_mutex_lock(&lock_);
	bool late = state_ == ST_LINKED && last_exit_ms_ && pt_now_ms() - last_exit_ms_ > PT_STALL_MS;
	in_run_ = true;
	pthread_mutex_unlock(&lock_);
	if (state_ == ST_LINKED && (stalled_ || late)) {
		pt_glog(RETRO_LOG_INFO, "PixelTether link: frontend stalled; closing link\n");
		dropLink(EV_DROPPED, "this console's frontend stopped running the game > 400 ms (menu or pause)");
	}
}

void PtLink::runEnd()
{
	pthread_mutex_lock(&lock_);
	in_run_ = false;
	last_exit_ms_ = pt_now_ms();
	pthread_mutex_unlock(&lock_);
}

void PtLink::dropLink(Event ev, const char *why)
{
	if (state_ == ST_LINKED)
		logClose(why);
	id_quit_ = true;   /* the identity thread ends by itself; joined by poll()/stop() */
	closeSock();
	closeRoom();
	if (listen_fd_ >= 0) { close(listen_fd_); listen_fd_ = -1; }
	if (connecting_fd_ >= 0) { close(connecting_fd_); connecting_fd_ = -1; }
	state_ = ST_IDLE;
	outstanding_ = 0;
	event_ = ev;
	wipeSecrets();
	/* watchdog thread is joined later by stop(); it is harmless while idle */
}

void PtLink::endLink(const char *why)
{
	if (state_ == ST_LINKED)
		dropLink(EV_DROPPED, why);
}

bool PtLink::takeOtherGame(std::string &name)
{
	if (!other_game_new_)
		return false;
	other_game_new_ = false;
	name = other_game_;
	return true;
}

/* ---- identity side connection (v0.8.1, TCP PT_ID_PORT) ----
 * message = "PTID" | role | u16 length (big endian) | text | HMAC-SHA256(key, "PTID" | role | sid | text)
 * text = key=value lines: core, version, rom, size, sha256, opts.  Runs on its own thread for at most
 * PT_ID_DEADLINE_MS after the link is up; the main thread only reads the result (poll). */
static bool pt_id_wait(int fd, short ev, int ms)
{
	struct pollfd p;
	p.fd = fd; p.events = ev; p.revents = 0;
	return ::poll(&p, 1, ms) > 0 && (p.revents & ev);
}

static void pt_id_tag(const uint8_t key[32], uint8_t role, const uint8_t sid[8], const std::string &text, uint8_t out[32])
{
	std::string m("PTID");
	m += (char)role;
	m.append((const char *)sid, 8);
	m += text;
	pt_hmac_sha256(key, 32, (const uint8_t *)m.data(), m.size(), out);
}

void *PtLink::idMain(void *arg)
{
	static_cast<PtLink *>(arg)->idRun();
	return NULL;
}

bool PtLink::idExchange(int fd, unsigned long long end, std::string &peer, int &result)
{
	std::string msg("PTID");
	msg += (char)role_;
	msg += (char)((id_own_.size() >> 8) & 0xFF);
	msg += (char)(id_own_.size() & 0xFF);
	msg += id_own_;
	uint8_t tag[32];
	pt_id_tag(id_key_, role_, sid_, id_own_, tag);
	msg.append((const char *)tag, 32);
	size_t off = 0;
	while (off < msg.size()) {
		if (id_quit_ || pt_now_ms() >= end)
			return false;
		if (!pt_id_wait(fd, POLLOUT, 100))
			continue;
		ssize_t n = ::send(fd, msg.data() + off, msg.size() - off, MSG_NOSIGNAL);
		if (n <= 0 && errno != EAGAIN && errno != EINTR) return false;
		if (n > 0) off += (size_t)n;
	}
	std::string in;
	size_t want = 7;
	while (in.size() < want) {
		if (id_quit_ || pt_now_ms() >= end) return false;
		if (!pt_id_wait(fd, POLLIN, 100)) continue;
		char b[512];
		size_t room = want - in.size() < sizeof(b) ? want - in.size() : sizeof(b);
		ssize_t n = recv(fd, b, room, 0);
		if (n == 0) return false;
		if (n < 0) { if (errno == EAGAIN || errno == EINTR) continue; return false; }
		in.append(b, (size_t)n);
		if (in.size() == 7 && want == 7) {
			const uint8_t peer_role = role_ == 'H' ? 'G' : 'H';
			size_t len = ((size_t)(uint8_t)in[5] << 8) | (uint8_t)in[6];
			if (in.compare(0, 4, "PTID") || (uint8_t)in[4] != peer_role || len > PT_ID_MAX_TEXT) {
				result = 3;
				return false;
			}
			want = 7 + len + 32;
		}
	}
	std::string text = in.substr(7, want - 7 - 32);
	uint8_t exp[32];
	pt_id_tag(id_key_, (uint8_t)in[4], sid_, text, exp);
	bool ok = pt_ct_eq(exp, (const uint8_t *)in.data() + want - 32, 32);
	pt_wipe(exp, sizeof(exp));
	if (!ok) { result = 3; return false; }
	peer = text;
	result = 1;
	return true;
}

void PtLink::idRun()
{
	unsigned long long end = pt_now_ms() + PT_ID_DEADLINE_MS;
	int fd = -1, lfd = -1, result = 2;
	std::string peer;
	if (is_server_) {
		lfd = socket(AF_INET, SOCK_STREAM, 0);
		int one = 1;
		if (lfd >= 0)
			setsockopt(lfd, SOL_SOCKET, SO_REUSEADDR, &one, sizeof(one));
		if (lfd >= 0 && bindLocal(lfd, PT_ID_PORT) && listen(lfd, 1) == 0) {
			fcntl(lfd, F_SETFL, fcntl(lfd, F_GETFL, 0) | O_NONBLOCK);
			while (!id_quit_ && pt_now_ms() < end && fd < 0) {
				if (!pt_id_wait(lfd, POLLIN, 100))
					continue;
				struct sockaddr_in ca;
				socklen_t cl = sizeof(ca);
				int cfd = accept(lfd, (struct sockaddr *)&ca, &cl);
				if (cfd < 0)
					continue;
				if (ca.sin_addr.s_addr != id_peer_addr_) { close(cfd); continue; } /* the link peer only */
				fd = cfd;
			}
		}
	} else {
		while (!id_quit_ && pt_now_ms() < end && fd < 0) {
			int cfd = socket(AF_INET, SOCK_STREAM, 0);
			if (cfd < 0)
				break;
			fcntl(cfd, F_SETFL, fcntl(cfd, F_GETFL, 0) | O_NONBLOCK);
			struct sockaddr_in a;
			memset(&a, 0, sizeof(a));
			a.sin_family = AF_INET;
			a.sin_port = htons(PT_ID_PORT);
			a.sin_addr.s_addr = id_peer_addr_;
			bool up = false;
			if (bindLocal(cfd, 0)) {
				int r = connect(cfd, (struct sockaddr *)&a, sizeof(a));
				if (r == 0)
					up = true;
				else if (errno == EINPROGRESS && pt_id_wait(cfd, POLLOUT, 300)) {
					int err = 0; socklen_t el = sizeof(err);
					getsockopt(cfd, SOL_SOCKET, SO_ERROR, &err, &el);
					up = err == 0;
				}
			}
			if (up) { fd = cfd; break; }
			close(cfd);
			for (int i = 0; i < 4 && !id_quit_; i++)
				usleep(50000);   /* the host may not listen yet (or is a v0.8.0 core) */
		}
	}
	if (fd >= 0) {
		fcntl(fd, F_SETFL, fcntl(fd, F_GETFL, 0) | O_NONBLOCK);
		idExchange(fd, end, peer, result);
		close(fd);
	}
	if (lfd >= 0)
		close(lfd);
	pt_wipe(id_key_, sizeof(id_key_));
	pthread_mutex_lock(&lock_);
	id_peer_ = peer;
	id_state_ = result;
	pthread_mutex_unlock(&lock_);
}

void PtLink::idJoin()
{
	if (!id_running_)
		return;
	id_quit_ = true;
	pthread_join(id_thread_, NULL);
	id_running_ = false;
	pt_wipe(id_key_, sizeof(id_key_));
}

static std::string pt_id_field(const std::string &text, const char *key)
{
	std::string k = std::string(key) + "=";
	size_t p = 0;
	while (p < text.size()) {
		size_t e = text.find('\n', p);
		if (e == std::string::npos) e = text.size();
		if (!text.compare(p, k.size(), k))
			return pt_clean(text.substr(p + k.size(), e - p - k.size()), 160);
		p = e + 1;
	}
	return "";
}

/* main thread: log what the identity thread found */
void PtLink::idReport()
{
	pthread_mutex_lock(&lock_);
	int st = id_state_;
	std::string peer = id_peer_;
	pthread_mutex_unlock(&lock_);
	if (st == 1) {
		std::string rom = pt_id_field(peer, "rom"), sha = pt_id_field(peer, "sha256");
		pt_link_note("identity, other console: core=%s rom=%s size=%s sha256=%s",
		             pt_id_field(peer, "core").c_str(), rom.c_str(), pt_id_field(peer, "size").c_str(), sha.c_str());
		pt_link_note("options, other console: %s", pt_id_field(peer, "opts").c_str());
		bool peer_ir = pt_id_field(peer, "ir") == "1";
		if (ir_on_ && peer_ir && state_ == ST_LINKED) {
			ir_peer_ = true;
			pt_link_note("infrared: on for both consoles (one connection with the cable)");
		} else if (ir_on_ && (ir_missing_new_ = true))
			pt_link_note("infrared: the other console has infrared off or a core older than 1.1.0; infrared stays off");
		else if (peer_ir)
			pt_link_note("infrared: on in the other console only; turn on \"Infrared (GBC)\" here to use it");
		if (!sha.empty() && sha == g_id_sha)
			pt_link_note("same game on both consoles (sha256 match)");
		else {
			pt_glog(RETRO_LOG_WARN, "PixelTether link: WARNING: the other console is running a different game: %s "
			        "(sha256 %.16s..., this console %s %.16s...). Paired versions of one game can trade; "
			        "otherwise the link may not work.\n", rom.c_str(), sha.c_str(), g_id_rom.c_str(), g_id_sha.c_str());
			if (state_ == ST_LINKED) {
				other_game_ = rom.empty() ? std::string("?") : rom;
				other_game_new_ = true;
			}
		}
	} else if (st == 3) {
		if (ir_on_) {
			ir_missing_new_ = true;
			pt_link_note("infrared: unavailable (identity rejected)");
		}
		pt_glog(RETRO_LOG_WARN, "PixelTether link: identity of the other console rejected (bad tag or format)\n");
	} else {
		if (ir_on_ && state_ == ST_LINKED) {
			ir_missing_new_ = true;
			pt_link_note("infrared: unavailable (no identity from the other console)");
		}
		pt_link_note("identity of the other console not received (its core is v0.8.0 or older, "
		             "or TCP %d is not carried); the link itself is not affected", PT_ID_PORT);
	}
	peer.assign(peer.size(), '\0');
}

/* Starts the pt7 handshake on a connected TCP socket.  On failure the socket is
 * closed and the state is left unchanged (still ST_PENDING). */
bool PtLink::beginHandshake(int fd)
{
	fcntl(fd, F_SETFL, fcntl(fd, F_GETFL, 0) | O_NONBLOCK);
	if (!configureSocket(fd)) {
		close(fd);
		return false;
	}
	uint8_t hello[PT_HELLO_LEN];
	if (!pt_random(nonce_own_, PT_NONCE_LEN)) {
		close(fd);
		return false;
	}
	hello[0] = 'P'; hello[1] = 'T'; hello[2] = PT_PROTO_VERSION; hello[3] = role_;
	memcpy(hello + 4, nonce_own_, PT_NONCE_LEN);
	memcpy(hello + 4 + PT_NONCE_LEN, sid_, 8);
	if (::send(fd, hello, sizeof(hello), MSG_NOSIGNAL) != (ssize_t)sizeof(hello)) {
		close(fd);
		return false;
	}
	pthread_mutex_lock(&lock_);
	sock_ = fd;
	pthread_mutex_unlock(&lock_);
	rxlen_ = 0;
	tx_seq_ = rx_seq_ = 0;
	bad_run_ = garbage_run_ = 0;
	in_garbage_ = false;
	hs_step_ = 0;
	hs_deadline_ = pt_now_ms() + PT_HANDSHAKE_MS;
	state_ = ST_HANDSHAKE;
	return true;
}

void PtLink::handshakeFailed(Event ev)
{
	pt_glog(RETRO_LOG_WARN, "PixelTether link: handshake failed (%s)\n",
	             ev == EV_VERSION ? "version mismatch" : ev == EV_AUTH_FAILED ? "authentication" : "timeout/closed");
	closeSock();
	rxlen_ = 0;
	if (ev != EV_NONE)
		auth_fails_++;
	if (is_server_) {
		if (auth_fails_ >= PT_MAX_AUTH_FAILS) {
			dropLink(ev);
			return;
		}
		state_ = ST_PENDING; /* keep listening until the window ends */
		if (ev != EV_NONE) {
			event_ = ev;
			auth_failed_shown_ = true;
		}
	} else if (ev == EV_NONE) {
		state_ = ST_PENDING;
		next_attempt_ = pt_now_ms() + 250;
	} else {
		dropLink(ev); /* client: wrong key / version is final, no retry */
	}
}

void PtLink::pollHandshake()
{
	unsigned long long now = pt_now_ms();
	if (now >= hs_deadline_) {
		handshakeFailed(EV_NONE);
		return;
	}
	bool closed = false;
	for (;;) {
		int r = fillRx();
		if (r < 0) closed = true;
		if (r <= 0) break;
	}
	const uint8_t peer_role = role_ == 'H' ? 'G' : 'H';
	if (hs_step_ == 0) {
		if (rxlen_ >= 3 && rx_[0] == 'P' && rx_[1] == 'T' && rx_[2] != PT_PROTO_VERSION) {
			handshakeFailed(EV_VERSION);
			return;
		}
		if (rxlen_ >= 1 && rx_[0] != 'P') { handshakeFailed(EV_AUTH_FAILED); return; }
		if (rxlen_ >= 2 && rx_[1] != 'T') { handshakeFailed(EV_AUTH_FAILED); return; }
		if (rxlen_ >= PT_HELLO_LEN) {
			if (rx_[3] != peer_role || !pt_ct_eq(rx_ + 4 + PT_NONCE_LEN, sid_, 8)) {
				handshakeFailed(EV_AUTH_FAILED);
				return;
			}
			memcpy(nonce_peer_, rx_ + 4, PT_NONCE_LEN);
			rxConsume(PT_HELLO_LEN);
			uint8_t m[PT_AUTH_LEN];
			m[0] = 'A';
			pt_auth_tag(key_, role_, nonce_own_, nonce_peer_, sid_, m + 1);
			if (::send(sock_, m, sizeof(m), MSG_NOSIGNAL) != (ssize_t)sizeof(m)) {
				handshakeFailed(EV_NONE);
				return;
			}
			hs_step_ = 1;
		}
	}
	if (hs_step_ == 1 && rxlen_ >= PT_AUTH_LEN) {
		uint8_t want[32];
		pt_auth_tag(key_, peer_role, nonce_peer_, nonce_own_, sid_, want);
		bool ok = rx_[0] == 'A' && pt_ct_eq(want, rx_ + 1, 32);
		pt_wipe(want, sizeof(want));
		if (!ok) {
			handshakeFailed(EV_AUTH_FAILED);
			return;
		}
		rxConsume(PT_AUTH_LEN);
		becomeLinked();
		return;
	}
	if (closed)
		handshakeFailed(EV_NONE);
}

void PtLink::becomeLinked()
{
	fcntl(sock_, F_SETFL, fcntl(sock_, F_GETFL, 0) & ~O_NONBLOCK);
	if (listen_fd_ >= 0) { close(listen_fd_); listen_fd_ = -1; }
	if (connecting_fd_ >= 0) { close(connecting_fd_); connecting_fd_ = -1; }
	{
		struct sockaddr_in la, pa;
		socklen_t ll = sizeof(la), pl = sizeof(pa);
		int nd = 0, tos = 0; socklen_t l = sizeof(nd), l2 = sizeof(tos);
		char lb[INET_ADDRSTRLEN] = "?", pb[INET_ADDRSTRLEN] = "?";
		getsockopt(sock_, IPPROTO_TCP, TCP_NODELAY, &nd, &l);
		getsockopt(sock_, IPPROTO_IP, IP_TOS, &tos, &l2);
		if (getsockname(sock_, (struct sockaddr *)&la, &ll) == 0)
			inet_ntop(AF_INET, &la.sin_addr, lb, sizeof(lb));
		id_peer_addr_ = 0;
		if (getpeername(sock_, (struct sockaddr *)&pa, &pl) == 0) {
			inet_ntop(AF_INET, &pa.sin_addr, pb, sizeof(pb));
			id_peer_addr_ = pa.sin_addr.s_addr;
		}
		pt_glog(RETRO_LOG_INFO, "PixelTether link: authenticated (pt%d), local=%s peer=%s nodelay=%d tos=0x%02x qos=%d\n",
		             PT_PROTO_VERSION, lb, pb, nd ? 1 : 0, tos & 0xFF, qos_ ? 1 : 0);
	}
	pthread_mutex_lock(&lock_);
	last_exit_ms_ = pt_now_ms();
	state_ = ST_LINKED;
	pthread_mutex_unlock(&lock_);
	event_ = EV_CONNECTED;
	outstanding_ = 0;
	linked_at_ms_ = last_stats_ms_ = pt_now_ms();
	transfers_ = unanswered_ = 0;
	irReset();
	sq_n_ = 0;
	pt_glog(RETRO_LOG_INFO, "PixelTether link: connected\n");
	pt_link_note("core: %s", pt_gb_core_id);
	pt_link_note("identity, this console: core=gambatte-pt%s rom=%s size=%zu sha256=%s",
	             PT_GB_APP_VERSION, g_id_rom.c_str(), g_id_size, g_id_sha.c_str());
	pt_link_note("options, this console: %s", opts_.empty() ? "?" : opts_.c_str());
	/* identity exchange on its own thread (never blocks retro_run) */
	idJoin();
	char szb[24];
	snprintf(szb, sizeof(szb), "%llu", (unsigned long long)g_id_size);
	id_own_ = std::string("core=gambatte-pt") + PT_GB_APP_VERSION + "\nversion=" + g_id_version +
	          "\nrom=" + g_id_rom + "\nsize=" + szb +
	          "\nsha256=" + g_id_sha + (ir_on_ ? "\nir=1" : "") + "\nopts=" + pt_clean(opts_, 300) + "\n";
	if (id_own_.size() > PT_ID_MAX_TEXT)
		id_own_.resize(PT_ID_MAX_TEXT);
	memcpy(id_key_, key_, sizeof(id_key_));
	id_quit_ = false;
	id_state_ = 0;
	id_peer_.clear();
	if (id_peer_addr_ && pthread_create(&id_thread_, NULL, &PtLink::idMain, this) == 0)
		id_running_ = true;
	else {
		pt_wipe(id_key_, sizeof(id_key_));
		pt_link_note("identity exchange not started");
	}
}

void PtLink::pollPending()
{
	unsigned long long now = pt_now_ms();
	if (now >= window_end_) {
		pt_glog(RETRO_LOG_INFO, "PixelTether link: no peer within window\n");
		/* after a rejected peer the auth notice was already shown */
		dropLink(auth_failed_shown_ ? EV_NONE : EV_FAILED);
		return;
	}
	if (is_server_) {
		struct sockaddr_in ca;
		socklen_t cl = sizeof(ca);
		int fd = accept(listen_fd_, (struct sockaddr *)&ca, &cl);
		if (fd < 0)
			return; /* EAGAIN: nobody yet */
		if (!peer_ip_.empty()) {
			struct in_addr want;
			inet_pton(AF_INET, peer_ip_.c_str(), &want);
			if (ca.sin_addr.s_addr != want.s_addr) {
				pt_glog(RETRO_LOG_WARN, "PixelTether link: rejected connection from unexpected address\n");
				close(fd);
				return;
			}
		}
		beginHandshake(fd);
		return;
	}
	/* client */
	if (connecting_fd_ >= 0) {
		struct pollfd p;
		p.fd = connecting_fd_; p.events = POLLOUT; p.revents = 0;
		int r = ::poll(&p, 1, 0);
		if (r > 0) {
			int err = 0; socklen_t el = sizeof(err);
			getsockopt(connecting_fd_, SOL_SOCKET, SO_ERROR, &err, &el);
			if (err == 0 && !(p.revents & (POLLERR | POLLHUP))) {
				int fd = connecting_fd_;
				connecting_fd_ = -1;
				if (!beginHandshake(fd))
					next_attempt_ = now + 250;
				return;
			}
			if (err != last_connect_err_) {
				last_connect_err_ = err;
				pt_glog(RETRO_LOG_INFO, "PixelTether link: connect to %s:%d failed: %s (retrying)\n",
				        peer_ip_.c_str(), PT_LINK_PORT, strerror(err ? err : ECONNREFUSED));
			}
			close(connecting_fd_); connecting_fd_ = -1;
			next_attempt_ = now + 250;
		} else if (now - attempt_start_ > 1500) {
			if (last_connect_err_ != ETIMEDOUT) {
				last_connect_err_ = ETIMEDOUT;
				pt_glog(RETRO_LOG_INFO, "PixelTether link: connect to %s:%d timed out (retrying)\n",
				        peer_ip_.c_str(), PT_LINK_PORT);
			}
			close(connecting_fd_); connecting_fd_ = -1;
			next_attempt_ = now + 250;
		}
		return;
	}
	if (now < next_attempt_)
		return;
	int fd = socket(AF_INET, SOCK_STREAM, 0);
	if (fd < 0) { next_attempt_ = now + 250; return; }
	fcntl(fd, F_SETFL, fcntl(fd, F_GETFL, 0) | O_NONBLOCK);
	if (qos_) {
		int tos = PT_IP_TOS_EF;
		setsockopt(fd, IPPROTO_IP, IP_TOS, &tos, sizeof(tos));
	}
	if (!bindLocal(fd, 0)) {
		pt_glog(RETRO_LOG_WARN, "PixelTether link: bind to %s failed: %s\n", local_ip_.c_str(), strerror(errno));
		close(fd);
		next_attempt_ = now + 250;
		return;
	}
	struct sockaddr_in a;
	memset(&a, 0, sizeof(a));
	a.sin_family = AF_INET;
	a.sin_port = htons(PT_LINK_PORT);
	inet_pton(AF_INET, peer_ip_.c_str(), &a.sin_addr);
	int r = connect(fd, (struct sockaddr *)&a, sizeof(a));
	if (r == 0) {
		if (!beginHandshake(fd))
			next_attempt_ = now + 250;
	} else if (errno == EINPROGRESS) {
		connecting_fd_ = fd;
		attempt_start_ = now;
	} else {
		close(fd);
		next_attempt_ = now + 250;
	}
}

bool PtLink::peerClosed()
{
	unsigned char b;
	ssize_t r = recv(sock_, &b, 1, MSG_PEEK | MSG_DONTWAIT);
	if (r == 0)
		return true;
	if (r < 0 && errno != EAGAIN && errno != EWOULDBLOCK && errno != EINTR)
		return true;
	return false;
}

/* ---- phone-room serial relay (PTH2, peer_kind == "android_host") ---- */

void PtLink::roomCheckAux()
{
	if (!room_cl_)
		return;
	char ntxt[128];
	unsigned nc = pth_client_notice(room_cl_, ntxt, sizeof(ntxt));
	if (nc == PTH_N_ROM_DIFFERS)
		pt_link_note("phone room notice: %s", ntxt);
	else if (nc == PTH_N_PLAYER_LEFT)
		pt_link_note("phone room notice: player left (%s)", ntxt);
	else if (nc != 0)
		pt_link_note("phone room notice (%u): %s", nc, ntxt);

	const char *ptxt = NULL;
	size_t plen = 0;
	if (state_ == ST_LINKED && !room_ptid_done_ && pth_client_ser_ptid(room_cl_, &ptxt, &plen)) {
		room_ptid_done_ = true;
		pthread_mutex_lock(&lock_);
		id_peer_.assign(ptxt, plen);
		id_state_ = 1;
		pthread_mutex_unlock(&lock_);
		idReport();
	}
}

void PtLink::pollRoomPending()
{
	unsigned long long now = pt_now_ms();
	if (now >= window_end_) {
		pt_glog(RETRO_LOG_INFO, "PixelTether link: phone room not reachable within window\n");
		dropLink(EV_FAILED);
		return;
	}
	if (now < next_attempt_)
		return;
	char cname[32];
	cname[0] = 0;
	if (!room_name_.empty()) {
		snprintf(cname, sizeof(cname), "%s", room_name_.c_str());
	} else {
		char hn[64];
		hn[0] = 0;
		if (gethostname(hn, sizeof(hn) - 1) == 0 && hn[0] &&
		    strcmp(hn, "localhost") != 0 && strcmp(hn, "(none)") != 0) {
			hn[sizeof(hn) - 1] = 0;
			snprintf(cname, sizeof(cname), "%.31s", hn);
		} else {
			snprintf(cname, sizeof(cname), "console");
		}
	}
	for (char *p = cname; *p; p++) {
		unsigned char ch = (unsigned char)*p;
		if (ch < 0x20 || ch >= 0x7F)
			*p = ' ';
	}
	if (!cname[0])
		snprintf(cname, sizeof(cname), "console");

	struct pth_client_cfg cfg;
	memset(&cfg, 0, sizeof(cfg));
	cfg.host = peer_ip_.c_str();
	cfg.port = room_port_;
	memcpy(cfg.sid, sid_, 8);
	memcpy(cfg.key, key_, 32);
	cfg.name = cname;
	cfg.build_id = PT_GB_CORE_ID;
	cfg.serial = 1;
	cfg.sys_id = "gb";
	cfg.core_ident = PT_GB_CORE_ID;
	memcpy(cfg.rom_sha, g_id_sha_raw, 32);
	room_cl_ = pth_client_new(&cfg);
	pt_wipe(cfg.key, sizeof(cfg.key));
	if (!room_cl_) {
		next_attempt_ = now + 250;
		return;
	}
	int fd = pth_client_fd(room_cl_);
	pthread_mutex_lock(&lock_);
	room_fd_ = fd;
	pthread_mutex_unlock(&lock_);
	if (pth_client_phase(room_cl_) == PTH_C_FAILED) {
		const char *err = pth_client_error(room_cl_);
		std::string es(err ? err : "");
		if (es != room_err_logged_) {
			room_err_logged_ = es;
			pt_glog(RETRO_LOG_INFO, "PixelTether link: phone room %s:%d: %s (retrying)\n",
			        peer_ip_.c_str(), room_port_, es.c_str());
		}
		closeRoom();
		next_attempt_ = now + 250;
		return;
	}
	hs_deadline_ = now + 5000;
	state_ = ST_HANDSHAKE;
}

void PtLink::pollRoomHandshake()
{
	int ph = roomPoll(0);
	if (ph == PTH_C_PLAYING) {
		/* Transition to ST_LINKED before roomCheckAux() so any PTH_SER_PTID that arrived
		 * right behind PTH_START is processed with state_ == ST_LINKED (IR & other-game notice). */
		becomeLinkedRoom();
		return;
	}
	roomCheckAux();
	if (ph == PTH_C_READY) {
		/* Seated in phone room lobby: wait until the 2nd player joins and the room starts (or R2 cancels). */
		return;
	}
	if (ph == PTH_C_CONNECTING) {
		if (pt_now_ms() >= hs_deadline_) {
			pt_glog(RETRO_LOG_INFO, "PixelTether link: phone room handshake timed out (retrying)\n");
			closeRoom();
			state_ = ST_PENDING;
			next_attempt_ = pt_now_ms() + 250;
		}
		return;
	}
	if (ph == PTH_C_ENDED) {
		pt_glog(RETRO_LOG_INFO, "PixelTether link: phone room ended before starting\n");
		dropLink(EV_DROPPED, "phone room ended before starting");
		return;
	}
	/* PTH_C_FAILED */
	unsigned rcode = room_cl_ ? pth_client_refuse_code(room_cl_) : 0;
	const char *err = room_cl_ ? pth_client_error(room_cl_) : NULL;
	std::string es(err ? err : "");
	if (rcode != 0) {
		Event ev = rcode == PTH_R_FULL ? EV_ROOM_FULL :
		           rcode == PTH_R_SYSTEM ? EV_WRONG_SYSTEM :
		           rcode == PTH_R_VERSION ? EV_VERSION : EV_ROOM_REFUSED;
		pt_glog(RETRO_LOG_WARN, "PixelTether link: phone room refused (code=%u): %s\n", rcode, es.c_str());
		dropLink(ev, es.empty() ? "phone room refused" : es.c_str());
		return;
	}
	if (es.find("does not know this pairing") != std::string::npos) {
		pt_glog(RETRO_LOG_WARN, "PixelTether link: %s\n", es.c_str());
		dropLink(EV_AUTH_FAILED, es.c_str());
		return;
	}
	if (es != room_err_logged_) {
		room_err_logged_ = es;
		pt_glog(RETRO_LOG_INFO, "PixelTether link: phone room %s:%d: %s (retrying)\n",
		        peer_ip_.c_str(), room_port_, es.c_str());
	}
	closeRoom();
	state_ = ST_PENDING;
	next_attempt_ = pt_now_ms() + 250;
}

void PtLink::becomeLinkedRoom()
{
	unsigned players = 0, slot = 0, delay = 0, hash_every = 0;
	if (!room_cl_ || pth_client_start_info(room_cl_, &players, &slot, &delay, &hash_every) != 0) {
		dropLink(EV_DROPPED, "phone room start info unavailable");
		return;
	}
	/* Slot 0 initiates GBC IR timeline meets ('H'); slot 1 responds ('G'). */
	role_ = (slot == 0) ? 'H' : 'G';
	int fd = pth_client_fd(room_cl_);
	pthread_mutex_lock(&lock_);
	room_fd_ = fd;
	last_exit_ms_ = pt_now_ms();
	state_ = ST_LINKED;
	pthread_mutex_unlock(&lock_);
	event_ = EV_CONNECTED;
	outstanding_ = 0;
	tx_seq_ = rx_seq_ = 0;
	linked_at_ms_ = last_stats_ms_ = pt_now_ms();
	transfers_ = unanswered_ = 0;
	irReset();
	sq_n_ = 0;
	pt_glog(RETRO_LOG_INFO, "PixelTether link: connected via phone room (PTH2 serial relay), host=%s:%d slot=%u players=%u\n",
	        peer_ip_.c_str(), room_port_, slot, players);
	pt_glog(RETRO_LOG_INFO, "PixelTether link: connected\n");
	pt_link_note("core: %s", pt_gb_core_id);
	pt_link_note("identity, this console: core=gambatte-pt%s rom=%s size=%zu sha256=%s",
	             PT_GB_APP_VERSION, g_id_rom.c_str(), g_id_size, g_id_sha.c_str());
	pt_link_note("options, this console: %s", opts_.empty() ? "?" : opts_.c_str());

	/* Exchange PTID identity text through the relay (notice + GBC IR negotiation only; never refuses different ROMs). */
	char szb[24];
	snprintf(szb, sizeof(szb), "%llu", (unsigned long long)g_id_size);
	id_own_ = std::string("core=gambatte-pt") + PT_GB_APP_VERSION + "\nversion=" + g_id_version +
	          "\nrom=" + g_id_rom + "\nsize=" + szb +
	          "\nsha256=" + g_id_sha + (ir_on_ ? "\nir=1" : "") + "\nopts=" + pt_clean(opts_, 300) + "\n";
	if (id_own_.size() > PT_ID_MAX_TEXT)
		id_own_.resize(PT_ID_MAX_TEXT);
	id_state_ = 0;
	id_peer_.clear();
	room_ptid_done_ = false;
	pth_client_ser_send(room_cl_, PTH_SER_PTID, id_own_.data(), id_own_.size());
	roomCheckAux();
}

PtLink::Event PtLink::poll()
{
	if (room_mode_) {
		if (state_ == ST_PENDING)
			pollRoomPending();
		if (state_ == ST_HANDSHAKE)
			pollRoomHandshake();
		else if (state_ == ST_LINKED && in_run_) {
			int ph = roomPoll(0);
			roomCheckAux();
			if (state_ == ST_LINKED && !cable_) {   /* infrared only: nobody else reads the relay */
				unsigned char pl[2];
				while (state_ == ST_LINKED && extractWire(pl)) {}
			}
			if (state_ == ST_LINKED && ph != PTH_C_PLAYING) {
				const char *why = ph == PTH_C_ENDED ? "the other console closed the link"
				                                    : "phone room connection closed";
				dropLink(EV_DROPPED, why);
			}
		}
	} else {
		if (state_ == ST_PENDING)
			pollPending();
		if (state_ == ST_HANDSHAKE)
			pollHandshake();
		else if (state_ == ST_LINKED && peerClosed())
			dropLink(EV_DROPPED, "the other console closed the link");
		if (state_ == ST_LINKED && !cable_) {   /* infrared only: nobody else reads the socket */
			unsigned char pl[2];
			while (fillRx() > 0) {}
			while (state_ == ST_LINKED && extractWire(pl)) {}
		}
		if (id_running_ && id_state_ != 0) {
			pthread_join(id_thread_, NULL);
			id_running_ = false;
			idReport();
		}
	}
	if (state_ == ST_LINKED) {
		unsigned long long now = pt_now_ms();
		if (now - last_stats_ms_ >= stats_ms_) {
			last_stats_ms_ = now;
			logStats();
		}
	}
	Event e = event_;
	event_ = EV_NONE;
	return e;
}

/* ---- framed receive/send ---- */

int PtLink::fillRx()
{
	if (sock_ < 0)
		return -1;
	if (rxlen_ >= PT_RX_CAP)
		return 0;
	ssize_t n = recv(sock_, rx_ + rxlen_, PT_RX_CAP - rxlen_, MSG_DONTWAIT);
	if (n > 0) {
		rxlen_ += (size_t)n;
		return (int)n;
	}
	if (n == 0)
		return -1;
	if (errno == EAGAIN || errno == EWOULDBLOCK || errno == EINTR)
		return 0;
	return -1;
}

void PtLink::rxConsume(size_t n)
{
	if (n >= rxlen_) {
		rxlen_ = 0;
		return;
	}
	memmove(rx_, rx_ + n, rxlen_ - n);
	rxlen_ -= n;
}

/* Finds the next valid frame in the receive buffer.  Frames with a wrong
 * session id, length, tag or sequence are dropped and counted, their payload is
 * never looked at.  Bytes that do not even start with our session id are
 * skipped one at a time (resynchronisation after oversized/garbage input). */
bool PtLink::extractFrame(unsigned char *payload)
{
	if (sq_n_ > 0) {   /* cable frames read while an infrared wait was running */
		payload[0] = sq_[0][0];
		payload[1] = sq_[0][1];
		memmove(sq_[0], sq_[1], (size_t)(sq_n_ - 1) * 2);
		sq_n_--;
		sq_popped_++;
		return true;
	}
	return extractWire(payload);
}

/* Valid cable frames are returned; infrared frames (flag 0x40..0x7F, sent only to a
 * console that announced ir=1) are handed to irFeed and never returned. */
bool PtLink::extractWire(unsigned char *payload)
{
	if (room_mode_) {
		if (!room_cl_)
			return false;
		uint8_t kind = 0, pl[2];
		while (pth_client_ser_recv(room_cl_, &kind, pl)) {
			rx_seq_++;
			if (kind == PTH_SER_IR || (pl[1] & 0xC0) == 0x40) {
				irFeed(pl[0], pl[1]);
				continue;
			}
			if (!cable_) {
				if (pl[1] != 128)
					sendFrame(0xFF, 128);
				continue;
			}
			payload[0] = pl[0];
			payload[1] = pl[1];
			return true;
		}
		return false;
	}
	const uint8_t peer_dir = role_ == 'H' ? 'G' : 'H';
	while (rxlen_ >= PT_FRAME_LEN) {
		uint8_t pl[2];
		int r = pt_frame_check(key_, peer_dir, sid_, rx_seq_, rx_, pl);
		if (r == PT_FRAME_OK) {
			rxConsume(PT_FRAME_LEN);
			rx_seq_++;
			bad_run_ = 0;
			garbage_run_ = 0;
			in_garbage_ = false;
			if ((pl[1] & 0xC0) == 0x40) {
				irFeed(pl[0], pl[1]);
				continue;
			}
			if (!cable_) {
				if (pl[1] != 128)
					sendFrame(0xFF, 128);
				continue;
			}
			payload[0] = pl[0];
			payload[1] = pl[1];
			return true;
		}
		if (r == PT_FRAME_BAD_SID) {
			if (!in_garbage_) {
				in_garbage_ = true;
				bad_frames_++;
				if (bad_frames_ <= 32)
					pt_glog(RETRO_LOG_WARN, "PixelTether link: dropped bad frame (reason=sid) total=%u\n", bad_frames_);
			}
			bad_bytes_++;
			garbage_run_++;
			rxConsume(1);
			if (garbage_run_ > PT_MAX_GARBAGE) {
				pt_glog(RETRO_LOG_WARN, "PixelTether link: too much garbage; closing link\n");
				dropLink(EV_DROPPED, "error: too much invalid data on the link");
				return false;
			}
		} else {
			in_garbage_ = false;
			bad_frames_++;
			bad_bytes_ += PT_FRAME_LEN;
			if (bad_frames_ <= 32)
				pt_glog(RETRO_LOG_WARN, "PixelTether link: dropped bad frame (reason=%s) total=%u\n",
				             r == PT_FRAME_BAD_LEN ? "len" : r == PT_FRAME_BAD_TAG ? "tag" : "seq", bad_frames_);
			rxConsume(PT_FRAME_LEN);
			if (++bad_run_ > PT_MAX_BAD_FRAMES) {
				pt_glog(RETRO_LOG_WARN, "PixelTether link: too many bad frames; closing link\n");
				dropLink(EV_DROPPED, "error: too many bad frames");
				return false;
			}
		}
	}
	return false;
}

/* Waits at most timeout_ms (0 = no wait) for one valid frame.  false with
 * timedOut == false means the peer closed or the link was dropped. */
bool PtLink::readPayload(unsigned char *payload, int timeout_ms, bool &timedOut)
{
	if (room_mode_) {
		unsigned long long end = pt_now_ms() + (unsigned long long)timeout_ms;
		timedOut = false;
		for (;;) {
			if (extractFrame(payload))
				return true;
			if (!room_cl_ || state_ != ST_LINKED)
				return false;
			int ph = roomPoll(0);
			roomCheckAux();
			if (extractFrame(payload))
				return true;
			if (ph != PTH_C_PLAYING)
				return false;
			long long left = (long long)end - (long long)pt_now_ms();
			if (left <= 0) {
				timedOut = true;
				return false;
			}
			ph = roomPoll((int)left);
			roomCheckAux();
			if (extractFrame(payload))
				return true;
			if (ph != PTH_C_PLAYING)
				return false;
		}
	}
	unsigned long long end = pt_now_ms() + (unsigned long long)timeout_ms;
	timedOut = false;
	for (;;) {
		while (fillRx() > 0) {}
		if (extractFrame(payload))
			return true;
		if (state_ != ST_LINKED)
			return false;
		struct pollfd p;
		p.fd = sock_; p.events = POLLIN; p.revents = 0;
		long long left = (long long)end - (long long)pt_now_ms();
		if (left < 0) left = 0;
		int r = ::poll(&p, 1, (int)left);
		if (r < 0) {
			if (errno == EINTR) continue;
			return false;
		}
		if (r == 0) { timedOut = true; return false; }
		if (!(p.revents & POLLIN))
			return false; /* POLLHUP / POLLERR */
		int n = fillRx();
		if (n < 0)
			return extractFrame(payload) ? true : false; /* last bytes before EOF */
	}
}

bool PtLink::sendFrame(unsigned char data, unsigned char flag)
{
	if (room_mode_) {
		if (!room_cl_ || state_ != ST_LINKED)
			return false;
		uint8_t pl[2];
		pl[0] = data; pl[1] = flag;
		uint8_t kind = ((flag & 0xC0) == 0x40) ? PTH_SER_IR : PTH_SER_CABLE;
		if (pth_client_ser_send(room_cl_, kind, pl, 2) != 0)
			return false;
		tx_seq_++;
		return true;
	}
	uint8_t pl[2], buf[PT_FRAME_LEN];
	pl[0] = data; pl[1] = flag;
	pt_frame_encode(key_, role_, sid_, tx_seq_, pl, buf);
	if (::send(sock_, buf, sizeof(buf), MSG_NOSIGNAL) != (ssize_t)sizeof(buf))
		return false;
	tx_seq_++;
	return true;
}

unsigned char PtLink::send(unsigned char data, bool fastCgb)
{
	if (state_ != ST_LINKED)
		return 0xFF;
	transfers_++;
	if (!sendFrame(data, fastCgb ? 1 : 0)) {
		dropLink(EV_DROPPED, "error: send failed (connection lost)");
		return 0xFF;
	}
	for (;;) {
		unsigned char pl[2];
		bool timedOut = false;
		if (!readPayload(pl, PT_REPLY_TIMEOUT_MS, timedOut)) {
			if (state_ != ST_LINKED)
				return 0xFF;
			if (timedOut) {
				/* Peer not answering (slave not armed yet): complete like an
				 * unanswered transfer. Its eventual reply is discarded. */
				unanswered_++;
				if (++outstanding_ > 8) {
					dropLink(EV_DROPPED, "timeout: the other console stopped answering (more than 8 transfers unanswered)");
				}
				return 0xFF;
			}
			dropLink(EV_DROPPED, "the other console closed the link (during a transfer)"); /* EOF / error mid-transfer: cable pulled */
			return 0xFF;
		}
		if (outstanding_ > 0) { outstanding_--; continue; } /* stale reply */
		return pl[0];
	}
}

bool PtLink::check(unsigned char out, unsigned char &in, bool &fastCgb)
{
	if (state_ != ST_LINKED)
		return false;
	unsigned char pl[2];
	bool timedOut = false;
	if (!readPayload(pl, 0, timedOut)) {
		if (!timedOut && state_ == ST_LINKED)
			dropLink(EV_DROPPED, "the other console closed the link");
		return false;
	}
	in = pl[0];
	fastCgb = pl[1] != 0;
	if (!sendFrame(out, 128)) {
		dropLink(EV_DROPPED, "error: send failed (connection lost)");
		return false;
	}
	return true;
}

/* ---- v1.1.0 infrared (GBC RP port, FF56) over the link socket ----
 *
 * Idea credited to Squirbie/handheld-link-cores (gb-gambatte-link patches
 * 0002-0005, GPL-2.0): state reports with game-time stamps, a one-time meet that
 * ties the two timelines, a fixed visibility lag and pausing the reader until
 * the other console's reports reach the time it needs.  This is an independent
 * implementation over PixelTether's authenticated pt7 frames.
 *
 * Wire (flags 0x40..0x5F; cable frames use 0, 1 and 128 only, and infrared frames
 * go only to a console that announced ir=1, so a 1.0.x core never sees one):
 *  - report, 2 frames: {d0, 0x40|bits} {d2, 0x48|d1}; bits 1 = LED on, 2 = listening
 *    (RP bits 6-7 set), 4 = want ("I wait for you: report again once your time
 *    reaches mine mapped back, minus the lag"); d = 19-bit time delta to the
 *    previous report (d0 = bits 0-7, d1 = bits 8-10, d2 = bits 11-18);
 *  - long form, 6 frames: {bits, 0x50|type} then flags 0x58..0x5C with the 40-bit
 *    time, low byte first.  Types: 1 report (the first one, or a delta that does not
 *    fit), 3 meet (host: my time is t, I wait), 4 meet ack (guest: my time was t),
 *    5 untie.
 *
 * Time: 2^22 Hz units of game time (the CPU cycle counter, halved in CGB double
 * speed).  A read at time t sees the other LED at peer time t + off - PT_IR_LAG.
 * Deadlock free: a console that waits first sends its own progress, and answers
 * every want with the time it is stopped at. */

void PtLink::irReset()
{
	ir_peer_ = false;
	ir_t_ = 0; ir_cc_ = 0; ir_have_cc_ = false;
	ir_tied_ = false; ir_off_ = 0; ir_epoch_ = 0;
	ir_meet_wait_ = false; ir_meet_t_ = 0; ir_meet_next_ms_ = 0;
	ir_peer_listen_ = false; ir_peer_led_ = false; ir_peer_t_ = 0;
	ir_hist_t_.clear(); ir_hist_led_.clear();
	ir_want_set_ = false; ir_want_ = 0;
	ir_sent_t_ = 0; ir_pump_t_ = 0;
	ir_asm_type_ = 0; ir_asm_bits_ = 0; ir_asm_n_ = 0; ir_asm_t_ = 0;
	ir_s_bits_ = 0; ir_s_lo_ = 0; ir_s_on_ = false; ir_rep_tx_ = 0; ir_rep_rx_ = 0;
	ir_tx_ = ir_rx_ = ir_meets_ = ir_stalls_ = ir_timeouts_ = ir_lit_ = ir_bad_ = 0;
	ir_stall_ms_ = 0;
}

void PtLink::irLogTotals()
{
	if (!ir_peer_)
		return;
	pt_link_note("infrared totals: messages tx=%u rx=%u, meets=%u, waits=%u (%llu ms), timeouts=%u, lit reads=%u, bad=%u",
	             ir_tx_, ir_rx_, ir_meets_, ir_stalls_, ir_stall_ms_, ir_timeouts_, ir_lit_, ir_bad_);
}

void PtLink::irTime(unsigned long cc, bool ds)
{
	if (ir_have_cc_)
		ir_t_ += (unsigned long)(cc - ir_cc_) >> (ds ? 1 : 0);
	ir_cc_ = cc;
	ir_have_cc_ = true;
}

void PtLink::irSendMsg(unsigned type, unsigned bits, unsigned long long t)
{
	if (state_ != ST_LINKED)
		return;
	if (room_mode_) {
		uint8_t raw[12];
		raw[0] = (uint8_t)bits; raw[1] = (uint8_t)(0x50 | type);
		for (unsigned i = 0; i < 5; i++) {
			raw[2 + 2 * i] = (uint8_t)(t >> (8 * i));
			raw[3 + 2 * i] = (uint8_t)(0x58 + i);
		}
		if (!room_cl_ || pth_client_ser_send(room_cl_, PTH_SER_IR, raw, sizeof(raw)) != 0) {
			dropLink(EV_DROPPED, "error: send failed (connection lost, infrared)");
			return;
		}
		tx_seq_ += 6;
		ir_tx_++;
		return;
	}
	uint8_t buf[6 * PT_FRAME_LEN], pl[2];
	pl[0] = (uint8_t)bits; pl[1] = (uint8_t)(0x50 | type);
	pt_frame_encode(key_, role_, sid_, tx_seq_, pl, buf);
	for (unsigned i = 0; i < 5; i++) {
		pl[0] = (uint8_t)(t >> (8 * i)); pl[1] = (uint8_t)(0x58 + i);
		pt_frame_encode(key_, role_, sid_, tx_seq_ + 1 + i, pl, buf + (1 + i) * PT_FRAME_LEN);
	}
	if (::send(sock_, buf, sizeof(buf), MSG_NOSIGNAL) != (ssize_t)sizeof(buf)) {
		dropLink(EV_DROPPED, "error: send failed (connection lost, infrared)");
		return;
	}
	tx_seq_ += 6;
	ir_tx_++;
}

void PtLink::irReport(bool want)
{
	unsigned bits = (ir_rp_ & 1) | ((ir_rp_ & 0xC0) == 0xC0 ? 2 : 0) | (want ? 4 : 0);
	unsigned long long d = ir_t_ - ir_sent_t_;
	if (ir_rep_tx_ == 0 || d >= (1ull << 19)) {
		irSendMsg(1, bits, ir_t_);
	} else if (state_ == ST_LINKED) {
		if (room_mode_) {
			uint8_t raw[4];
			raw[0] = (uint8_t)d; raw[1] = (uint8_t)(0x40 | bits);
			raw[2] = (uint8_t)(d >> 11); raw[3] = (uint8_t)(0x48 | ((d >> 8) & 7));
			if (!room_cl_ || pth_client_ser_send(room_cl_, PTH_SER_IR, raw, sizeof(raw)) != 0) {
				dropLink(EV_DROPPED, "error: send failed (connection lost, infrared)");
				return;
			}
			tx_seq_ += 2;
			ir_tx_++;
		} else {
			uint8_t buf[2 * PT_FRAME_LEN], pl[2];
			pl[0] = (uint8_t)d; pl[1] = (uint8_t)(0x40 | bits);
			pt_frame_encode(key_, role_, sid_, tx_seq_, pl, buf);
			pl[0] = (uint8_t)(d >> 11); pl[1] = (uint8_t)(0x48 | ((d >> 8) & 7));
			pt_frame_encode(key_, role_, sid_, tx_seq_ + 1, pl, buf + PT_FRAME_LEN);
			if (::send(sock_, buf, sizeof(buf), MSG_NOSIGNAL) != (ssize_t)sizeof(buf)) {
				dropLink(EV_DROPPED, "error: send failed (connection lost, infrared)");
				return;
			}
			tx_seq_ += 2;
			ir_tx_++;
		}
	}
	ir_rep_tx_++;
	ir_sent_t_ = ir_t_;
}

void PtLink::irFeed(unsigned char data, unsigned char flag)
{
	if (flag >= 0x40 && flag <= 0x47) {
		ir_s_bits_ = flag & 7; ir_s_lo_ = data; ir_s_on_ = true;
		return;
	}
	if (flag >= 0x48 && flag <= 0x4F) {
		if (!ir_s_on_ || ir_rep_rx_ == 0) {
			ir_s_on_ = false;
			ir_bad_++;
			return;
		}
		ir_s_on_ = false;
		ir_rx_++;
		irReportIn(ir_s_bits_, ir_peer_t_ + (ir_s_lo_ | (unsigned)(flag & 7) << 8 | (unsigned)data << 11));
		return;
	}
	if (flag >= 0x51 && flag <= 0x55) {
		ir_asm_type_ = flag & 0x0F; ir_asm_bits_ = data; ir_asm_n_ = 0; ir_asm_t_ = 0;
		return;
	}
	if (flag >= 0x58 && flag <= 0x5C && ir_asm_type_ && (unsigned)(flag - 0x58) == ir_asm_n_) {
		ir_asm_t_ |= (unsigned long long)data << (8 * ir_asm_n_);
		if (++ir_asm_n_ == 5) {
			unsigned type = ir_asm_type_;
			ir_asm_type_ = 0;
			ir_rx_++;
			irMessage(type, ir_asm_bits_, ir_asm_t_);
		}
		return;
	}
	ir_asm_type_ = 0;
	ir_bad_++;
}

void PtLink::irMessage(unsigned type, unsigned bits, unsigned long long t)
{
	if (!ir_on_)
		return;
	switch (type) {
	case 1:
		irReportIn(bits, t);
		break;
	case 3:   /* guest: the host waits for our answer */
		if (role_ != 'G')
			break;
		ir_off_ = (long long)(t - ir_t_);
		ir_tied_ = true;
		ir_epoch_++;
		ir_meets_++;
		ir_want_set_ = false;
		irReport();
		irSendMsg(4, 0, ir_t_);
		pt_link_note("infrared: timelines tied (meet %u)", ir_meets_);
		break;
	case 4:
		if (role_ != 'H' || !ir_meet_wait_)
			break;
		ir_off_ = (long long)(t - ir_meet_t_);
		ir_meet_wait_ = false;
		ir_tied_ = true;
		ir_epoch_++;
		ir_meets_++;
		pt_link_note("infrared: timelines tied (meet %u)", ir_meets_);
		break;
	case 5:
		if (ir_tied_)
			pt_link_note("infrared: untied by the other console");
		ir_tied_ = false;
		ir_epoch_++;
		ir_want_set_ = false;
		break;
	default:
		ir_bad_++;
	}
}

/* A report of the other console: its port state from time t on (its clock). */
void PtLink::irReportIn(unsigned bits, unsigned long long t)
{
	if (!ir_on_)
		return;
	ir_rep_rx_++;
	bool led = bits & 1;
	if (led != ir_peer_led_) {
		if (ir_hist_t_.size() >= PT_IR_HIST) {
			ir_hist_t_.erase(ir_hist_t_.begin(), ir_hist_t_.begin() + PT_IR_HIST / 2);
			ir_hist_led_.erase(ir_hist_led_.begin(), ir_hist_led_.begin() + PT_IR_HIST / 2);
		}
		ir_hist_t_.push_back(t);
		ir_hist_led_.push_back(led ? 1 : 0);
		ir_peer_led_ = led;
	}
	ir_peer_listen_ = (bits & 2) != 0;
	if (t > ir_peer_t_)
		ir_peer_t_ = t;
	if ((bits & 4) && ir_tied_) {   /* it waits until our time reaches t - off - lag */
		long long w = (long long)t - ir_off_ - PT_IR_LAG;
		ir_want_ = w > 0 ? (unsigned long long)w : 0;
		ir_want_set_ = true;
		if (ir_t_ >= ir_want_) {
			ir_want_set_ = false;
			irReport();
		}
	}
}

/* Reads what the socket holds (waits up to timeout_ms for the first byte).
 * Infrared frames are handled; cable frames are kept for check()/send(). */
void PtLink::irPump(int timeout_ms)
{
	if (state_ != ST_LINKED)
		return;
	if (room_mode_) {
		if (!room_cl_) {
			dropLink(EV_DROPPED, "the other console closed the link (infrared)");
			return;
		}
		unsigned rx_before = rx_seq_;
		unsigned char pl[2];
		while (sq_n_ < PT_SQ_CAP && state_ == ST_LINKED && extractWire(pl)) {
			sq_[sq_n_][0] = pl[0]; sq_[sq_n_][1] = pl[1]; sq_n_++;
		}
		if (state_ != ST_LINKED || sq_n_ >= PT_SQ_CAP)
			return;
		int wait = (rx_seq_ != rx_before) ? 0 : timeout_ms;
		int ph = roomPoll(wait);
		roomCheckAux();
		while (sq_n_ < PT_SQ_CAP && state_ == ST_LINKED && extractWire(pl)) {
			sq_[sq_n_][0] = pl[0]; sq_[sq_n_][1] = pl[1]; sq_n_++;
		}
		if (state_ == ST_LINKED && ph != PTH_C_PLAYING)
			dropLink(EV_DROPPED, "the other console closed the link (infrared)");
		return;
	}
	for (;;) {
		bool got = false;
		for (;;) {
			int n = fillRx();
			if (n < 0) {
				dropLink(EV_DROPPED, "the other console closed the link (infrared)");
				return;
			}
			if (sq_n_ >= PT_SQ_CAP)
				return;   /* cable data waits for the game; nothing is lost */
			unsigned char pl[2];
			while (sq_n_ < PT_SQ_CAP && extractWire(pl)) {
				sq_[sq_n_][0] = pl[0]; sq_[sq_n_][1] = pl[1]; sq_n_++;
			}
			if (state_ != ST_LINKED)
				return;
			if (n == 0)
				break;
			got = true;
		}
		if (got || timeout_ms <= 0)
			return;
		struct pollfd p;
		p.fd = sock_; p.events = POLLIN; p.revents = 0;
		int r = ::poll(&p, 1, timeout_ms);
		if (r <= 0)
			return;
		timeout_ms = 0;
	}
}

/* force: look at the socket now; otherwise at most every PT_IR_PUMP_CYCLES */
void PtLink::irService(bool force)
{
	if (force || ir_t_ - ir_pump_t_ >= PT_IR_PUMP_CYCLES) {
		ir_pump_t_ = ir_t_;
		irPump(0);
	}
	if (ir_want_set_ && ir_t_ >= ir_want_) {
		ir_want_set_ = false;
		irReport();
	}
}

void PtLink::irUntie(bool tell, const char *why)
{
	if (!ir_tied_ && !ir_meet_wait_)
		return;
	ir_tied_ = false;
	ir_meet_wait_ = false;
	ir_epoch_++;
	ir_want_set_ = false;
	if (tell)
		irSendMsg(5, 0, ir_t_);
	pt_link_note("infrared: untied (%s)", why);
}

/* host: both consoles listen and the timelines are not tied yet */
void PtLink::irMeet()
{
	unsigned long long now = pt_now_ms();
	if (role_ != 'H' || ir_tied_ || now < ir_meet_next_ms_)
		return;
	irReport();
	ir_meet_t_ = ir_t_;
	ir_meet_wait_ = true;
	irSendMsg(3, 0, ir_t_);
	unsigned long long end = now + PT_IR_MEET_MS;
	while (ir_meet_wait_ && state_ == ST_LINKED && pt_now_ms() < end)
		irPump(10);
	if (ir_meet_wait_) {
		ir_meet_wait_ = false;
		ir_meet_next_ms_ = pt_now_ms() + PT_IR_MEET_BACKOFF_MS;
		pt_link_note("infrared: the other console did not answer the meet; trying again later");
	}
}

bool PtLink::irLedAt(unsigned long long t) const
{
	size_t i = ir_hist_t_.size();
	while (i > 0) {
		i--;
		if (ir_hist_t_[i] <= t)
			return ir_hist_led_[i] != 0;
	}
	return ir_hist_led_.empty() ? false : ir_hist_led_[0] == 0;
}

void PtLink::irWrite(unsigned value, unsigned long cc, bool ds)
{
	unsigned prev = ir_rp_;
	ir_rp_ = value;   /* tracked also before infrared is active */
	if (!irActive())
		return;
	irTime(cc, ds);
	if ((prev ^ value) & 0xC1)
		irReport();
	irService(true);
	if (!ir_tied_ && (value & 0xC0) == 0xC0 && ir_peer_listen_)
		irMeet();
}

unsigned PtLink::irRead(unsigned value, unsigned long cc, bool ds)
{
	if (!irActive())
		return value;
	irTime(cc, ds);
	irService(false);
	if ((value & 0xC0) != 0xC0)
		return value;
	if (!ir_tied_ && ir_peer_listen_)
		irMeet();
	if (!ir_tied_ || state_ != ST_LINKED)
		return value;
	long long target = (long long)ir_t_ + ir_off_ - PT_IR_LAG;
	if (target < 0)
		return value;
	if (ir_peer_t_ < (unsigned long long)target) {
		unsigned epoch = ir_epoch_;
		unsigned long long start = pt_now_ms();
		ir_stalls_++;
		irReport(true);
		while (ir_peer_t_ < (unsigned long long)target) {
			if (state_ != ST_LINKED || !ir_tied_ || ir_epoch_ != epoch)
				return value;
			/* the other console waits for our cable answer: let the CPU answer it first
			 * (once per received request), then this read starts again */
			if (cable_ && sq_n_ > 0 && sq_[0][1] != 128 && ir_bounce_mark_ != sq_popped_) {
				ir_bounce_mark_ = sq_popped_;
				ir_stall_ms_ += pt_now_ms() - start;
				return 0x100;
			}
			if (pt_now_ms() - start > PT_IR_STALL_MS) {
				ir_timeouts_++;
				irUntie(true, "the other console did not keep up for 3 s");
				return value;
			}
			irPump(10);
		}
		ir_stall_ms_ += pt_now_ms() - start;
	}
	if (irLedAt((unsigned long long)target)) {
		ir_lit_++;
		return value & ~2u;
	}
	return value;
}

void PtLink::irTick(unsigned long cc, bool ds)
{
	if (!irActive())
		return;
	irTime(cc, ds);
	if (ir_tx_ == 0)
		irReport();   /* first report: our port state */
	irService(true);
	bool listen = (ir_rp_ & 0xC0) == 0xC0;
	if (ir_tied_ && !listen && !ir_peer_listen_)
		irUntie(true, "both consoles stopped listening");
	else if (!ir_tied_ && listen && ir_peer_listen_)
		irMeet();
	if (ir_tied_ && ir_t_ - ir_sent_t_ >= PT_IR_LAG / 2)
		irReport();
}

#endif /* PT_DIRECTLINK */
