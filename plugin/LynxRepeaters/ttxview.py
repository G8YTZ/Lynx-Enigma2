# -*- coding: utf-8 -*-
"""LynxFax: Lynx's own teletext viewer (Justin, 10 Dec 2026).

The same on air and over SRT, by Justin's choice: on air the teletext PID is
read from the tuner's demux, over SRT from the stream itself (a second
connection to the hub, only while the viewer is open). The box's own
TuxTxt is not used: over SRT it never sees the pages (the stream players
bypass the demux), and one viewer looks and behaves the same everywhere.

Keys: digits enter a page; red, green, yellow, blue follow the page's
Fastext links; OK the index link (else 100); up/down the next and previous
page received; left/right the subpages; EXIT or TEXT close.
"""
from __future__ import absolute_import, division, print_function

import os
import threading
import time

from enigma import eTimer, gFont, RT_HALIGN_CENTER, RT_VALIGN_CENTER

from Components.ActionMap import ActionMap
from Screens.Screen import Screen

from . import sound, srt, ttx
from .log import log
from .screens import _factor, _scale

COLS, ROWS = 40, 25
# A teletext page is 4:3: 40 cells of 32 x 40 px at 1920x1080 make a 1280 x
# 1000 page in the middle of the screen, as a 4:3 set showed it.
CELL_W, CELL_H = 32, 40                 # at 1920x1080; the screen scales
VIEW_X, VIEW_Y = (1920 - COLS * CELL_W) // 2, (1080 - ROWS * CELL_H) // 2

# Bedstead, the SAA5050 (MODE 7) font, public domain (fonts/README.md):
# Extended for normal height (30 px wide at 40 px), Extra Condensed for
# double height (30 px wide at 80 px). The skin's font if they will not load.
FONT_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fonts")
_fonts = []


def fonts():
    """(normal font name, size, double font name, size) at 1080p, Bedstead
    when it is there and loads, else the skin's Regular."""
    if not _fonts:
        names = ("Regular", 34, "Regular", 58)
        try:
            from enigma import addFont
            a = os.path.join(FONT_DIR, "bedstead-extended.otf")
            b = os.path.join(FONT_DIR, "bedstead-extra-condensed.otf")
            if os.path.exists(a) and os.path.exists(b):
                addFont(a, "LynxFax", 100, False)
                addFont(b, "LynxFaxTall", 100, False)
                names = ("LynxFax", 40, "LynxFaxTall", 80)
        except Exception as e:
            log("LynxFax: Bedstead font not loaded (%s); using the skin's" % e)
        log("LynxFax: font %s" % names[0])
        _fonts.extend(names)
    return _fonts
TICK_MS = 250
NO_DATA_S = 15                           # nothing on the PID this long: say so


# -- where the teletext comes from ----------------------------------------------

class DemuxSource(object):
    """On air: the teletext PID straight from the tuner's demux, as Lynx's
    PPM reads the sound."""

    def __init__(self, adapter, demux, pid):
        self.adapter, self.demux, self.pid = adapter, demux, pid
        self.decoder = ttx.Decoder(pid)
        self.running = False
        self.error = None

    def describe(self):
        return "demux %d/%d PID %d" % (self.adapter, self.demux, self.pid)

    def start(self):
        self.running = True
        t = threading.Thread(target=self._run)
        t.daemon = True
        t.start()

    def _run(self):
        import fcntl
        import select
        from .ppm import DMX_SET_BUFFER_SIZE, DMX_SET_PES_FILTER, DMX_START, DMX_STOP, pes_filter
        path = "/dev/dvb/adapter%d/demux%d" % (self.adapter, self.demux)
        try:
            fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        except (IOError, OSError) as e:
            self.error = "cannot open %s: %s" % (path, e)
            log("LynxFax: " + self.error)
            return
        try:
            try:
                fcntl.ioctl(fd, DMX_SET_BUFFER_SIZE, 64 * 1024)
            except (IOError, OSError):
                pass
            fcntl.ioctl(fd, DMX_SET_PES_FILTER, pes_filter(self.pid))
            fcntl.ioctl(fd, DMX_START)
            while self.running:
                if not select.select([fd], [], [], 0.5)[0]:
                    continue
                try:
                    data = os.read(fd, 188 * 64)
                except (IOError, OSError) as e:
                    if e.errno in (11, 75):          # EAGAIN, EOVERFLOW: carry on
                        continue
                    raise
                if data:
                    self.decoder.feed(data)
            try:
                fcntl.ioctl(fd, DMX_STOP)
            except (IOError, OSError):
                pass
        except (IOError, OSError) as e:
            self.error = "demux: %s" % e
            log("LynxFax: " + self.error)
        finally:
            os.close(fd)

    def stop(self):
        self.running = False


class SrtSource(object):
    """Over SRT: the stream itself, on a second connection to the hub for
    as long as the viewer is open."""

    def __init__(self, sp, pid, on_pid=None):
        """pid None: found from the stream's own PMT as it arrives (the
        bar's knowledge of the stream can be half an hour old: GB3OO, 10
        Dec 2026, LynxFax switched on after Lynx last read the stream);
        on_pid(pid) is told when it is."""
        self.sp, self.pid, self.on_pid = sp, pid, on_pid
        self.decoder = ttx.Decoder(pid)
        self.scanner = sound.Scanner()            # the PID if unknown, and the initial page
        self.first = None
        self.scan_until = time.time() + 20
        self.running = False
        self.error = None

    def describe(self):
        return "SRT %s:%d %s PID %s" % (self.sp[0], self.sp[1], self.sp[2],
                                        self.pid if self.pid else "(looking)")

    def _feed(self, data):
        if self.pid is None or (self.first is None and time.time() < self.scan_until):
            self.scanner.feed(data)
            for prog in sorted(self.scanner.found):
                if self.scanner.found[prog].get("teletext_page"):
                    self.first = self.scanner.found[prog]["teletext_page"]
                    break
        if self.pid is None:
            for prog in sorted(self.scanner.found):
                pid = self.scanner.found[prog].get("teletext")
                if pid:
                    self.pid = self.decoder.pid = pid
                    log("LynxFax: teletext PID %d found in the stream" % pid)
                    if self.on_pid:
                        try:
                            self.on_pid(pid)
                        except Exception as e:
                            log("LynxFax: %s" % e)
                    break
        self.decoder.feed(data)

    def start(self):
        self.running = True
        t = threading.Thread(target=self._run)
        t.daemon = True
        t.start()

    def _run(self):
        while self.running:
            try:
                ok = srt.read(self.sp, 6 * 3600, self._feed, lambda: not self.running)
            except Exception as e:
                ok = False
                self.error = "SRT: %s" % e
                log("LynxFax: " + self.error)
            if self.running:
                if not ok:
                    self.error = "no answer from the SRT stream"
                    log("LynxFax: %s (%s); again in 3 s" % (self.error, self.describe()))
                time.sleep(3)                         # dropped: join again

    def stop(self):
        self.running = False


# -- the viewer ----------------------------------------------------------------------

class LynxFax(Screen):
    skin = _scale("""
<screen name="LynxFax" position="0,0" size="1920,1080" backgroundColor="#00000000" flags="wfNoBorder">
  <widget source="canvas" render="Canvas" position="%d,%d" size="%d,%d"/>
</screen>""" % (VIEW_X, VIEW_Y, COLS * CELL_W, ROWS * CELL_H))

    def __init__(self, session, source, first=None):
        """first: the stream's initial page (its PMT's teletext descriptor:
        a set opens there, so a Christmas card can greet the viewer), else
        100; over SRT it may arrive with the stream."""
        Screen.__init__(self, session)
        from Components.Sources.CanvasSource import CanvasSource
        self["canvas"] = CanvasSource()
        self.source = source
        self.decoder = source.decoder
        self.page_no, self.sub = first or 0x100, None
        self.first_given, self.seen_first = bool(first), None
        log("LynxFax: first page %X%s" % (self.page_no, "" if first else " (none known yet)"))
        self.moved = False                        # a key has chosen a page
        self.flashing, self.flash_tick = [], 0
        self.entry = ""
        self.drawn = None                         # (page, subcode, serial) on screen
        self.waiting_since = time.time()
        self.opened = time.time()
        self.last_clock = None
        self.message = None
        f = _factor()
        self.cw, self.ch = CELL_W * f, CELL_H * f
        n1, s1, n2, s2 = fonts()
        self.font = gFont(n1, int(round(s1 * f)))
        self.font2 = gFont(n2, int(round(s2 * f)))
        digits = dict((str(n), (lambda n=n: self.digit(n))) for n in range(10))
        acts = {"cancel": self.close, "ok": lambda: self.link(4, 0x100),
                "red": lambda: self.link(0), "green": lambda: self.link(1),
                "yellow": lambda: self.link(2), "blue": lambda: self.link(3),
                "up": lambda: self.step(1), "down": lambda: self.step(-1),
                "left": lambda: self.subpage(-1), "right": lambda: self.subpage(1),
                "startTeletext": self.close,
                "showTv": self.close}             # TV: back to the programme (Justin, 23 Dec 2026)
        acts.update(digits)
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "NumberActions",
                                     "DirectionActions", "InfobarTeletextActions", "InfobarActions"], acts, -2)
        self.timer = eTimer()
        try:
            self._tc = self.timer.timeout.connect(self.tick)
        except AttributeError:
            self.timer.callback.append(self.tick)
        self.onLayoutFinish.append(self._begin)
        self.onClose.append(self._end)
        log("LynxFax: opened, %s" % source.describe())

    def _begin(self):
        self.source.start()
        self.draw_all()
        self.timer.start(TICK_MS, False)

    def _end(self):
        self.timer.stop()
        self.source.stop()
        d = self.decoder
        log("LynxFax: closed after %d s: %d packets, %d lines, pages %s" % (
            time.time() - self.opened, d.packets, d.lines, " ".join("%X" % n for n in d.numbers())))

    # -- keys --

    def digit(self, n):
        if not self.entry and n == 0:
            return
        self.entry += str(n)
        if len(self.entry) == 3:
            v = int(self.entry, 16)
            self.entry = ""
            if 0x100 <= v <= 0x8FF and (v & 0xFF) <= 0x99:
                self.goto(v)
        self.draw_header()

    def link(self, k, default=None):
        pg = self.decoder.page(self.page_no, self.sub)
        to = pg.links[k] if pg is not None and pg.links else default
        if to is not None and (to & 0xFF) != 0xFF:
            self.goto(to)

    def step(self, by):
        nums = self.decoder.numbers()
        if not nums:
            return
        if self.page_no in nums:
            i = (nums.index(self.page_no) + by) % len(nums)
        else:
            later = [n for n in nums if n > self.page_no]
            i = nums.index(later[0]) if by > 0 and later else (len(nums) - 1 if by < 0 else 0)
        self.goto(nums[i])

    def subpage(self, by):
        subs = self.decoder.subcodes(self.page_no)
        if len(subs) < 2:
            return
        cur = self.sub if self.sub in subs else subs[-1]
        self.sub = subs[(subs.index(cur) + by) % len(subs)]
        self.drawn = None

    def goto(self, number, by_key=True):
        self.moved = self.moved or by_key
        self.page_no, self.sub, self.entry = number, None, ""
        self.drawn, self.waiting_since, self.message = None, time.time(), None
        self.draw_all()

    # -- drawing --

    def tick(self):
        d = self.decoder
        first = getattr(self.source, "first", None)
        if first and first != self.seen_first:
            self.seen_first = first
            log("LynxFax: the stream's first page is %X" % first)
            # Only when the viewer did not already know one: a copy of the
            # PMT kept along the way can be older than the transmitter's
            # (GB3OO, 10 Dec 2026: 150 at opening, then 100 from the stream).
            if not self.first_given and not self.moved and not self.entry and self.page_no != first:
                self.goto(first, by_key=False)
        self._flash()
        pg = d.page(self.page_no, self.sub)
        if pg is not None:
            key = (pg.number, pg.subcode, pg.serial)
            if key != self.drawn and (self.drawn is None or self._changed(pg)):
                self.draw_all(pg)
            self.drawn = key
        else:
            msg = None
            if getattr(self.source, "pid", 1) is None and time.time() - self.opened > NO_DATA_S:
                msg = "No teletext in this stream" + (": " + self.source.error if self.source.error else "")
            elif d.packets == 0 and time.time() - self.opened > NO_DATA_S:
                msg = "No teletext arriving" + (": " + self.source.error if self.source.error else "")
            elif time.time() - self.waiting_since > 20:
                msg = "Page %X not found" % self.page_no
            if msg != self.message:
                self.message = msg
                self.draw_all()
        clock = bytes(d.clock())
        if clock != self.last_clock:
            self.draw_header()

    def _changed(self, pg):
        """Redraw only when what is on the page changed, not every time it
        comes round again."""
        old = getattr(self, "drawn_rows", None)
        new = (dict((r, bytes(v)) for r, v in pg.rows.items()), tuple(pg.links or ()))
        if new == old:
            return False
        self.drawn_rows = new
        return True

    def draw_all(self, pg=None):
        c = self["canvas"]
        c.clear()
        c.fill(0, 0, int(COLS * self.cw), int(ROWS * self.ch), 0x000000)
        pg = pg or self.decoder.page(self.page_no, self.sub)
        self.flashing = []
        if pg is not None:
            self.drawn_rows = (dict((r, bytes(v)) for r, v in pg.rows.items()), tuple(pg.links or ()))
            skip = set()
            for r in range(1, 25):
                if r in skip:
                    continue
                cells = ttx.layout(pg.rows.get(r, b" " * 40))
                if ttx.has_double(cells) and r < 23:
                    skip.add(r + 1)
                self._row(r, cells)
        elif self.message:
            self._text_row(12, self.message, 3)
        else:
            self._text_row(12, "Waiting for page %X..." % self.page_no, 7)
        self.last_clock = None
        self.draw_header(flush=False)
        c.flush()

    def draw_header(self, flush=True):
        """Row 0: the page asked for (or being typed) in green, then the
        latest header from the stream: the service name and the clock."""
        clock = bytes(self.decoder.clock())
        self.last_clock = clock
        want = (self.entry + "--")[:3] if self.entry else "%X" % self.page_no
        found = self.decoder.page(self.page_no, self.sub) is not None
        head = bytearray([0x02 if found else 0x03]) + bytearray(("P" + want).encode("ascii"))
        head = (head + bytearray(b"   "))[:8] + bytearray(clock)[:32]
        self._row(0, ttx.layout(head))
        if flush:
            self["canvas"].flush()

    def _text_row(self, r, text, fg):
        codes = bytearray([fg]) + bytearray(text.encode("ascii", "replace"))
        self._row(r, ttx.layout(codes[:40]))

    def _row(self, r, cells):
        c = self["canvas"]
        cw, chh = self.cw, self.ch
        y = r * chh
        # In a double-height row every cell's background covers both rows,
        # as on a television; only the double-height characters are tall.
        tall = ttx.has_double(cells) and 0 < r < 23
        for i, cell in enumerate(cells):
            x = i * cw
            h = chh * 2 if tall else chh
            self._cell(x, y, h, cell, True)
            if cell.flash:
                self.flashing.append((x, y, h, cell))

    def _cell(self, x, y, h, cell, show):
        c = self["canvas"]
        cw, chh = self.cw, self.ch
        bg = ttx.COLOURS[cell.bg]
        fg = ttx.COLOURS[cell.fg]
        c.fill(int(x), int(y), int(cw + 0.99), int(h + 0.99), bg)
        if not show:
            return
        if cell.mosaic is not None:
            self._mosaic(x, y, cw, h if cell.double else chh, cell.mosaic, cell.separated, fg)
        elif cell.ch != u" ":
            th = h if cell.double else chh
            c.writeText(int(x), int(y), int(cw + 0.99), int(th), fg, bg,
                        self.font2 if cell.double else self.font,
                        cell.ch.encode("utf-8") if str is bytes else cell.ch,
                        RT_HALIGN_CENTER | RT_VALIGN_CENTER)

    def _flash(self):
        """Flashing cells: shown for three ticks, hidden for one (about a
        second each time round, as a set of the day flashed)."""
        self.flash_tick = (self.flash_tick + 1) % 4
        if not self.flashing or self.flash_tick not in (0, 3):
            return
        show = self.flash_tick != 3
        for x, y, h, cell in self.flashing:
            self._cell(x, y, h, cell, show)
        self["canvas"].flush()

    def _mosaic(self, x, y, w, h, bits, separated, fg):
        c = self["canvas"]
        bw, bh = w / 2.0, h / 3.0
        gap = max(1, int(w / 12)) if separated else 0
        for k in range(6):
            if bits & (1 << k):
                bx = x + (k & 1) * bw
                by = y + (k >> 1) * bh
                c.fill(int(bx) + gap, int(by) + gap, int(bw + 0.99) - gap, int(bh + 0.99) - gap, fg)
