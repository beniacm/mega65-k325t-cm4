#!/usr/bin/env python3
"""test_m65cores_marker.py -- cores.conf's optional @main / @list marker (m65cores.py), on the PC.

  python3 rockchip/test_m65cores_marker.py [--control nomarker]

Checks: without markers flash cores are main and JTAG cores list entries (files from before the
marker); @main / @list override that for JTAG and flash lines; the title after a marker is the rest of
the line; an unknown @word is reported and taken as part of the title.  Control nomarker = the marker
ignored (MARKERS emptied): must FAIL.  Exit 0 = all PASS."""
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import m65cores as R  # noqa: E402

if "--control" in sys.argv and sys.argv[sys.argv.index("--control") + 1] == "nomarker":
    R.MARKERS.clear()
fails = []


def check(cond, what):
    print("%s  %s" % ("PASS" if cond else "FAIL", what))
    if not cond:
        fails.append(what)


old = "next 6 jtag:/root/m65/bit/n.bit Next-compatible core\nx16old 5 jtag:/root/m65/bit/o.bit X16 (old)\n"
cores, probs = R.parse(old, "x16")
check([(c.name, c.main) for c in cores] == [("mega65", True), ("x16", True), ("next", False), ("x16old", False)]
      and not probs, "no markers: flash cores main, JTAG cores list (%s)" % [(c.name, c.main) for c in cores])
new = ("next 6 jtag:/root/m65/bit/n.bit @main Next test title\n"
       "x16old 5 jtag:/root/m65/bit/o.bit @list X16 (old)\n"
       "nextbars 6 jtag:/root/m65/bit/b.bit @list\n"
       "x16 5 flash:1 @list\n")
cores, probs = R.parse(new, "x16")
got = [(c.name, c.main, c.title) for c in cores]
check(got == [("mega65", True, "MEGA65"), ("x16", False, "X16"), ("next", True, "Next test title"),
              ("x16old", False, "X16 (old)"), ("nextbars", False, "nextbars")] and not probs,
      "markers: @main / @list on JTAG and flash lines, title after the marker (%s)" % got)
cores, probs = R.parse("next 6 jtag:/root/m65/bit/n.bit @mian Next\n", "x16")
check(cores[-1].title == "@mian Next" and cores[-1].main is False and len(probs) == 1,
      "an unknown @word: reported, part of the title (%s, %s)" % (cores[-1].title, probs))
print("ALL PASS" if not fails else "FAILED (%d)" % len(fails))
sys.exit(1 if fails else 0)
