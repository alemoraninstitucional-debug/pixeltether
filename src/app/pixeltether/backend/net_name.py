"""Random, kid-friendly device name ("blue123", "foxy42", "mango77").

Generated once on first run and stored in the app's own config dir (PIXELTETHER_CONF_DIR, else
<app>/conf), never in firmware files. It replaces the hostname everywhere the console names itself:
the SSID host part, LAN beacons, peer lists. Shape: a word (3-7 lowercase ASCII letters) followed by
2-3 digits, so it is at most 10 characters (the SSID host part limit). 80 words x 990 numbers gives
about 79 000 names, so two consoles almost never collide.
"""
import os
import re
import secrets

import net_common as nc

COLOURS_AND_FRUITS = (
    "blue", "red", "pink", "green", "gold", "teal", "mint", "lime", "coral", "plum",
    "peach", "mango", "lemon", "melon", "grape", "apple", "berry", "kiwi", "cherry", "banana",
    "orange", "papaya", "guava", "lychee", "olive", "cocoa", "amber", "ruby", "navy", "lilac",
    "violet", "cyan", "ivory", "sunny", "honey", "candy", "cream", "pearl", "sand", "rose",
)
ANIMALS = (
    "foxy", "panda", "koala", "bunny", "puppy", "kitty", "otter", "duck", "frog", "turtle",
    "tiger", "zebra", "lion", "monkey", "parrot", "dolphin", "whale", "seal", "pony", "lamb",
    "goat", "sheep", "robin", "finch", "owl", "bee", "ladybug", "snail", "gecko", "hamster",
    "beaver", "badger", "hedgehog", "llama", "alpaca", "camel", "bison", "moose", "fawn", "penguin",
)
WORDS = tuple(w for w in COLOURS_AND_FRUITS + ANIMALS if len(w) <= 7)
NAME_RE = re.compile(r"^[a-z]{3,7}[0-9]{2,3}$")
FILE = "device_name"
_memo = {}


def conf_dir():
    app = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    return os.environ.get("PIXELTETHER_CONF_DIR") or os.path.join(app, "conf")


def _path():
    return os.path.join(conf_dir(), FILE)


def valid(name):
    return isinstance(name, str) and bool(NAME_RE.fullmatch(name))


def generate(avoid=None):
    while True:
        name = "%s%d" % (secrets.choice(WORDS), secrets.randbelow(990) + 10)   # 10..999
        if name != avoid:
            return name


def _store(name):
    p = _path()
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        tmp = p + ".tmp"
        with open(tmp, "w") as f:
            f.write(name + "\n")
        os.replace(tmp, p)
        nc._chown(p)
        return True
    except OSError:
        return False


def device_name():
    """The stored name; created on first use. If the config dir is read-only the name lives for this
    process only."""
    p = _path()
    try:
        with open(p) as f:
            n = f.read().strip()
        if valid(n):
            _memo[p] = n
            return n
    except OSError:
        pass
    if p in _memo and valid(_memo[p]) and not os.path.exists(p):
        _store(_memo[p])                 # retry persisting
        return _memo[p]
    n = generate()
    _store(n)
    _memo[p] = n
    return n


def new_name():
    n = generate(avoid=device_name())
    _store(n)
    _memo[_path()] = n
    return n


def strip_mac_tail(name):
    """"blue123-ab12" -> ("blue123", "ab12"); anything else -> (name, None)."""
    m = re.fullmatch(r"([a-z]{3,7}[0-9]{2,3})-([0-9a-f]{4})", name or "")
    return (m[1], m[2]) if m else (name, None)
