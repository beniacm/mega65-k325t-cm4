#!/usr/bin/env python3
"""m65zxncat_live.py -- live check of the catalogue (network; not part of the tests), on the PC or the module.

  python3 m65zxncat_live.py [--modem] [--library DIR] [--sources local,zxdb,zxart] [--state-dir DIR]
                            [--gets N] [--deny TERM:ID[,ID..]] [--limit S] TERM [TERM ...]

Without --modem the catalogue is asked directly.  With --modem the request takes the Next's path: an
m65esp modem (PipeEsp, the library hook, the CR LF fillers) on a local socket pair stands for m65io's
pipe, and this program speaks to it like the app's .http does: AT+CIPSTART to the API host, AT+CIPSEND
of "GET /v2/?s=<term>&p=0", the reply from the +IPD frames.  For each term: the first page's time and
lines; then the first N lines' downloads (/v2/get/<id>), each compared with the size in its line.
Nothing is written but the catalogue's state directory; downloaded bytes are only counted and hashed.
--deny TERM:ID,..: all pages of TERM must not contain these ids.  --limit S: a first page slower than S
seconds counts as a failure.  Exit 0 = every check passed.
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import hashlib
import os
import select
import socket
import sys
import threading
import time

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m65esp      # noqa: E402
import m65zxncat   # noqa: E402
import m65zxnlib   # noqa: E402


class ModemClient:
    """the app's side of the modem: AT commands in, +IPD frames out"""

    def __init__(self, catalogue):
        a, b = socket.socketpair()
        self.next = a
        self.esp = m65esp.PipeEsp(b, None, window=1 << 30)
        self.esp.taken = lambda: 0
        self.esp.library = catalogue
        self.pending = bytearray()
        threading.Thread(target=self._run, daemon=True).start()
        self.cmd(b"ATE0")
        self.until(b"OK\r\n")

    def _run(self):
        try:
            self.esp.service()
        except OSError:
            pass

    def cmd(self, c):
        self.next.sendall(c + b"\r\n")

    def until(self, marker, timeout=120):
        deadline = time.monotonic() + timeout
        while marker not in self.pending:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.next], [], [], left)[0]:
                raise TimeoutError("waiting for %r" % marker)
            self.pending.extend(self.next.recv(65536))
        end = self.pending.index(marker) + len(marker)
        r = bytes(self.pending[:end])
        del self.pending[:end]
        return r

    def exact(self, n, timeout=120):
        deadline = time.monotonic() + timeout
        while len(self.pending) < n:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.next], [], [], left)[0]:
                raise TimeoutError("payload")
            self.pending.extend(self.next.recv(65536))
        r = bytes(self.pending[:n])
        del self.pending[:n]
        return r

    def request(self, path):
        """one GET the way .http sends it -> (status line, body, fillers seen)"""
        self.cmd(f'AT+CIPSTART="TCP","{m65zxncat.API_HOST}",{m65zxncat.API_PORT}'.encode())
        if self.until(b"OK\r\n") != b"CONNECT\r\nOK\r\n":
            raise OSError("no CONNECT")
        req = f"GET {path} HTTP/1.1\r\nHost: {m65zxncat.API_HOST}\r\n\r\n".encode()
        self.cmd(f"AT+CIPSEND={len(req)}".encode())
        self.until(b"> ")
        self.next.sendall(req)
        self.until(b"SEND OK\r\n")
        data, fillers = bytearray(), 0
        while True:
            h = self.until(b":")
            fillers += h.count(b"\r\n")
            h = h.lstrip(b"\r\n")
            if not h.startswith(b"+IPD,"):
                raise OSError("unexpected %r" % h[:40])
            data.extend(self.exact(int(h[5:-1])))
            if b"\r\n\r\n" in data:
                head, body = bytes(data).split(b"\r\n\r\n", 1)
                n = [int(ln.split(b":")[1]) for ln in head.split(b"\r\n") if ln.lower().startswith(b"content-length")][0]
                if len(body) >= n:
                    self.cmd(b"AT+CIPCLOSE")
                    self.until(b"OK\r\n")
                    return head.split(b"\r\n")[0].decode(), body[:n], fillers


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("terms", nargs="+")
    ap.add_argument("--modem", action="store_true")
    ap.add_argument("--library")
    ap.add_argument("--sources", default=",".join(m65zxncat.DEFAULT_SOURCES))
    ap.add_argument("--state-dir", default="")
    ap.add_argument("--gets", type=int, default=2)
    ap.add_argument("--deny", action="append", default=[])
    ap.add_argument("--limit", type=float, default=0)
    a = ap.parse_args()
    lib = m65zxnlib.Library(a.library) if a.library else None
    cat = m65zxncat.build(a.sources.split(","), lib, a.state_dir or None,
                          log=lambda m: print("  log:", m, flush=True))
    client = ModemClient(cat) if a.modem else None

    def ask(path):
        if client:
            st, body, fill = client.request(path)
            return st, body, fill
        st, body = cat.handle("GET", path)
        return str(st), body, 0
    fails = []
    for term in a.terms:
        t0 = time.monotonic()
        st, body, fill = ask("/v2/?s=" + term.replace(" ", "*"))
        took = time.monotonic() - t0
        lines = [ln for ln in body.decode("latin-1").split("\n") if ln.startswith("^")]
        print("== %s: %d lines, %.1f s, %d bytes, %d fillers (%s)" % (term, len(lines), took, len(body), fill, st),
              flush=True)
        for ln in lines:
            print("  " + ln)
        if not lines:
            fails.append("%s: no lines" % term)
        if a.limit and took > a.limit:
            fails.append("%s: %.1f s > %.1f s" % (term, took, a.limit))
        for ln in lines[:a.gets]:
            f = ln.split("^")
            t1 = time.monotonic()
            st, data, fill = ask("/v2/get/" + f[1])
            ok = len(data) == int(f[4])
            print("  get %s %s: %d bytes (listed %s) %s sha256 %s, %.1f s, %d fillers" % (
                f[1], f[3], len(data), f[4], "OK" if ok else "MISMATCH",
                hashlib.sha256(data).hexdigest()[:16], time.monotonic() - t1, fill), flush=True)
            if not ok:
                fails.append("%s: get %s size" % (term, f[1]))
    for spec in a.deny:
        term, ids = spec.split(":", 1)
        bad = {int(x) for x in ids.split(",")}
        seen, page = [], 0
        while page < 20:
            st, body, _ = ask("/v2/?s=%s&p=%d" % (term.replace(" ", "*"), page))
            lines = [ln for ln in body.decode("latin-1").split("\n") if ln.startswith("^")]
            if not lines:
                break
            seen += lines
            page += 1
        hit = [ln for ln in seen if int(ln.split("^")[1]) in bad]
        print("== deny %s %s: %d lines on %d pages, denied ids listed: %s" % (term, sorted(bad), len(seen), page,
              hit or "none"), flush=True)
        if hit:
            fails.append("deny %s" % term)
    cat.state.save()
    print("RESULT: %s" % ("PASS" if not fails else "FAIL " + "; ".join(fails)))
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
