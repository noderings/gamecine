"""Xonotic console log -> events.

The client prints the server's notifications (with `timestamps 1`):
  [20:07:00] Trune has been sublimated by Fern's Vaporizer, ending their 4 frag spree
  [20:07:05] Fern captured the RED flag in 5.09 seconds, ...
Names can contain spaces and symbols, so lines are split on the death-message
templates rather than on whitespace.
"""
import re

from ... import events as ev

ANSI = re.compile(r"\x1b\[[0-9;]*m")
TS = re.compile(r"^\[(\d{1,2}):(\d{2}):(\d{2})\]\s?")
SPREE_END = re.compile(r", ending their (\d+) frag spree$")
KILL = [
    re.compile(r"^(?P<v>.+?) (?P<how>(?:was|has been) [a-z ]+? by) (?P<k>.+?)(?:'s (?P<w>.+))?$"),
    re.compile(r"^(?P<v>.+?) (?P<how>ate|got too close to|was hit by|could not escape|was blasted by) (?P<k>.+?)'s (?P<w>.+)$"),
]
SUICIDE = re.compile(r"^(?P<p>.+?) (?:played with .+|was in the wrong place|died|fell .+|committed suicide|became a bit too crispy|"
                     r"exploded|was in the water too long|turned into hot slag|did the impossible|got too close to their own .+)$")
FLAG = re.compile(r"^(?P<p>.+?) (?P<what>got|lost|captured|returned|picked up) the (?P<team>[A-Z]+) flag(?: in (?P<secs>[0-9.]+) seconds)?")
FIRST_BLOOD = re.compile(r"^(?P<p>.+?) drew first blood!")
MULTI = re.compile(r"^(?P<p>.+?) made a (?P<what>[A-Z ]+FRAG)!")
UNLOCK = re.compile(r"^(?P<p>.+?) unlocked (?P<what>[A-Z!]+)")
JOIN = re.compile(r"^(?P<p>.+?) is now playing$")
LEAVE = re.compile(r"^(?P<p>.+?) (?:disconnected|left the game.*)$")
FLAG_TYPES = {"got": ev.FLAG_TAKEN, "picked up": ev.FLAG_TAKEN, "captured": ev.FLAG_CAPTURED,
              "returned": ev.FLAG_RETURNED, "lost": ev.FLAG_LOST}


def clock(line):
    m = TS.match(line)
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + int(m.group(3)) if m else None


def parse(lines):
    out = []
    for raw in lines:
        line = ANSI.sub("", raw).rstrip()
        t = clock(line)
        if t is None:
            continue
        s = TS.sub("", line).strip()
        if not s or s.startswith("<") or s.startswith("DIRECTOR_"):
            continue
        tags = []
        m = SPREE_END.search(s)
        if m:
            tags.append(f"ended_spree:{m.group(1)}")
            s = s[:m.start()]
        e = _kill(s, t, tags) or _other(s, t)
        if e:
            e.source = "console"
            e.raw = {"line": s}
            out.append(e)
    return out


def _kill(s, t, tags):
    for rx in KILL:
        m = rx.match(s)
        if m and m.group("k"):
            return ev.Event(t=t, type=ev.KILL, actor=m.group("k").strip(), target=m.group("v").strip(),
                            weapon=(m.group("w") or "").strip() or None, tags=tags)
    return None


def _other(s, t):
    m = FLAG.match(s)
    if m:
        tags = [f"team:{m.group('team')}"] + ([f"seconds:{m.group('secs')}"] if m.group("secs") else [])
        return ev.Event(t=t, type=FLAG_TYPES[m.group("what")], actor=m.group("p").strip(), tags=tags)
    for rx, typ in ((FIRST_BLOOD, ev.FIRST_BLOOD), (MULTI, ev.MULTIKILL), (UNLOCK, ev.UNLOCK), (JOIN, ev.JOIN), (LEAVE, ev.LEAVE)):
        m = rx.match(s)
        if m:
            tags = [f"multikill:{m.group('what')}"] if typ == ev.MULTIKILL else ([f"unlock:{m.group('what')}"] if typ == ev.UNLOCK else [])
            return ev.Event(t=t, type=typ, actor=m.group("p").strip(), tags=tags)
    m = SUICIDE.match(s)
    if m:
        return ev.Event(t=t, type=ev.SUICIDE, actor=m.group("p").strip())
    return None
