#!/usr/bin/env python3
"""test_m65zxncat.py -- the online catalogue (m65zxncat.py) on the PC, offline: recorded API replies
(rockchip/zxncat_samples/, trimmed) and synthetic zips through a fake transport; no network.

  python3 rockchip/test_m65zxncat.py [--control norights_zxdb|serialprobe|nomaxsize|noprobe|samename|
                                                 range5]

Every test checks the real case and a mutated case that must fail (in-test control).  Checks: zip
listing from the tail (and a second range request when the directory starts earlier), best file, one
member unpacked with a size guard; ZXDB: only "Available" / "Never released - recovered", no other
machines, denied paths never fetched, exact sizes from the zip directory; a denied title neither listed
nor fetched by id; Pouet: platform filter, only scene archives;
merger: source order, duplicates once, disjoint id ranges, one source failing or timing out leaves the
others, the served bytes have the listed size for every line of two pages, pages of 9 lines under 8 KB,
online files over the size limit and archives without a loadable file not listed, save names unique,
the app's own service's lines of denied files dropped; HTTP: 403 / 429 stop a host, only User-Agent
(and Range) sent; probes run in parallel and spread over both ZXDB mirrors; ids and sizes kept in the
state directory (nothing written without one); host names only in the constants block; no source
"zxart" can be chosen and no id in 500000-899999 is produced.
Controls (each must FAIL): norights_zxdb = every ZXDB availability accepted; serialprobe = one probe at
a time; nomaxsize = no size limit; noprobe = sizes never probed (ZXDB entries unsized); samename = save
names not made unique; range5 = Pouet ids placed in 500000-899999.  Exit 0 = all PASS.
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import copy
import glob
import io
import json
import os
import re
import sys
import tempfile
import threading
import time
import unittest
import urllib.parse
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
import m65zxncat as cat  # noqa: E402

DATA = os.path.join(HERE, "zxncat_samples")


def host_rx(url_or_host):
    h = urllib.parse.urlsplit(url_or_host).hostname or url_or_host
    return re.escape(h)


ZXINFO = host_rx(cat.ZXINFO_API)
POUET = host_rx(cat.POUET_API)
MIRRORS = [urllib.parse.urlsplit(h).hostname for h in cat.ZXDB_FILE_HOSTS]


def fixture(name):
    with open(os.path.join(DATA, name), "rb") as f:
        return f.read()


def make_zip(members):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for name, data in members:
            z.writestr(name, data)
    return buf.getvalue()


def tape(n, seed=0):
    return bytes(((i * 7 + seed) & 0xFF) if i % 3 else 0 for i in range(n))


class FakeNet:
    """transport for Http(fetch=...): URL rules -> bytes, honours 'Range: bytes=-N'; optional latency"""

    def __init__(self, rules=None, status=None, latency=0.0):
        self.rules = list(rules or [])
        self.status = dict(status or {})
        self.calls, self.headers, self.latency = [], [], latency
        self.lock = threading.Lock()

    def __call__(self, url, headers, timeout):
        with self.lock:
            self.calls.append((url, headers.get("Range")))
            self.headers.append(dict(headers))
        if self.latency:
            time.sleep(self.latency)
        for rx, st in self.status.items():
            if re.search(rx, url):
                return st, {}, b""
        for rx, body in self.rules:
            if re.search(rx, url):
                data = body(url) if callable(body) else body
                rng = headers.get("Range")
                if rng and rng.startswith("bytes=-"):
                    part = data[-int(rng[7:]):]
                    return 206, {"content-range": f"bytes {len(data) - len(part)}-{len(data) - 1}/{len(data)}"}, part
                return 200, {}, data
        return 404, {}, b""


def zip_for_url(url):
    """a synthetic archive named after its URL: Game.tap.zip -> Game.tap (+ a readme)"""
    base = os.path.basename(urllib.parse.unquote(url.split("?")[0]))
    inner = base[:-4] if base.lower().endswith(".zip") else base
    if not os.path.splitext(inner)[1]:
        inner += ".tap"
    return make_zip([(inner, tape(4000 + len(inner))), ("readme.txt", b"hello")])


def denied_entry(url):
    d = json.loads(fixture("zxinfo_manic.json"))
    h = next(x for x in d["hits"]["hits"] if x["_id"] == "0003012")
    return json.dumps(h).encode()


def standard_net(latency=0.0):
    return FakeNet([
        (ZXINFO + r"/v5/search/titles/shock", fixture("zxinfo_shock.json")),
        (ZXINFO + r"/v5/search/titles/manic", fixture("zxinfo_manic.json")),
        (ZXINFO + r"/v5/entries/0003012", denied_entry),
        (POUET + r"/v1/search/prod", fixture("pouet_shock.json")),
        (host_rx(cat.API_HOST) + r"/v2/\?s=manic", fixture("remy_manic_p0.txt")),
        (r"\.zip$", zip_for_url),
    ], latency=latency)


def http(net):
    return cat.Http(fetch=net, min_interval=0, timeout=1)


def quiet(*a):
    pass


class Base(unittest.TestCase):
    def merger(self, net=None, state=None, sources=None, **kw):
        h = http(net or standard_net())
        zxdb = cat.ZxdbSource(h, state)
        srcs = sources or [zxdb, cat.PouetSource(h)]
        return cat.Merger(srcs, state=state, log=quiet, **kw)

    def control(self, check, *args):
        """the check must fail on the mutated case"""
        with self.assertRaises(AssertionError):
            check(*args)


class TestZip(Base):
    def test_tail_listing(self):
        data = make_zip([("Game.tap", tape(50000)), ("info.txt", b"x" * 300)])

        def check(blob, expect):
            self.assertEqual(cat.zip_members_from_tail(blob[-200:], len(blob)), expect)
        check(data, [("Game.tap", 50000), ("info.txt", 300)])
        self.control(check, data, [("Game.tap", 49999), ("info.txt", 300)])

    def test_tail_too_short_then_second_request(self):
        data = make_zip([(f"file{i:03d}.txt", b"a") for i in range(200)] + [("Game.tap", tape(1000))])
        net = FakeNet([(r"x\.zip", data)])

        def check(h, n_calls):
            self.assertIn(("Game.tap", 1000), h.zip_listing("https://h/x.zip", tail=256))
            self.assertEqual(len(net.calls), n_calls)
        check(http(net), 2)
        net.calls.clear()
        self.control(check, http(net), 1)

    def test_pick_best(self):
        def check(names, want):
            best = cat.pick_best([(n, 1) for n in names])
            self.assertEqual(best[0] if best else None, want)
        check(["a.trd", "b.z80", "c.tzx", "d.tap", "e.txt"], "d.tap")
        check(["x.scl", "y.dsk"], "y.dsk")
        check(["readme.txt", "game.rar"], None)
        self.control(check, ["a.trd", "b.tap"], "a.trd")

    def test_unpack_best_and_bomb_guard(self):
        good = make_zip([("A/Game.tzx", tape(900)), ("Game.tap", tape(800)), ("x.nfo", b"n")])

        def check(blob):
            name, body = cat.unpack_best(blob)
            self.assertEqual((name, len(body)), ("Game.tap", 800))
        check(good)
        self.control(check, make_zip([("Game.tzx", tape(900))]))
        with self.assertRaises(cat.SourceError):
            cat.unpack_best(make_zip([("big.tap", b"\0" * (cat.MAX_UNPACKED + 10))]))
        with self.assertRaises(cat.SourceError):
            cat.unpack_best(b"PK\x03\x04 not a zip")


class TestZxdb(Base):
    def search(self, words, data=None):
        net = standard_net()
        if data is not None:
            net.rules.insert(0, (ZXINFO, data))
        src = cat.ZxdbSource(http(net))
        entries, _ = src.search(words, 0)
        return src, entries

    def test_denied_left_out(self):
        def check(data):
            src, entries = self.search(["manic", "miner"], data)
            natives = {e.native for e in entries}
            self.assertIn(3014, natives)               # Manic Miner 2: Available
            self.assertNotIn(3012, natives)            # distribution denied
            self.assertNotIn(28346, natives)           # another machine, denied
            self.assertNotIn(32032, natives)           # another machine
            self.assertIn("ManicMiner.tap", src.denied_files)
        check(None)
        d = json.loads(fixture("zxinfo_manic.json"))
        for h in d["hits"]["hits"]:
            if h["_id"] == "0003012":
                h["_source"]["availability"] = "Available"
        self.control(check, json.dumps(d).encode())

    def test_never_released_and_kinds(self):
        def check(data):
            _, entries = self.search(["shock"], data)
            by = {e.native: e for e in entries}
            self.assertNotIn(24324, by)                # never released (as "Shell Shock" in the control)
            self.assertEqual(by[7726].kind, "demo")
            self.assertEqual(by[7726].ext, ".tap")
        check(None)
        d = json.loads(fixture("zxinfo_shock.json"))
        for h in d["hits"]["hits"]:
            if h["_id"] == "0024324":
                h["_source"].update(availability="Available", title="Shell Shock", releases=[
                    {"files": [{"path": "/zxdb/sinclair/entries/0024324/S.tap.zip", "type": "Tape image"}]}])
        self.control(check, json.dumps(d).encode())

    def test_denied_paths_never_fetched(self):
        def check(path):
            self.assertEqual(cat.ZxdbSource._urls(path), [])
            self.assertEqual(cat.ZxdbSource._urls(path, 1), [])
        check("/denied/entries/0003012/ManicMiner(ULAplus).tap.zip")
        check("https://elsewhere.example/x.tap")
        self.control(check, "/pub/sinclair/games/m/ManicMiner2.tap.zip")

    def test_denied_title_not_listed_nor_fetched(self):
        def check(m):
            lines = [cat.Merger.line(e) for p in (0, 1) for e in m.search("manic miner", p)]
            self.assertTrue(lines)
            self.assertFalse([ln for ln in lines if ln.startswith("^203012^")])
            with self.assertRaises(cat.SourceError):
                m.fetch(203012)                        # the id of the denied entry
        check(self.merger(sources=None))
        class AlwaysAvailable(dict):
            def get(self, k, d=None):
                return "Available"
        m = self.merger()
        m.by_name["zxdb"].status = AlwaysAvailable()   # mutated: the fetch rule sees "Available"
        m.entries[203012] = cat.Entry("zxdb", 3012, "Manic Miner", size=4010, ext=".tap",
                                      url="/pub/sinclair/games/m/ManicMiner.tap.zip", inner="ManicMiner.tap")
        self.control(check, m)

    def test_size_probe_is_exact(self):
        net = standard_net()
        src = cat.ZxdbSource(http(net))
        e = next(x for x in src.search(["shock"], 0)[0] if x.native == 7726)

        def check(entry, expect):
            self.assertTrue(src.complete(entry))
            self.assertEqual(entry.size, expect)
        check(e, 4000 + len("ShockMegademo.tap"))
        e2 = copy.copy(e)
        e2.size = None
        self.control(check, e2, 4000)
        self.assertTrue(any(r == "bytes=-8192" for _, r in net.calls))


class TestPouet(Base):
    def test_platform_filter_and_direct_links(self):
        def check(data):
            net = standard_net()
            net.rules.insert(0, (POUET, data))
            entries, more = cat.PouetSource(http(net)).search(["shock"], 0)
            by = {e.native: e for e in entries}
            self.assertEqual(set(by), {2120, 24692})   # 25531 is another platform
            self.assertEqual(by[24692].url, cat.SCENE_ORG_GET[1] + "/parties/2006/"
                                            "international_vodka06/zx/demo/idiotic/shock.zip")
            self.assertFalse(more)
        check(fixture("pouet_shock.json"))
        d = json.loads(fixture("pouet_shock.json"))
        d["results"]["2120"]["platforms"] = {"1": {"name": "other"}}
        self.control(check, json.dumps(d).encode())

    def test_unknown_hosts_refused(self):
        def check(url):
            self.assertEqual(cat.direct_scene_url(url), "")
        check("https://elsewhere.example/f/124f")
        check("ftp://%s/x.zip" % cat.SCENE_HOSTS[1])
        self.control(check, "https://%s/files/Shock.zip" % cat.SCENE_HOSTS[0])


class TestMerger(Base):
    def test_order_dedup_ids(self):
        m = self.merger()
        rows = m.search("shock", 0) + m.search("shock", 1) + m.search("shock", 2)

        def check(rows):
            srcs = [e.source for e in rows]
            self.assertEqual(srcs, sorted(srcs, key=["zxdb", "pouet"].index))
            ids = [e.id for e in rows]
            self.assertEqual(len(ids), len(set(ids)))
            for e in rows:
                lo, hi = cat.ID_RANGES[e.source]
                self.assertTrue(lo <= e.id <= hi)
            self.assertIn(207726, ids)
            self.assertIn(302120, ids)
        check(rows)
        bad = copy.deepcopy(rows)
        dup = copy.copy(next(e for e in rows if e.source == "zxdb"))
        dup.source, dup.id = "pouet", 302120
        bad += [dup, dup]
        self.control(check, bad)

    def test_duplicates_listed_once(self):
        class Src(cat.Source):
            def __init__(self, name, entries):
                self.name, self.entries = name, entries

            def search(self, words, page):
                return [copy.copy(e) for e in self.entries], False
        a = Src("zxdb", [cat.Entry("zxdb", 7726, "Shock Megademo", "1992", size=5, ext=".tap", refs={"zxdb": 7726})])

        def check(other):
            rows = cat.Merger([a, Src("pouet", other)], log=quiet).search("shock", 0)
            self.assertEqual([(e.source, e.native) for e in rows], [("zxdb", 7726)])
        check([cat.Entry("pouet", 2120, "The Shock Megademo", "1992", size=6, ext=".tap")])      # title + year
        check([cat.Entry("pouet", 2121, "Shock!", "1993", size=7, ext=".tap", refs={"zxdb": 7726})])   # cross id
        check([cat.Entry("pouet", 2122, "Shock MD", "1992", size=5, ext=".tap")])                # same file
        self.control(check, [cat.Entry("pouet", 2123, "Shock Two", "1993", size=8, ext=".tap")])

    def test_page_of_9_under_8k(self):
        class Many(cat.Source):
            name = "pouet"

            def search(self, words, page):
                return [cat.Entry("pouet", 1000 + i, "Shock " + "x" * 300, "1999", "1", "demo", 1000 + i, ".tap")
                        for i in range(30)], False

        def check(m, lines_expected):
            for p in (0, 1, 2):
                body = m.handle("GET", f"/v2/?s=shock&p={p}")[1]
                lines = body.decode("latin-1").strip("\n").split("\n")
                self.assertEqual(len(lines), lines_expected[p])
                self.assertLess(len(body), 8192)
                self.assertTrue(all(len(ln.split("^")[2]) <= cat.MAX_TITLE for ln in lines))
            self.assertEqual(m.handle("GET", "/v2/?s=shock&p=4")[1], b"\n")
        check(cat.Merger([Many()], log=quiet), [9, 9, 9])
        self.control(check, cat.Merger([Many()], log=quiet), [10, 10, 10])

    def test_one_source_failing(self):
        net = standard_net()
        net.status[ZXINFO + "/v5/search"] = 500

        def check(m):
            rows = m.search("shock", 0)
            self.assertTrue(rows)
            self.assertTrue({e.source for e in rows} <= {"pouet"})
        check(self.merger(net))
        self.control(check, cat.Merger([cat.ZxdbSource(http(net))], log=quiet))

    def test_timeout_isolated(self):
        class Slow(cat.Source):
            name = "zxdb"

            def search(self, words, page):
                raise OSError("timed out")

        def check(m):
            self.assertTrue(m.search("shock", 0))
        check(cat.Merger([Slow(), cat.PouetSource(http(standard_net()))], log=quiet))
        self.control(check, cat.Merger([Slow()], log=quiet))

    def test_every_listed_size_is_served(self):
        m = self.merger()
        rows = m.search("shock", 0) + m.search("manic miner", 0)

        def check(rows, served):
            self.assertEqual({e.source for e in rows}, {"zxdb", "pouet"})
            for e in rows:
                line = cat.Merger.line(e)
                self.assertEqual(int(line.split("^")[4]), len(served(e.id)), line)
        check(rows, lambda i: m.handle("GET", f"/v2/get/{i}")[1])
        self.control(check, rows, lambda i: m.handle("GET", f"/v2/get/{i}")[1] + b"x")

    def test_fetch_unpacked_bytes(self):
        m = self.merger()
        e = next(x for x in m.search("shock", 0) if x.source == "zxdb" and x.native == 7726)

        def check(ident, expect_len):
            data, name = m.fetch(ident)
            self.assertEqual((len(data), name), (expect_len, "ShockMegademo.tap"))
        check(e.id, e.size)
        self.control(check, e.id, e.size + 1)
        with self.assertRaises(cat.SourceError):
            m.fetch(950000)                            # the local range: no local source in this merger

    def test_size_limit_and_unloadable_archives(self):
        net = standard_net()
        net.rules.insert(0, (r"big\.tap\.zip$", make_zip([("big.tap", tape(cat.MAX_SIZE + 1))])))
        net.rules.insert(0, (r"\.rar$", b"Rar!"))

        class Two(cat.Source):
            name = "pouet"

            def search(self, words, page):
                u = "https://%s/" % cat.SCENE_HOSTS[0]
                return [cat.Entry("pouet", 1, "Shock Big", url=u + "big.tap.zip"),
                        cat.Entry("pouet", 2, "Shock Rar", url=u + "r.rar"),
                        cat.Entry("pouet", 3, "Shock Small", url=u + "s.tap.zip")], False

            complete = cat.PouetSource.complete

            def __init__(self):
                self.http = http(net)

        def check(m):
            titles = [e.title for e in m.search("shock", 0)]
            self.assertEqual(titles, ["Shock Small"])
        check(cat.Merger([Two()], log=quiet))
        self.control(check, cat.Merger([Two()], log=quiet, max_size=None))

    def test_unique_save_names(self):
        class Same(cat.Source):
            name = "pouet"

            def search(self, words, page):
                return [cat.Entry("pouet", 1, "Manic Miner 2", "1985", size=10, ext=".tap"),
                        cat.Entry("pouet", 2, "Manic Miner #2", "1986", size=11, ext=".tap")], False

        def check(m):
            names = [cat.Merger.line(e).split("^")[3] for e in m.search("manic", 0)]
            self.assertEqual(len(names), 2)
            self.assertEqual(len(set(n.lower() for n in names)), 2)
        check(cat.Merger([Same()], log=quiet))
        m = cat.Merger([Same()], log=quiet)
        m._unique_name = lambda s, e: None
        self.control(check, m)

    def test_remy_lines_of_denied_files_dropped(self):
        h = http(standard_net())
        zxdb = cat.ZxdbSource(h)
        zxdb.search(["manic", "miner"], 0)

        def check(denied):
            rows, _ = cat.RemySource(h, denied_files=denied).search(["manic", "miner"], 0)
            ids = {e.native for e in rows}
            self.assertFalse(ids & set(range(18838, 18845)))
            self.assertTrue(ids)
        check(zxdb.denied_files)
        self.control(check, None)

    def test_local_source_first(self):
        class FakeLib:
            by_id = {900001: {"id": 900001, "title": "Shock Local", "year": "2020", "machine": "1",
                              "size": 3, "file": "ShockLocal.tap"}}

            def scan(self):
                pass

            def local_matches(self, term):
                return list(self.by_id.values()) if "shock" in term else []

            def get_local(self, i):
                return b"abc" if i in self.by_id else None

        def check(m):
            rows = m.search("shock", 0)
            self.assertEqual((rows[0].id, rows[0].save_name), (900001, "ShockLocal.tap"))
            self.assertEqual(m.handle("GET", "/v2/get/900001"), (200, b"abc"))
        h = http(standard_net())
        check(cat.Merger([cat.LocalSource(FakeLib()), cat.ZxdbSource(h)], log=quiet))
        self.control(check, cat.Merger([cat.ZxdbSource(h), cat.LocalSource(FakeLib())], log=quiet))


class TestHttpStateHosts(Base):
    def test_403_stops_host(self):
        def check(status):
            net = FakeNet([(r".", b"{}")], {POUET: status} if status else {})
            h = http(net)
            for _ in range(3):
                try:
                    h.get(cat.POUET_API + "/x", cache=False)
                except cat.SourceError:
                    pass
            self.assertEqual(len(net.calls), 1)
        check(403)
        check(429)
        self.control(check, None)

    def test_only_user_agent_sent(self):
        net = standard_net()
        self.merger(net).search("shock", 0)

        def check(headers):
            self.assertTrue(headers)
            for hd in headers:
                self.assertEqual(hd.get("User-Agent"), cat.UA)
                self.assertLessEqual(set(hd), {"User-Agent", "Range"})
            self.assertRegex(cat.UA, r"^m65zxncat/\d+\.\d+ \([a-z0-9 ]+\)$")
        check(net.headers)
        self.control(check, net.headers + [{"User-Agent": cat.UA, "From": "someone"}])

    def test_probes_parallel_over_both_mirrors(self):
        hits = [{"_id": "%07d" % (100 + i), "_source": {
            "title": "Probe %d" % i, "availability": "Available", "machineType": "ZX-Spectrum 48K",
            "genreType": "Arcade Game", "originalYearOfRelease": 1980 + i,
            "releases": [{"files": [{"path": "/pub/sinclair/games/p/Probe%d.tap.zip" % i,
                                     "type": "Tape image"}]}]}} for i in range(9)]
        reply = json.dumps({"hits": {"total": {"value": 9}, "hits": hits}}).encode()

        def run(workers):
            net = FakeNet([(ZXINFO, reply), (r"\.zip$", zip_for_url)], latency=0.2)
            m = cat.Merger([cat.ZxdbSource(http(net))], log=quiet, workers=workers)
            t0 = time.monotonic()
            rows = m.search("probe", 0)
            return rows, time.monotonic() - t0, {urllib.parse.urlsplit(u).hostname for u, r in net.calls if r}

        def check(result):
            rows, took, hosts = result
            self.assertEqual(len(rows), 9)
            self.assertLess(took, 0.2 * 10 * 0.6)      # 1 search + 9 probes, not one after the other
            self.assertEqual(hosts, set(MIRRORS))
        check(run(cat.PROBE_WORKERS))
        self.control(check, run(1))

    def test_state_keeps_ids_and_sizes(self):
        with tempfile.TemporaryDirectory() as d:
            root = os.path.join(d, "state")

            def check(state_dir):
                m1 = self.merger(state=cat.State(state_dir))
                rows = m1.search("shock", 0)
                ident = next(e.id for e in rows if e.source == "pouet")
                net = standard_net()
                m2 = self.merger(net, state=cat.State(state_dir))     # "after a restart"
                self.assertIn(ident, m2.rev)
                m2.search("shock", 0)
                self.assertFalse([u for u, r in net.calls if r and urllib.parse.urlsplit(u).hostname in MIRRORS])
            check(root)
            self.assertEqual(os.listdir(root), ["state.json"])
            self.control(check, None)
            m = self.merger(state=cat.State(None))
            m.search("shock", 1)
            self.assertEqual(os.listdir(d), ["state"])                 # nothing else written

    def test_id_ranges_disjoint(self):
        def check(ranges):
            spans = sorted(ranges.values())
            for (a_lo, a_hi), (b_lo, b_hi) in zip(spans, spans[1:]):
                self.assertLess(a_hi, b_lo)
            self.assertLessEqual(spans[-1][1], 999999)
            self.assertEqual(ranges["local"][0], 900000)
        check(cat.ID_RANGES)
        self.control(check, dict(cat.ID_RANGES, pouet=(250000, 499999)))

    def test_id_collision_probes(self):
        def check(m, a, b):
            ia = m.assign(cat.Entry("pouet", a, "A"))
            ib = m.assign(cat.Entry("pouet", b, "B"))
            self.assertNotEqual(ia, ib)
            lo, hi = cat.ID_RANGES["pouet"]
            self.assertTrue(lo <= ia <= hi and lo <= ib <= hi)
        check(cat.Merger([], log=quiet), 2120, 202120)          # same slot -> probed to the next one
        broken = cat.Merger([], log=quiet)
        broken.assign = lambda e: 302120
        self.control(check, broken, 1, 200001)

    def test_no_zxart_and_no_ids_500000_899999(self):
        def check(ranges, names):
            with self.assertRaises(ValueError):
                cat.build(["local", "zxart"], None, None, fetch=standard_net(), min_interval=0)
            self.assertNotIn("zxart", names)
            for lo, hi in ranges.values():
                self.assertTrue(hi < 500000 or lo > 899999)
            m = cat.build([n for n in names if n != "local"], None, None, fetch=standard_net(), min_interval=0,
                          log=quiet)
            ids = [e.id for t in ("shock", "manic miner") for p in (0, 1, 2) for e in m.search(t, p)]
            self.assertTrue(ids)
            self.assertFalse([i for i in ids if 500000 <= i <= 899999])
            for native in (1, 199999, 399999):
                self.assertFalse(500000 <= m.assign(cat.Entry("pouet", native, "x")) <= 899999)
        check(cat.ID_RANGES, cat.ALL_SOURCES)
        self.control(check, dict(cat.ID_RANGES, pouet=(500000, 699999)), cat.ALL_SOURCES)
        self.control(check, cat.ID_RANGES, cat.ALL_SOURCES + ("zxart",))

    def test_host_names_only_in_the_constants_block(self):
        rx = re.compile(r"\b[a-z0-9-]+(?:\.[a-z0-9-]+)*\.(?:com|co\.uk|uk|dk|ee|net|org)\b")

        def hosts_outside(paths):
            found = []
            for p in paths:
                with open(p, encoding="utf-8") as f:
                    text = f.read()
                if os.path.basename(p) == "m65zxncat.py":
                    a = text.index("# ---- every host name")
                    b = text.index("\nUA = ")
                    text = text[:a] + text[b:]
                found += [(os.path.basename(p), h) for h in rx.findall(text)]
            return found

        def check(paths):
            self.assertEqual(hosts_outside(paths), [])
        ours = [p for p in glob.glob(os.path.join(HERE, "*.py"))
                if os.path.basename(p) in ("m65zxncat.py", "m65zxnlib.py", "m65esp.py", "m65zxn.py", "m65zxncat_live.py",
                                           "test_m65zxncat.py", "test_m65zxnlib.py")]
        check(ours)
        with tempfile.NamedTemporaryFile("w", suffix=".py", delete=False) as f:
            f.write('URL = "https://api.' + "example" + '.org/x"\n')
        try:
            self.control(check, ours + [f.name])
        finally:
            os.unlink(f.name)


if __name__ == "__main__":
    if "--control" in sys.argv:
        i = sys.argv.index("--control")
        c = sys.argv[i + 1]
        del sys.argv[i:i + 2]

        class Everything:
            def __contains__(self, x):
                return True
        if c == "norights_zxdb":
            cat.ZXDB_OK = Everything()
        elif c == "range5":
            cat.ID_RANGES["pouet"] = (500000, 699999)
        elif c == "serialprobe":
            cat.PROBE_WORKERS = 1
        elif c == "nomaxsize":
            cat.Merger.__init__.__defaults__ = tuple(None if v == cat.MAX_SIZE else v
                                                     for v in cat.Merger.__init__.__defaults__)
        elif c == "noprobe":
            cat.ZxdbSource.complete = lambda self, entry, slot=0: entry.size is not None
        elif c == "samename":
            cat.Merger._unique_name = staticmethod(lambda s, e: None)
        else:
            sys.exit("unknown control " + c)
    unittest.main()
