#!/usr/bin/env python3
"""m65jtag.py -- load a bitstream into the XC7K325T's configuration memory (SRAM, volatile) over a JTAG
cable on the module's USB port.

  m65jtag.py check FILE.bit          file checks only (header names the 7k325t part, IDCODE packet,
                                     length): no cable needed; names the back end a load would use
  m65jtag.py selftest                cable + chain: one device with the XC7K325T IDCODE (Xilinx back
                                     end: firmware upload if needed, IR capture and the STAT
                                     register).  The configuration is NOT touched
  m65jtag.py load FILE.bit [--expect-core ID] [--bridge-timeout S] [--speed HZ]
                                     SRAM configuration, then the success rule below
  m65jtag.py reboot [--expect-core 1]  JPROGRAM alone: the FPGA clears its configuration and loads
                                     flash slot 0 by itself (master SPI mode), as at power-on; the
                                     way back from a core without the bridge's IPROG, or from an
                                     unconfigured FPGA.  Success = DONE (+ the bridge, as for load)

Back ends (--backend, M65_JTAG_BACKEND; default auto = the first one present):
  xilinx          the Xilinx Platform Cable USB II (or a clone of it, vendor 03fd), driven here
  openfpgaloader  an FTDI-based cable (vendor 0403, e.g. Digilent's FT2232 cables) through the
                  openFPGALoader program (Debian package openfpgaloader), `-c CABLE` with --cable /
                  M65_JTAG_CABLE (default digilent).  It cannot read DONE or the STAT register: the
                  chain check is its --detect, success is its exit code plus the bridge, and a load
                  whose bridge does not answer is followed by the recovery below.  JPROGRAM alone is
                  its --reset without a file.

Success of `load` = all of: the file passes `check` before JPROGRAM; the chain is one XC7K325T;
(xilinx) after JSTART the IR capture shows DONE = 1 and the STAT register shows DONE and neither
CRC_ERROR nor ID_ERROR; (openfpgaloader) the program ends with exit code 0 within its time limit;
and with --expect-core the bridge (rk_bridge, /dev/spidev3.0) answers STATUS with 'Me' and that core
id (byte 52) within --bridge-timeout seconds.  Exit codes: 0 ok, 2 usage, 3 file refused, 4 no cable
/ tool problem (FPGA untouched), 5 configuration failed (DONE low, CRC / ID error, the loader program
failed; the loader then sends JPROGRAM alone, so the FPGA loads flash slot 0 by itself:
"recovered=1" in the result line, unless --no-recover), 6 busy (another m65jtag runs), 7 timeout
(openfpgaloader: the program was stopped; recovery as for 5), 8 configured but the bridge did not
answer as expected.  Output: "m65jtag: ..." lines, "progress N" (percent) during the load, and a
last line "result ok|fail ..." with the figures.  One run at a time (flock on /run/m65/jtag.lock).

There is no flash code here: the only JTAG instructions this program issues are IDCODE, BYPASS,
JPROGRAM, CFG_IN, CFG_OUT and JSTART (configuration memory and the STAT register); openFPGALoader is
only ever run with --detect, a .bit file into SRAM, or --reset.  The SPI flash is never addressed
(that is rockchip/m65flash.py's job, through the bridge).

Sources (written from these descriptions; no code copied):
  - JTAG configuration flow, IR capture bits, STAT register and its readback over JTAG: AMD/Xilinx
    UG470 "7 Series FPGAs Configuration User Guide" (JTAG configuration chapter, "Configuration
    Registers" and "Readback" chapters).
  - The cable's USB protocol (vendor request 0xB0 commands, the 4-bit TDI/TMS/TCK/TDO transfer
    encoding, the TDO word layout): as documented in two open-source drivers, xc3sprog's ioxpc.cpp
    (GPL-2.0-or-later) and openFPGALoader's src/xilinxPlatformCableUSB.cpp (Apache-2.0).
  - The firmware upload (vendor request 0xA0 into on-chip RAM, CPUCS at 0xE600): Cypress EZ-USB
    FX2LP technical reference manual.  The firmware file is Xilinx's (xusb_xp2.hex from a Vivado
    installation): it is copied to the module by the user and never kept in this repository.

The cable: the genuine one re-enumerates as 03fd:0008 after the firmware upload; the clone on the
Radxa rig keeps running the uploaded firmware as 03fd:0013 with the stock FX2 descriptors (its
endpoints are in alternate setting 1).  Both are handled.  Never send the firmware's 0xB0/0xA0
command: that clone then reconnects at full speed until it loses power.
"""
import ctypes
import errno
import fcntl
import os
import re
import select
import shutil
import signal
import subprocess
import sys
import time

EXIT_OK, EXIT_USAGE, EXIT_FILE, EXIT_CABLE, EXIT_FAILED, EXIT_BUSY, EXIT_TIMEOUT, EXIT_BRIDGE = (
    0, 2, 3, 4, 5, 6, 7, 8)

PART = "7k325t"                 # .bit header field 'b' starts with this
IDCODE = 0x03651093             # XC7K325T, revision nibble (bits 31..28) masked
ID_MASK = 0x0FFFFFFF
IR_LEN = 6
IR_CFG_OUT, IR_CFG_IN, IR_IDCODE, IR_JPROGRAM, IR_JSTART, IR_BYPASS = 0x04, 0x05, 0x09, 0x0B, 0x0C, 0x3F
# IR capture (UG470): b0 = 1, b1 = 0, b2 ISC_DONE, b3 ISC_ENABLED, b4 INIT_COMPLETE, b5 DONE
CAP_INIT, CAP_DONE = 0x10, 0x20
# STAT register (configuration register 00111)
STAT_CRC_ERROR, STAT_ID_ERROR, STAT_DONE, STAT_INIT_COMPLETE = 1 << 0, 1 << 15, 1 << 14, 1 << 11
SYNC = 0xAA995566
NOOP = 0x20000000

FW_DEFAULT = os.environ.get("M65_JTAG_FW", "/root/m65/jtag/xusb_xp2.hex")
LOCK_DEFAULT = os.environ.get("M65_JTAG_LOCK", "/run/m65/jtag.lock")
BACKEND_DEFAULT = os.environ.get("M65_JTAG_BACKEND", "auto")
OFL_DEFAULT = os.environ.get("M65_JTAG_OFL", "openFPGALoader")
CABLE_DEFAULT = os.environ.get("M65_JTAG_CABLE", "digilent")
USB_DEVICES = "/sys/bus/usb/devices"


def log(msg):
    print("m65jtag: " + msg, flush=True)


# ---------------------------------------------------------------- bitstream file
class BitFile:
    """a Vivado .bit file: header fields a (design), b (part), c (date), d (time), e (length + data)"""

    def __init__(self, path):
        self.path = path
        self.fields = {}
        self.declared = None
        self.data = b""
        self.problems = []
        try:
            raw = open(path, "rb").read()
        except OSError as e:
            self.problems.append("unreadable: %s" % e)
            return
        self.parse(raw)

    def parse(self, raw):
        try:
            n = int.from_bytes(raw[0:2], "big")
            pos = 2 + n
            pos += 2                                   # 0x0001, then the keyed fields
            while pos < len(raw):
                key = chr(raw[pos])
                pos += 1
                if key == "e":
                    self.declared = int.from_bytes(raw[pos:pos + 4], "big")
                    self.data = raw[pos + 4:pos + 4 + self.declared]
                    return
                if key not in "abcd":
                    raise ValueError("unknown header field %r" % key)
                ln = int.from_bytes(raw[pos:pos + 2], "big")
                self.fields[key] = raw[pos + 2:pos + 2 + ln].rstrip(b"\0").decode("ascii", "replace")
                pos += 2 + ln
            raise ValueError("no data field")
        except (ValueError, IndexError) as e:
            self.problems.append("not a .bit file (%s)" % e)

    @property
    def part(self):
        return self.fields.get("b", "")

    def idcode(self):
        """the IDCODE written by the bitstream (type-1 write to register 01100, 0x30018001), or None"""
        i = self.data.find(b"\x30\x01\x80\x01")
        if i < 0 or i + 8 > len(self.data):
            return None
        return int.from_bytes(self.data[i + 4:i + 8], "big")

    def refusals(self, check_length=True):
        """reasons not to load this file into the XC7K325T (empty = acceptable)"""
        out = list(self.problems)
        if out:
            return out
        if not self.part.lower().startswith(PART):
            out.append("header part %r is not the %s" % (self.part, PART))
        idc = self.idcode()
        if idc is None:
            out.append("no IDCODE packet in the configuration data")
        elif idc & ID_MASK != IDCODE:
            out.append("IDCODE packet 0x%08x is not the XC7K325T's (0x%08x)" % (idc, IDCODE))
        if self.data.find(SYNC.to_bytes(4, "big")) < 0:
            out.append("no sync word")
        if check_length and len(self.data) != self.declared:
            out.append("truncated: %d of %d data bytes" % (len(self.data), self.declared))
        return out

    def describe(self):
        return "design=%s part=%s date=%s %s bytes=%d" % (
            self.fields.get("a", "?").split(";")[0], self.part or "?", self.fields.get("c", "?"),
            self.fields.get("d", "?"), len(self.data))


# ---------------------------------------------------------------- libusb-1.0 through ctypes
class UsbError(Exception):
    pass


class Usb:
    TIMEOUT = -7

    def __init__(self):
        try:
            self.lib = lib = ctypes.CDLL("libusb-1.0.so.0")
        except OSError as e:
            raise UsbError("libusb-1.0 not found: %s" % e)
        vp, u8, u16, u32 = ctypes.c_void_p, ctypes.c_uint8, ctypes.c_uint16, ctypes.c_uint
        lib.libusb_init.argtypes = [ctypes.POINTER(vp)]
        lib.libusb_open_device_with_vid_pid.restype = vp
        lib.libusb_open_device_with_vid_pid.argtypes = [vp, u16, u16]
        lib.libusb_control_transfer.argtypes = [vp, u8, u8, u16, u16, ctypes.c_char_p, u16, u32]
        lib.libusb_bulk_transfer.argtypes = [vp, u8, ctypes.c_char_p, ctypes.c_int,
                                             ctypes.POINTER(ctypes.c_int), u32]
        lib.libusb_claim_interface.argtypes = [vp, ctypes.c_int]
        lib.libusb_release_interface.argtypes = [vp, ctypes.c_int]
        lib.libusb_set_interface_alt_setting.argtypes = [vp, ctypes.c_int, ctypes.c_int]
        lib.libusb_close.argtypes = [vp]
        lib.libusb_exit.argtypes = [vp]
        self.ctx = vp()
        if lib.libusb_init(ctypes.byref(self.ctx)) != 0:
            raise UsbError("libusb_init failed")

    def open(self, vid, pid):
        return self.lib.libusb_open_device_with_vid_pid(self.ctx, vid, pid)

    def ctrl_out(self, h, req, val, idx, data=b"", timeout=1000):
        return self.lib.libusb_control_transfer(h, 0x40, req, val, idx, bytes(data) or None, len(data),
                                                timeout)

    def ctrl_in(self, h, req, val, idx, n, timeout=1000):
        buf = ctypes.create_string_buffer(n)
        r = self.lib.libusb_control_transfer(h, 0xC0, req, val, idx, buf, n, timeout)
        return r, buf.raw[:max(r, 0)]

    def bulk_out(self, h, ep, data, timeout=2000):
        done = ctypes.c_int()
        r = self.lib.libusb_bulk_transfer(h, ep, bytes(data), len(data), ctypes.byref(done), timeout)
        if r != 0 or done.value != len(data):
            raise UsbError("bulk out: error %d, %d of %d bytes" % (r, done.value, len(data)))

    def bulk_in(self, h, ep, n, timeout=2000):
        buf = ctypes.create_string_buffer(n)
        done = ctypes.c_int()
        r = self.lib.libusb_bulk_transfer(h, ep, buf, n, ctypes.byref(done), timeout)
        if r != 0 or done.value != n:
            raise UsbError("bulk in: error %d, %d of %d bytes" % (r, done.value, n))
        return buf.raw[:n]


def read_hex(path):
    """Intel-hex firmware -> 16 KB image of the FX2's on-chip RAM (gaps zero)"""
    mem = bytearray(0x4000)
    seen = 0
    for line in open(path):
        line = line.strip()
        if not line.startswith(":"):
            continue
        b = bytes.fromhex(line[1:])
        if (sum(b) & 0xFF) != 0:
            raise ValueError("checksum error in %s" % path)
        if b[3] == 0:
            a = b[1] << 8 | b[2]
            if a + b[0] > len(mem):
                raise ValueError("record outside the FX2's RAM at 0x%04x" % a)
            mem[a:a + b[0]] = b[4:4 + b[0]]
            seen += b[0]
    if not seen:
        raise ValueError("no data in %s" % path)
    return bytes(mem)


# ---------------------------------------------------------------- the cable
VID = 0x03FD
PID_READY, PID_LOADER = 0x0008, 0x0013
REQ, CMD_DISABLE, CMD_ENABLE, CMD_SPEED, CMD_GPIO, CMD_STATUS, CMD_VERSION, CMD_SHIFT = (
    0xB0, 0x10, 0x18, 0x28, 0x30, 0x38, 0x50, 0xA6)
EP_OUT, EP_IN = 0x02, 0x86
GPIO_PROG = 0x08
SPEEDS = (12000000, 6000000, 3000000, 1500000, 750000)    # speed class index 0..4 (| 0x10)
MAX_BITS = 8188                 # per shift command (the cable's CPLD buffer: 4096 bytes = 8191 bits)


def rev4(v):
    return ((v & 1) << 3) | ((v & 2) << 1) | ((v & 4) >> 1) | ((v & 8) >> 3)


T_HI = bytes(rev4(b >> 4) for b in range(256))      # MSB-first byte -> TDI nibbles of its two groups
T_LO = bytes(rev4(b & 15) for b in range(256))


def encode_bits(tms, tdi, cap):
    """bit lists -> the cable's 2-bytes-per-4-bits layout: byte 0 = TDI (b0..3) | TMS (b4..7), byte 1 =
    TCK (b0..3) | read TDO (b4..7); bit k of a group in position k"""
    n = len(tms)
    out = bytearray(((n + 3) // 4) * 2)
    for i in range(n):
        g, k = (i >> 2) << 1, i & 3
        out[g] |= (tdi[i] << k) | (tms[i] << (4 + k))
        out[g + 1] |= (1 << k) | ((cap[i] if cap else 0) << (4 + k))
    return bytes(out)


def encode_bytes(chunk):
    """bitstream bytes, each MSB first, TMS 0 throughout, no TDO: 4 cable bytes per byte"""
    n = len(chunk)
    out = bytearray(4 * n)
    out[0::4] = chunk.translate(T_HI)
    out[1::4] = b"\x0f" * n
    out[2::4] = chunk.translate(T_LO)
    out[3::4] = b"\x0f" * n
    return bytes(out)


def rx_len(n):
    return (n // 32) * 4 + (0 if n % 32 == 0 else (4 if n % 32 > 16 else 2))


def decode_tdo(raw, n):
    """TDO words: groups of up to 32 bits in 32-bit little-endian words (a last group of <= 16 bits in
    a 16-bit word), the group's bit k at position (word size - group size + k)"""
    bits, off = [], 0
    while len(bits) < n:
        group = min(32, n - len(bits))
        size = 32 if group > 16 else 16
        reg = int.from_bytes(raw[off:off + size // 8], "little")
        bits += [(reg >> (size - group + k)) & 1 for k in range(group)]
        off += size // 8
    return bits


class Cable:
    """the Platform Cable USB II protocol: shift(tms, tdi, cap) and shift_bytes(data)"""

    def __init__(self, fw_path=FW_DEFAULT, speed=12000000, usb=None):
        self.usb = usb or Usb()
        self.h = None
        self.pid = None
        self.fw_uploaded = False
        self.open(fw_path)
        u, h = self.usb, self.h
        if u.lib.libusb_claim_interface(h, 0) != 0:
            raise UsbError("cannot claim the cable's interface (another program uses it?)")
        r = u.lib.libusb_set_interface_alt_setting(h, 0, 1)
        if r not in (0, -5):                   # -5 = NOT_FOUND: a cable with its endpoints in setting 0
            raise UsbError("alternate setting 1: error %d" % r)
        r, v = u.ctrl_in(h, REQ, CMD_VERSION, 0, 2, 500)
        if r != 2:
            raise UsbError("firmware does not answer (version request: %d)" % r)
        self.fw_version = v[0] << 8 | v[1]
        r, c = u.ctrl_in(h, REQ, CMD_VERSION, 1, 2, 500)
        self.cpld_version = (c[0] << 8 | c[1]) if r == 2 else None
        i = next((i for i, s in enumerate(SPEEDS) if s <= speed), len(SPEEDS) - 1)
        self.hz = SPEEDS[i]
        for val, idx in ((CMD_GPIO, GPIO_PROG), (CMD_DISABLE, 0), (CMD_SPEED, 0x10 | i), (CMD_ENABLE, 0)):
            if u.ctrl_out(h, REQ, val, idx) < 0:
                raise UsbError("cable command 0x%02x failed" % val)
        r, s = u.ctrl_in(h, REQ, CMD_STATUS, 0, 1, 500)
        self.status = s[0] if r == 1 else None
        self.speed_class = self.usb_speed()

    def usb_speed(self):
        """'high' / 'full' from sysfs (informative: a full-speed link makes a load about 4x slower)"""
        try:
            for d in os.listdir("/sys/bus/usb/devices"):
                p = os.path.join("/sys/bus/usb/devices", d)
                try:
                    if open(p + "/idVendor").read().strip() == "%04x" % VID:
                        sp = open(p + "/speed").read().strip()
                        return {"480": "high", "12": "full"}.get(sp, sp + "Mbit")
                except OSError:
                    continue
        except OSError:
            pass
        return "?"

    def open(self, fw_path):
        u = self.usb
        self.h = u.open(VID, PID_READY)
        if self.h:
            self.pid = PID_READY
            return
        self.h = u.open(VID, PID_LOADER)
        if not self.h:
            raise UsbError("no Platform Cable USB (03fd:0008 / 03fd:0013) on the USB bus")
        self.pid = PID_LOADER
        r, _ = u.ctrl_in(self.h, REQ, CMD_VERSION, 0, 2, 200)
        if r == 2:
            return                             # the firmware runs already (since the last upload)
        self.upload(fw_path)
        t0 = time.time()
        while time.time() - t0 < 5.0:          # a genuine cable re-enumerates as 0008; the clone does not
            h = u.open(VID, PID_READY)
            if h:
                u.lib.libusb_close(self.h)
                self.h, self.pid = h, PID_READY
                return
            if time.time() - t0 > 1.0:
                r, _ = u.ctrl_in(self.h, REQ, CMD_VERSION, 0, 2, 200)
                if r == 2:
                    return
            time.sleep(0.2)
        raise UsbError("firmware uploaded but the cable does not answer")

    def upload(self, fw_path):
        """FX2: CPU held (CPUCS 0xE600 = 1), on-chip RAM written with 0xA0 and read back, CPU started"""
        try:
            img = read_hex(fw_path)
        except (OSError, ValueError) as e:
            raise UsbError("cable firmware %s: %s" % (fw_path, e))
        u, h = self.usb, self.h
        if u.ctrl_out(h, 0xA0, 0xE600, 0, b"\x01") != 1:
            raise UsbError("firmware upload: CPU reset refused")
        for a in range(0, len(img), 64):
            if u.ctrl_out(h, 0xA0, a, 0, img[a:a + 64]) != 64:
                raise UsbError("firmware upload: write at 0x%04x failed" % a)
        back = b"".join(u.ctrl_in(h, 0xA0, a, 0, 64)[1] for a in range(0, len(img), 64))
        if back != img:            # (64-byte reads from even addresses: odd ones start a byte early)
            raise UsbError("firmware upload: read-back differs")
        if u.ctrl_out(h, 0xA0, 0xE600, 0, b"\x00") != 1:
            raise UsbError("firmware upload: CPU start refused")
        self.fw_uploaded = True
        log("cable firmware uploaded (%s)" % os.path.basename(fw_path))
        time.sleep(0.3)

    def shift(self, tms, tdi, cap=False):
        """clock len(tms) bits; with cap, returns the TDO bit of every one"""
        out = []
        for o in range(0, len(tms), MAX_BITS):
            t, d = tms[o:o + MAX_BITS], tdi[o:o + MAX_BITS]
            n = len(t)
            enc = encode_bits(t, d, [1] * n if cap else None)
            if self.usb.ctrl_out(self.h, REQ, CMD_SHIFT, n - 1) < 0:
                raise UsbError("shift command failed")
            self.usb.bulk_out(self.h, EP_OUT, enc)
            if cap:
                out += decode_tdo(self.usb.bulk_in(self.h, EP_IN, rx_len(n)), n)
        return out

    def shift_bytes(self, data, progress=None):
        """bytes MSB first, TMS 0 (Shift-DR stays), no TDO"""
        step = MAX_BITS // 8
        for o in range(0, len(data), step):
            chunk = data[o:o + step]
            if self.usb.ctrl_out(self.h, REQ, CMD_SHIFT, len(chunk) * 8 - 1) < 0:
                raise UsbError("shift command failed")
            self.usb.bulk_out(self.h, EP_OUT, encode_bytes(chunk))
            if progress:
                progress(o + len(chunk))

    def close(self):
        if self.h:
            self.usb.ctrl_out(self.h, REQ, CMD_DISABLE, 0)       # cable outputs off
            self.usb.lib.libusb_release_interface(self.h, 0)
            self.usb.lib.libusb_close(self.h)
            self.h = None


# ---------------------------------------------------------------- JTAG and the configuration flow
def word_bits(words):
    """32-bit configuration words, each MSB first, as a TDI bit list"""
    return [(w >> (31 - i)) & 1 for w in words for i in range(32)]


class Jtag:
    """TAP moves for a single-device chain; every operation starts and ends in Run-Test/Idle"""

    def __init__(self, cable):
        self.c = cable

    def reset(self):
        self.c.shift([1, 1, 1, 1, 1, 0], [0] * 6)

    def idle(self, n):
        self.c.shift([0] * n, [0] * n)

    def ir(self, code):
        """load an instruction; returns the IR capture"""
        tms = [1, 1, 0, 0] + [0] * (IR_LEN - 1) + [1] + [1, 0]
        tdi = [0] * 4 + [(code >> i) & 1 for i in range(IR_LEN)] + [0, 0]
        got = self.c.shift(tms, tdi, cap=True)[4:4 + IR_LEN]
        return sum(b << i for i, b in enumerate(got))

    def dr(self, tdi, cap=False):
        n = len(tdi)
        tms = [1, 0, 0] + [0] * (n - 1) + [1] + [1, 0]
        got = self.c.shift(tms, [0] * 3 + list(tdi) + [0, 0], cap=cap)
        return got[3:3 + n] if cap else None

    def dr_bytes(self, data, progress=None):
        """the bitstream into Shift-DR: bulk chunks, the last bit with TMS 1"""
        self.c.shift([1, 0, 0], [0] * 3)                         # Select-DR, Capture-DR, Shift-DR
        body, last = data[:-1], data[-1]
        self.c.shift_bytes(body, progress)
        bits = [(last >> (7 - i)) & 1 for i in range(8)]
        self.c.shift([0] * 7 + [1] + [1, 0], bits + [0, 0])     # Exit1-DR, Update-DR, Idle
        if progress:
            progress(len(data))


def chain_idcodes(jt):
    """IDCODE of the first device and the check that it is the only one (64 bits: 32 IDCODE bits,
    then the 32 ones shifted in behind it)"""
    jt.reset()
    jt.ir(IR_IDCODE)
    bits = jt.dr([1] * 64, cap=True)
    first = sum(b << i for i, b in enumerate(bits[:32]))
    rest = sum(b << i for i, b in enumerate(bits[32:]))
    return first, rest == 0xFFFFFFFF


def read_stat(jt):
    """STAT through CFG_IN / CFG_OUT (UG470 readback of one register), then DESYNC"""
    jt.ir(IR_CFG_IN)
    jt.dr(word_bits([SYNC, NOOP, 0x2800E001, NOOP, NOOP]))      # type 1 read, register STAT, 1 word
    jt.ir(IR_CFG_OUT)
    bits = jt.dr([0] * 32, cap=True)
    jt.ir(IR_CFG_IN)
    jt.dr(word_bits([0x30008001, 0x0000000D, NOOP, NOOP]))      # CMD <- DESYNC
    jt.reset()
    return sum(b << (31 - i) for i, b in enumerate(bits))


def stat_text(s):
    names = [(0, "CRC_ERROR"), (1, "PART_SECURED"), (2, "MMCM_LOCK"), (3, "DCI_MATCH"), (4, "EOS"),
             (5, "GTS_CFG_B"), (6, "GWE"), (7, "GHIGH_B"), (11, "INIT_COMPLETE"), (12, "INIT_B"),
             (13, "RELEASE_DONE"), (14, "DONE"), (15, "ID_ERROR"), (16, "DEC_ERROR")]
    on = [n for b, n in names if s >> b & 1]
    return "0x%08x mode=%d startup=%d %s" % (s, s >> 8 & 7, s >> 18 & 7, ",".join(on) or "-")


def program(jt, data, progress=None, init_timeout=2.0):
    """UG470 JTAG configuration: JPROGRAM, wait for INIT_COMPLETE, CFG_IN + the data, JSTART, startup
    clocks; returns (IR capture after start-up, STAT)"""
    jt.reset()
    jt.ir(IR_JPROGRAM)
    jt.idle(12000)                                  # clearing starts: ~1 ms before the first look
    t0 = time.time()
    while not jt.ir(IR_BYPASS) & CAP_INIT:
        if time.time() - t0 > init_timeout:
            raise RuntimeError("INIT_COMPLETE did not come after JPROGRAM (%.1f s)" % init_timeout)
        jt.idle(1200)
    jt.idle(120000)
    jt.ir(IR_CFG_IN)
    jt.dr_bytes(data, progress)
    jt.ir(IR_JSTART)
    jt.idle(4000)                                   # start-up sequence (UG470: at least 2000)
    jt.reset()
    cap = jt.ir(IR_BYPASS)
    jt.reset()
    return cap, read_stat(jt)


def reboot(jt, timeout=15.0):
    """JPROGRAM only (no CFG_IN): the FPGA reconfigures itself from the flash (slot 0, master SPI);
    returns (IR capture, STAT) once DONE is up or the timeout has passed"""
    jt.reset()
    jt.ir(IR_JPROGRAM)
    jt.reset()
    t0 = time.time()
    while True:
        time.sleep(0.2)
        cap = jt.ir(IR_BYPASS)
        jt.reset()
        if cap & CAP_DONE or time.time() - t0 > timeout:
            break
    return cap, read_stat(jt)


# ---------------------------------------------------------------- the bridge after a load
def bridge_core(timeout, hz=10000000, expect=None):
    """poll rk_bridge STATUS until it answers 'Me' (and core id `expect`); returns the core id or None"""
    import spidev
    spi = spidev.SpiDev()
    spi.open(3, 0)
    spi.mode = 0
    spi.max_speed_hz = hz
    t0 = time.time()
    try:
        while True:
            r = spi.xfer2([0x01, 0] + [0] * 53)[2:]
            if bytes(r[0:2]) == b"Me":
                core = r[52] or 1
                if expect is None or core == expect:
                    return core
            if time.time() - t0 > timeout:
                return None
            time.sleep(0.1)
    finally:
        spi.close()


# ---------------------------------------------------------------- back ends
def usb_vendors(root=None):
    """vendor ids of the devices on the module's USB bus (sysfs only, no USB traffic)"""
    out = set()
    root = root or USB_DEVICES
    try:
        for d in os.listdir(root):
            try:
                out.add(open(os.path.join(root, d, "idVendor")).read().strip().lower())
            except OSError:
                continue
    except OSError:
        pass
    return out


def find_backend(root=None, setting=None, ofl=None, which=shutil.which):
    """(name, detail): 'xilinx' with a Platform Cable (vendor 03fd) on the bus; else 'openfpgaloader'
    with an FTDI device (vendor 0403) and the openFPGALoader program; else (None, why).  setting
    (M65_JTAG_BACKEND) 'xilinx' / 'openfpgaloader' allows only that one; 'auto' (default) both"""
    setting = (setting or BACKEND_DEFAULT or "auto").strip().lower()
    ofl = ofl or OFL_DEFAULT
    vend = usb_vendors(root)
    if setting in ("auto", "xilinx") and "%04x" % VID in vend:
        return "xilinx", "Platform Cable USB (03fd)"
    if setting in ("auto", "openfpgaloader") and "0403" in vend:
        if which(ofl):
            return "openfpgaloader", "FTDI cable (0403) through %s" % ofl
        return None, "an FTDI cable (0403) but no %s program (apt install openfpgaloader)" % ofl
    if setting not in ("auto", "xilinx", "openfpgaloader"):
        return None, "unknown back end %r (auto, xilinx, openfpgaloader)" % setting
    return None, "no JTAG cable on the module's USB bus (%s)" % (
        {"xilinx": "Platform Cable 03fd", "openfpgaloader": "FTDI cable 0403"}.get(
            setting, "Platform Cable 03fd, or FTDI cable 0403 with openFPGALoader"))


class ToolError(Exception):
    pass


class ToolTimeout(ToolError):
    pass


def _child_dies_with_us():
    """the loader program gets SIGKILL when m65jtag ends (m65d kills a hanging m65jtag)"""
    try:
        ctypes.CDLL(None, use_errno=True).prctl(1, signal.SIGKILL, 0, 0, 0)    # PR_SET_PDEATHSIG
    except (OSError, AttributeError):
        pass


class Ofl:
    """openFPGALoader as the back end: --detect, SRAM load, --reset (JPROGRAM); every run with a
    time limit (killed after it), its output followed line by line ('\r' progress bars too)"""
    PCT = re.compile(r"(\d+(?:\.\d+)?)\s*%")
    IDC = re.compile(r"idcode\s+(0x[0-9a-fA-F]+)")

    def __init__(self, prog=OFL_DEFAULT, cable=CABLE_DEFAULT, freq=None):
        self.prog, self.cable, self.freq = prog, cable, freq

    def info(self):
        return "openFPGALoader back end: %s -c %s%s" % (self.prog, self.cable,
                                                        " --freq %d" % self.freq if self.freq else "")

    def run(self, extra, timeout, on_text=None):
        """(exit code, output); ToolTimeout after `timeout` s (the program killed), ToolError when it
        cannot be started"""
        args = [self.prog, "-c", self.cable] + (["--freq", str(self.freq)] if self.freq else []) + extra
        try:
            p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                                 preexec_fn=_child_dies_with_us)
        except OSError as e:
            raise ToolError("%s: %s" % (self.prog, e))
        out, t0 = b"", time.time()
        fd = p.stdout.fileno()
        try:
            while True:
                left = timeout - (time.time() - t0)
                if left <= 0:
                    p.kill()
                    p.wait()
                    raise ToolTimeout("%s %s: no end after %.0f s, stopped" % (self.prog, " ".join(extra), timeout))
                r, _, _ = select.select([fd], [], [], min(left, 0.5))
                if r:
                    d = os.read(fd, 4096)
                    if not d:
                        break
                    out += d
                    if on_text:
                        on_text(out)
            while p.poll() is None:
                if time.time() - t0 > timeout:
                    p.kill()
                    p.wait()
                    raise ToolTimeout("%s: no exit after %.0f s, stopped" % (self.prog, timeout))
                time.sleep(0.05)
        finally:
            p.stdout.close()
        return p.returncode, out.decode("utf-8", "replace")

    @staticmethod
    def tail(text, n=3):
        lines = [l.strip() for l in re.split(r"[\r\n]+", text) if l.strip()]
        return " / ".join(lines[-n:]).replace("'", "")

    def detect(self, timeout=15.0):
        """IDCODEs of the chain (openFPGALoader --detect); ToolError when the cable is not usable"""
        rc, out = self.run(["--detect"], timeout)
        ids = [int(x, 16) for x in self.IDC.findall(out)]
        if rc != 0 or not ids:
            raise ToolError("--detect failed (exit %d): %s" % (rc, self.tail(out) or "no output"))
        return ids

    def load(self, path, timeout, progress=None):
        """SRAM load of `path` (openFPGALoader's default for a .bit file); progress(percent)"""
        seen = [-1]

        def on_text(out):
            m = self.PCT.findall(out[-200:].decode("ascii", "replace"))
            if m and progress:
                p = int(float(m[-1]))
                if p != seen[0]:
                    seen[0] = p
                    progress(p)
        rc, out = self.run(["--write-sram", path], timeout, on_text)
        if rc != 0:
            raise ToolError("load failed (exit %d): %s" % (rc, self.tail(out)))
        return out

    def reset(self, timeout=15.0):
        """JPROGRAM alone (--reset without a file): the FPGA loads flash slot 0 by itself"""
        rc, out = self.run(["--reset"], timeout)
        if rc != 0:
            raise ToolError("--reset failed (exit %d): %s" % (rc, self.tail(out)))
        return out


def ofl_chain_ok(ids):
    return len(ids) == 1 and ids[0] & ID_MASK == IDCODE


def ofl_chain_text(ids):
    return " ".join("0x%08x" % i for i in ids) or "none"


def ofl_load_timeout(nbytes):
    """seconds allowed for an SRAM load (a Digilent FT2232 cable moves about 1 MB/s)"""
    return 20.0 + nbytes / 300000.0


def ofl_selftest(args, ofl):
    log(ofl.info())
    ids = ofl.detect()
    log("chain: IDCODE %s" % ofl_chain_text(ids))
    if not ofl_chain_ok(ids):
        result(False, why="chain_not_one_xc7k325t", idcode=ofl_chain_text(ids).replace(" ", ","), backend="openfpgaloader")
        return EXIT_CABLE
    log("DONE and STAT are not readable with this back end")
    result(True, idcode="0x%08x" % ids[0], backend="openfpgaloader")
    return EXIT_OK


def ofl_recover(args, ofl, bridge):
    if getattr(args, "no_recover", False):
        log("left as it is (--no-recover)")
        return {"recovered": 0}
    log("recovering: JPROGRAM (--reset), the FPGA loads flash slot 0")
    try:
        ofl.reset()
    except ToolError as e:
        log("recovery FAILED: %s" % e)
        return {"recovered": 0}
    core = bridge(args.bridge_timeout, expect=1)
    log("recovery: flash slot 0 %s (bridge core %s)" % ("running" if core == 1 else "NOT answering", core))
    return {"recovered": int(core == 1)}


def ofl_load(args, ofl, bridge):
    bf = BitFile(args.file)
    why = bf.refusals(check_length=not args.unchecked_length)
    log("file %s: %s" % (args.file, bf.describe() if not bf.problems else "-"))
    if why:
        log("refused: " + "; ".join(why))
        result(False, why="file_refused", detail="'" + "; ".join(why) + "'")
        return EXIT_FILE
    t0 = time.time()
    log(ofl.info())
    try:
        ids = ofl.detect()
    except ToolError as e:
        log("cable: %s" % e)
        result(False, why="cable", detail="'%s'" % e, backend="openfpgaloader")
        return EXIT_CABLE
    if not ofl_chain_ok(ids):
        log("refused: the chain is not one XC7K325T (IDCODE %s)" % ofl_chain_text(ids))
        result(False, why="chain_not_one_xc7k325t", idcode=ofl_chain_text(ids).replace(" ", ","), backend="openfpgaloader")
        return EXIT_CABLE
    last = [-1]

    def progress(p):
        if p != last[0] and (p % 5 == 0 or p == 100):
            last[0] = p
            print("progress %d" % p, flush=True)
    t1 = time.time()
    try:
        ofl.load(args.file, ofl_load_timeout(len(bf.data)), progress)
    except ToolError as e:
        log("FAILED during configuration: %s" % e)
        extra = ofl_recover(args, ofl, bridge)
        result(False, why="timeout" if isinstance(e, ToolTimeout) else "program", detail="'%s'" % e,
               seconds="%.1f" % (time.time() - t0), backend="openfpgaloader", **extra)
        return EXIT_TIMEOUT if isinstance(e, ToolTimeout) else EXIT_FAILED
    t2 = time.time()
    n = len(bf.data)
    log("loaded by openFPGALoader: %.1f s (program run %.1f s, %.2f MB/s); DONE / STAT not readable" % (
        t2 - t0, t2 - t1, n / max(t2 - t1, 1e-6) / 1e6))
    figs = dict(seconds="%.1f" % (t2 - t0), data_seconds="%.1f" % (t2 - t1), backend="openfpgaloader")
    if args.expect_core is not None:
        core = bridge(args.bridge_timeout, expect=args.expect_core)
        figs["bridge_seconds"] = "%.1f" % (time.time() - t2)
        if core is None:
            log("the bridge did not answer with core id %d within %.0f s (DONE unknown with this back end)"
                % (args.expect_core, args.bridge_timeout))
            figs.update(ofl_recover(args, ofl, bridge))
            result(False, why="bridge", **figs)
            return EXIT_BRIDGE
        figs["core"] = core
        log("bridge answers: core id %d" % core)
    result(True, **figs)
    return EXIT_OK


def ofl_reboot(args, ofl, bridge):
    t0 = time.time()
    log(ofl.info())
    try:
        ids = ofl.detect()
    except ToolError as e:
        log("cable: %s" % e)
        result(False, why="cable", detail="'%s'" % e, backend="openfpgaloader")
        return EXIT_CABLE
    if not ofl_chain_ok(ids):
        log("refused: the chain is not one XC7K325T (IDCODE %s)" % ofl_chain_text(ids))
        result(False, why="chain_not_one_xc7k325t", idcode=ofl_chain_text(ids).replace(" ", ","), backend="openfpgaloader")
        return EXIT_CABLE
    try:
        ofl.reset()
    except ToolError as e:
        log("FAILED: %s" % e)
        result(False, why="timeout" if isinstance(e, ToolTimeout) else "reboot", detail="'%s'" % e,
               seconds="%.1f" % (time.time() - t0), backend="openfpgaloader")
        return EXIT_TIMEOUT if isinstance(e, ToolTimeout) else EXIT_FAILED
    figs = dict(seconds="%.1f" % (time.time() - t0), backend="openfpgaloader")
    log("reboot from flash: --reset sent; %.1f s" % (time.time() - t0))
    if args.expect_core is not None:
        core = bridge(args.bridge_timeout, expect=args.expect_core)
        if core is None:
            log("the bridge did not answer with core id %d after the reset" % args.expect_core)
            result(False, why="bridge", **figs)
            return EXIT_BRIDGE
        figs["core"] = core
    result(True, **figs)
    return EXIT_OK


# ---------------------------------------------------------------- command line
class Lock:
    def __init__(self, path):
        self.path = path
        self.f = None

    def __enter__(self):
        os.makedirs(os.path.dirname(self.path), exist_ok=True)
        self.f = open(self.path, "w")
        try:
            fcntl.flock(self.f, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as e:
            if e.errno in (errno.EWOULDBLOCK, errno.EACCES):
                self.f.close()
                raise BlockingIOError("another m65jtag run holds %s" % self.path)
            raise
        self.f.write("%d\n" % os.getpid())
        self.f.flush()
        return self

    def __exit__(self, *exc):
        fcntl.flock(self.f, fcntl.LOCK_UN)
        self.f.close()


def result(ok, **kv):
    print("result %s %s" % ("ok" if ok else "fail", " ".join("%s=%s" % i for i in kv.items())), flush=True)


def cable_info(c):
    return "cable 03fd:%04x fw=%04x cpld=%s usb=%s tck=%d Hz status=%s%s" % (
        c.pid, c.fw_version, "%04x" % c.cpld_version if c.cpld_version is not None else "?",
        c.speed_class, c.hz, "%02x" % c.status if c.status is not None else "?",
        " (firmware uploaded now)" if c.fw_uploaded else "")


def cmd_selftest(args, cable_factory):
    c = cable_factory()
    try:
        log(cable_info(c))
        jt = Jtag(c)
        idc, single = chain_idcodes(jt)
        log("chain: IDCODE 0x%08x%s" % (idc, "" if single else " + more devices"))
        if idc & ID_MASK != IDCODE or not single:
            result(False, why="chain_not_one_xc7k325t", idcode="0x%08x" % idc)
            return EXIT_CABLE
        cap = jt.ir(IR_BYPASS)
        jt.reset()
        st = read_stat(jt)
        log("IR capture 0x%02x (DONE=%d INIT=%d), STAT %s" % (cap, cap >> 5 & 1, cap >> 4 & 1, stat_text(st)))
        result(True, idcode="0x%08x" % idc, done=cap >> 5 & 1, stat="0x%08x" % st)
        return EXIT_OK
    finally:
        c.close()


def cmd_load(args, cable_factory, bridge=bridge_core):
    bf = BitFile(args.file)
    why = bf.refusals(check_length=not args.unchecked_length)
    log("file %s: %s" % (args.file, bf.describe() if not bf.problems else "-"))
    if why:
        log("refused: " + "; ".join(why))
        result(False, why="file_refused", detail="'" + "; ".join(why) + "'")
        return EXIT_FILE
    t0 = time.time()
    c = cable_factory()
    stage = "cable"
    try:
        log(cable_info(c))
        jt = Jtag(c)
        idc, single = chain_idcodes(jt)
        if idc & ID_MASK != IDCODE or not single:
            log("refused: the chain is not one XC7K325T (IDCODE 0x%08x%s)" % (idc, "" if single else " + more"))
            result(False, why="chain_not_one_xc7k325t", idcode="0x%08x" % idc)
            return EXIT_CABLE
        stage = "program"
        last = [-1]
        n = len(bf.data)

        def progress(done):
            p = done * 100 // n
            if p != last[0] and (p % 5 == 0 or p == 100):
                last[0] = p
                print("progress %d" % p, flush=True)
        t1 = time.time()
        cap, st = program(jt, bf.data, progress)
        t2 = time.time()
    except (UsbError, RuntimeError) as e:
        log("%s: %s" % ("FAILED during configuration" if stage == "program" else "cable", e))
        c.close()
        extra = recover(args, cable_factory, bridge) if stage == "program" else {}
        result(False, why=stage, detail="'%s'" % e, seconds="%.1f" % (time.time() - t0), **extra)
        return EXIT_FAILED if stage == "program" else EXIT_CABLE
    finally:
        c.close()
    done = cap & CAP_DONE != 0
    good = done and st & STAT_DONE and not st & (STAT_CRC_ERROR | STAT_ID_ERROR)
    log("IR capture 0x%02x (DONE=%d INIT=%d), STAT %s; %.1f s (data %.1f s, %.2f MB/s)" % (
        cap, done, cap >> 4 & 1, stat_text(st), t2 - t0, t2 - t1, n / max(t2 - t1, 1e-6) / 1e6))
    figs = dict(seconds="%.1f" % (t2 - t0), data_seconds="%.1f" % (t2 - t1), done=int(done),
                stat="0x%08x" % st)
    if not good:
        figs.update(recover(args, cable_factory, bridge))
        result(False, why="not_configured", **figs)
        return EXIT_FAILED
    if args.expect_core is not None:
        core = bridge(args.bridge_timeout, expect=args.expect_core)
        figs["bridge_seconds"] = "%.1f" % (time.time() - t2)
        if core is None:
            log("configured, but the bridge did not answer with core id %d within %.0f s"
                % (args.expect_core, args.bridge_timeout))
            result(False, why="bridge", **figs)
            return EXIT_BRIDGE
        figs["core"] = core
        log("bridge answers: core id %d" % core)
    result(True, **figs)
    return EXIT_OK


def recover(args, cable_factory, bridge):
    """after a failed load the FPGA is unconfigured (no bridge, no picture): JPROGRAM makes it load flash
    slot 0 (the MEGA65) by itself.  Returns the figures for the result line (recovered=1|0)"""
    if getattr(args, "no_recover", False):
        log("left unconfigured (--no-recover)")
        return {"recovered": 0}
    log("recovering: JPROGRAM, the FPGA loads flash slot 0")
    try:
        c = cable_factory()
        try:
            cap, st = reboot(Jtag(c))
        finally:
            c.close()
    except (UsbError, RuntimeError) as e:
        log("recovery FAILED: %s" % e)
        return {"recovered": 0}
    ok = bool(cap & CAP_DONE and st & STAT_DONE and not st & (STAT_CRC_ERROR | STAT_ID_ERROR))
    core = bridge(args.bridge_timeout, expect=1) if ok else None
    log("recovery: flash slot 0 %s (STAT %s, bridge core %s)" % ("running" if ok else "NOT configured",
                                                                    stat_text(st), core))
    return {"recovered": int(ok and core == 1)}


def cmd_reboot(args, cable_factory, bridge=bridge_core):
    t0 = time.time()
    c = cable_factory()
    try:
        log(cable_info(c))
        jt = Jtag(c)
        idc, single = chain_idcodes(jt)
        if idc & ID_MASK != IDCODE or not single:
            log("refused: the chain is not one XC7K325T (IDCODE 0x%08x%s)" % (idc, "" if single else " + more"))
            result(False, why="chain_not_one_xc7k325t", idcode="0x%08x" % idc)
            return EXIT_CABLE
        cap, st = reboot(jt)
    except (UsbError, RuntimeError) as e:
        log("FAILED: %s" % e)
        result(False, why="reboot", detail="'%s'" % e, seconds="%.1f" % (time.time() - t0))
        return EXIT_FAILED
    finally:
        c.close()
    t2 = time.time()
    done = cap & CAP_DONE != 0
    log("reboot from flash: IR capture 0x%02x (DONE=%d), STAT %s; %.1f s" % (cap, done, stat_text(st), t2 - t0))
    figs = dict(seconds="%.1f" % (t2 - t0), done=int(done), stat="0x%08x" % st)
    if not (done and st & STAT_DONE and not st & (STAT_CRC_ERROR | STAT_ID_ERROR)):
        result(False, why="not_configured", **figs)
        return EXIT_FAILED
    if args.expect_core is not None:
        core = bridge(args.bridge_timeout, expect=args.expect_core)
        if core is None:
            log("configured from flash, but the bridge did not answer with core id %d" % args.expect_core)
            result(False, why="bridge", **figs)
            return EXIT_BRIDGE
        figs["core"] = core
    result(True, **figs)
    return EXIT_OK


def main(argv=None, cable_factory=None, bridge=bridge_core, usb_root=None):
    import argparse
    ap = argparse.ArgumentParser(prog="m65jtag.py", description="SRAM configuration of the XC7K325T "
                                 "over a JTAG cable on the module's USB (no flash access)")
    sub = ap.add_subparsers(dest="cmd")
    p = sub.add_parser("check", help="file checks only")
    p.add_argument("file")
    p.add_argument("--unchecked-length", action="store_true", help=argparse.SUPPRESS)
    sub.add_parser("selftest", help="cable, chain, IR capture, STAT; configuration untouched")
    p = sub.add_parser("load", help="SRAM configuration")
    p.add_argument("file")
    p.add_argument("--expect-core", type=int, default=None, help="core id the bridge must report")
    p.add_argument("--bridge-timeout", type=float, default=15.0)
    # test control only: send a truncated file anyway (the FPGA must end up reported as failed)
    p.add_argument("--unchecked-length", action="store_true", help=argparse.SUPPRESS)
    p.add_argument("--no-recover", action="store_true",
                   help="after a failed load leave the FPGA unconfigured (default: JPROGRAM, slot 0 loads)")
    p = sub.add_parser("reboot", help="JPROGRAM: the FPGA reloads flash slot 0 by itself")
    p.add_argument("--expect-core", type=int, default=None)
    p.add_argument("--bridge-timeout", type=float, default=15.0)
    for q in sub.choices.values():
        q.add_argument("--speed", type=int, default=None,
                       help="TCK in Hz (xilinx: 12/6/3/1.5/0.75 MHz, default 12 MHz; openfpgaloader: "
                       "its --freq, default its own)")
        q.add_argument("--firmware", default=FW_DEFAULT)
        q.add_argument("--lock", default=LOCK_DEFAULT)
        q.add_argument("--backend", default=BACKEND_DEFAULT, help="auto (default), xilinx, openfpgaloader")
        q.add_argument("--cable", default=CABLE_DEFAULT, help="openfpgaloader: its -c cable name (digilent)")
        q.add_argument("--ofl", default=OFL_DEFAULT, help=argparse.SUPPRESS)
    args = ap.parse_args(argv)
    if not args.cmd:
        ap.print_help()
        return EXIT_USAGE
    if cable_factory is not None:              # (tests: a fake Platform Cable)
        be, detail = "xilinx", "fake cable"
    else:
        be, detail = find_backend(usb_root, args.backend, args.ofl)
    if args.cmd == "check":
        bf = BitFile(args.file)
        why = bf.refusals(check_length=not args.unchecked_length)
        log("%s: %s" % (args.file, bf.describe() if not bf.problems else "-"))
        log("back end: %s (%s)" % (be or "none", detail))
        if why:
            log("refused: " + "; ".join(why))
            return EXIT_FILE
        log("ok for the %s" % PART)
        return EXIT_OK
    if be is None:
        log("cable: %s" % detail)
        result(False, why="cable", detail="'%s'" % detail)
        return EXIT_CABLE
    log("back end: %s (%s)" % (be, detail))
    if be == "openfpgaloader":
        ofl = Ofl(args.ofl, args.cable, args.speed)
        try:
            with Lock(args.lock):
                try:
                    if args.cmd == "selftest":
                        return ofl_selftest(args, ofl)
                    if args.cmd == "reboot":
                        return ofl_reboot(args, ofl, bridge)
                    return ofl_load(args, ofl, bridge)
                except ToolError as e:
                    log("cable: %s" % e)
                    result(False, why="cable", detail="'%s'" % e, backend="openfpgaloader")
                    return EXIT_CABLE
        except BlockingIOError as e:
            log("busy: %s" % e)
            result(False, why="busy")
            return EXIT_BUSY
    factory = cable_factory or (lambda: Cable(args.firmware, args.speed or 12000000))
    try:
        with Lock(args.lock):
            if args.cmd == "selftest":
                try:
                    return cmd_selftest(args, factory)
                except UsbError as e:
                    log("cable: %s" % e)
                    result(False, why="cable", detail="'%s'" % e)
                    return EXIT_CABLE
            if args.cmd == "reboot":
                return cmd_reboot(args, factory, bridge)
            return cmd_load(args, factory, bridge)
    except BlockingIOError as e:
        log("busy: %s" % e)
        result(False, why="busy")
        return EXIT_BUSY
    except UsbError as e:                      # cable not there / not usable: FPGA untouched
        log("cable: %s" % e)
        result(False, why="cable", detail="'%s'" % e)
        return EXIT_CABLE


if __name__ == "__main__":
    sys.exit(main())
