# Lynx-Enigma2: keep the BATC live stream list up to date.
#
# Copyright (C) 2026 Justin Cockett, G8YTZ
#
# This program is free software; you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation; either version 2 of the License, or (at your option)
# any later version. See LICENSE.
"""Fetches the BATC list an hour after the last fetch, starting a minute
after boot. The network call runs in a worker thread so the GUI never
waits on it; writing the channel list and reloading it happen back on
Enigma2's own thread. If BATC cannot be reached the last list stays."""
from __future__ import absolute_import, division, print_function

from .log import log

import os
import re
import subprocess
import threading
import time

from . import eit, guide, remote, sound, srt, streams
from .tuning import _timer

FIRST_DELAY_MS = 60 * 1000
POLL_MS = 1000


# A box with no battery-backed clock starts at its image's build date after
# a power cut, and a repeater-only box never sees satellite time. HTTPS to
# BATC fails until the clock is right, so set it once if it is plainly wrong.
SANE_YEAR = 2025
NTP_SERVER = "pool.ntp.org"
NTPDATE = ("/usr/sbin/ntpdate", "/usr/bin/ntpdate", "/sbin/ntpdate")


def fix_clock():
    if time.localtime().tm_year >= SANE_YEAR:
        return False
    for exe in NTPDATE:
        if os.path.exists(exe):
            try:
                rc = subprocess.call([exe, "-b", NTP_SERVER])
                log("clock was wrong; %s gave %d, now %s" % (exe, rc, time.ctime()))
                return rc == 0
            except Exception as e:
                log("clock: %s" % e)
    return False


class StreamSync(object):
    instance = None

    def __init__(self):
        StreamSync.instance = self
        self.streams, self.fetched = streams.load()
        self.listeners = []            # called with no arguments after an update
        self._result = None
        self._worker = None
        self.last_error = None         # why the last check failed, or None
        self.timer, self._tc = _timer(self.due)
        self.poll, self._pc = _timer(self._check)

    @staticmethod
    def player():
        try:
            from .screens import cfg
            return cfg.player.value
        except Exception:
            return "auto"

    def rewrite_bouquet(self):
        """After the player setting changes: same streams, new service type."""
        try:
            if streams.write_bouquet(self.streams, stype=streams.player_type(self.player())):
                from enigma import eDVBDB
                eDVBDB.getInstance().reloadBouquets()
        except Exception as e:
            log("BATC channel list: %s" % e)

    def start(self, delay_ms=FIRST_DELAY_MS):
        self.timer.start(delay_ms, True)

    def stale(self):
        age = time.time() - self.fetched
        return age < 0 or age > streams.MAX_AGE_S      # from the "future": the clock is wrong

    def due(self):
        """Fetch now if the list is an hour old; check again in an hour."""
        if self.stale():
            self.refresh()
        self.timer.start(streams.MAX_AGE_S * 1000, True)

    def refresh(self):
        if self._worker and self._worker.is_alive():
            return
        self._result = None
        self._worker = threading.Thread(target=self._fetch)
        self._worker.daemon = True
        self._worker.start()
        self.poll.start(POLL_MS, True)

    def _fetch(self):                  # worker thread: no Enigma2 calls here
        fix_clock()
        try:
            self._result = ("ok", streams.fetch())
        except Exception as e:
            self._result = ("error", e)

    def _check(self):                  # Enigma2's thread
        if self._result is None:
            self.poll.start(POLL_MS, True)
            return
        kind, value = self._result
        self._result = None
        if kind == "error":
            log("BATC stream list: %s" % value)
            self.last_error = str(value) or value.__class__.__name__
            self._tell()
            return
        self.last_error = None
        self.streams, self.fetched = value, time.time()
        log("BATC stream list: %d live, %d in all" % (len(streams.live_only(value)), len(value)))
        try:
            streams.save(value)
            if streams.write_bouquet(value, stype=streams.player_type(self.player())):
                from enigma import eDVBDB
                eDVBDB.getInstance().reloadBouquets()
        except Exception as e:
            log("BATC channel list: %s" % e)
        self._tell()

    def _tell(self):
        for fn in list(self.listeners):
            try:
                fn()
            except Exception as e:
                log("stream listener: %s" % e)


def get():
    return StreamSync.instance or StreamSync()


def get_srt_guide():
    return SrtGuide.instance or SrtGuide()


def _whole(sp, sid):
    """The repeater's whole stream (gb3jt) for one programme's (gb3jt-2)."""
    return (sp[0], sp[1], re.sub(r"-\d+$", "", sp[2])) if sp and sid else sp


class SrtGuide(object):
    """The programme guide of the repeaters' SRT streams, read by Lynx
    itself: Enigma2 reads EIT on air only (Justin, 6 Dec 2026: "No guide, a
    BATC stream carries none" on SRT).

    Reading takes a second connection to the hub for up to FIRST_S (Lynx-Tx's
    eitinject sends the week's schedule every 10 to 30 s), and a second
    connection while a stream plays made its sound glitch for those 20 s or
    so (Justin, 6 Dec 2026). So the guides are read ahead, while nothing
    plays over SRT: each live SRT stream after each SRT check (when the list
    opens, and every 30 minutes), one at a time. While a stream plays, Lynx
    reads only if it has no guide for it yet, once; now and next move on
    with the clock from the schedule already read.

    It reads the repeater's whole stream (gb3jt), not the programme being
    watched (gb3jt-2): that carries every programme's guide, so left/right
    shows the next one's at once. If the whole stream is not at the hub, the
    programme's own stream instead."""
    instance = None
    FIRST_S = 35
    QUIET_S = 12               # stop once nothing new has come for this long
    FRESH_S = 25 * 60          # a guide read this recently is not read ahead again
    SHORT_S = 8                # a now-and-next read
    SHORT_QUIET_S = 3
    KEEP_BYTES = 400000        # the start of each read, for ffmpeg to say how many channels AAC decodes to
    STALE_GAP_S = 15           # not more often than this

    def __init__(self):
        SrtGuide.instance = self
        self.sp = None                 # (host, port, name) being watched, or None
        self.src = None                # what is read for it: the whole stream, or sp
        self.sid = None                # service id wanted (programme number)
        self.guides = {}               # read sp -> {service id: {event id: event}}
        self.read_at = {}              # read sp -> when last read
        self.sounds = {}               # read sp -> {service id: {"codec", "channels"}}
        self.ahead = []                # streams to read ahead while nothing plays over SRT
        self.stale_at = 0              # the last now-and-next read (keep_up)
        self.tried = False             # a read of src has finished
        self.reading = None            # the sp being read, or None
        self._result = None
        self._worker = None
        self.poll, self._pc = _timer(self._check)

    def want(self, stream):
        """Follow this stream's guide (a stream dict from srt.stream()), or
        stop with None or a stream that is not SRT."""
        sp = None
        if stream and stream.get("srt"):
            sp = srt.spec({"srt": _parts(stream.get("url", ""))})
        sid = stream.get("programme") if sp else None
        if sp == self.sp and sid == self.sid:
            return
        whole = _whole(sp, sid)
        same = sp and (whole == self.src or sp == self.src)
        self.sp, self.sid = sp, sid
        if same:
            return                         # another programme of the same stream: already read
        self.src = whole
        if not sp:
            self._read_ahead()             # nothing over SRT now: carry on reading ahead
            return
        self.tried = whole in self.guides
        log("SRT guide: following %s via %s%s" % (sp[2], whole[2], " (read ahead)" if self.tried else ""))
        if not self.tried and self.reading != whole:
            self._start(whole, self.FIRST_S)

    def prefetch(self, streams):
        """After an SRT check: read the guides of these live streams ahead,
        one at a time, while nothing plays over SRT."""
        now = time.time()
        for st in streams:
            sp = srt.spec({"srt": _parts(st.get("url", ""))})
            src = _whole(sp, st.get("programme"))
            if src and now - self.read_at.get(src, 0) > self.FRESH_S and src not in self.ahead:
                self.ahead.append(src)
        self._read_ahead()

    def _read_ahead(self):
        if self.sp or self.reading or not self.ahead:
            return
        self._start(self.ahead.pop(0), self.FIRST_S)

    @property
    def events(self):
        services = self.guides.get(self.src) or {}
        if not services:
            return []
        if self.sid is None:
            sid = min(services)
        elif self.sid in services:
            sid = self.sid
        else:
            return []                      # this programme sends no guide
        return list(services[sid].values())

    def keep_up(self, now=None):
        """Each second while watching: if this programme's guide has run out
        (programme 2's carousel sends now and next only, a still every 30 to
        60 s), a short read for the new now and next. A programme that never
        sent a guide is never read for. The carousel has no sound, so the
        read cannot be heard; a full schedule (programme 1) never runs out."""
        services = self.guides.get(self.src) or {}
        if not self.sp or self.reading or not services:
            return
        if self.sid is not None and self.sid not in services:
            return
        now = now or time.time()
        if any(e["begin"] <= now for e in self.now_events(now)):
            return                         # something is on now: nothing to fetch
        if time.time() - self.stale_at < self.STALE_GAP_S:
            return
        self.stale_at = time.time()
        self._start(self.src, self.SHORT_S, self.SHORT_QUIET_S)

    def sound_info(self):
        """{"codec", "channels"} of the watched programme's sound as last
        read from the stream, or {}."""
        found = self.sounds.get(self.src) or {}
        if not found:
            return {}
        if self.sid is None or (self.sid not in found and len(found) == 1):
            # One programme in the stream: it is the one watched, whatever
            # its number (GB3UV's is not 1: no badge details, 20 Dec 2026).
            return found[min(found)]
        return found.get(self.sid, {})

    def note_teletext(self, pid):
        """The LynxFax viewer found teletext in the stream being followed
        (it reads the stream itself): kept with what the guide reads found,
        so the bar's badge shows without waiting for the next read."""
        found = self.sounds.setdefault(self.src, {}) if self.src else None
        if found is None:
            return
        if not found:
            found[self.sid or 1] = {}
        for v in found.values():
            v["teletext"] = pid

    def following(self):
        return self.sp is not None

    def now_events(self, now=None):
        return guide.tidy(self.events, int(now or time.time()))

    def _start(self, src, seconds, quiet=None):
        if self._worker and self._worker.is_alive():
            return                         # one read at a time; _check starts the next
        self._result = None
        self.reading = src
        self._worker = threading.Thread(target=self._read, args=(src, seconds, quiet or self.QUIET_S))
        self._worker.daemon = True
        self._worker.start()
        self.poll.start(POLL_MS, True)

    def _read(self, src, seconds, quiet=None):   # worker thread: no Enigma2 calls here
        quiet = quiet or self.QUIET_S
        r = eit.Reader()
        sc = sound.Scanner()               # the sound badge's codec and channels, while we are here
        kept = bytearray()                 # the start of the stream, for ffmpeg (HE-AAC v2)
        mark = [time.time(), 0]

        def enough():
            n = sum(len(v) for v in r.services.values())
            if n != mark[1]:
                mark[0], mark[1] = time.time(), n
            return n and time.time() - mark[0] > quiet
        try:
            def feed(data):
                r.feed(data)
                sc.feed(data)
                if len(kept) < self.KEEP_BYTES:
                    kept.extend(data)
            ok = srt.read(src, seconds, feed, enough)
        except Exception as e:
            log("SRT guide: %s" % e)
            ok = False
        # HE-AAC v2 says mono in its header (Peter's 70 cm 720p read "AAC 1.0"
        # over SRT, 20 Dec 2026): ask ffmpeg what it decodes.
        try:
            if any(v.get("codec") == "AAC" and v.get("channels") == "1.0" for v in sc.found.values()):
                n = sound.probe_channels(kept)
                log("SRT guide: AAC 1.0 in the header, ffmpeg decodes %s channel(s)" % (n or "?"))
                for k in list(sc.found):
                    sc.found[k] = sound.decoded_fix(sc.found[k], n)
        except Exception as e:             # never lose the read over it
            log("SRT guide: channel check failed: %s" % e)
        self._result = (src, ok, r.services, r.sections, sc.found)

    def _check(self):                      # Enigma2's thread
        if self._result is None:
            self.poll.start(POLL_MS, True)
            return
        src, ok, services, sections, sounds = self._result
        if sounds:
            self.sounds[src] = dict((k, dict(v)) for k, v in sounds.items())
        self._result, self.reading = None, None
        if ok:
            self.read_at[src] = time.time()
        if services:
            kept = self.guides.setdefault(src, {})
            for sid, evs in services.items():
                kept.setdefault(sid, {}).update(evs)
        log("SRT guide: %s: %s from %d sections%s" % (
            src[2], ", ".join("service %d %d events" % (k, len(v))
                              for k, v in sorted((self.guides.get(src) or {}).items())) or "nothing",
            sections, "" if ok else " (no connection)"))
        if src == self.src:
            if not ok and self.sp and src != self.sp and not self.guides.get(src):
                # No whole stream at the hub: read the programme's own.
                log("SRT guide: no %s at the hub; reading %s" % (src[2], self.sp[2]))
                self.src = self.sp
                self._start(self.sp, self.FIRST_S)
                return
            self.tried = True
        if self.sp and self.src not in self.guides and not self.tried and self.reading is None:
            self._start(self.src, self.FIRST_S)   # began watching during a read ahead
            return
        self._read_ahead()


def _parts(url):
    """srt://host:port?streamid=read:name back into the list's fields."""
    try:
        rest = url.split("://", 1)[1]
        hp, q = rest.split("?", 1)
        host, port = hp.rsplit(":", 1)
        name = q.split("streamid=", 1)[1].split("&")[0]
        if name.startswith("read:"):
            name = name[5:]
        return {"host": host, "port": int(port), "name": name}
    except (IndexError, ValueError):
        return {}


def get_srt():
    from .repeaters import load
    return SrtWatch.instance or SrtWatch(load())


class SrtWatch(object):
    """Which repeaters' SRT streams are live: each listed SRT stream tried
    in a worker thread (a second or so when live, up to PROBE_S when not)
    every SRT_PERIOD_S, and when the list opens if the last try is a minute
    old. Each try is a brief viewer at the hub, so not more often than that."""
    instance = None
    SRT_PERIOD_S = 1800             # Justin, 6 Dec 2026: every 30 minutes
    FRESH_S = 60

    def __init__(self, repeaters):
        SrtWatch.instance = self
        self.repeaters = [r for r in repeaters if srt.spec(r)]
        self.live = {}                 # callsign -> stream
        self.misses = {}               # callsign -> checks in a row it was not found
        self.checked = 0
        self.hub = None                # the remote receivers' hub, (host, port), or None
        self.receivers = []            # its receivers, as remote.parse() gives them
        self.hub_misses = 0            # checks in a row it gave no list
        self.hub_ok = None             # did the last check get its list? None: not asked yet
        self._hub_result = None
        self.listeners = []
        self._result = None
        self._worker = None
        self.timer, self._tc = _timer(self.due)
        self.poll, self._pc = _timer(self._check)

    def start(self, delay_ms=30 * 1000):
        if self.repeaters:
            self.timer.start(delay_ms, True)

    def follow_hub(self, hub):
        """The remote receivers' hub to ask from now on, or None. True if it
        changed (what the last one said is dropped)."""
        if hub == self.hub:
            return False
        self.hub, self.receivers, self.hub_misses, self.hub_ok = hub, [], 0, None
        self.checked = 0
        return True

    def due(self):
        self.refresh()
        self.timer.start(self.SRT_PERIOD_S * 1000, True)

    def fresh(self):
        return 0 <= time.time() - self.checked < self.FRESH_S

    def refresh(self):
        if not self.repeaters or (self._worker and self._worker.is_alive()):
            return
        self._result = None
        self._worker = threading.Thread(target=self._probe)
        self._worker.daemon = True
        self._worker.start()
        self.poll.start(POLL_MS, True)

    def _probe(self):                  # worker thread: no Enigma2 calls here
        if not srt._ext_srt and not srt.exteplayer3_has_srt():
            log("SRT: this box's exteplayer3 cannot open SRT (Protocol not found); "
                "SRT streams use gstplayer")
        # The remote receivers: their hub says which are live, with no video.
        hub = self.hub
        self._hub_result = None
        if hub:
            try:
                self._hub_result = (hub, remote.fetch(hub))
            except Exception as e:
                log("remote receivers: %s" % e)
                self._hub_result = (hub, None)
        try:
            live = srt.live_streams(self.repeaters)
        except Exception as e:
            log("SRT check: %s" % e)
            live = {}
        self._result = live            # last: _check takes both once this is set

    def _check(self):                  # Enigma2's thread
        if self._result is None:
            self.poll.start(POLL_MS, True)
            return
        was = sorted(self.live)
        found, self._result, self.checked = self._result, None, time.time()
        # One missed check is not enough to drop a stream that was live: a
        # lost packet or a slow answer would flip yellow back to BATC for five
        # minutes. Keep it, and look again in half a minute.
        live, again = dict(found), False
        for call, s in self.live.items():
            if call in found:
                continue
            self.misses[call] = self.misses.get(call, 0) + 1
            if self.misses[call] < 2:
                live[call], again = s, True
        for call in found:
            self.misses.pop(call, None)
        self.live = live
        again = self._hub_check() or again
        if again:
            self.timer.start(30 * 1000, True)
        if sorted(self.live) != was:
            log("SRT live: %s" % (", ".join(sorted(self.live)) or "none"))
        try:
            get_srt_guide().prefetch(list(self.live.values()))
        except Exception as e:
            log("SRT guide read ahead: %s" % e)
        for fn in list(self.listeners):
            try:
                fn()
            except Exception as e:
                log("SRT listener: %s" % e)

    def _hub_check(self):
        """Take the hub's answer. One miss keeps the last list, as for a
        stream; from the second, its receivers stay listed but none is live.
        True to ask again in half a minute."""
        answer, self._hub_result = self._hub_result, None
        if not answer or answer[0] != self.hub:
            return bool(self.hub)          # a new hub set during the check: ask it next
        found = answer[1]
        if found is None:
            self.hub_misses += 1
            if self.hub_misses == 1:
                log("remote receivers: the hub gave no list")
                return True
            self.hub_ok = False
            self.receivers = [dict(r, live=False) for r in self.receivers]
            return False
        was = [(r["name"], r["live"]) for r in self.receivers]
        self.receivers, self.hub_misses, self.hub_ok = found, 0, True
        if [(r["name"], r["live"]) for r in found] != was:
            log("remote receivers: %s" % (", ".join(
                "%s%s" % (r["name"], " (live)" if r["live"] else "") for r in found) or "none"))
        return False
