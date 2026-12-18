"""Wi-Fi country for 5 GHz rooms (v0.8.3, stdlib only).

Why: the console learns its regulatory country from the home access point (country IE) only while it is
connected. Creating a room disconnects the station, the kernel drops that hint and goes back to the world
domain 00, where every 5 GHz channel is no-IR: a 5 GHz room is refused although the country allowed it a
second earlier (field log, RG353V dArkOS: MX -> 00 at `nmcli device disconnect`).

What we do:
  * learn(): while `iw reg get` shows a real country (not 00 / 99) it is remembered per console in the
    app's conf dir (wifi_country.json) with its source ("learned" = from your Wi-Fi network).
  * nearby: the Country element the access points around advertise (`iw dev X scan dump`, else one normal
    scan; works in the world domain, passive scanning is allowed). The majority country of the BSSes seen
    (a tie is no evidence), cached with a timestamp, source "nearby".
  * an optional override (Settings & status > Wi-Fi > Advanced > Wi-Fi country), never prompted.
  * ensure_for_room(): before a 5 GHz room, ONLY when the domain is the world domain, the first known
    country (override, learned, nearby) is set: `iw reg set <CC>` through the broker, journaled ("regdomain", undone at
    room teardown and by the crash recovery: `iw reg set 00`). It waits up to ~2 s for `iw reg get` to show
    it. If the kernel / driver ignores it the room uses 2.4 GHz with a precise reason ("ignored").
Never sets a country nobody chose and that was not learned from the user's own network; never DFS / radar /
no-IR channels (broker.band5_room decides the channels)."""
import json
import os
import re
import time

import broker
import net_common as nc
import net_name
import ptlog

FILE = "wifi_country.json"
WORLD = broker.WORLD_COUNTRIES
CC_RE = re.compile(r"^[A-Z]{2}$")


def _path():
    return os.path.join(net_name.conf_dir(), FILE)


def load():
    try:
        with open(_path()) as f:
            d = json.load(f)
    except (OSError, ValueError):
        return {}
    if not isinstance(d, dict):
        return {}
    out = {}
    for k in ("manual", "learned", "nearby"):
        v = d.get(k)
        if isinstance(v, str) and CC_RE.fullmatch(v) and v not in WORLD:
            out[k] = v
    for k in ("learned_at", "nearby_at", "nearby_votes"):
        if isinstance(d.get(k), int):
            out[k] = d[k]
    return out


NEARBY_MAX_AGE = 7 * 86400          # a cached nearby country older than this is not used (the console travels)


def majority(counts):
    """(country, votes) when one country has strictly more BSSes than any other; (None, 0) otherwise: a tie
    or nothing is no evidence, and no country is ever picked arbitrarily."""
    if not counts:
        return None, 0
    ranked = sorted(counts.items(), key=lambda kv: -kv[1])
    if len(ranked) > 1 and ranked[1][1] == ranked[0][1]:
        return None, 0
    return ranked[0]


def refresh_nearby(iface, active=False, log=None):
    """Country from the access points around iface; cached (wifi_country.json) when found. Never raises."""
    log = log or ptlog.log
    if not iface:
        return None
    try:
        r = broker.nearby_countries(iface, active)
    except Exception as e:
        log("wifi country: nearby networks not read (%s)" % e)
        return None
    cc, votes = majority(r.get("counts") or {})
    log("wifi country: nearby networks (%s on %s): %d BSS, countries %s -> %s" % (
        r.get("how"), iface, r.get("bss") or 0, r.get("counts") or {}, cc or "none"))
    if cc:
        d = load()
        d.update(nearby=cc, nearby_at=int(time.time()), nearby_votes=int(votes))
        _save(d)
    return cc


def _save(d):
    p = _path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w") as f:
            json.dump(d, f)
        os.replace(tmp, p)
        nc._chown(p)
        return True
    except OSError as e:
        ptlog.log("wifi country: could not save (%s)" % e)
        return False


def chosen(d=None):
    """(country, source) for a room, in order: the optional override, the country learned while connected to
    the user's network, the majority country of the networks nearby (cached, at most NEARBY_MAX_AGE old).
    (None, None) when there is no evidence: then rooms use 2.4 GHz."""
    d = load() if d is None else d
    if d.get("manual"):
        return d["manual"], "manual"
    if d.get("learned"):
        return d["learned"], "learned"
    if d.get("nearby") and time.time() - d.get("nearby_at", 0) <= NEARBY_MAX_AGE:
        return d["nearby"], "nearby"
    return None, None


def info(current=True):
    d = load()
    cc, src = chosen(d)
    out = {"mode": "manual" if d.get("manual") else "auto", "manual": d.get("manual"),
           "learned": d.get("learned"), "learned_at": d.get("learned_at"), "nearby": d.get("nearby"),
           "nearby_at": d.get("nearby_at"), "country": cc, "source": src}
    if current:
        try:
            out["current"] = broker.reg_country()
        except broker.BrokerError:
            out["current"] = None
    return out


def _our_hint_active():
    """A room of ours set the domain (journal "regdomain" not undone yet): what iw shows is not learned."""
    ops = nc.read_json(nc.spath("journal.json"), []) or []
    return any(isinstance(o, dict) and o.get("op") == "regdomain" for o in ops)


def learn(log=None, reg_text=None):
    """Remember the current country when it is a real one (from the user's own network / system). Never
    raises. Returns the country or None."""
    log = log or ptlog.log
    try:
        cc = broker.reg_country(reg_text)
        if not cc or cc in WORLD or not CC_RE.fullmatch(cc) or _our_hint_active():
            return None
        d = load()
        if d.get("learned") != cc:
            d["learned"], d["learned_at"] = cc, int(time.time())
            if _save(d):
                log("wifi country: learned %s from the Wi-Fi network (iw reg get)" % cc)
        return cc
    except Exception as e:                     # never fail the caller (app start, Diagnostics, link)
        log("wifi country: learn skipped (%s)" % e)
        return None


def set_manual(cc, log=None):
    """cc: two capital letters, or None = Automatic (learned)."""
    log = log or ptlog.log
    if cc is not None and (not isinstance(cc, str) or not CC_RE.fullmatch(cc) or cc in WORLD):
        raise ValueError("bad country")
    d = load()
    if cc:
        d["manual"] = cc
    else:
        d.pop("manual", None)
    _save(d)
    log("wifi country: set by the user to %s" % (cc or "Automatic (learned %s)" % (d.get("learned") or "none")))
    return info()


def phy_of(iface):
    try:
        for d in broker.iw_dev_phys():
            if d["name"] == iface:
                return d["phy"]
    except broker.BrokerError:
        pass
    return None


def ensure_for_room(journal, phy=None, log=None, wait=2.0, sleep=time.sleep, clock=time.monotonic,
                    scan_iface=None):
    """Before a 5 GHz room: put the country back when the domain fell to the world domain. scan_iface: the
    station interface, scanned for the nearby networks' country when nothing else is known.
    {"before", "after", "country", "source", "applied", "reason": None | "unknown" | "world" | "ignored",
     "detail"}."""
    log = log or ptlog.log
    before = broker.reg_country(phy=phy)
    cc, src = chosen()
    if before in WORLD and not cc and scan_iface:
        refresh_nearby(scan_iface, active=True, log=log)
        cc, src = chosen()
    res = {"before": before, "after": before, "country": cc, "source": src, "applied": False, "reason": None,
           "detail": ""}
    if before is None:
        res["reason"], res["detail"] = "unknown", "iw reg get failed"
    elif before not in WORLD:
        res["source"] = "current"
    elif not cc:
        res["reason"], res["detail"] = "world", "no country: not learned, no nearby network advertises one"
    else:
        journal.add("regdomain", prev="00", country=cc)
        rc, out = broker.reg_set(cc)
        after, end = before, clock() + wait
        while True:
            after = broker.reg_country(phy=phy)
            if after == cc or clock() >= end:
                break
            sleep(0.2)
        res["after"] = after
        if after == cc:
            res["applied"] = True
        else:
            res["reason"] = "ignored"
            res["detail"] = ("iw reg set rc %d%s; still %s (kernels before 4.15 need crda / a regulatory "
                             "database; self-managed drivers keep their own)" % (rc, (": " + out.strip()[:60])
                                                                                 if out and out.strip() else "",
                                                                                 after))
    log("wifi country: regdomain before %s, country %s (source %s), %s, after %s%s"
        % (before, cc or "-", src or "-", "set" if res["applied"] or res["reason"] == "ignored" else "not set",
           res["after"], (" [%s: %s]" % (res["reason"], res["detail"])) if res["reason"] else ""))
    return res


def room_reason(fix, info5):
    """Why a 5 GHz room is not possible, combining the country step and the channel check (None = possible).
    no_country: back in the world domain and no evidence of the country (not learned, no nearby network
    advertises one); ignored: the country did not take effect (domain or the driver's channel flags);
    region / no_5ghz / unknown: from band5_room."""
    if info5.get("ok"):
        return None
    if fix.get("reason") in ("ignored", "unknown"):
        return fix["reason"]
    if fix.get("applied") and info5.get("reason") in ("world", "region"):
        return "ignored"
    if info5.get("reason") == "world":
        return "no_country"
    return info5.get("reason") or "unknown"


def band_check(log=None):
    """Settings & status: can this console create a 5 GHz room? Never sets the domain. Checks the wiphy
    that will host the room. The option is refused ONLY when the hardware cannot (no 5 GHz / no AP mode) or
    iw cannot be read: in the world domain the answer is ok with "pending_country" (override, learned or the
    nearby networks' country; None = the room looks for nearby networks and else uses 2.4 GHz)."""
    import net_wfd
    log = log or ptlog.log
    learn(log)
    try:
        iface, mode, base = net_wfd.room_iface()
    except Exception as e:                     # detectors must never break Diagnostics
        iface, mode, base = None, None, None
        log("wifi band check: no room interface (%s)" % e)
    phy = phy_of(iface) if iface else None
    res = dict(broker.band5_room(phy=phy))
    assoc = None
    if base:
        try:
            assoc = bool(broker.link_info(base).get("freq_mhz"))
        except broker.BrokerError:
            assoc = None
    cc, src = chosen()
    if res.get("reason") == "world" and not cc and base:
        refresh_nearby(base, active=False, log=log)            # cached scan results only: cheap, read-only
        cc, src = chosen()
    if res.get("reason") == "world" and res.get("radio_channels"):
        res.update(ok=True, reason=None, channels=list(res["radio_channels"]), pending_country=cc,
                   pending_source=src)
    res.update(iface=iface, backend=mode, assoc=assoc, wifi_country=info(current=False))
    log("wifi band check: room on %s (%s, backend %s); station %s %s; regdomain %s; country %s (%s); "
        "result %s%s; %s" % (iface or "?", phy or "phy ?", mode or "-", base or "?",
                             {True: "connected", False: "not connected", None: "unknown"}[assoc],
                             res.get("country"), cc or "-", src or "none",
                             "ok" if res.get("ok") else res.get("reason"),
                             " (will set %s)" % cc if res.get("pending_country") else "", res.get("detail")))
    return res
