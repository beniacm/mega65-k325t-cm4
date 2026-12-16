#!/usr/bin/env python3
"""m65x16.py -- the X16 core (rk_bridge core id 5, x16-k325t board top 2) for m65d.

Bridge frames (doc/bridge-x16.md, section "x16-k325t board top"):
  0x30 INPUT    ctrl b0 holds the machine in reset (ROM loading), as for the other cores
  0x90 CORE_PUT cmd, len_hi, len_lo, payload (<= 2047 bytes); sent only while STATUS 61 > 0
     payload 01 ROM_WRITE addr[3] data   02 KEYS codes   03 MOUSE bytes   04 RTC_SET 7 x BCD
     05 PADS present + 4 x 2 bytes   06 NV_WRITE addr + bytes   07 NV_CLEAR   08 RAM_WRITE   09 HALT
     0A PEEK addr_hi addr_lo (interface version 5: 64 bytes of low RAM into STATUS 156..219)
     0B CONFIG one byte (builds with X16_CPU816 / X16_TURBO only): b4 CPU select (65C816; taken at the next
        machine reset), b2:0 CPU speed value (in effect at once; every machine reset clears it)
  STATUS 60 flags (b0 / b1 toggle per power-off / reset request, b2 NVRAM dirty, b3 ROM valid (kept
         across machine resets since interface version 2), b4 machine in reset, b5 waiting for the
         first ROM, b6 Linux picture shown), 61 free mailbox slots, 64 'X', 65 interface version,
         66-67 VSYNC count, 68-70 ROM bytes of the last load, 72..135 the NVRAM (64 bytes),
         152-153 peek address echo, 154 peek count, 156..219 the peeked bytes (version 5),
         140 the last CONFIG byte, 141 b7 turbo option, b6 65C816 option, b4 the 65C816 runs, b3 overclock,
         b2:0 the speed value in effect, 142 the CPU clock in effect in MHz (option builds; 0 otherwise)
Nothing here writes the module's storage.  The ROM file is the user's (never in git)."""
import collections, threading, time

X16_CORE_ID = 5
CMD_CORE_PUT = 0x90
SUB_ROM, SUB_KEYS, SUB_MOUSE, SUB_RTC, SUB_PADS, SUB_NV_WRITE, SUB_NV_CLEAR = 1, 2, 3, 4, 5, 6, 7
SUB_RAM_WRITE, SUB_HALT, SUB_PEEK = 8, 9, 10
PEEK_MAX = 256                      # bytes per x16peek (64 per PEEK frame)
LOWRAM_END = 0x9F00                 # the peek reads low RAM $0000-$9EFF (0 from $9F00 on)
BLNSW = 0x037B                      # the editor's cursor-blink switch: 0 = waiting for a line (x16-rom
                                    # kernal/cbm/editor.s asserts $037B: cc65's CURS_FLAG depends on it)
KEYLOG_LEN = 32
BASIC_START = 0x0801
VARTAB = 0x03E1                     # ROM R49: VARTAB / ARYTAB / STREND, 16-bit LE each (as LOAD leaves them)
NV_SIZE = 64
MAX_FRAME = 2047
ROM_CHUNK = 2040                    # + 4 header bytes <= MAX_FRAME
ROM_SIZE = 262144                   # 16 banks: what the core waits for (STATUS 60 b5)

# ---- evdev key codes -> IBM System/2 key numbers (what the X16's SMC sends the KERNAL)
# PS/2 set-2 table from the SMC firmware (x16-smc ps2.h, PS2_REG_SCANCODES, BSD-2-Clause,
# (c) Kevin Williams, Michael Steil, Joe Burks, Stefan Jakobsson, Eirik Stople and contributors)
PS2_REG_SCANCODES = [
    120, 0, 116, 114, 112, 113, 123, 0, 121, 119, 117, 115, 16, 1, 0, 0,
    60, 44, 0, 58, 17, 2, 0, 0, 0, 46, 32, 31, 18, 3, 0, 0,
    48, 47, 33, 19, 5, 4, 0, 0, 61, 49, 34, 21, 20, 6, 0, 0,
    51, 50, 36, 35, 22, 7, 0, 0, 0, 52, 37, 23, 8, 9, 0, 0,
    53, 38, 24, 25, 11, 10, 0, 0, 54, 55, 39, 40, 26, 12, 0, 0,
    0, 41, 0, 27, 13, 0, 0, 30, 57, 43, 28, 0, 29, 0, 0, 0,
    45, 0, 0, 0, 0, 15, 0, 0, 93, 0, 92, 91, 0, 0, 0, 99,
    104, 98, 97, 102, 96, 110, 90, 122, 106, 103, 105, 100, 101, 125, 0, 0,
    0, 0, 118]
# Linux evdev code -> PS/2 set-2 code (non-extended keys)
EVDEV_SET2 = {
    1: 0x76, 2: 0x16, 3: 0x1E, 4: 0x26, 5: 0x25, 6: 0x2E, 7: 0x36, 8: 0x3D, 9: 0x3E, 10: 0x46, 11: 0x45,
    12: 0x4E, 13: 0x55, 14: 0x66, 15: 0x0D, 16: 0x15, 17: 0x1D, 18: 0x24, 19: 0x2D, 20: 0x2C, 21: 0x35,
    22: 0x3C, 23: 0x43, 24: 0x44, 25: 0x4D, 26: 0x54, 27: 0x5B, 28: 0x5A, 29: 0x14, 30: 0x1C, 31: 0x1B,
    32: 0x23, 33: 0x2B, 34: 0x34, 35: 0x33, 36: 0x3B, 37: 0x42, 38: 0x4B, 39: 0x4C, 40: 0x52, 41: 0x0E,
    42: 0x12, 43: 0x5D, 44: 0x1A, 45: 0x22, 46: 0x21, 47: 0x2A, 48: 0x32, 49: 0x31, 50: 0x3A, 51: 0x41,
    52: 0x49, 53: 0x4A, 54: 0x59, 55: 0x7C, 56: 0x11, 57: 0x29, 58: 0x58, 59: 0x05, 60: 0x06, 61: 0x04,
    62: 0x0C, 63: 0x03, 64: 0x0B, 65: 0x83, 66: 0x0A, 67: 0x01, 68: 0x09, 69: 0x77, 70: 0x7E, 71: 0x6C,
    72: 0x75, 73: 0x7D, 74: 0x7B, 75: 0x6B, 76: 0x73, 77: 0x74, 78: 0x79, 79: 0x69, 80: 0x72, 81: 0x7A,
    82: 0x70, 83: 0x71, 86: 0x61, 87: 0x78, 88: 0x07}
# extended keys: the SMC's ps2ext_to_keycode numbers
EVDEV_EXT = {96: 108, 97: 64, 98: 95, 99: 124, 100: 62, 102: 80, 103: 83, 104: 85, 105: 79, 106: 89,
             107: 81, 108: 84, 109: 86, 110: 75, 111: 76, 119: 126, 125: 59, 126: 63, 127: 65}
EVDEV_IBM = {ev: PS2_REG_SCANCODES[s2 - 1] for ev, s2 in EVDEV_SET2.items()}
EVDEV_IBM.update(EVDEV_EXT)


def ibm_key(evcode, down):
    """IBM key number for an evdev key event (bit 7 = release), None for unknown keys"""
    k = EVDEV_IBM.get(evcode, 0)
    return None if not k else (k if down else k | 0x80)


def bcd(v):
    return ((v // 10) << 4) | (v % 10)


def rtc_payload(tm):
    """RTC_SET payload from a time.struct_time (MCP7940N order: sec min hour wkday date month year;
    weekday 1..7 with Monday = 1 as the KERNAL's clock_set_date_time)"""
    return bytes([SUB_RTC, bcd(tm.tm_sec), bcd(tm.tm_min), bcd(tm.tm_hour), tm.tm_wday + 1,
                  bcd(tm.tm_mday), bcd(tm.tm_mon), bcd(tm.tm_year % 100)])


def mouse_packet(dx, dy, buttons):
    """PS/2 3-byte packet (device id 0): b0 = 1, bit 3 always 1, sign bits; dx, dy clipped to -255..255"""
    dx = max(-255, min(255, int(dx)))
    dy = max(-255, min(255, int(dy)))
    b0 = 0x08 | (buttons & 7) | (0x10 if dx < 0 else 0) | (0x20 if dy < 0 else 0)
    return bytes([b0, dx & 0xFF, dy & 0xFF])


class X16:
    """the X16 core's frames over an object with .spi.xfer2 (m65d's Bridge)"""

    def __init__(self, br, rom_path, log=print):
        self.br, self.rom_path, self.log = br, rom_path, log
        self.loaded_at = 0.0
        self.keylog = collections.deque(maxlen=KEYLOG_LEN)   # (time, code, source) of KEYS frames
        self.peek_lock = threading.Lock()

    def status(self, long=False):
        r = self.br.spi.xfer2([0x01, 0] + [0] * (152 if long else 72))[2:]
        if bytes(r[0:2]) != b"Me":
            return None
        st = {"core": r[52], "flags": r[60], "free": r[61] & 15, "led": r[62], "frames": r[63],
              "magic": r[64], "ver": r[65], "vsync": r[66] << 8 | r[67],
              "rom_bytes": r[68] << 16 | r[69] << 8 | r[70], "dropped": r[71]}
        if long:
            st["nvram"] = bytes(r[72:72 + NV_SIZE])
            st["lf_diag"] = bytes(r[136:140])
        return st

    def peek(self, addr, n=1, timeout=0.2):
        """n bytes of low RAM from addr (interface version 5): read from the core's shadow of low RAM,
        never from the machine itself (no halt, no bus cycle).  Each 64-byte block: PEEK frame, then
        STATUS until the echo shows this address with the count advanced, and two equal frames."""
        if not 1 <= n <= PEEK_MAX or not 0 <= addr < 0x10000:
            raise ValueError("x16peek ADDR N: N 1..%d, ADDR $0000-$FFFF" % PEEK_MAX)
        out = bytearray()
        with self.peek_lock:
            a = addr
            while len(out) < n:
                a &= 0xFFFF
                r = self._peek64(a, timeout)
                out += r
                a += 64
        return bytes(out[:n])

    def _peek64(self, a, timeout):
        def frame():
            r = self.br.spi.xfer2([0x01, 0] + [0] * 222)[2:]
            return r if bytes(r[0:2]) == b"Me" and r[52] == X16_CORE_ID and r[64] == ord("X") else None
        r0 = frame()
        if r0 is None or r0[65] < 5:
            raise RuntimeError("this X16 bitstream has no RAM peek (interface version < 5)")
        c0 = r0[154]
        if not self.put(bytes([SUB_PEEK, a >> 8, a & 0xFF]), timeout=timeout):
            raise RuntimeError("mailbox busy")
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            r1 = frame()
            if r1 is not None and r1[154] == (c0 + 1) & 0xFF and (r1[152] << 8 | r1[153]) == a:
                r2 = frame()
                if r2 is not None and r2[152:220] == r1[152:220]:
                    return bytes(r1[156:220])
            time.sleep(0.001)
        raise RuntimeError("no peek answer for $%04X" % a)

    def state(self):
        """(state, detail): norom / reset / halted / input (the screen editor waits for a line:
        READY. or a BASIC INPUT) / running; unknown without the peek (version < 5)"""
        st = self.status()
        if not self.is_x16(st):
            return "off", "not the X16 core"
        f = st["flags"]
        if f & 0x20:
            return "norom", "waiting for the ROM"
        if f & 0x10:
            return "reset", "machine held in reset"
        if f & 0x80:
            return "halted", "CPU halted (RAM write)"
        if st["ver"] < 5:
            return "unknown", "interface version %d: no RAM peek" % st["ver"]
        b = self.peek(BLNSW, 1)[0]
        return ("input" if b == 0 else "running"), "blnsw=$%02X" % b

    def nvram(self):
        """the NVRAM (64 bytes) when two reads agree, else None (the shadow was being rescanned)"""
        a, b = self.status(long=True), self.status(long=True)
        if a is None or b is None or a["nvram"] != b["nvram"] or a["ver"] < 2:
            return None
        return a["nvram"]

    def nv_write(self, data, addr=0):
        self.put(bytes([SUB_NV_WRITE, addr]) + bytes(data))

    def nv_clear(self):
        self.put(bytes([SUB_NV_CLEAR]))

    def halt(self, on, timeout=0.5):
        """stop the CPU at its next opcode fetch (on) / let it go on; True when STATUS 60 b7 agrees"""
        self.put(bytes([SUB_HALT, 1 if on else 0]))
        t0 = time.monotonic()
        while time.monotonic() - t0 < timeout:
            st = self.status()
            if st is not None and bool(st["flags"] & 0x80) == bool(on):
                return True
            time.sleep(0.002)
        return False

    def ram_write(self, addr, data):
        """bytes into the X16's RAM (only while halted): addr 0x00000-0x09EFF low RAM,
        0x10000 + bank * 0x2000 + offset banked RAM"""
        for i in range(0, len(data), MAX_FRAME - 4):
            a = addr + i
            self.put(bytes([SUB_RAM_WRITE, (a >> 16) & 0xFF, (a >> 8) & 0xFF, a & 0xFF]) + bytes(data[i:i + MAX_FRAME - 4]))

    def load_prg(self, prg):
        """a PRG (2-byte load address + data) into RAM with the CPU halted, as LOAD"NAME",8,1 would
        leave it (for $0801 also BASIC's VARTAB / ARYTAB / STREND); returns the load address.
        Low RAM ($0002-$9EFF) only."""
        if len(prg) < 3:
            raise ValueError("not a PRG (shorter than 3 bytes)")
        la = prg[0] | prg[1] << 8
        data = prg[2:]
        end = la + len(data)
        if la < 2 or end > 0x9F00:
            raise ValueError("load address $%04X..$%04X outside low RAM $0002-$9EFF" % (la, end - 1))
        if not self.halt(True):
            raise RuntimeError("the CPU did not halt")
        try:
            self.ram_write(la, data)
            if la == BASIC_START:
                p = bytes([end & 0xFF, end >> 8]) * 3
                self.ram_write(VARTAB, p)
            # the last frame has been parsed before the release (free slots back to 2)
            t0 = time.monotonic()
            while time.monotonic() - t0 < 0.5:
                st = self.status()
                if st is not None and st["free"] >= 2:
                    break
                time.sleep(0.002)
        finally:
            self.halt(False)
        return la

    def pads(self, present, words):
        f = bytes([SUB_PADS, present & 15])
        for w in words[:4]:
            f += bytes([w & 0xFF, (w >> 8) & 0x0F])
        self.put(f, timeout=0.05)

    def is_x16(self, st):
        return st is not None and st["core"] == X16_CORE_ID and st["magic"] == ord("X")

    def put(self, payload, timeout=1.0):
        """one CORE_PUT frame once a mailbox slot is free; False on timeout / no bridge"""
        assert 0 < len(payload) <= MAX_FRAME
        t0 = time.monotonic()
        while True:
            st = self.status()
            if st is not None and st["free"] > 0:
                n = len(payload)
                self.br.spi.xfer2([CMD_CORE_PUT, n >> 8, n & 0xFF] + list(payload))
                return True
            if time.monotonic() - t0 > timeout:
                return False
            time.sleep(0.0005)

    def load_rom(self, hold, before_release=None):
        """ROM into the core: hold(True) holds the machine (INPUT ctrl b0), frames, before_release()
        (e.g. the NVRAM preload), hold(False)"""
        try:
            rom = open(self.rom_path, "rb").read()
        except OSError as e:
            self.log("m65x16: ROM %s: %s -- the X16 core stays in reset" % (self.rom_path, e))
            return False
        if len(rom) != ROM_SIZE:
            self.log("m65x16: ROM %s has %d bytes, %d expected (16 banks)" % (self.rom_path, len(rom), ROM_SIZE))
            return False
        hold(True)
        t0 = time.monotonic()
        for a in range(0, len(rom), ROM_CHUNK):
            if not self.put(bytes([SUB_ROM, a >> 16, (a >> 8) & 0xFF, a & 0xFF]) + rom[a:a + ROM_CHUNK]):
                self.log("m65x16: ROM load stalled at %d" % a)
                hold(False)
                return False
        st = self.status()
        ok = st is not None and st["rom_bytes"] == ROM_SIZE and st["flags"] & 0x08
        self.log("m65x16: ROM %s loaded in %.2f s (%s)" % (self.rom_path, time.monotonic() - t0,
                                                           "ok" if ok else "core reports %s" % st))
        self.loaded_at = time.time()
        if ok and before_release:
            before_release()
        hold(False)
        return ok

    def keys(self, codes, src="cmd"):
        """IBM key numbers (bit 7 = release) as KEYS frames; the last KEYLOG_LEN go to keylog with
        the time the frame went out and src ("cmd": typed / pckeys / keys commands, "usb": a keyboard)"""
        for i in range(0, len(codes), MAX_FRAME - 1):
            part = codes[i:i + MAX_FRAME - 1]
            ok = self.put(bytes([SUB_KEYS]) + bytes(part))
            t = time.time()
            for c in part:
                self.keylog.append((t, c, src if ok else src + ",lost"))

    def mouse(self, packets):
        for i in range(0, len(packets), 2043):          # whole 3-byte packets per frame
            self.put(bytes([SUB_MOUSE]) + packets[i:i + 2043], timeout=0.02)

    def rtc(self, tm=None):
        self.put(rtc_payload(tm or time.localtime()))

    # ---- CONFIG (builds with the X16_CPU816 / X16_TURBO options, doc/bridge-x16.md)
    def cfg(self):
        """STATUS 140..142 decoded, or None off the X16 core.  Builds without the options (and interface
        versions before 6) read 0 there: no option."""
        r = self.br.spi.xfer2([0x01, 0] + [0] * 143)[2:]
        if bytes(r[0:2]) != b"Me" or r[52] != X16_CORE_ID or r[64] != ord("X"):
            return None
        last, s, mhz = (r[140], r[141], r[142]) if r[65] >= 6 else (0, 0, 0)
        return {"turbo": bool(s & CFG_OPT_TURBO), "c816": bool(s & CFG_OPT_816), "is816": bool(s & CFG_IS816),
                "oc": bool(s & CFG_OC), "step": s & 7, "mhz": mhz, "sel": (last >> 4) & 1, "last": last,
                "flags": r[60]}

    def cfg_put(self, val, step=None, timeout=0.2):
        """one CONFIG byte; then STATUS until 140 echoes it (and, given step, 141 shows that step in effect
        in two equal frames).  The cfg() of that frame, or None when the core did not show it in time."""
        if not self.put(bytes([SUB_CONFIG, val & 0xFF]), timeout=timeout):
            return None
        t0 = time.monotonic()
        prev = None
        while time.monotonic() - t0 < timeout:
            c = self.cfg()
            if c is not None and c["last"] == val & 0xFF and (step is None or c["step"] == step):
                if step is None or c == prev:
                    return c
                prev = c
            else:
                prev = None
            time.sleep(0.001)
        return None


SUB_CONFIG = 0x0B
CFG_OPT_TURBO, CFG_OPT_816, CFG_IS816, CFG_OC = 0x80, 0x40, 0x10, 0x08
CFG_PROBE_STEPS = 5                 # speed values 0..4 (8 .. 40 MHz at most; the build clamps STATUS 142)
CPU_NAMES = {0: "65C02", 1: "65C816"}
CFG_USAGE = "err x16 status | speed [<step>|<MHz>|max|min|next] | cpu [02|816|toggle] [reset]"


def cfg_options(c):
    return ",".join(n for n, on in (("turbo", c["turbo"]), ("816", c["c816"])) if on) or "none"


class Config:
    """m65d's `x16` command and hotkeys: the CPU speed and the CPU select of the X16 core's option builds.
    The step -> MHz table is the build's: probed once (STATUS 142 after each speed value, kept while the
    MHz rises) at the first speed command and kept until forget() (core change, FPGA reconfiguration)."""

    def __init__(self, x16, reset, log=print):
        self.x16, self.reset, self.log = x16, reset, log
        self.steps = None               # [MHz of step 0, 1, ...] of the loaded core, None = not probed

    def forget(self):
        self.steps = None

    def probe(self, c):
        """the step table: each speed value in turn (the select kept), its MHz read back; the speed in effect
        before is restored.  None when a value did not take effect (machine in reset or halted)."""
        base, orig, table = c["sel"] << 4, c["step"], []
        try:
            for s in range(CFG_PROBE_STEPS):
                r = self.x16.cfg_put(base | s, step=s)
                if r is None:
                    return None
                if table and r["mhz"] <= table[-1]:
                    break
                table.append(r["mhz"])
        finally:
            self.x16.cfg_put(base | orig, step=orig)
        self.log("m65x16: speed steps of this build: %s MHz" % ",".join(str(m) for m in table))
        return table

    def text(self, c):
        """the status fields (one line)"""
        if c["turbo"] or c["c816"]:
            return "options=%s cpu=%s next=%s step=%d mhz=%d steps=%s oc=%d" % (
                cfg_options(c), "816" if c["is816"] else "02", "816" if c["sel"] else "02", c["step"], c["mhz"] or 8,
                ",".join(str(m) for m in self.steps) if self.steps else ("8" if not c["turbo"] else "?"), c["oc"])
        return "options=none (this X16 build has no speed / CPU option)"

    def status_fields(self):
        """for m65d `status`: ' x16cpu=02 x16mhz=8' on a build with an option, else ''"""
        c = self.x16.cfg()
        if c is None or not (c["turbo"] or c["c816"]):
            return ""
        return " x16cpu=%s x16mhz=%d" % ("816" if c["is816"] else "02", c["mhz"] or 8)

    def command(self, rest):
        a = rest.lower().split()
        c = self.x16.cfg()
        if c is None:
            return "err x16: no answer from the X16 core"
        verb = a[0] if a else "status"
        if verb == "status":
            return "ok x16 " + self.text(c)
        if verb not in ("speed", "cpu"):
            return CFG_USAGE
        if not (c["turbo"] or c["c816"]):
            return "err x16: this X16 build has no speed / CPU option"
        return self.speed(c, a[1:]) if verb == "speed" else self.cpu(c, a[1:])

    def speed(self, c, a):
        if not c["turbo"]:
            return "err x16 speed: this X16 build has no speed option (8 MHz only)"
        if not a:
            return "ok x16 speed step %d = %d MHz" % (c["step"], c["mhz"])
        if self.steps is None:
            self.steps = self.probe(c)
            if self.steps is None:
                return "err x16 speed: the speed steps could not be read (machine in reset or halted?); try again"
            c = self.x16.cfg() or c
        steps, arg = self.steps, a[0]
        if arg == "next":
            want = c["step"] + 1 if c["step"] + 1 < len(steps) else 0
        elif arg in ("max", "turbo"):
            want = len(steps) - 1
        elif arg in ("min", "normal"):
            want = 0
        else:
            try:
                n = int(arg[:-3] if arg.endswith("mhz") else arg)
            except ValueError:
                return CFG_USAGE
            if n >= 8:
                if n not in steps:
                    return "err x16 speed: %d MHz is not a step of this build (%s MHz)" % (
                        n, ",".join(str(m) for m in steps))
                want = steps.index(n)
            elif 0 <= n < len(steps):
                want = n
            else:
                return "err x16 speed: step %d is not in this build (steps 0..%d = %s MHz)" % (
                    n, len(steps) - 1, ",".join(str(m) for m in steps))
        r = self.x16.cfg_put((c["sel"] << 4) | want, step=want)
        if r is None:
            return "err x16 speed: step %d sent, not in effect (machine in reset or halted?)" % want
        return "ok x16 speed step %d = %d MHz%s" % (want, r["mhz"], " (OVERCLOCK: fails static timing)" if r["oc"] else "")

    def cpu(self, c, a):
        reset = "reset" in a[1:]
        if not a:
            return "ok x16 cpu %s runs, %s selected for the next reset" % (
                CPU_NAMES[int(c["is816"])], CPU_NAMES[c["sel"]])
        w = {"02": 0, "65c02": 0, "816": 1, "65c816": 1, "toggle": None}.get(a[0], -1)
        if w == -1 or any(x != "reset" for x in a[1:]):
            return CFG_USAGE
        if w is None:
            w = 0 if c["is816"] else 1
        if w == 1 and not c["c816"]:
            return "err x16 cpu: this X16 build has no 65C816 (65C02 only)"
        if c["c816"] and c["sel"] != w:
            val = (w << 4) | (c["step"] & 7)        # the speed in effect is kept
            if self.x16.cfg_put(val) is None:
                return "err x16 cpu: the CONFIG byte was not taken"
        name = CPU_NAMES[w]
        if reset:
            self.reset()
            return "ok x16 cpu %s selected; machine reset (speed back to step 0)" % name
        if bool(c["is816"]) == bool(w):
            return "ok x16 cpu %s selected and running" % name
        return "ok x16 cpu %s selected; takes effect at the next reset (now running: %s)" % (
            name, CPU_NAMES[int(c["is816"])])


def text_keys(text):
    """IBM key numbers for typing ASCII text on the X16's US layout: list of KEYS frames' payloads
    (press, release per character, left Shift around shifted characters)"""
    row1, sh1 = "`1234567890-=", "~!@#$%^&*()_+"
    rows = (("QWERTYUIOP[]\\", 17), ("ASDFGHJKL;'", 31), ("ZXCVBNM,./", 46))
    out = []
    for ch in text:
        c, shift, k = ch.upper(), False, 0
        if c in "\r\n":
            k = 43
        elif c == " ":
            k = 61
        elif c in row1:
            k = 1 + row1.index(c)
        elif c in sh1:
            k, shift = 1 + sh1.index(c), True
        elif c == '"':
            k, shift = 41, True
        elif c == ":":
            k, shift = 40, True
        else:
            for r, base in rows:
                if c in r:
                    k = base + r.index(c)
        if not k:
            continue
        out.append(([44] if shift else []) + [k])
        out.append([k | 0x80] + ([44 | 0x80] if shift else []))
    return out


def parse_addr(s):
    """$037B, 0x037B or 037B (hex) -> int"""
    s = s.strip()
    if s.startswith("$"):
        s = s[1:]
    elif s.lower().startswith("0x"):
        s = s[2:]
    if not 1 <= len(s) <= 4 or any(c not in "0123456789abcdefABCDEF" for c in s):
        raise ValueError("address: hex, $0000-$FFFF")
    return int(s, 16)


def main(argv):
    """board test without the daemon patch (on the module; m65d / m65io may keep running):
         m65x16.py status | rom <file> | type <text> | rtc | peek ADDR [N] | state
                                                                 [M65_SPI=bus.dev, default 3.0]"""
    import os, spidev

    class Br:
        def __init__(self):
            bus, dev = (int(v) for v in os.environ.get("M65_SPI", "3.0").split("."))
            self.spi = spidev.SpiDev()
            self.spi.open(bus, dev)
            self.spi.mode = 0
            self.spi.max_speed_hz = int(os.environ.get("M65_SPI_HZ", "10000000"))

    x = X16(Br(), argv[2] if len(argv) > 2 else "")
    st = x.status()
    if len(argv) < 2 or argv[1] == "status":
        print(st)
        return 0 if x.is_x16(st) else 1
    if not x.is_x16(st):
        print("not the X16 core (status %s)" % st)
        return 1
    if argv[1] == "rom":
        if not st["flags"] & 0x10:
            print("the machine runs: ROM_WRITE is only taken while it is held in reset "
                  "(after configuration, or with the daemon patch)")
            return 1
        return 0 if x.load_rom(lambda on: None) else 1
    if argv[1] == "type":
        for p in text_keys(" ".join(argv[2:]).replace("\\r", "\r") + "\r"):
            x.keys(p)
            time.sleep(0.05)                       # the KERNAL reads the SMC once per frame
        return 0
    if argv[1] == "rtc":
        x.rtc()
        return 0
    if argv[1] == "peek" and len(argv) > 2:
        a = parse_addr(argv[2])
        print("$%04X %s" % (a, x.peek(a, int(argv[3]) if len(argv) > 3 else 1).hex(" ")))
        return 0
    if argv[1] == "state":
        print("%s (%s)" % x.state())
        return 0
    print(main.__doc__)
    return 1


if __name__ == "__main__":
    import sys
    sys.exit(main(sys.argv))
