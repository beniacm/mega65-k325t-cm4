#!/usr/bin/env python3
"""x16part.py -- give the X16 core its own card inside the MEGA65's SD card (x16-k325t, 2026-12-04).

The MEGA65's card: MBR, p1 FAT32 (type 0C, made by the MEGA65's FDISK), p2 type 41 (the MEGA65 system
partition: freeze slots; never moved or changed).  This tool
  shrink   shrinks p1 IN PLACE (no data moves): the new end must lie beyond every used cluster; BPB
           total sectors (boot sector + its backup), FSInfo free count / next-free hint, MBR length;
           the FAT stays as large as it is, and every FAT entry beyond the new cluster count is
           marked "bad cluster" (0FFFFFF7) in both FATs: the MEGA65 freezer's makedisk searches the
           whole FAT for free space (fdisk_fat32.c) and would otherwise allocate there one day;
  addp3    adds MBR entry 3, type DA ("non-FS data": HYPPO, the freezer, megaflash and CMDR-DOS only
           look at 0B / 0C / 41), from the first 1 MiB boundary after p1 to the sector before p2;
  format   writes the X16's own card into p3: sector 0 of p3 = an MBR with one FAT32 partition (0C)
           at 2048, formatted by mkfs.fat (2 FATs, 32 KB clusters, 32 reserved sectors);
  fill     copies files into the X16's FAT32 (mtools, no mount);
  info     shows all of it, read-only (also while m65io serves the card);
  manifest lists every file of a FAT32 (p1, or the X16's) with size and md5 -- before / after;
  extract  copies files out of a FAT32 image (read-only; e.g. the demo files from the X16 image);
  undo     restores every sector a step changed, from its save directory (in reverse order).  The
           X16 card's area saved by "format" counts as changed once files were put on the X16
           card: undo refuses it then; --force restores it anyway (the X16's files are lost
           with p3 in any case), or --steps shrink,addp3 leaves it as it is (p1 sees free space).

Every writing step is a DRY RUN unless --apply is given; with --apply it first saves every sector it
will change (compressed, with sha256 before / after) into --save DIR, then writes and re-reads.
undo checks that each saved range still holds what the step wrote before it restores it.
On a block device, --apply opens it exclusively: it refuses while m65io serves the card or a
partition is mounted.  Writes are fsync'ed; afterwards: blockdev --flushbufs / --rereadpt."""
import argparse, hashlib, json, os, struct, subprocess, sys, time, zlib

SECTOR = 512
X16_TYPE = 0xDA
BAD = 0x0FFFFFF7


# ---------------------------------------------------------------- device access
class Dev:
    def __init__(self, path, write=False):
        self.path = path
        st = os.stat(path)
        self.isblk = (st.st_mode & 0o170000) == 0o060000
        flags = os.O_RDWR if write else os.O_RDONLY
        if write and self.isblk:
            flags |= os.O_EXCL               # refused while m65io holds it / a partition is mounted
        self.fd = os.open(path, flags)
        self.sectors = os.lseek(self.fd, 0, os.SEEK_END) // SECTOR
        self.journal = None

    def read(self, lba, n=1):
        d = os.pread(self.fd, n * SECTOR, lba * SECTOR)
        if len(d) != n * SECTOR:
            raise IOError("short read at sector %d" % lba)
        return d

    def write(self, lba, data, what):
        assert len(data) % SECTOR == 0
        if self.journal is None:
            raise RuntimeError("write without a journal")
        self.journal.record(self, lba, data, what)
        if os.pwrite(self.fd, data, lba * SECTOR) != len(data):
            raise IOError("short write at sector %d" % lba)

    def sync(self):
        os.fsync(self.fd)


class Journal:
    """save dir: manifest.json (list of ranges, written before each device write) + one zlib file per range"""

    def __init__(self, d, step):
        os.makedirs(d, exist_ok=True)
        self.d, self.step = d, step
        self.mf = os.path.join(d, "manifest.json")
        self.entries = json.load(open(self.mf)) if os.path.exists(self.mf) else []

    def record(self, dev, lba, data, what):
        before = dev.read(lba, len(data) // SECTOR)
        name = "%02d_%s_%d.z" % (len(self.entries), self.step, lba)
        open(os.path.join(self.d, name), "wb").write(zlib.compress(before, 6))
        self.entries.append({"step": self.step, "what": what, "lba": lba, "sectors": len(data) // SECTOR,
                             "file": name, "sha_before": hashlib.sha256(before).hexdigest(),
                             "sha_after": hashlib.sha256(data).hexdigest(), "device": dev.path,
                             "time": time.strftime("%Y-%m-%d %H:%M:%S")})
        tmp = self.mf + ".tmp"
        json.dump(self.entries, open(tmp, "w"), indent=1)
        os.replace(tmp, self.mf)            # the manifest is on disk before the device changes


# ---------------------------------------------------------------- MBR / BPB
def mbr_entries(m):
    if m[510:512] != b"\x55\xAA":
        raise ValueError("sector 0: no partition table (55 AA missing)")
    out = []
    for i in range(4):
        e = m[446 + 16 * i:462 + 16 * i]
        s, l = struct.unpack("<II", e[8:16])
        out.append({"n": i + 1, "boot": e[0], "type": e[4], "start": s, "len": l, "raw": e})
    return out


def set_entry(m, n, typ, start, length):
    m = bytearray(m)
    e = bytes([0, 0, 0, 0, typ, 0, 0, 0]) + struct.pack("<II", start, length)   # LBA only, as FDISK
    m[446 + 16 * (n - 1):462 + 16 * (n - 1)] = e
    return bytes(m)


def bpb(b):
    if b[510:512] != b"\x55\xAA":
        raise ValueError("boot sector: no 55 AA")
    f = {"oem": b[3:11].decode("latin-1"), "bps": struct.unpack("<H", b[11:13])[0], "spc": b[13],
         "res": struct.unpack("<H", b[14:16])[0], "nfats": b[16], "rootent": struct.unpack("<H", b[17:19])[0],
         "tot16": struct.unpack("<H", b[19:21])[0], "tot": struct.unpack("<I", b[32:36])[0],
         "fatsz": struct.unpack("<I", b[36:40])[0], "rootclus": struct.unpack("<I", b[44:48])[0],
         "fsinfo": struct.unpack("<H", b[48:50])[0], "bk": struct.unpack("<H", b[50:52])[0]}
    f["data"] = f["res"] + f["nfats"] * f["fatsz"]
    f["clusters"] = (f["tot"] - f["data"]) // f["spc"] if f["spc"] else 0
    return f


def check_fat32(f, what):
    bad = []
    if f["bps"] != 512: bad.append("bytes/sector %d" % f["bps"])
    if f["nfats"] != 2: bad.append("%d FATs" % f["nfats"])
    if f["rootent"] != 0 or f["tot16"] != 0: bad.append("not FAT32 (root entries / 16-bit total)")
    if f["spc"] == 0 or f["spc"] & (f["spc"] - 1): bad.append("sectors/cluster %d" % f["spc"])
    if f["clusters"] < 65525: bad.append("%d clusters (< 65525: not FAT32)" % f["clusters"])
    if bad:
        raise ValueError("%s: %s" % (what, ", ".join(bad)))


class Fat:
    """FAT32 at sector `base` of dev (read-only helpers)"""

    def __init__(self, dev, base):
        self.dev, self.base = dev, base
        self.b = bpb(dev.read(base))
        self.fat = None
        self.shorts = {}          # walk(): path as yielded -> the entry's 8.3 name as stored (set before
                                  # each yield, so valid right after it)

    def load(self, which=0):
        b = self.b
        raw = self.dev.read(self.base + b["res"] + which * b["fatsz"], b["fatsz"])
        return raw

    def entries(self):
        if self.fat is None:
            raw = self.load(0)
            self.fat = memoryview(raw).cast("I")
        return self.fat

    def chain(self, c):
        fat, out, seen = self.entries(), [], set()
        while 2 <= c < 0x0FFFFFF8:
            if c in seen or c >= len(fat):
                raise ValueError("bad cluster chain at %d" % c)
            seen.add(c)
            out.append(c)
            c = fat[c] & 0x0FFFFFFF
        return out

    def read_clusters(self, cl):
        b = self.b
        out = bytearray()
        for c in cl:
            out += self.dev.read(self.base + b["data"] + (c - 2) * b["spc"], b["spc"])
        return bytes(out)

    def walk(self, c=None, path=""):
        """(path, size, first cluster, is_dir) of every entry, depth first.  Names are the VFAT long
        names where an entry has one (CMDR-DOS writes every name as a long name plus a synthetic
        short one, e.g. "000024C0~A~"), else the 8.3 name with its NT lower-case flags applied."""
        c = self.b["rootclus"] if c is None else c
        d = self.read_clusters(self.chain(c))
        lfn, lfn_sum = {}, None
        for i in range(0, len(d), 32):
            e = d[i:i + 32]
            if e[0] == 0:
                break
            if e[0] == 0xE5:
                lfn = {}
                continue
            if e[11] == 0x0F:                            # long-name entry (part n of the name)
                seq = e[0] & 0x1F
                if e[0] & 0x40:
                    lfn, lfn_sum = {}, e[13]
                chars = e[1:11] + e[14:26] + e[28:32]
                part = ""
                for k in range(0, 26, 2):
                    u = chars[k] | chars[k + 1] << 8
                    if u in (0x0000, 0xFFFF):
                        break
                    part += chr(u)
                lfn[seq] = part
                continue
            if e[11] & 0x08:                             # volume label
                lfn = {}
                continue
            name = e[0:8].decode("latin-1").rstrip()
            ext = e[8:11].decode("latin-1").rstrip()
            if e[12] & 0x08:
                name = name.lower()
            if e[12] & 0x10:
                ext = ext.lower()
            short = name + ("." + ext if ext else "")
            ck = 0
            for b in e[0:11]:
                ck = (((ck & 1) << 7) + (ck >> 1) + b) & 0xFF
            long_name = "".join(lfn[k] for k in sorted(lfn)) if lfn and lfn_sum == ck else ""
            lfn = {}
            if short in (".", ".."):
                continue
            full = path + "/" + (long_name or short)
            rn, rx = e[0:8].decode("latin-1").rstrip(), e[8:11].decode("latin-1").rstrip()
            self.shorts[full] = rn + ("." + rx if rx else "")
            first = struct.unpack("<H", e[20:22])[0] << 16 | struct.unpack("<H", e[26:28])[0]
            size = struct.unpack("<I", e[28:32])[0]
            isdir = bool(e[11] & 0x10)
            yield full, size, first, isdir
            if isdir and first >= 2:
                yield from self.walk(first, full)

    def file_md5(self, first, size):
        h = hashlib.md5()
        if size:
            fat = self.entries()
            b = self.b
            left, c = size, first
            while left > 0:
                if not 2 <= c < 0x0FFFFFF8:
                    raise ValueError("chain ends early")
                n = min(left, b["spc"] * SECTOR)
                h.update(self.dev.read(self.base + b["data"] + (c - 2) * b["spc"], b["spc"])[:n])
                left -= n
                c = fat[c] & 0x0FFFFFFF
        return h.hexdigest()


def used_clusters(fat, lo, hi):
    """nonzero FAT entries in [lo, hi)"""
    return [i for i in range(lo, min(hi, len(fat))) if fat[i]]


# ---------------------------------------------------------------- the card
def find_layout(dev):
    m = dev.read(0)
    ents = mbr_entries(m)
    p1 = [e for e in ents if e["type"] in (0x0B, 0x0C)]
    p2 = [e for e in ents if e["type"] == 0x41]
    p3 = [e for e in ents if e["type"] == X16_TYPE]
    if len(p1) != 1 or p1[0]["n"] != 1:
        raise ValueError("expected exactly one FAT32 partition, as entry 1 (found %s)" % [e["n"] for e in p1])
    return m, ents, p1[0], (p2[0] if p2 else None), (p3[0] if p3 else None)


def cmd_info(a):
    dev = Dev(a.dev)
    m, ents, p1, p2, p3 = find_layout(dev)
    print("%s: %d sectors (%.2f GiB)%s" % (dev.path, dev.sectors, dev.sectors / 2097152, " block device" if dev.isblk else ""))
    for e in ents:
        if e["type"] or e["len"]:
            print("  entry %d: type %02x boot %02x  sectors %d .. %d (%d, %.2f GiB)" % (
                e["n"], e["type"], e["boot"], e["start"], e["start"] + e["len"] - 1, e["len"], e["len"] / 2097152))
    f = Fat(dev, p1["start"])
    b = f.b
    print("  p1 FAT32: OEM %r, %d sectors/cluster, %d reserved, FAT %d sectors x %d, total %d (MBR %d), "
          "%d clusters, root cluster %d, FSInfo %d, backup boot %d" % (
              b["oem"], b["spc"], b["res"], b["fatsz"], b["nfats"], b["tot"], p1["len"], b["clusters"],
              b["rootclus"], b["fsinfo"], b["bk"]))
    fat = f.entries()
    used = [i for i in range(2, b["clusters"] + 2) if fat[i]]
    hi = used[-1] if used else 1
    fi = dev.read(p1["start"] + b["fsinfo"])
    beyond = used_clusters(fat, b["clusters"] + 2, len(fat))
    print("  p1 FAT: %d clusters used (%.2f GiB), highest used cluster %d -> p1 must keep >= %d sectors; "
          "FSInfo free %d next %d; FAT entries past the cluster count: %d nonzero%s" % (
              len(used), len(used) * b["spc"] / 2097152, hi, b["data"] + (hi - 1) * b["spc"],
              struct.unpack("<I", fi[488:492])[0], struct.unpack("<I", fi[492:496])[0], len(beyond),
              " (all %08x)" % fat[beyond[0]] if beyond and all(fat[i] == fat[beyond[0]] for i in beyond[:4096]) else ""))
    if p3:
        try:
            inner = mbr_entries(dev.read(p3["start"]))
            for e in inner:
                if e["type"]:
                    print("  p3 inner entry %d: type %02x sectors %d +%d (card sector %d)" % (
                        e["n"], e["type"], e["start"], e["len"], p3["start"] + e["start"]))
                    if e["type"] in (0x0B, 0x0C):
                        x = Fat(dev, p3["start"] + e["start"]).b
                        print("  p3 inner FAT32: OEM %r, %d sectors/cluster, FAT %d x %d, total %d, %d clusters" % (
                            x["oem"], x["spc"], x["fatsz"], x["nfats"], x["tot"], x["clusters"]))
        except ValueError as ex:
            print("  p3: %s" % ex)


def plan_shrink(dev, n_new):
    m, ents, p1, p2, p3 = find_layout(dev)
    if p3:
        raise ValueError("entry %d is already the X16 partition: nothing to shrink" % p3["n"])
    S, L = p1["start"], p1["len"]
    f = Fat(dev, S)
    b = f.b
    check_fat32(b, "p1")
    boot = dev.read(S)
    if b["tot"] != L:
        raise ValueError("p1: BPB total %d != MBR length %d" % (b["tot"], L))
    if not (b["data"] + 65525 * b["spc"] <= n_new < L):
        raise ValueError("new p1 length %d outside %d .. %d" % (n_new, b["data"] + 65525 * b["spc"], L - 1))
    if (S + n_new) % 2048:
        raise ValueError("p1 would end at sector %d: the X16 partition would not start on a 1 MiB boundary"
                         % (S + n_new - 1))
    if b["bk"]:
        if dev.read(S + b["bk"]) != boot:
            raise ValueError("backup boot sector (%d) differs from the boot sector" % b["bk"])
    fi = dev.read(S + b["fsinfo"])
    if fi[0:4] != b"RRaA" or fi[484:488] != b"rrAa":
        raise ValueError("FSInfo signature missing")
    newc = (n_new - b["data"]) // b["spc"]
    fat0, fat1 = f.load(0), f.load(1)
    e0, e1 = memoryview(fat0).cast("I"), memoryview(fat1).cast("I")
    total_entries = len(e0)
    lo = newc + 2
    u0, u1 = used_clusters(e0, lo, total_entries), used_clusters(e1, lo, total_entries)
    if u0 or u1:
        raise ValueError("clusters in use beyond the new end: FAT1 %d entries (first %s), FAT2 %d" % (
            len(u0), u0[:5], len(u1)))
    if b["rootclus"] >= lo:
        raise ValueError("root directory cluster beyond the new end")
    free = sum(1 for i in range(2, lo) if e0[i] == 0)
    nxt = struct.unpack("<I", fi[492:496])[0]
    # writes, in a crash-safe order (each intermediate state is a consistent file system)
    w = []
    for k, fat in ((0, fat0), (1, fat1)):
        a = bytearray(fat)
        mv = memoryview(a).cast("I")
        for i in range(lo, total_entries):
            mv[i] = BAD
        first_sec = (lo * 4) // SECTOR
        w.append((S + b["res"] + k * b["fatsz"] + first_sec, bytes(a[first_sec * SECTOR:]),
                  "FAT%d entries %d..%d = %08x (past the new end)" % (k + 1, lo, total_entries - 1, BAD)))
    fi2 = bytearray(fi)
    fi2[488:492] = struct.pack("<I", free)
    if not 2 <= nxt < lo:
        fi2[492:496] = struct.pack("<I", 0xFFFFFFFF)
    w.append((S + b["fsinfo"], bytes(fi2), "FSInfo free %d -> %d, next %d -> %d" % (
        struct.unpack("<I", fi[488:492])[0], free, nxt, struct.unpack("<I", fi2[492:496])[0])))
    boot2 = bytearray(boot)
    boot2[32:36] = struct.pack("<I", n_new)
    if b["bk"]:
        w.append((S + b["bk"], bytes(boot2), "backup boot sector: total %d -> %d" % (L, n_new)))
    w.append((S, bytes(boot2), "boot sector: total %d -> %d" % (L, n_new)))
    m2 = bytearray(m)
    m2[446 + 12:446 + 16] = struct.pack("<I", n_new)
    w.append((0, bytes(m2), "MBR entry 1 length %d -> %d (sectors %d..%d)" % (L, n_new, S, S + n_new - 1)))
    info = "p1 %d+%d -> %d+%d: clusters %d -> %d, free clusters after %d (%.2f GiB); %d FAT entries marked bad" % (
        S, L, S, n_new, b["clusters"], newc, free, free * b["spc"] / 2097152, total_entries - lo)
    return w, info


def plan_addp3(dev, typ=X16_TYPE):
    m, ents, p1, p2, p3 = find_layout(dev)
    if p3:
        raise ValueError("entry %d already has type %02x" % (p3["n"], typ))
    if ents[2]["type"] or ents[2]["len"] or ents[2]["start"]:
        raise ValueError("MBR entry 3 is not empty")
    b = bpb(dev.read(p1["start"]))
    if b["tot"] != p1["len"]:
        raise ValueError("p1: BPB total %d != MBR length %d (shrink first)" % (b["tot"], p1["len"]))
    start = -(-(p1["start"] + p1["len"]) // 2048) * 2048
    nxt = [e["start"] for e in ents if (e["type"] or e["len"]) and e["start"] >= start]
    end = min(nxt) if nxt else dev.sectors
    length = end - start
    if length < 131072:
        raise ValueError("only %d sectors between p1 and the next partition: < 64 MiB" % length)
    for e in ents:
        if (e["type"] or e["len"]) and e["start"] < start + length and start < e["start"] + e["len"]:
            raise ValueError("overlaps entry %d" % e["n"])
    m2 = set_entry(m, 3, typ, start, length)
    return [(0, m2, "MBR entry 3: type %02x sectors %d..%d (%d, %.2f GiB)" % (
        typ, start, start + length - 1, length, length / 2097152))], (start, length)


def x16_window(dev):
    m, ents, p1, p2, p3 = find_layout(dev)
    if not p3:
        raise ValueError("no X16 partition (type %02x) in the MBR" % X16_TYPE)
    return p3["start"], p3["len"]


def x16_fs_offset(dev):
    """card sector of the X16's FAT32 (inside p3) and its length"""
    s, l = x16_window(dev)
    inner = mbr_entries(dev.read(s))
    e = inner[0]
    if e["type"] not in (0x0B, 0x0C) or e["start"] + e["len"] > l:
        raise ValueError("p3 sector 0: no FAT32 entry 1 inside the window")
    return s + e["start"], e["len"]


# ---------------------------------------------------------------- commands
def apply_writes(dev, writes, save, step, apply):
    for lba, data, what in writes:
        print("  %s sector %d (+%d): %s" % ("WRITE" if apply else "would write", lba, len(data) // SECTOR, what))
    if not apply:
        print("  dry run: nothing written (add --apply)")
        return
    dev.journal = Journal(save, step)
    for lba, data, what in writes:
        dev.write(lba, data, what)
    dev.sync()
    for lba, data, what in writes:
        if dev.read(lba, len(data) // SECTOR) != data:
            raise IOError("read-back differs at sector %d" % lba)
    print("  written, synced and read back; undo: x16part.py undo %s --dev %s --apply" % (save, dev.path))


def need_save(a):
    if a.apply and not a.save:
        raise SystemExit("--apply needs --save DIR")


def cmd_shrink(a):
    need_save(a)
    dev = Dev(a.dev, write=a.apply)
    writes, info = plan_shrink(dev, a.p1_sectors)
    print("shrink: " + info)
    apply_writes(dev, writes, a.save, "shrink", a.apply)


def cmd_addp3(a):
    need_save(a)
    dev = Dev(a.dev, write=a.apply)
    writes, _ = plan_addp3(dev)
    apply_writes(dev, writes, a.save, "addp3", a.apply)


def cmd_format(a):
    need_save(a)
    dev = Dev(a.dev, write=a.apply)
    s, l = x16_window(dev)
    inner_start, inner_len = 2048, l - 2048
    spc = a.spc
    while spc > 1 and inner_len // spc < 65536 + 1024:  # FAT32 needs >= 65525 clusters
        spc //= 2
    if inner_len // spc < 65536 + 1024:
        raise ValueError("p3 too small for FAT32 (%d sectors)" % inner_len)
    clusters = inner_len // spc
    fatsz_max = -(-(clusters + 2) * 4 // SECTOR)
    span = inner_start + 32 + 2 * fatsz_max + spc        # everything mkfs.fat writes
    m = bytearray(SECTOR)
    m = set_entry(bytes(m[:510]) + b"\x55\xAA", 1, 0x0C, inner_start, inner_len)
    print("format: X16 card = p3 (card sectors %d..%d): sector 0 MBR, FAT32 at %d (+%d sectors, %.2f GiB), "
          "%d sectors/cluster (%d KB), about %d clusters" % (s, s + l - 1, inner_start, inner_len,
                                                            inner_len / 2097152, spc, spc // 2, clusters))
    mk = ["mkfs.fat", "-F", "32", "-S", "512", "-s", str(spc), "-f", "2", "-R", "32", "-h", str(inner_start),
          "-n", a.label, "--offset=%d" % (s + inner_start), "-I", a.dev, str(inner_len // 2)]
    print("  would save card sectors %d..%d (all mkfs.fat writes), write the MBR at %d, run: %s" % (
        s, s + span - 1, s, " ".join(mk)))
    if not a.apply:
        print("  dry run: nothing written (add --apply)")
        return
    dev.journal = Journal(a.save, "format")
    first = len(dev.journal.entries)
    dev.write(s, dev.read(s, span), "save of the X16 card's first %d sectors (mkfs.fat area)" % span)
    dev.write(s, m, "p3 sector 0: MBR with FAT32 entry at %d" % inner_start)
    dev.sync()
    os.close(dev.fd)                                     # mkfs.fat opens the device itself
    r = subprocess.run(mk, capture_output=True, text=True)
    print("  " + (r.stdout + r.stderr).strip().replace("\n", "\n  "))
    if r.returncode:
        raise SystemExit("mkfs.fat failed")
    d2 = Dev(a.dev)
    # record what mkfs wrote as the "after" state of the save range (undo then checks it)
    j = Journal(a.save, "format")
    j.entries[first]["sha_after"] = hashlib.sha256(d2.read(s, span)).hexdigest()
    j.entries[first + 1]["note"] = "superseded: inside the range of the entry before (undo restores that one)"
    json.dump(j.entries, open(j.mf, "w"), indent=1)
    x = Fat(d2, s + inner_start).b
    print("  X16 FAT32: %d sectors/cluster, FAT %d x %d, %d clusters, %.2f GiB" % (
        x["spc"], x["fatsz"], x["nfats"], x["clusters"], x["clusters"] * x["spc"] / 2097152))


def mtools_target(a):
    dev = Dev(a.dev)
    off, _ = x16_fs_offset(dev)
    return "%s@@%d" % (a.dev, off * SECTOR)


def cmd_fill(a):
    tgt = mtools_target(a)
    env = dict(os.environ, MTOOLS_SKIP_CHECK="1")
    for f in a.files:
        cmd = ["mcopy", "-i", tgt, "-o", "-D", "o", f, "::/" + (a.to.strip("/") + "/" if a.to else "")]
        print(("  " if a.apply else "  would run: ") + " ".join(cmd), flush=True)
        if a.apply:
            subprocess.run(cmd, env=env, check=True)
    if a.apply:
        os.sync()
        subprocess.run(["mdir", "-i", tgt, "::/" + (a.to or "")], env=env)
    else:
        print("  dry run: nothing written (add --apply)")


def cmd_manifest(a):
    dev = Dev(a.dev)
    if a.which == "p1":
        m, ents, p1, p2, p3 = find_layout(dev)
        base = p1["start"]
    else:
        base, _ = x16_fs_offset(dev)
    f = Fat(dev, base)
    n = 0
    out = open(a.out, "w") if a.out else sys.stdout
    for path, size, first, isdir in f.walk():
        out.write("%s %s %d %s\n" % ("D" if isdir else "F", path, size, "-" if isdir else f.file_md5(first, size)))
        n += 1
    if a.out:
        out.close()
        print("%d entries -> %s" % (n, a.out))


def cmd_extract(a):
    """copy files out of a FAT32 at sector --fs-sector of an image / device (read-only; for images
    whose BPB mtools 4.0.32 misreads, e.g. a 16-bit total sector count on FAT32)"""
    dev = Dev(a.src)
    f = Fat(dev, a.fs_sector)
    want = {p.upper().lstrip("/"): p for p in a.files}
    found = 0
    for path, size, first, isdir in f.walk():
        key = path.lstrip("/").upper()
        if key in want and not isdir:
            data = bytearray()
            fat, c, left = f.entries(), first, size
            while left > 0:
                n = min(left, f.b["spc"] * SECTOR)
                data += dev.read(f.base + f.b["data"] + (c - 2) * f.b["spc"], f.b["spc"])[:n]
                left -= n
                c = fat[c] & 0x0FFFFFFF
            out = os.path.join(a.to, path.split("/")[-1])
            open(out, "wb").write(data)
            print("  %s -> %s (%d bytes, md5 %s)" % (path, out, size, hashlib.md5(data).hexdigest()))
            found += 1
    if found != len(want):
        raise ValueError("%d of %d files found" % (found, len(want)))


def cmd_undo(a):
    mf = os.path.join(a.save, "manifest.json")
    entries = json.load(open(mf))
    steps = a.steps.split(",") if a.steps else None
    dev = Dev(a.dev, write=a.apply)
    overlay = {}                         # dry run: what the restores before this one would have written

    def cur_range(lba, n):
        d = bytearray(dev.read(lba, n))
        for k, v in overlay.items():
            if lba <= k < lba + n:
                d[(k - lba) * SECTOR:(k - lba + 1) * SECTOR] = v
        return bytes(d)

    done = 0
    for e in reversed(entries):          # last write first: each check sees the state that step left
        if e.get("note", "").startswith("superseded") or (steps and e["step"] not in steps):
            continue
        cur = hashlib.sha256(cur_range(e["lba"], e["sectors"])).hexdigest()
        before = zlib.decompress(open(os.path.join(a.save, e["file"]), "rb").read())
        state = ("written by the step" if cur == e["sha_after"] else
                 "already original" if cur == e["sha_before"] else "CHANGED SINCE")
        print("  %s sector %d (+%d) %s: %s" % (e["step"], e["lba"], e["sectors"], e["what"], state))
        if state == "CHANGED SINCE" and not a.force:
            raise SystemExit("refusing: sector %d changed after the step (--force restores it anyway)%s" % (
                e["lba"], "; restored so far: %d ranges" % done if a.apply else ""))
        if state == "already original":
            continue
        if a.apply:
            if os.pwrite(dev.fd, before, e["lba"] * SECTOR) != len(before):
                raise IOError("short write")
            dev.sync()
            if dev.read(e["lba"], e["sectors"]) != before:
                raise IOError("read-back differs at %d" % e["lba"])
        else:
            for i in range(e["sectors"]):
                overlay[e["lba"] + i] = before[i * SECTOR:(i + 1) * SECTOR]
        done += 1
    print("  %s %d ranges" % ("restored" if a.apply else "dry run: nothing restored (add --apply); would restore", done))


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sp = ap.add_subparsers(dest="cmd", required=True)
    p = sp.add_parser("info"); p.add_argument("dev")
    p = sp.add_parser("shrink"); p.add_argument("dev"); p.add_argument("--p1-sectors", type=int, required=True)
    p.add_argument("--save"); p.add_argument("--apply", action="store_true")
    p = sp.add_parser("addp3"); p.add_argument("dev"); p.add_argument("--save"); p.add_argument("--apply", action="store_true")
    p = sp.add_parser("format"); p.add_argument("dev"); p.add_argument("--save"); p.add_argument("--apply", action="store_true")
    p.add_argument("--spc", type=int, default=64,
                   help="sectors per cluster (default 64 = 32 KB; halved until FAT32 has >= 65525 clusters)")
    p.add_argument("--label", default="X16")
    p = sp.add_parser("fill"); p.add_argument("dev"); p.add_argument("files", nargs="+"); p.add_argument("--to", default="")
    p.add_argument("--apply", action="store_true")
    p = sp.add_parser("manifest"); p.add_argument("dev"); p.add_argument("which", choices=("p1", "x16"))
    p.add_argument("--out")
    p = sp.add_parser("extract"); p.add_argument("src"); p.add_argument("files", nargs="+")
    p.add_argument("--fs-sector", type=int, default=2048); p.add_argument("--to", default=".")
    p = sp.add_parser("undo"); p.add_argument("save"); p.add_argument("--dev", required=True)
    p.add_argument("--apply", action="store_true"); p.add_argument("--force", action="store_true")
    p.add_argument("--steps", help="only these steps (comma list of shrink, addp3, format); default all")
    a = ap.parse_args()
    try:
        {"info": cmd_info, "shrink": cmd_shrink, "addp3": cmd_addp3, "format": cmd_format, "fill": cmd_fill,
         "manifest": cmd_manifest, "extract": cmd_extract, "undo": cmd_undo}[a.cmd](a)
    except (ValueError, IOError, OSError) as e:
        raise SystemExit("x16part: %s" % e)


if __name__ == "__main__":
    main()
