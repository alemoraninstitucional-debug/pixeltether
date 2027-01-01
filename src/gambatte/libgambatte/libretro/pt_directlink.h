/* PixelTether "Direct Link Auto" for Gambatte (GPLv2, same as Gambatte).
 *
 * A SerialIO implementation that carries the stock Gambatte 2-byte network
 * serial frames over a TCP socket whose endpoints and credentials come from
 * the PixelTether status file (see docs/PROTOCOL.md).
 * Linux only; elsewhere a stub is compiled and the option simply reports
 * "Connection not found.".
 *
 * Properties:
 *  - the socket is bound to status.json local_ip (no 0.0.0.0 listener);
 *  - after the TCP connect both sides run a mutual HMAC-SHA256
 *    challenge-response with session_key (protocol "pt7"); only then is the
 *    link "connected";
 *  - every later byte travels in fixed 23 byte frames carrying session_id and
 *    a truncated HMAC tag (pt_wire.h); bad frames are dropped and counted and
 *    never parsed;
 *  - never blocks retro_run for long (bounded waits only);
 *  - never reconnects by itself: once dropped it stays unlinked until the
 *    option is re-selected;
 *  - if the peer disappears mid-transfer the transfer completes as with an
 *    unplugged cable (0xFF) and the link is dropped;
 *  - a watchdog thread closes the link when the frontend stops calling
 *    retro_run for more than 400 ms (RetroArch menu), so the peer sees it.
 *
 * v0.8.1 logging (core-gambatte.log, same size cap):
 *  - every close names its reason ("closed: <why>") with totals;
 *  - a stats line every 30 s while linked;
 *  - identity exchange on a side connection (TCP PT_ID_PORT = 56401, bound to
 *    local_ip, peer address of the link socket only, HMAC-SHA256 with the
 *    session key both ways): core build, ROM name, size, sha256 and the link
 *    options of the other console, plus a warning when the games differ.
 *    The 56400 link protocol is unchanged: a v0.8.0 core simply never answers
 *    and the link works as before ("identity not received").
 */
#ifndef PT_DIRECTLINK_H
#define PT_DIRECTLINK_H

#if defined(__linux__) && defined(HAVE_NETWORK)
#define PT_DIRECTLINK 1

#include <string>
#include <vector>
#include <stdint.h>
#include <pthread.h>
#include <gambatte.h>
#include "pt_wire.h"

#define PT_LINK_PORT 56400
#define PT_STALL_MS 400
#define PT_REPLY_TIMEOUT_MS 250
#define PT_DEFAULT_WINDOW_MS 20000
#define PT_HANDSHAKE_MS 3000
#define PT_RX_CAP 256
#define PT_MAX_GARBAGE 4096      /* garbage bytes tolerated without a valid frame */
#define PT_MAX_BAD_FRAMES 64     /* consecutive well-formed-but-bad frames tolerated */
#define PT_MAX_AUTH_FAILS 5      /* host: failed handshakes before giving up */
#define PT_IP_TOS_EF 0xB8
#define PT_ID_PORT (PT_LINK_PORT + 1)   /* identity side connection (v0.8.1) */
#define PT_ID_DEADLINE_MS 6000
/* v1.1.0 infrared (GBC RP port, FF56) over the link socket */
#define PT_IR_LAG 4096            /* a read sees the other LED as it was 4096/2^22 s (~1 ms) earlier */
#define PT_IR_STALL_MS 3000       /* longest wait for the other console's timeline */
#define PT_IR_MEET_MS 1500        /* longest wait for the timeline meet answer */
#define PT_IR_MEET_BACKOFF_MS 300
#define PT_IR_PUMP_CYCLES 1024    /* look at the socket at most every ~0.25 ms of game time */
#define PT_IR_HIST 256
#define PT_SQ_CAP 16              /* cable frames read while waiting for infrared data */
#define PT_ID_MAX_TEXT 768
#define PT_STATS_MS 30000
#define PT_GB_APP_VERSION "0.10.13"       /* PixelTether release of this core (checked by build_package.py) */
/* This core's own version (v0.8.2+), independent of the app version; embedded as "PixelTether-core gambatte X.Y.Z"
 * (read by backend/coreversion.py, checked by build_package.py). Bump it whenever the core changes. */
#define PT_GB_CORE_VERSION "1.4.1"
#define PT_GB_CORE_ID "PixelTether-core gambatte " PT_GB_CORE_VERSION
extern const char pt_gb_core_id[];

/* PixelTether USB relay (status.json "usb_via": "relay"): the userspace relay owns peer_ip on the
 * loopback interface, so every listening socket of the core must be bound to local_ip, never to
 * INADDR_ANY.  True and ip = local_ip when the status file says so; false otherwise (no change). */
bool pt_relay_local_ip(std::string &ip);

struct PtStatus
{
	bool connected;       /* state == "connected" and role/peer/credentials usable */
	bool host;            /* role == "host" -> server, otherwise client */
	bool qos;             /* mark packets IP_TOS 0xB8 / SO_PRIORITY 6 */
	bool phone_room;      /* peer_kind == "android_host" -> phone room serial relay */
	int server_port;      /* phone room TCP port (default 47775) */
	std::string peer_ip;  /* dotted quad, may be empty for host */
	std::string local_ip; /* required for direct link: sockets are bound to it */
	std::string transport;
	std::string device_name;
	uint8_t session_id[8];
	uint8_t session_key[32];
	PtStatus() : connected(false), host(false), qos(false), phone_room(false), server_port(0)
	{
		memset(session_id, 0, sizeof(session_id));
		memset(session_key, 0, sizeof(session_key));
	}
	~PtStatus() { wipe(); }
	void wipe();
};

/* linkd's link.sock first, else PIXELTETHER_STATUS (default /tmp/pixeltether/status.json)
 * + session.json; then the muOS Device Link file. */
bool pt_read_status(PtStatus &out);

/* Why the last pt_read_status found no PixelTether link: PT_LINK_* (pt_linkinfo.h PT_LI_*). */
enum { PT_LINK_LINKED = 0, PT_LINK_NOT_LINKED, PT_LINK_LOST, PT_LINK_NO_SERVICE, PT_LINK_UNTRUSTED };
int pt_link_reason();

void pt_set_logs(bool on);        /* core option "Write Logs"; off: no files at all */
/* <rom dir>/pixeltether-logs/core-gambatte.log + identity lines (pt_linkinfo.h). */
void pt_log_content(const char *rom_path, const void *rom, size_t rom_size, const char *version);
void pt_log_save_memory(const char *when, const void *p, size_t n);
/* One line in the frontend log and core-gambatte.log ("PixelTether link: " is added). */
void pt_link_note(const char *fmt, ...);

struct pth_client;

class PtLink : public gambatte::SerialIO
{
	public:
		enum Event { EV_NONE = 0, EV_CONNECTED, EV_FAILED, EV_DROPPED, EV_AUTH_FAILED, EV_VERSION,
		             EV_ROOM_FULL, EV_WRONG_SYSTEM, EV_ROOM_REFUSED };

		PtLink();
		~PtLink();

		/* Begin linking (server listens / client connects without blocking).
		 * Returns false when nothing could be started. */
		bool start(const PtStatus &st);
		/* why: logged with the totals when a connected link is closed by it */
		void stop(const char *why = "stopped");
		bool active() const { return state_ != ST_IDLE; }
		bool linked() const { return state_ == ST_LINKED; }

		/* Called by retro_run on the main thread. */
		void runBegin();
		void runEnd();
		Event poll();

		/* End a connected link right now (cable link session protection).
		 * The peer sees EOF; reported as EV_DROPPED by poll(). */
		void endLink(const char *why = "ended by this console");

		/* Link-relevant core options of this console ("hwmode=..., ..."), logged and
		 * sent with the identity; set before start(). */
		void setOptions(const std::string &opts) { opts_ = opts; }
		/* true once when the other console's identity says it runs another game;
		 * name = its ROM file name */
		bool takeOtherGame(std::string &name);
		/* true once when infrared is on here but not usable with the other console */
		bool takeIrMissing() { bool r = ir_missing_new_; ir_missing_new_ = false; return r; }

		unsigned badFrames() const { return bad_frames_; }
		unsigned badBytes() const { return bad_bytes_; }

		/* v1.1.0 infrared (GBC) over the same link (one connection for cable + IR).
		 * setIr before start(); active only when the other console's identity says ir=1. */
		void setIr(bool on) { ir_on_ = on; }
		/* cable off here (infrared only): cable requests of the other console get 0xFF
		 * at once, like an unplugged cable, and the link stays up */
		void setCable(bool on) { cable_ = on; }
		bool irActive() const { return state_ == ST_LINKED && ir_on_ && ir_peer_; }
		unsigned irRead(unsigned value, unsigned long cc, bool ds);
		void irWrite(unsigned value, unsigned long cc, bool ds);
		void irTick(unsigned long cc, bool ds);
		void irRebase(unsigned long dec) { ir_cc_ -= dec; }

		virtual bool check(unsigned char out, unsigned char &in, bool &fastCgb);
		virtual unsigned char send(unsigned char data, bool fastCgb);

	private:
		enum State { ST_IDLE = 0, ST_PENDING, ST_HANDSHAKE, ST_LINKED };

		static void *watchdogMain(void *arg);
		void watchdog();
		void pollPending();
		void pollHandshake();
		bool beginHandshake(int fd);
		void handshakeFailed(Event ev);
		void becomeLinked();
		void dropLink(Event ev, const char *why = "closed");
		void closeSock();
		void wipeSecrets();
		bool configureSocket(int fd);
		bool bindLocal(int fd, unsigned port);
		bool peerClosed();
		int fillRx();                 /* >0 bytes read, 0 nothing, <0 closed/error */
		void rxConsume(size_t n);
		bool extractFrame(unsigned char *payload);
		bool extractWire(unsigned char *payload);
		void irReset();
		void irTime(unsigned long cc, bool ds);
		void irSendMsg(unsigned type, unsigned bits, unsigned long long t);
		void irReport(bool want = false);
		void irReportIn(unsigned bits, unsigned long long t);
		void irFeed(unsigned char data, unsigned char flag);
		void irMessage(unsigned type, unsigned bits, unsigned long long t);
		void irPump(int timeout_ms);
		void irService(bool force);
		void irMeet();
		void irUntie(bool tell, const char *why);
		bool irLedAt(unsigned long long t) const;
		void irLogTotals();
		bool readPayload(unsigned char *payload, int timeout_ms, bool &timedOut);
		bool sendFrame(unsigned char data, unsigned char flag);
		void logClose(const char *why);
		void logStats();
		static void *idMain(void *arg);
		void idRun();
		void idJoin();
		void idReport();
		bool idExchange(int fd, unsigned long long end, std::string &peer, int &result);
		void closeRoom();
		int roomPoll(int timeout_ms);
		void pollRoomPending();
		void pollRoomHandshake();
		void becomeLinkedRoom();
		void roomCheckAux();

		volatile State state_;
		bool is_server_;
		bool qos_;
		std::string peer_ip_;
		std::string local_ip_;
		int listen_fd_;
		int sock_;        /* connected socket (guarded by lock_ for close/shutdown) */
		int connecting_fd_;
		unsigned long long window_end_;
		unsigned long long attempt_start_;
		unsigned long long next_attempt_;
		unsigned outstanding_;   /* replies owed after timed-out requests */
		Event event_;

		/* security */
		uint8_t key_[32];
		uint8_t sid_[8];
		uint8_t role_;            /* 'H' or 'G' */
		uint8_t nonce_own_[PT_NONCE_LEN];
		uint8_t nonce_peer_[PT_NONCE_LEN];
		int hs_step_;             /* 0 waiting for HELLO, 1 waiting for AUTH */
		unsigned long long hs_deadline_;
		unsigned auth_fails_;
		bool auth_failed_shown_;
		int last_connect_err_;   /* client: last connect error logged (one line per change) */
		uint8_t rx_[PT_RX_CAP];
		size_t rxlen_;
		uint32_t tx_seq_;
		uint32_t rx_seq_;
		unsigned bad_frames_;
		unsigned bad_bytes_;
		unsigned bad_run_;        /* consecutive bad well-formed frames */
		unsigned garbage_run_;    /* garbage bytes since the last valid frame */
		bool in_garbage_;

		pthread_mutex_t lock_;
		pthread_t thread_;
		bool thread_running_;
		volatile bool quit_;
		bool in_run_;
		unsigned long long last_exit_ms_;
		volatile bool stalled_;

		/* v0.8.1 statistics */
		unsigned long long linked_at_ms_;
		unsigned long long last_stats_ms_;
		unsigned long long stats_ms_;
		unsigned transfers_;
		unsigned unanswered_;

		/* v0.8.1 identity side connection */
		std::string opts_;
		pthread_t id_thread_;
		bool id_running_;
		volatile bool id_quit_;
		volatile int id_state_;   /* 0 running, 1 received, 2 not received, 3 rejected */
		std::string id_own_;
		std::string id_peer_;
		uint8_t id_key_[32];
		uint32_t id_peer_addr_;   /* network order, the link socket's peer */
		std::string other_game_;
		bool other_game_new_;

		/* v1.1.0 infrared */
		bool cable_;
		bool ir_on_;              /* core option on, on this console */
		bool ir_peer_;            /* the other console announced ir=1 */
		bool ir_missing_new_;
		unsigned long long ir_t_; /* this console's game time, 2^22 Hz units */
		unsigned long ir_cc_;
		bool ir_have_cc_;
		unsigned ir_rp_;          /* last value written to RP */
		bool ir_tied_;            /* the two timelines are tied: peer time = ir_t_ + ir_off_ */
		long long ir_off_;
		unsigned ir_epoch_;
		bool ir_meet_wait_;
		unsigned long long ir_meet_t_;
		unsigned long long ir_meet_next_ms_;
		bool ir_peer_listen_;
		bool ir_peer_led_;
		unsigned long long ir_peer_t_;
		std::vector<unsigned long long> ir_hist_t_;   /* peer LED changes (peer time) */
		std::vector<unsigned char> ir_hist_led_;
		bool ir_want_set_;
		unsigned long long ir_want_;
		unsigned long long ir_sent_t_;
		unsigned long long ir_pump_t_;
		unsigned ir_asm_type_, ir_asm_bits_, ir_asm_n_;
		unsigned long long ir_asm_t_;
		unsigned ir_s_bits_, ir_s_lo_;
		bool ir_s_on_;
		unsigned ir_rep_tx_, ir_rep_rx_;   /* reports sent / received (the first one is absolute) */
		unsigned ir_tx_, ir_rx_, ir_meets_, ir_stalls_, ir_timeouts_, ir_lit_, ir_bad_;
		unsigned long long ir_stall_ms_;
		unsigned char sq_[PT_SQ_CAP][2];
		unsigned sq_n_;
		unsigned sq_popped_;
		unsigned ir_bounce_mark_;

		/* phone-room serial relay (peer_kind == "android_host", PTH2) */
		bool room_mode_;
		int room_port_;
		std::string room_name_;
		struct pth_client *room_cl_;
		int room_fd_;             /* guarded by lock_ for watchdog shutdown() */
		bool room_ptid_done_;
		std::string room_err_logged_;
};

#else
#define PT_LINK_PORT 56400
#endif

#endif
