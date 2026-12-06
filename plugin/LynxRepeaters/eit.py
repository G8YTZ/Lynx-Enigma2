# Lynx-Enigma2: the programme guide inside a transport stream.
#
# Copyright (C) 2026 Justin Cockett, G8YTZ
#
# This program is free software; you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation; either version 2 of the License, or (at your option)
# any later version. See LICENSE.
"""Reads DVB EIT (EN 300 468) from raw transport stream packets: the now
and next (table 0x4E) and the schedule (0x50 to 0x5F) for this stream.

Enigma2 reads the guide on air, but not from an internet stream, so for a
repeater's SRT stream Lynx reads it itself (Justin, 6 Dec 2026: "No guide,
a BATC stream carries none", on SRT). Lynx-Tx sends it with TSDuck's
eitinject: p/f and 8 days of schedule, short event descriptors in English.

No Enigma2 imports here, so it tests on any PC.
"""
from __future__ import absolute_import, division, print_function

import codecs

EIT_PID = 0x12
PF_ACTUAL = 0x4E
SCHEDULE_ACTUAL = range(0x50, 0x60)


def _crc_table():
    t = []
    for i in range(256):
        c = i << 24
        for _ in range(8):
            c = ((c << 1) ^ 0x04C11DB7) if c & 0x80000000 else (c << 1)
        t.append(c & 0xFFFFFFFF)
    return t


_CRC = _crc_table()


def crc32_mpeg(data):
    c = 0xFFFFFFFF
    for b in bytearray(data):
        c = ((c << 8) & 0xFFFFFFFF) ^ _CRC[((c >> 24) ^ b) & 0xFF]
    return c


def _bcd(b):
    return (b >> 4) * 10 + (b & 0x0F)


def start_time(b):
    """5 bytes: MJD, then hh mm ss in BCD (UTC). Unix seconds, or 0 when
    undefined (all ones)."""
    b = bytearray(b)
    if b == bytearray(b"\xff" * 5):
        return 0
    mjd = (b[0] << 8) | b[1]
    return (mjd - 40587) * 86400 + _bcd(b[2]) * 3600 + _bcd(b[3]) * 60 + _bcd(b[4])


def duration(b):
    b = bytearray(b)
    return _bcd(b[0]) * 3600 + _bcd(b[1]) * 60 + _bcd(b[2])


_ISO = {1: "iso8859_5", 2: "iso8859_6", 3: "iso8859_7", 4: "iso8859_8", 5: "iso8859_9",
        6: "iso8859_10", 7: "iso8859_11", 9: "iso8859_13", 10: "iso8859_14", 11: "iso8859_15"}


def text(b):
    """A DVB string (EN 300 468 annex A) as text: the first byte may name
    the character set; with none it is the default table, which for plain
    English is ASCII (taken as Latin-1 for anything else)."""
    b = bytearray(b)
    if not b:
        return u""
    enc, start = "latin-1", 0
    if b[0] in _ISO:
        enc, start = _ISO[b[0]], 1
    elif b[0] == 0x10 and len(b) >= 3:
        enc, start = "iso8859_%d" % b[2] if b[2] else "latin-1", 3
    elif b[0] == 0x11:
        enc, start = "utf-16-be", 1
    elif b[0] == 0x15:
        enc, start = "utf-8", 1
    elif b[0] < 0x20:
        start = 1
    try:
        codecs.lookup(enc)
    except LookupError:
        enc = "latin-1"
    s = bytes(b[start:]).decode(enc, "replace")
    # Control codes: 0x8A is a line break, the rest (emphasis) go.
    return u"".join(u"\n" if c == u"\x8a" else c for c in s
                    if c == u"\x8a" or not (u"\x80" <= c <= u"\x9f")).strip()


def events_of(section):
    """An EIT section's service id and its events, or None if it is not an
    EIT of this stream or fails its CRC."""
    s = bytearray(section)
    if len(s) < 18 or not (s[0] == PF_ACTUAL or s[0] in SCHEDULE_ACTUAL):
        return None
    length = ((s[1] & 0x0F) << 8) | s[2]
    if len(s) < 3 + length or crc32_mpeg(bytes(s[:3 + length])) != 0:
        return None
    sid = (s[3] << 8) | s[4]
    out, i, end = [], 14, 3 + length - 4
    while i + 12 <= end:
        eid = (s[i] << 8) | s[i + 1]
        begin = start_time(s[i + 2:i + 7])
        dur = duration(s[i + 7:i + 10])
        dlen = ((s[i + 10] & 0x0F) << 8) | s[i + 11]
        j, dend = i + 12, min(i + 12 + dlen, end)
        title = short = u""
        ext = []
        while j + 2 <= dend:
            tag, ln = s[j], s[j + 1]
            d = s[j + 2:j + 2 + ln]
            if tag == 0x4D and len(d) >= 4:            # short event
                n = d[3]
                title = text(d[4:4 + n])
                if len(d) > 4 + n:
                    m = d[4 + n]
                    short = text(d[5 + n:5 + n + m])
            elif tag == 0x4E and len(d) >= 6:          # extended event
                k = 4 + d[4]                           # past the items
                if k < len(d):
                    ext.append(text(d[k + 1:k + 1 + d[k]]))
            j += 2 + ln
        out.append({"id": eid, "begin": begin, "duration": dur, "title": title,
                    "short": short, "extended": u"".join(ext).strip()})
        i += 12 + dlen
    return sid, out


class Reader(object):
    """Feed it transport stream bytes (any lump size); it gathers the EIT
    sections and keeps every event it finds, by service and event id."""

    def __init__(self):
        self.buf = bytearray()
        self.section = None              # the section being gathered, or None
        self.cc = None
        self.services = {}               # service id -> {event id: event}
        self.sections = 0

    def feed(self, data):
        self.buf += bytearray(data)
        n = len(self.buf) - len(self.buf) % 188
        i = 0
        while i + 188 <= n:
            if self.buf[i] != 0x47:                 # lost sync: find it again
                j = self.buf.find(b"\x47", i + 1, n)
                if j < 0:
                    i = n
                    break
                i = j
                continue
            self._packet(self.buf[i:i + 188])
            i += 188
        del self.buf[:i]

    def _packet(self, p):
        pid = ((p[1] & 0x1F) << 8) | p[2]
        if pid != EIT_PID:
            return
        afc = (p[3] >> 4) & 3
        if not afc & 1:
            return
        cc = p[3] & 0x0F
        if self.cc is not None and cc != (self.cc + 1) & 0x0F and cc != self.cc:
            self.section = None                     # a packet went missing
        self.cc = cc
        i = 4 + (1 + p[4] if afc == 3 else 0)
        payload = p[i:]
        if p[1] & 0x40:                             # a section starts here
            ptr = payload[0]
            if self.section is not None:
                self.section += payload[1:1 + ptr]
                self._done()
            self.section = bytearray(payload[1 + ptr:])
        elif self.section is not None:
            self.section += payload
        self._done()

    def _done(self):
        """Every complete section at the front of what is gathered."""
        while self.section is not None and len(self.section) >= 3:
            if self.section[0] == 0xFF:              # stuffing: the rest of the packet
                self.section = None
                return
            total = 3 + (((self.section[1] & 0x0F) << 8) | self.section[2])
            if len(self.section) < total:
                return
            got = events_of(bytes(self.section[:total]))
            if got:
                sid, events = got
                self.sections += 1
                for e in events:
                    self.services.setdefault(sid, {})[e["id"]] = e
            self.section = self.section[total:] or None

    def events(self, sid=None):
        """The events for one service (the lowest when sid is None or not
        found), in the shape guide.py uses."""
        if not self.services:
            return []
        if sid not in self.services:
            sid = min(self.services)
        return list(self.services[sid].values())
