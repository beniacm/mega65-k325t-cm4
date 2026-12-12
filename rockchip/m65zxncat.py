#!/usr/bin/env python3
"""m65zxncat.py -- the catalogue behind the zxdb-dl app's API host: the local folder (m65zxnlib) and online
catalogues, merged into the app's own page format.  Standard library only; m65esp.py --library uses it.

The app (zxdb-dl) sends  GET /v2/?s=<term>[&p=<page>]  and  GET /v2/get/<id>  (sometimes as POSTs) to
API_HOST port 80; its .http client loads a search page into one 8 KB bank, shows at most 9 lines of a
page (a 10th line is never shown, the next page is offered only after 9), and compares the size in the
line with the bytes it received (4 retries, then "Failed").  So a page here is PAGE = 9 lines and every
listed size is the exact size of the bytes served.

Sources, in the order of --sources / M65_ZXN_LIBRARY_SOURCES (default DEFAULT_SOURCES):
    local  the folder (m65zxnlib.Library), ids 900000-999999
    zxdb   the ZXDB database through the ZXInfo API (ZXINFO_API); files from ZXDB_FILE_HOSTS (two mirrors)
    zxart  ZX-Art (ZXART_API)
    pouet  Pouet (POUET_API), files from the scene archives SCENE_HOSTS          (off by default)
    remy   the app's own online service (API_HOST), its ids passed through      (off by default)
Rights (fixed, not configurable): ZXDB entries only with availability "Available" or "Never released -
recovered", files only from its public trees (/pub/, /zxdb/; never /denied/); a ZX-Art production that
carries a ZXDB id follows ZXDB's availability (denied or unknown = left out), otherwise its own legal
status (forbidden, forbiddenzxart, insales, unreleased, mia = left out; allowedzxart counts as allowed);
the app's own service: lines of files ZXDB marks denied are dropped.
Entries the Next cannot take are not listed: online files above max_size (default MAX_SIZE, the largest
size proven with the app), no loadable file (.tap .tzx .z80 .sna .snx .nex .dsk .trd .scl), archives
other than zip.  Duplicates across sources (title + year, cross ids, same size + format + year) are
listed once, from the earliest source.  zxdb-dl ids: ID_RANGES.

Network manners: User-Agent UA; at least MIN_INTERVAL between two requests to one host (Pouet's API
POUET_INTERVAL); a host answering 403 / 429 is left alone (Retry-After, else 15 min); sizes of zipped
files come from the zip's central directory (an 8 KB range request), probed in parallel across the two
ZXDB mirrors.  Caches: HTTP replies in RAM (bounded), ids and probed sizes in RAM and, with a state
directory (m65esp default /dev/shm/m65zxncat, RAM), in one small JSON file there.  Downloaded archives
are untrusted: read in memory, one member unpacked after a size check, never written or executed here.

PC check:  python3 m65zxncat.py search TERM [PAGE] [--sources local,zxdb,zxart] [--library DIR]
           python3 m65zxncat.py get ID OUTFILE [...]
Test:      python3 test_m65zxncat.py      (offline; live check: m65zxncat_live.py, network)
Derived from a prototype of the author's.
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import concurrent.futures
import html
import http.client
import io
import json
import os
import re
import struct
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass, field

# ---- every host name this program contacts or intercepts (and nothing else in this repository) ----------
API_HOST = "zxdb.remysharp.com"                      # the app's API host (intercepted; source "remy")
ZXINFO_API = "https://api.zxinfo.dk/v5"
ZXDB_FILE_HOSTS = ("https://spectrumcomputing.co.uk", "https://zxinfo.dk/media")
ZXART_API = "https://zxart.ee/api"
POUET_API = "https://api.pouet.net/v1"
SCENE_HOSTS = ("files.zxdemo.org", "files.scene.org", "zxart.ee", "ftp.untergrund.net", "ftp.scene.org")
SCENE_ORG_GET = ("files.scene.org", "https://files.scene.org/get")   # its /view/ pages -> the file itself
API_PORT = 80

UA = "m65zxncat/1.0 (catalogue bridge for a retro computer core)"
PAGE = 9                         # lines the app shows on one page
DEFAULT_SOURCES = ("local", "zxdb", "zxart")
ALL_SOURCES = ("local", "zxdb", "zxart", "pouet", "remy")
MAX_SIZE = 160 * 1024            # largest file proven with the app (about 157 KB): bigger ones are not listed
MAX_TITLE = 60                   # one page stays far below the app's 8 KB bank
MIN_INTERVAL = 1.0
POUET_INTERVAL = 4.5
TIMEOUT = 10
PROBE_WORKERS = 4
MAX_UNPACKED = 4 * 1024 * 1024   # zip bombs (untrusted archives)
MAX_DOWNLOAD = 8 * 1024 * 1024
SESSION_SECONDS = 600
MAX_SESSIONS = 32

ID_RANGES = {
    "remy":  (1, 199999),        # the app's own service: its ids pass through
    "zxdb":  (200000, 299999),   # 200000 + ZXDB entry id (software ids < 100000)
    "pouet": (300000, 499999),   # 300000 + Pouet prod id
    "zxart": (500000, 899999),   # 500000 + ZX-Art prod id mod 400000, probed
    "local": (900000, 999999),   # m65zxnlib.LOCAL_ID_BASE ..
}

EXT_RANK = [".tap", ".tzx", ".z80", ".sna", ".snx", ".nex", ".dsk", ".trd", ".scl"]
ZX_MACHINE_WORDS = ("ZX-Spectrum", "Pentagon", "Scorpion", "ATM", "ZX-Evolution", "ZX-UNO",
                    "Timex TC2048", "Timex Tx2068", "Baltic")
NEXT_MACHINE = "ZX-Spectrum" + " Next"   # ZXInfo's machine type value for the Next (an API value)
ZXINFO_MACHINES = ["ZXSPECTRUM", "PENTAGON", NEXT_MACHINE, "ATM", "ZX-Evolution", "Timex TC2048",
                   "Timex Tx2068"]
ZXDB_OK = ("Available", "Never released - recovered")
ZXDB_FILE_TYPES = ("Tape image", "Snapshot image", "Disk image", "BUGFIX tape image", "Archive file")
ZXART_DENY = {"forbidden", "forbiddenzxart", "insales", "unreleased", "mia"}
ZXART_BAD_RELEASE = {"mia", "corrupted", "incomplete"}
ZXART_RELEASE_RANK = ["original", "rerelease", "unknown", "bugfix", "localization", "adaptation", "mod",
                      "demoversion", "crack", "compilation"]
POUET_PLATFORMS = ("82", "156")          # Pouet platform ids of the machine family (156 = enhanced models)


class SourceError(Exception):
    pass


# ---- utilities -------------------------------------------------------------------------------------------
def norm(text):
    return re.sub(r"[^a-z0-9]+", " ", str(text).lower()).strip()


def dedup_key(title, year):
    t = re.sub(r"^(the|a|an) ", "", norm(title))
    return t, (str(year)[:4] if year and str(year)[:4].isdigit() else "?")


def safe_filename(title, ext):
    stem = re.sub(r"[^A-Za-z0-9()!_.-]+", "", title.replace(" ", ""))[:48] or "file"
    return stem + ext.lower()


def ext_of(name):
    return os.path.splitext(name.rstrip("/"))[1].lower()


def ext_rank(name):
    e = ext_of(name)
    return EXT_RANK.index(e) if e in EXT_RANK else None


def pick_best(names_sizes):
    """[(name, size)] -> the best (name, size) for the Next, or None"""
    ok = [(n, s) for n, s in names_sizes if ext_rank(n) is not None and not n.endswith("/")]
    if not ok:
        return None
    return min(ok, key=lambda ns: (ext_rank(ns[0]), len(os.path.basename(ns[0])), ns[0].lower()))


def words_match(words, title):
    """every typed word starts a word of the title ("rain" finds "Rain", not "Brain")"""
    t = " " + norm(title)
    return all(" " + w in t for w in words)


def clean_url(url):
    """percent-encode spaces etc. in a URL taken from an API"""
    u = urllib.parse.urlsplit(url.strip())
    path = urllib.parse.quote(urllib.parse.unquote(u.path), safe="/:@!$&'()*+,;=-._~")
    return urllib.parse.urlunsplit((u.scheme, u.netloc, path, u.query, ""))


def machine_code(text):
    """machine description -> the app's field 7: N Next, 1 128K, 4 48K, ? unknown"""
    v = str(text or "").lower()
    if "next" in v:
        return "N"
    if re.search(r"128|\+2|\+3|pentagon|scorpion|atm|trdos|evolution", v):
        return "1"
    if re.search(r"48|16", v):
        return "4"
    return "?"


def zip_members_from_tail(tail, total):
    """[(name, uncompressed size)] of a zip of `total` bytes from its last len(tail) bytes; ValueError
    'need N' when the central directory starts before the tail"""
    i = tail.rfind(b"PK\x05\x06")
    if i < 0 or len(tail) - i < 22:
        raise ValueError("no end of central directory")
    (_, _, _, _, count, _cd_size, cd_off, _) = struct.unpack("<IHHHHIIH", tail[i:i + 22])
    start = total - len(tail)
    if cd_off == 0xFFFFFFFF:
        raise ValueError("zip64 not supported")
    if cd_off < start:
        raise ValueError(f"need {total - cd_off}")
    p = cd_off - start
    out = []
    for _ in range(count):
        if tail[p:p + 4] != b"PK\x01\x02":
            raise ValueError("bad central directory")
        (_csize, usize, nlen, xlen, clen) = struct.unpack("<IIHHH", tail[p + 20:p + 34])
        flags = struct.unpack("<H", tail[p + 8:p + 10])[0]
        raw = tail[p + 46:p + 46 + nlen]
        out.append((raw.decode("utf-8" if flags & 0x800 else "cp437", "replace"), usize))
        p += 46 + nlen + xlen + clen
    return out


def unpack_best(data, want=None):
    """untrusted archive bytes -> (member name, bytes); a plain file passes through.  One member is read,
    in memory, after a size check; nothing is written or executed."""
    if data[:4] != b"PK\x03\x04":
        return None, data
    try:
        with zipfile.ZipFile(io.BytesIO(data)) as z:
            infos = [i for i in z.infolist() if not i.is_dir()]
            if want is not None:
                pick = (next((i for i in infos if i.filename == want), None)
                        or next((i for i in infos if os.path.basename(i.filename) == want), None)
                        or next((i for i in infos if os.path.basename(i.filename).lower() == want.lower()), None))
            else:
                best = pick_best([(i.filename, i.file_size) for i in infos])
                pick = next((i for i in infos if best and i.filename == best[0]), None)
            if pick is None:
                raise SourceError("no loadable file in the archive")
            if pick.file_size > MAX_UNPACKED:
                raise SourceError(f"member too large ({pick.file_size} bytes)")
            with z.open(pick) as f:
                body = f.read(MAX_UNPACKED + 1)
    except (zipfile.BadZipFile, OSError, RuntimeError, NotImplementedError) as e:
        raise SourceError(f"archive: {e}") from None
    if len(body) > MAX_UNPACKED:
        raise SourceError("member larger than declared")
    return pick.filename, body


# ---- caches ----------------------------------------------------------------------------------------------
class MemoryCache:
    """bounded LRU of HTTP replies, RAM only"""

    def __init__(self, max_bytes=16 * 1024 * 1024):
        self.max_bytes, self.data, self.total, self.lock = max_bytes, {}, 0, threading.Lock()

    def get(self, key):
        with self.lock:
            v = self.data.pop(key, None)
            if v is not None:
                self.data[key] = v
            return v

    def put(self, key, value):
        with self.lock:
            old = self.data.pop(key, None)
            self.total -= len(old) if old is not None else 0
            self.data[key] = value
            self.total += len(value)
            while self.total > self.max_bytes and len(self.data) > 1:
                k = next(iter(self.data))
                self.total -= len(self.data.pop(k))


class State:
    """ids and probed sizes: RAM, plus one JSON file in `directory` when given (meant for RAM: /dev/shm)"""

    def __init__(self, directory=None):
        self.path = os.path.join(directory, "state.json") if directory else None
        self.lock = threading.Lock()
        self.ids, self.sizes, self.dirty = {}, {}, False
        if self.path:
            try:
                with open(self.path) as f:
                    d = json.load(f)
                self.ids = {str(k): int(v) for k, v in (d.get("ids") or {}).items()}
                self.sizes = {str(k): list(v) for k, v in (d.get("sizes") or {}).items()}
            except (OSError, ValueError, AttributeError, TypeError):
                pass

    def size(self, key):
        with self.lock:
            return self.sizes.get(key)

    def set_size(self, key, value):
        with self.lock:
            self.sizes[key] = list(value)
            self.dirty = True

    def save(self):
        with self.lock:
            if not (self.path and self.dirty):
                return
            data = json.dumps({"ids": self.ids, "sizes": self.sizes})
            self.dirty = False
        try:
            os.makedirs(os.path.dirname(self.path), exist_ok=True)
            tmp = self.path + ".tmp"
            with open(tmp, "w") as f:
                f.write(data)
            os.replace(tmp, self.path)
        except OSError:
            pass


# ---- HTTP ------------------------------------------------------------------------------------------------
def urllib_fetch(url, headers, timeout):
    """the default transport -> (status, lower-case headers, body)"""
    req = urllib.request.Request(url, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return r.status, {k.lower(): v for k, v in r.headers.items()}, r.read(MAX_DOWNLOAD + 1)
    except urllib.error.HTTPError as e:
        return e.code, {k.lower(): v for k, v in (e.headers or {}).items()}, b""


class Http:
    """polite client: UA, >= min_interval between requests to one host, 403/429 = host left alone"""

    def __init__(self, cache=None, fetch=urllib_fetch, min_interval=MIN_INTERVAL, timeout=TIMEOUT,
                 block_seconds=900, ua=UA, intervals=None):
        self.cache = cache if cache is not None else MemoryCache()
        self.fetch_raw, self.min_interval, self.timeout = fetch, min_interval, timeout
        self.block_seconds, self.ua = block_seconds, ua
        self.intervals = dict(intervals or {})
        self.last, self.blocked, self.lock = {}, {}, threading.Lock()
        self.log = []                                   # (host, status), the last 200

    def _wait(self, host):
        with self.lock:
            if self.blocked.get(host, 0) > time.monotonic():
                raise SourceError(f"{host} stopped after 403/429")
            gap = self.intervals.get(host, self.min_interval)
            delay = self.last.get(host, -1e9) + gap - time.monotonic()
            self.last[host] = time.monotonic() + max(0.0, delay)
        if delay > 0:
            time.sleep(delay)

    def get(self, url, tail=None, cache=True):
        """GET url (or its last `tail` bytes) -> (body, total size)"""
        url = clean_url(url)
        key = f"{url}|tail={tail}"
        if cache:
            hit = self.cache.get(key)
            if hit is not None:
                total = int.from_bytes(hit[:8], "big")
                return hit[8:], (total or None)
        host = urllib.parse.urlsplit(url).hostname or ""
        self._wait(host)
        headers = {"User-Agent": self.ua}
        if tail:
            headers["Range"] = f"bytes=-{tail}"
        try:
            status, hdrs, body = self.fetch_raw(url, headers, self.timeout)
        except (OSError, ValueError, http.client.HTTPException) as e:
            self._note(host, "error")
            raise SourceError(f"{host}: {e}") from None
        self._note(host, status)
        if status in (403, 429):
            ra = hdrs.get("retry-after", "")
            with self.lock:
                self.blocked[host] = time.monotonic() + max(int(ra) if ra.isdigit() else self.block_seconds, 60)
            raise SourceError(f"{host} answered {status}; stopped")
        if status not in (200, 206):
            raise SourceError(f"{host} answered {status}")
        if len(body) > MAX_DOWNLOAD:
            raise SourceError(f"{host}: more than {MAX_DOWNLOAD} bytes")
        total = len(body)
        if status == 206:
            m = re.search(r"/(\d+)$", hdrs.get("content-range", ""))
            total = int(m.group(1)) if m else None
        if cache:
            self.cache.put(key, (total or 0).to_bytes(8, "big") + body)
        return body, total

    def _note(self, host, status):
        with self.lock:
            self.log.append((host, status))
            del self.log[:-200]

    def json(self, url):
        body, _ = self.get(url)
        try:
            return json.loads(body.decode("utf-8", "replace"))
        except ValueError:
            raise SourceError(f"bad JSON from {urllib.parse.urlsplit(url).hostname}") from None

    def zip_listing(self, url, tail=8192):
        """[(name, size)] of a remote zip from its tail (1-2 range requests)"""
        body, total = self.get(url, tail=tail)
        if total is None:
            raise SourceError("no size in the range reply")
        try:
            return zip_members_from_tail(body, total)
        except ValueError as e:
            m = re.match(r"need (\d+)", str(e))
            if not m or int(m.group(1)) > 1024 * 1024:
                raise SourceError(f"zip listing: {e}") from None
            body, total = self.get(url, tail=int(m.group(1)) + 64)
            try:
                return zip_members_from_tail(body, total)
            except ValueError as e2:
                raise SourceError(f"zip listing: {e2}") from None


# ---- entries and sources ---------------------------------------------------------------------------------
@dataclass
class Entry:
    source: str
    native: int                  # stable id inside the source
    title: str
    year: str = "?"
    machine: str = "?"
    kind: str = "game"           # game / demo / other
    size: int | None = None      # exact bytes the app receives
    ext: str = ""
    url: str = ""                # archive or file URL (ZXDB: its path)
    inner: str | None = None     # zip member served
    group: str = ""
    refs: dict = field(default_factory=dict)   # cross ids {"zxdb": 3012, "pouet": 2120}
    id: int | None = None        # the app's id
    fname: str | None = None     # save name when the source gives one (local, remy)

    @property
    def save_name(self):
        return self.fname or safe_filename(self.title, self.ext)


class Source:
    name = "?"
    page_size = 25

    def search(self, words, page):
        """-> (entries, more pages); words: normalised lower-case words"""
        raise NotImplementedError

    def complete(self, entry, slot=0):
        """fill entry.size / inner when unknown (may make requests); slot spreads probes over mirrors"""
        return entry.size is not None

    def fetch(self, entry):
        """-> (bytes, save name)"""
        raise NotImplementedError

    def lookup(self, native):
        """an Entry from its native id (an id from before a restart) or None"""
        return None


class LocalSource(Source):
    """the folder (m65zxnlib.Library): all matches on page 0, sizes known"""
    name = "local"

    def __init__(self, library):
        self.library = library

    def _entry(self, e):
        return Entry("local", e["id"], e["title"], e["year"], e["machine"], "game", e["size"],
                     ext_of(e["file"]), id=e["id"], fname=e["file"])

    def search(self, words, page):
        if page > 0:
            return [], False
        return [self._entry(e) for e in self.library.local_matches(" ".join(words))], False

    def fetch(self, entry):
        data = self.library.get_local(entry.native)
        if data is None:
            raise SourceError("no such local file")
        return data, entry.save_name

    def lookup(self, native):
        self.library.scan()
        e = self.library.by_id.get(native)
        return self._entry(e) if e else None


class ZxdbSource(Source):
    name = "zxdb"

    def __init__(self, http, state=None, page_size=25):
        self.http, self.page_size = http, page_size
        self.state = state if state is not None else State()
        self.status = {}             # entry id -> availability text
        self.denied_files = set()    # file names of denied entries (for the app's own service)

    def _query(self, words, page):
        q = urllib.parse.quote(" ".join(words))
        params = [("mode", "compact"), ("size", str(self.page_size)), ("offset", str(page)),
                  ("contenttype", "SOFTWARE"), ("sort", "rel_desc")]
        params += [("machinetype", m) for m in ZXINFO_MACHINES]
        return f"{ZXINFO_API}/search/titles/{q}?" + urllib.parse.urlencode(params)

    def _entry(self, eid, s):
        avail = s.get("availability") or ""
        self.status[eid] = avail
        files = [f for r in s.get("releases") or [] for f in r.get("files") or []]
        if avail not in ZXDB_OK:
            if "denied" in avail.lower():
                for f in files:
                    self.denied_files.add(_zxdb_inner_name(f.get("path") or ""))
            return None
        mt = s.get("machineType") or ""
        if eid >= 100000 or (mt and not any(w in mt for w in ZX_MACHINE_WORDS)):
            return None
        cand = [f for f in files if zxdb_file_ok(f)]
        if not cand:
            return None
        best = min(cand, key=lambda f: (_zxdb_rank(f["path"]), f.get("origin") is None,
                                       "(" in os.path.basename(f["path"]), f["path"]))
        genre = s.get("genreType") or ""
        kind = "demo" if genre in ("Demoscene", "Tech Demo") else ("game" if "Game" in genre else "other")
        group = ", ".join(p.get("name") or "" for p in s.get("publishers") or [] if isinstance(p, dict))
        return Entry("zxdb", eid, s.get("title") or "?", str(s.get("originalYearOfRelease") or "?"),
                     machine_code(mt), kind, None, ext_of(_zxdb_inner_name(best["path"])), best["path"],
                     None, group, {"zxdb": eid})

    def search(self, words, page):
        d = self.http.json(self._query(words, page))
        hits = (d.get("hits") or {}).get("hits") or []
        total = ((d.get("hits") or {}).get("total") or {}).get("value", 0)
        out = []
        for h in hits:
            try:
                e = self._entry(int(h["_id"]), h.get("_source") or {})
            except (KeyError, TypeError, ValueError, AttributeError):
                continue                 # one odd record does not drop the page
            if e and words_match(words, e.title):
                out.append(e)
        return out, (page + 1) * self.page_size < total

    def availability(self, eid):
        """ZXDB availability of an entry id (cached; one request when unseen) or None"""
        if eid not in self.status:
            try:
                d = self.http.json(f"{ZXINFO_API}/entries/{eid:07d}?mode=tiny")
                self.status[eid] = (d.get("_source", d) or {}).get("availability") or ""
            except (SourceError, AttributeError):
                return None
        return self.status[eid]

    @staticmethod
    def _urls(path, slot=0):
        if path.startswith("/denied/") or not path.startswith(("/pub/", "/zxdb/")):
            return []
        hosts = list(ZXDB_FILE_HOSTS[slot % len(ZXDB_FILE_HOSTS):]) + list(ZXDB_FILE_HOSTS[:slot % len(ZXDB_FILE_HOSTS)])
        return [h + urllib.parse.quote(path) for h in hosts]

    def complete(self, entry, slot=0):
        if entry.size is not None:
            return True
        known = self.state.size("zxdb:" + entry.url)
        if known:
            entry.inner, entry.size, entry.ext = known[0], int(known[1]), known[2]
            return True
        for url in self._urls(entry.url, slot):
            try:
                if entry.url.lower().endswith(".zip"):
                    best = pick_best(self.http.zip_listing(url))
                    if not best:
                        return False
                    entry.inner, entry.size, entry.ext = best[0], best[1], ext_of(best[0])
                else:
                    body, _ = self.http.get(url)
                    entry.size = len(body)
                self.state.set_size("zxdb:" + entry.url, (entry.inner, entry.size, entry.ext))
                return True
            except SourceError:
                continue
        return False

    def fetch(self, entry):
        if self.status.get(entry.native) not in ZXDB_OK:
            raise SourceError("not available in ZXDB")
        last = None
        for url in self._urls(entry.url):
            try:
                body, _ = self.http.get(url, cache=False)
                _, data = unpack_best(body, entry.inner)
                return data, entry.save_name
            except SourceError as e:
                last = e
        raise last or SourceError("no file host")

    def lookup(self, native):
        try:
            d = self.http.json(f"{ZXINFO_API}/entries/{native:07d}?mode=compact")
            e = self._entry(native, d.get("_source", d) or {})
        except (SourceError, AttributeError, TypeError, KeyError):
            return None
        return e if e and self.complete(e) else None


def _zxdb_inner_name(path):
    """'/pub/.../Game.tap.zip' -> 'Game.tap' (ZXDB names a zip after its content)"""
    base = os.path.basename(path)
    return base[:-4] if base.lower().endswith(".zip") else base


def zxdb_file_ok(f):
    """a ZXDB release file the Next can use (public path, known type); plain "Archive file" zips are
    checked by the size probe"""
    p = f.get("path") or ""
    if f.get("type") not in ZXDB_FILE_TYPES or not p.startswith(("/pub/", "/zxdb/")):
        return False
    if ext_rank(_zxdb_inner_name(p)) is not None:
        return True
    return f.get("type") == "Archive file" and p.lower().endswith(".zip")


def _zxdb_rank(path):
    r = ext_rank(_zxdb_inner_name(path))
    return len(EXT_RANK) if r is None else r


class ZxartSource(Source):
    name = "zxart"

    def __init__(self, http, zxdb_status=None, page_size=25):
        """zxdb_status(entry id) -> ZXDB availability text or None (unknown)"""
        self.http, self.page_size, self.zxdb_status = http, page_size, zxdb_status

    def _allowed(self, prod):
        ids = prod.get("importIds") or {}
        zid = ids.get("zxdb") or ids.get("sc")
        if zid and str(zid).isdigit():
            if self.zxdb_status is None:
                return False                     # ZXDB cannot be asked: left out
            return self.zxdb_status(int(zid)) in ZXDB_OK      # denied / unknown in ZXDB: left out
        return (prod.get("legalStatus") or "unknown") not in ZXART_DENY

    def search(self, words, page):
        q = urllib.parse.quote(" ".join(words))
        d = self.http.json(f"{ZXART_API}/export:zxProd/language:eng/start:{page * self.page_size}/"
                           f"limit:{self.page_size}/filter:zxProdSearch={q}")
        prods = (d.get("responseData") or {}).get("zxProd") or []
        total = int(d.get("totalAmount") or 0)
        prods = [p for p in prods if isinstance(p, dict) and words_match(words, html.unescape(p.get("title", "")))]
        allowed = [p for p in prods if self._allowed(p)]
        out = []
        if allowed:
            ids = ",".join(str(p["id"]) for p in allowed)
            rd = self.http.json(f"{ZXART_API}/export:zxRelease/language:eng/filter:zxProdId={ids}")
            rels = (rd.get("responseData") or {}).get("zxRelease") or []
            for p in allowed:
                try:
                    e = self._entry(p, [r for r in rels if r.get("prodId") == p["id"]])
                except (KeyError, TypeError, ValueError, AttributeError):
                    continue
                if e:
                    out.append(e)
        return out, (page + 1) * self.page_size < total

    def _entry(self, p, rels):
        best = None
        for r in rels:
            if r.get("releaseType") in ZXART_BAD_RELEASE or not r.get("file"):
                continue
            pick = _zxart_pick(r)
            if not pick:
                continue
            rt = r.get("releaseType") or "unknown"
            key = (ext_rank(pick[0]), ZXART_RELEASE_RANK.index(rt) if rt in ZXART_RELEASE_RANK else 99, r["id"])
            if best is None or key < best[0]:
                best = (key, r, pick)
        if best is None:
            return None
        _, r, (inner, size, archived) = best
        cats = p.get("categoriesString") or ""
        kind = "demo" if cats.startswith("Demoscene") else ("game" if cats.startswith("Games") else "other")
        hw = " ".join(r.get("hardwareRequired") or []) + " " + " ".join(r.get("releaseFormat") or [])
        refs = {k: int(v) for k, v in (p.get("importIds") or {}).items()
                if k in ("zxdb", "pouet", "dzoo") and str(v).isdigit()}
        return Entry("zxart", int(p["id"]), html.unescape(p.get("title") or "?"), str(p.get("year") or "?"),
                     machine_code(hw), kind, size, ext_of(inner), r["file"], inner if archived else None, "", refs)

    def fetch(self, entry):
        body, _ = self.http.get(entry.url, cache=False)
        _, data = unpack_best(body, entry.inner)
        return data, entry.save_name

    def lookup(self, native):
        try:
            d = self.http.json(f"{ZXART_API}/export:zxProd/language:eng/filter:zxProdId={native}")
            prods = (d.get("responseData") or {}).get("zxProd") or []
            if not prods or not self._allowed(prods[0]):
                return None
            rd = self.http.json(f"{ZXART_API}/export:zxRelease/language:eng/filter:zxProdId={native}")
            return self._entry(prods[0], (rd.get("responseData") or {}).get("zxRelease") or [])
        except (SourceError, KeyError, TypeError, ValueError, AttributeError):
            return None


def _zxart_pick(rel):
    """the best (member name, size, inside a zip) of a ZX-Art release, from its releaseStructure"""
    top = rel.get("releaseStructure") or []
    if not top:
        return None
    root = top[0]
    if root.get("type") == "zip":
        members, todo = [], list(root.get("items") or [])
        while todo:
            c = todo.pop(0)
            if c.get("type") == "folder":
                todo.extend(c.get("items") or [])
            elif c.get("size"):
                members.append((c.get("fileName", ""), c.get("size")))
        best = pick_best(members)
        return (best[0], int(best[1]), True) if best else None
    name = root.get("fileName") or rel.get("fileName") or ""
    if ext_rank(name) is not None and root.get("size"):
        return name, int(root["size"]), False
    return None


class PouetSource(Source):
    name = "pouet"
    page_size = 100              # the API returns at most 100 matches, no paging

    def __init__(self, http):
        self.http = http

    def search(self, words, page):
        if page > 0:
            return [], False
        d = self.http.json(f"{POUET_API}/search/prod/?q={urllib.parse.quote(' '.join(words))}")
        res = d.get("results") or {}
        out = []
        for p in (res.values() if isinstance(res, dict) else res):
            try:
                e = self._entry(p)
            except (KeyError, TypeError, ValueError, AttributeError):
                continue
            if e and words_match(words, e.title):
                out.append(e)
        return out, False

    def _entry(self, p):
        plats = set((p.get("platforms") or {}).keys())
        if not plats & set(POUET_PLATFORMS):
            return None
        url = direct_scene_url(p.get("download") or "")
        if not url:
            return None
        group = ", ".join(g.get("name") or "" for g in p.get("groups") or [])
        return Entry("pouet", int(p["id"]), p.get("name") or "?", (p.get("releaseDate") or "?")[:4],
                     "1" if "156" in plats else "?", "demo", None, "", url, None, group, {"pouet": int(p["id"])})

    def complete(self, entry, slot=0):
        if entry.size is not None:
            return True
        path = urllib.parse.urlsplit(entry.url).path.lower()
        try:
            if path.endswith(".zip"):
                best = pick_best(self.http.zip_listing(entry.url))
                if not best:
                    return False
                entry.inner, entry.size, entry.ext = best[0], best[1], ext_of(best[0])
                return True
            if ext_rank(path) is not None:
                body, _ = self.http.get(entry.url)
                entry.size, entry.ext = len(body), ext_of(path)
                return True
        except SourceError:
            return False
        return False                 # .rar / .7z / unknown: not offered

    def fetch(self, entry):
        body, _ = self.http.get(entry.url, cache=False)
        _, data = unpack_best(body, entry.inner)
        return data, entry.save_name

    def lookup(self, native):
        try:
            d = self.http.json(f"{POUET_API}/prod/?id={native}")
            e = self._entry(d.get("prod") or {})
        except (SourceError, KeyError, TypeError, ValueError, AttributeError):
            return None
        return e if e and self.complete(e) else None


def direct_scene_url(url):
    """a Pouet download link -> the file on a scene archive, or ''"""
    u = urllib.parse.urlsplit(url.strip())
    if u.scheme not in ("http", "https") or u.hostname not in SCENE_HOSTS:
        return ""
    if u.hostname == SCENE_ORG_GET[0] and u.path.startswith("/view/"):
        return SCENE_ORG_GET[1] + u.path[len("/view"):]
    return urllib.parse.urlunsplit(("https", u.hostname, u.path, u.query, ""))


class RemySource(Source):
    """the app's own online service; its ids pass through"""
    name = "remy"
    page_size = 10               # its pages

    def __init__(self, http, denied_files=None, base=None):
        self.http, self.denied_files = http, denied_files
        self.base = base or f"http://{API_HOST}"

    def search(self, words, page):
        body, _ = self.http.get(f"{self.base}/v2/?s={'*'.join(words)}&p={page}")
        lines = [ln for ln in body.decode("latin-1").splitlines() if ln.startswith("^")]
        out = []
        for ln in lines:
            f = ln.split("^")
            if len(f) < 8 or not f[1].isdigit():
                continue
            if self.denied_files is not None and f[3] in self.denied_files:
                continue                 # ZXDB marks it denied now
            out.append(Entry("remy", int(f[1]), f[2], f[6] or "?", f[7] or "?", "game",
                             int(f[4]) if f[4].isdigit() else None, ext_of(f[3]), id=int(f[1]), fname=f[3]))
        return out, len(lines) == self.page_size

    def fetch(self, entry):
        body, _ = self.http.get(f"{self.base}/v2/get/{entry.native}", cache=False)
        return body, entry.save_name


# ---- the merged catalogue --------------------------------------------------------------------------------
class Merger:
    """sources in a fixed order -> the app's pages and downloads"""

    def __init__(self, sources, state=None, max_per_source=60, max_size=MAX_SIZE, log=print,
                 workers=PROBE_WORKERS):
        self.sources = list(sources)
        self.by_name = {s.name: s for s in self.sources}
        self.state = state if state is not None else State()
        self.max_per_source, self.max_size, self.log = max_per_source, max_size, log
        self.sessions = {}
        self.ids = self.state.ids                 # "source:native" -> id (shared with the state file)
        self.rev = {int(v): k for k, v in self.ids.items()}
        self.entries = {}
        self.lock = threading.RLock()
        self.pool = concurrent.futures.ThreadPoolExecutor(max_workers=max(1, workers))

    def assign(self, e):
        if e.source in ("remy", "local"):
            e.id = e.native
            self.entries[e.id] = e
            return e.id
        key = f"{e.source}:{e.native}"
        with self.lock:
            if key not in self.ids:
                lo, hi = ID_RANGES[e.source]
                span = hi - lo + 1
                slot = lo + e.native % span
                while slot in self.rev and self.rev[slot] != key:
                    slot = lo + (slot - lo + 1) % span
                with self.state.lock:
                    self.ids[key] = slot
                    self.state.dirty = True
                self.rev[slot] = key
            e.id = self.ids[key]
            self.entries[e.id] = e
            return e.id

    @staticmethod
    def source_for_id(ident):
        for name, (lo, hi) in ID_RANGES.items():
            if lo <= ident <= hi:
                return name
        return None

    def _session(self, words):
        key = " ".join(words)
        with self.lock:
            now = time.monotonic()
            for k in [k for k, s in self.sessions.items() if now - s["t"] > SESSION_SECONDS]:
                del self.sessions[k]
            while len(self.sessions) >= MAX_SESSIONS:
                del self.sessions[min(self.sessions, key=lambda k: self.sessions[k]["t"])]
            s = self.sessions.get(key)
            if s is None:
                s = {"t": now, "list": [], "src": 0, "page": 0, "taken": 0, "keys": {}, "refs": set(),
                     "sizes": {}, "names": {}, "done": False, "lock": threading.Lock()}
                self.sessions[key] = s
            s["t"] = now
            return s

    @staticmethod
    def _dup(s, e):
        if s["keys"].get(dedup_key(e.title, e.year), e.source) != e.source:
            return True
        return any((name, val) in s["refs"] for name, val in e.refs.items())

    @staticmethod
    def _remember(s, e):
        s["keys"].setdefault(dedup_key(e.title, e.year), e.source)
        for name, val in e.refs.items():
            s["refs"].add((name, val))
        if e.source in ("zxdb", "pouet"):
            s["refs"].add((e.source, e.native))

    def _pull(self, s, words):
        """append the next batch from the current source; False when all are done"""
        while s["src"] < len(self.sources):
            src = self.sources[s["src"]]
            if s["taken"] >= self.max_per_source and src.name != "local":
                s["src"], s["page"], s["taken"] = s["src"] + 1, 0, 0
                continue
            try:
                got, more = src.search(words, s["page"])
            except Exception as e:      # noqa: BLE001 - one source never breaks the others
                self.log(f"catalogue: {src.name} failed: {type(e).__name__}: {e}")
                got, more = [], False
            s["page"] += 1
            for e in got:
                if self._dup(s, e):
                    continue
                self._remember(s, e)
                s["list"].append(e)
                s["taken"] += 1
            if not more:
                s["src"], s["page"], s["taken"] = s["src"] + 1, 0, 0
            if got or not more:
                return True
        s["done"] = True
        return False

    def search(self, term, page):
        """one page of the app (0-based) -> up to PAGE entries with exact sizes and ids"""
        words = norm(term.replace("*", " ")).split()
        if not words:
            return []
        s = self._session(words)
        start, end = page * PAGE, page * PAGE + PAGE
        with s["lock"]:
            while True:
                while len(s["list"]) < end and not s["done"]:
                    self._pull(s, words)
                window = s["list"][start:end]
                ready = list(self.pool.map(self._ready, window, range(len(window))))
                bad = [e for e, ok in zip(window, ready) if not ok or self._same_file(s, e)]
                if not bad:
                    break
                for e in bad:
                    s["list"].remove(e)
            for e in window:
                self.assign(e)
                self._unique_name(s, e)
        self.state.save()
        return window

    @staticmethod
    def _unique_name(s, e):
        """one save name per entry in a search ("Manic Miner 2" and "Manic Miner #2" are two files)"""
        key = (e.source, e.native)
        if s["names"].setdefault(e.save_name.lower(), key) != key:
            stem, ext = os.path.splitext(e.save_name)
            e.fname = f"{stem[:40]}{e.id}{ext}"
            s["names"][e.fname.lower()] = key

    @staticmethod
    def _same_file(s, e):
        """same year, format and size as a file of an earlier source: a duplicate under another title"""
        first = s["sizes"].setdefault((e.size, e.ext, e.year), (e.source, e.native))
        return first != (e.source, e.native) and first[0] != e.source

    def _ready(self, e, slot=0):
        try:
            ok = self.by_name[e.source].complete(e, slot)
        except Exception as err:        # noqa: BLE001
            self.log(f"catalogue: {e.source} size probe failed: {type(err).__name__}: {err}")
            return False
        if not ok or e.size is None or ext_rank("x" + e.ext) is None and e.source != "local":
            return False
        if e.source != "local" and self.max_size and e.size > self.max_size:
            return False
        return True

    @staticmethod
    def line(e):
        title = re.sub(r"[\^\r\n]", " ", e.title)[:MAX_TITLE]
        return f"^{e.id}^{title}^{e.save_name}^{e.size}^1^{e.year}^{e.machine}^"

    def fetch(self, ident):
        """the app's id -> (bytes, save name); SourceError"""
        name = self.source_for_id(ident)
        if name is None or name not in self.by_name:
            raise SourceError(f"id {ident}: no such source here")
        src = self.by_name[name]
        e = self.entries.get(ident)
        if e is None and name == "remy":
            e = Entry("remy", ident, "?", fname=f"{ident}.bin")
        if e is None:
            key = self.rev.get(ident)
            natives = [int(key.split(":")[1])] if key else self._candidates(name, ident)
            for n in natives:
                e = src.lookup(n)
                if e:
                    e.id = ident
                    break
            if e is None:
                raise SourceError(f"id {ident} unknown (search again)")
        try:
            data, save = src.fetch(e)
        except SourceError:
            raise
        except Exception as err:        # noqa: BLE001
            raise SourceError(f"{name}: {type(err).__name__}: {err}") from None
        if e.size is not None and len(data) != e.size:
            self.log(f"catalogue: {ident} is {len(data)} bytes, listed {e.size}")
        return data, save

    @staticmethod
    def _candidates(name, ident):
        lo, hi = ID_RANGES[name]
        span, off = hi - lo + 1, ident - lo
        if name == "local":
            return [ident]
        return [off + k * span for k in range(2 if name == "zxart" else 1)]

    # ---- the app's HTTP requests --------------------------------------------------------------------
    def handle(self, method, target):
        """-> (status, body) for one request of the app"""
        url = urllib.parse.urlsplit(target)
        if url.path.rstrip("/") in ("/v2", ""):
            q = urllib.parse.parse_qs(url.query, keep_blank_values=True)
            term = q.get("s", [""])[0]
            try:
                page = max(0, int(q.get("p", ["0"])[0] or 0))
            except ValueError:
                page = 0
            lines = [self.line(e) for e in self.search(term, page)]
            return 200, ("\n".join(lines) + "\n").encode("latin-1", "replace")
        m = re.fullmatch(r"/v2/get/(\d+)", url.path)
        if m:
            try:
                data, _ = self.fetch(int(m.group(1)))
                return 200, data
            except SourceError as e:
                self.log(f"catalogue: get {m.group(1)}: {e}")
                return 404, b""
        if "remy" in self.by_name:
            try:
                body, _ = self.by_name["remy"].http.get(f"{self.by_name['remy'].base}{target}", cache=False)
                return 200, body
            except SourceError:
                return 502, b""
        return 404, b""


def build(sources=DEFAULT_SOURCES, library=None, state_dir=None, max_size=MAX_SIZE, log=print, fetch=None,
          min_interval=MIN_INTERVAL):
    """a Merger of the named sources (unknown names: ValueError); library = m65zxnlib.Library or None"""
    bad = [s for s in sources if s not in ALL_SOURCES]
    if bad:
        raise ValueError("unknown source(s): " + ",".join(bad))
    state = State(state_dir)
    h = Http(fetch=fetch or urllib_fetch, min_interval=min_interval,
             intervals={urllib.parse.urlsplit(POUET_API).hostname: POUET_INTERVAL})
    zxdb = ZxdbSource(h, state)
    made = []
    for name in sources:
        if name == "local" and library is not None:
            made.append(LocalSource(library))
        elif name == "zxdb":
            made.append(zxdb)
        elif name == "zxart":
            made.append(ZxartSource(h, zxdb_status=zxdb.availability))
        elif name == "pouet":
            made.append(PouetSource(h))
        elif name == "remy":
            made.append(RemySource(h, denied_files=zxdb.denied_files))
    return Merger(made, state=state, max_size=max_size, log=log)


def main(argv):
    def opt(name, default=None):
        return argv[argv.index(name) + 1] if name in argv else default
    if len(argv) < 3 or argv[1] not in ("search", "get"):
        print(__doc__)
        return 2
    library = None
    if opt("--library"):
        import m65zxnlib
        library = m65zxnlib.Library(opt("--library"))
    m = build(opt("--sources", ",".join(DEFAULT_SOURCES)).split(","), library,
              log=lambda s: print(s, file=sys.stderr))
    if argv[1] == "search":
        page = int(argv[3]) if len(argv) > 3 and argv[3].isdigit() else 0
        t0 = time.monotonic()
        for e in m.search(argv[2], page):
            print(Merger.line(e), f"[{e.source} {e.kind} {e.native}]")
        print(f"({time.monotonic() - t0:.1f} s)", file=sys.stderr)
        return 0
    data, name = m.fetch(int(argv[2]))
    with open(argv[3], "xb") as f:
        f.write(data)
    print(name, len(data))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
