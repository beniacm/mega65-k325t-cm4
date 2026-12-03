#!/usr/bin/env python3
"""m65_bootreset.py -- run once at boot by m65-bootreset.service: at power-on the FPGA boots (~1 s)
long before m65io serves the SD card, so the MEGA65's HYPPO finds no card and stops
("SD CARD IS NOT SDHC").  Reset the core once, now that the card is served.
Not when the MEGA65 already runs from a card in the J12 Pmod (SD bus 1, m65d `sd` mode auto): it
booted from that card a few seconds after power-on, and a reset would only interrupt it."""
import socket
import time


def ask(cmd):
    with socket.create_connection(("127.0.0.1", 4511), timeout=5) as s:
        s.sendall(cmd.encode() + b"\n")
        return s.recv(256).decode().strip()


time.sleep(2)
for attempt in range(10):
    try:
        sd = ask("sd")
        if "sd=auto" in sd and "bus=1" in sd:
            print("m65_bootreset: no reset, the MEGA65 runs from the J12 card (%s)" % sd)
        else:
            print("m65_bootreset:", ask("reset"))
        break
    except OSError:
        time.sleep(1)
