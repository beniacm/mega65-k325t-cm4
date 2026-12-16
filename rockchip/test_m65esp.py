#!/usr/bin/env python3
"""test_m65esp.py -- the ESP8266 AT modem (m65esp.py) on the PC: a fake m65io monitor pipe (a local TCP
listener: what the test writes there is what the Next sends) and real local TCP servers; no FPGA, no
external network.

  python3 rockchip/test_m65esp.py [--control nouart|nopace|cronly|nogmr|oldclose|noclose|nomux|noudp|noping|
                                             noblank|notrace|leaktrace|noserver|nofilter|nostop|nosto|fakeip|noroute|noswitch|nogarbage|
                                             nopassive|nopressure|earlyclose|colonform|nodinfo|norecvlen|renotify]

Checks: queries, reset, SSL / CIPSERVER / transparent mode refused; the rate commands (AT+UART_CUR / _DEF / AT+UART set and
query, 8N1 only, AT+RST back to the permanent rate) and .espbaud's sequence; a 64 KB binary HTTP reply byte-exact with CR and
LF of the CIPSEND line in separate writes; a binary upload and an idle connection kept across receive
time-outs; the .http empty-body CIPSEND=0 runaway absorbed (no +IPD before SEND OK, no junk to the
server); an empty Content-Length sent as 0; a second CIPSTART does not get closed by the first
connection's receiver; the pipe closing ends service(); pacing: with a stats file that never shows
the bytes taken, the modem stops writing at PIPE_WINDOW bytes.
Controls (each must FAIL; together every test fails under at least one): nouart = AT+UART* answer
ERROR (the modem before the rate commands); nopace = the pacing never
waits; cronly = a command line ends at its CR (the LF is left in the pipe and becomes the first CIPSEND
payload byte); nogmr = AT+GMR answers ERROR; oldclose = a replaced connection's receiver closes the
current one; noclose = a closed pipe is not noticed.
Multi-connection, UDP, ping, blanks, trace (test_mux_*, test_udp_*, test_ping*, test_netsock_*, test_trace*):
netsock.bin's sequence (ATE0, AT+CIPCLOSE, AT+CIPMUX=1, two links at once, binary-exact +IPD,<id>,<n>,
Recv / SEND OK, ALREADY CONNECTED, link is not valid, <id>,CLOSED both ways, CIPMUX locked while a link is
open, AT+RST back to single mode), connection failures, its 2 KB blank flush followed by AT, a UDP
datagram exchange in both modes, AT+PING answer / time-out / DNS failure, the trace file (lines, hex,
redacted password, RAM-only paths).  Server mode (test_server_*): accept -> lowest free link id (after an outgoing link), data both ways
byte-exact, two clients at once, close from either side, CIPSTO idle close, non-private peers refused
(allowed_peer), --no-server, CIPSERVER=0 / AT+RST / the modem's end close the listener (connection
refused), a port in use -> ERROR, CIFSR shows the LAN address, the state file for m65d.  Controls:
noserver = CIPSERVER answers ERROR; nofilter = every peer allowed; nostop = CIPSERVER=0 / RST leave the
listener open; nosto = CIPSTO is ignored; fakeip = CIFSR keeps the documentation address; noroute = no
gateway / netmask from the route table; noswitch = --no-server is ignored; nogarbage = bytes before
"AT" make the line an ERROR (test_garbage_before_at).
Controls: nomux = CIPMUX=1 answers ERROR; noudp = UDP refused;
noping = AT+PING answers ERROR; noblank = blanks before AT are kept in the line; notrace = nothing is
written to the trace; leaktrace = the AT+CWJAP line is traced unredacted.
Passive receive mode (test_passive_*, test_cipdinfo, test_trace_passive, test_getit2_driver_sequence): mode switch and
AT+RST, one +IPD,<len> notice per read, AT+CIPRECVDATA reads binary-exact in the AT 1.7 form, CLOSED only after the
buffer is read empty, back-pressure (a server's 1 MB send stalls while nothing is read, the buffer stays at RECV_BUFFER,
then every byte arrives), both links of CIPMUX=1, UDP datagrams that do not fit dropped, CIPRECVMODE=0 hands the buffer
out, AT+CIPRECVLEN?, AT+CIPDINFO, the trace, and GetIt II 2.0.0's driver (GetIt2Driver, re-coded from its
disassembly) fetching 200 KB in passive mode.  Controls: nopassive = AT+CIPRECVMODE=1 answers ERROR (the modem
before); nopressure = the socket is read whatever the buffer holds; earlyclose = CLOSED at the socket's end, the
buffer dropped; colonform = the ESP-AT 2.x form +CIPRECVDATA:<n>,; nodinfo = AT+CIPDINFO answers ERROR; norecvlen =
AT+CIPRECVLEN answers ERROR; renotify = a notice for every received piece.  Exit 0 = all PASS.
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import os
import re
import select
import socket
import sys
import tempfile
import threading
import time
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m65esp
from m65esp import PipeEsp


class GetIt2Driver:
    """GetIt II 2.0.0's ESP driver, re-coded from its disassembly (GetIt-II.nex, bank 14 at 0x4000, entry
    0x6000): the commands, the byte-wise multi-pattern matcher (a pattern restarts at its first byte on a
    mismatch), its time-outs (in units of one 64K-poll loop, `unit` seconds) and the limits on non-matching
    bytes.  sock = the Next's side of the monitor pipe; pending = bytes read from it but not used yet."""

    OK, ERROR, FAIL, CLOSED = b"OK\r\n", b"ERROR\r\n", b"FAIL\r\n", b"CLOSED\r\n"

    class Result:
        status = filename = None
        body = b""

    def __init__(self, sock, pending=None, unit=0.15, chunk=2048, pace=None):
        self.sock, self.pending, self.unit, self.chunk = sock, bytearray() if pending is None else pending, unit, chunk
        self.pace = pace                           # bytes/s: a slow reader (the Z80 saving to the card)
        self.passive = False
        self.reads, self.log = [], []

    def byte(self, units):
        if not self.pending:
            if not select.select([self.sock], [], [], units * self.unit)[0]:
                raise TimeoutError("driver: no byte in %d units" % units)
            d = self.sock.recv(65536)
            if not d:
                raise TimeoutError("driver: pipe closed")
            self.pending.extend(d)
        c = self.pending[0]
        del self.pending[0]
        return c

    def wait(self, patterns, units, junk):
        """the number (1..) of the first pattern completed; 0 after `junk` bytes that complete none"""
        idx = [0] * len(patterns)
        while junk:
            c = self.byte(units)
            for i, p in enumerate(patterns):
                if p[idx[i]] == c:
                    idx[i] += 1
                    if idx[i] == len(p):
                        return i + 1
                else:
                    idx[i] = 1 if p[0] == c else 0
            junk -= 1
        return 0

    def command(self, text, units, patterns=None, junk=1024):
        self.sock.sendall(text + b"\r\n")
        r = self.wait(patterns or [self.OK, self.ERROR, self.FAIL, self.CLOSED], units, junk)
        self.log.append("%s -> %d" % (text.decode(), r))
        return r

    def digits(self, units, first=None):
        """up to 5 digits; (value, the byte that ended them)"""
        value, n = 0, 0
        c = self.byte(units) if first is None else first
        while 0x30 <= c <= 0x39 and n < 6:
            value, n = value * 10 + c - 0x30, n + 1
            c = self.byte(units)
        return value, c

    def get(self, host, port, path):
        """one HTTP GET the way GetIt II makes it; a Result (body = what arrived after the headers)"""
        res, self.reads = self.Result(), []
        self.pending.clear()                       # 0x6a42: the UART is emptied before "AT"
        if self.command(b"AT", 3, [self.OK]) != 1:
            raise AssertionError("driver: no answer to AT")
        self.command(b"AT+CIPCLOSE", 3)
        for c in (b"ATE0", b"AT+CIPMODE=0", b"AT+CIPMUX=0"):
            if self.command(c, 16) != 1:
                raise AssertionError("driver: %s failed" % c)
        self.passive = self.command(b"AT+CIPRECVMODE=1", 16) == 1   # ERROR: active mode
        self.command(b"AT+CIPDINFO=0", 16)
        if self.command(b'AT+CIPSTART="TCP","%s",%d' % (host.encode(), port), 78) != 1:
            raise AssertionError("driver: CIPSTART failed")
        req = b"GET %s HTTP/1.1\r\nHost: %s\r\nConnection: close\r\n\r\n" % (path.encode(), host.encode())
        if self.command(b"AT+CIPSEND=%d" % len(req), 16, [b">", self.ERROR, self.FAIL, self.CLOSED]) != 1:
            raise AssertionError("driver: no prompt")
        self.sock.sendall(req)
        if self.wait([b"SEND OK\r\n", self.ERROR, self.FAIL, self.CLOSED], 78, 1024) != 1:
            raise AssertionError("driver: no SEND OK")
        head, body, length = bytearray(), bytearray(), None

        def consume(n):
            """n data bytes; True when Content-Length is complete (the rest of the frame is left unread)"""
            nonlocal length
            for _ in range(n):
                c = self.byte(78)
                if length is None or b"\r\n\r\n" not in head:
                    head.extend(bytes([c]))
                    if head.endswith(b"\r\n\r\n"):
                        lines = bytes(head).split(b"\r\n")
                        res.status = lines[0].split(b" ")[1]
                        for line in lines[1:]:
                            k, _, v = line.partition(b":")
                            if k.lower() == b"content-length":
                                length = int(v)
                            if k.lower() == b"content-disposition" and b"filename=" in v:
                                res.filename = v.split(b"filename=")[1].strip().strip(b'"')
                        if length == 0:
                            return True
                else:
                    body.extend(bytes([c]))
                    if len(body) == length:
                        return True
            return False

        closed, done = False, False
        by_length = False
        while not done:
            r = self.wait([b"+IPD,", self.CLOSED, b"SEND FAIL"], 78, 2048)
            if r in (0, 3):
                raise AssertionError("driver: receive failed (%d)" % r)
            if r == 2 and not self.passive:
                break
            if r == 1:
                n, end = self.digits(78)
                if end == 0x3A:                    # +IPD,<n>:<data> (active mode)
                    done = by_length = consume(n)
                    continue
                if end != 0x0D:                    # 0x2C (CIPDINFO=1) is not used with CIPDINFO=0
                    continue
            else:
                closed = True
            while not done:                        # 0x6630: passive mode, fetch
                want = self.chunk if b"\r\n\r\n" in head else 256
                self.sock.sendall(b"AT+CIPRECVDATA=%d\r\n" % want)
                r = self.wait([b"+CIPRECVDATA", self.ERROR, self.CLOSED], 16, 1024)
                while r == 3:
                    closed = True
                    r = self.wait([b"+CIPRECVDATA", self.ERROR, self.CLOSED], 16, 1024)
                if r == 0:
                    raise AssertionError("driver: no answer to CIPRECVDATA")
                if r == 2:
                    if closed:
                        done = True
                    break
                self.byte(78)                      # one byte skipped (',' or ':'), then the digits
                n, _ = self.digits(78)
                self.reads.append(n)
                if n:
                    done = by_length = consume(n)
                    if self.pace:
                        time.sleep(n / self.pace)
                if self.wait([self.OK], 3, 1024) != 1:
                    raise AssertionError("driver: no OK after CIPRECVDATA")
                if done or n >= want:
                    continue
                if closed:
                    done = True
                break
        if by_length:                              # 0x673d: Content-Length complete
            self.command(b"AT+CIPCLOSE", 3, [self.OK, self.ERROR])
        if self.passive:                           # 0x636a
            self.command(b"AT+CIPRECVMODE=0", 3)
        res.body = bytes(body)
        return res


class PipeTests(unittest.TestCase):
    window = 1 << 30            # pacing off (no stats file: the line rate would slow the 64 KB test)

    def setUp(self):
        lst = socket.socket()
        lst.bind(("127.0.0.1", 0))
        lst.listen(1)
        cli = socket.create_connection(lst.getsockname())
        self.master, _ = lst.accept()          # the Next's side of the pipe
        lst.close()
        self.proxy = PipeEsp(cli, None, window=self.window)
        self.proxy.taken = lambda: 0
        self.statedir = tempfile.TemporaryDirectory()
        self.proxy.state_file = os.path.join(self.statedir.name, "server")
        self.errors, self.pending, self.servers, self.threads = [], bytearray(), [], []
        self.thread = threading.Thread(target=self.run_proxy, daemon=True)
        self.thread.start()
        self.command(b"ATE0")
        self.read_until(b"OK\r\n")

    def run_proxy(self):
        try:
            self.proxy.service()
        except OSError as exc:
            self.errors.append(exc)

    def tearDown(self):
        self.proxy.running = False
        self.proxy.close_tcp(quiet=True)
        if self.master is not None:
            self.master.close()
        self.thread.join(1)
        self.proxy.conn.close()
        for s in self.servers:
            s.close()
        for t in self.threads:
            t.join(1)
        self.proxy.stop_server()
        self.statedir.cleanup()

    def send(self, data):
        self.master.sendall(data)

    def command(self, command):
        self.send(command + b"\r\n")

    def read_until(self, marker, timeout=5):
        deadline = time.monotonic() + timeout
        while marker not in self.pending:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.master], [], [], remaining)[0]:
                self.fail(f"Timeout waiting for {marker!r}: {bytes(self.pending[:200])!r}; {self.errors}")
            self.pending.extend(self.master.recv(65536))
        end = self.pending.index(marker) + len(marker)
        result = bytes(self.pending[:end])
        del self.pending[:end]
        return result

    def read_exact(self, size):
        deadline = time.monotonic() + 5
        while len(self.pending) < size:
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.master], [], [], remaining)[0]:
                self.fail("Timeout reading binary payload")
            self.pending.extend(self.master.recv(65536))
        result = bytes(self.pending[:size])
        del self.pending[:size]
        return result

    def server(self, handler, mss=None):
        server = socket.socket()
        if mss:     # segments as on a network (loopback's 64 KB MSS keeps a small receive window shut)
            server.setsockopt(socket.IPPROTO_TCP, socket.TCP_MAXSEG, mss)
        server.bind(("127.0.0.1", 0))
        server.listen(1)
        server.settimeout(5)
        self.servers.append(server)

        def run():
            try:
                with server.accept()[0] as connection:
                    connection.settimeout(5)
                    handler(connection)
            except Exception as exc:
                self.errors.append(exc)
        t = threading.Thread(target=run, daemon=True)
        self.threads.append(t)
        t.start()
        return server.getsockname()[1]

    def connect(self, port):
        self.command(f'AT+CIPSTART="TCP","127.0.0.1",{port}'.encode())
        self.assertEqual(self.read_until(b"OK\r\n"), b"CONNECT\r\nOK\r\n")

    def test_queries_and_reset(self):
        for command, expected in [(b"AT+CWMODE?", b"+CWMODE:1"),
                                  (b"AT+CWJAP?", b'"k325t-module"'),
                                  (b"AT+CIPMUX?", b"+CIPMUX:0"),
                                  (b"AT+CWLAP", b'+CWLAP:(0,"k325t-module",-30'),
                                  (b"AT+CIPSTATUS", b"STATUS:2"),
                                  (b"AT+CIPSTA?", b'+CIPSTA:ip:"'),
                                  (b"AT+CIPDNS?", b"+CIPDNS:"),
                                  (b"AT+GMR", b"m65esp")]:
            self.command(command)
            self.assertIn(expected, self.read_until(b"OK\r\n"))
        for refused in (b"AT+UART_CUR=2000000,7,1,0,0", b"AT+UART_DEF=115200,8,2,0,0",
                        b"AT+UART_CUR=200,8,1,0,0", b"AT+UART_CUR=9000000,8,1,0,0", b"AT+UART_CUR=x",
                        b'AT+CIPSTART="SSL","127.0.0.1",443', b"AT+CIPSERVER=1,80", b"AT+CIPMODE=1",
                        b"AT+CIPCLOSE=0", b"AT+CIPSEND=0,5"):
            self.command(refused)
            self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")
        self.command(b'AT+CWJAP="any","secret"')
        self.assertIn(b"WIFI GOT IP", self.read_until(b"OK\r\n"))
        self.command(b"AT+RST")
        self.assertIn(b"ready\r\nWIFI CONNECTED", self.read_until(b"WIFI GOT IP\r\n"))

    def test_uart_rate_commands(self):
        for command, expected in [(b"AT+UART_CUR?", b"+UART_CUR:115200,8,1,0,0\r\nOK\r\n"),
                                  (b"AT+UART_CUR=2000000,8,1,0,0", b"OK\r\n"),
                                  (b"AT+UART_CUR?", b"+UART_CUR:2000000,8,1,0,0\r\nOK\r\n"),
                                  (b"AT+UART_DEF?", b"+UART_DEF:115200,8,1,0,0\r\nOK\r\n"),
                                  (b"AT+UART_DEF=460800,8,1,0,3", b"OK\r\n"),
                                  (b"AT+UART?", b"+UART:460800,8,1,0,0\r\nOK\r\n"),
                                  (b"AT+UART=230400,8,1,0,0", b"OK\r\n"),
                                  (b"AT+UART_CUR=1152000,8,1,0,0", b"OK\r\n"),
                                  (b"AT+UART_DEF?", b"+UART_DEF:230400,8,1,0,0\r\nOK\r\n")]:
            self.command(command)
            self.assertEqual(self.read_until(b"OK\r\n"), expected, command)
        self.command(b"AT+RST")                       # back to the permanent rate
        self.read_until(b"WIFI GOT IP\r\n")
        self.command(b"ATE0")                         # a reset turns the echo on again
        self.read_until(b"OK\r\n")
        self.command(b"AT+UART_CUR?")
        self.assertEqual(self.read_until(b"OK\r\n"), b"+UART_CUR:230400,8,1,0,0\r\nOK\r\n")
        self.assertLess(m65esp.PIPE_WINDOW, 65536 - 4096)   # m65io's input queue keeps room

    def test_espbaud_sequence(self):
        """.espbaud 1152000 (src/c/DotCommands/espbaud main.c, esp.c): AT, AT+UART_CUR=..., then at the new
        rate AT and the query, whose number it parses with sscanf("+UART_CUR:%lu")"""
        self.send(b"\r\nAT\r\n")
        self.assertEqual(self.read_until(b"OK\r\n"), b"OK\r\n")
        self.send(b"\r\nAT+UART_CUR=1152000,8,1,0,0\r\n")
        self.assertEqual(self.read_until(b"OK\r\n"), b"OK\r\n")
        self.send(b"\r\nAT\r\n")
        self.assertEqual(self.read_until(b"OK\r\n"), b"OK\r\n")
        self.send(b"AT+UART_CUR?\r\n")
        reply = self.read_until(b"OK\r\n").decode()
        line = [x for x in reply.split("\r\n") if x.startswith("+UART_CUR:")][0]
        self.assertEqual(int(line[len("+UART_CUR:"):].split(",")[0]), 1152000)

    def test_http_binary_download_and_crlf(self):
        body = bytes(range(256)) * 256
        response = b"HTTP/1.1 200 OK\r\nContent-Length: 65536\r\nConnection: close\r\n\r\n" + body
        request = b"GET /binary HTTP/1.1\r\nHost: localhost\r\nConnection: close\r\n\r\n"
        requests = []

        def handler(connection):
            received = bytearray()
            while len(received) < len(request):
                received.extend(connection.recv(len(request) - len(received)))
            requests.append(bytes(received))
            connection.sendall(response)
        self.connect(self.server(handler))
        # CR and LF of the CIPSEND line in separate writes
        self.send(f"AT+CIPSEND={len(request)}\r".encode())
        time.sleep(0.01)
        self.send(b"\n")
        self.assertEqual(self.read_until(b"> "), b"OK\r\n> ")
        self.send(request)
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")
        received = bytearray()
        while len(received) < len(response):
            header = self.read_until(b":")
            self.assertTrue(header.startswith(b"+IPD,"), header)
            received.extend(self.read_exact(int(header[5:-1])))
        self.assertEqual(received, response)
        self.assertEqual(self.read_until(b"CLOSED\r\n"), b"CLOSED\r\n")
        self.assertEqual(requests, [request])
        self.assertFalse(self.errors)

    def test_binary_upload_and_idle_connection(self):
        payload = b"\n\r\x00\xff" + bytes(range(256)) * 4
        uploads = []

        def handler(connection):
            received = bytearray()
            while len(received) < len(payload):
                received.extend(connection.recv(len(payload) - len(received)))
            uploads.append(bytes(received))
            connection.sendall(b"accepted")
        self.connect(self.server(handler))
        time.sleep(1.1)          # receive time-outs must not close the connection
        self.command(b"AT+CIPSEND=-1")
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")
        self.command(f"AT+CIPSEND={len(payload)}".encode())
        self.read_until(b"> ")
        self.send(payload)
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")
        self.assertEqual(self.read_until(b"CLOSED\r\n"), b"+IPD,8:acceptedCLOSED\r\n")
        self.assertEqual(uploads, [payload])
        self.assertFalse(self.errors)

    def test_zero_length_send_runaway_is_absorbed(self):
        headers = b"POST /v2/x HTTP/1.1\r\nHost: h\r\nContent-Length: 0\r\n\r\n"
        got = []

        def handler(connection):
            received = bytearray()
            while len(received) < len(headers):
                received.extend(connection.recv(4096))
            connection.sendall(b"reply with > inside")
            time.sleep(1.5)
            connection.settimeout(0.5)
            try:
                extra = connection.recv(4096)
            except socket.timeout:
                extra = b""
            got.append((bytes(received), extra))
        self.connect(self.server(handler))
        self.command(f"AT+CIPSEND={len(headers)}".encode())
        self.read_until(b"> ")
        self.send(headers)
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")
        self.command(b"AT+CIPSEND=00000")
        self.assertEqual(self.read_until(b"> "), b"OK\r\n> ")
        junk = (b"AT+UART_CUR=%lu,8,1,0,0\r\n" + bytes(range(256))) * 300
        self.send((junk * 2)[:65536])
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")    # no +IPD before it
        self.assertEqual(self.read_until(b"inside"), b"+IPD,19:reply with > inside")
        self.command(b"AT")
        self.assertEqual(self.read_until(b"OK\r\n"), b"OK\r\n")
        for t in self.threads:
            t.join(5)
        self.assertEqual(got, [(headers, b"")])     # the junk never reached the server
        self.assertFalse(self.errors)

    def test_empty_content_length_is_sent_as_zero(self):
        bad = (b"POST /v2/?s=x HTTP/1.1\r\nConnection: keep-alive\r\n"
               b"Content-Type: application/x-www-form-urlencoded\r\nContent-Length: \r\n"
               b"Host: h\r\n\r\n")
        good = bad.replace(b"Content-Length: \r\n", b"Content-Length: 0\r\n")
        got = []

        def handler(connection):
            received = bytearray()
            while not received.endswith(b"\r\n\r\n"):
                received.extend(connection.recv(4096))
            got.append(bytes(received))
            connection.sendall(b"ok")
        self.connect(self.server(handler))
        self.command(f"AT+CIPSEND={len(bad)}".encode())
        self.read_until(b"> ")
        self.send(bad)
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")
        self.command(b"AT+CIPSEND=0")
        self.read_until(b"> ")
        self.send(bytes(65536))
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")
        self.assertEqual(self.read_until(b"ok"), b"+IPD,2:ok")
        for t in self.threads:
            t.join(5)
        self.assertEqual(got, [good])
        self.assertFalse(self.errors)

    def test_replaced_socket_does_not_close_new_connection(self):
        def idle(connection):
            while connection.recv(1024):
                pass
        self.connect(self.server(idle))
        self.connect(self.server(idle))
        time.sleep(0.1)
        self.command(b"AT+CIPSTATUS")
        result = self.read_until(b"OK\r\n")
        self.assertIn(b"STATUS:3", result)
        self.assertNotIn(b"CLOSED", result)

    # ---- multi-connection mode, UDP, ping, trace ----

    def read_event(self, timeout=5):
        """('ipd', link, data) or ('line', text) from the modem's output"""
        deadline = time.monotonic() + timeout
        while True:
            while self.pending[:2] == b"\r\n":
                del self.pending[:2]
            if self.pending.startswith(b"+IPD,") and b":" in self.pending:
                head = self.read_until(b":")
                fields = head[5:-1].split(b",")
                data = self.read_exact(int(fields[-1]))
                return ("ipd", int(fields[0]) if len(fields) == 2 else None, data)
            if b"\r\n" in self.pending and not b"+IPD,".startswith(bytes(self.pending[:5])):
                return ("line", self.read_until(b"\r\n")[:-2].decode())
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.master], [], [], remaining)[0]:
                self.fail(f"Timeout waiting for an event: {bytes(self.pending[:200])!r}")
            self.pending.extend(self.master.recv(65536))

    def test_mux_netsock_two_links(self):
        """Nexus netsock.bin: ATE0, AT+CIPCLOSE, AT+CIPMUX=1, links 0 and 1 at once, binary replies"""
        bodies = {0: bytes(range(256)) * 20 + b"\r\n+IPD,9:", 1: bytes(reversed(range(256))) * 17}
        requests = {0: b"GET /nexus/cat.php?w=new HTTP/1.0\r\n\r\n", 1: b"\x00\xff\r\nsecond"}
        got_requests = {}

        def handler_for(link):
            def handler(connection):
                received = bytearray()
                while len(received) < len(requests[link]):
                    received.extend(connection.recv(4096))
                got_requests[link] = bytes(received)
                time.sleep(0.2)          # both requests are out before the answers start
                connection.sendall(bodies[link])
            return handler
        ports = {link: self.server(handler_for(link)) for link in (0, 1)}
        self.command(b"AT+CIPCLOSE")
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")
        self.command(b"AT+CIPMUX=1")
        self.assertEqual(self.read_until(b"OK\r\n"), b"OK\r\n")
        self.command(b"AT+CIPMUX?")
        self.assertEqual(self.read_until(b"OK\r\n"), b"+CIPMUX:1\r\nOK\r\n")
        for link in (0, 1):
            self.command(f'AT+CIPSTART={link},"TCP","127.0.0.1",{ports[link]}'.encode())
            self.assertEqual(self.read_until(b"OK\r\n"), f"{link},CONNECT\r\n\r\nOK\r\n".encode())
        self.command(f'AT+CIPSTART=0,"TCP","127.0.0.1",{ports[0]}'.encode())
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ALREADY CONNECTED\r\n\r\nERROR\r\n")
        self.command(b"AT+CIPSEND=3,4")
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"link is not valid\r\n\r\nERROR\r\n")
        self.command(b"AT+CIPSTATUS")
        status = self.read_until(b"OK\r\n")
        self.assertIn(b'+CIPSTATUS:0,"TCP","127.0.0.1"', status)
        self.assertIn(b'+CIPSTATUS:1,"TCP","127.0.0.1"', status)
        self.command(b"AT+CIPMUX=0")             # not while links are open
        self.assertIn(b"ERROR\r\n", self.read_until(b"ERROR\r\n"))
        for link in (0, 1):
            self.command(f"AT+CIPSEND={link},{len(requests[link])}".encode())
            self.assertEqual(self.read_until(b"> "), b"OK\r\n> ")
            self.send(requests[link])
            self.assertEqual(self.read_until(b"SEND OK\r\n"),
                             f"\r\nRecv {len(requests[link])} bytes\r\n\r\nSEND OK\r\n".encode())
        data, closed = {0: bytearray(), 1: bytearray()}, set()
        while closed != {0, 1}:
            event = self.read_event()
            if event[0] == "ipd":
                self.assertIn(event[1], (0, 1))
                data[event[1]].extend(event[2])
            else:
                link, _, what = event[1].partition(",")
                self.assertEqual(what, "CLOSED", event)
                closed.add(int(link))
        self.assertEqual({k: bytes(v) for k, v in data.items()}, bodies)
        self.assertEqual(got_requests, requests)
        self.command(b"AT+CIPCLOSE=1")           # already closed by the server
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")
        self.command(b"AT+CIPMUX=0")
        self.assertEqual(self.read_until(b"OK\r\n"), b"OK\r\n")
        self.assertFalse(self.errors)

    def test_mux_close_by_client_and_reset(self):
        def idle(connection):
            while connection.recv(1024):
                pass
        port = self.server(idle)
        self.command(b"AT+CIPMUX=1")
        self.read_until(b"OK\r\n")
        self.command(f'AT+CIPSTART=4,"TCP","127.0.0.1",{port},7200'.encode())
        self.assertEqual(self.read_until(b"OK\r\n"), b"4,CONNECT\r\n\r\nOK\r\n")
        self.command(b"AT+CIPCLOSE=4")
        self.assertEqual(self.read_until(b"OK\r\n"), b"4,CLOSED\r\n\r\nOK\r\n")
        self.command(b'AT+CIPSTART=5,"TCP","127.0.0.1",1')       # link ids 0-4
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")
        self.command(b"AT+CIPCLOSE=5")                            # 5 = all
        self.assertEqual(self.read_until(b"OK\r\n"), b"\r\nOK\r\n")
        self.command(b"AT+RST")                                   # a reset returns to single mode
        self.read_until(b"WIFI GOT IP\r\n")
        self.command(b"ATE0")
        self.read_until(b"OK\r\n")
        self.command(b"AT+CIPMUX?")
        self.assertEqual(self.read_until(b"OK\r\n"), b"+CIPMUX:0\r\nOK\r\n")

    def test_mux_connect_failures(self):
        free = socket.socket()
        free.bind(("127.0.0.1", 0))
        port = free.getsockname()[1]
        free.close()                                              # nothing listens there
        self.command(b"AT+CIPMUX=1")
        self.read_until(b"OK\r\n")
        self.command(f'AT+CIPSTART=2,"TCP","127.0.0.1",{port}'.encode())
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"2,CLOSED\r\n\r\nERROR\r\n")
        self.command(b'AT+CIPSTART=2,"TCP","no-such-host.invalid",80')
        self.assertEqual(self.read_until(b"ERROR\r\n", timeout=15), b"DNS Fail\r\n\r\nERROR\r\n")
        self.command(b'AT+CIPSTART=2,"SSL","127.0.0.1",443')
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")

    def test_netsock_blank_flush_then_at(self):
        """netsock.bin's recovery: 2,064 spaces (ends a stuck CIPSEND), then AT, must answer OK"""
        self.send(b" " * 0x810)
        time.sleep(0.1)
        self.send(b"AT\r\n")
        self.assertEqual(self.read_until(b"\r\n"), b"OK\r\n")

    def test_garbage_before_at(self):
        """File Share on a fixed-rate bitstream: the Next's bytes at another rate arrive before its command"""
        self.send(b"\x06\x06f\xff\xfe\x1c\x1c\x00\xe1\x00\x06\x1c\xb0\xbaAT+CIPMUX?\r\n")
        self.assertEqual(self.read_until(b"OK\r\n"), b"+CIPMUX:0\r\nOK\r\n")
        self.send(b"\xfeAT\r\n")
        self.assertEqual(self.read_until(b"\r\n"), b"OK\r\n")
        self.send(b"\x06\x06garbage only\r\n")
        self.assertEqual(self.read_until(b"\r\n"), b"ERROR\r\n")

    def udp_server(self, reply):
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        server.bind(("127.0.0.1", 0))
        server.settimeout(5)
        self.servers.append(server)
        got = []

        def run():
            try:
                data, peer = server.recvfrom(2048)
                got.append(data)
                server.sendto(reply, peer)
            except Exception as exc:
                self.errors.append(exc)
        t = threading.Thread(target=run, daemon=True)
        self.threads.append(t)
        t.start()
        return server.getsockname()[1], got

    NTP_REQUEST = b"\x1b" + bytes(47)
    NTP_REPLY = b"\x1c\x02\x03\xe8" + bytes(36) + b"\xec\xc5\x21\x00\x00\x00\x00\x00"

    def test_udp_single_ntp(self):
        """Nexus clock.nxp: AT+CIPMUX=0, AT+CIPSTART="UDP","pool.ntp.org",123, AT+CIPSEND=48"""
        port, got = self.udp_server(self.NTP_REPLY)
        self.command(b"AT+CIPMUX=0")
        self.read_until(b"OK\r\n")
        self.command(f'AT+CIPSTART="UDP","127.0.0.1",{port}'.encode())
        self.assertEqual(self.read_until(b"OK\r\n"), b"CONNECT\r\nOK\r\n")
        self.command(b"AT+CIPSEND=48")
        self.read_until(b"> ")
        self.send(self.NTP_REQUEST)
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")
        self.assertEqual(self.read_event(), ("ipd", None, self.NTP_REPLY))
        self.command(b"AT+CIPSTATUS")
        self.assertIn(b'+CIPSTATUS:0,"UDP"', self.read_until(b"OK\r\n"))
        self.command(b"AT+CIPCLOSE")
        self.assertEqual(self.read_until(b"OK\r\n"), b"CLOSED\r\nOK\r\n")
        self.assertEqual(got, [self.NTP_REQUEST])
        self.assertFalse(self.errors)

    def test_udp_mux(self):
        port, got = self.udp_server(self.NTP_REPLY)
        self.command(b"AT+CIPMUX=1")
        self.read_until(b"OK\r\n")
        self.command(f'AT+CIPSTART=3,"UDP","127.0.0.1",{port},0,0'.encode())
        self.assertEqual(self.read_until(b"OK\r\n"), b"3,CONNECT\r\n\r\nOK\r\n")
        self.command(b"AT+CIPSEND=3,48")
        self.read_until(b"> ")
        self.send(self.NTP_REQUEST)
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"\r\nRecv 48 bytes\r\n\r\nSEND OK\r\n")
        self.assertEqual(self.read_event(), ("ipd", 3, self.NTP_REPLY))
        self.command(b"AT+CIPCLOSE=3")
        self.assertEqual(self.read_until(b"OK\r\n"), b"3,CLOSED\r\n\r\nOK\r\n")
        self.assertEqual(got, [self.NTP_REQUEST])

    def test_ping(self):
        listener = socket.socket()
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        self.servers.append(listener)
        saved = m65esp.PING_PORT
        m65esp.PING_PORT = listener.getsockname()[1]
        try:
            self.command(b'AT+PING="127.0.0.1"')
            reply = self.read_until(b"\r\n\r\nOK\r\n")
            self.assertRegex(reply, rb"^\+\d+\r\n\r\nOK\r\n$")
            self.proxy.ping_connect = lambda addr: False                  # no answer in time
            self.command(b'AT+PING="127.0.0.1"')
            self.assertEqual(self.read_until(b"ERROR\r\n"), b"+timeout\r\n\r\nERROR\r\n")
            self.command(b'AT+PING="no-such-host.invalid"')
            self.assertEqual(self.read_until(b"ERROR\r\n", timeout=15), b"ERROR\r\n")
        finally:
            m65esp.PING_PORT = saved

    def test_trace_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "trace")
            self.proxy.trace = m65esp.Trace(path)

            def handler(connection):
                connection.recv(4096)
                connection.sendall(bytes(range(100)))
            self.command(b'AT+CWJAP="net","secret-word"')
            self.read_until(b"OK\r\n")
            self.connect(self.server(handler))
            self.command(b"AT+CIPSEND=4")
            self.read_until(b"> ")
            self.send(b"\x01\x02\x03\x04")
            self.read_until(b"SEND OK\r\n")
            self.read_event()
            self.read_until(b"CLOSED\r\n")
            time.sleep(0.1)
            self.proxy.trace.fh.close()
            with open(path) as fh:
                text = fh.read()
        self.assertNotIn("secret-word", text)
        self.assertIn("N> AT+CWJAP=<redacted>", text)
        self.assertIn("N> AT+CIPSEND=4", text)
        self.assertIn("N> payload 4 bytes: 01020304", text)
        self.assertIn("M< +IPD,100: 100 bytes: " + bytes(range(64)).hex() + "\n", text)
        self.assertIn("M< SEND OK\\r\\n", text)

    def test_trace_paths_ram_only(self):
        with tempfile.TemporaryDirectory() as tmp:
            flag = os.path.join(tmp, "flag")
            self.assertIsNone(m65esp.trace_path({}, flag))
            open(flag, "w").close()
            self.assertEqual(m65esp.trace_path({}, flag), m65esp.TRACE_FILE)
            self.assertEqual(m65esp.trace_path({"M65_ZXN_ESP_TRACE": "1"}, flag + "x"), m65esp.TRACE_FILE)
            self.assertEqual(m65esp.trace_path({"M65_ZXN_ESP_TRACE": "/dev/shm/a.trace"}, flag), "/dev/shm/a.trace")
            self.assertIsNone(m65esp.trace_path({"M65_ZXN_ESP_TRACE": "/root/a.trace"}, flag + "x"))
            self.assertIsNone(m65esp.trace_path({"M65_ZXN_ESP_TRACE": "/dev/shm/../root/a"}, flag + "x"))

    # ---- server mode ----

    def server_on(self, port=None):
        self.proxy.lan_address = lambda: "127.0.0.1"
        if port is None:
            s = socket.socket()
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
            s.close()
        self.command(b"AT+CIPMUX=1")
        self.read_until(b"OK\r\n")
        self.command(f"AT+CIPSERVER=1,{port}".encode())
        self.assertEqual(self.read_until(b"\r\n"), b"OK\r\n")
        return port

    def refused(self, port):
        try:
            socket.create_connection(("127.0.0.1", port), timeout=2).close()
            return False
        except ConnectionRefusedError:
            return True

    def test_server_accept_data_close(self):
        def idle(connection):
            while connection.recv(1024):
                pass
        out_port = self.server(idle)
        port = self.server_on()
        self.command(f'AT+CIPSTART=0,"TCP","127.0.0.1",{out_port}'.encode())   # link 0 is taken first
        self.assertEqual(self.read_until(b"OK\r\n"), b"0,CONNECT\r\n\r\nOK\r\n")
        self.command(b"AT+CIPSTO=3600")
        self.read_until(b"OK\r\n")
        c1 = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.assertEqual(self.read_event(), ("line", "1,CONNECT"))
        c2 = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.assertEqual(self.read_event(), ("line", "2,CONNECT"))
        up1, up2 = bytes(range(256)) * 9 + b"\r\n", b"\x00second\xff" * 300
        c1.sendall(up1)
        c2.sendall(up2)
        got = {1: bytearray(), 2: bytearray()}
        while len(got[1]) < len(up1) or len(got[2]) < len(up2):
            e = self.read_event()
            self.assertEqual(e[0], "ipd", e)
            got[e[1]].extend(e[2])
        self.assertEqual((bytes(got[1]), bytes(got[2])), (up1, up2))
        for c, link, body in ((c1, 1, b"HTTP/1.1 200 OK\r\n\r\n" + bytes(range(200)) * 10),
                              (c2, 2, b"\xff\x00" * 1000)):
            self.command(f"AT+CIPSEND={link},{len(body)}".encode())
            self.read_until(b"> ")
            self.send(body)
            self.read_until(b"SEND OK\r\n")
            rx = bytearray()
            while len(rx) < len(body):
                rx.extend(c.recv(65536))
            self.assertEqual(bytes(rx), body)
        with open(self.proxy.state_file) as fh:            # pid addr port accepted open
            self.assertEqual(fh.read().split()[1:], ["127.0.0.1", str(port), "2", "2"])
        self.command(b"AT+CIPCLOSE=1")                     # closed by the Next
        self.assertEqual(self.read_until(b"OK\r\n"), b"1,CLOSED\r\n\r\nOK\r\n")
        self.assertEqual(c1.recv(10), b"")
        c2.close()                                         # closed by the client
        self.assertEqual(self.read_event(), ("line", "2,CLOSED"))
        self.command(b"AT+CIPSERVER?")
        self.assertEqual(self.read_until(b"OK\r\n"), f"+CIPSERVER:1,{port}\r\nOK\r\n".encode())
        self.command(b"AT+CIPMUX=0")                       # not while the server is on
        self.assertIn(b"ERROR", self.read_until(b"ERROR\r\n"))
        self.command(b"AT+CIPSERVER=0")
        self.assertEqual(self.read_until(b"OK\r\n"), b"OK\r\n")
        self.assertTrue(self.refused(port))
        self.assertFalse(os.path.exists(self.proxy.state_file))
        c1.close()
        self.assertFalse(self.errors)

    def test_server_reset_and_end_close_listener(self):
        port = self.server_on()
        self.assertFalse(self.refused(port))
        self.assertEqual(self.read_event(), ("line", "0,CONNECT"))
        self.command(b"AT+RST")
        self.read_until(b"WIFI GOT IP\r\n")
        self.assertTrue(self.refused(port))
        self.command(b"ATE0")
        self.read_until(b"OK\r\n")
        port = self.server_on()
        self.proxy.stop_server()                           # what the modem's end does (main)
        self.assertTrue(self.refused(port))

    def test_server_needs_mux_and_free_port(self):
        self.proxy.lan_address = lambda: "127.0.0.1"
        self.command(b"AT+CIPSERVER=1,8080")               # CIPMUX=0
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")
        taken = socket.socket()
        taken.bind(("127.0.0.1", 0))
        taken.listen(1)
        self.servers.append(taken)
        self.command(b"AT+CIPMUX=1")
        self.read_until(b"OK\r\n")
        self.command(f"AT+CIPSERVER=1,{taken.getsockname()[1]}".encode())
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")
        self.command(b"AT+CIPSERVER=0")                    # nothing to stop
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")

    def test_server_switched_off(self):
        self.proxy.server_enabled = False
        self.proxy.lan_address = lambda: "127.0.0.1"
        self.command(b"AT+CIPMUX=1")
        self.read_until(b"OK\r\n")
        self.command(b"AT+CIPSERVER=1,8080")
        self.assertEqual(self.read_until(b"ERROR\r\n"), b"ERROR\r\n")
        self.command(b"AT+CIFSR")
        self.assertIn(b'STAIP,"192.0.2.2"', self.read_until(b"OK\r\n"))

    def test_server_cifsr_shows_lan_address(self):
        self.proxy.lan_address = lambda: "192.168.77.5"
        self.command(b"AT+CIFSR")
        self.assertIn(b'+CIFSR:STAIP,"192.168.77.5"', self.read_until(b"OK\r\n"))

    def test_server_idle_timeout(self):
        port = self.server_on()
        self.command(b"AT+CIPSTO=1")
        self.read_until(b"OK\r\n")
        c = socket.create_connection(("127.0.0.1", port), timeout=5)
        self.assertEqual(self.read_event(), ("line", "0,CONNECT"))
        self.assertEqual(self.read_event(timeout=4), ("line", "0,CLOSED"))
        self.assertEqual(c.recv(10), b"")
        c.close()

    def test_server_refuses_public_peers(self):
        for addr, ok in (("192.168.77.20", True), ("10.1.2.3", True), ("172.16.0.1", True), ("172.31.255.1", True),
                         ("169.254.3.4", True), ("127.0.0.1", True), ("fe80::1%eth0", True), ("::ffff:192.168.77.2", True),
                         ("8.8.8.8", False), ("172.32.0.1", False), ("100.64.0.1", False), ("192.0.2.9", False),
                         ("2001:db8::1", False), ("::ffff:8.8.8.8", False), ("junk", False)):
            self.assertEqual(m65esp.allowed_peer(addr), ok, addr)
        port = self.server_on()                            # the accept path asks allowed_peer
        saved = m65esp.allowed_peer
        m65esp.allowed_peer = lambda addr: False
        try:
            c = socket.create_connection(("127.0.0.1", port), timeout=5)
            c.settimeout(2)
            self.assertEqual(c.recv(10), b"")              # closed at once
            c.close()
        finally:
            m65esp.allowed_peer = saved
        self.command(b"AT")
        self.assertEqual(self.read_until(b"OK\r\n"), b"OK\r\n")   # and no CONNECT before it

    def test_lan_route(self):
        with tempfile.NamedTemporaryFile("w", delete=False) as f:
            f.write("Iface\\tDestination\\tGateway\\tFlags\\tRefCnt\\tUse\\tMetric\\tMask\\tMTU\\tWindow\\tIRTT\n"
                    "eth0\t00000000\t014DA8C0\t0003\t0\t0\t100\t00000000\t0\t0\t0\n"
                    "eth0\t004DA8C0\t00000000\t0001\t0\t0\t100\t00FFFFFF\t0\t0\t0\n")
        try:
            self.assertEqual(m65esp.lan_route("192.168.77.5", f.name), ("192.168.77.1", "255.255.255.0"))
        finally:
            os.unlink(f.name)

    def test_pipe_close_ends_service(self):
        self.master.close()
        self.master = None
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())
        self.assertTrue(self.errors)

    # ---- passive receive mode (AT+CIPRECVMODE=1), AT+CIPRECVDATA / CIPRECVLEN / CIPDINFO ----

    def passive_event(self, timeout=5):
        """('notice', link, len) / ('data', bytes) / ('line', text) in passive mode; blank lines skipped"""
        deadline = time.monotonic() + timeout
        while True:
            if self.pending.startswith(b"+CIPRECVDATA") and b":" in self.pending:
                head = self.read_until(b":")
                m = re.match(rb"\+CIPRECVDATA,(\d+):\Z", head)
                self.assertTrue(m, head)
                return ("data", self.read_exact(int(m.group(1))))
            if b"\r\n" in self.pending and not b"+CIPRECVDATA".startswith(bytes(self.pending[:12])):
                line = self.read_until(b"\r\n")[:-2]
                if not line:
                    continue
                m = re.match(rb"\+IPD,(?:(\d),)?(\d+)\Z", line)
                if m:
                    return ("notice", None if m.group(1) is None else int(m.group(1)), int(m.group(2)))
                return ("line", line.decode())
            remaining = deadline - time.monotonic()
            if remaining <= 0 or not select.select([self.master], [], [], remaining)[0]:
                self.fail(f"Timeout waiting for a passive event: {bytes(self.pending[:200])!r}")
            self.pending.extend(self.master.recv(65536))

    def quiet_for(self, seconds):
        """everything the modem writes within seconds"""
        end = time.monotonic() + seconds
        while True:
            remaining = end - time.monotonic()
            if remaining <= 0:
                return bytes(self.pending)
            if select.select([self.master], [], [], remaining)[0]:
                d = self.master.recv(65536)
                if not d:
                    return bytes(self.pending)
                self.pending.extend(d)

    def passive_on(self):
        self.command(b"AT+CIPRECVMODE=1")
        self.assertEqual(self.read_until(b"\r\n"), b"OK\r\n")

    def read_link(self, link, size=2048, notices=None, timeout=5):
        """AT+CIPRECVDATA until the link's CLOSED: (data, reads, ERRORs)"""
        got, reads = bytearray(), []
        prefix = b"AT+CIPRECVDATA=" + (b"" if link is None else b"%d," % link)
        closed = "CLOSED" if link is None else f"{link},CLOSED"
        while True:
            self.command(prefix + str(size).encode())
            event = self.passive_event(timeout)
            while event[0] == "notice":
                if notices is not None:
                    notices.append(event)
                event = self.passive_event(timeout)
            if event == ("line", "ERROR"):           # nothing buffered now: wait for a notice or CLOSED
                event = self.passive_event(timeout)
                if event == ("line", closed):
                    return bytes(got), reads
                self.assertEqual(event[0], "notice", event)
                if notices is not None:
                    notices.append(event)
                continue
            self.assertEqual(event[0], "data", event)
            self.assertLessEqual(len(event[1]), size)
            got.extend(event[1])
            reads.append(len(event[1]))
            self.assertEqual(self.passive_event(timeout), ("line", "OK"))
            end = time.monotonic() + 0.05            # a notice (data left) or CLOSED follows at once
            while b"\r\n" not in self.pending and time.monotonic() < end:
                if select.select([self.master], [], [], end - time.monotonic())[0]:
                    self.pending.extend(self.master.recv(65536))
            if self.pending.startswith(closed.encode() + b"\r\n"):
                self.read_until(b"\r\n")
                return bytes(got), reads

    def test_passive_mode_switch_and_reset(self):
        for command, expected in [(b"AT+CIPRECVMODE?", b"+CIPRECVMODE:0\r\nOK\r\n"),
                                  (b"AT+CIPRECVDATA=10", b"ERROR\r\n"),        # active mode
                                  (b"AT+CIPRECVMODE=1", b"OK\r\n"),
                                  (b"AT+CIPRECVMODE?", b"+CIPRECVMODE:1\r\nOK\r\n"),
                                  (b"AT+CIPRECVDATA=10", b"ERROR\r\n"),        # no link, nothing buffered
                                  (b"AT+CIPRECVDATA=0", b"ERROR\r\n"),
                                  (b"AT+CIPRECVDATA=1,10", b"ERROR\r\n"),      # the multi form in single mode
                                  (b"AT+CIPRECVMODE=2", b"ERROR\r\n")]:
            self.command(command)
            self.assertEqual(self.read_until(b"\r\n" if expected.count(b"\r\n") == 1 else b"OK\r\n"),
                             expected, command)
        self.command(b"AT+RST")
        self.read_until(b"WIFI GOT IP\r\n")
        self.command(b"ATE0")
        self.read_until(b"OK\r\n")
        self.command(b"AT+CIPRECVMODE?")
        self.assertEqual(self.read_until(b"OK\r\n"), b"+CIPRECVMODE:0\r\nOK\r\n")

    def test_passive_single_notice_read_close(self):
        """one notice until a read, reads binary-exact in the AT 1.7 form, CLOSED only after the last byte"""
        body = os.urandom(10000) + b"\r\nOK\r\n+IPD,5:" + bytes(range(256))
        sent = threading.Event()

        def handler(connection):
            connection.recv(100)
            connection.sendall(body[:1000])
            time.sleep(0.3)
            connection.sendall(body[1000:])
            sent.set()
        self.passive_on()
        self.connect(self.server(handler))
        self.command(b"AT+CIPSEND=3")
        self.read_until(b"> ")
        self.send(b"GET")
        self.assertEqual(self.read_until(b"SEND OK\r\n"), b"SEND OK\r\n")
        self.assertTrue(sent.wait(5))
        early = self.quiet_for(0.8)
        self.assertRegex(early, rb"\A\+IPD,\d+\r\n\Z")       # one notice, no CLOSED, no data
        first = int(early[5:-2])
        self.assertTrue(1 <= first <= m65esp.RECV_BUFFER, first)
        del self.pending[:]
        self.command(b"AT+CIPRECVLEN?")
        self.assertEqual(self.read_until(b"OK\r\n"), b"+CIPRECVLEN:%d\r\nOK\r\n" % m65esp.RECV_BUFFER)
        notices = []
        got, reads = self.read_link(None, 2048, notices)
        self.assertEqual(got, body)
        self.assertEqual(max(reads), 2048)
        self.assertTrue(notices)                     # data left after a read: a new notice
        self.command(b"AT+CIPRECVDATA=10")           # closed and read: nothing left
        self.assertEqual(self.read_until(b"\r\n"), b"ERROR\r\n")
        self.assertFalse(self.proxy.rbufs)
        self.assertFalse(self.errors)

    def test_passive_back_pressure(self):
        """a full buffer is not refilled: the server's 1 MB send stalls until the program reads; nothing lost"""
        body = os.urandom(1 << 20)
        done = threading.Event()

        def handler(connection):
            connection.setsockopt(socket.SOL_SOCKET, socket.SO_SNDBUF, 65536)
            connection.settimeout(30)
            connection.sendall(body)
            done.set()
        self.passive_on()
        self.connect(self.server(handler, mss=1460))
        self.assertEqual(self.passive_event()[0], "notice")
        time.sleep(1.5)
        self.assertFalse(done.is_set(), "the server could send 1 MB while nothing was read")
        with self.proxy.txlock:
            held = [len(rb.data) for rb in self.proxy.rbufs.values()]
        self.assertEqual(held, [m65esp.RECV_BUFFER])
        del self.pending[:]
        t0 = time.monotonic()
        got, reads = self.read_link(None, 2048, timeout=10)
        self.assertLess(time.monotonic() - t0, 15)    # the window reopens as the program reads
        self.assertTrue(done.is_set())
        self.assertEqual(len(got), len(body))
        self.assertEqual(got, body)
        self.assertFalse(self.errors)

    def test_passive_mux_two_links(self):
        bodies = {0: os.urandom(9000), 1: os.urandom(7001)}
        release = threading.Event()

        def handler_for(link):
            def handler(connection):
                connection.recv(100)
                release.wait(5)          # both links are set up before the data comes
                connection.sendall(bodies[link])
            return handler
        ports = {link: self.server(handler_for(link)) for link in (0, 1)}
        self.command(b"AT+CIPMUX=1")
        self.read_until(b"OK\r\n")
        self.passive_on()
        for link in (0, 1):
            self.command(f'AT+CIPSTART={link},"TCP","127.0.0.1",{ports[link]}'.encode())
            self.assertEqual(self.read_until(b"OK\r\n"), f"{link},CONNECT\r\n\r\nOK\r\n".encode())
            self.command(f"AT+CIPSEND={link},2".encode())
            self.read_until(b"> ")
            self.send(b"go")
            self.read_until(b"SEND OK\r\n")
        release.set()
        seen = set()
        while seen != {0, 1}:
            event = self.passive_event()
            self.assertEqual(event[0], "notice", event)
            seen.add(event[1])
        self.quiet_for(0.5)
        self.assertNotIn(b"CLOSED", self.pending)
        del self.pending[:]
        self.command(b"AT+CIPRECVLEN?")
        self.assertEqual(self.read_until(b"OK\r\n"), b"+CIPRECVLEN:%d,%d,0,0,0\r\nOK\r\n"
                         % (min(9000, m65esp.RECV_BUFFER), min(7001, m65esp.RECV_BUFFER)))
        for refused in (b"AT+CIPRECVDATA=2048", b"AT+CIPRECVDATA=7,10", b"AT+CIPRECVDATA=3,10"):
            self.command(refused)
            self.assertEqual(self.read_until(b"\r\n"), b"ERROR\r\n", refused)
        got = {}
        for link in (1, 0):
            got[link], _ = self.read_link(link, 1500)
        self.assertEqual(got, bodies)
        self.assertFalse(self.errors)

    def test_passive_udp_drops_what_does_not_fit(self):
        server = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        server.bind(("127.0.0.1", 0))
        server.settimeout(5)
        self.servers.append(server)
        grams = [os.urandom(2000), os.urandom(2000), os.urandom(2000), os.urandom(500)]

        def answer():
            try:
                _, peer = server.recvfrom(100)
                for g in grams:
                    server.sendto(g, peer)
                    time.sleep(0.05)
            except OSError as exc:
                self.errors.append(exc)
        t = threading.Thread(target=answer, daemon=True)
        self.threads.append(t)
        t.start()
        self.passive_on()
        self.command(f'AT+CIPSTART="UDP","127.0.0.1",{server.getsockname()[1]}'.encode())
        self.assertEqual(self.read_until(b"OK\r\n"), b"CONNECT\r\nOK\r\n")
        self.command(b"AT+CIPSEND=1")
        self.read_until(b"> ")
        self.send(b"?")
        self.read_until(b"SEND OK\r\n")
        t.join(3)
        self.assertEqual(self.passive_event(), ("notice", None, 2000))
        self.command(b"AT+CIPRECVLEN?")      # 2000 + 2000 + 500: the third datagram did not fit (5760)
        self.assertEqual(self.read_until(b"OK\r\n"), b"+CIPRECVLEN:4500\r\nOK\r\n")
        self.command(b"AT+CIPRECVDATA=8000")
        self.assertEqual(self.passive_event(), ("data", grams[0] + grams[1] + grams[3]))
        self.assertEqual(self.passive_event(), ("line", "OK"))
        self.command(b"AT+CIPCLOSE")
        self.assertEqual(self.read_until(b"OK\r\n"), b"CLOSED\r\nOK\r\n")

    def test_passive_off_delivers_the_buffer(self):
        body = os.urandom(3000)
        later = threading.Event()

        def handler(connection):
            connection.sendall(body)
            later.wait(5)
            connection.sendall(b"after")
            connection.recv(10)
        self.passive_on()
        self.connect(self.server(handler))
        self.assertEqual(self.passive_event(timeout=5)[0], "notice")
        self.quiet_for(0.3)
        del self.pending[:]
        self.command(b"AT+CIPRECVMODE=0")
        self.assertEqual(self.read_event(), ("ipd", None, body))
        self.assertEqual(self.read_event(), ("line", "OK"))
        later.set()
        self.assertEqual(self.read_event(), ("ipd", None, b"after"))
        self.command(b"AT+CIPCLOSE")
        self.read_until(b"OK\r\n")

    def test_cipdinfo(self):
        def handler(connection):
            connection.sendall(b"hello")
            connection.recv(10)
        for command, expected in [(b"AT+CIPDINFO?", b"+CIPDINFO:0\r\nOK\r\n"), (b"AT+CIPDINFO=2", b"ERROR\r\n"),
                                  (b"AT+CIPDINFO=1", b"OK\r\n"), (b"AT+CIPDINFO?", b"+CIPDINFO:1\r\nOK\r\n")]:
            self.command(command)
            self.assertEqual(self.read_until(b"OK\r\n" if expected.endswith(b"OK\r\n") else b"\r\n"), expected)
        port = self.server(handler)
        self.connect(port)
        self.assertEqual(self.read_until(b"hello"), b"+IPD,5,127.0.0.1,%d:hello" % port)
        self.command(b"AT+CIPCLOSE")
        self.read_until(b"OK\r\n")
        self.command(b"AT+CIPMUX=1")
        self.read_until(b"OK\r\n")
        port = self.server(handler)
        self.command(f'AT+CIPSTART=2,"TCP","127.0.0.1",{port}'.encode())
        self.read_until(b"OK\r\n")
        self.assertEqual(self.read_until(b"hello"), b"+IPD,2,5,127.0.0.1,%d:hello" % port)
        self.command(b"AT+CIPCLOSE=2")
        self.read_until(b"OK\r\n")
        self.command(b"AT+CIPDINFO=0")
        self.read_until(b"OK\r\n")
        port = self.server(handler)
        self.command(f'AT+CIPSTART=2,"TCP","127.0.0.1",{port}'.encode())
        self.read_until(b"OK\r\n")
        self.assertEqual(self.read_until(b"hello"), b"+IPD,2,5:hello")

    def test_trace_passive(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "trace")
            self.proxy.trace = m65esp.Trace(path)

            def handler(connection):
                connection.sendall(bytes(range(100)))
            self.passive_on()
            self.connect(self.server(handler))
            self.assertEqual(self.passive_event(), ("notice", None, 100))
            got, _ = self.read_link(None, 256)
            self.assertEqual(got, bytes(range(100)))
            time.sleep(0.1)
            self.proxy.trace.fh.close()
            with open(path) as fh:
                text = fh.read()
        self.assertIn("N> AT+CIPRECVMODE=1", text)
        self.assertIn("M< +IPD,100\\r\\n", text)
        self.assertIn("N> AT+CIPRECVDATA=256", text)
        self.assertIn("M< +CIPRECVDATA,100: 100 bytes: " + bytes(range(64)).hex() + "\n", text)

    def test_getit2_driver_sequence(self):
        """GetIt II 2.0.0's own ESP driver (GetIt2Driver) fetches a 200 KB binary body in passive mode"""
        body = os.urandom(200_000)
        requests = []

        def handler(connection):
            req = bytearray()
            while b"\r\n\r\n" not in req:
                req.extend(connection.recv(4096))
            requests.append(bytes(req))
            connection.sendall(b"HTTP/1.1 200 OK\r\nContent-Type: application/zip\r\nContent-Length: %d\r\n"
                               b'Content-Disposition: attachment; filename="item.zip"\r\n'
                               b"Connection: close\r\n\r\n" % len(body) + body)
            connection.settimeout(10)
            try:
                connection.recv(10)      # the client closes after Content-Length bytes
            except OSError:
                pass
        port = self.server(handler)
        drv = GetIt2Driver(self.master, self.pending, unit=0.05)
        result = drv.get("127.0.0.1", port, "/nx/033991/")
        self.assertTrue(drv.passive, drv.log[-20:])
        self.assertEqual(result.status, b"200")
        self.assertEqual(result.filename, b"item.zip")
        self.assertEqual(len(result.body), len(body))
        self.assertEqual(result.body, body)
        self.assertIn(256, drv.reads)
        self.assertIn(2048, drv.reads)
        self.assertEqual(requests, [b"GET /nx/033991/ HTTP/1.1\r\nHost: 127.0.0.1\r\nConnection: close\r\n\r\n"])
        self.assertEqual(drv.log[-2:], ["AT+CIPCLOSE -> 1", "AT+CIPRECVMODE=0 -> 1"])
        self.assertFalse(self.errors)


class PacingTest(unittest.TestCase):
    def test_window(self):
        """m65io's stats never show the bytes taken: writing stops at the window"""
        with tempfile.NamedTemporaryFile("w", suffix=".stats", delete=False) as f:
            f.write("rd=0 wr=0 mon_in=1000 mon_out=0\n")
        lst = socket.socket()
        lst.bind(("127.0.0.1", 0))
        lst.listen(1)
        cli = socket.create_connection(lst.getsockname())
        master, _ = lst.accept()
        esp = PipeEsp(cli, f.name, window=4096)
        t = threading.Thread(target=lambda: esp.out(bytes(10000)), daemon=True)
        t.start()
        time.sleep(0.5)
        got = bytearray()
        master.settimeout(0.3)
        try:
            while True:
                d = master.recv(65536)
                if not d:
                    break
                got.extend(d)
        except socket.timeout:
            pass
        self.assertEqual(len(got), 4096)
        with open(f.name, "w") as g:              # the bridge has taken 6000 bytes
            g.write("rd=0 wr=0 mon_in=7000 mon_out=0\n")
        t.join(2)
        try:
            while len(got) < 10000:
                got.extend(master.recv(65536))
        except socket.timeout:
            pass
        self.assertEqual(len(got), 10000)
        esp.running = False
        master.close()
        cli.close()
        os.unlink(f.name)


def control_cronly():
    """a command line ends at CR: the LF stays behind"""
    def service(self):
        buf = bytearray()
        while self.running:
            byte = self.read_byte(0.2)
            if not byte:
                continue
            if byte == b"\r":
                if buf:
                    self.handle_command(buf.decode("ascii", "replace"))
                buf.clear()
            elif byte != b"\n" or buf:
                buf.extend(byte)
        if self.transport_error:
            raise self.transport_error
    PipeEsp.service = service


def control_oldclose():
    """a receiver closes whatever connection is current when its own socket ends"""
    def receive(self, sock):
        try:
            while self.running:
                try:
                    data = sock.recv(1024)
                except socket.timeout:
                    continue
                except OSError:
                    data = b""
                if not data:
                    time.sleep(0.02)  # the new connection is in place by then
                with self.txlock:
                    if not data:
                        self.close_tcp()
                        return
                    self.out(f"+IPD,{len(data)}:".encode() + data)
        except OSError:
            pass
    PipeEsp.receive = receive


if __name__ == "__main__":
    if "--control" in sys.argv:
        i = sys.argv.index("--control")
        c = sys.argv[i + 1]
        del sys.argv[i:i + 2]
        if c == "nouart":
            PipeEsp.uart = lambda self, cmd: self.error()
        elif c == "nopace":
            PipeEsp.taken = lambda self: 1 << 40
        elif c == "cronly":
            control_cronly()
        elif c == "nogmr":
            _hc = PipeEsp.handle_command
            PipeEsp.handle_command = lambda self, line: (self.error() if line.strip().upper() == "AT+GMR"
                                                         else _hc(self, line))
        elif c == "noserver":
            PipeEsp.cip_server = lambda self, cmd: self.error()
        elif c == "nofilter":
            m65esp.allowed_peer = lambda addr: True
        elif c == "nostop":
            PipeEsp.stop_server = lambda self: None
        elif c == "nosto":
            PipeEsp.idle_loop = lambda self, lst: None
        elif c == "fakeip":
            PipeEsp.station = lambda self: (m65esp.FAKE_IP, m65esp.FAKE_GW, "255.255.255.0")
        elif c == "noroute":
            m65esp.lan_route = lambda addr, path=None: (None, None)
        elif c == "noswitch":
            _init5 = PipeEsp.__setattr__

            def setattr5(self, k, v):
                _init5(self, k, True if k == "server_enabled" else v)
            PipeEsp.__setattr__ = setattr5
        elif c == "nogarbage":
            PipeEsp.PRINTABLE_TAIL = re.compile(r"\A\Z")
        elif c == "nomux":
            _hc2 = PipeEsp.handle_command
            PipeEsp.handle_command = lambda self, line: (self.error() if line.strip().upper() == "AT+CIPMUX=1"
                                                         else _hc2(self, line))
        elif c == "noudp":
            PipeEsp.udp_open = lambda self, host, port: (_ for _ in ()).throw(OSError("no UDP"))
        elif c == "noping":
            PipeEsp.ping = lambda self, raw: self.error()
        elif c == "noblank":
            PipeEsp.LEADING_BLANKS = b""
        elif c == "notrace":
            m65esp.Trace.line = lambda self, tag, text: None
            m65esp.trace_path = lambda env=None, flag=None: None
        elif c == "leaktrace":
            _hc3 = PipeEsp.handle_command

            def leak(self, line):
                if self.trace:
                    self.trace.line("N>", line.strip())
                return _hc3(self, line)
            PipeEsp.handle_command = leak
        elif c == "oldclose":
            control_oldclose()
        elif c == "nopassive":
            _hc4 = PipeEsp.handle_command
            PipeEsp.handle_command = lambda self, line: (self.error() if line.strip().upper() == "AT+CIPRECVMODE=1"
                                                         else _hc4(self, line))
        elif c == "nopressure":
            PipeEsp.passive_room = lambda self, sock: (self.rbufs.setdefault(sock, m65esp.RecvBuffer()), 1024)[1]
        elif c == "earlyclose":
            PipeEsp.passive_eof = lambda self, sock: (self.rbufs.pop(sock, None), False)[1]
        elif c == "colonform":
            PipeEsp.RECVDATA_HEAD = "+CIPRECVDATA:%d,"
        elif c == "nodinfo":
            _hc5 = PipeEsp.handle_command
            PipeEsp.handle_command = lambda self, line: (self.error() if line.strip().upper().startswith("AT+CIPDINFO")
                                                         else _hc5(self, line))
        elif c == "norecvlen":
            PipeEsp.recv_len = lambda self: self.error()
        elif c == "renotify":
            PipeEsp.ONE_NOTICE = False
        elif c == "noclose":
            def read_byte(self, timeout):
                with self.rx_cv:
                    if not self.rx:
                        self.rx_cv.wait(timeout)
                    if self.rx:
                        b = bytes(self.rx[:1])
                        del self.rx[:1]
                        return b
                    return b""
            PipeEsp.read_byte = read_byte
        else:
            sys.exit("unknown control " + c)
    unittest.main()
