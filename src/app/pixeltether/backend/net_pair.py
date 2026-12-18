"""Pairing and mutual confirmation (contract section 3).

Finite-field Diffie-Hellman over the RFC 7919 ffdhe2048 group (stdlib `pow`), then
  session_id  = first 8 bytes of SHA-256("pt7 sid" || sorted(nonce_a, nonce_b))   (16 hex chars)
  session_key = HKDF-SHA256(shared, salt=session_id, info="pixeltether v0.7")      (32 bytes)
  code        = int(HMAC-SHA256(session_key, "pair")[:2]) mod 10000                (4 digits)
Both consoles display the same code; the user confirms on both (`ptctl pair confirm`). A
confirm/reject message carries HMAC(session_key, label || session_id), so only a peer holding
the same key can confirm; an active man-in-the-middle ends up with different keys on the two
sides and therefore different codes on the two screens.

Wire (UDP, same port 47771 as the echo; datagram = b"PTC7" + compact JSON):
  {"t":"h","p":"pt7","n":<16 hex>,"k":<hex of g^x>[,"nm":<name>][,"pk":"console"]}
                                                      hello (sent every 0.5 s until paired;
                                                      "nm" = the sender's console name, v0.8.2+, shown in
                                                      "<name> wants to link"; "pk" = optional peer kind,
                                                      "console" when a phone room acts like a console;
                                                      older peers ignore both)
  {"t":"c","m":<32 hex>}                              confirm  (HMAC "confirm")
  {"t":"r","m":<32 hex>}                              reject   (HMAC "reject")
A hello with another protocol id -> msg.version_mismatch. Nothing here is ever passed to a
shell or to the broker; unparsable / oversized datagrams are ignored.

The module is pure state machine (no sockets): linkd moves the bytes.
"""
import hashlib
import hmac
import json
import os
import re

import contract

MAGIC = b"PTC7"
MAX_DGRAM = 1200
INFO = b"pixeltether v0.7"

# RFC 7919 Appendix A.1 ffdhe2048 (safe prime), generator 2.
P = int(
    "FFFFFFFFFFFFFFFFADF85458A2BB4A9AAFDC5620273D3CF1D8B9C583CE2D3695A9E13641146433FB"
    "CC939DCE249B3EF97D2FE363630C75D8F681B202AEC4617AD3DF1ED5D5FD65612433F51F5F066ED0"
    "856365553DED1AF3B557135E7F57C935984F0C70E0E68B77E2A689DAF3EFE8721DF158A136ADE735"
    "30ACCA4F483A797ABC0AB182B324FB61D108A94BB2C8E3FBB96ADAB760D7F4681D4F42A3DE394DF4"
    "AE56EDE76372BB190B07A7C8EE0A6D709E02FCE1CDF7E2ECC03404CD28342F619172FE9CE98583FF"
    "8E4F1232EEF28183C3FE3B1B4C6FAD733BB5FCBC2EC22005C58EF1837D1683B2C6F34A26C1B2EFFA"
    "886B423861285C97FFFFFFFFFFFFFFFF", 16)
Q = (P - 1) // 2
G = 2
PUB_LEN = 256
NAME_RE = re.compile(r"^[0-9A-Za-z][0-9A-Za-z _.-]{0,23}$")     # a console name as shown on screen


def clean_name(n):
    """A peer's console name from its hello: short printable ASCII only, otherwise None (never trusted
    for anything but display)."""
    return n if isinstance(n, str) and NAME_RE.fullmatch(n) else None


def hkdf_sha256(ikm, salt, info, length=32):
    prk = hmac.new(salt, ikm, hashlib.sha256).digest()
    out, t, i = b"", b"", 1
    while len(out) < length:
        t = hmac.new(prk, t + info + bytes([i]), hashlib.sha256).digest()
        out += t
        i += 1
    return out[:length]


def valid_public(y):
    """Peer public value must be in the prime-order subgroup (rejects 0, 1, p-1 and small groups)."""
    return 2 <= y <= P - 2 and pow(y, Q, P) == 1


def derive(shared_int, session_id_hex):
    shared = shared_int.to_bytes(PUB_LEN, "big")
    return hkdf_sha256(shared, bytes.fromhex(session_id_hex), INFO, 32)


def session_id_for(nonce_a, nonce_b):
    lo, hi = sorted((nonce_a, nonce_b))
    return hashlib.sha256(b"pt7 sid" + lo.encode() + hi.encode()).digest()[:8].hex()


def pair_code(key):
    return "%04d" % (int.from_bytes(hmac.new(key, b"pair", hashlib.sha256).digest()[:2], "big") % 10000)


def _mac(key, label, sid):
    return hmac.new(key, label + sid.encode(), hashlib.sha256).digest()[:16].hex()


class Pairing:
    """One pairing attempt. auto=True confirms by itself after 0 s once keys are derived (used
    only for transports that are already authenticated: WPA2 Wi-Fi Direct group, USB cable);
    the code is still displayed."""

    def __init__(self, auto=False, rng=os.urandom, local_confirm_required=True, name=None, kind=None):
        self.auto = auto
        self.name = clean_name(name)
        self.kind = "console" if kind == "console" else None
        self.peer_name = None
        self.peer_kind = None
        self.x = int.from_bytes(rng(32), "big") | (1 << 255)      # 256-bit exponent
        self.pub = pow(G, self.x, P)
        self.nonce = rng(8).hex()
        self.state = "waiting"      # waiting -> pending -> confirmed | rejected | failed
        self.error = None           # msg.* key when failed/rejected
        self.peer_nonce = None
        self.peer_pub = None
        self.session_id = None
        self.key = None
        self.code = None
        self.local_ok = False
        self.peer_ok = False
        self.peer_proto = None

    # ------------------------------------------------------------ outgoing
    def _frame(self, obj):
        return MAGIC + json.dumps(obj, separators=(",", ":")).encode()

    def hello(self):
        h = {"t": "h", "p": contract.PROTO, "n": self.nonce, "k": "%0*x" % (PUB_LEN * 2, self.pub)}
        if self.name:
            h["nm"] = self.name
        if self.kind:
            h["pk"] = self.kind
        return self._frame(h)

    def tick(self):
        """Datagrams to (re)send now. Called about every 0.5 s while not finished."""
        if self.state in ("rejected", "failed"):
            return []
        out = [self.hello()]
        if self.key and self.local_ok:
            out.append(self._frame({"t": "c", "m": _mac(self.key, b"confirm", self.session_id)}))
        return out

    # ------------------------------------------------------------ incoming
    def on_message(self, data):
        """Process one datagram from the peer. Returns datagrams to send back (maybe empty)."""
        if not data.startswith(MAGIC) or len(data) > MAX_DGRAM:
            return []
        if self.state in ("rejected", "failed"):
            return []
        try:
            m = json.loads(data[len(MAGIC):].decode())
        except (ValueError, UnicodeDecodeError):
            return []
        if not isinstance(m, dict):
            return []
        t = m.get("t")
        if t == "h":
            return self._on_hello(m)
        if t in ("c", "r") and self.key:
            ok = isinstance(m.get("m"), str) and hmac.compare_digest(
                m["m"], _mac(self.key, b"confirm" if t == "c" else b"reject", self.session_id))
            if not ok:
                return []          # drop bad MAC without mutating state
            if self.state == "confirmed":
                return [self._frame({"t": "c", "m": _mac(self.key, b"confirm", self.session_id)})] \
                    if t == "c" and self.local_ok else []
            if t == "r":
                self.state, self.error = "rejected", "msg.pair_rejected"
                return []
            self.peer_ok = True
            self._advance()
            # a late hello-only peer still needs our confirm: answer a verified confirm with ours
            return [self._frame({"t": "c", "m": _mac(self.key, b"confirm", self.session_id)})] if self.local_ok else []
        return []

    def _on_hello(self, m):
        if self.state in ("rejected", "failed"):
            return []
        proto = m.get("p")
        n, k = m.get("n"), m.get("k")
        if self.key is not None or self.state == "confirmed":
            # already bound to a peer (pending or confirmed): never fail or rebind on spoofed/bad hellos
            if proto != contract.PROTO:
                return []
            if not (isinstance(n, str) and len(n) == 16 and isinstance(k, str) and len(k) == PUB_LEN * 2):
                return []
            try:
                int(n, 16)
                y = int(k, 16)
            except ValueError:
                return []
            if self.peer_pub == y and self.peer_nonce == n:
                return [self._frame({"t": "c", "m": _mac(self.key, b"confirm", self.session_id)})] \
                    if self.local_ok else []
            return []
        if not (isinstance(proto, str) and isinstance(n, str) and len(n) == 16 and isinstance(k, str) and len(k) >= 2):
            return []
        try:
            int(n, 16)
            y = int(k, 16)
        except ValueError:
            return []
        self.peer_proto = proto
        if proto != contract.PROTO:
            self._fail("msg.version_mismatch")
            return []
        if n == self.nonce:
            return []                    # our own hello reflected back (echoing peer): never pair with ourselves
        if len(k) != PUB_LEN * 2:
            return []
        if not valid_public(y):
            self._fail("msg.pair_rejected")
            return []
        self.peer_nonce, self.peer_pub = n, y
        self.peer_name = clean_name(m.get("nm"))
        self.peer_kind = "console" if m.get("pk") == "console" else None
        self.session_id = session_id_for(self.nonce, n)
        self.key = derive(pow(y, self.x, P), self.session_id)
        self.code = pair_code(self.key)
        self.state = "pending"
        self.peer_ok = False
        if self.auto:
            self.confirm()
        return [self.hello()]

    # ------------------------------------------------------------ local decisions
    def confirm(self):
        if self.state != "pending" and not (self.state == "confirmed"):
            return False
        self.local_ok = True
        self._advance()
        return True

    def reject(self):
        """Local reject. Returns the datagram to tell the peer (if keys exist)."""
        self.state, self.error = "rejected", "msg.pair_rejected"
        if self.key:
            return [self._frame({"t": "r", "m": _mac(self.key, b"reject", self.session_id)})]
        return []

    def _advance(self):
        if self.local_ok and self.peer_ok and self.state == "pending":
            self.state = "confirmed"

    def _fail(self, key):
        self.state, self.error = "failed", key

    # ------------------------------------------------------------ views
    @property
    def done(self):
        return self.state == "confirmed"

    @property
    def finished_bad(self):
        return self.state in ("rejected", "failed")

    def view(self, seconds_left=None):
        """The `pair` block of status.json (public: the code is shown on screen, never the key)."""
        return {"state": self.state, "code": self.code, "local_confirmed": self.local_ok,
                "authenticated": self.auto, "seconds_left": seconds_left, "error": self.error,
                "peer_confirmed": self.peer_ok, "peer_name": self.peer_name}

    def key_hex(self):
        return self.key.hex() if self.key else None
