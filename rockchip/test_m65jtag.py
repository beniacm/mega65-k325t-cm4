#!/usr/bin/env python3
"""test_m65jtag.py -- m65jtag.py (JTAG SRAM loader) and m65cores.py (core registry), on the PC.

  python3 rockchip/test_m65jtag.py [DIR] [--work WORKDIR]

No USB, no SPI: a fake cable drives a bit-level model of one XC7K325T TAP (IR capture, IDCODE,
BYPASS, JPROGRAM, CFG_IN, CFG_OUT/STAT, JSTART; the model is DONE only after the complete data of
the file it was given) behind the same shift() / shift_bytes() calls the real cable has; synthetic
.bit files are written to WORKDIR.  Checks, each with its failing control:
  - the cable's 4-bit transfer encoding and the TDO word layout (both directions, all lengths 1..70);
  - file checks: a good file passes; wrong part name, wrong IDCODE packet, truncated data, a
    non-.bit file are refused before any JTAG activity (the fake records no shift at all);
  - chain check: one XC7K325T passes; another IDCODE or a second device is refused before JPROGRAM;
  - load: a good file ends DONE with a clean STAT (exit 0); the same file truncated and forced
    through ends DONE = 0 and exit 5; a bridge that does not answer gives exit 8;
  - the lock: a second run while one holds it answers busy (exit 6) and touches nothing;
  - no instruction other than IDCODE, BYPASS, JPROGRAM, CFG_IN, CFG_OUT, JSTART is ever loaded;
  - the registry: defaults without a file, JTAG lines, bad lines reported and skipped, flash lines
    only as titles, duplicate names, re-read on change.
Exit 0 = all PASS."""
import io
import os
import sys
import tempfile
import contextlib

HERE = os.path.dirname(os.path.abspath(__file__))
argv = list(sys.argv[1:])
WORK = None
if "--work" in argv:
    i = argv.index("--work")
    WORK = os.path.abspath(argv[i + 1])
    del argv[i:i + 2]
DIR = os.path.abspath(argv[0]) if argv else HERE
WORK = WORK or tempfile.mkdtemp(prefix="m65jtag")
os.makedirs(WORK, exist_ok=True)
sys.dont_write_bytecode = True
sys.path.insert(0, DIR)
import m65jtag as J  # noqa: E402
import m65cores as R  # noqa: E402

fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


# ---------------------------------------------------------------- a model of the device
TLR, RTI, SDR, CDR, SHDR, E1DR, PDR, E2DR, UDR, SIR, CIR, SHIR, E1IR, PIR, E2IR, UIR = range(16)
NEXT = {TLR: (RTI, TLR), RTI: (RTI, SDR), SDR: (CDR, SIR), CDR: (SHDR, E1DR), SHDR: (SHDR, E1DR),
        E1DR: (PDR, UDR), PDR: (PDR, E2DR), E2DR: (SHDR, UDR), UDR: (RTI, SDR), SIR: (CIR, TLR),
        CIR: (SHIR, E1IR), SHIR: (SHIR, E1IR), E1IR: (PIR, UIR), PIR: (PIR, E2IR), E2IR: (SHIR, UIR),
        UIR: (RTI, SDR)}


class FakeFpga:
    def __init__(self, expect_data, idcode=0x43651093, devices=1):
        self.expect = expect_data
        self.idcode, self.devices = idcode, devices
        self.state = TLR
        self.ir = J.IR_IDCODE
        self.irs = []                       # every instruction loaded
        self.done = 1
        self.init = 1
        self.cfg = bytearray()
        self.cfg_bits = []
        self.sr = []
        self.shifts = 0
        self.flash_pending = False
        self.from_flash = False

    def capture_ir(self):
        return 0x01 | self.init << 4 | self.done << 5

    def stat(self):
        return (self.done << 14) | (self.init << 11) | (1 << 12) | (1 << 8)

    def dr_value(self):
        if self.ir == J.IR_IDCODE:
            return [(self.idcode >> i) & 1 for i in range(32)]
        if self.ir == J.IR_CFG_OUT:
            s = self.stat()
            return [(s >> (31 - i)) & 1 for i in range(32)]
        return [0]

    def clock(self, tms, tdi):
        """one TCK; returns TDO (sampled in the shift state before the move)"""
        tdo = 0
        if self.state == SHIR:
            tdo = self.sr.pop(0) if self.sr else 0
            self.sr.append(tdi)
        elif self.state == SHDR:
            if self.ir == J.IR_CFG_IN:
                self.cfg_bits.append(tdi)
            else:
                tdo = self.sr.pop(0) if self.sr else 1
                self.sr.append(tdi)
        self.state = NEXT[self.state][tms]
        if self.state == TLR:
            self.ir = J.IR_IDCODE
            if self.flash_pending:          # JPROGRAM, then no CFG_IN: master SPI loads flash slot 0
                self.flash_pending = False
                self.done, self.from_flash = 1, True
        elif self.state == CIR:
            c = self.capture_ir()
            self.sr = [(c >> i) & 1 for i in range(J.IR_LEN)]
        elif self.state == CDR:
            second = [(0x0362D093 >> i) & 1 for i in range(32)]       # a second device's IDCODE
            self.sr = self.dr_value() + (second if self.devices > 1 and self.ir == J.IR_IDCODE else [])
            self.cfg_bits = []
        elif self.state == UIR:
            self.ir = sum(b << i for i, b in enumerate(self.sr[-J.IR_LEN:]))
            self.irs.append(self.ir)
            if self.ir == J.IR_JPROGRAM:
                self.done, self.cfg, self.from_flash = 0, bytearray(), False
                self.flash_pending = True
            elif self.ir != J.IR_BYPASS:
                self.flash_pending = False
            if self.ir == J.IR_JSTART and bytes(self.cfg) == self.expect:
                self.done = 1
        elif self.state == UDR and self.ir == J.IR_CFG_IN:
            b = self.cfg_bits
            data = bytes(sum(b[i + k] << (7 - k) for k in range(8)) for i in range(0, len(b) - 7, 8))
            if not data.startswith(J.SYNC.to_bytes(4, "big")):     # (the STAT read's words: not data)
                self.cfg += data
        return tdo


class FakeCable:
    def __init__(self, fpga):
        self.f = fpga
        self.closed = False

    def shift(self, tms, tdi, cap=False):
        self.f.shifts += 1
        out = [self.f.clock(t, d) for t, d in zip(tms, tdi)]
        return out if cap else []

    def shift_bytes(self, data, progress=None):
        self.f.shifts += 1
        for b in data:
            for k in range(8):
                self.f.clock(0, (b >> (7 - k)) & 1)
        if progress:
            progress(len(data))

    def close(self):
        self.closed = True

    # what cable_info() prints
    pid, fw_version, cpld_version, speed_class, hz, status, fw_uploaded = 0x13, 0x6109, 0, "fake", 12000000, 0x43, False


def bitfile(path, part="7k325tffg676", idcode=0x43651093, data_len=3000, truncate=0, sync=True):
    body = bytearray(b"\xff" * 16 + (J.SYNC.to_bytes(4, "big") if sync else b"\0" * 4)
                     + b"\x20\x00\x00\x00" + b"\x30\x01\x80\x01" + idcode.to_bytes(4, "big"))
    body += bytes((i * 7 + 3) & 0xFF for i in range(data_len - len(body)))
    hdr = b"\x00\x09\x0f\xf0\x0f\xf0\x0f\xf0\x0f\xf0\x00\x00\x01"
    for k, v in (("a", "test_top;UserID=0XFFFFFFFF"), ("b", part), ("c", "2026/12/09"), ("d", "12:00:00")):
        s = v.encode() + b"\0"
        hdr += k.encode() + len(s).to_bytes(2, "big") + s
    hdr += b"e" + len(body).to_bytes(4, "big")
    open(path, "wb").write(hdr + bytes(body[:len(body) - truncate]))
    return bytes(body)


def run(args, fpga, bridge=lambda t, expect=None: expect):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        rc = J.main(args + ["--lock", os.path.join(WORK, "jtag.lock")],
                    cable_factory=lambda: FakeCable(fpga), bridge=bridge)
    return rc, out.getvalue()


# ---------------------------------------------------------------- 1. the cable's wire format
def device_side(enc, n):
    """the cable as documented: per 4-bit group, byte 0 = TDI b0..3 | TMS b4..7, byte 1 = TCK | TDO-read"""
    tms, tdi, tck, cap = [], [], [], []
    for i in range(n):
        g, k = (i >> 2) * 2, i & 3
        tdi.append(enc[g] >> k & 1)
        tms.append(enc[g] >> (4 + k) & 1)
        tck.append(enc[g + 1] >> k & 1)
        cap.append(enc[g + 1] >> (4 + k) & 1)
    return tms, tdi, tck, cap


def tdo_words(bits):
    """the device's TDO answer for these bits: 32-bit LE words, last group in 16 bits if <= 16"""
    raw, i = b"", 0
    while i < len(bits):
        group = bits[i:i + 32]
        size = 32 if len(group) > 16 else 16
        reg = sum(b << (size - len(group) + k) for k, b in enumerate(group))
        raw += reg.to_bytes(size // 8, "little")
        i += 32
    return raw


ok_enc = ok_dec = True
for n in range(1, 71):
    tms = [(i * 5 + n) % 3 == 0 for i in range(n)]
    tdi = [(i * 3 + n) % 2 for i in range(n)]
    tms = [int(x) for x in tms]
    enc = J.encode_bits(tms, tdi, [1] * n)
    t2, d2, k2, c2 = device_side(enc, n)
    ok_enc &= (t2, d2, k2, c2) == (tms, tdi, [1] * n, [1] * n) and len(enc) == ((n + 3) // 4) * 2
    raw = tdo_words(tdi)
    ok_dec &= J.decode_tdo(raw, n) == tdi and len(raw) == J.rx_len(n)
check(ok_enc, "encode_bits: TMS / TDI / TCK / TDO-read nibbles as documented, lengths 1..70")
check(ok_dec, "decode_tdo / rx_len: 32-bit LE words, last group <= 16 bits in a 16-bit word, 1..70")
data = bytes(range(256))
bits = [(b >> (7 - k)) & 1 for b in data for k in range(8)]
check(J.encode_bytes(data) == J.encode_bits([0] * len(bits), bits, None),
      "encode_bytes (table path) == encode_bits for every byte value, MSB first")
check(J.decode_tdo(tdo_words([1, 0, 0]), 3) != [0, 0, 1],
      "control: a reversed group is not what decode_tdo returns")

# ---------------------------------------------------------------- 2. file checks
good = os.path.join(WORK, "good.bit")
gdata = bitfile(good)
for name, kw, want in (("wrongpart", {"part": "7a100tcsg324"}, "is not the 7k325t"),
                       ("wrongid", {"idcode": 0x13631093}, "is not the XC7K325T's"),
                       ("truncated", {"truncate": 700}, "truncated"),
                       ("nosync", {"sync": False}, "no sync word")):
    p = os.path.join(WORK, name + ".bit")
    bitfile(p, **kw)
    f = FakeFpga(gdata)
    rc, out = run(["load", p, "--expect-core", "5"], f)
    check(rc == J.EXIT_FILE and want in out and f.shifts == 0,
          "%s file refused before any JTAG activity (exit %d, %d shifts)" % (name, rc, f.shifts))
p = os.path.join(WORK, "notbit.bit")
open(p, "wb").write(b"hello, not a bitstream at all" * 10)
f = FakeFpga(gdata)
rc, out = run(["load", p], f)
check(rc == J.EXIT_FILE and f.shifts == 0, "a non-.bit file is refused (exit %d)" % rc)
rc, out = run(["check", good], FakeFpga(gdata))
check(rc == 0, "control: the good file passes `check`")

# ---------------------------------------------------------------- 3. chain, load, failure, bridge
f = FakeFpga(gdata, idcode=0x43631093)
rc, out = run(["load", good, "--expect-core", "5"], f)
check(rc == J.EXIT_CABLE and J.IR_JPROGRAM not in f.irs and f.done == 1,
      "another device (IDCODE 0x43631093): refused before JPROGRAM, the FPGA untouched")
f = FakeFpga(gdata, devices=2)
rc, out = run(["load", good, "--expect-core", "5"], f)
check(rc == J.EXIT_CABLE and J.IR_JPROGRAM not in f.irs, "two devices in the chain: refused before JPROGRAM")
f = FakeFpga(gdata)
rc, out = run(["load", good, "--expect-core", "5"], f)
check(rc == 0 and f.done == 1 and "result ok" in out and "core=5" in out and "progress 100" in out,
      "good file: DONE, clean STAT, bridge core 5, progress to 100 (exit %d)" % rc)
check(set(f.irs) <= {J.IR_IDCODE, J.IR_BYPASS, J.IR_JPROGRAM, J.IR_CFG_IN, J.IR_CFG_OUT, J.IR_JSTART},
      "only IDCODE / BYPASS / JPROGRAM / CFG_IN / CFG_OUT / JSTART were loaded: %s"
      % sorted(set("%02x" % i for i in f.irs)))
check(J.IR_CFG_OUT in f.irs and f.irs.index(J.IR_JPROGRAM) < f.irs.index(J.IR_JSTART),
      "order: JPROGRAM before JSTART; STAT read through CFG_OUT")
trunc = os.path.join(WORK, "trunc.bit")
bitfile(trunc, truncate=700)
f = FakeFpga(gdata)
rc, out = run(["load", trunc, "--expect-core", "5", "--unchecked-length", "--no-recover"], f)
check(rc == J.EXIT_FAILED and f.done == 0 and "why=not_configured" in out and "done=0" in out
      and "recovered=0" in out, "truncated data forced through, --no-recover: DONE 0, exit 5, left unconfigured")
f = FakeFpga(gdata)
rc, out = run(["load", trunc, "--expect-core", "5", "--unchecked-length"], f)
check(rc == J.EXIT_FAILED and f.done == 1 and f.from_flash and "recovered=1" in out,
      "truncated data forced through: exit 5, then JPROGRAM alone: flash slot 0 runs (recovered=1)")
f = FakeFpga(gdata)
rc, out = run(["load", trunc, "--expect-core", "5", "--unchecked-length"], f,
              bridge=lambda t, expect=None: None)
check(rc == J.EXIT_FAILED and "recovered=0" in out,
      "control: recovery whose bridge never answers is not reported as recovered")
f = FakeFpga(gdata)
rc, out = run(["load", good, "--expect-core", "5"], f)
after_load = f.from_flash
rc2, out2 = run(["reboot", "--expect-core", "1"], f)
check(rc == 0 and not after_load and rc2 == 0 and f.from_flash and "core=1" in out2,
      "reboot after a JTAG load: JPROGRAM alone, the flash configuration runs (exit %d)" % rc2)
check(not FakeFpga(gdata).from_flash, "control: a fresh model is not marked as loaded from flash")
f = FakeFpga(gdata)
rc, out = run(["load", good, "--expect-core", "6"], f, bridge=lambda t, expect=None: None)
check(rc == J.EXIT_BRIDGE and f.done == 1 and "why=bridge" in out,
      "configured but no bridge answer with the expected core: exit 8")
f = FakeFpga(gdata)
rc, out = run(["selftest"], f)
check(rc == 0 and J.IR_JPROGRAM not in f.irs and J.IR_CFG_IN in f.irs and "stat=" in out,
      "selftest: IDCODE + STAT, no JPROGRAM (configuration untouched)")

# ---------------------------------------------------------------- 4. the lock
lockp = os.path.join(WORK, "jtag.lock")
with J.Lock(lockp):
    f = FakeFpga(gdata)
    rc, out = run(["load", good], f)
    check(rc == J.EXIT_BUSY and f.shifts == 0 and "why=busy" in out,
          "a second run while the lock is held: busy (exit 6), no JTAG activity")
f = FakeFpga(gdata)
rc, out = run(["load", good], f)
check(rc == 0, "control: after the lock is released the same load runs (exit %d)" % rc)

# ---------------------------------------------------------------- 5. the registry
cores, probs = R.parse("", "x16")
check([(c.name, c.id, c.src) for c in cores] == [("mega65", 1, "flash:0"), ("x16", 5, "flash:1")] and not probs,
      "no file: mega65 flash:0 and the M65_SLOT1 core flash:1")
text = """# comment
next 6 jtag:/root/m65/bit/zxnext.bit Next-compatible core
x16  5 flash:1  Commander X16
x16old 5 jtag:/root/m65/bit/x16_t3h.bit
c64  2 flash:1
bad-name 7 jtag:/root/m65/bit/a.bit
toggle 7 jtag:/root/m65/bit/a.bit
noid x jtag:/root/m65/bit/a.bit
big 300 jtag:/root/m65/bit/a.bit
rel 7 jtag:bit/a.bit
nobit 7 jtag:/root/m65/bit/a.bin
next 8 jtag:/root/m65/bit/other.bit
mega65 1 jtag:/root/m65/bit/m.bit
short 7
"""
cores, probs = R.parse(text, "x16")
names = [(c.name, c.id, c.src, c.title) for c in cores]
check(names == [("mega65", 1, "flash:0", "MEGA65"), ("x16", 5, "flash:1", "Commander X16"),
                ("next", 6, "jtag:/root/m65/bit/zxnext.bit", "Next-compatible core"),
                ("x16old", 5, "jtag:/root/m65/bit/x16_t3h.bit", "x16old")],
      "registry: JTAG lines in file order, a flash line gives a title, ids may repeat: %s" % names)
check(len(probs) == 10, "registry: the 10 bad lines are reported (%d): %s" % (len(probs), probs))
check(any("flash slot 1 holds x16" in p for p in probs), "a flash:1 line naming another core is refused")
check(any("used twice" in p for p in probs[-3:]), "a duplicate name (next, mega65) is refused")
cores, probs = R.parse("next 6 jtag:/root/m65/bit/zxnext.bit\n", "amiga")
check([c.name for c in cores] == ["mega65", "amiga", "next"] and not probs,
      "the core id 6 line alone is all a new JTAG core needs")
conf = os.path.join(WORK, "cores.conf")
if os.path.exists(conf):
    os.remove(conf)
reg = R.Registry(conf, slot1=lambda: "x16")
check([c.name for c in reg.refresh()] == ["mega65", "x16"], "Registry without the file: the flash cores")
open(conf, "w").write("next 6 jtag:/root/m65/bit/zxnext.bit Next-compatible core\n")
check(reg.get("next") is not None and reg.get("next").id == 6, "Registry re-reads the file once it appears")
open(conf, "w").write("next2 6 jtag:/root/m65/bit/zxnext.bit Next-compatible 2\n")
check(reg.get("next") is None and reg.get("next2") is not None, "Registry re-reads a changed file")

print("%d FAIL" % len(fails) if fails else "all PASS")
sys.exit(1 if fails else 0)
