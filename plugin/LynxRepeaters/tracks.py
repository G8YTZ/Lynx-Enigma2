# -*- coding: utf-8 -*-
"""Sound tracks: the Audio key on the Lynx bar (Justin, 20 Dec 2026).

Lynx-Tx can send the repeater's 2m receiver as a second sound track, named
"2m" by its ISO 639 language code (Enigma2 shows a code it does not know
exactly as sent). Every tune starts on the programme's own sound, the
first track; the Audio key steps to the next track and back round, so with
two tracks it swaps between the programme and the 2m receiver.

No Enigma2 imports here: the bar hands in Enigma2's own audioTracks().
"""
from __future__ import absolute_import, division, print_function

RX2M_CODES = ("2m",)


def is_rx2m(language):
    """A track that Lynx-Tx named as the 2m receiver."""
    return (language or "").strip().lower() in RX2M_CODES


def name(index, language):
    """What the bar calls a track: the programme's sound, the 2m receiver,
    or its language as sent (else its number)."""
    if is_rx2m(language):
        return "2m receiver"
    if index == 0:
        return "Programme sound"
    lang = (language or "").strip()
    return lang or "Sound track %d" % (index + 1)


def badge(index, language):
    """The sound badge's text while a track other than the first plays, or
    None to leave the badge to the codec."""
    if is_rx2m(language):
        return "2m RX"
    return None


def next_track(count, current):
    """The track the Audio key moves to: the next, round to the first. None
    when there is nothing to change to."""
    if count < 2:
        return None
    if current is None or current < 0:
        current = 0
    return (current + 1) % count


def info(tracks):
    """(count, current, [(language, pid)]) from Enigma2's audioTracks(), or
    (0, -1, []) if it cannot say."""
    try:
        if not tracks:
            return 0, -1, []
        n = tracks.getNumberOfTracks()
        out = []
        for i in range(n):
            t = tracks.getTrackInfo(i)
            lang = pid = None
            try:
                lang = t.getLanguage()
            except Exception:
                pass
            try:
                pid = t.getPID()
            except Exception:
                pass
            out.append((lang or "", pid))
        return n, tracks.getCurrentTrack(), out
    except Exception:
        return 0, -1, []
