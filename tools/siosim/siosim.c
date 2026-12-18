/* siosim: timing model of a GBA SIO Multi-Play link of 2-4 consoles through a hub on the room host.
 *
 * Not an emulator: every console "emulates" by spinning the CPU for the real time its GBA would need
 * (c_ms per 280896-cycle frame) and paces itself to 59.73 frames/s like RetroArch does. Only the
 * synchronisation rules are real, over real UDP sockets (run the consoles in network namespaces with
 * netem delay to get a real RTT).
 *
 * Modes
 *   cons  conservative: a slave never runs past the master's announced time (it might miss a transfer
 *         start); the master completes a transfer started at T only when every slave has reported time >= T
 *         (it needs their SIOMLT_SEND word at T). Exact (deterministic) result, waits on the network.
 *   spec  speculative: the master completes at once with the last word each slave reported; slaves still
 *         follow the master's time. Counts mispredictions (word used != word the slave had at T): each one
 *         means a rollback that this model does not pay (cost measured separately on gpSP).
 *
 * The slave's SEND word changes after every transfer (worst case for speculation: a game streaming data);
 * SPEC_STABLE=1 keeps it constant (best case).
 *
 * Usage: siosim master <players> <N per frame> <c_ms> <mode> <frames> <port>
 *        siosim slave  <id 1..3> <hub ip> <port> <c_ms>
 * Master prints one line: fps, mean/99% wait per frame, mispredictions.
 */
#define _GNU_SOURCE
#include <arpa/inet.h>
#include <errno.h>
#include <poll.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <time.h>
#include <unistd.h>

#define FRAME 280896ULL
#define FRAME_US 16743.0
#define Q 1232ULL                       /* step: one scanline */
#define CYC115200 2621ULL               /* per player message at 115200 bps (gpSP serial.c) */

enum { P_PROG = 1, P_MPROG, P_START, P_DONE, P_HELLO, P_BYE };
struct pkt { uint8_t type, id; uint16_t word; uint32_t seq; uint64_t t; uint16_t w[4]; } __attribute__((packed));

static double now_us(void) { struct timespec ts; clock_gettime(CLOCK_MONOTONIC, &ts); return ts.tv_sec * 1e6 + ts.tv_nsec / 1e3; }
static void spin_until(double t) { while (now_us() < t) ; }
static int sock;

/* emulate `cyc` cycles: spin the real time it would take, paced to real time per frame */
static double cyc_us;                   /* real microseconds per emulated cycle (c_ms based) */
static double epoch;
static void emulate(uint64_t t0, uint64_t cyc)
{
  uint64_t f = (t0 + cyc) / FRAME, f0 = t0 / FRAME;
  if (f != f0) {                        /* crossing into a new frame: vsync wait */
    double due = epoch + f * FRAME_US;
    if (now_us() < due) { struct timespec ts; double d = due - now_us(); ts.tv_sec = 0; ts.tv_nsec = (long)(d * 1000); if (d > 0) nanosleep(&ts, NULL); }
  }
  spin_until(now_us() + cyc * cyc_us);
}

static int master(int players, int N, double cms, int spec, int frames, int port)
{
  struct sockaddr_in a = { .sin_family = AF_INET, .sin_port = htons(port) }, peer[4];
  int have[4] = {0};
  uint64_t prog[4] = {0}; uint16_t word[4] = {0}, word_at[4][64];
  uint64_t word_t[4][64]; int wn[4] = {0};
  sock = socket(AF_INET, SOCK_DGRAM, 0);
  bind(sock, (struct sockaddr *)&a, sizeof(a));
  cyc_us = cms * 1000.0 / FRAME;
  /* wait for every slave */
  int joined = 0;
  while (joined < players - 1) {
    struct pkt p; struct sockaddr_in from; socklen_t fl = sizeof(from);
    if (recvfrom(sock, &p, sizeof(p), 0, (struct sockaddr *)&from, &fl) > 0 && p.type == P_HELLO && p.id < 4 && !have[p.id]) {
      have[p.id] = 1; peer[p.id] = from; joined++;
    }
  }
  const uint64_t d = CYC115200 * players;
  uint64_t t = 0; uint32_t seq = 0; int k = 0; uint64_t last_end = 0;
  double total_wait = 0, fw = 0, worst[4096]; int nw = 0;
  long mispred = 0, transfers = 0;
  #define BCAST(P) do { for (int i = 1; i < players; i++) sendto(sock, &(P), sizeof(P), 0, (struct sockaddr *)&peer[i], sizeof(peer[i])); } while (0)
  struct pkt go = { .type = P_MPROG, .t = 0 }; BCAST(go);
  epoch = now_us();
  double t_start = epoch;
  uint64_t next_xfer = (FRAME / N) / 2;
  while (t < (uint64_t)frames * FRAME) {
    /* read everything pending */
    struct pkt p;
    while (recv(sock, &p, sizeof(p), MSG_DONTWAIT) > 0) {
      if (p.type == P_PROG && p.id < 4) {
        if (p.t >= prog[p.id]) prog[p.id] = p.t;
        if (p.word != word[p.id] || !wn[p.id]) { int j = wn[p.id]++ & 63; word_at[p.id][j] = p.word; word_t[p.id][j] = p.t; }
        word[p.id] = p.word;
      }
    }
    if (t >= next_xfer) {               /* start a transfer at T = next_xfer */
      uint64_t T = next_xfer;
      struct pkt s = { .type = P_START, .seq = seq, .t = T }; BCAST(s);
      emulate(t, d); t += d;            /* the transfer takes d cycles on the master too */
      double w0 = now_us();
      if (!spec) {
        for (;;) {                      /* wait for every slave to reach T */
          int ok = 1;
          for (int i = 1; i < players; i++) ok &= prog[i] >= T;
          if (ok) break;
          struct pollfd pf = { sock, POLLIN, 0 };
          poll(&pf, 1, 1);
          while (recv(sock, &p, sizeof(p), MSG_DONTWAIT) > 0)
            if (p.type == P_PROG && p.id < 4) { if (p.t >= prog[p.id]) prog[p.id] = p.t; word[p.id] = p.word; }
        }
      } else {
        transfers++;
        /* the word each slave truly had at T: slaves change their word right after each DONE, so the true
           word at T is the one following DONE seq-1; it is mispredicted if the slave has not reported it yet */
        for (int i = 1; i < players; i++) if (seq && prog[i] <= last_end && !getenv("SPEC_STABLE")) mispred++;
      }
      double w = now_us() - w0; total_wait += w; fw += w;
      struct pkt dn = { .type = P_DONE, .seq = seq, .t = T + d, .w = { 0, word[1], word[2], word[3] } }; BCAST(dn);
      last_end = T + d; seq++; k++;
      next_xfer = (t / FRAME) * FRAME + ((k % N) * (FRAME / N)) + (FRAME / N) / 2;
      if (k % N == 0) next_xfer = (t / FRAME + 1) * FRAME + (FRAME / N) / 2;
      if (next_xfer <= t) next_xfer = t + 1;
    }
    uint64_t step = Q;
    if (t + step > next_xfer) step = next_xfer - t;
    if (!step) step = 1;
    uint64_t f0 = t / FRAME;
    emulate(t, step); t += step;
    if (t / FRAME != f0) { if (nw < 4096) worst[nw++] = fw; fw = 0; }
    struct pkt mp = { .type = P_MPROG, .t = t }; BCAST(mp);
  }
  double el = now_us() - t_start;
  struct pkt bye = { .type = P_BYE }; BCAST(bye);
  /* 99th percentile of per-frame wait */
  for (int i = 1; i < nw; i++) { double v = worst[i]; int j = i - 1; while (j >= 0 && worst[j] > v) { worst[j + 1] = worst[j]; j--; } worst[j + 1] = v; }
  printf("fps=%.2f wait_ms_per_frame=%.2f p99_ms=%.2f mispred_per_xfer=%.2f transfers=%ld\n",
         frames / (el / 1e6), total_wait / 1000.0 / frames, nw ? worst[(int)(nw * 0.99)] / 1000.0 : 0,
         transfers ? (double)mispred / transfers / (players - 1) : 0.0, transfers ? transfers : (long)seq);
  (void)word_at; (void)word_t;
  return 0;
}

static int slave(int id, const char *hub, int port, double cms)
{
  struct sockaddr_in h = { .sin_family = AF_INET, .sin_port = htons(port) };
  inet_pton(AF_INET, hub, &h.sin_addr);
  sock = socket(AF_INET, SOCK_DGRAM, 0);
  connect(sock, (struct sockaddr *)&h, sizeof(h));
  cyc_us = cms * 1000.0 / FRAME;
  struct pkt hello = { .type = P_HELLO, .id = (uint8_t)id };
  uint64_t mprog = 0, t = 0; uint16_t word = (uint16_t)(id << 12);
  int started = 0; uint64_t last_sent = ~0ULL; uint16_t last_word = 0;
  uint64_t pend_T = 0, pend_end = 0; int pend = 0, done_ok = 0; uint32_t pend_seq = 0;
  for (;;) {
    if (!started) {
      send(sock, &hello, sizeof(hello), 0);
      struct pollfd pf = { sock, POLLIN, 0 };
      if (poll(&pf, 1, 100) <= 0) continue;
    }
    struct pkt p;
    while (recv(sock, &p, sizeof(p), started ? MSG_DONTWAIT : 0) > 0) {
      if (!started && p.type == P_MPROG) { started = 1; epoch = now_us(); }
      if (p.type == P_MPROG && p.t > mprog) mprog = p.t;
      if (p.type == P_START) { pend = 1; pend_T = p.t; pend_end = p.t + 1; pend_seq = p.seq; done_ok = 0; if (p.t > mprog) mprog = p.t; }
      if (p.type == P_DONE && pend && p.seq == pend_seq) { done_ok = 1; pend_end = p.t; }
      if (p.type == P_BYE) return 0;
      if (!started) break;
    }
    if (!started) continue;
    /* how far may we run? not past the master's time; with a transfer pending, not past its end without DONE */
    uint64_t limit = mprog;
    if (pend && !done_ok && pend_T < limit) limit = pend_T;
    if (pend && done_ok && t >= pend_end) { pend = 0; if (!getenv("SPEC_STABLE")) word = (uint16_t)((id << 12) | ((word + 1) & 0xFFF)); }
    if (t < limit) {
      uint64_t step = limit - t; if (step > Q) step = Q;
      if (pend && done_ok && t < pend_end && t + step > pend_end) step = pend_end - t;
      emulate(t, step); t += step;
      struct pkt pr = { .type = P_PROG, .id = (uint8_t)id, .word = word, .t = t };
      send(sock, &pr, sizeof(pr), 0);
      last_sent = t; last_word = word;
    } else {
      if (t != last_sent || word != last_word) {      /* blocked: report once, then sleep on the socket */
        struct pkt pr = { .type = P_PROG, .id = (uint8_t)id, .word = word, .t = t };
        send(sock, &pr, sizeof(pr), 0);
        last_sent = t; last_word = word;
      }
      struct pollfd pf = { sock, POLLIN, 0 };
      poll(&pf, 1, 2);
    }
  }
}

int main(int argc, char **argv)
{
  if (argc >= 8 && !strcmp(argv[1], "master"))
    return master(atoi(argv[2]), atoi(argv[3]), atof(argv[4]), !strcmp(argv[5], "spec"), atoi(argv[6]), atoi(argv[7]));
  if (argc >= 6 && !strcmp(argv[1], "slave"))
    return slave(atoi(argv[2]), argv[3], atoi(argv[4]), atof(argv[5]));
  fprintf(stderr, "usage: see source\n");
  return 2;
}
