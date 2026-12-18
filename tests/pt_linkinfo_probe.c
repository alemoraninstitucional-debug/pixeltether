/* Test probe for pt_linkinfo.h (the link-source code shared by gpSP and
 * Gambatte): prints what a core running as this uid would find. Never prints
 * a key, only its length.
 *   REASON=<n> <name> SOURCE=<link.sock|files> KEYLEN=<n> STATE=<s> LOCAL=<ip> PEER=<ip>
 *   WHY=<the log line the core writes to core-<name>.log> */
#include "pt_linkinfo.h"

int main(int argc, char **argv)
{
  char doc[PT_LI_DOC], key[80] = "", st[24] = "", lip[40] = "", pip[40] = "";
  int r;
  snprintf(pt_li_name, sizeof(pt_li_name), "%s", argc > 1 ? argv[1] : "probe");
  r = pt_li_get(doc, sizeof(doc));
  pt_li_value(doc, "session_key", key, sizeof(key));
  pt_li_value(doc, "state", st, sizeof(st));
  pt_li_value(doc, "local_ip", lip, sizeof(lip));
  pt_li_value(doc, "peer_ip", pip, sizeof(pip));
  printf("REASON=%d %s SOURCE=%s KEYLEN=%u STATE=%s LOCAL=%s PEER=%s\n", r, pt_li_reason_name(r),
         strstr(pt_li_last_log, "via link.sock") ? "link.sock" : "files", (unsigned)strlen(key),
         st[0] ? st : "-", lip[0] ? lip : "-", pip[0] ? pip : "-");
  printf("WHY=%s\n", pt_li_last_log);
  memset(doc, 0, sizeof(doc));
  memset(key, 0, sizeof(key));
  return 0;
}
