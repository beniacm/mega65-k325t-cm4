#!/usr/bin/env python3
"""Tests of scripts/m65filehost.py without network or rig:  python3 -I scripts/test_m65filehost.py

Planning rules (listing compare, card operations), naming, the D81 writer, the FAT32 reader that
runs on the module (on a FAT32 image made with mkfs.fat + mtools; skipped when those are missing).
Each guard test also runs against a deliberately broken variant (control) and must fail there."""
import hashlib, json, os, shutil, struct, subprocess, sys, tempfile, unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m65filehost as fh  # noqa: E402


def sha(b):
    return hashlib.sha256(b).hexdigest()


def L(**files):
    """layout: path -> meta with sha256 / size of the given content"""
    return {p.replace("__", "/").replace("_D81", ".D81").replace("_TXT", ".TXT"): {"sha256": sha(b), "size": len(b)}
            for p, b in files.items()}


def card_of(files):
    return {p.upper(): {"path": p, "size": len(b), "sha256": sha(b)} for p, b in files.items()}


# ---------------------------------------------------------------- listing compare
def check_compare(fn):
    entries = {"a": {"versionid": "1", "location": "../files/a1.d81"},
               "b": {"versionid": "1", "location": "../files/b1.d81"},
               "c": {"versionid": "1", "location": "../files/c1.d81"},
               "d": {"versionid": "1", "location": "../files/d1.d81"},
               "g": {"versionid": "1", "gone": "2026-12-01"}}
    listing = [{"fileid": "a", "versionid": "1", "location": "../files/a1.d81"},     # unchanged
               {"fileid": "b", "versionid": "2", "location": "../files/b2.d81"},     # newer version
               {"fileid": "d", "versionid": "1", "location": "../files/d1x.d81"},    # new file, same version id
               {"fileid": "n", "versionid": "1", "location": "../files/n1.d81"},     # new
               {"fileid": "g", "versionid": "1", "location": "../files/g1.d81"}]     # came back
    r = fn(entries, listing)
    assert sorted(e["fileid"] for e in r["new"]) == ["g", "n"], r["new"]
    assert sorted(o["versionid"] + e["fileid"] for o, e in r["updated"]) == ["1b", "1d"], r["updated"]
    assert [x for x in r["removed"]] == [entries["c"]], r["removed"]
    assert r["unchanged"] == ["a"], r["unchanged"]


class ListingCompare(unittest.TestCase):
    def test_compare(self):
        check_compare(fh.compare_listing)

    def test_control_version_blind(self):
        def broken(entries, listing):          # ignores version ids: must be caught
            r = fh.compare_listing({k: dict(v, versionid="*") for k, v in entries.items()},
                                   [dict(e, versionid="*") for e in listing])
            return r
        with self.assertRaises(AssertionError):
            check_compare(broken)


# ---------------------------------------------------------------- card operations
OLD, NEW, USER = b"old content", b"new content", b"edited by the user"


def check_ops(fn):
    layout = {"GAMES/NEW.D81": {"sha256": sha(NEW), "size": 3},          # new entry
              "GAMES/UPD.D81": {"sha256": sha(NEW), "size": 3},          # newer version, ours unchanged
              "GAMES/USER.D81": {"sha256": sha(NEW), "size": 3},         # newer version, user changed it
              "GAMES/FOREIGN.D81": {"sha256": sha(NEW), "size": 3},      # same name, not ours
              "GAMES/SAME.D81": {"sha256": sha(OLD), "size": 3},         # unchanged
              "GAMES/GONE.D81": {"sha256": sha(OLD), "size": 3},         # ours, deleted by the user
              "GAMES/HALF.D81": {"sha256": sha(NEW), "size": 3},         # interrupted apply
              "MEGA65.D81": {"sha256": sha(NEW), "size": 3}}             # system file
    manifest = {"GAMES/UPD.D81": {"sha256": sha(OLD)}, "GAMES/USER.D81": {"sha256": sha(OLD)},
                "GAMES/SAME.D81": {"sha256": sha(OLD)}, "GAMES/GONE.D81": {"sha256": sha(OLD)},
                "GAMES/HALF.D81": {"sha256": sha(OLD)},
                "DEV/OLDVER.D81": {"sha256": sha(OLD)},                  # superseded, unchanged
                "DEV/OLDUSER.D81": {"sha256": sha(OLD)},                 # superseded, user changed
                "DEV/VANISHED.D81": {"sha256": sha(OLD)},                # superseded, already gone
                "FREEZER.M65": {"sha256": sha(OLD)}}                     # protected even if listed
    card = card_of({"games/upd.d81": OLD, "GAMES/USER.D81": USER, "GAMES/FOREIGN.D81": USER,
                    "GAMES/SAME.D81": OLD, "GAMES/HALF.D81": b"half written", "MEGA65.D81": USER,
                    "DEV/OLDVER.D81": OLD, "DEV/OLDUSER.D81": USER, "FREEZER.M65": OLD,
                    "PARADROID65_MEGA65.d81": USER})
    r = fn(layout, manifest, card, licensed=["GAMES/HALF.D81"])
    assert r["add"] == ["GAMES/NEW.D81"], r
    assert r["replace"] == ["GAMES/HALF.D81", "GAMES/UPD.D81"], r
    assert r["blocked"] == ["GAMES/FOREIGN.D81", "GAMES/USER.D81"], r
    assert r["same"] == ["GAMES/SAME.D81"], r
    assert r["missing"] == ["GAMES/GONE.D81"], r
    assert r["remove"] == [] and sorted(r["left"]) == ["DEV/OLDUSER.D81", "DEV/OLDVER.D81"], r
    assert r["drop"] == ["DEV/VANISHED.D81"], r
    assert sorted(r["skipped_protected"]) == ["FREEZER.M65", "MEGA65.D81"], r
    d = fn(layout, manifest, card, licensed=["GAMES/HALF.D81"], delete=True, readd=True)
    assert d["remove"] == ["DEV/OLDVER.D81"] and d["left"] == ["DEV/OLDUSER.D81"], d
    assert d["add"] == ["GAMES/GONE.D81", "GAMES/NEW.D81"], d
    touched = set(d["add"] + d["replace"] + d["remove"])
    assert not touched & {"MEGA65.D81", "FREEZER.M65", "PARADROID65_MEGA65.d81", "GAMES/USER.D81",
                          "GAMES/FOREIGN.D81", "DEV/OLDUSER.D81"}, touched


class CardOps(unittest.TestCase):
    def test_ops(self):
        check_ops(fh.card_ops)

    def test_control_no_hash_guard(self):
        def broken(layout, manifest, card, licensed=(), delete=False, readd=False):
            # "replace whatever differs" (no manifest / hash guard): must be caught
            return fh.card_ops(layout, {p: {"sha256": card[p.upper()]["sha256"]} if p.upper() in card else v
                                        for p, v in list(manifest.items()) + [(q, {}) for q in layout]
                                        if p.upper() in card or v},
                               card, licensed, delete, readd)
        with self.assertRaises(AssertionError):
            check_ops(broken)

    def test_control_no_protection(self):
        saved = fh.PROTECTED_RE
        fh.PROTECTED_RE = fh.re.compile(r"^$")
        try:
            with self.assertRaises(AssertionError):
                check_ops(fh.card_ops)
        finally:
            fh.PROTECTED_RE = saved

    def test_protected_names(self):
        for p in ("MEGA65.ROM", "mega65.d81", "FREEZER.M65", "HICKUP.M65", "GAMES/X.COR", "UPGRADE.BIT"):
            self.assertTrue(fh.protected(p), p)
        for p in ("GAMES/ARLASOFT-SOCCER/ARLASOC.M65", "GAMES/MEGA65.D81", "INTRO1.D81", "CATALOG.TXT"):
            self.assertFalse(fh.protected(p), p)


# ---------------------------------------------------------------- naming and layout
def fake_d81(path, fill):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "wb") as f:
        f.write(bytes([fill]) * 819200)


class Placement(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()

    def tearDown(self):
        shutil.rmtree(self.d)

    def entry(self, pid, title, files):
        src = os.path.join(self.d, "x", pid)
        for name, fill in files:
            fake_d81(os.path.join(src, name), fill)
        return {"publicid": pid, "title": title, "topdir": "Game" and "GAMES", "filename": files[0][0],
                "content": fh.inventory(src)}, src

    def test_update_keeps_name_new_gets_unique(self):
        rec, src = self.entry("p1", "Chess65", [("chess65.d81", 1)])
        used = fh.used_names(["GAMES/OTHER.D81"])
        out, dropped, dup, note = fh.plan_placement(rec, src, os.path.join(self.d, "pk"), {}, used, {})
        self.assertEqual([o[1] for o in out], ["GAMES/CHESS65.D81"])
        # the next version: the old path is taken out of `used` first -> same name again
        rec2, src2 = self.entry("p1v2", "Chess65", [("chess65.d81", 2)])
        out2, *_ = fh.plan_placement(rec2, src2, os.path.join(self.d, "pk2"), {}, fh.used_names(["GAMES/OTHER.D81"]), {})
        self.assertEqual([o[1] for o in out2], ["GAMES/CHESS65.D81"])
        # another entry with the same file name while the first is placed -> -2
        rec3, src3 = self.entry("p3", "Chess 65 other", [("chess65.d81", 3)])
        out3, *_ = fh.plan_placement(rec3, src3, os.path.join(self.d, "pk3"), {},
                                     fh.used_names(["GAMES/CHESS65.D81"]), {})
        self.assertEqual([o[1] for o in out3], ["GAMES/CHESS65-2.D81"])

    def test_duplicates(self):
        rec, src = self.entry("p4", "Twin", [("a/twin.d81", 5), ("twin.d81", 5), ("other.d81", 6)])
        out, dropped, dup, note = fh.plan_placement(rec, src, os.path.join(self.d, "pk"), {}, fh.used_names([]), {})
        self.assertEqual(len(out), 2, out)               # the identical copy is placed once
        # across entries: bytes already on the card (byhash) are not placed again
        rec5, src5 = self.entry("p5", "Again", [("again.d81", 6)])
        key = (819200, fh.crc_file(os.path.join(src5, "again.d81")))
        out5, _, dup5, note5 = fh.plan_placement(rec5, src5, os.path.join(self.d, "pk5"), {}, fh.used_names([]),
                                                 {key: "GAMES/OTHER.D81"})
        self.assertEqual(out5, [])
        self.assertIn("already on the card", note5)

    def test_names(self):
        self.assertEqual(fh.file_name("Mega Chase.d81"), "MEGA-CHASE.D81")
        self.assertEqual(fh.strict("CSE – The native M65 assembly IDE", 24), "CSE-THE-NATIVE-M65")
        self.assertTrue(len(fh.file_name("x" * 60 + ".d81")) <= 31)

    def test_ftp_commands(self):
        dirs = {"GAMES"}
        ops = [{"op": "put", "path": "GAMES/NEWDIR/A.D81"}, {"op": "put", "path": "GAMES/NEWDIR/B.BIN"},
               {"op": "del", "path": "DEV/OLD.D81"}, {"op": "put", "path": "CATALOG.TXT"}]
        c = fh.ftp_commands(ops, dirs, {"GAMES/NEWDIR/A.D81": "f00000", "GAMES/NEWDIR/B.BIN": "f00001",
                                        "CATALOG.TXT": "f00003"})
        self.assertEqual(c, ['cd "/GAMES"', 'mkdir "NEWDIR"', 'cd "/GAMES/NEWDIR"', 'put f00000 "A.D81"',
                             'put f00001 "B.BIN"', 'cd "/DEV"', 'del "OLD.D81"', 'cd "/"', 'put f00003 "CATALOG.TXT"'])
        self.assertIn("GAMES/NEWDIR", dirs)


# ---------------------------------------------------------------- D81 writer
class D81(unittest.TestCase):
    def test_roundtrip(self):
        d = tempfile.mkdtemp()
        try:
            files = []
            for i, n in enumerate((300, 254, 255, 70000 % 65536, 1)):
                p = os.path.join(d, "p%d.prg" % i)
                with open(p, "wb") as f:
                    f.write(bytes([1, 8]) + bytes((i * 7 + k) & 255 for k in range(n)))
                files.append((p, "prog %d" % i))
            out = os.path.join(d, "t.d81")
            fh.make_d81(out, files, "Test Disk")
            self.assertEqual(os.path.getsize(out), 819200)
            self.assertTrue(fh.hyppo_mountable(out))
            got = fh.read_cbm_files(out)
            self.assertEqual([g[0] for g in got], [b"PROG %d" % i for i in range(5)])
            for (p, _), (n, t, data) in zip(files, got):
                self.assertEqual(t, "PRG")
                self.assertEqual(open(p, "rb").read(), data)
            img = open(out, "rb").read()
            bam = ((40 - 1) * 40 + 1) * 256
            used = sum(40 - img[bam + 16 + 6 * k] for k in range(40)) + \
                sum(40 - img[bam + 256 + 16 + 6 * k] for k in range(40))
            blocks = sum((os.path.getsize(p) + 253) // 254 for p, _ in files)
            self.assertEqual(used, blocks + 4)          # + header, 2 BAM, 1 directory sector
            # control: a broken chain link must show up as different data
            bad = bytearray(img)
            t, s = bad[((40 - 1) * 40 + 3) * 256 + 3], bad[((40 - 1) * 40 + 3) * 256 + 4]
            bad[((t - 1) * 40 + s) * 256 + 1] ^= 1
            with open(out, "wb") as f:
                f.write(bad)
            self.assertNotEqual([g[2] for g in fh.read_cbm_files(out)], [g[2] for g in got])
        finally:
            shutil.rmtree(d)


# ---------------------------------------------------------------- FAT32 reader (the module side)
TOOLS = all(shutil.which(t) for t in ("mkfs.fat", "mcopy", "mmd"))


@unittest.skipUnless(TOOLS, "mkfs.fat / mtools not installed")
class Reader(unittest.TestCase):
    def setUp(self):
        self.d = tempfile.mkdtemp()
        self.img = os.path.join(self.d, "card.img")
        part = os.path.join(self.d, "p1.img")
        with open(part, "wb") as f:
            f.truncate(80 * 1024 * 1024)
        subprocess.run(["mkfs.fat", "-F", "32", "-s", "8", "-n", "TESTCARD", part], check=True, capture_output=True)
        env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
        self.data = {"GAMES/LONG NAME GAME.D81": os.urandom(819200), "GAMES/SHORT.D81": os.urandom(819200),
                     "ROOT.PRG": os.urandom(1000), "EMPTY.TXT": b""}
        subprocess.run(["mmd", "-i", part, "::GAMES"], check=True, env=env)
        for p, b in self.data.items():
            lp = os.path.join(self.d, "src")
            with open(lp, "wb") as f:
                f.write(b)
            subprocess.run(["mcopy", "-i", part, lp, "::" + p], check=True, env=env)
        # MBR with one type 0c entry at sector 2048, as FDISK makes it
        mbr = bytearray(512)
        mbr[446 + 4] = 0x0C
        mbr[446 + 8:446 + 16] = struct.pack("<II", 2048, os.path.getsize(part) // 512)
        mbr[510:512] = b"\x55\xaa"
        with open(self.img, "wb") as f:
            f.write(mbr + bytes(2047 * 512))
            with open(part, "rb") as g:
                shutil.copyfileobj(g, f)

    def tearDown(self):
        shutil.rmtree(self.d)

    def read(self, want="*"):
        r = subprocess.run([sys.executable, "-I", "-", json.dumps({"path": self.img, "hash": want})],
                           input=fh.REMOTE_READER.encode(), capture_output=True, check=True)
        return json.loads(r.stdout)

    def test_listing(self):
        s = self.read()
        self.assertEqual(s["label"], "TESTCARD")
        files = {f["path"]: f for f in s["files"] if not f["dir"]}
        self.assertEqual(set(files), set(self.data))
        for p, b in self.data.items():
            self.assertEqual(files[p]["size"], len(b))
            self.assertEqual(files[p]["sha256"], sha(b))
            self.assertTrue(files[p]["contiguous"], p)

    def fragment(self, path):
        """move the 2nd cluster of `path` to a free cluster far away (FAT edited in the image)"""
        s = self.read(None)
        f = next(x for x in s["files"] if x["path"] == path)
        base = 2048 * 512
        with open(self.img, "r+b") as fd:
            fd.seek(base)
            bs = fd.read(512)
            res, nf, fsz, spc = struct.unpack("<H", bs[14:16])[0], bs[16], struct.unpack("<I", bs[36:40])[0], bs[13]
            fat_off, data_off, cs = base + res * 512, base + (res + nf * fsz) * 512, spc * 512
            c1 = f["first"]
            fd.seek(fat_off + 4 * c1)
            c2 = struct.unpack("<I", fd.read(4))[0] & 0x0FFFFFFF
            fd.seek(fat_off + 4 * c2)
            nxt = struct.unpack("<I", fd.read(4))[0]
            far = s["clusters"] - 10
            fd.seek(data_off + (c2 - 2) * cs)
            blk = fd.read(cs)
            fd.seek(data_off + (far - 2) * cs)
            fd.write(blk)
            for k in range(nf):
                o = fat_off + k * fsz * 512
                fd.seek(o + 4 * c1)
                fd.write(struct.pack("<I", far))
                fd.seek(o + 4 * far)
                fd.write(struct.pack("<I", nxt))
                fd.seek(o + 4 * c2)
                fd.write(struct.pack("<I", 0))

    def test_fragmented_is_reported(self):
        self.fragment("GAMES/SHORT.D81")
        files = {f["path"]: f for f in self.read()["files"]}
        self.assertFalse(files["GAMES/SHORT.D81"]["contiguous"])
        self.assertEqual(files["GAMES/SHORT.D81"]["sha256"], sha(self.data["GAMES/SHORT.D81"]))
        self.assertTrue(files["GAMES/LONG NAME GAME.D81"]["contiguous"])


# ---------------------------------------------------------------- catalogue
class Catalogue(unittest.TestCase):
    def test_text(self):
        class St:
            entries = {"p1": {"title": "Chess65", "version": "1.3", "versionid": "v3", "published": "05 Dec 2026",
                              "author": "someone", "category": "Game", "type": "Board",
                              "description": "<p>A chess game.</p> More text."},
                       "p2": {"title": "Old Tool", "gone": "2026-12-16", "category": "Tool", "type": "Tool"}}
        files = {"GAMES/CHESS65.D81": {"publicid": "p1", "versionid": "v3", "size": 819200},
                 "GAMES/CHESS-OLD.D81": {"publicid": "p1", "versionid": "v1", "version": "1.0", "size": 819200},
                 "UTILS/OLD.D81": {"publicid": "p2", "versionid": "v1", "size": 819200},
                 "CATALOG.TXT": {"kind": "generated", "size": 1}}
        t = fh.catalogue_text(St, files, "2026-12-16 12:00:00")
        self.assertIn("Chess65  v1.3  (05 Dec 2026)  - someone", t)
        self.assertIn("Game/Board.  A chess game.", t)
        self.assertIn("GAMES/CHESS65.D81", t)
        self.assertIn("(no longer on the Filehost)", t)
        self.assertRegex(t, r"GAMES/CHESS-OLD.D81 +819200  \(older version v1.0, left on the card\)")
        self.assertRegex(t, r"GAMES/CHESS65.D81 +819200\r\n")
        self.assertNotIn("CATALOG.TXT ", t)
        self.assertTrue(t.endswith("\r\n"))
        t.encode("ascii")


if __name__ == "__main__":
    unittest.main(verbosity=1)
