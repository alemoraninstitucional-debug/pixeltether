/* Host test for the muOS Device Link parser: cc -I src/gpsp/libretro tests/pt_muos_link_test.c */
#include "pt_muos_link.h"
#include <assert.h>
static int fails;
#define CHECK(c) do { if (!(c)) { printf("FAIL line %d: %s\n", __LINE__, #c); fails++; } } while (0)
static int P(const char *t, pt_muos_link *o) { return pt_muos_parse(t, strlen(t), o); }
int main(void)
{
  pt_muos_link a, b;
  CHECK(P("status=paired\ncable=usb\ninterface=usb0\nmac=aa:bb:cc:dd:ee:01\npeer_mac=aa:bb:cc:dd:ee:02\naddress=10.0.0.2\npeer_address=10.0.0.1\n", &a));
  CHECK(!strcmp(a.local_ip, "10.0.0.2") && !strcmp(a.peer_ip, "10.0.0.1") && a.host == 0);
  /* the other console: same key, opposite role */
  CHECK(P("status=paired\naddress=10.0.0.1\npeer_address=10.0.0.2\n", &b));
  CHECK(b.host == 1 && !memcmp(a.key, b.key, 32) && !memcmp(a.id, b.id, 8));
  /* key: value, quotes, whitespace, CRLF, comments, CIDR, connected, case */
  CHECK(P("# hi\r\n  Status :  \"Connected\"  \r\n mac: aa:bb:cc:dd:ee:01\r\n address: '192.168.7.9/24'\r\n peer_address = \"192.168.7.1/24\"\r\n", &a));
  CHECK(!strcmp(a.local_ip, "192.168.7.9") && !strcmp(a.peer_ip, "192.168.7.1") && !a.host);
  CHECK(P("export STATUS=paired\nADDRESS=169.254.1.2\nPEER_ADDRESS=169.254.1.3,\n", &a) && a.host);
  CHECK(P("{\"status\": \"paired\",\n\"address\": \"10.1.1.1/30\",\n\"peer_address\": \"10.1.1.2/30\"}\n", &a) && a.host);
  CHECK(P("status=paired\naddress=10.0.0.9\npeer_address=10.0.0.10", &a) && a.host);   /* numeric, not lexical; no trailing newline */
  /* confirmed real format, byte for byte (LF, no quotes) */
  CHECK(P("status=paired\ncable=usb\ninterface=usblink0\nmac=02:11:22:33:44:55\npeer_mac=02:aa:bb:cc:dd:ee\naddress=169.254.7.1\npeer_address=169.254.7.2\n", &a));
  CHECK(!strcmp(a.local_ip, "169.254.7.1") && !strcmp(a.peer_ip, "169.254.7.2") && a.host == 1);
  CHECK(!strcmp(pt_muos_iface_hint, "usblink0"));
  CHECK(P("status=paired\ncable=usb\ninterface=eth1\nmac=02:11:22:33:44:55\npeer_mac=02:aa:bb:cc:dd:ee\naddress=169.254.7.2\npeer_address=169.254.7.1\n", &b));
  CHECK(!b.host && !strcmp(pt_muos_iface_hint, "eth1"));
  CHECK(!P("status=waiting\ncable=usb\ninterface=usblink0\nmac=02:11:22:33:44:55\n", &a) && pt_muos_definitive);
  CHECK(!P("status=unplugged\ncable=none\ninterface=-\nmac=02:11:22:33:44:55\n", &a) && pt_muos_definitive && !pt_muos_iface_hint[0]);
  CHECK(!P("status=absent\ncable=none\ninterface=-\nmac=-\n", &a) && pt_muos_definitive);
  CHECK(!P("status=paired\ncable=usb\ninterface=usblink0\nmac=02:11:22:33:44:55\n", &a) && !pt_muos_definitive);
  CHECK(P("status=LINKED\nip=10.2.2.1/24\nremote_ip=10.2.2.2\n", &a) && a.host);
  CHECK(P("status=up\nlocal_address=10.2.2.2\nremote_address=10.2.2.1\n", &a) && !a.host);
  /* interface probe via fake getifaddrs */
  pt_muos_iface_hint[0] = 0;
  setenv("PT_MUOS_FAKE_IFADDR", "usblink0=169.254.37.2/24", 1);
  CHECK(pt_muos_probe(&a) && !strcmp(a.local_ip, "169.254.37.2") && !strcmp(a.peer_ip, "169.254.37.1") && !a.host);
  setenv("PT_MUOS_FAKE_IFADDR", "eth0=169.254.1.1/24,usblink3=169.254.37.1/24", 1);
  CHECK(pt_muos_probe(&a) && !strcmp(a.peer_ip, "169.254.37.2") && a.host);
  { pt_muos_link t; setenv("PT_MUOS_FAKE_IFADDR", "usblink0=169.254.37.2/24", 1); CHECK(pt_muos_probe(&t)); CHECK(!memcmp(a.key, t.key, 32)); }
  setenv("PT_MUOS_FAKE_IFADDR", "usblink0=169.254.37.5/24", 1); CHECK(!pt_muos_probe(&a));   /* host part not 1/2 */
  setenv("PT_MUOS_FAKE_IFADDR", "usblink0=169.254.37.1/16", 1); CHECK(!pt_muos_probe(&a));   /* not /24 */
  setenv("PT_MUOS_FAKE_IFADDR", "usblink0=10.0.0.1/24", 1); CHECK(!pt_muos_probe(&a));       /* not link-local */
  setenv("PT_MUOS_FAKE_IFADDR", "eth0=169.254.37.1/24", 1); CHECK(!pt_muos_probe(&a));       /* wrong name */
  pt_muos_iface_hint[0] = 0; strcpy(pt_muos_iface_hint, "eth0"); CHECK(pt_muos_probe(&a));   /* name taken from the file */
  pt_muos_iface_hint[0] = 0;
  /* order file > probe, via files */
  {
    const char *lf = "/tmp/pt_muos_test_link2";
    setenv("PT_MUOS_FAKE_IFADDR", "usblink0=169.254.37.1/24", 1);
    setenv("PT_MUOS_LINK_FILE", lf, 1);
    remove(lf);
    CHECK(pt_muos_get(&a) && !strcmp(a.peer_ip, "169.254.37.2"));                       /* no file: probe */
    FILE *f = fopen(lf, "w"); fputs("status=waiting\ncable=usb\ninterface=usblink0\nmac=02:00:00:00:00:01\n", f); fclose(f);
    CHECK(!pt_muos_get(&a));                                                            /* stale iface ignored */
    f = fopen(lf, "w"); fputs("what is this\n", f); fclose(f);
    CHECK(pt_muos_get(&a));                                                             /* garbage: probe */
    f = fopen(lf, "w"); fputs("status=paired\naddress=10.3.3.1\npeer_address=10.3.3.2\n", f); fclose(f);
    CHECK(pt_muos_get(&a) && !strcmp(a.local_ip, "10.3.3.1"));                          /* file wins */
    remove(lf);
    unsetenv("PT_MUOS_FAKE_IFADDR");
  }
  /* not usable */
  CHECK(!P("status=waiting\naddress=10.0.0.2\npeer_address=10.0.0.1\n", &a));
  CHECK(!P("status=paired\naddress=10.0.0.2\n", &a));
  CHECK(!P("status=paired\npeer_address=10.0.0.1\n", &a));
  CHECK(!P("address=10.0.0.2\npeer_address=10.0.0.1\n", &a));
  CHECK(!P("status=paired\naddress=10.0.0.2\npeer_address=10.0.0.2\n", &a));
  CHECK(!P("status=paired\naddress=999.0.0.2\npeer_address=10.0.0.1\n", &a));
  CHECK(!P("status=paired\naddress=10.0.0\npeer_address=10.0.0.1\n", &a));
  CHECK(!P("status=paired\naddress=10.0.0.2/99\npeer_address=10.0.0.1\n", &a));
  CHECK(!P("status=paired\naddress=127.0.0.1\npeer_address=10.0.0.1\n", &a));
  CHECK(!P("status=paired\naddress=0.0.0.0\npeer_address=10.0.0.1\n", &a));
  CHECK(!P("status=paired\naddress=10.0.0.2x\npeer_address=10.0.0.1\n", &a));
  CHECK(!P("", &a));
  CHECK(!P("\x01\x02garbage\n===\n:::\n\xff\xfe", &a));
  {
    char big[5000]; memset(big, 'A', sizeof big - 1); big[sizeof big - 1] = 0;
    CHECK(!P(big, &a));
  }
  /* env override and file reading */
  {
    FILE *f = fopen("/tmp/pt_muos_test_link", "w");
    fputs("status=paired\naddress=10.9.9.1\npeer_address=10.9.9.2\n", f); fclose(f);
    setenv("PT_MUOS_LINK_FILE", "/tmp/pt_muos_test_link", 1);
    CHECK(pt_muos_read(&a) && a.host);
    setenv("PT_MUOS_LINK_FILE", "/nonexistent/link", 1);
    CHECK(!pt_muos_read(&a));
    remove("/tmp/pt_muos_test_link");
  }
  printf(fails ? "%d FAILED\n" : "ALL PASS\n", fails);
  return fails != 0;
}
