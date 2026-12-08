# -*- coding: utf-8 -*-
"""Dolby (AC-3) sound out of the HDMI: decoded to stereo by the box, or
passed on for an AV receiver to decode (Justin, 8 Dec 2026).

The box's own setting is /proc/stb/audio/ac3 ("downmix" or "passthrough").
Passed on to a TV or monitor that cannot decode Dolby, AC-3 is silence (his
LG monitor). Lynx's setting can leave the box's choice alone, fix it, or set
it from what the screen says it accepts: the audio formats in its EDID, the
description every TV, monitor and AV receiver sends over HDMI.

No Enigma2 imports: the setting's value comes in, the box is written here.
"""
from __future__ import absolute_import, division, print_function

import glob
import os

AC3 = "/proc/stb/audio/ac3"
AC3_CHOICES = "/proc/stb/audio/ac3_choices"

# Where boxes put the screen's EDID (binary). The first that reads wins.
EDID_PATHS = ("/proc/stb/hdmi/raw_edid", "/proc/stb/hdmi/edid", "/proc/stb/video/edid",
              "/sys/class/drm/card0-HDMI-A-1/edid", "/sys/class/drm/card1-HDMI-A-1/edid")
EDID_GLOBS = ("/sys/class/drm/*HDMI*/edid", "/proc/stb/hdmi*/*edid*")

FORMAT_AC3 = 2               # CEA-861 short audio descriptor: audio format code


def read_edid():
    """The screen's EDID as bytes, or None when the box does not show it."""
    paths = list(EDID_PATHS)
    for pattern in EDID_GLOBS:
        paths += sorted(glob.glob(pattern))
    for path in paths:
        try:
            with open(path, "rb") as f:
                data = f.read(4096)
        except (IOError, OSError):
            continue
        if len(data) >= 128 and bytearray(data[:8]) == bytearray(b"\x00\xff\xff\xff\xff\xff\xff\x00"):
            return data
    return None


def audio_formats(edid):
    """The audio format codes the screen lists (CEA extension blocks), as a
    set; empty when it lists none (a monitor without sound, or PCM only by
    default), None when there is no CEA block to tell."""
    b = bytearray(edid or b"")
    if len(b) < 128:
        return None
    found, cea = set(), False
    for start in range(128, len(b) - 127, 128):
        blk = b[start:start + 128]
        if blk[0] != 0x02:
            continue
        cea = True
        end = min(blk[2], 127)
        i = 4
        while 4 <= i < end:
            tag, n = blk[i] >> 5, blk[i] & 0x1F
            if tag == 1:                               # audio data block: 3-byte descriptors
                for j in range(i + 1, min(i + 1 + n, end) - 2, 3):
                    found.add((blk[j] >> 3) & 0x0F)
            i += 1 + n
    return found if cea else None


def choose(setting, edid=None):
    """What /proc/stb/audio/ac3 should say for this Lynx setting: "downmix",
    "passthrough", or None to leave the box as it is."""
    if setting in ("downmix", "passthrough"):
        return setting
    if setting == "auto":
        formats = audio_formats(edid)
        if formats is None:
            return None                                # the screen does not say: leave it
        return "passthrough" if FORMAT_AC3 in formats else "downmix"
    return None


def apply(setting, log=None):
    """Set the box from Lynx's setting. Returns what it is set to, or None
    when it was left alone (the box's own choice, nothing to tell from, or
    a box without the setting)."""
    edid = read_edid() if setting == "auto" else None
    want = choose(setting, edid)
    if setting == "auto" and log:
        formats = audio_formats(edid)
        log("Dolby: screen %s" % ("not readable (no EDID): left as the box has it" if edid is None
                                  else "lists no audio formats" if formats is None
                                  else "takes AC-3: passed on" if FORMAT_AC3 in formats
                                  else "has no AC-3: decoded to stereo"))
    if not want or not os.path.exists(AC3):
        return None
    try:
        with open(AC3_CHOICES) as f:
            if want not in f.read().split():
                return None
    except (IOError, OSError):
        pass
    try:
        with open(AC3) as f:
            if f.read().strip() == want:
                return want
        with open(AC3, "w") as f:
            f.write(want)
        if log:
            log("Dolby: box set to %s" % want)
        return want
    except (IOError, OSError) as e:
        if log:
            log("Dolby: could not set %s (%s)" % (want, e))
        return None
