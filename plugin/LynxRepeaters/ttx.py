# -*- coding: utf-8 -*-
"""LynxFax: Lynx's own teletext decoder (Justin, 10 Dec 2026).

The same on air and over SRT: on air the teletext PID comes from the
tuner's demux, over SRT from the stream itself (the box's stream players
pass nothing to the demux, so TuxTxt could never see it there). No Enigma2
imports, so it is tested here and is the model for the Apple TV app.

    d = Decoder(0x103)
    d.feed(ts_bytes)                    # any amount, any time, from any thread
    page = d.page(0x100)                # the latest copy, or None
    cells = layout(page.rows[1])        # 40 cells to draw

EBU teletext (ETS 300 706) in DVB (EN 300 472): PES packets (stream_id
0xBD), data_identifier 0x10 to 0x1F, data units 0x02/0x03 of 44 bytes; the
42 bytes of each line after the framing code are sent bit-reversed.
"""
from __future__ import absolute_import, division, print_function

import threading

REV = bytes(bytearray(int("{0:08b}".format(i)[::-1], 2) for i in range(256)))   # a table for translate(), Python 2 and 3
H84 = (0x15, 0x02, 0x49, 0x5E, 0x64, 0x73, 0x38, 0x2F,
       0xD0, 0xC7, 0x8C, 0x9B, 0xA1, 0xB6, 0xFD, 0xEA)


def _ham_table():
    """Hamming 8/4 decoding with single-bit correction: byte -> nibble or -1."""
    t = [-1] * 256
    for n, code in enumerate(H84):
        t[code] = n
        for b in range(8):
            v = code ^ (1 << b)
            if t[v] == -1:
                t[v] = n
    return t


UNHAM = _ham_table()


class Page(object):
    __slots__ = ("number", "subcode", "rows", "links", "header", "serial")

    def __init__(self, number, subcode):
        self.number, self.subcode = number, subcode
        self.rows = {}                  # 1..24 -> bytearray(40) of 7-bit codes
        self.links = None               # six page numbers, or None
        self.header = bytearray(b" " * 32)
        self.serial = 0                 # goes up each time the page is completed


class Decoder(object):
    """Teletext pages from a transport stream's teletext PID."""

    def __init__(self, pid):
        self.pid = pid
        self.lock = threading.Lock()
        self.pages = {}                 # number -> {subcode: Page}
        self.latest = {}                # number -> subcode received last
        self.building = {}              # magazine -> Page being received
        self.header = bytearray(b" " * 32)   # the latest header of any page: the clock
        self.serial = 0                 # goes up with every page completed
        self.packets = 0
        self.lines = 0
        self._pes = None
        self._cc = None

    # -- transport stream -----------------------------------------------------

    def feed(self, data):
        data = bytearray(data)
        for off in range(0, len(data) - 187, 188):
            p = data[off:off + 188]
            if p[0] != 0x47 or (((p[1] & 0x1F) << 8) | p[2]) != self.pid:
                continue
            self.packets += 1
            afc = (p[3] >> 4) & 3
            if not afc & 1:
                continue
            pos = 4 + (1 + p[4] if afc & 2 else 0)
            if pos >= 188:
                continue
            if p[1] & 0x40:
                if self._pes:
                    self._pes_done(self._pes)
                self._pes = bytearray(p[pos:])
            elif self._pes is not None:
                self._pes += p[pos:]
            if self._pes is not None and len(self._pes) >= 6:
                want = 6 + ((self._pes[4] << 8) | self._pes[5])
                if want > 6 and len(self._pes) >= want:
                    self._pes_done(self._pes[:want])
                    self._pes = None

    def _pes_done(self, pes):
        if len(pes) < 9 or pes[0] != 0 or pes[1] != 0 or pes[2] != 1 or pes[3] != 0xBD:
            return
        data = pes[9 + pes[8]:]
        if not data or not 0x10 <= data[0] <= 0x1F:
            return
        i = 1
        while i + 2 <= len(data):
            unit, n = data[i], data[i + 1]
            if unit in (0x02, 0x03) and n == 0x2C and i + 46 <= len(data):
                self.line(bytearray(data[i + 4:i + 46]).translate(REV))
            i += 2 + n

    # -- lines -------------------------------------------------------------------

    def line(self, b):
        """One 42-byte teletext line, in teletext bit order."""
        a, c = UNHAM[b[0]], UNHAM[b[1]]
        if a < 0 or c < 0:
            return
        self.lines += 1
        mag = (a & 7) or 8
        row = (a >> 3) | (c << 1)
        with self.lock:
            if row == 0:
                self._header(mag, b)
            elif row <= 24:
                pg = self.building.get(mag)
                if pg is not None:
                    pg.rows[row] = bytearray(x & 0x7F for x in b[2:42])
            elif row == 27:
                pg = self.building.get(mag)
                if pg is not None and UNHAM[b[2]] == 0:
                    pg.links = self._links(mag, b)

    def _header(self, mag, b):
        h = [UNHAM[x] for x in b[2:10]]
        if min(h) < 0:
            return
        units, tens = h[0], h[1]
        subcode = h[2] | ((h[3] & 7) << 4) | (h[4] << 8) | ((h[5] & 3) << 12)
        serial = h[7] & 1                 # C11: one magazine at a time
        text = bytearray(x & 0x7F for x in b[10:42])
        self.header = text
        # A header ends the page being received: every magazine's in serial
        # mode, its own magazine's in parallel mode.
        for m in (list(self.building) if serial else [mag]):
            done = self.building.pop(m, None)
            if done is not None:
                self._store(done)
        if units > 9 or tens > 9:
            return                        # a filler header (8FF): no page
        pg = Page(mag * 0x100 + tens * 16 + units, subcode)
        pg.header, pg.serial = text, 0
        self.building[mag] = pg

    def _links(self, mag, b):
        out = []
        for k in range(6):
            q = [UNHAM[x] for x in b[3 + 6 * k:9 + 6 * k]]
            if min(q) < 0:
                out.append(0x8FF)
                continue
            rel = ((q[3] >> 3) & 1) | (((q[5] >> 2) & 1) << 1) | (((q[5] >> 3) & 1) << 2)
            m = ((mag & 7) ^ rel) or 8
            out.append(m * 0x100 + q[1] * 16 + q[0])
        return out

    def _store(self, pg):
        if not pg.rows and pg.links is None:
            return
        self.serial += 1
        pg.serial = self.serial
        self.pages.setdefault(pg.number, {})[pg.subcode] = pg
        self.latest[pg.number] = pg.subcode

    # -- for the viewer ---------------------------------------------------------

    def page(self, number, subcode=None):
        with self.lock:
            subs = self.pages.get(number)
            if not subs:
                return None
            return subs.get(self.latest[number] if subcode is None else subcode)

    def subcodes(self, number):
        with self.lock:
            return sorted(self.pages.get(number, {}))

    def numbers(self):
        with self.lock:
            return sorted(self.pages)

    def clock(self):
        with self.lock:
            return bytearray(self.header)


# -- drawing -------------------------------------------------------------------

# The English national option (ETS 300 706 15.2): what the differing codes show.
ENGLISH = {0x23: u"£", 0x5B: u"←", 0x5C: u"½", 0x5D: u"→", 0x5E: u"↑",
           0x5F: u"#", 0x60: u"—", 0x7B: u"¼", 0x7C: u"‖", 0x7D: u"¾",
           0x7E: u"÷", 0x7F: u"■"}

# The eight teletext colours, as 0xRRGGBB.
COLOURS = (0x000000, 0xFF0000, 0x00FF00, 0xFFFF00, 0x0000FF, 0xFF00FF, 0x00FFFF, 0xFFFFFF)


class Cell(object):
    __slots__ = ("ch", "fg", "bg", "mosaic", "separated", "double", "flash")

    def __init__(self, ch, fg, bg, mosaic=None, separated=False, double=False, flash=False):
        self.ch, self.fg, self.bg = ch, fg, bg
        self.mosaic, self.separated, self.double = mosaic, separated, double
        self.flash = flash

    def __repr__(self):
        return "Cell(%r, %d, %d%s)" % (self.ch, self.fg, self.bg,
                                       ", mosaic %d" % self.mosaic if self.mosaic is not None else "")


def layout(codes):
    """One row's 40 codes to 40 cells: level 1 spacing attributes. A
    mosaic cell has its six blocks as bits 0 to 5 (top left, top right,
    middle left, middle right, bottom left, bottom right)."""
    fg, bg = 7, 0
    mosaic = separated = double = hold = flash = False
    held = None
    out = []
    for c in bytearray(codes)[:40]:
        c &= 0x7F
        if c < 0x20:
            # Set-at: before this cell is shown.
            if c == 0x09:                   # steady
                flash = False
            elif c == 0x0C:
                double, held = False, None
            elif c == 0x19:
                separated = False
            elif c == 0x1A:
                separated = True
            elif c == 0x1C:
                bg = 0
            elif c == 0x1D:
                bg = fg
            elif c == 0x1E:
                hold = True
            if hold and mosaic and held is not None:
                out.append(Cell(u" ", fg, bg, held[0], held[1], double, flash))
            else:
                out.append(Cell(u" ", fg, bg, None, False, double))
            # Set-after: from the next cell.
            if c == 0x08:                   # flash
                flash = True
            elif 0x01 <= c <= 0x07:
                fg, mosaic, held = c, False, None
            elif 0x11 <= c <= 0x17:
                fg, mosaic = c - 0x10, True
            elif c == 0x0D:
                double, held = True, None
            elif c == 0x1F:
                hold = False
            continue
        if mosaic and (c < 0x40 or c >= 0x60):
            bits = (c & 0x1F) | ((c & 0x40) >> 1)
            held = (bits, separated)
            out.append(Cell(u" ", fg, bg, bits, separated, double, flash))
        else:
            out.append(Cell(ENGLISH.get(c, chr(c) if c >= 0x20 else u" "), fg, bg, None, False, double,
                            flash and c != 0x20))
    while len(out) < 40:
        out.append(Cell(u" ", 7, 0))
    return out


def has_double(cells):
    return any(c.double for c in cells)


def page_text(page):
    """A page as plain text, row by row: for logs and tests."""
    return "\n".join("%2d %s" % (r, "".join(c.ch for c in layout(page.rows[r])))
                     for r in sorted(page.rows))
