#!/usr/bin/env python3
"""m65ctl.py — send control commands to m65d on the Rockchip (TCP 4511).
   scripts/m65ctl.py status
   scripts/m65ctl.py type 'PRINT 6*7\n'
   scripts/m65ctl.py key RETURN
   scripts/m65ctl.py mon 'h'        # raw serial-monitor command, prints the reply (refused while the
                                    # Next-compatible core runs: the pipe may carry its ESP UART;
                                    # mon --force sends anyway)
   scripts/m65ctl.py cores          # the core registry, a JTAG load in progress, the last outcome
   scripts/m65ctl.py core NAME      # a JTAG core: follows the load until it has ended (--nowait: not)
                                    # USB keyboard at the module: Ctrl+Alt+F1 / F2 / F12 = core mega65 /
                                    # slot1 / toggle, Ctrl+Alt+F3 .. F8 = core NAME of the JTAG cores
                                    # marked @main in cores.conf, in file order
   scripts/m65ctl.py x16 status     # X16 option builds: options, CPU running / selected, speed step, MHz
   scripts/m65ctl.py x16 speed next # speed: <step>|<MHz>|max|min|next, at once (Ctrl+Alt+T: next)
   scripts/m65ctl.py x16 cpu 816 reset   # CPU 02|816|toggle; with reset: waits until the machine runs
                                    # again and prints the status (Ctrl+Alt+Shift+C: the other CPU + reset)
Host via $M65_HOST (required)."""
import json, os, socket, sys, time
HOST = os.environ.get("M65_HOST") or sys.exit("set M65_HOST=<module> (the Linux module's address)")

def ctl(line):
    with socket.create_connection((HOST, 4511), timeout=10) as s:
        s.sendall((line + "\n").encode())
        buf = b""
        while not buf.endswith(b"\n"):
            d = s.recv(65536)
            if not d:
                break
            buf += d
        return buf.decode().rstrip("\n")

def mon(cmd, wait=1.0):
    with socket.create_connection((HOST, 4510), timeout=10) as s:
        s.sendall((cmd + "\r").encode())
        s.settimeout(0.2)
        out, t0 = b"", time.time()
        while time.time() - t0 < wait:
            try:
                d = s.recv(65536)
                if d:
                    out += d
            except socket.timeout:
                pass
        return out.decode("latin-1")

def x16_after_reset(r):
    """`x16 cpu ... reset` was taken: wait (up to 5 s) for the selected CPU to run, print the status"""
    want = "cpu=816" if "65C816 selected" in r else "cpu=02"
    t0, s = time.time(), ""
    while time.time() - t0 < 5.0:
        time.sleep(0.25)
        s = ctl("x16 status")
        if want in s.split():
            break
    print(s)
    return 0 if want in s.split() else 1


def cores():
    r = ctl("cores")
    return json.loads(r[3:]) if r.startswith("ok ") else None


def show_cores():
    c = cores()
    if c is None:
        print(ctl("cores"))
        return
    for k in c["cores"]:
        src = "flash slot %s" % k["slot"] if k["source"] == "flash" else "jtag %s%s, about %s s" % (
            k["file"], "" if k["present"] else " (MISSING)", k.get("estimate"))
        main = k.get("main", k["source"] == "flash")
        print("%-11s id %-3d %-5s %-40s %s%s" % (k["name"], k["id"], "main" if main else "list", src, k["title"],
                                                  "   <- running" if k["name"] == c["running"] else ""))
    print("cable: %s; running: %s%s" % (("present (back end %s)" % c["backend"]) if c["cable"] and c.get("backend")
                                         else "present" if c["cable"] else "absent", c["running"],
                                         " (JTAG)" if c.get("jtag_loaded") else ""))
    if c.get("loading"):
        print("loading: %(name)s (%(kind)s) %(progress)d%%, %(elapsed).0f of about %(estimate)s s" % c["loading"])
    if c.get("last"):
        print("last JTAG %(kind)s of %(name)s: %(ok)s after %(seconds)s s (exit %(rc)s) %(why)s" % c["last"]
              + (", the FPGA reloaded flash slot 0" if c["last"].get("recovered") else ""))
    for p in c.get("problems", []):
        print("cores.conf: " + p)


def follow():
    """a JTAG load / reboot in progress: one line per change until it has ended"""
    last = None
    while True:
        c = cores()
        if c is None:
            return
        ld = c.get("loading")
        if not ld:
            break
        line = "%s %s: %d%% (%.0f of about %s s)" % (ld["kind"], ld["name"], ld["progress"], ld["elapsed"], ld["estimate"])
        if line.split(" (")[0] != last:
            print(line, flush=True)
            last = line.split(" (")[0]
        time.sleep(1.0)
    l = c.get("last") or {}
    print("JTAG %s of %s %s after %s s (exit %s%s)" % (l.get("kind"), l.get("name"), "done" if l.get("ok") else "FAILED",
          l.get("seconds"), l.get("rc"), ", the FPGA reloaded flash slot 0" if l.get("recovered") else ""))
    time.sleep(1.0)
    print(ctl("core"))


if __name__ == "__main__":
    args = [a for a in sys.argv[1:] if a != "--nowait"]
    if not args:
        sys.exit(__doc__)
    if args[0] == "mon":
        force = "--force" in args
        if not force and ctl("zxn status").startswith("ok zxn"):
            sys.exit("m65ctl: the Next-compatible core runs: the monitor pipe may carry its ESP UART "
                     "(mon --force to send anyway)")
        print(mon(" ".join(a for a in args[1:] if a != "--force")))
    elif args == ["cores"]:
        show_cores()
    else:
        r = ctl(" ".join(args))
        print(r)
        if args[0] == "core" and r.startswith("ok loading") and "--nowait" not in sys.argv:
            follow()
        elif args[0] == "x16" and r.startswith("ok x16 cpu") and "machine reset" in r and "--nowait" not in sys.argv:
            sys.exit(x16_after_reset(r))
        elif args[0] == "x16" and r.startswith("err"):
            sys.exit(1)
