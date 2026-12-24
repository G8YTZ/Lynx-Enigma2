# Lynx-Enigma2: remote receivers on a Lynx-Edge hub.
#
# Copyright (C) 2026 Justin Cockett, G8YTZ
#
# This program is free software; you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation; either version 2 of the License, or (at your option)
# any later version. See LICENSE.
"""Remote receivers (a Lynx Remote Rx at a member's site) send what they
receive to a Lynx-Edge hub, and Lynx lists them in a section of their own at
the end of the list (Justin, 22 Dec 2026).

The hub itself says which receivers it has and which are live: an SRT
connection to its viewing port with the stream ID "list:receivers" gets one
short JSON message per receiver and no video, so a new receiver appears by
itself and checking costs the hub next to nothing. A hub too old to know it
refuses the connection.

The BATC hub is built in (Justin, 24 Dec 2026), so the section is there on
every box with nothing to type. Another hub can be typed in Settings; with the
setting emptied, one is taken from a preset for one of its receivers
(srt://HOST:PORT?streamid=read:rx-...), if there is one.

No Enigma2 imports here, so it tests on any PC.
"""
from __future__ import absolute_import, division, print_function

import json
import re

try:
    from urllib.parse import unquote              # Python 3
except ImportError:                               # Python 2
    from urllib import unquote

from . import repeaters, srt

LIST_ID = "list:receivers"
DEFAULT_PORT = 9900
# The BATC hub. Its number, not a name: the same one its receivers call.
DEFAULT_HUB = "172.239.118.160:9900"
MAX_RECEIVERS = 64
READ_S = 4.0
_HUB = re.compile(r"^(?:srt://)?([A-Za-z0-9.-]{1,253})(?::(\d{1,5}))?/?$")
_PRESET = re.compile(r"^srt://([A-Za-z0-9.-]{1,253}):(\d{1,5})/?\?(?:.*&)?streamid=(?:read:)?rx-[a-z0-9_-]+(?:&.*)?$")
_LOCATOR = re.compile(r"^[A-R]{2}[0-9]{2}[A-X]{2}$")
_MHZ = re.compile(r"^[0-9]{2,5}(\.[0-9]{1,6})?$")


def _checked(host, port):
    port = int(port or DEFAULT_PORT)
    return (host, port) if 0 < port < 65536 else None


def parse_hub(text):
    """The hub as typed in Settings, "host" or "host:port", as (host, port),
    or None if it is not one."""
    m = _HUB.match((text or "").strip())
    return _checked(m.group(1), m.group(2)) if m else None


def hub_from_presets(presets):
    """The hub that a preset for a remote receiver points at, or None."""
    for p in presets:
        m = _PRESET.match(p.get("url") or "")
        if m and _checked(*m.groups()):
            return _checked(*m.groups())
    return None


def hub_text(hub):
    return "%s:%d" % hub


def parse(messages):
    """The hub's messages as a list of receivers, or None if they are not a
    whole list (yet). The hub sends the list again every second in case a
    message is lost, so they may come more than once and start part way: the
    last word on each counts. Everything is checked: names go into an address."""
    order, found, want = [], {}, None
    for raw in messages:
        try:
            d = json.loads(raw.decode("utf-8") if isinstance(raw, bytes) else raw)
        except ValueError:
            return None
        if not isinstance(d, dict):
            return None
        d = repeaters._native(d)
        if "n" in d:
            if d.get("v") != 1 or not isinstance(d["n"], int):
                return None
            want = min(d["n"], MAX_RECEIVERS)
            continue
        name = str(d.get("name", ""))
        if name not in found:
            order.append(name)
        found[name] = None
        if not srt._NAME.match(name):
            continue
        loc = str(d.get("locator") or "").upper()
        now = (str(d.get("rx") or "").split() + ["", ""])[:2]
        found[name] = {"name": name, "town": _town(d.get("town")),
                       "locator": loc if _LOCATOR.match(loc) else "",
                       "live": d.get("live") is True,
                       "mhz": float(now[0]) if _MHZ.match(now[0]) else None,
                       "receiving": now[1] if now[1].lower() not in ("", "locked", "search", "lost", "header") else ""}
    if want is None or len(order) < want:
        return None
    return [found[n] for n in order if found[n]]


def _town(text):
    t = unquote(str(text or ""))
    if isinstance(t, bytes):                      # Python 2: UTF-8, as the widgets there want
        return " ".join(t.split())[:80]
    return " ".join("".join(c if c.isprintable() else " " for c in t).split())[:40]


def fetch(hub, messages_fn=srt.messages):
    """The hub's receivers, or None if it did not give its list (cannot be
    reached, too old, or no libsrt on this box). Blocks: call it from a
    thread."""
    got = messages_fn((hub[0], hub[1], LIST_ID), READ_S, lambda got: parse(got) is not None)
    return parse(got) if got else None


def call_of(name):
    """rx-g8ytz-3 as shown in the list: G8YTZ-3."""
    return (name[3:] if name.startswith("rx-") else name).upper()


def entries(receivers, hub, home=None):
    """List entries for the hub's receivers: nearest first, as repeaters are,
    then by name. "srt" is set only on the live ones, as for a repeater's."""
    out = []
    for r in receivers:
        pos = repeaters.locator_to_latlon(r["locator"]) if r["locator"] else None
        call = call_of(r["name"])
        s = srt.stream(call, (hub[0], hub[1], r["name"]))
        out.append({"call": call, "town": r["town"], "locator": r["locator"], "status": "on",
                    "km": repeaters.distance_km(home, pos) if home and pos else None, "approx": False,
                    "stream": None, "srt": s if r["live"] else None, "url": s["url"],
                    "stream_only": True, "remote_rx": True, "live": r["live"],
                    "mhz": r["mhz"], "receiving": r["receiving"]})
    out.sort(key=lambda e: (e["km"] is None, e["km"] or 0, e["call"]))
    return out


def playable(entry):
    """Can CH+/- stop here? Not on the section's heading, nor on a receiver
    with nothing to show."""
    return not entry.get("heading") and not (entry.get("remote_rx") and not entry.get("srt"))
