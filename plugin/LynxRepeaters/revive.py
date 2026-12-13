# -*- coding: utf-8 -*-
"""Bring a stalled SRT stream back by itself.

When the far end restarts (a Lynx-Tx mixer restarting, a hub or Edge
restarting), the box's stream player can sit on a frozen picture for good:
the stream comes back, the player never does, and the only cure was to tune
to something else and back (GB3JT on a Zgemma, 13 Dec 2026). This watches
whatever SRT stream is playing: if its play position has not moved for
STALL_S seconds, it does that retune itself (stop, then play the same
service again), at most once every GAP_S seconds while it stays stalled.

Only SRT stream services (any player: 4097, 5001, 5002) are touched; a
satellite channel, a recording or an RTMP stream is left alone. Python 2
and 3.
"""
from __future__ import absolute_import, division, print_function

import time

from .log import log
from .tuning import _timer

STREAM_TYPES = (4097, 5001, 5002)
TICK_MS = 2000
STALL_S = 8
GAP_S = 20


def _is_srt(ref):
    try:
        if ref is None or ref.type not in STREAM_TYPES:
            return False
        path = ref.getPath() or ""
    except Exception:
        return False
    return path.replace("%3a", ":").lower().startswith("srt:")


class Revive(object):
    instance = None

    def __init__(self, session):
        Revive.instance = self
        self.session = session
        self.ref = None              # the service being watched
        self.pos = None
        self.moved = 0.0             # when its position last changed
        self.revived = 0.0
        self.pending = None
        self.timer, self._tc = _timer(self.tick)
        self.replay, self._rc = _timer(self._play_again)

    def start(self):
        self.timer.start(TICK_MS, False)

    def _position(self):
        try:
            service = self.session.nav.getCurrentService()
            seek = service and service.seek()
            if not seek:
                return None
            r = seek.getPlayPosition()
            if not r or r[0]:
                return None
            return r[1]
        except Exception:
            return None

    def tick(self):
        now = time.time()
        try:
            ref = self.session.nav.getCurrentlyPlayingServiceReference()
        except Exception:
            ref = None
        if self.pending is not None or not _is_srt(ref):
            if self.pending is None:
                self.ref = None
            return
        key = ref.toString()
        pos = self._position()
        if key != self.ref:                       # a new stream: start watching
            self.ref, self.pos, self.moved = key, pos, now
            return
        if pos is None or pos != self.pos:
            self.pos, self.moved = pos, now
            return
        if now - self.moved >= STALL_S and now - self.revived >= GAP_S:
            log("stream stalled %d s: playing it again (%s)" % (now - self.moved, ref.getName() or key))
            self.revived = now
            self.pending = ref
            self.session.nav.stopService()
            self.replay.start(1000, True)

    def _play_again(self):
        ref, self.pending = self.pending, None
        if ref is not None:
            try:
                self.session.nav.playService(ref)
            except Exception as e:
                log("stream replay: %s" % e)
        self.moved = time.time()
