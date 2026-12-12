#!/usr/bin/env python3
"""m65zxnlib.py -- a local folder of game files served through the API of the Next's zxdb-dl app.

zxdb-dl (on the Next-compatible core's card) talks plain HTTP to one online catalogue (REMOTE_HOST):
    GET /v2/?s=<term>[&p=<page>]   -> "^id^title^file^size^1^year^machine^" lines, 10 per page,
                                      a short page is the last one, no results = a single newline
    GET /v2/get/<id>               -> the file's bytes
(its "retry" / next-page requests are POSTs with the same target).  When m65esp.py runs with
--library DIR, a connection the Next opens to REMOTE_HOST port 80 is answered by LibraryServer here:
local matches first, then the online results, paged as one list; local ids (LOCAL_ID_BASE and up) are
served from DIR, every other request goes to the online service unchanged (--library-only: no online
part).  Nothing else is intercepted.

The folder: .tap .tzx .z80 .sna .snx .nex .dsk .trd .scl .p .o, also inside .zip archives (one entry
per inner file); subfolders are fine, folders starting with "." are skipped; rescanned every 20 s.
Names "Title (Year)(Publisher)[tags].ext" give the metadata ("128K" / "+2" / "+3" / "Pentagon" =
128K, "48K" / "16K" = 48K); a sidecar FILE.json (title, year, machine, publisher, keywords, filename,
hidden; for a zip also "files": {inner path: {...}}) overrides it.  The Next saves a download under the
title without spaces (at most 48 characters plus the extension).  Ids are remembered in
DIR/.zxdb-dl-ids.json: it is written only when a file without an id appears (a read-only folder keeps
ids per run).

Preview on the PC:  python3 m65zxnlib.py DIR list | search TERM [PAGE] | get ID > FILE  [--local-only]
Test:               python3 test_m65zxnlib.py
Derived from the author's library proxy of an earlier Next port.
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import http.client
import json
import os
import re
import sys
import threading
import time
import urllib.parse
import zipfile

REMOTE_HOST = "zxdb.remysharp.com"   # the online catalogue zxdb-dl uses (its only host name in this repo)
REMOTE_PORT = 80
LOCAL_ID_BASE = 900000
LOCAL_ID_LIMIT = 999999              # zxdb-dl shows 6-digit ids
PAGE = 10
EXTS = {".tap", ".tzx", ".z80", ".sna", ".snx", ".nex", ".dsk", ".trd", ".scl", ".p", ".o"}
INDEX_NAME = ".zxdb-dl-ids.json"
RESCAN_SECONDS = 20
CACHE_SECONDS = 300
CACHE_MAX = 256
REMOTE_TIMEOUT = 10.0                # a search with no online match can take longer than that


def _norm(text):
    return re.sub(r"[^a-z0-9]+", " ", text.lower()).strip()


def parse_name(name):
    """'Title (Year)(Publisher)[tags].ext' -> (title, year, machine code '1' / '4' / '?')"""
    stem = os.path.splitext(os.path.basename(name))[0]
    year = "?"
    m = re.search(r"\((19\d\d|20\d\d)[^)]*\)", stem)
    if m:
        year = m.group(1)
    tags = stem.lower()
    if re.search(r"128k|\+2|\+3|pentagon", tags):
        machine = "1"
    elif re.search(r"48k|16k", tags):
        machine = "4"
    else:
        machine = "?"
    title = re.split(r"\s*[\(\[]", stem, maxsplit=1)[0]
    title = title.replace("_", " ").strip()
    if " " not in title and re.search(r"[a-z][A-Z]", title):
        title = re.sub(r"(?<=[a-z0-9])(?=[A-Z])", " ", title)   # LaserSquad -> Laser Squad
    title = title.replace("^", " ") or stem
    return title, year, machine


def machine_code(value):
    """sidecar machine value -> zxdb-dl code: 1 = 128K, 4 = 48K, ? = unknown"""
    v = str(value).strip().lower()
    if re.search(r"128|\+2|\+3|pentagon|next", v):
        return "1"
    if re.search(r"48|16", v):
        return "4"
    return "?"


def load_sidecar(path):
    """FILE.json next to FILE (Game.tap.json, Pack.zip.json) or {}"""
    try:
        with open(path + ".json", encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def safe_filename(name):
    """the name zxdb-dl saves on the Next's card (FAT long-name safe, no spaces)"""
    stem, ext = os.path.splitext(os.path.basename(name))
    stem = re.sub(r"[^A-Za-z0-9()!_.-]+", "", stem.replace(" ", ""))[:48] or "file"
    return stem + ext.lower()


def apply_meta(entry, meta):
    if meta.get("title"):
        entry["title"] = str(meta["title"]).replace("^", " ").strip()
        entry["file"] = safe_filename(entry["title"] + os.path.splitext(entry["file"])[1])
    if meta.get("year"):
        entry["year"] = str(meta["year"])[:4]
    if meta.get("machine"):
        entry["machine"] = machine_code(meta["machine"])
    if meta.get("filename"):
        entry["file"] = safe_filename(str(meta["filename"]))
    entry["hidden"] = bool(meta.get("hidden"))
    extra = meta.get("keywords") or []
    if isinstance(extra, str):
        extra = [extra]
    entry["norm"] = _norm(" ".join([entry["title"]] + [str(k) for k in extra]
                                   + [str(meta.get("publisher", "")), entry.get("source_name", "")]))


class Library:
    def __init__(self, root, remote=REMOTE_HOST, remote_port=REMOTE_PORT, use_remote=True, log=lambda *a: None):
        self.root = os.path.abspath(os.path.expanduser(root))
        self.remote, self.remote_port, self.use_remote = remote, remote_port, use_remote
        self.log = log
        self.lock = threading.RLock()
        self.entries = []        # sorted list of dicts
        self.by_id = {}
        self.scanned = None
        self.remote_cache = {}   # (term, page) -> (time, [lines])
        self.index_path = os.path.join(self.root, INDEX_NAME)

    # ---- index ------------------------------------------------------------------------------------
    def _load_ids(self):
        try:
            with open(self.index_path) as f:
                return {k: int(v) for k, v in json.load(f).items()}
        except (OSError, ValueError, AttributeError, TypeError):
            return {}

    def _save_ids(self, ids):
        tmp = self.index_path + ".tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(ids, f, indent=0, sort_keys=True)
            os.replace(tmp, self.index_path)
            self.log("library: id index written (%d ids)" % len(ids))
        except OSError:
            pass                 # read-only folder: ids stay stable for this run only

    def _walk(self):
        for dirpath, dirnames, filenames in os.walk(self.root):
            dirnames[:] = sorted(d for d in dirnames if not d.startswith("."))
            for fn in sorted(filenames):
                path = os.path.join(dirpath, fn)
                rel = os.path.relpath(path, self.root)
                ext = os.path.splitext(fn)[1].lower()
                if ext in EXTS:
                    yield rel, None, fn, os.path.getsize(path), 1
                elif ext == ".zip":
                    try:
                        with zipfile.ZipFile(path) as z:
                            inner = [i for i in z.infolist() if not i.is_dir()
                                     and os.path.splitext(i.filename)[1].lower() in EXTS]
                    except (zipfile.BadZipFile, OSError):
                        continue
                    for info in inner:
                        yield rel, info.filename, info.filename, info.file_size, len(inner)

    def scan(self, force=False):
        with self.lock:
            if not force and self.scanned is not None and time.monotonic() - self.scanned < RESCAN_SECONDS:
                return
            ids = self._load_ids()
            next_id = max([LOCAL_ID_BASE - 1] + list(ids.values())) + 1
            entries, changed = [], False
            for rel, inner, name, size, count in self._walk():
                key = rel + ("::" + inner if inner else "")
                if key not in ids:
                    if next_id > LOCAL_ID_LIMIT:
                        continue
                    ids[key], next_id, changed = next_id, next_id + 1, True
                title, year, machine = parse_name(name if inner else rel)
                if inner and title.lower() in ("", "file"):
                    title = parse_name(rel)[0]
                entry = {"id": ids[key], "rel": rel, "inner": inner, "title": title, "norm": _norm(title),
                         "file": safe_filename(title + os.path.splitext(name)[1]), "size": size,
                         "year": year, "machine": machine,
                         # "(Publisher)" and the tags stay searchable
                         "source_name": re.sub(r"[\(\)\[\]]", " ", os.path.splitext(os.path.basename(name))[0])}
                meta = load_sidecar(os.path.join(self.root, rel))
                if inner:        # Pack.zip.json: shared keys + optional per-file "files"
                    per = (meta.get("files") or {}).get(inner, {})
                    shared = {k: v for k, v in meta.items() if k != "files"}
                    if count > 1:    # a pack-wide title / filename must not rename every file
                        shared.pop("title", None)
                        shared.pop("filename", None)
                    meta = {**shared, **(per if isinstance(per, dict) else {})}
                apply_meta(entry, meta)
                if not entry["hidden"]:
                    entries.append(entry)
            entries.sort(key=lambda e: (e["norm"], e["file"]))
            self.entries = entries
            self.by_id = {e["id"]: e for e in entries}
            self.scanned = time.monotonic()
            if changed:
                self._save_ids(ids)

    # ---- search -----------------------------------------------------------------------------------
    def local_matches(self, term):
        self.scan()
        words = _norm(term.replace("*", " ")).split()
        if not words:
            return []
        phrase = " ".join(words)
        hits = [e for e in self.entries if all(w in e["norm"] for w in words)]
        # the catalogue's own rule (the title starts with the term) ranks first
        hits.sort(key=lambda e: (not e["norm"].startswith(phrase), e["norm"], e["file"]))
        return hits

    @staticmethod
    def line(e):
        return f"^{e['id']}^{e['title']}^{e['file']}^{e['size']}^1^{e['year']}^{e['machine']}^"

    def remote_page(self, term, page):
        key = (term, page)
        hit = self.remote_cache.get(key)
        if hit and time.monotonic() - hit[0] < CACHE_SECONDS:
            return hit[1]
        try:
            conn = http.client.HTTPConnection(self.remote, self.remote_port, timeout=REMOTE_TIMEOUT)
            conn.request("GET", f"/v2/?s={urllib.parse.quote(term, safe='*')}&p={page}",
                         headers={"Host": REMOTE_HOST})
            body = conn.getresponse().read().decode("latin-1")
            conn.close()
        except (OSError, http.client.HTTPException):
            return []            # the online service is down: the local folder alone (not cached)
        lines = [ln for ln in body.splitlines() if ln.startswith("^")]
        if len(self.remote_cache) >= CACHE_MAX:
            self.remote_cache.clear()
        self.remote_cache[key] = (time.monotonic(), lines)
        return lines

    def search(self, term, page):
        """one zxdb-dl page: the local matches first, then the online ones"""
        local = [self.line(e) for e in self.local_matches(term)]
        start = page * PAGE
        out = local[start:start + PAGE]
        if len(out) < PAGE and self.use_remote:
            r_start = max(0, start - len(local))          # offset into the online list
            need = PAGE - len(out)
            rp = r_start // PAGE
            first = self.remote_page(term, rp)   # asked once: a time-out is not cached
            remote = first[r_start % PAGE:]
            if len(remote) < need and len(first) == PAGE:
                remote += self.remote_page(term, rp + 1)
            out += remote[:need]
        return out

    # ---- download ---------------------------------------------------------------------------------
    def get_local(self, ident):
        self.scan()
        e = self.by_id.get(ident)
        if e is None:
            self.scan(force=True)
            e = self.by_id.get(ident)
        if e is None:
            return None
        path = os.path.join(self.root, e["rel"])
        try:
            if e["inner"]:
                with zipfile.ZipFile(path) as z:
                    return z.read(e["inner"])
            with open(path, "rb") as f:
                return f.read()
        except (OSError, KeyError, zipfile.BadZipFile):
            return None

    def remote_get(self, target):
        """GET of target from the online service (a POST is passed on as a GET: bodies are not used)"""
        try:
            conn = http.client.HTTPConnection(self.remote, self.remote_port, timeout=20)
            conn.request("GET", target, headers={"Host": REMOTE_HOST})
            resp = conn.getresponse()
            body = resp.read()
            conn.close()
            return resp.status, body
        except (OSError, http.client.HTTPException):
            return 502, b""

    # ---- HTTP -------------------------------------------------------------------------------------
    def handle(self, method, target):
        """-> (status, body bytes) for one zxdb-dl request"""
        url = urllib.parse.urlsplit(target)
        if url.path.rstrip("/") in ("/v2", ""):
            q = urllib.parse.parse_qs(url.query, keep_blank_values=True)
            term = q.get("s", [""])[0]
            try:
                page = max(0, int(q.get("p", ["0"])[0] or 0))
            except ValueError:
                page = 0
            lines = self.search(term, page)
            return 200, ("\n".join(lines) + "\n").encode("latin-1", "replace")
        m = re.fullmatch(r"/v2/get/(\d+)", url.path)
        if m:
            ident = int(m.group(1))
            if LOCAL_ID_BASE <= ident <= LOCAL_ID_LIMIT:
                data = self.get_local(ident)
                return (200, data) if data is not None else (404, b"")
            return self.remote_get(url.path) if self.use_remote else (404, b"")
        return self.remote_get(target) if self.use_remote else (404, b"")


REASONS = {200: "OK", 400: "Bad Request", 404: "Not Found", 502: "Bad Gateway"}


def serve_connection(library, conn, log=lambda *a: None):
    """HTTP/1.1 keep-alive server on one socket (the modem's end of a socketpair)"""
    buf = b""
    conn.settimeout(None)
    try:
        while True:
            buf = buf.lstrip(b"\r\n")          # blank lines between requests are ignored (RFC 9112)
            while b"\r\n\r\n" not in buf:
                chunk = conn.recv(4096)
                if not chunk:
                    return
                buf = (buf + chunk).lstrip(b"\r\n")
            head, buf = buf.split(b"\r\n\r\n", 1)
            lines = head.decode("latin-1").split("\r\n")
            parts = lines[0].split()
            if len(parts) < 2:
                status, body, method, target = 400, b"", "?", "?"
            else:
                method, target = parts[0].upper(), parts[1]
                length = 0
                for h in lines[1:]:
                    name, _, value = h.partition(":")
                    if name.strip().lower() == "content-length" and value.strip().isdigit():
                        length = int(value.strip())
                while len(buf) < length:
                    chunk = conn.recv(4096)
                    if not chunk:
                        return
                    buf += chunk
                buf = buf[length:]             # request bodies are not used
                status, body = library.handle(method, target)
            log("library: %s %s -> %d, %d bytes" % (method, target, status, len(body)))
            conn.sendall(f"HTTP/1.1 {status} {REASONS.get(status, 'Error')}\r\n"
                         f"Server: m65zxnlib\r\nContent-Length: {len(body)}\r\n"
                         f"Connection: keep-alive\r\n\r\n".encode() + body)
    except OSError:
        pass
    finally:
        try:
            conn.close()
        except OSError:
            pass


def main(argv):
    if len(argv) < 3 or argv[2] not in ("search", "get", "list"):
        print(__doc__)
        return 2
    lib = Library(argv[1], use_remote="--local-only" not in argv)
    if argv[2] == "list":
        lib.scan(force=True)
        for e in lib.entries:
            print(Library.line(e), e["rel"] + ("::" + e["inner"] if e["inner"] else ""))
        return 0
    if argv[2] == "search":
        term = argv[3] if len(argv) > 3 else ""
        page = int(argv[4]) if len(argv) > 4 and argv[4].isdigit() else 0
        for ln in lib.search(term, page):
            print(ln)
        return 0
    if len(argv) < 4:
        print(__doc__)
        return 2
    status, body = lib.handle("GET", f"/v2/get/{argv[3]}")
    if status != 200:
        print(f"HTTP {status}", file=sys.stderr)
        return 1
    sys.stdout.buffer.write(body)
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
