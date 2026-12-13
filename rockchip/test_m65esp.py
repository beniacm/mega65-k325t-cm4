#!/usr/bin/env python3
"""test_m65esp.py -- the ESP8266 AT modem (m65esp.py) on the PC: a fake m65io monitor pipe (a local TCP
listener: what the test writes there is what the Next sends) and real local TCP servers; no FPGA, no
external network.

  python3 rockchip/test_m65esp.py [--control nopace|cronly|nogmr|oldclose|noclose]

Checks: queries, reset, CIPMUX=1 refused; the rate commands (AT+UART_CUR / _DEF / AT+UART set and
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
current one; noclose = a closed pipe is not noticed; notrace = nothing is written to the trace;
leaktrace = the AT+CWJAP line is traced unredacted (test_trace_file, test_trace_paths_ram_only: the trace
file's lines, hex, redacted password, RAM-only paths).  Exit 0 = all PASS.
Copyright (C) 2026 contributors; SPDX-License-Identifier: GPL-3.0-or-later
"""
import os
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

    def server(self, handler):
        server = socket.socket()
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
                                  (b"AT+CIPSTA?", b"192.0.2.2"),
                                  (b"AT+CIPDNS?", b"+CIPDNS:"),
                                  (b"AT+GMR", b"m65esp")]:
            self.command(command)
            self.assertIn(expected, self.read_until(b"OK\r\n"))
        for refused in (b"AT+CIPMUX=1", b"AT+UART_CUR=2000000,7,1,0,0", b"AT+UART_DEF=115200,8,2,0,0",
                        b"AT+UART_CUR=200,8,1,0,0", b"AT+UART_CUR=9000000,8,1,0,0", b"AT+UART_CUR=x",
                        b'AT+CIPSTART="UDP","127.0.0.1",1'):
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

    def test_pipe_close_ends_service(self):
        self.master.close()
        self.master = None
        self.thread.join(2)
        self.assertFalse(self.thread.is_alive())
        self.assertTrue(self.errors)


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
