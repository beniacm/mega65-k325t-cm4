#!/usr/bin/env python3
"""test_m65zxnlib.py -- the zxdb-dl library folder (m65zxnlib.py), its HTTP server and its hook in the ESP
modem (m65esp.py), on the PC: a temporary library folder, a local fake of the app's own online service
(127.0.0.1) as the online source, the modem on a fake m65io monitor pipe; no FPGA, no external network
(a connection to any other host fails the test).  The online sources themselves: test_m65zxncat.py.

  python3 rockchip/test_m65zxnlib.py [--control nolocal|noremote|nohook|noindex|nozero|noname|anyhost|
                                                nokeepalive]

Checks: names -> title / year / machine and the save name; the scan (sub-folders, .zip entries, sidecar
title / keywords / hidden, "." folders and other extensions skipped); ids from 900000 kept in
.zxdb-dl-ids.json, written only when a file without an id appears, old ids kept when a file is added;
local downloads byte-exact (a plain file, a .zip entry), an unknown local id 404; the HTTP server keeps
the connection open across requests (a POST with a body, blank lines between); through the modem:
CIPSTART to the API host port 80 is answered locally (a search lists a local title, a 120 KB local
download is byte-exact through +IPD frames), local lines come before the online ones and an online id
is passed on, the .http empty-body POST (empty Content-Length + CIPSEND=0 with 64 KB runaway) gets its
reply after SEND OK, a slow reply is preceded by CR LF fillers after SEND OK (none for a fast one),
other hosts still connect directly, and without a library the API host is not answered locally.
Controls (each must FAIL; together every test fails under at least one): nolocal = no local matches;
noremote = no online lines; nohook = the modem never answers the API host locally; noindex = the id
index is never written; nozero = the CIPSEND=0 runaway is not absorbed; noname = file names give no
title / year / machine; anyhost = the modem answers every host locally; nokeepalive = no fillers.
Exit 0 = all PASS.
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import http.server
import json
import os
import select
import socket
import sys
import tempfile
import threading
import time
import unittest
import zipfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m65esp
import m65zxncat
import m65zxnlib
from m65esp import PipeEsp
from m65zxncat import API_HOST
from m65zxnlib import Library, LOCAL_ID_BASE, INDEX_NAME

_real_connect = socket.create_connection


def local_only_connect(addr, *a, **kw):
    """the tests never reach another host"""
    if addr[0] not in ("127.0.0.1", "localhost"):
        raise OSError("test: no external network (%s)" % addr[0])
    return _real_connect(addr, *a, **kw)


m65esp.socket.create_connection = local_only_connect


class FakeCatalogue:
    """the app's own online service on 127.0.0.1: 25 results for any term, /v2/get/<id> = id as text"""
    TOTAL = 25

    def __init__(self):
        self.requests = []
        cat = self

        class H(http.server.BaseHTTPRequestHandler):
            def do_GET(self):
                cat.requests.append((self.path, dict(self.headers)))
                if self.path.startswith("/v2/get/"):
                    body = ("file " + self.path[8:]).encode()
                else:
                    q = dict(p.split("=", 1) for p in self.path.split("?", 1)[1].split("&"))
                    page = int(q.get("p", "0"))
                    lines = ["^%d^Online %s %d^On%d.tap^1000^1^1990^4^" % (100 + i, q["s"], i, i)
                             for i in range(page * 10, min(cat.TOTAL, page * 10 + 10))]
                    body = ("\n".join(lines) + "\n").encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *a):
                pass
        self.srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.port = self.srv.server_address[1]
        threading.Thread(target=self.srv.serve_forever, daemon=True).start()

    def close(self):
        self.srv.shutdown()
        self.srv.server_close()


def catalogue(root, cat, online=True):
    """the modem's catalogue: the folder, then the fake online service"""
    srcs = [m65zxncat.LocalSource(Library(root))]
    if online:
        h = m65zxncat.Http(min_interval=0, timeout=5)
        srcs.append(m65zxncat.RemySource(h, base="http://127.0.0.1:%d" % cat.port))
    return m65zxncat.Merger(srcs, log=lambda *a: None)


def make_library(root):
    """a small folder: 3 'Dizzy' titles (one 120 KB), a zip with two games, hidden / skipped files"""
    os.makedirs(os.path.join(root, "games", "sub"))
    os.makedirs(os.path.join(root, ".trash"))
    files = {
        "games/Treasure Island Dizzy (1988)(Codemasters)[128K].z80": os.urandom(5000),
        "games/sub/Fantasy World Dizzy (1989)(Codemasters)[48K].tap": os.urandom(3000),
        "games/Wonderful Dizzy (2020)(Team Yolkfolk)[128K].tap": os.urandom(120000),
        "games/LaserSquad.tap": b"ls",
        "games/Secret Thing (1990).tap": b"hidden",
        "games/notes.txt": b"not a game",
        ".trash/Old Dizzy (1987).tap": b"skipped",
    }
    for rel, data in files.items():
        with open(os.path.join(root, rel), "wb") as f:
            f.write(data)
    with open(os.path.join(root, "games/Secret Thing (1990).tap.json"), "w") as f:
        json.dump({"hidden": True}, f)
    with open(os.path.join(root, "games/LaserSquad.tap.json"), "w") as f:
        json.dump({"keywords": ["isometric"], "year": 1988, "machine": "48K"}, f)
    zp = os.path.join(root, "games", "Pack.zip")
    with zipfile.ZipFile(zp, "w") as z:
        z.writestr("Side A/Magicland Dizzy.tap", b"magic" * 100)
        z.writestr("Side B/Panic Dizzy.tap", b"panic" * 50)
        z.writestr("readme.txt", b"x")
    with open(zp + ".json", "w") as f:
        json.dump({"title": "Pack title (ignored)", "publisher": "Codemasters",
                   "files": {"Side B/Panic Dizzy.tap": {"title": "Panic Dizzy", "machine": "+2"}}}, f)
    return files


class LibraryTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = self.tmp.name
        self.files = make_library(self.root)
        self.lib = Library(self.root)

    def tearDown(self):
        self.tmp.cleanup()

    def by_title(self):
        self.lib.scan(force=True)
        return {e["title"]: e for e in self.lib.entries}

    def test_names(self):
        self.assertEqual(m65zxnlib.parse_name("Dizzy Collection (1991)(Codemasters)[128K].tzx"),
                         ("Dizzy Collection", "1991", "1"))
        self.assertEqual(m65zxnlib.parse_name("Manic Miner (1983)(Bug-Byte)[48K].tap"), ("Manic Miner", "1983", "4"))
        self.assertEqual(m65zxnlib.parse_name("LaserSquad.tap"), ("Laser Squad", "?", "?"))
        self.assertEqual(m65zxnlib.safe_filename("Treasure Island Dizzy.Z80"), "TreasureIslandDizzy.z80")
        self.assertEqual(m65zxnlib.machine_code("+3"), "1")
        self.assertEqual(m65zxnlib.machine_code("48K"), "4")

    def test_scan(self):
        t = self.by_title()
        self.assertEqual(sorted(t), ["Fantasy World Dizzy", "Laser Squad", "Magicland Dizzy", "Panic Dizzy",
                                     "Treasure Island Dizzy", "Wonderful Dizzy"])
        self.assertEqual(t["Treasure Island Dizzy"]["file"], "TreasureIslandDizzy.z80")
        self.assertEqual(t["Wonderful Dizzy"]["size"], 120000)
        self.assertEqual((t["Laser Squad"]["year"], t["Laser Squad"]["machine"]), ("1988", "4"))
        self.assertEqual(t["Panic Dizzy"]["machine"], "1")
        # every file gets an id, a hidden one too (it is only left out of the list)
        with open(os.path.join(self.root, INDEX_NAME)) as f:
            ids = json.load(f)
        self.assertEqual(sorted(ids.values()), list(range(LOCAL_ID_BASE, LOCAL_ID_BASE + 7)))
        self.assertIn("games/Secret Thing (1990).tap", ids)
        self.assertNotIn(ids["games/Secret Thing (1990).tap"], [e["id"] for e in self.lib.entries])
        self.assertEqual(sorted(e["id"] for e in self.lib.entries),
                         sorted(v for k, v in ids.items() if not k.startswith("games/Secret")))
        self.assertEqual(self.lib.local_matches("isometric")[0]["title"], "Laser Squad")      # keywords
        self.assertEqual(len(self.lib.local_matches("codemasters")), 4)                        # publisher

    def test_index(self):
        path = os.path.join(self.root, INDEX_NAME)
        self.lib.scan(force=True)
        self.assertTrue(os.path.exists(path))
        with open(path) as f:
            ids = json.load(f)
        first = {e["title"]: e["id"] for e in self.lib.entries}
        os.utime(path, (1, 1))
        Library(self.root).scan(force=True)                    # nothing new: the index stays untouched
        self.assertEqual(os.stat(path).st_mtime, 1)
        with open(os.path.join(self.root, "games", "Aardvark (1984)[48K].tap"), "wb") as f:
            f.write(b"new")
        lib2 = Library(self.root)
        lib2.scan(force=True)
        second = {e["title"]: e["id"] for e in lib2.entries}
        self.assertNotEqual(os.stat(path).st_mtime, 1)
        for k, v in first.items():
            self.assertEqual(second[k], v)                    # old ids kept
        self.assertEqual(second["Aardvark"], max(ids.values()) + 1)

    def test_downloads(self):
        t = self.by_title()
        m = catalogue(self.root, None, online=False)
        st, body = m.handle("GET", "/v2/get/%d" % t["Wonderful Dizzy"]["id"])
        self.assertEqual((st, body), (200, self.files["games/Wonderful Dizzy (2020)(Team Yolkfolk)[128K].tap"]))
        st, body = m.handle("GET", "/v2/get/%d" % t["Magicland Dizzy"]["id"])
        self.assertEqual((st, body), (200, b"magic" * 100))
        self.assertEqual(m.handle("GET", "/v2/get/999998")[0], 404)
        self.assertEqual(m.handle("GET", "/v2/get/4321")[0], 404)          # no online source here
        st, body = m.handle("POST", "/v2/?s=laser")
        self.assertEqual(body.split(b"\n")[0].split(b"^")[2], b"Laser Squad")
        self.assertEqual(self.lib.get_local(t["Laser Squad"]["id"]), b"ls")

    def test_keep_alive_server(self):
        a, b = socket.socketpair()
        m = catalogue(self.root, None, online=False)
        threading.Thread(target=m65zxnlib.serve_connection, args=(m, b), daemon=True).start()
        a.settimeout(5)
        a.sendall(b"POST /v2/?s=wonderful HTTP/1.1\r\nHost: x\r\nContent-Length: 4\r\n\r\nbody"
                  b"\r\nGET /v2/?s=nothing*here&p=0 HTTP/1.1\r\nHost: x\r\n\r\n")
        got = b""
        while got.count(b"HTTP/1.1 200") < 2 or not got.endswith(b"\n"):
            got += a.recv(65536)
        r1, r2 = got.split(b"HTTP/1.1 200 OK")[1:]
        self.assertIn(b"^Wonderful Dizzy^", r1)
        self.assertTrue(r2.endswith(b"Connection: keep-alive\r\n\r\n\n"))      # no results = one newline
        a.close()


class ModemTests(unittest.TestCase):
    """m65esp's PipeEsp with a library, driven like the Next does"""

    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.files = make_library(self.tmp.name)
        self.cat = FakeCatalogue()
        lst = socket.socket()
        lst.bind(("127.0.0.1", 0))
        lst.listen(1)
        cli = socket.create_connection(lst.getsockname())
        self.master, _ = lst.accept()
        lst.close()
        self.proxy = PipeEsp(cli, None, window=1 << 30)
        self.proxy.taken = lambda: 0
        self.proxy.library = catalogue(self.tmp.name, self.cat)
        self.pending = bytearray()
        self.thread = threading.Thread(target=self.run_proxy, daemon=True)
        self.thread.start()
        self.command(b"ATE0")
        self.read_until(b"OK\r\n")

    def run_proxy(self):
        try:
            self.proxy.service()
        except OSError:
            pass                 # the pipe closed at the end of a test

    def tearDown(self):
        self.proxy.running = False
        self.proxy.close_tcp(quiet=True)
        self.master.close()
        self.thread.join(1)
        self.proxy.conn.close()
        self.cat.close()
        self.tmp.cleanup()

    def command(self, c):
        self.master.sendall(c + b"\r\n")

    def read_until(self, marker, timeout=10):
        deadline = time.monotonic() + timeout
        while marker not in self.pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.master], [], [], remaining)[0]:
                self.fail(f"Timeout waiting for {marker!r}: {bytes(self.pending[:200])!r}")
            self.pending.extend(self.master.recv(65536))
        end = self.pending.index(marker) + len(marker)
        r = bytes(self.pending[:end])
        del self.pending[:end]
        return r

    def read_exact(self, n):
        deadline = time.monotonic() + 10
        while len(self.pending) < n:
            if not select.select([self.master], [], [], max(0, deadline - time.monotonic()))[0]:
                self.fail("Timeout reading payload")
            self.pending.extend(self.master.recv(65536))
        r = bytes(self.pending[:n])
        del self.pending[:n]
        return r

    def start_api(self):
        self.command(f'AT+CIPSTART="TCP","{API_HOST}",80'.encode())
        self.assertEqual(self.read_until(b"OK\r\n"), b"CONNECT\r\nOK\r\n")

    def send(self, data):
        self.command(f"AT+CIPSEND={len(data)}".encode())
        self.assertEqual(self.read_until(b"> "), b"OK\r\n> ")
        self.master.sendall(data)
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")

    def response(self):
        """one HTTP response from +IPD frames -> (head, body); fillers (CR LF) before frames are counted"""
        data = bytearray()
        self.fillers = 0
        while True:
            h = self.read_until(b":")
            self.fillers += h.count(b"\r\n")
            h = h.lstrip(b"\r\n")
            self.assertTrue(h.startswith(b"+IPD,"), h)
            data.extend(self.read_exact(int(h[5:-1])))
            if b"\r\n\r\n" in data:
                head, body = bytes(data).split(b"\r\n\r\n", 1)
                n = int([ln.split(b":")[1] for ln in head.split(b"\r\n") if ln.lower().startswith(b"content-length")][0])
                if len(body) >= n:
                    self.assertEqual(len(body), n)
                    return head, body

    def test_search_and_download_through_the_modem(self):
        self.start_api()
        self.send(b"GET /v2/?s=wonderful*dizzy HTTP/1.1\r\nHost: " + API_HOST.encode() + b"\r\n\r\n")
        head, body = self.response()
        self.assertTrue(head.startswith(b"HTTP/1.1 200"))
        first = body.split(b"\n")[0].split(b"^")
        self.assertEqual(first[2:5], [b"Wonderful Dizzy", b"WonderfulDizzy.tap", b"120000"])
        self.send(b"GET /v2/get/" + first[1] + b" HTTP/1.1\r\nHost: x\r\n\r\n")
        head, body = self.response()
        self.assertEqual(body, self.files["games/Wonderful Dizzy (2020)(Team Yolkfolk)[128K].tap"])

    def test_local_first_then_online_through_the_modem(self):
        self.start_api()
        self.send(b"GET /v2/?s=dizzy HTTP/1.1\r\nHost: x\r\n\r\n")
        head, body = self.response()
        lines = body.decode().strip().split("\n")
        self.assertEqual(len(lines), m65zxncat.PAGE)
        ids = [int(ln.split("^")[1]) for ln in lines]
        self.assertTrue(all(i >= LOCAL_ID_BASE for i in ids[:5]))           # the 5 local Dizzy titles
        self.assertEqual(ids[5:], [100, 101, 102, 103])                     # then the online lines
        self.send(b"GET /v2/get/101 HTTP/1.1\r\nHost: x\r\n\r\n")
        head, body = self.response()
        self.assertEqual(body, b"file 101")

    def test_fillers_while_a_reply_is_slow(self):
        lib = self.proxy.library
        slow = {"s": 0.0}
        _handle = lib.handle

        def handle(method, target):
            time.sleep(slow["s"])
            return _handle(method, target)
        lib.handle = handle
        self.start_api()
        slow["s"] = 1.7
        self.send(b"GET /v2/?s=laser HTTP/1.1\r\nHost: x\r\n\r\n")
        head, body = self.response()
        self.assertIn(b"^Laser Squad^", body)
        self.assertGreaterEqual(self.fillers, 2)                            # about every 0.5 s
        slow["s"] = 0.0
        self.send(b"GET /v2/?s=laser HTTP/1.1\r\nHost: x\r\n\r\n")
        head, body = self.response()
        self.assertEqual(self.fillers, 0)

    def test_http_empty_post_through_the_modem(self):
        self.start_api()
        self.send(b"POST /v2/?s=treasure HTTP/1.1\r\nConnection: keep-alive\r\n"
                  b"Content-Type: application/x-www-form-urlencoded\r\nContent-Length: \r\nHost: h\r\n\r\n")
        self.command(b"AT+CIPSEND=0")
        self.assertEqual(self.read_until(b"> "), b"OK\r\n> ")
        self.master.sendall((b"AT+CIPSEND=1\r\n" + bytes(range(256))) * 240 + bytes(65536 - 240 * 270))
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")     # no +IPD before it
        head, body = self.response()
        self.assertIn(b"^Treasure Island Dizzy^", body)
        self.command(b"AT")
        self.assertEqual(self.read_until(b"OK\r\n"), b"OK\r\n")

    def test_other_hosts_direct_and_no_library(self):
        srv = socket.socket()
        srv.bind(("127.0.0.1", 0))
        srv.listen(1)
        seen = []

        def run():
            c, _ = srv.accept()
            seen.append(c.recv(100))
            c.sendall(b"direct")
            c.close()
        t = threading.Thread(target=run, daemon=True)
        t.start()
        self.command(f'AT+CIPSTART="TCP","127.0.0.1",{srv.getsockname()[1]}'.encode())
        self.assertEqual(self.read_until(b"OK\r\n"), b"CONNECT\r\nOK\r\n")
        self.send(b"hello")
        self.assertEqual(self.read_until(b"CLOSED\r\n"), b"+IPD,6:directCLOSED\r\n")
        t.join(2)
        srv.close()
        self.assertEqual(seen, [b"hello"])
        self.proxy.library = None                       # no library: the API host goes to the network
        self.command(f'AT+CIPSTART="TCP","{API_HOST}",80'.encode())
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")   # (refused by the test's no-network rule)


if __name__ == "__main__":
    if "--control" in sys.argv:
        i = sys.argv.index("--control")
        c = sys.argv[i + 1]
        del sys.argv[i:i + 2]
        if c == "nolocal":
            Library.local_matches = lambda self, term: []
        elif c == "noremote":
            m65zxncat.RemySource.search = lambda self, words, page: ([], False)
        elif c == "nohook":
            m65zxncat.API_PORT = -1
        elif c == "noindex":
            Library._save_ids = lambda self, ids: None
        elif c == "nozero":
            m65esp.EspProxy.RUNAWAY_ZERO_SEND = 0
        elif c == "noname":
            m65zxnlib.parse_name = lambda name: (os.path.splitext(os.path.basename(name))[0], "?", "?")
        elif c == "anyhost":
            class Any(str):
                __hash__ = str.__hash__

                def __eq__(self, other):
                    return True

            class AnyPort(int):
                __hash__ = int.__hash__

                def __eq__(self, other):
                    return True
            m65zxncat.API_HOST, m65zxncat.API_PORT = Any(API_HOST), AnyPort(80)
        elif c == "nokeepalive":
            m65esp.EspProxy.keepalive = lambda self, sock, busy: None
        else:
            sys.exit("unknown control " + c)
    unittest.main()
