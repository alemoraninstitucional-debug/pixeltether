/* PixelTether "Direct Link Auto" for Gambatte. See pt_directlink.h. GPLv2. */
#include "pt_directlink.h"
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

static bool pt_read_session(PtStatus &out)
{
	out.wipe();
	out = PtStatus();
	/* linkd's link.sock first, else status.json + session.json (trust rule,
	 * candidates and logging: pt_linkinfo.h) */
	pt_li_setup();
	static char buf[PT_LI_DOC];
	int why = pt_li_get(buf, sizeof(buf));
	std::string doc(buf), state, role, ip, sid, key, qos;
	pt_wipe(buf, sizeof(buf));
	if (why != PT_LI_LINKED || !pt_json_get(doc, "state", state) || state != "connected") {
		if (!doc.empty()) pt_wipe(&doc[0], doc.size());
		return false;
	}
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
{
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

void PtLink::stop()
{
	if (thread_running_) {
		quit_ = true;
		pthread_join(thread_, NULL);
		thread_running_ = false;
	}
	if (state_ == ST_LINKED)
		logStats("stopped");
	closeSock();
	if (listen_fd_ >= 0) { close(listen_fd_); listen_fd_ = -1; }
	if (connecting_fd_ >= 0) { close(connecting_fd_); connecting_fd_ = -1; }
	state_ = ST_IDLE;
	event_ = EV_NONE;
	outstanding_ = 0;
	stalled_ = false;
	wipeSecrets();
}

void PtLink::logStats(const char *why)
{
	pt_glog(RETRO_LOG_INFO, "PixelTether link: %s, bad_frames=%u bad_bytes=%u tx=%u rx=%u\n",
	             why, bad_frames_, bad_bytes_, (unsigned)tx_seq_, (unsigned)rx_seq_);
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

	is_server_ = st.host;
	role_ = st.host ? 'H' : 'G';
	qos_ = st.qos;
	peer_ip_ = st.peer_ip;
	local_ip_ = st.local_ip;
	memcpy(key_, st.session_key, sizeof(key_));
	memcpy(sid_, st.session_id, sizeof(sid_));
	auth_fails_ = 0;
	auth_failed_shown_ = false;
	bad_frames_ = bad_bytes_ = 0;
	if (is_server_) {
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
		if (state_ == ST_LINKED && sock_ >= 0 && !in_run_ && last_exit_ms_ &&
				pt_now_ms() - last_exit_ms_ > PT_STALL_MS && !stalled_) {
			stalled_ = true;
			shutdown(sock_, SHUT_RDWR); /* peer sees EOF; fd is closed by main thread */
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
		dropLink(EV_DROPPED);
	}
}

void PtLink::runEnd()
{
	pthread_mutex_lock(&lock_);
	in_run_ = false;
	last_exit_ms_ = pt_now_ms();
	pthread_mutex_unlock(&lock_);
}

void PtLink::dropLink(Event ev)
{
	if (state_ == ST_LINKED)
		logStats("closed");
	closeSock();
	if (listen_fd_ >= 0) { close(listen_fd_); listen_fd_ = -1; }
	if (connecting_fd_ >= 0) { close(connecting_fd_); connecting_fd_ = -1; }
	state_ = ST_IDLE;
	outstanding_ = 0;
	event_ = ev;
	wipeSecrets();
	/* watchdog thread is joined later by stop(); it is harmless while idle */
}

void PtLink::endLink()
{
	if (state_ == ST_LINKED)
		dropLink(EV_DROPPED);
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
		if (getpeername(sock_, (struct sockaddr *)&pa, &pl) == 0)
			inet_ntop(AF_INET, &pa.sin_addr, pb, sizeof(pb));
		pt_glog(RETRO_LOG_INFO, "PixelTether link: authenticated (pt%d), local=%s peer=%s nodelay=%d tos=0x%02x qos=%d\n",
		             PT_PROTO_VERSION, lb, pb, nd ? 1 : 0, tos & 0xFF, qos_ ? 1 : 0);
	}
	pthread_mutex_lock(&lock_);
	last_exit_ms_ = pt_now_ms();
	state_ = ST_LINKED;
	pthread_mutex_unlock(&lock_);
	event_ = EV_CONNECTED;
	outstanding_ = 0;
	pt_glog(RETRO_LOG_INFO, "PixelTether link: connected\n");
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

PtLink::Event PtLink::poll()
{
	if (state_ == ST_PENDING)
		pollPending();
	if (state_ == ST_HANDSHAKE)
		pollHandshake();
	else if (state_ == ST_LINKED && peerClosed())
		dropLink(EV_DROPPED);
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
				dropLink(EV_DROPPED);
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
				dropLink(EV_DROPPED);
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
	if (!sendFrame(data, fastCgb ? 1 : 0)) {
		dropLink(EV_DROPPED);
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
				if (++outstanding_ > 8) {
					dropLink(EV_DROPPED);
				}
				return 0xFF;
			}
			dropLink(EV_DROPPED); /* EOF / error mid-transfer: cable pulled */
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
			dropLink(EV_DROPPED);
		return false;
	}
	in = pl[0];
	fastCgb = pl[1] != 0;
	if (!sendFrame(out, 128)) {
		dropLink(EV_DROPPED);
		return false;
	}
	return true;
}

#endif /* PT_DIRECTLINK */
