# -*- coding: utf-8 -*-
"""The sound and video badges on the Lynx bar: what the programme's sound
is (AC3, AAC, MP2...) and, when it is more than stereo, how many channels
(5.1); and its video codec with the picture size (HEVC 4K, AVC HD).

Two sources, no Enigma2 imports here:
  - Enigma2's own name for the playing sound track (from_description), live
    on air and through the stream players;
  - the transport stream itself (Scanner): the PMT for the codec and the
    first frame header for the channels. Fed by the PPM's demux tap on air
    and by the guide reads over SRT.
"""
from __future__ import absolute_import, division, print_function

# Stream types in the PMT, and the DVB descriptors that name the sound in a
# stream of type 0x06 (private data, as DVB carries AC-3).
STREAM_TYPES = {0x03: "MP2", 0x04: "MP2", 0x0F: "AAC", 0x11: "AAC", 0x81: "AC3", 0x87: "E-AC3"}
DESCRIPTORS = {0x6A: "AC3", 0x7A: "E-AC3", 0x7B: "DTS", 0x7C: "AAC"}

# Enigma2 and the stream players name tracks in several ways ("AC3", "AC3+",
# "A_AC3", "MPEG", "AAC-HE", "A_MPEG/L3"...). Most specific first.
_NAMES = (("AC3+", "E-AC3"), ("EAC3", "E-AC3"), ("E-AC3", "E-AC3"), ("DDP", "E-AC3"),
          ("AC3", "AC3"), ("AC-3", "AC3"), ("A52", "AC3"), ("DOLBY", "AC3"),
          ("AAC", "AAC"), ("MP4A", "AAC"), ("DTS", "DTS"), ("MP3", "MP3"), ("L3", "MP3"),
          ("MP2", "MP2"), ("L2", "MP2"), ("MPEG", "MP2"), ("LPCM", "PCM"), ("PCM", "PCM"),
          ("OPUS", "OPUS"), ("VORBIS", "VORBIS"), ("FLAC", "FLAC"))

# Video stream types in the PMT, and Enigma2's own video type numbers
# (iServiceInformation.sVideoType, the decoder's enum) for when no PMT was read.
VIDEO_TYPES = {0x01: "MPEG1", 0x02: "MPEG2", 0x10: "MPEG4", 0x1B: "AVC", 0x24: "HEVC", 0x33: "VVC"}
ENIGMA_VIDEO = {0: "MPEG2", 1: "AVC", 3: "VC1", 4: "MPEG4", 5: "VC1", 6: "MPEG1", 7: "HEVC"}

# AC-3 acmod: full-range channels.
_ACMOD = (2, 1, 2, 3, 3, 4, 4, 5)


def from_description(text):
    """Enigma2's track description as a badge codec, or None."""
    t = (text or "").upper().replace(" ", "")
    for key, name in _NAMES:
        if key in t:
            return name
    return None


def label(codec, channels=None):
    """The badge: "AC3 2.0", "AC3 5.1", "AAC 2.0"... The channels whenever
    they are known, stereo too (Justin, 15 Dec 2026: Lynx-Tx sends AC-3 as
    2.0 or 5.1 by programme, and the badge should say which, as the Lynx
    Deck's does); just the codec until the first frame has been read."""
    if not codec:
        return ""
    if channels:
        return "%s %s" % (codec, channels)
    return codec


def decoded_fix(info, decoded):
    """HE-AAC v2 (parametric stereo) says mono in its ADTS header: the
    stereo is rebuilt from side information inside the frames, so the
    header's channel setting is 1 while every decoder plays two channels.
    Peter's 70 cm 720p signal (20 Dec 2026) read "AAC 1.0" here and
    "AAC 2.0" on Apple TV, which counts VLC's decoded channels. When the
    PPM's ffmpeg decodes two channels from an "AAC 1.0" header, it is 2.0."""
    if info.get("codec") == "AAC" and info.get("channels") == "1.0" and decoded >= 2:
        info = dict(info)
        info["channels"] = "2.0"
    return info


_LAYOUTS = {"mono": 1, "stereo": 2}


def ffmpeg_channels(text):
    """Channels ffmpeg decodes for the first AAC stream, from its stream
    listing ("Audio: aac (HE-AACv2), 48000 Hz, stereo, fltp"), or 0."""
    for line in (text or "").splitlines():
        if "Audio: aac" in line:
            for part in line.split(","):
                n = _LAYOUTS.get(part.strip().split(" ")[0])
                if n:
                    return n
            return 0
    return 0


def probe_channels(ts, timeout=8):
    """Run the box's ffmpeg over these transport stream bytes and return the
    channels it decodes from the first AAC stream (2 for HE-AAC v2), or 0.
    For SRT, where there is no PPM: the guide reads keep a little of the
    stream for this. Blocks: call it from a thread."""
    import subprocess
    import threading
    try:
        p = subprocess.Popen(["ffmpeg", "-nostdin", "-hide_banner", "-f", "mpegts", "-i", "pipe:0"],
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    except (OSError, ValueError):
        return 0
    t = threading.Timer(timeout, p.kill)
    t.start()
    try:
        _, err = p.communicate(bytes(ts))
    except Exception:
        return 0
    finally:
        t.cancel()
    return ffmpeg_channels(err.decode("latin-1"))


def picture(height):
    """The picture size as a badge word: 4K, HD, 720, SD."""
    if not height:
        return ""
    if height >= 2000:
        return "4K"
    if height >= 1000:
        return "HD"
    if height >= 700:
        return "720p"
    return "SD"


def video_label(codec, height=None):
    """The video badge: "HEVC 4K", "AVC HD", or just the codec or size."""
    return " ".join(x for x in (codec, picture(height)) if x)


def ac3_channels(b, i):
    """Channels from an AC-3 or E-AC-3 frame header at b[i] (0x0B 0x77), as
    "5.1", "2.0"..., or None."""
    if len(b) < i + 8 or b[i] != 0x0B or b[i + 1] != 0x77:
        return None
    bsid = b[i + 5] >> 3
    if bsid <= 10:                                   # AC-3
        bits = (b[i + 6] << 8) | b[i + 7]
        acmod, pos = bits >> 13, 13
        if acmod & 1 and acmod != 1:
            pos -= 2                                 # cmixlev
        if acmod & 4:
            pos -= 2                                 # surmixlev
        if acmod == 2:
            pos -= 2                                 # dsurmod
        lfe = (bits >> (pos - 1)) & 1
    elif bsid == 16:                                 # E-AC-3
        acmod, lfe = (b[i + 4] >> 1) & 7, b[i + 4] & 1
    else:
        return None
    if acmod == 0:
        return "1+1"
    return "%d.%d" % (_ACMOD[acmod], lfe)


def adts_channels(b, i):
    """Channels from an AAC ADTS header at b[i], or None."""
    if len(b) < i + 4 or b[i] != 0xFF or b[i + 1] & 0xF6 != 0xF0:
        return None
    cfg = ((b[i + 2] & 1) << 2) | (b[i + 3] >> 6)
    return {1: "1.0", 2: "2.0", 3: "3.0", 4: "4.0", 5: "5.0", 6: "5.1", 7: "7.1"}.get(cfg)


class Scanner(object):
    """Fed transport stream bytes: for each programme, its first sound's
    codec (from the PMT) and channels (from the first frame header)."""

    def __init__(self):
        self.pmts = {}            # PMT PID -> programme number
        self.audio = {}           # sound PID -> programme number
        self.found = {}           # programme number -> {"codec", "channels", "pid", "video", "teletext"}

    def feed(self, data):
        b = bytearray(data)
        for off in range(0, len(b) - 187, 188):
            if b[off] == 0x47:
                self._packet(b[off:off + 188])

    def info(self, programme=None):
        """{"codec", "channels"} for this programme (or the lowest), or {}."""
        if not self.found:
            return {}
        if programme in self.found:
            return self.found[programme]
        if programme is None:
            return self.found[min(self.found)]
        return {}

    def _packet(self, p):
        pid = ((p[1] & 0x1F) << 8) | p[2]
        start = p[1] & 0x40
        afc = (p[3] >> 4) & 3
        if not afc & 1:
            return
        pos = 4 + (1 + p[4] if afc & 2 else 0)
        if pos >= 188:
            return
        if pid == 0 and start:
            self._pat(p, pos + 1 + p[pos])
        elif pid in self.pmts and start:
            self._pmt(p, pos + 1 + p[pos], self.pmts[pid])
        elif pid in self.audio and start:
            self._frame(p, pos, self.audio[pid])

    def _pat(self, p, s):
        if s + 8 > 188 or p[s] != 0x00:
            return
        end = min(s + 3 + (((p[s + 1] & 0x0F) << 8) | p[s + 2]) - 4, 188)
        i = s + 8
        while i + 4 <= end:
            prog = (p[i] << 8) | p[i + 1]
            if prog:
                self.pmts[((p[i + 2] & 0x1F) << 8) | p[i + 3]] = prog
            i += 4

    def _pmt(self, p, s, prog):
        if s + 12 > 188 or p[s] != 0x02:
            return
        end = min(s + 3 + (((p[s + 1] & 0x0F) << 8) | p[s + 2]) - 4, 188)
        i = s + 12 + (((p[s + 10] & 0x0F) << 8) | p[s + 11])
        video = sound_done = None
        while i + 5 <= end:
            st, epid = p[i], ((p[i + 1] & 0x1F) << 8) | p[i + 2]
            n = ((p[i + 3] & 0x0F) << 8) | p[i + 4]
            if video is None and st in VIDEO_TYPES:
                video = VIDEO_TYPES[st]
            if st == 0x06:                   # teletext (LynxFax): looked for in every entry,
                j = i + 5                    # since it comes after the sound in the PMT
                while j + 2 <= min(i + 5 + n, end):
                    if p[j] == 0x56:
                        self.found.setdefault(prog, {})["teletext"] = epid
                        # Each entry: language (3), type << 3 | magazine, page.
                        # Type 1 is the initial page, where a set opens.
                        k = j + 2
                        while k + 5 <= min(j + 2 + p[j + 1], end):
                            if p[k + 3] >> 3 == 1:
                                mag = p[k + 3] & 7 or 8
                                self.found[prog]["teletext_page"] = mag * 0x100 + p[k + 4]
                                break
                            k += 5
                    j += 2 + p[j + 1]
            if sound_done:
                i += 5 + n
                continue
            codec = STREAM_TYPES.get(st)
            if st == 0x06:
                j = i + 5
                while j + 2 <= min(i + 5 + n, end):
                    codec = codec or DESCRIPTORS.get(p[j])
                    j += 2 + p[j + 1]
            if codec:
                old = self.found.setdefault(prog, {})
                if old.get("pid") != epid or old.get("codec") != codec:
                    # New, or changed (AAC to AC-3): the channels are read again.
                    for a in [a for a, q in self.audio.items() if q == prog]:
                        del self.audio[a]
                    self.audio[epid] = prog
                    old.update(pid=epid, codec=codec, channels=None)
                sound_done = True            # the first sound of the programme
            i += 5 + n
        if video or prog in self.found:
            self.found.setdefault(prog, {})["video"] = video

    def _frame(self, p, pos, prog):
        """A PES starting here: look for the first frame header after its header."""
        if pos + 9 > 188 or p[pos] != 0 or p[pos + 1] != 0 or p[pos + 2] != 1:
            return
        i = pos + 9 + p[pos + 8]
        info = self.found.get(prog)
        # Every frame, not only the first: Lynx-Tx changes AC-3 between 2.0
        # and 5.1 on the same PID with no change to the PMT, and the badge
        # stayed on what it read first (15 Dec 2026). A header is a few
        # bytes into the first packet of each PES: cheap.
        if not info or not info.get("codec"):
            return
        codec = info["codec"]
        while i < 186:
            ch = None
            if codec in ("AC3", "E-AC3"):
                ch = ac3_channels(p, i)
            elif codec == "AAC":
                ch = adts_channels(p, i)
            if ch:
                info["channels"] = ch
                return
            i += 1
