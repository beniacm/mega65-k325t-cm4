#!/usr/bin/env python3
"""m65esp.py -- an ESP8266 AT-command modem for the Next-compatible core (core id 6), on the module.

The core's ESP UART (UART 0, 115200 8N1) reaches the module through the bridge's monitor UART when the
bitstream is built with ZXN_NET_ESP=1 (STATUS 51 b1); m65io pipes that UART to TCP 4510.  This
program is the modem on the other end: the Next's network software (the espat driver, .http,
.tcpping, the WiFi set-up program) talks AT commands, the TCP connections are made by Linux.
m65d starts it while such a core runs and stops it on a core change (M65_ZXN_ESP=0: never).

  * WiFi is faked: a join always succeeds, nothing is stored, the password is never logged
  * single-connection TCP (AT+CIPMUX=0, the default after a reset): CIPSEND payloads are binary-safe,
    data from the server comes as +IPD,<n>:<data>
  * multi-connection TCP (AT+CIPMUX=1, as the ESP AT firmware 1.7): link ids 0-4,
    AT+CIPSTART=<id>,"TCP","host",port[,keepalive] -> <id>,CONNECT / ALREADY CONNECTED / DNS Fail,
    AT+CIPSEND=<id>,<n> (1..2048) -> OK > ... Recv <n> bytes SEND OK, AT+CIPCLOSE=<id> (5 = all),
    data as +IPD,<id>,<n>:<data>, a closed link as <id>,CLOSED; CIPMUX cannot change while a link is
    open (link is builded); plain TCP only: the --library hook answers single-connection mode
  * UDP client links in both modes (AT+CIPSTART=[<id>,]"UDP","host",port[,local port,mode]: datagrams
    to that host and port, each datagram back as one +IPD; the local port is not bound: no port is
    opened for the LAN); AT+PING="host" -> +<ms> OK / +timeout ERROR, timed as a TCP connection to
    the host's port 80 (a refusal is an answer too): no ICMP, so no extra privileges
  * server mode (AT+CIPSERVER=1[,port], default 333; needs CIPMUX=1): the module listens on its LAN
    address (the source address of its default route), on that port only, while the program has the
    server on; each accepted connection becomes the lowest free link id (shared with the outgoing links,
    at most AT+CIPSERVERMAXCONN at once) with <id>,CONNECT, and is closed after AT+CIPSTO seconds without
    traffic (default 180); only peers from private ranges (RFC 1918, link-local, loopback) are
    accepted.  AT+CIPSERVER=0 (",1": its connections too), AT+RST and the modem's end close the listener.
    A port in use (or below 1024 without the right) answers ERROR.  No authentication is added:
    anyone on the LAN reaches what the Next program serves while it runs.  AT+CIFSR / AT+CIPSTA? report
    the module's LAN address (the program shows it as its URL); --no-server (M65_ZXN_ESP_SERVER=0):
    CIPSERVER answers ERROR and the addresses are the documentation ones.  The listener's state is in
    SERVER_STATE (RAM) for m65d's `zxn status`.
  * passive receive mode (AT+CIPRECVMODE=1, as the ESP-AT firmware; GetIt II asks for it): each link's data
    waits in a buffer of RECV_BUFFER bytes (the firmware's TCP window) and the program fetches it with
    AT+CIPRECVDATA=[<id>,]<len> -> +CIPRECVDATA,<n>:<data> CR LF OK (the AT 1.7 form, n = min(len, buffered));
    one notice +IPD,<len> / +IPD,<id>,<len> (len = bytes buffered) until the next read, again after a read
    that leaves data; a full buffer is not refilled: the socket is not read (its kernel buffer is lowered to
    PASSIVE_RCVBUF), so TCP holds the server back and nothing is lost (UDP: a datagram that does not fit is
    dropped, as on the ESP); a link the server closed stays readable, its CLOSED comes after the read that
    empties the buffer; nothing buffered (or active mode) -> ERROR; AT+CIPRECVLEN? reports the buffered bytes;
    AT+CIPRECVMODE=0 hands what is buffered out as +IPD frames; AT+RST returns to active mode
  * AT+CIPDINFO=1: the active +IPD frames carry the peer: +IPD,[<id>,]<len>,<ip>,<port>:<data> (=0, the default,
    and AT+RST: without)
  * TLS (SSL) and transparent mode answer ERROR
  * blanks before "AT" are skipped (a client flushes a stuck CIPSEND with 2 KB of spaces, then "AT"), and
    so are bytes in front of the printable tail that holds "AT" (sent at a rate the bridge did not have)
  * --trace FILE / M65_ZXN_ESP_TRACE=<file under /dev/shm> or =1 / the flag file TRACE_FLAG: every
    command line from the Next (AT+CWJAP redacted), every reply, payloads as their length and first 64
    bytes in hex, connection events; RAM only (the module's flash never gets a log), at most TRACE_LIMIT
  * AT+UART_CUR= / AT+UART_DEF= / AT+UART= (8N1, 300..5,000,000 baud) answer OK and only set the rate
    the queries report (AT+UART_CUR?, AT+UART_DEF?, AT+UART?; AT+RST returns to the AT+UART_DEF rate):
    the bitstream's bridge follows the rate the Next programs into its UART (NET_ESP_BAUD), so .espbaud
    and programs that raise the rate work; with an older bitstream (fixed 115,200) a changed rate
    breaks the link until the Next sets 115,200 again (.http does that unless called with -x)
  * writes to m65io are paced: never more than PIPE_WINDOW bytes the bridge has not taken yet
    (m65io's stats file, mon_in), so m65io's 64 KB input queue never fills; m65io rewrites the stats
    every 0.5 s, so the modem delivers at most about PIPE_WINDOW / 0.5 s = 96 KB/s (about 960 kbaud)

  * --library DIR: a connection to the API host of the Next's zxdb-dl app (m65zxncat.API_HOST, port 80)
    is answered on the module (m65zxnlib.serve_connection with m65zxncat's catalogue): the files in DIR
    first, then the online sources of --sources (--library-only: DIR alone); while such a reply is
    being made the modem sends CR LF every KEEPALIVE_S (the app's .http skips bytes between frames and
    restarts its no-data time-out on each); every other host is a normal TCP connection

Run:   python3 m65esp.py [--host 127.0.0.1] [--port 4510] [--stats /run/m65io.stats] [--trace FILE]
                         [--library DIR [--library-only] [--sources local,zxdb]
                          [--max-size BYTES] [--state-dir /dev/shm/m65zxncat]] [-v]
Test:  python3 test_m65esp.py; python3 test_m65zxnlib.py, test_m65zxncat.py (the library)

Derived from the author's ESP8266 AT bridge of an earlier Next port (serial transport), with its
fixes: the whole CR LF of a command line is consumed before a CIPSEND payload is read; SEND OK goes
out before any +IPD of the reply; each +IPD header and its data are written together; a receiver
thread owns its socket (an old one cannot close a newer connection); idle connections survive
receive time-outs; the .http v1.0.0 empty-body POST (AT+CIPSEND=0 followed by 64 KB of the client's
memory) is absorbed; an empty Content-Length header is sent as 0.
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import argparse
import csv
import ipaddress
import os
import re
import signal
import socket
import sys
import threading
import time

import m65zxncat
import m65zxnlib

FAKE_IP = "192.0.2.2"            # documentation addresses (RFC 5737): nothing on the LAN
FAKE_GW = "192.0.2.1"
FAKE_SSID = "k325t-module"
VERSION = "1.0"
LINE_BPS = 11520                 # 115200 baud, 8N1
PIPE_WINDOW = 49152              # bytes written to m65io that the bridge has not taken yet (< its 64 KB queue)
UART_MIN, UART_MAX = 300, 5000000   # AT+UART* rates accepted (the Next's UART reaches 28 MHz / 6 and more)
KEEPALIVE_S = 0.5                # filler period while the library makes a reply
STATE_DIR = "/dev/shm/m65zxncat" # the catalogue's ids and sizes (RAM)
MUX_LINKS = 5                    # AT+CIPMUX=1: link ids 0-4
PING_PORT = 80                   # AT+PING: the time of a TCP connection to this port
PING_TIMEOUT = 3.0
SERVER_PORT = 333                # AT+CIPSERVER=1 without a port (the firmware's default)
SERVER_STO = 180                 # AT+CIPSTO: s without traffic before a served connection is closed
SERVER_STATE = "/dev/shm/m65esp.server"   # "pid addr port accepted open" while the listener exists
PRIVATE_NETS = [ipaddress.ip_network(n) for n in ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16",
                                                   "169.254.0.0/16", "127.0.0.0/8", "fe80::/10", "fc00::/7",
                                                   "::1/128")]
TRACE_FILE = "/dev/shm/m65esp.trace"
TRACE_FLAG = "/dev/shm/m65esp.trace.on"   # exists when a modem starts: trace to TRACE_FILE
TRACE_LIMIT = 16 << 20           # bytes of trace per modem start
TRACE_HEX = 64                   # payload bytes shown in hex
RECV_BUFFER = 5760               # passive mode: bytes buffered per link (the ESP8266 firmware's socket window)
PASSIVE_RCVBUF = 32768           # passive mode: SO_RCVBUF of a link's socket (the kernel holds about twice that)


class Trace:
    """the AT exchange as text lines: N> from the Next, M< from the modem, -- events"""

    def __init__(self, path, limit=TRACE_LIMIT):
        self.fh = open(path, "a", buffering=1)
        self.limit, self.size, self.t0 = limit, 0, time.monotonic()
        self.lock = threading.Lock()
        self.fh.write("=== m65esp %s start %s pid %d\n" % (VERSION, time.strftime("%Y-%m-%d %H:%M:%S"), os.getpid()))

    def line(self, tag, text):
        with self.lock:
            if self.size > self.limit:
                return
            s = "%10.3f %s %s\n" % (time.monotonic() - self.t0, tag, text)
            self.size += len(s)
            try:
                self.fh.write(s)
                if self.size > self.limit:
                    self.fh.write("=== trace limit reached\n")
            except OSError:
                self.size = self.limit + 1

    @staticmethod
    def show(data):
        """modem output: text with CR / LF visible; +IPD / +CIPRECVDATA frames as header, length and hex"""
        if data.startswith((b"+IPD,", b"+CIPRECVDATA")) and b":" in data[:48]:
            head, _, body = data.partition(b":")
            return "%s: %d bytes: %s" % (head.decode("ascii", "replace"), len(body), body[:TRACE_HEX].hex())
        return data.decode("ascii", "backslashreplace").replace("\r", "\\r").replace("\n", "\\n")

    def payload(self, data):
        self.line("N>", "payload %d bytes: %s" % (len(data), data[:TRACE_HEX].hex()))


class RecvBuffer:
    """passive receive mode: what one link has received and the program has not read yet"""

    def __init__(self):
        self.data = bytearray()
        self.notified = False    # a +IPD notice is out and no AT+CIPRECVDATA has followed it
        self.eof = False         # the peer has closed: CLOSED once the buffer is read empty
        self.room = threading.Event()
        self.room.set()
        self.limited = False     # the socket's SO_RCVBUF is lowered
        self.peak = 0            # most bytes held at once


def allowed_peer(addr):
    """a connection from addr may reach the Next's server: private, link-local or loopback only"""
    try:
        ip = ipaddress.ip_address(addr.split("%")[0])
    except ValueError:
        return False
    if ip.version == 6 and ip.ipv4_mapped:
        ip = ip.ipv4_mapped
    return any(ip in n for n in PRIVATE_NETS if n.version == ip.version)


def lan_address():
    """the module's LAN address: the source address of its default route (a UDP socket is connected to a
    documentation address: nothing is sent); None without a usable route"""
    try:
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as s:
            s.connect(("192.0.2.1", 9))
            addr = s.getsockname()[0]
    except OSError:
        return None
    return None if addr.startswith(("127.", "0.")) else addr


def lan_route(addr, path="/proc/net/route"):
    """(gateway, netmask) of the interface that carries addr, from the kernel's route table"""
    def ip(h):
        return socket.inet_ntoa(int(h, 16).to_bytes(4, "little"))
    gw, mask = None, None
    try:
        with open(path) as fh:
            rows = [r.split() for r in fh.readlines()[1:]]
    except OSError:
        return None, None
    a = int.from_bytes(socket.inet_aton(addr), "big")
    for r in rows:
        if len(r) < 8:
            continue
        dest, gate, m = ip(r[1]), ip(r[2]), ip(r[7])
        if dest == "0.0.0.0" and gw is None:
            gw = gate
        elif gate == "0.0.0.0" and m != "0.0.0.0":
            mi = int.from_bytes(socket.inet_aton(m), "big")
            if a & mi == int.from_bytes(socket.inet_aton(dest), "big"):
                mask = m
    return gw, mask


def trace_path(env=None, flag=TRACE_FLAG):
    """the trace file m65d's environment or the flag file asks for (RAM only), else None"""
    value = (os.environ if env is None else env).get("M65_ZXN_ESP_TRACE", "")
    if value in ("", "0"):
        return TRACE_FILE if os.path.exists(flag) else None
    path = TRACE_FILE if value == "1" else value
    return path if os.path.realpath(path).startswith("/dev/shm/") else None


class EspProxy:
    """The AT command set over an abstract transport: write(bytes), read_exact(), drain()."""

    def __init__(self, writer, verbose=False):
        self.write = writer
        self.verbose = verbose
        self.echo = True
        self.joined = True       # the virtual station is backed by the module's network
        self.ssid = FAKE_SSID
        self.mode = 1
        self.sock = None
        self.host = None
        self.port = None
        self.txlock = threading.RLock()
        self.recv_thread = None
        self.running = True
        self.transport_error = None
        self.hold_ipd_until = 0.0  # see cip_send_zero
        self.library = None        # m65zxncat.Merger: answers zxdb-dl's API host on the module
        self.mux = False           # AT+CIPMUX=1
        self.links = {}            # link id -> (socket, host, port, "TCP" | "UDP") with CIPMUX=1
        self.trace = None          # Trace
        self.server_enabled = True # --no-server: AT+CIPSERVER answers ERROR
        self.listener = None       # the server's listening socket
        self.server_port = None
        self.server_addr = None
        self.server_sto = SERVER_STO
        self.server_max = MUX_LINKS
        self.served = set()        # link ids of accepted connections
        self.accepted = 0          # connections accepted since the modem's start
        self.activity = {}         # link id -> time of its last data (CIPSTO)
        self.state_file = SERVER_STATE
        self.baud = 115200         # AT+UART_CUR (what the queries report; the bridge follows the Next)
        self.baud_def = 115200     # AT+UART_DEF / AT+UART: the rate after AT+RST
        self.passive = False       # AT+CIPRECVMODE=1
        self.dinfo = False         # AT+CIPDINFO=1
        self.rbufs = {}            # socket -> RecvBuffer (passive mode)

    def out(self, data, traced=True):
        if isinstance(data, str):
            data = data.encode("ascii", "replace")
        with self.txlock:
            if self.trace and traced:
                self.trace.line("M<", Trace.show(data))
            try:
                self.write(data)
            except OSError as exc:
                self.transport_error = exc
                self.running = False
                raise

    def log(self, *args):
        if self.verbose:
            print("m65esp:", *args, file=sys.stderr, flush=True)
        if self.trace:
            self.trace.line("--", " ".join(str(a) for a in args))

    def ok(self):
        self.out("OK\r\n")

    def error(self):
        self.out("ERROR\r\n")

    def reply(self, text):
        self.out(text + "OK\r\n")

    PRINTABLE_TAIL = re.compile(r"[\x20-\x7e]*\Z")

    def handle_command(self, line):
        line = line.strip()
        if not line:
            return
        if not line.upper().startswith("AT"):
            # bytes before the command (the Next sent them at another rate than the bridge's, as Nexus
            # File Share does when it tries a faster rate on a fixed-rate bitstream): the command is the
            # printable tail from its "AT"
            tail = self.PRINTABLE_TAIL.search(line).group(0)
            at = tail.upper().find("AT")
            if at < 0:
                self.log("non-AT line:", repr(line[:80]))
                return self.error()
            self.log("skipped before AT:", repr(line[:len(line) - len(tail) + at][:80]))
            line = tail[at:]
        raw = line[2:].strip()
        cmd = raw.upper()
        # the WiFi password never reaches a log
        shown = "AT+CWJAP=<redacted>" if cmd.startswith("+CWJAP") and "=" in cmd else line
        if self.verbose:
            print("m65esp: cmd:", shown, file=sys.stderr, flush=True)
        if self.trace:
            self.trace.line("N>", shown)
        if cmd.startswith("+UART"):
            return self.uart(cmd)
        name, separator, value = raw.partition("=")
        raw = name.upper().replace("_CUR", "").replace("_DEF", "") + separator + value
        cmd = raw.upper()
        if cmd == "":
            return self.ok()
        if cmd in ("E0", "E1"):
            self.echo = cmd == "E1"
            return self.ok()
        if cmd in ("+RST", "+RESTORE"):
            self.close_tcp(quiet=True)
            self.stop_server()
            self.close_links(quiet=True)
            self.mux = False
            self.passive = self.dinfo = False
            self.rbufs.clear()
            if cmd == "+RESTORE":
                self.baud_def = 115200
            self.baud = self.baud_def
            self.echo = True
            self.joined = True
            return self.out("OK\r\nready\r\nWIFI CONNECTED\r\nWIFI GOT IP\r\n")
        if cmd == "+GMR":
            return self.reply("AT version:1.7.4.0(module)\r\nSDK version:2.2.2\r\n"
                              f"m65esp {VERSION}\r\n")
        if cmd == "+CWMODE?":
            return self.reply(f"+CWMODE:{self.mode}\r\n")
        if cmd.startswith("+CWMODE="):
            if cmd not in ("+CWMODE=1", "+CWMODE=2", "+CWMODE=3"):
                return self.error()
            self.mode = int(cmd[-1])
            return self.ok()
        if cmd == "+CWJAP?":
            if not self.joined:
                return self.reply("No AP\r\n")
            return self.reply(f'+CWJAP:"{self.ssid}","02:00:00:00:00:01",1,-30\r\n')
        if cmd.startswith("+CWJAP="):
            try:
                fields = self.fields(raw)
                if len(fields) < 2:
                    return self.error()
                self.ssid = fields[0] or FAKE_SSID
            except (ValueError, csv.Error):
                return self.error()
            self.joined = True
            return self.reply("WIFI CONNECTED\r\nWIFI GOT IP\r\n")
        if cmd == "+CWQAP":
            self.close_tcp(quiet=True)
            self.close_links()
            self.joined = False
            return self.ok()
        if cmd == "+CWLAP":
            return self.reply(f'+CWLAP:(0,"{FAKE_SSID}",-30,"02:00:00:00:00:01",1)\r\n')
        if cmd == "+CIPMUX?":
            return self.reply(f"+CIPMUX:{int(self.mux)}\r\n")
        if cmd in ("+CIPMUX=0", "+CIPMUX=1"):
            want = cmd == "+CIPMUX=1"
            with self.txlock:
                if want != self.mux and (self.sock is not None or self.links or self.listener):
                    return self.out("link is builded\r\n\r\nERROR\r\n")
                self.mux = want
            return self.ok()
        if cmd.startswith("+CIPSTART="):
            return self.mux_start(raw) if self.mux else self.cip_start(raw)
        if cmd.startswith("+CIPSEND="):
            return self.mux_send(raw) if self.mux else self.cip_send(raw)
        if cmd.startswith("+CIPCLOSE="):
            return self.mux_close(raw) if self.mux else self.error()
        if cmd == "+CIPCLOSE":
            if self.sock is None:
                return self.error()   # also in multi-connection mode: there it needs a link id
            self.close_tcp()
            return self.ok()
        if cmd == "+CIPSTATUS":
            with self.txlock:
                live = self.sock is not None or bool(self.links)
                status = 3 if live else (2 if self.joined else 5)
                info = f"STATUS:{status}\r\n"
                if self.sock:
                    kind = "UDP" if self.sock.type == socket.SOCK_DGRAM else "TCP"
                    info += f'+CIPSTATUS:0,"{kind}","{self.host}",{self.port},0,0\r\n'
                for link, (_, host, port, kind) in sorted(self.links.items()):
                    info += f'+CIPSTATUS:{link},"{kind}","{host}",{port},0,0\r\n'
                return self.reply(info)
        if cmd in ("+CIPSTA?", "+CIFSR"):
            ip, gw, mask = self.station()
            if cmd == "+CIFSR":
                return self.reply(f'+CIFSR:STAIP,"{ip}"\r\n+CIFSR:STAMAC,"02:00:00:00:00:02"\r\n')
            return self.reply(f'+CIPSTA:ip:"{ip}"\r\n'
                              f'+CIPSTA:gateway:"{gw}"\r\n'
                              f'+CIPSTA:netmask:"{mask}"\r\n')
        if cmd.startswith("+CIPSERVER=") or cmd == "+CIPSERVER?":
            return self.cip_server(cmd)
        if cmd == "+CIPSTO?":
            return self.reply(f"+CIPSTO:{self.server_sto}\r\n")
        if cmd.startswith("+CIPSTO="):
            try:
                sto = int(cmd.split("=", 1)[1])
            except ValueError:
                return self.error()
            if not 0 <= sto <= 7200:
                return self.error()
            self.server_sto = sto
            return self.ok()
        if cmd == "+CIPSERVERMAXCONN?":
            return self.reply(f"+CIPSERVERMAXCONN:{self.server_max}\r\n")
        if cmd.startswith("+CIPSERVERMAXCONN="):
            try:
                n = int(cmd.split("=", 1)[1])
            except ValueError:
                return self.error()
            if not 1 <= n <= MUX_LINKS or self.listener:
                return self.error()
            self.server_max = n
            return self.ok()
        if cmd == "+CIPDNS?":
            return self.reply(f'+CIPDNS:1,"{FAKE_GW}"\r\n')
        if cmd.startswith("+PING="):
            return self.ping(raw)
        if cmd == "+CIPMODE?":
            return self.reply("+CIPMODE:0\r\n")
        if cmd == "+CIPRECVMODE?":
            return self.reply("+CIPRECVMODE:%d\r\n" % self.passive)
        if cmd in ("+CIPRECVMODE=0", "+CIPRECVMODE=1"):
            return self.recv_mode(cmd[-1] == "1")
        if cmd.startswith("+CIPRECVDATA="):
            return self.recv_data(raw)
        if cmd == "+CIPRECVLEN?":
            return self.recv_len()
        if cmd == "+CIPDINFO?":
            return self.reply("+CIPDINFO:%d\r\n" % self.dinfo)
        if cmd in ("+CIPDINFO=0", "+CIPDINFO=1"):
            self.dinfo = cmd[-1] == "1"
            return self.ok()
        if cmd in ("+CIPMODE=0", "+SLEEP=0", "+CWAUTOCONN=1"):
            return self.ok()
        # station configuration: the module owns the real addressing and DNS
        if cmd.startswith(("+CWDHCP=", "+CIPSTA=", "+CIPDNS=", "+CWLAPOPT=")):
            return self.ok()
        return self.error()

    UART_RE = re.compile(r"\+UART(_CUR|_DEF)?(?:(\?)|=(\d+),(\d+),(\d+),(\d+),(\d+))$")

    def uart(self, cmd):
        """AT+UART_CUR / AT+UART_DEF / AT+UART: set or query the rate.  Nothing changes on the line here: the
        bridge in the FPGA follows the prescaler the Next writes after the OK (as a real ESP switches
        after its OK); the rate is kept for the queries (.espbaud reads it back with AT+UART_CUR?)."""
        m = self.UART_RE.match(cmd)
        if not m:
            return self.error()
        kind = m.group(1) or ""
        if m.group(2):
            rate = self.baud_def if kind == "_DEF" else self.baud
            return self.reply(f"+UART{kind}:{rate},8,1,0,0\r\n")
        rate, bits, stop, parity, flow = (int(m.group(i)) for i in range(3, 8))
        if not UART_MIN <= rate <= UART_MAX or bits != 8 or stop != 1 or parity != 0 or flow > 3:
            return self.error()    # the bridge carries 8N1 only
        self.baud = rate
        if kind != "_CUR":
            self.baud_def = rate   # AT+UART (old firmware) and AT+UART_DEF are permanent
        self.log("rate:", rate, "(permanent)" if kind != "_CUR" else "")
        return self.ok()

    @staticmethod
    def fields(raw):
        return next(csv.reader([raw.split("=", 1)[1]], escapechar="\\", strict=True))

    def cip_start(self, raw):
        try:
            fields = self.fields(raw)
            if fields and fields[0].upper() == "UDP":
                return self.udp_start(fields)
            if len(fields) != 3 or fields[0].upper() != "TCP":
                return self.error()
            host, port = fields[1], int(fields[2])
            if not 1 <= port <= 65535:
                return self.error()
        except (ValueError, csv.Error):
            return self.error()
        self.close_tcp(quiet=True)
        try:
            busy = None
            if self.library is not None and host.lower() == m65zxncat.API_HOST and port == m65zxncat.API_PORT:
                # zxdb-dl's API host: the local library (+ the online sources) answers
                sock, server_end = socket.socketpair()
                busy = threading.Event()
                threading.Thread(target=m65zxnlib.serve_connection,
                                 args=(self.library, server_end, self.library.log, busy), daemon=True).start()
            else:
                sock = socket.create_connection((host, port), timeout=10)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            sock.settimeout(0.5)
        except OSError as exc:
            self.log("connect failed:", exc)
            return self.error()
        with self.txlock:
            self.sock = sock
            self.host, self.port = host, port
            self.log("TCP connected:", host, port)
            self.out("CONNECT\r\nOK\r\n")
            self.recv_thread = threading.Thread(target=self.receive, args=(sock,), daemon=True)
            self.recv_thread.start()
            if busy is not None:
                threading.Thread(target=self.keepalive, args=(sock, busy), daemon=True).start()

    @staticmethod
    def udp_fields(fields):
        """"UDP","host",port[,local port[,mode]] -> (host, port); ValueError when malformed"""
        if not 3 <= len(fields) <= 5:
            raise ValueError("UDP fields")
        host, port = fields[1], int(fields[2])
        if not host or not 1 <= port <= 65535 or any(int(f) < 0 for f in fields[3:] if f != ""):
            raise ValueError("UDP port")
        return host, port

    def udp_open(self, host, port):
        """a connected UDP socket (an ephemeral local port: nothing is bound for the LAN)"""
        info = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)[0]
        sock = socket.socket(info[0], socket.SOCK_DGRAM)
        try:
            sock.connect(info[4])
        except OSError:
            sock.close()
            raise
        sock.settimeout(0.5)
        return sock

    def udp_start(self, fields):
        """single-connection AT+CIPSTART="UDP",...: CIPSEND sends datagrams, each answer is one +IPD"""
        try:
            host, port = self.udp_fields(fields)
        except ValueError:
            return self.error()
        self.close_tcp(quiet=True)
        try:
            sock = self.udp_open(host, port)
        except OSError as exc:
            self.log("UDP failed:", host, port, exc)
            return self.error()
        with self.txlock:
            self.sock = sock
            self.host, self.port = host, port
            self.log("UDP link:", host, port)
            self.out("CONNECT\r\nOK\r\n")
            self.recv_thread = threading.Thread(target=self.receive, args=(sock, True), daemon=True)
            self.recv_thread.start()

    def ping(self, raw):
        """AT+PING="host": the time of a TCP connection to port 80 (accepted or refused = an answer)"""
        try:
            fields = self.fields(raw)
            if len(fields) != 1 or not fields[0]:
                return self.error()
            host = fields[0]
            addr = socket.getaddrinfo(host, PING_PORT, socket.AF_INET, socket.SOCK_STREAM)[0][4]
        except (ValueError, csv.Error, OSError) as exc:
            self.log("ping failed:", exc)
            return self.error()
        t0 = time.monotonic()
        if not self.ping_connect(addr):
            return self.out("+timeout\r\n\r\nERROR\r\n")
        return self.out("+%d\r\n\r\nOK\r\n" % max(1, round((time.monotonic() - t0) * 1000)))

    def ping_connect(self, addr):
        """True when the host answers a TCP connection (accepted or refused) within PING_TIMEOUT"""
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.settimeout(PING_TIMEOUT)
        try:
            sock.connect(addr)
            return True
        except ConnectionRefusedError:
            return True
        except OSError as exc:
            self.log("ping:", addr[0], exc)
            return False
        finally:
            sock.close()

    # ---- passive receive mode (AT+CIPRECVMODE=1), AT+CIPDINFO ----

    RECVDATA_HEAD = "+CIPRECVDATA,%d:"   # the AT 1.7 form (ESP-AT 2.x: "+CIPRECVDATA:%d,")
    ONE_NOTICE = True                    # one +IPD notice until the next read (the firmware's rule)

    def ipd_head(self, link, size, sock):
        """an active-mode +IPD header: +IPD,[<id>,]<len>[,<ip>,<port>]:"""
        peer = ""
        if self.dinfo:
            try:
                addr = sock.getpeername()
            except OSError:
                addr = None
            if not isinstance(addr, tuple):      # the library's local pair: the host asked for
                addr = (self.host, self.port) if link is None else self.links.get(link, (0, "0.0.0.0", 0))[1:3]
            peer = f",{addr[0]},{addr[1]}"
        return (f"+IPD,{size}{peer}:" if link is None else f"+IPD,{link},{size}{peer}:").encode()

    def notice(self, link, rb, send=True):
        rb.notified = True
        text = (f"+IPD,{len(rb.data)}\r\n" if link is None else f"+IPD,{link},{len(rb.data)}\r\n").encode()
        if send:
            self.out(text)
        return text

    def passive_room(self, sock):
        """how many bytes the receiver may read now; 0 after waiting up to 0.5 s for a read to make room"""
        with self.txlock:
            rb = self.rbufs.setdefault(sock, RecvBuffer())
            if not rb.limited:
                rb.limited = True
                try:   # a small kernel buffer: the TCP window closes soon after ours is full
                    sock.setsockopt(socket.SOL_SOCKET, socket.SO_RCVBUF, PASSIVE_RCVBUF)
                except OSError:
                    pass
            room = RECV_BUFFER - len(rb.data)
            if room <= 0:
                rb.room.clear()
        if room <= 0:
            rb.room.wait(0.5)
            return 0
        return min(room, 1024)

    def passive_put(self, sock, link, data, udp=False):
        """received data into the link's buffer (under txlock); a notice unless one is still unread"""
        rb = self.rbufs.setdefault(sock, RecvBuffer())
        if udp and len(rb.data) + len(data) > RECV_BUFFER:
            self.log("passive: UDP datagram of", len(data), "bytes dropped (buffer full)")
            return
        rb.data.extend(data)
        rb.peak = max(rb.peak, len(rb.data))
        if not rb.notified or not self.ONE_NOTICE:
            self.notice(link, rb)

    def passive_eof(self, sock):
        """the peer closed (under txlock): True when data is still buffered (the link stays readable)"""
        rb = self.rbufs.get(sock)
        if rb is None or not rb.data:
            return False
        rb.eof = True
        self.log("passive: peer closed,", len(rb.data), "bytes still buffered")
        return True

    def drop_buffer(self, sock):
        rb = self.rbufs.pop(sock, None)
        if rb is not None:
            rb.room.set()            # a waiting receiver looks again (and finds its link gone)

    def link_socket(self, link):
        return self.sock if link is None else self.links.get(link, (None,))[0]

    def recv_mode(self, passive):
        """AT+CIPRECVMODE=0/1; =0 hands what is buffered out as active +IPD frames"""
        with self.txlock:
            self.passive = passive
            if not passive:
                links = [(None, self.sock)] + [(k, v[0]) for k, v in sorted(self.links.items())]
                for link, sock in links:
                    rb = self.rbufs.pop(sock, None) if sock is not None else None
                    if rb is None:
                        continue
                    rb.room.set()
                    if rb.data:
                        self.out(self.ipd_head(link, len(rb.data), sock) + bytes(rb.data))
                    if rb.eof:
                        self.close_tcp() if link is None else self.close_link(link)
            self.log("receive mode:", "passive" if passive else "active")
            return self.ok()

    def recv_data(self, raw):
        """AT+CIPRECVDATA=<len> / =<id>,<len> (CIPMUX=1)"""
        try:
            parts = raw.split("=", 1)[1].split(",")
            if len(parts) != (2 if self.mux else 1):
                return self.error()
            link = self.link_id(parts[0]) if self.mux else None
            size = int(parts[-1])
        except ValueError:
            return self.error()
        if not self.passive or not 1 <= size <= 0x7FFFFFFF:
            return self.error()
        with self.txlock:
            sock = self.link_socket(link)
            rb = self.rbufs.get(sock) if sock is not None else None
            if rb is None or not rb.data:
                return self.error()
            chunk = bytes(rb.data[:size])
            del rb.data[:size]
            rb.room.set()
            parts = [(self.RECVDATA_HEAD % len(chunk)).encode() + chunk, b"\r\nOK\r\n"]
            if rb.data:                    # data left: say so (a reader that waits for notices goes on)
                parts.append(self.notice(link, rb, send=False))
            if self.trace:
                for part in parts:
                    self.trace.line("M<", Trace.show(part))
            self.out(b"".join(parts), traced=False)   # one write: no small segment held back by Nagle
            if not rb.data:
                rb.notified = False
                if rb.eof:
                    self.close_tcp() if link is None else self.close_link(link)

    def recv_len(self):
        """AT+CIPRECVLEN?: bytes buffered (CIPMUX=1: for links 0-4)"""
        with self.txlock:
            def size(link):
                sock = self.link_socket(link)
                rb = self.rbufs.get(sock) if sock is not None else None
                return len(rb.data) if rb else 0
            if self.mux:
                return self.reply("+CIPRECVLEN:%s\r\n" % ",".join(str(size(i)) for i in range(MUX_LINKS)))
            return self.reply("+CIPRECVLEN:%d\r\n" % size(None))

    # ---- multi-connection mode (AT+CIPMUX=1) ----

    def link_id(self, text):
        link = int(text)
        if not 0 <= link < MUX_LINKS:
            raise ValueError("link id")
        return link

    def mux_start(self, raw):
        """AT+CIPSTART=<id>,"TCP"|"UDP","host",port[,...]"""
        try:
            fields = self.fields(raw)
            if len(fields) < 4:
                return self.error()
            link, kind = self.link_id(fields[0]), fields[1].upper()
            if kind == "TCP":
                if len(fields) > 5:
                    return self.error()
                host, port = fields[2], int(fields[3])
                if not 1 <= port <= 65535 or (len(fields) == 5 and not 0 <= int(fields[4]) <= 7200):
                    return self.error()
            elif kind == "UDP":
                host, port = self.udp_fields(fields[1:])
            else:
                return self.error()   # SSL: not supported
        except (ValueError, csv.Error):
            return self.error()
        with self.txlock:
            if link in self.links:
                return self.out("ALREADY CONNECTED\r\n\r\nERROR\r\n")
        try:
            if kind == "UDP":
                sock = self.udp_open(host, port)
            else:
                sock = socket.create_connection((host, port), timeout=10)
                sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                sock.settimeout(0.5)
        except socket.gaierror as exc:
            self.log("link", link, "DNS failed:", host, exc)
            return self.out("DNS Fail\r\n\r\nERROR\r\n")
        except OSError as exc:
            self.log("link", link, "connect failed:", host, port, exc)
            return self.out(f"{link},CLOSED\r\n\r\nERROR\r\n")
        with self.txlock:
            self.links[link] = (sock, host, port, kind)
            self.log("link", link, kind, "connected:", host, port)
            self.out(f"{link},CONNECT\r\n\r\nOK\r\n")
            threading.Thread(target=self.mux_receive, args=(link, sock, kind == "UDP"), daemon=True).start()

    def mux_send(self, raw):
        """AT+CIPSEND=<id>,<n>"""
        try:
            parts = raw.split("=", 1)[1].split(",")
            if len(parts) != 2:
                return self.error()
            link, size = self.link_id(parts[0]), int(parts[1])
        except ValueError:
            return self.error()
        with self.txlock:
            if link not in self.links:
                return self.out("link is not valid\r\n\r\nERROR\r\n")
        if not 1 <= size <= 2048:
            return self.error()
        self.out("OK\r\n> ")
        data = self.read_exact(size)
        if data is None:
            return self.out("SEND FAIL\r\n")
        if self.trace:
            self.trace.payload(data)
        with self.txlock:     # SEND OK before any +IPD of the answer
            entry = self.links.get(link)
            try:
                if entry is None:
                    raise OSError("link closed")
                entry[0].sendall(data)
                self.activity[link] = time.monotonic()
            except OSError as exc:
                self.log("link", link, "send failed:", exc)
                self.out("SEND FAIL\r\n")
                return self.close_link(link)
            self.log("link", link, "sent:", len(data), "bytes")
            self.out(f"\r\nRecv {size} bytes\r\n\r\nSEND OK\r\n")

    def mux_close(self, raw):
        """AT+CIPCLOSE=<id> (5: every link)"""
        try:
            link = int(raw.split("=", 1)[1])
        except ValueError:
            return self.error()
        if link == MUX_LINKS:
            self.close_links()
            return self.out("\r\nOK\r\n")
        with self.txlock:
            if not 0 <= link < MUX_LINKS or link not in self.links:
                return self.error()
            self.close_link(link)
            return self.out("\r\nOK\r\n")    # <id>,CLOSED, a blank line, OK

    def mux_receive(self, link, sock, udp):
        try:
            while self.running:
                size = 2048 if udp else 1024
                if self.passive and not udp:
                    if self.links.get(link, (None,))[0] is not sock:
                        return
                    size = self.passive_room(sock)
                    if not size:
                        continue      # the buffer is full: the socket is not read (TCP holds the server)
                try:
                    data = sock.recv(size)
                except socket.timeout:
                    continue
                except OSError:
                    if udp and self.links.get(link, (None,))[0] is sock:
                        continue  # an ICMP error does not end a UDP link
                    data = b""
                if udp and not data:
                    if self.links.get(link, (None,))[0] is not sock:
                        return
                    continue
                with self.txlock:
                    if self.links.get(link, (None,))[0] is not sock:
                        return    # closed or replaced: an old receiver never touches a new link
                    if not data:
                        if not self.passive_eof(sock):
                            self.close_link(link)
                        return    # with data buffered: CLOSED after the read that empties it
                    self.activity[link] = time.monotonic()
                    if self.passive:
                        self.passive_put(sock, link, data, udp)
                        continue
                    self.out(self.ipd_head(link, len(data), sock) + data)
        except OSError:
            with self.txlock:
                if self.links.get(link, (None,))[0] is sock:
                    self.close_link(link, quiet=True)

    def close_link(self, link, quiet=False):
        with self.txlock:
            entry = self.links.pop(link, None)
            if entry is None:
                return
            self.drop_buffer(entry[0])
            if link in self.served:
                self.served.discard(link)
                self.write_state()
            try:
                entry[0].shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            entry[0].close()
            self.log("link", link, "closed")
            if not quiet:
                self.out(f"{link},CLOSED\r\n")

    def close_links(self, quiet=False):
        with self.txlock:
            for link in sorted(self.links):
                self.close_link(link, quiet)

    # ---- server mode (AT+CIPSERVER) ----

    def lan_address(self):
        return lan_address()

    def station(self):
        """(ip, gateway, netmask) the queries report: the module's own with server mode, else RFC 5737"""
        if self.server_enabled:
            ip = self.lan_address()
            if ip:
                gw, mask = lan_route(ip)
                return ip, gw or FAKE_GW, mask or "255.255.255.0"
        return FAKE_IP, FAKE_GW, "255.255.255.0"

    def cip_server(self, cmd):
        """AT+CIPSERVER=1[,port] / =0[,1] / ?"""
        if cmd == "+CIPSERVER?":
            on = self.listener is not None
            return self.reply("+CIPSERVER:%d%s\r\n" % (on, ",%d" % self.server_port if on else ""))
        parts = cmd.split("=", 1)[1].split(",")
        try:
            mode = int(parts[0])
            arg = int(parts[1]) if len(parts) > 1 else None
        except ValueError:
            return self.error()
        if len(parts) > 2 or mode not in (0, 1):
            return self.error()
        if mode == 0:
            if self.listener is None:
                return self.error()
            self.stop_server()
            if arg == 1:
                with self.txlock:
                    for link in sorted(self.served):
                        self.close_link(link)
            return self.ok()
        port = SERVER_PORT if arg is None else arg
        if not self.server_enabled or not self.mux or not 1 <= port <= 65535:
            return self.error()
        if self.listener is not None:
            return self.out("no change\r\n\r\nOK\r\n") if port == self.server_port else self.error()
        addr = self.lan_address()
        if not addr:
            self.log("server: no LAN address")
            return self.error()
        lst = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        try:
            lst.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
            lst.bind((addr, port))
            lst.listen(MUX_LINKS)
        except OSError as exc:
            lst.close()
            self.log("server: cannot listen on %s:%d: %s" % (addr, port, exc))
            return self.error()
        lst.settimeout(0.5)
        self.listener, self.server_port, self.server_addr = lst, port, addr
        self.log("server: listening on %s:%d" % (addr, port))
        self.write_state()
        threading.Thread(target=self.accept_loop, args=(lst,), daemon=True).start()
        threading.Thread(target=self.idle_loop, args=(lst,), daemon=True).start()
        return self.ok()

    def stop_server(self):
        lst, self.listener = self.listener, None
        if lst is not None:
            try:
                lst.shutdown(socket.SHUT_RDWR)   # wakes the accept in progress: the port closes now
            except OSError:
                pass
            lst.close()
            self.log("server: stopped (port %s)" % self.server_port)
            self.server_port = None
        self.write_state()

    def write_state(self):
        """SERVER_STATE: "pid addr port accepted open" while listening, removed otherwise"""
        if not self.state_file:
            return
        try:
            if self.listener is not None:
                tmp = self.state_file + ".tmp"
                with open(tmp, "w") as fh:
                    fh.write("%d %s %d %d %d\n" % (os.getpid(), self.server_addr, self.server_port,
                                                    self.accepted, len(self.served)))
                os.replace(tmp, self.state_file)
            elif os.path.exists(self.state_file):
                os.unlink(self.state_file)
        except OSError:
            pass

    def accept_loop(self, lst):
        while self.running and self.listener is lst:
            try:
                conn, peer = lst.accept()
            except socket.timeout:
                continue
            except OSError:
                return
            if not allowed_peer(peer[0]):
                self.log("server: refused %s (not a private address)" % peer[0])
                conn.close()
                continue
            with self.txlock:
                free = [i for i in range(MUX_LINKS) if i not in self.links]
                if self.listener is not lst or not free or len(self.served) >= self.server_max:
                    self.log("server: refused %s (no free link)" % peer[0])
                    conn.close()
                    continue
                link = free[0]
                conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
                conn.settimeout(0.5)
                self.links[link] = (conn, peer[0], peer[1], "TCP")
                self.served.add(link)
                self.activity[link] = time.monotonic()
                self.accepted += 1
                self.log("server: link %d from %s:%d" % (link, peer[0], peer[1]))
                self.out(f"{link},CONNECT\r\n")
                threading.Thread(target=self.mux_receive, args=(link, conn, False), daemon=True).start()
                self.write_state()

    def idle_loop(self, lst):
        """AT+CIPSTO: a served connection without traffic for that long is closed (0 = never)"""
        while self.running and self.listener is lst:
            time.sleep(0.5)
            if not self.server_sto:
                continue
            now = time.monotonic()
            with self.txlock:
                for link in sorted(self.served):
                    if now - self.activity.get(link, now) > self.server_sto:
                        self.log("server: link %d idle for %d s" % (link, self.server_sto))
                        self.close_link(link)

    def keepalive(self, sock, busy):
        """CR LF between frames while the library makes a reply (a slow online search): .http waits for
        '+IPD' and skips other bytes, each byte restarts its no-data time-out"""
        while self.running and self.sock is sock:
            busy.wait(1.0)
            if not busy.is_set():
                continue
            time.sleep(KEEPALIVE_S)
            with self.txlock:
                if (self.sock is sock and busy.is_set() and self.running
                        and time.monotonic() >= self.hold_ipd_until):
                    try:
                        self.out(b"\r\n")
                    except OSError:
                        return

    # .http v1.0.0 sends a POST with an empty body as AT+CIPSEND=0, then its write loop decrements BC
    # from 0 and writes 65536 bytes of Z80 memory.  ERROR does not help: it keeps scanning the UART
    # for '>' and finds one inside the server's +IPD reply, then sends memory as AT "commands".  So
    # the frame is accepted, the runaway bytes are dropped (never sent to the server) and any +IPD is
    # held back until SEND OK: the client sees the normal sequence.
    RUNAWAY_ZERO_SEND = 65536

    # the server answers as soon as it has the headers, so its reply could otherwise reach the client
    # (and its '>') before CIPSEND=0 is issued
    EMPTY_BODY = re.compile(rb"content-length:[ \t]*0+\r\n(?:.*\r\n)*\r\n\Z", re.IGNORECASE)
    ZERO_SEND_GRACE = 2.0
    # a POST with "Content-Length: " and no value (.http called without -l): servers answer 400; the
    # value meant is 0
    EMPTY_LENGTH = re.compile(rb"(?im)^(content-length:)[ \t]*\r\n")

    def cip_send_zero(self):
        with self.txlock:        # the receiver blocks here; the server's reply stays queued
            self.out("OK\r\n> ")
            dropped = self.drain(self.RUNAWAY_ZERO_SEND)
            self.log("CIPSEND=0: discarded", dropped, "runaway client bytes")
            self.out("SEND OK\r\n")
            self.hold_ipd_until = 0.0

    def cip_send(self, raw):
        try:
            size = int(raw.split("=", 1)[1])
            if size == 0 and self.sock is not None:
                return self.cip_send_zero()
            if not 1 <= size <= 2048 or self.sock is None:
                return self.error()
        except ValueError:
            return self.error()
        self.out("OK\r\n> ")
        data = self.read_exact(size)
        if data is None:
            self.close_tcp(quiet=True)
            return self.out("SEND FAIL\r\n")
        if self.trace:
            self.trace.payload(data)
        # a fast server can answer before sendall returns: SEND OK before any +IPD, each frame whole
        with self.txlock:
            sock = self.sock
            try:
                if sock is None:
                    raise OSError("connection closed")
                fixed = self.EMPTY_LENGTH.sub(rb"\1 0\r\n", data)
                if fixed != data:
                    self.log("empty Content-Length header sent as 0")
                    data = fixed
                sock.sendall(data)
            except OSError as exc:
                self.log("send failed:", exc)
                self.out("SEND FAIL\r\n")
                return self.close_tcp(quiet=True)
            self.log("TCP sent:", len(data), "bytes")
            self.out("SEND OK\r\n")
            if self.EMPTY_BODY.search(data):
                self.hold_ipd_until = time.monotonic() + self.ZERO_SEND_GRACE

    def receive(self, sock, udp=False):
        try:
            while self.running:
                size = 2048 if udp else 1024
                if self.passive and not udp:
                    if self.sock is not sock:
                        return
                    size = self.passive_room(sock)
                    if not size:
                        continue      # the buffer is full: the socket is not read (TCP holds the server)
                try:
                    data = sock.recv(size)
                except socket.timeout:
                    continue
                except OSError:
                    if udp and self.sock is sock:
                        continue  # an ICMP error does not end a UDP link
                    data = b""
                if udp and not data:
                    if self.sock is not sock:
                        return
                    continue      # an empty datagram
                while True:
                    while time.monotonic() < self.hold_ipd_until and self.running:
                        time.sleep(0.01)  # an empty-body CIPSEND=0 is expected
                    with self.txlock:
                        # the hold is set under the lock with SEND OK: data that arrived while the send
                        # held the lock waits here too (it used to slip out before the CIPSEND=0)
                        if time.monotonic() < self.hold_ipd_until and self.running:
                            continue
                        if self.sock is not sock:
                            return  # an old receiver cannot close a new connection
                        if not data:
                            if not self.passive_eof(sock):
                                self.close_tcp()
                            return  # with data buffered: CLOSED after the read that empties it
                        self.log("TCP received:", len(data), "bytes")
                        if self.passive:
                            self.passive_put(sock, None, data, udp)
                        else:
                            self.out(self.ipd_head(None, len(data), sock) + data)
                        break
        except OSError:
            self.close_tcp(quiet=True, expected=sock)

    def close_tcp(self, quiet=False, expected=None):
        with self.txlock:
            if expected is not None and self.sock is not expected:
                return
            sock, self.sock = self.sock, None
            if sock:
                self.drop_buffer(sock)
                try:
                    sock.shutdown(socket.SHUT_RDWR)
                except OSError:
                    pass
                sock.close()
                if not quiet:
                    self.out("CLOSED\r\n")

    def read_exact(self, size, timeout=30):
        raise NotImplementedError

    def drain(self, limit, idle=1.0, timeout=30):
        raise NotImplementedError

    def read_byte(self, timeout):
        raise NotImplementedError

    LEADING_BLANKS = b" \t\x00"

    def service(self):
        """command lines until the transport fails or running is cleared"""
        buf = bytearray()
        overflow = False
        while self.running:
            byte = self.read_byte(0.2)
            if not byte:
                continue
            # echo text only: binary bytes (a runaway memory dump) are never echoed
            if self.echo and (32 <= byte[0] < 127 or byte in b"\r\n"):
                self.out(byte, traced=False)
            if not buf and byte in self.LEADING_BLANKS:
                continue      # blanks before "AT" (a stuck CIPSEND flushed with spaces)
            # the whole CR LF is consumed before a CIPSEND payload is read
            if byte == b"\n":
                if overflow:
                    self.error()
                elif buf:
                    self.handle_command(buf.decode("ascii", "replace"))
                buf.clear()
                overflow = False
            elif not overflow:
                buf.extend(byte)
                if len(buf) > 1024:
                    buf.clear()
                    overflow = True
        if self.transport_error:
            raise self.transport_error


def stats_mon_in(path):
    """m65io's count of monitor bytes the bridge has taken (stats file, rewritten twice a second)"""
    try:
        with open(path) as fh:
            text = fh.read()
        for f in text.split():
            if f.startswith("mon_in="):
                return int(f[7:])
    except (OSError, ValueError):
        pass
    return None


class PipeEsp(EspProxy):
    """the modem on m65io's monitor pipe (a TCP connection; m65io's other clients see the same
    bytes, so it must be the only one while the Next-compatible core runs)"""

    def __init__(self, conn, stats=None, verbose=False, window=PIPE_WINDOW):
        super().__init__(self.write_pipe, verbose)
        self.conn = conn
        self.stats = stats
        self.window = window
        self.rx = bytearray()
        self.rx_cv = threading.Condition()
        self.closed = False
        self.sent = 0
        self.base = stats_mon_in(stats) if stats else None
        self.t0 = time.monotonic()
        threading.Thread(target=self.reader, daemon=True).start()

    def reader(self):
        try:
            while self.running:
                d = self.conn.recv(4096)
                if not d:
                    break
                with self.rx_cv:
                    self.rx.extend(d)
                    self.rx_cv.notify_all()
        except OSError:
            pass
        with self.rx_cv:
            self.closed = True
            self.rx_cv.notify_all()

    def taken(self):
        """bytes the bridge has taken since the start: m65io's stats, else the line rate"""
        if self.base is not None:
            m = stats_mon_in(self.stats)
            if m is not None:
                return m - self.base
        return int((time.monotonic() - self.t0) * max(LINE_BPS, self.baud // 10))

    def write_pipe(self, data):
        off = 0
        while off < len(data):
            room = self.window - (self.sent - self.taken())
            if room <= 0:
                if not self.running:
                    raise OSError("stopped")
                time.sleep(0.05)
                continue
            n = min(room, len(data) - off)
            self.conn.sendall(data[off:off + n])
            self.sent += n
            off += n

    def read_byte(self, timeout):
        with self.rx_cv:
            if not self.rx and not self.closed:
                self.rx_cv.wait(timeout)
            if self.rx:
                b = bytes(self.rx[:1])
                del self.rx[:1]
                return b
            if self.closed:
                self.running = False
                self.transport_error = OSError("monitor pipe closed")
            return b""

    def read_exact(self, size, timeout=30):
        deadline = time.monotonic() + timeout
        with self.rx_cv:
            while len(self.rx) < size and not self.closed:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    return None
                self.rx_cv.wait(min(0.2, remaining))
            if len(self.rx) < size:
                return None
            d = bytes(self.rx[:size])
            del self.rx[:size]
            return d

    def drain(self, limit, idle=1.0, timeout=30):
        """discard up to limit bytes; stop early once the line is idle"""
        deadline = time.monotonic() + timeout
        last = time.monotonic()
        count = 0
        with self.rx_cv:
            while count < limit and not self.closed:
                now = time.monotonic()
                if now >= deadline or now - last >= idle:
                    break
                if self.rx:
                    n = min(len(self.rx), limit - count)
                    del self.rx[:n]
                    count += n
                    last = time.monotonic()
                else:
                    self.rx_cv.wait(0.1)
        return count


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=4510, help="m65io's monitor pipe")
    ap.add_argument("--stats", default="/run/m65io.stats", help="m65io's stats file (mon_in)")
    ap.add_argument("--library", metavar="DIR", help="answer zxdb-dl's API host from DIR (+ the online results)")
    ap.add_argument("--library-only", action="store_true", help="with --library: no online sources")
    ap.add_argument("--sources", default=",".join(m65zxncat.DEFAULT_SOURCES),
                    help="with --library: sources in order (%s)" % ",".join(m65zxncat.ALL_SOURCES))
    ap.add_argument("--max-size", type=int, default=m65zxncat.MAX_SIZE, help="largest online file listed")
    ap.add_argument("--state-dir", default=STATE_DIR, help="the catalogue's ids and sizes ('' = RAM only)")
    ap.add_argument("--trace", metavar="FILE", help="the AT exchange to FILE (default: M65_ZXN_ESP_TRACE / %s)" % TRACE_FLAG)
    ap.add_argument("--no-server", action="store_true", help="AT+CIPSERVER answers ERROR (M65_ZXN_ESP_SERVER=0)")
    ap.add_argument("-v", "--verbose", action="store_true")
    args = ap.parse_args()
    trace = None
    tpath = args.trace or trace_path()
    if tpath:
        try:
            trace = Trace(tpath)
            print("m65esp: AT trace to %s" % tpath, flush=True)
        except OSError as exc:
            print("m65esp: no trace (%s)" % exc, flush=True)
    library = None
    if args.library:
        say = lambda m: print("m65esp: " + m, flush=True)       # noqa: E731
        folder = m65zxnlib.Library(args.library, log=say)
        folder.scan(force=True)
        sources = ["local"] if args.library_only else [s for s in args.sources.split(",") if s]
        try:
            library = m65zxncat.build(sources, folder, args.state_dir or None, args.max_size, log=say)
        except ValueError as e:
            ap.error(str(e))
        library.log = say
        print("m65esp: library %s: %d files; sources %s" % (folder.root, len(folder.entries), ",".join(sources)),
              flush=True)
    stop = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: stop.set())
    signal.signal(signal.SIGINT, lambda *_: stop.set())
    print("m65esp: modem on %s:%d (virtual network %s)" % (args.host, args.port, FAKE_SSID), flush=True)
    while not stop.is_set():
        esp = None
        try:
            conn = socket.create_connection((args.host, args.port), timeout=5)
            conn.settimeout(None)
            conn.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            esp = PipeEsp(conn, args.stats if os.path.exists(args.stats) else None, args.verbose)
            esp.library = library
            esp.trace = trace
            esp.server_enabled = not args.no_server
            t = threading.Thread(target=esp.service, daemon=True)
            t.start()
            while t.is_alive() and not stop.is_set():
                t.join(0.5)
        except OSError as exc:
            print("m65esp: monitor pipe unavailable: %s; again in 2 s" % exc, flush=True)
        finally:
            if esp:
                esp.running = False
                esp.stop_server()
                esp.close_tcp(quiet=True)
                esp.close_links(quiet=True)
                try:
                    esp.conn.close()
                except OSError:
                    pass
        stop.wait(2.0)
    print("m65esp: stopped", flush=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
