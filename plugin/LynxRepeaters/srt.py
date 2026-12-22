# Lynx-Enigma2: repeaters' SRT streams (Lynx-Edge public viewing).
#
# Copyright (C) 2026 Justin Cockett, G8YTZ
#
# This program is free software; you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation; either version 2 of the License, or (at your option)
# any later version. See LICENSE.
"""A repeater in the list may carry an SRT stream: the transport stream as
transmitted, from a Lynx-Edge public viewing hub (Justin, 6 Dec 2026), as
"srt": {"host": "watch.lynx-datv.uk", "port": 8890, "name": "gb3jt"}.

When it is live, yellow plays it in place of the BATC stream (H.265 as sent,
both programmes, the guide), and the list says SRT; when it is not, yellow
plays the BATC stream as before (Justin: "if there is a live SRT stream it
plays that, if not live plays RTMP").

Live means a short SRT connection receives data: the hub accepts viewers of
a stream with no source but sends them nothing. The test uses the box's own
libsrt through ctypes (it comes with the GStreamer SRT plugin), so it needs
nothing compiled. The address is built here from host, port and name, each
checked, so the list cannot send the box anywhere odd.

No Enigma2 imports here, so it tests on any PC.
"""
from __future__ import absolute_import, division, print_function

import ctypes
import ctypes.util
import os
import re
import socket
import struct
import subprocess
import time

from .streams import PLAYERS, SERVICEAPP, GSTPLAYER, EXTEPLAYER3

_HOST = re.compile(r"^[A-Za-z0-9.-]{1,253}$")
_NAME = re.compile(r"^[a-z0-9_-]{1,32}$")
PROBE_S = 4.0                 # connect, then wait this long for the first packet

# libsrt's socket options (srt.h, 1.4 and 1.5)
SRTO_RCVTIMEO = 14
SRTO_CONNTIMEO = 36
SRTO_STREAMID = 46


def spec(repeater):
    """The repeater's SRT stream as (host, port, name), checked, or None."""
    s = repeater.get("srt")
    if not isinstance(s, dict):
        return None
    host, name = str(s.get("host", "")), str(s.get("name", ""))
    try:
        port = int(s.get("port", 8890))
    except (TypeError, ValueError):
        return None
    if not (_HOST.match(host) and _NAME.match(name) and 0 < port < 65536):
        return None
    return host, port, name


def programmes(repeater):
    """How many programmes the repeater sends, each also on its own stream
    named <name>-1, <name>-2 (Lynx-Edge v0.13.2, 6 Dec 2026)."""
    try:
        return max(1, min(8, int(repeater["srt"].get("programmes", 1))))
    except (TypeError, ValueError, KeyError, AttributeError):
        return 1


def url(sp):
    host, port, name = sp
    return "srt://%s:%d?streamid=read:%s" % (host, port, name)


def stream(call, sp, programme=None):
    """A stream in the shape streams.py uses, so the playing code is shared."""
    return {"name": call, "key": sp[2], "url": url(sp), "srt": True, "live": True,
            "programme": programme}


_ext_srt = []


def exteplayer3_has_srt(run=None):
    """Can this box's exteplayer3 open srt:// at all? Justin's second H11S
    (9 Dec 2026), after updates: ffmpeg 9.0.2 with SRT, but exteplayer3 uses
    its own ffmpeg-ext-libs 6.1.1, which has none: "Protocol not found", so a
    stream started with no picture or sound. Asked once by opening an SRT
    address nobody answers on this box: no SRT says so at once; with SRT it
    is still trying when stopped (2 s). Blocks: call it from a thread (the
    SRT check does). True when it cannot tell."""
    if _ext_srt:
        return _ext_srt[0]
    ok = True
    if os.path.exists(EXTEPLAYER3):
        try:
            text = (run or _try_exteplayer3)()
            ok = "Protocol not found" not in text
        except Exception:
            ok = True
    _ext_srt.append(ok)
    return ok


def _try_exteplayer3(seconds=2.0):
    p = subprocess.Popen([EXTEPLAYER3, "srt://127.0.0.1:9?streamid=read:lynx-test"],
                         stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    end = time.time() + seconds
    while p.poll() is None and time.time() < end:
        time.sleep(0.1)
    if p.poll() is None:
        p.kill()
    out = p.communicate()[0]
    return out.decode("utf-8", "replace") if isinstance(out, bytes) else out


def player_chain(choice="auto"):
    """exteplayer3 first: on the H11S it gave picture and sound over SRT at
    once (Justin, 6 Dec 2026); then gstplayer; the box's own player last
    (picture but no sound there). A named player alone otherwise. An
    exteplayer3 that cannot open SRT is left out (exteplayer3_has_srt, known
    once the first SRT check has run)."""
    if choice in PLAYERS:
        return [PLAYERS[choice]]
    chain = []
    if os.path.isdir(SERVICEAPP):
        if os.path.exists(EXTEPLAYER3) and (_ext_srt or [True])[0]:
            chain.append(PLAYERS["exteplayer3"])
        if os.path.exists(GSTPLAYER):
            chain.append(PLAYERS["gstplayer"])
    return chain + [PLAYERS["builtin"]]


_lib = []


def _libsrt():
    if not _lib:
        names = [ctypes.util.find_library("srt"), "libsrt.so.1.5", "libsrt.so.1.4", "libsrt.so.1", "libsrt.so"]
        found = None
        for n in names:
            if not n:
                continue
            try:
                found = ctypes.CDLL(n)
                break
            except OSError:
                continue
        if found is not None:
            found.srt_startup()
            found.srt_setloglevel(2)          # critical only: libsrt chats on stderr
        _lib.append(found)
    return _lib[0]


class _SockAddrIn(ctypes.Structure):
    # The address as a plain 32-bit number in network order: a c_char array
    # stops at the first zero byte, so 127.0.0.1 went out as 127.0.0.0.
    _fields_ = [("family", ctypes.c_ushort), ("port", ctypes.c_ushort),
                ("addr", ctypes.c_uint32), ("zero", ctypes.c_ubyte * 8)]


def probe(sp, timeout_s=PROBE_S):
    """True if the stream sends data, False if not, None if this box has no
    libsrt. Blocks for up to about twice timeout_s: call it from a thread."""
    lib = _libsrt()
    if lib is None:
        return None
    host, port, name = sp
    try:
        addr = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)[0][4][0]
    except (socket.error, IndexError):
        return False
    sa = _SockAddrIn(socket.AF_INET, socket.htons(port), struct.unpack("=I", socket.inet_aton(addr))[0])
    s = lib.srt_create_socket()
    if s < 0:
        return False
    try:
        sid = ("read:" + name).encode("ascii")
        ms = ctypes.c_int(int(timeout_s * 1000))
        lib.srt_setsockflag(s, SRTO_STREAMID, ctypes.c_char_p(sid), len(sid))
        lib.srt_setsockflag(s, SRTO_CONNTIMEO, ctypes.byref(ms), ctypes.sizeof(ms))
        lib.srt_setsockflag(s, SRTO_RCVTIMEO, ctypes.byref(ms), ctypes.sizeof(ms))
        if lib.srt_connect(s, ctypes.byref(sa), ctypes.sizeof(sa)) < 0:
            return False                      # refused (no such stream) or no answer
        buf = ctypes.create_string_buffer(1500)
        return lib.srt_recvmsg(s, buf, 1500) > 0
    finally:
        lib.srt_close(s)


def read(sp, seconds, feed, enough=None):
    """Receive the stream for up to seconds, handing each packet's bytes to
    feed; stops early once enough() says so. False if it could not connect,
    received nothing, or there is no libsrt. Blocks: call it from a thread. Each read is a second
    viewer at the hub for those seconds."""
    lib = _libsrt()
    if lib is None:
        return False
    host, port, name = sp
    try:
        addr = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)[0][4][0]
    except (socket.error, IndexError):
        return False
    sa = _SockAddrIn(socket.AF_INET, socket.htons(port), struct.unpack("=I", socket.inet_aton(addr))[0])
    s = lib.srt_create_socket()
    if s < 0:
        return False
    try:
        sid = ("read:" + name).encode("ascii")
        conn = ctypes.c_int(int(PROBE_S * 1000))
        rcv = ctypes.c_int(2000)
        lib.srt_setsockflag(s, SRTO_STREAMID, ctypes.c_char_p(sid), len(sid))
        lib.srt_setsockflag(s, SRTO_CONNTIMEO, ctypes.byref(conn), ctypes.sizeof(conn))
        lib.srt_setsockflag(s, SRTO_RCVTIMEO, ctypes.byref(rcv), ctypes.sizeof(rcv))
        if lib.srt_connect(s, ctypes.byref(sa), ctypes.sizeof(sa)) < 0:
            return False
        buf = ctypes.create_string_buffer(1500)
        end = time.time() + seconds
        got = False
        while time.time() < end:
            n = lib.srt_recvmsg(s, buf, 1500)
            if n <= 0:
                break
            got = True
            feed(buf.raw[:n])
            if enough is not None and enough():
                break
        # A stream the hub knows but nobody is sending to connects and then
        # sends nothing: that is no stream, not a stream with no guide.
        return got
    finally:
        lib.srt_close(s)


def messages(sp, seconds, enough):
    """The messages a hub sends on a connection whose whole stream ID is
    sp[2] (not a stream to read), as a list of bytes: until enough(list) or
    the time is up. Empty if it refused, or there is no libsrt. Blocks: call
    it from a thread."""
    lib = _libsrt()
    if lib is None:
        return []
    host, port, sid = sp[0], sp[1], sp[2].encode("ascii")
    try:
        addr = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_DGRAM)[0][4][0]
    except (socket.error, IndexError):
        return []
    sa = _SockAddrIn(socket.AF_INET, socket.htons(port), struct.unpack("=I", socket.inet_aton(addr))[0])
    s = lib.srt_create_socket()
    if s < 0:
        return []
    out = []
    try:
        ms = ctypes.c_int(int(seconds * 1000))
        lib.srt_setsockflag(s, SRTO_STREAMID, ctypes.c_char_p(sid), len(sid))
        lib.srt_setsockflag(s, SRTO_CONNTIMEO, ctypes.byref(ms), ctypes.sizeof(ms))
        lib.srt_setsockflag(s, SRTO_RCVTIMEO, ctypes.byref(ms), ctypes.sizeof(ms))
        if lib.srt_connect(s, ctypes.byref(sa), ctypes.sizeof(sa)) < 0:
            return []
        buf = ctypes.create_string_buffer(1500)
        end = time.time() + seconds
        while time.time() < end:
            n = lib.srt_recvmsg(s, buf, 1500)
            if n <= 0:
                break
            out.append(buf.raw[:n])
            if enough(out):
                break
        return out
    finally:
        lib.srt_close(s)


def live_streams(repeaters, probe_fn=probe):
    """callsign -> stream, for every repeater whose SRT stream is live now.
    With several programmes, each one's own stream that is live, in order,
    as the first's "programmes": left/right on the Lynx bar steps through
    them, as on air (Justin, 6 Dec 2026). Without them at the hub (a name
    it does not know is refused at once), the whole stream."""
    out = {}
    for r in repeaters:
        sp = spec(r)
        if not sp:
            continue
        progs = []
        n = programmes(r)
        if n > 1:
            for k in range(1, n + 1):
                psp = (sp[0], sp[1], "%s-%d" % (sp[2], k))
                if probe_fn(psp):
                    progs.append(stream(r["call"], psp, k))
        if not progs and probe_fn(sp):
            progs = [stream(r["call"], sp)]
        if progs:
            first = dict(progs[0])
            first["programmes"] = progs
            out[r["call"]] = first
    return out
