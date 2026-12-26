# Lynx-Enigma2: the UK ATV Repeaters screens.
#
# Copyright (C) 2026 Justin Cockett, G8YTZ
#
# This program is free software; you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation; either version 2 of the License, or (at your option)
# any later version. See LICENSE.
"""Three screens:

  RepeaterList   every repeater the box can show, nearest first, after your
                 own presets; OK watches
  ManualTune     a frequency and symbol rate typed in, watched or kept as a
                 preset
  LynxRecordings what RECORD has put on the USB stick; OK plays it
  LynxBar        a strip along the bottom while watching: callsign, town,
                 distance, frequency, symbol rate and live MER
  LynxSettings   locator, LNB supply voltage, per-band LNB oscillators
"""
from __future__ import absolute_import, division, print_function

from .log import log

import re
import sys
import time

from enigma import ePoint, eServiceReference, eSize, getDesktop

from Components.ActionMap import ActionMap
from Components.ConfigList import ConfigListScreen
from Components.Label import Label
from Components.ScrollLabel import ScrollLabel
from Components.Sources.List import List
from Components.Sources.StaticText import StaticText
from Components.config import (ConfigInteger, ConfigSelection, ConfigSubsection, ConfigText,
                               ConfigYesNo, config, configfile, getConfigListEntry)
from Screens.ChoiceBox import ChoiceBox
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen

from . import dolby, guide, manual, recorder, remote, repeaters, sound, srt, streams, sync, usbformat
from .eye import FRAMES as EYE_FRAMES, closure as eye_closure, frame as eye_frame, margin_db
from .tuning import level, signal
from .tuning import STREAM_RELEASE_MS, RepeaterTuner, _timer, end_stream_players, playing_stream, live, match_playing, same_service, signal_text, tech_text, title_text

try:
    _
except NameError:
    def _(s):
        return s

VERSION = "0.2"

# Settings

config.plugins.lynxrepeaters = ConfigSubsection()
cfg = config.plugins.lynxrepeaters
cfg.locator = ConfigText(default="", fixed_size=False)
cfg.supply = ConfigSelection(default="13", choices=[
    ("13", _("13 V (vertical)")), ("18", _("18 V (horizontal)")),
    ("off", _("Off: no power up the cable"))])
# At each start: look for a newer Lynx on GitHub (Justin, 23 Oct 2026).
cfg.update_check = ConfigSelection(default="ask", choices=[
    ("ask", _("Ask before installing")), ("auto", _("Install by itself")), ("off", _("Do not check"))])
cfg.osc_9cm = ConfigInteger(default=repeaters.BANDS["9cm"][2], limits=(1, 20000))
cfg.osc_3cm = ConfigInteger(default=repeaters.BANDS["3cm"][2], limits=(1, 20000))
cfg.show_off = ConfigYesNo(default=False)
cfg.autostart = ConfigYesNo(default=False)
cfg.streams = ConfigYesNo(default=True)
# Every BATC stream at the end of the list, members' and offline ones too
# (Justin, 23 Oct 2026), not only repeaters that stream.
cfg.all_streams = ConfigYesNo(default=False)
# The remote receivers' hub, "host" or "host:port" (Justin, 22 Dec 2026): the
# BATC's by default (24 Dec 2026), empty for none. A box that never had one
# set has nothing saved, so it takes the default with the update.
cfg.rx_hub = ConfigText(default=remote.DEFAULT_HUB, fixed_size=False)
cfg.player = ConfigSelection(default="auto", choices=[
    ("auto", _("Automatic (gstplayer, then exteplayer3)")),
    ("exteplayer3", _("exteplayer3 (ServiceApp)")),
    ("gstplayer", _("gstplayer (ServiceApp)")),
    ("builtin", _("The box's own player"))])

# Tuning by hand: the last frequency and symbol rate typed in.
SR_CHOICES = [(str(r), "%g MS/s" % (r / 1000.0)) for r in repeaters.MANUAL_SR_KS] + [
    ("any", _("Not sure: try them all"))]
cfg.manual_freq = ConfigInteger(default=1249, limits=(950, 10500))
cfg.manual_sr = ConfigSelection(default="1500", choices=SR_CHOICES)
# Settings open by themselves the first time Lynx opens (G4FRE and others
# had not found them, 23 Oct 2026).
cfg.welcomed = ConfigYesNo(default=False)
# The PPM audio meter at the left of the Lynx bar, as Lynx Rx and Apple TV.
cfg.ppm = ConfigYesNo(default=True)
# BATC's chat for what is playing, as bubbles on the picture (Justin, 2 Nov 2026).
cfg.chat = ConfigYesNo(default=True)
# Dolby (AC-3) sound: decoded to stereo by the box or passed on to an AV
# receiver; "auto" from what the screen says it accepts (Justin, 8 Dec 2026:
# AC-3 passed to his LG monitor was silence).
# Automatic only where the box shows the screen's EDID: the H11S does not
# (/proc/stb/hdmi empty, no edid anywhere; Justin, 8 Dec 2026).
DOLBY_AUTO = dolby.read_edid() is not None
# Stereo by default: it works on every TV and monitor (Justin, 8 Dec 2026:
# "tell people to have their audio set to Stereo"). No "as the box is set":
# Lynx sets the box's own setting, so it is done once and the box's menu agrees.
cfg.dolby = ConfigSelection(default="downmix", choices=[
    ("downmix", _("Stereo: the box decodes it (TV, monitor)")),
    ("passthrough", _("Passed on: an AV receiver decodes it"))] + (
    [("auto", _("Automatic, from what the screen accepts"))] if DOLBY_AUTO else []))
cfg.dolby_set = ConfigYesNo(default=False)     # set on the box once, after installing


def _box_dolby(want):
    """The box's own setting (Setup, Audio: AC3 downmix), so it lasts and the
    box's menu shows the same; its notifier writes /proc/stb/audio/ac3. A
    yes/no on some images, a choice on others."""
    try:
        c = config.av.downmix_ac3
    except (AttributeError, KeyError):
        return False
    try:
        c.value = (want == "downmix") if isinstance(c.value, bool) else want
        c.save()
        configfile.save()
        return True
    except Exception as e:
        log("Dolby: the box's own setting: %s" % e)
        return False


def apply_dolby():
    """Sets the box's Dolby output from Lynx's setting: when saved, once after
    installing, and at each picture on Automatic (the screen may change).
    Box-wide, as the box's own setting is."""
    try:
        want = dolby.apply(cfg.dolby.value, log)
        if want:
            _box_dolby(want)
        return want
    except Exception as e:                  # never in the way of a picture
        log("Dolby: %s" % e)
        return None


def dolby_first_time():
    """Once, at the first start after installing: the box to Lynx's setting
    (Stereo unless changed), so 5.1 repeaters are never silent on a TV."""
    if not cfg.dolby_set.value:
        apply_dolby()
        cfg.dolby_set.value = True
        cfg.dolby_set.save()
        configfile.save()


def video_signs(session):
    """Everything the box offers that might show video is running, for the
    log: the service's own info and the decoder's /proc entries."""
    out = {}
    try:
        from enigma import iServiceInformation as I
        info = session.nav.getCurrentService().info()
        for name in ("sVideoWidth", "sVideoHeight", "sVideoType", "sVideoPID", "sAspect", "sFrameRate", "sProgressive"):
            if hasattr(I, name):
                out[name] = info.getInfo(getattr(I, name))
    except Exception as e:
        out["info"] = str(e)
    for f in ("xres", "yres", "framerate", "aspect"):
        try:
            with open("/proc/stb/vmpeg/0/" + f) as fh:
                out["vmpeg." + f] = fh.read().strip()
        except (IOError, OSError):
            pass
    return out


def decoder_has_picture(signs):
    """From video_signs(): whether the box's video decoder has a picture.
    The player's own size is not enough: on a start with sound but no
    picture (2 Nov 2026) gstplayer said 1920x1080 while the decoder still
    said ffffffff; on every good start the decoder had a real size within
    about 6 s."""
    try:
        x = int(str(signs.get("vmpeg.xres", "")), 16)
    except ValueError:
        return False
    return 0 < x < 0xffffffff


def lnb_osc():
    return {"23cm": 0, "9cm": cfg.osc_9cm.value, "3cm": cfg.osc_3cm.value}


def rx_hub(presets):
    """The remote receivers' hub: the one in Settings, else a preset's."""
    return remote.parse_hub(cfg.rx_hub.value) or remote.hub_from_presets(presets)


def home():
    loc = repeaters.clean_locator(cfg.locator.value)
    return repeaters.locator_to_latlon(loc) if repeaters.valid_locator(loc) else None


# Skins are drawn for 1920 x 1080 and scaled to the box's output.

def _factor():
    return getDesktop(0).size().width() / 1920.0


import os

try:
    from Components.Pixmap import MultiPixmap
except ImportError:
    MultiPixmap = None

EYE = 110                              # the eye's size at 1920 x 1080
_EYE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "eye")


def _eye_pixmaps():
    """The eye's pictures for this output (HD set below Full HD), in the
    order eye_frame() numbers them: open .. closed, then off. None if they
    are missing or the image has no MultiPixmap."""
    if not MultiPixmap:
        return None
    folder = _EYE_DIR if _factor() > 0.8 else os.path.join(_EYE_DIR, "hd")
    names = ["eye_%02d.png" % n for n in range(EYE_FRAMES)] + ["eye_off.png"]
    paths = [os.path.join(folder, n) for n in names]
    return paths if all(os.path.exists(p) for p in paths) else None


EYE_PIXMAPS = _eye_pixmaps()

_PPM_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "ppm")


def _ppm_pixmaps():
    """The PPM's pictures for this output: housing, green needles, red
    needles, screw. None if any are missing."""
    if not MultiPixmap:
        return None
    from .ppm import FRAMES as PPM_FRAMES
    folder = _PPM_DIR if _factor() > 0.8 else os.path.join(_PPM_DIR, "hd")
    pics = {"housing": os.path.join(folder, "housing.png"), "screw": os.path.join(folder, "screw.png"),
            "green": [os.path.join(folder, "green_%02d.png" % n) for n in range(PPM_FRAMES)],
            "red": [os.path.join(folder, "red_%02d.png" % n) for n in range(PPM_FRAMES)]}
    files = [pics["housing"], pics["screw"]] + pics["green"] + pics["red"]
    return pics if all(os.path.exists(f) for f in files) else None


PPM_PIXMAPS = _ppm_pixmaps()
PPM_MS = 50                            # the needles move 20 times a second
POP_MS = 8000                          # a new programme: the bar shows its now and next this long
CAPTION_MS = 15000                     # a new station on air: its callsign caption this long (Justin, 23 Dec 2026: 15 s)


class DemuxTap(object):
    """The playing programme's PAT, PMT and sound, read straight from its
    demux (as Enigma2's own recorder does) and fed to ffmpeg's standard
    input as they arrive: no 2.5 s lumps from the port 8001 server."""

    def __init__(self, plan, scanner=None):
        self.adapter, self.demux, self.pids = plan
        self.fd, self.running = None, False
        self.scanner = scanner           # sound.Scanner: the sound badge's codec and channels

    def open(self):
        import fcntl
        from .ppm import DMX_ADD_PID, DMX_SET_BUFFER_SIZE, DMX_SET_PES_FILTER, DMX_START, TAP_BUFFER, pes_filter
        import struct
        path = "/dev/dvb/adapter%d/demux%d" % (self.adapter, self.demux)
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK)
        try:
            try:
                fcntl.ioctl(fd, DMX_SET_BUFFER_SIZE, TAP_BUFFER)
            except (IOError, OSError):
                pass
            fcntl.ioctl(fd, DMX_SET_PES_FILTER, pes_filter(self.pids[0]))
            fcntl.ioctl(fd, DMX_START)
            for pid in self.pids[1:]:
                fcntl.ioctl(fd, DMX_ADD_PID, struct.pack("=H", pid))
        except (IOError, OSError):
            os.close(fd)
            raise
        self.fd, self.running = fd, True

    def pump(self, out):
        """Copies the demux to out (ffmpeg's stdin) until stopped or ffmpeg ends."""
        import select
        from .ppm import TAP_READ
        fd = self.fd
        try:
            while self.running:
                ready = select.select([fd], [], [], 0.5)[0]
                if not ready:
                    continue
                try:
                    data = os.read(fd, TAP_READ)
                except (IOError, OSError) as e:
                    if e.errno in (11, 75):          # EAGAIN, EOVERFLOW (demux buffer overran: carry on)
                        continue
                    raise
                if data:
                    out.write(data)
                    out.flush()
                    if self.scanner is not None:
                        self.scanner.feed(data)
        except (IOError, OSError, ValueError):
            pass                                     # ffmpeg gone, or the demux closed under us
        finally:
            try:
                out.close()
            except (IOError, OSError, ValueError):
                pass

    def close(self):
        self.running = False
        fd, self.fd = self.fd, None
        if fd is not None:
            import fcntl
            from .ppm import DMX_STOP
            try:
                fcntl.ioctl(fd, DMX_STOP)
            except (IOError, OSError):
                pass
            try:
                os.close(fd)
            except OSError:
                pass


class PPMMeter(object):
    """ffmpeg decoding the sound only of what is playing, read from its
    demux (DemuxTap), or the box's own stream on port 8001 if the demux
    will not open; a thread turns its peaks into needle positions. One at
    a time; stopped with its whole process group."""

    def __init__(self):
        from .ppm import Reader
        self.reader = Reader()
        self.proc, self.url, self.thread, self.failed_at, self.tries = None, None, None, None, 0
        self.tap, self.tap_failed = None, False
        self.scanner = sound.Scanner()   # what the tap has seen of the sound
        import threading
        self.lock = threading.Lock()

    RETRY_S = 30                         # after ffmpeg gives up (no sound track, say)
    MAX_TRIES = 2                        # then leave that programme alone: each start can
                                         # upset the sound for a moment (1 Nov 2026)
    ERRORS = "/tmp/lynx-ppm.log"

    def start(self, source):
        """source: ("tap", (adapter, demux, pids), fallback url) or ("url", url)."""
        url = source
        if url == self.url and self.proc and self.proc.poll() is None:
            return
        if url == self.url and self.proc and self.proc.poll() is not None:
            # It ended by itself: say why once, then wait before trying again.
            if self.tries >= self.MAX_TRIES:
                if self.failed_at:
                    log("PPM: ffmpeg stopped (%s); not trying again on this programme" % self._last_error())
                    self.failed_at = None
                    with self.lock:
                        self.reader.rest()
                return
            if not self.failed_at:
                self.failed_at = time.time()
                log("PPM: ffmpeg stopped (%s); trying again in %d s" % (self._last_error(), self.RETRY_S))
                with self.lock:
                    self.reader.rest()
            if time.time() - self.failed_at < self.RETRY_S:
                return
        tries = self.tries + 1 if url == self.url else 1
        self.stop()
        self.failed_at, self.tries = None, tries
        import subprocess
        from .ppm import command
        tap = None
        if source[0] == "tap" and not self.tap_failed:
            self.scanner = sound.Scanner()
            tap = DemuxTap(source[1], self.scanner)
            try:
                tap.open()
            except (IOError, OSError) as e:
                # Not on this box: say so once and use the stream server from now on.
                log("PPM: demux %d would not open for the sound (%s); using port 8001" % (source[1][1], e))
                self.tap_failed, tap = True, None
        where = "pipe:0" if tap else (source[2] if source[0] == "tap" else source[1])
        try:
            with open(self.ERRORS, "w") as errors:
                self.proc = subprocess.Popen(command(where, _discard_format()), stdout=subprocess.PIPE, stderr=errors,
                                             stdin=subprocess.PIPE if tap else None, preexec_fn=os.setsid)
        except (OSError, ValueError) as e:
            log("PPM: could not start ffmpeg: %s" % e)
            self.proc = None
            if tap:
                tap.close()
            return
        self.url = url
        import threading
        if tap:
            self.tap = tap
            feeder = threading.Thread(target=tap.pump, args=(self.proc.stdin,))
            feeder.daemon = True
            feeder.start()
            log("PPM: metering demux %d, PIDs %s" % (source[1][1], ", ".join("0x%x" % p for p in source[1][2])))
        else:
            log("PPM: metering %s" % where)
        self.thread = threading.Thread(target=self._read, args=(self.proc,))
        self.thread.daemon = True
        self.thread.start()

    def sound_info(self):
        """{"codec", "channels"} of the metered programme's sound, or {}."""
        if not self.tap:
            return {}
        return sound.decoded_fix(self.scanner.info(), self.reader.decoded)

    def _read(self, proc):
        told = time.time()
        for raw in iter(proc.stdout.readline, b""):
            if proc is not self.proc:
                break
            with self.lock:
                self.reader.line(raw.decode("latin-1"))
            if time.time() - told > 10:
                told = time.time()
                log("PPM: %.1f s behind the sound's own clock" % self.reader.lag)

    def _last_error(self):
        try:
            with open(self.ERRORS) as f:
                lines = [l.strip() for l in f if l.strip()]
            return lines[-1][:160] if lines else "no message"
        except (IOError, OSError):
            return "no message"

    def stop(self):
        proc, self.proc, self.url, self.failed_at = self.proc, None, None, None
        tap, self.tap = self.tap, None
        if tap:
            tap.close()                  # the demux filter goes before any tune
        if proc and proc.poll() is None:
            import signal as sig
            try:
                os.killpg(proc.pid, sig.SIGTERM)
            except OSError:
                pass
            try:
                proc.wait()
            except OSError:
                pass
        with self.lock:
            self.reader.rest()

    def positions(self):
        with self.lock:
            return self.reader.positions()


_DISCARD = []


def _discard_format():
    """The output format the PPM's ffmpeg throws its sound away in: asked
    of the box's ffmpeg once, as builds differ."""
    if not _DISCARD:
        from .ppm import discard, encoders, muxers
        import subprocess

        def ask(what):
            try:
                return subprocess.Popen(["ffmpeg", "-hide_banner", what], stdout=subprocess.PIPE,
                                        stderr=subprocess.STDOUT).communicate()[0].decode("latin-1")
            except (OSError, ValueError):
                return ""
        _DISCARD.append(discard(muxers(ask("-muxers")), encoders(ask("-encoders"))))
        log("PPM: ffmpeg discards the sound as %s (%s)" % _DISCARD[0])
    return _DISCARD[0]


def stop_stray_meters():
    """An earlier Lynx's PPM ffmpeg, left behind by a GUI crash."""
    from .ppm import MARKER
    os.system("pkill -f 'comment=%s' >/dev/null 2>&1" % MARKER)
LEVEL_FLOOR_DBM = -77                  # where the H11S's level reading stops falling
EYE_MS = 250                           # four looks a second: quick enough to point with
EYE_EASE = 0.35                        # how far it moves towards a new reading each look


def _scale(skin):
    f = _factor()
    if abs(f - 1) < 0.01:
        return skin
    n = lambda m: str(int(round(int(m.group(0)) * f)))
    num = lambda s: re.sub(r"\d+", n, s)
    skin = re.sub(r'(position|size)="[\d,]+"', lambda m: num(m.group(0)), skin)
    skin = re.sub(r'font="Regular;\d+"', lambda m: num(m.group(0)), skin)
    skin = re.sub(r'(pos|size)=\(\d+,\s*\d+\)', lambda m: num(m.group(0)), skin)
    skin = re.sub(r'gFont\("Regular",\s*\d+\)', lambda m: num(m.group(0)), skin)
    return re.sub(r'"itemHeight":\s*\d+', lambda m: num(m.group(0)), skin)


# EXIT closes a menu on the key press; the key's release then reaches the
# list underneath as its own EXIT and closed Lynx. Ignore EXIT this soon after
# a menu, settings or the Lynx bar closes.
CHILD_CLOSED_GRACE_S = 0.6

# With something playing, the list gets out of the way after this long
# untouched, back to the picture and the Lynx bar (Justin's idea).
LIST_IDLE_MS = 10000

# Seconds of video diagnostics logged at the start of each stream.
STREAM_DIAG_S = 12
STREAM_PICTURE_FROM_S = 3              # earlier readings may be the last programme's
STREAM_PICTURE_BY_S = 12               # good starts had a picture by about 6 s

RED = "#00d0021b"
PANEL = "#00141414"
GREY = 0x808080
YELLOW = 0xffd200
WHITE = 0xffffff

# Every named widget has zPosition 1. Enigma2 creates a skin's plain
# eLabels and ePixmaps after all its named widgets, so at the same height a
# background box covers the text on it: the list's right-hand panel was
# empty and its title bars' text hidden (Justin, 2 Nov 2026; the same cause
# as the PPM needles, 1 Nov).
BUTTONS = """
  <eLabel position="40,{y}" size="8,44" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="key_red" render="Label" position="56,{y}" size="300,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel position="400,{y}" size="8,44" backgroundColor="#0000a03c"/>
  <widget zPosition="1" source="key_green" render="Label" position="416,{y}" size="300,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel position="760,{y}" size="8,44" backgroundColor="#00e6b800"/>
  <widget zPosition="1" source="key_yellow" render="Label" position="776,{y}" size="400,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel position="1220,{y}" size="8,44" backgroundColor="#000060d0"/>
  <widget zPosition="1" source="key_blue" render="Label" position="1236,{y}" size="200,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel text="0  Update streams    MENU  More" position="1400,{y}" size="330,44" font="Regular;26" halign="right" valign="center" foregroundColor="#00c0c0c0" transparent="1"/>
"""


class RepeaterList(Screen):
    skin = _scale("""
<screen name="LynxRepeaterList" position="center,center" size="1760,940" title="UK ATV Repeaters" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="1760,90" backgroundColor="#00d0021b"/>
  <eLabel text="LYNX" position="40,0" size="200,90" font="Regular;54" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <eLabel text="UK ATV Repeaters" position="240,0" size="700,90" font="Regular;40" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="where" position="940,0" size="790,90" font="Regular;30" halign="right" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="list" render="Listbox" position="30,110" size="1080,690" scrollbarMode="showOnDemand" backgroundColor="#00141414" backgroundColorSelected="#00d0021b" transparent="0">
    <convert type="TemplatedMultiContent">
      {"template": [
        MultiContentEntryText(pos=(12,0), size=(160,46), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER, text=1, color=0xFF000006, color_sel=0xFFFFFF),
        MultiContentEntryText(pos=(180,0), size=(320,46), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER, text=2, color=0xFF000006, color_sel=0xFFFFFF),
        MultiContentEntryText(pos=(490,0), size=(120,46), font=0, flags=RT_HALIGN_RIGHT|RT_VALIGN_CENTER, text=3, color=0xFF000006, color_sel=0xFFFFFF),
        MultiContentEntryText(pos=(615,0), size=(170,46), font=0, flags=RT_HALIGN_RIGHT|RT_VALIGN_CENTER, text=4, color=0xFF000006, color_sel=0xFFFFFF),
        MultiContentEntryText(pos=(790,0), size=(150,46), font=0, flags=RT_HALIGN_RIGHT|RT_VALIGN_CENTER, text=5, color=0xFF000006, color_sel=0xFFFFFF),
        MultiContentEntryText(pos=(950,0), size=(80,46), font=1, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER, text=7, color=0xFFD200, color_sel=0xFFFFFF)],
       "fonts": [gFont("Regular", 30), gFont("Regular", 24)],
       "itemHeight": 46}
    </convert>
  </widget>
  <eLabel position="1130,110" size="600,690" backgroundColor="#00222222"/>
  <widget zPosition="1" name="call" position="1160,125" size="560,70" font="Regular;54" foregroundColor="#00ffffff" backgroundColor="#00222222"/>
  <widget zPosition="1" name="live" position="1160,200" size="550,44" font="Regular;30" valign="center" foregroundColor="#00ffd200" backgroundColor="#00222222"/>
  <widget zPosition="1" name="details" position="1160,250" size="550,535" font="Regular;28" foregroundColor="#00e0e0e0" backgroundColor="#00222222"/>
  <widget zPosition="1" name="status" position="30,815" size="1700,50" font="Regular;30" valign="center" foregroundColor="#00ffd200" backgroundColor="#00141414"/>
""" + BUTTONS.format(y=880) + """
</screen>""")

    def __init__(self, session):
        Screen.__init__(self, session)
        self.setTitle(_("UK ATV Repeaters"))
        self.old_service = self._playing()
        self.watching = None              # the entry now on screen, if any
        self.tuner = RepeaterTuner(session, self._progress, self._tuned)
        self.stream_timer, self._st = _timer(lambda: None)   # no longer started; kept for the checks
        self.diag_timer, self._dt = _timer(self._diag)
        self.onClose.append(self.diag_timer.stop)
        self.bar = None                   # the Lynx bar while it is open
        self.chat = ChatOverlay(session)  # BATC chat bubbles for what is playing
        self.onClose.append(self.chat.close)
        self.onShown.append(lambda: self.chat.dialog.pause(True))
        self.onHide.append(lambda: self.chat.dialog.pause(False))
        self.idle_timer, self._it = _timer(self._idle)
        self.hidden = False
        # While the list is hidden over a channel Lynx does not know, any of
        # these keys brings it back (they reach this map before the list).
        unhide = dict((k, self._unhide) for k in (
            "ok", "cancel", "red", "green", "yellow", "blue", "menu", "up", "down", "left", "right"))
        self["unhide"] = ActionMap(["OkCancelActions", "ColorActions", "MenuActions", "DirectionActions"], unhide, -5)
        self["unhide"].setEnabled(False)
        self.onClose.append(self.idle_timer.stop)
        self.onClose.append(self.stream_timer.stop)
        self["list"] = List([])
        self["where"] = Label()
        self["call"] = Label()
        self["details"] = Label()
        self["status"] = Label()
        self["key_red"] = StaticText("")          # see _red()
        self["key_green"] = StaticText(_("Watch"))
        self["key_yellow"] = StaticText("")
        self["live"] = Label()
        self["key_blue"] = StaticText(_("Settings"))
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "MenuActions"], {
            "ok": self.watch,
            "green": self.watch,
            "yellow": self.watch_stream,
            "cancel": self.back,
            "red": self.back,
            "blue": self.settings,
            "menu": self.menu,
        }, -1)
        self["numbers"] = ActionMap(["NumberActions"], {"0": self.update_streams}, -1)
        self["epg"] = _epg_actions(self.guide)
        self["tv"] = _tv_actions(self.to_picture)
        self["portal"] = _portal_actions(self.user_guide)
        self["record"] = _record_actions(self.record, self.stop_recording, self.recordings)
        self.playing_back = False         # a recording is on screen, over Lynx
        self.back_timer, self._bkt = _timer(self._play_recorded)
        self.onClose.append(self.back_timer.stop)
        self["list"].onSelectionChanged.append(self._selected)
        self["list"].onSelectionChanged.append(self._touched)
        self.data = repeaters.load()
        self.presets = repeaters.load_presets()
        self.sync = sync.get()
        self.checking = False             # an update asked for with 0 or MENU
        self.sync.listeners.append(self._streams_updated)
        self.onClose.append(lambda: self.sync.listeners.remove(self._streams_updated))
        self.srt = sync.get_srt()
        self.srt.listeners.append(self._srt_updated)
        self.onClose.append(lambda: self.srt.listeners.remove(self._srt_updated))
        self.onLayoutFinish.append(self.refresh)
        self.onLayoutFinish.append(self._adopt_playing)
        self.welcome_timer, self._wlt = _timer(self._welcome_now)
        self.onClose.append(self.welcome_timer.stop)
        self.onShown.append(self._welcome)
        if cfg.streams.value and self.sync.stale():
            self.sync.refresh()
        self.srt.follow_hub(rx_hub(self.presets))
        if cfg.streams.value and not self.srt.fresh():
            self.srt.refresh()

    def _playing(self):
        nav = self.session.nav
        get = getattr(nav, "getCurrentlyPlayingServiceOrGroup", None) or nav.getCurrentlyPlayingServiceReference
        return get()

    # The list

    def refresh(self):
        here = home()
        if cfg.streams.value and self.srt.follow_hub(rx_hub(self.presets)):
            self.srt.refresh()             # another hub, in Settings or a new preset
        self.entries = repeaters.rows(self.data, here, lnb_osc(), cfg.show_off.value)
        rows = []
        # Your own presets first: they are what you put there to find.
        for p in self.presets:
            if p.get("url"):
                s = streams.url_stream(p["url"], p["name"])
                kind = _("SRT stream") if s["srt"] else _("RTMP stream")
                e = {"call": p["name"], "town": kind, "stream": s, "stream_only": True,
                     "preset": True, "km": None, "approx": False, "status": "on"}
                rows.append((e, _("Preset"), e["call"], "", kind, "", WHITE, "SRT" if s["srt"] else ""))
                continue
            if p.get("stream"):
                s = streams.member_stream(self.sync.streams, p["stream"], p["name"])
                e = {"call": p["name"], "town": _("BATC stream"), "stream": s, "stream_only": True,
                     "preset": True, "km": None, "approx": False, "status": "on"}
                rows.append((e, _("Preset"), e["call"], "", _("BATC stream"), "", WHITE,
                             _("LIVE") if s.get("live") else ""))
                continue
            e = repeaters.manual_entry(p["freq_mhz"], p["sr_ks"], p["name"], lnb_osc())
            if not e:
                continue                  # an LNB setting has put it out of reach
            e["stream"] = self._stream_for(e)
            e["srt"] = None
            sr = "%d kS/s" % p["sr_ks"] if p["sr_ks"] else _("any")
            rows.append((e, _("Preset"), e["call"], "", "%g MHz" % p["freq_mhz"], sr, WHITE,
                         _("LIVE") if e["stream"] else ""))
        for e in self.entries:
            o = e["output"]
            km = "" if e["km"] is None else ("%s%d km" % ("~" if e["approx"] else "", round(e["km"])))
            sr = "%d kS/s" % o["sr_ks"] if o.get("sr_ks") else "? kS/s"
            e["stream"] = self._stream_for(e)
            e["srt"] = self._srt_for(e)
            # Off air but streaming: white, as it can be watched (Justin, 6 Dec 2026).
            colour = GREY if e["status"] != "on" and not (e["srt"] or e["stream"]) else WHITE
            rows.append((e, e["call"], e["town"], km, "%g MHz" % o["freq_mhz"], sr, colour,
                         live_mark(e)))
        # A repeater hidden (off air, say) whose SRT stream is live: at the end,
        # as BATC's stream-only rows are (GB3JT, 6 Dec 2026: off air, on SRT).
        shown_calls = set(e["call"] for e in self.entries)
        if cfg.streams.value:
            for r in self.data:
                s = self.srt.live.get(r["call"])
                if s and r["call"] not in shown_calls:
                    shown_calls.add(r["call"])
                    e = {"call": r["call"], "town": r.get("town", ""), "srt": s, "stream": self._stream_for(r),
                         "stream_only": True, "srt_only": True, "km": None, "approx": False, "status": "on"}
                    rows.append((e, e["call"], e["town"], "", _("SRT stream"), "", WHITE, _("SRT")))
        # Repeaters seen only on the BATC streamer, at the end of the list.
        if cfg.streams.value:
            shown = list(shown_calls) + [p["stream"] for p in self.presets if p.get("stream")]
            for x in streams.stream_only(self.sync.streams, shown, cfg.all_streams.value):
                e = dict(x, stream_only=True, km=None, approx=False, status="on")
                live = streams.is_live(x["stream"])
                rows.append((e, e["call"], e["town"], "", _("Stream only"), "", WHITE if live else GREY,
                             _("LIVE") if live else ""))
            rows += self._remote_rows(here)
        self["list"].setList(rows)
        loc = repeaters.clean_locator(cfg.locator.value)
        self["where"].setText(_("From %s") % loc if here else _("Set your locator in Settings (blue)"))
        self._selected()

    def _remote_rows(self, here):
        """The remote receivers, in a section of their own at the very end
        (Justin, 22 Dec 2026): white and SRT when live, else grey."""
        if not self.srt.hub:
            return []
        found = remote.entries(self.srt.receivers, self.srt.hub, here)
        live = len([e for e in found if e["srt"]])
        head = {"call": _("Remote receivers"), "town": "", "heading": True, "status": "on",
                "km": None, "approx": False}
        rows = [(head, "", head["call"], "",
                 "" if self.srt.hub_ok is None else _("%d live") % live, "", YELLOW, "")]
        for e in found:
            km = "" if e["km"] is None else "%d km" % round(e["km"])
            rows.append((e, e["call"], e["town"], km, "%g MHz" % e["mhz"] if e["mhz"] else "", e["locator"],
                         WHITE if e["srt"] else GREY, live_mark(e)))
        return rows

    def update_streams(self):
        """0, or MENU: ask BATC now which streams are live, rather than wait
        for the hourly check (Justin, 23 Oct 2026)."""
        if not cfg.streams.value:
            self["status"].setText(_("BATC streams are switched off in Settings (blue)"))
            return
        self.checking = True
        self["status"].setText(_("Asking BATC which streams are live..."))
        self.sync.refresh()

    def _streams_updated(self):
        self.refresh()
        if not self.checking:
            return
        self.checking = False
        if self.sync.last_error:
            self.batc_said = _("Could not reach BATC: %s") % self.sync.last_error
        else:
            self.batc_said = _("BATC checked at %s: %d streams live") % (
                time.strftime("%H:%M"), len(streams.live_only(self.sync.streams)))
        self["status"].setText(self.batc_said)
        # Then the SRT streams, straight after (Justin, 15 Dec 2026): one
        # press of 0 brings the whole list up to date.
        if self.srt.repeaters or self.srt.hub:
            self.checking_srt = True
            self["status"].setText(self.batc_said + _("; checking SRT..."))
            self.srt.refresh()

    def _srt_updated(self):
        if self.srt.hub_ok and not cfg.rx_hub.value:
            # Learned from a preset and it answered: keep it, so the section
            # stays when the preset is deleted.
            cfg.rx_hub.value = remote.hub_text(self.srt.hub)
            cfg.rx_hub.save()
            configfile.save()
        self.refresh()
        if not (self.watching or self.hidden or self.tuner.busy):
            self._adopt_playing()          # after a restart, a receiver is known only now
        if not getattr(self, "checking_srt", False):
            return
        self.checking_srt = False
        self["status"].setText((getattr(self, "batc_said", "") + "; " if getattr(self, "batc_said", "") else "")
                               + _("SRT: %d live") % len(self.srt.live)
                               + (_("; remote receivers: %d live") % len([r for r in self.srt.receivers if r["live"]])
                                  if self.srt.hub_ok else ""))

    def _stream_for(self, e):
        return streams.for_call(self.sync.streams, e["call"]) if cfg.streams.value else None

    def _srt_for(self, e):
        return self.srt.live.get(e["call"]) if cfg.streams.value else None

    def _current(self):
        cur = self["list"].getCurrent()
        return cur[0] if cur else None

    def _selected(self):
        e = self._current()
        if not e:
            self["live"].setText("")
            self["key_yellow"].setText("")
            self["call"].setText("")
            self["details"].setText(_("No repeaters to show."))
            return
        if e.get("heading"):
            self["call"].setText(e["call"])
            lines = [_("Receivers at members' sites, sending"), _("what they receive to a hub."), "",
                     _("Hub: %s") % remote.hub_text(self.srt.hub)]
            if self.srt.hub_ok is False:
                lines += ["", _("The hub gave no list: it cannot be"), _("reached, or it needs updating.")]
            elif self.srt.hub_ok is None:
                lines += ["", _("Not checked yet.")]
            self["details"].setText("\n".join(lines))
            self["live"].setText("")
            self["key_yellow"].setText("")
            return
        if e.get("remote_rx"):
            self["call"].setText(e["call"])
            lines = [e["town"]] if e["town"] else []
            if e["km"] is not None:
                lines.append(_("%d km from you") % round(e["km"]))
            if e["locator"]:
                lines.append(_("Locator: %s") % e["locator"])
            lines += ["", _("A remote receiver: what it receives"), _("off air, over the internet."), ""]
            if e["mhz"]:
                lines.append(_("Tuned to %g MHz") % e["mhz"])
            if e["srt"] and e["receiving"]:
                lines.append(_("Receiving %s") % e["receiving"])
            self["details"].setText("\n".join(lines))
            self["live"].setText(_("Live now: OK or yellow to watch") if e["srt"] else _("No signal now: OK checks again"))
            self["key_yellow"].setText(_("Watch SRT") if e["srt"] and not self.tuner.busy else "")
            return
        if e.get("stream_only") and e.get("preset") and not e["stream"].get("key"):
            s = e["stream"]
            self["call"].setText(e["call"])
            self["details"].setText("\n".join([_("Your preset: a stream by its address"), "", s["url"], "",
                                               _("MENU to change or delete it")]))
            self["live"].setText(_("OK or yellow to watch"))
            self["key_yellow"].setText(_("Watch stream") if not self.tuner.busy else "")
            return
        if e.get("stream_only") and e.get("preset"):
            s = e["stream"]
            self["call"].setText(e["call"])
            self["details"].setText("\n".join([_("Your preset: a BATC stream"), "", s["url"], "",
                                               _("MENU to change or delete it")]))
            self["live"].setText(_("Streaming now: OK or yellow to watch") if s.get("live")
                                 else _("Not in BATC's live list now: OK tries it anyway"))
            self["key_yellow"].setText(_("Watch stream") if not self.tuner.busy else "")
            return
        if e.get("srt_only"):
            self["call"].setText(e["call"])
            self["details"].setText("\n".join([e["town"], "", _("Not on air in the list, but its SRT"),
                                               _("stream is live: the picture as"), _("transmitted, over the internet."),
                                               "", e["srt"]["url"]]))
            self["live"].setText(_("Streaming now over SRT: OK or yellow to watch"))
            self["key_yellow"].setText(_("Watch SRT") if not self.tuner.busy else "")
            return
        if e.get("stream_only"):
            self["call"].setText(e["call"])
            self["details"].setText("\n".join([e["town"], "", _("On the BATC streamer only:"),
                                               _("not on the UK repeater list, so"), _("there is nothing to tune on air."),
                                               "", e["stream"]["name"]]))
            self["live"].setText(_("Streaming now on BATC: OK or yellow to watch") if streams.is_live(e["stream"])
                                 else _("Not streaming now: OK tries it anyway"))
            self["key_yellow"].setText(_("Watch stream") if not self.tuner.busy else "")
            return
        o = e["output"]
        if e.get("manual"):
            return self._selected_manual(e)
        lines = [e["town"]]
        if e["km"] is not None:
            lines.append(_("%s%d km from you%s") % ("about " if e["approx"] else "", round(e["km"]),
                                                   " (locator square)" if e["approx"] else ""))
        lines.append("")
        lines.append("%g MHz  %s" % (o["freq_mhz"], e["band"].replace("cm", " cm")))
        mode = o.get("mode") if o.get("mode") not in (None, "digital") else _("Digital")
        lines.append("%s  %s  %s" % (mode, ("%d kS/s" % o["sr_ks"]) if o.get("sr_ks") else _("symbol rate not known"),
                                     ("FEC " + o["fec"]) if o.get("fec") else ""))
        lines.append(_("(as listed; the Lynx bar shows what is received)"))
        if o.get("codec"):
            lines.append(o["codec"])
        lines.append("")
        lines.append(_("Status: %s") % {"on": _("On air"), "off": _("Off air")}.get(e["status"], e["status"]))
        if e.get("hours"):
            lines.append(_("Hours: %s") % e["hours"])
        if e.get("keeper"):
            lines.append(_("Keeper: %s") % e["keeper"])
        lines.append(_("Locator: %s") % e["locator"])
        if e["band"] != "23cm":
            lines.append("")
            lines.append(_("Needs %s") % repeaters.BANDS[e["band"]][3])
        self["call"].setText(e["call"])
        self["details"].setText("\n".join(lines))
        self._stream_keys(e)

    def _stream_keys(self, e):
        """The live line and yellow's label: SRT when its stream is live,
        else BATC (Justin, 6 Dec 2026)."""
        busy = self.tuner.busy
        if e.get("srt"):
            self["live"].setText(_("Streaming now over SRT: yellow to watch"))
            self["key_yellow"].setText(_("Watch SRT") if not busy else "")
        else:
            self["live"].setText(_("Streaming now on BATC: yellow to watch") if e.get("stream") else "")
            self["key_yellow"].setText(_("Watch stream") if e.get("stream") and not busy else "")

    def _selected_manual(self, e):
        o = e["output"]
        band = e["band"].replace("cm", " cm") if e["band"] != "direct" else _("straight into the box")
        lines = [_("Your preset") if e.get("preset") else _("Tuned by hand"), "",
                 "%g MHz  %s" % (o["freq_mhz"], band),
                 ("%d kS/s" % o["sr_ks"]) if o.get("sr_ks") else _("Symbol rate: tries them all")]
        if e["lnb_osc_mhz"]:
            lines.append(_("Through an LNB at %d MHz") % e["lnb_osc_mhz"])
        if e.get("preset"):
            lines += ["", _("MENU to change or delete it")]
        self["call"].setText(e["call"])
        self["details"].setText("\n".join(lines))
        self._stream_keys(e)

    # Watching

    def watch(self, hunt=False, entry=None):
        e = entry or self._current()
        if not e or e.get("heading") or self.tuner.busy:
            return
        if e.get("remote_rx") and not e.get("srt"):
            if not cfg.streams.value:
                return
            self.checking_srt, self.batc_said = True, ""
            self["status"].setText(_("%s has no signal now: checking again...") % e["call"])
            return self.srt.refresh()
        if e.get("stream_only"):
            return self.watch_stream()
        rec = getattr(self.session.nav, "RecordTimer", None)
        if rec and rec.isRecording():
            self.session.open(MessageBox, _("The box is recording. Stop the recording first."), MessageBox.TYPE_INFO)
            return
        if recorder.get().holds(e):
            return self._watch_recorded(e)
        if recorder.get().on_air:
            return self._ask_to_stop(_("%s is being recorded, and that holds the satellite tuner. Stop the recording "
                                       "and watch %s?") % (recorder.get().entry["call"], e["call"]),
                                     lambda: self.watch(hunt, e))
        self.back_timer.stop()
        self.stream_timer.stop()
        # The PPM's ffmpeg holds a stream of the tuner on the box's port
        # 8001: let it go first, or the box has no tuner free to scan with.
        if self.bar and self.bar.meter:
            self.bar.meter.stop()
        stop_stray_meters()
        self.watching = None
        self.chat.follow(None)
        self.tuning = e
        self["key_red"].setText(_("Stop"))
        self.tuner.tune(e, cfg.supply.value, hunt)

    def hunt(self):
        self.watch(hunt=True)

    # Recording to a USB stick (Justin, 23 Dec 2026): RECORD starts, STOP
    # stops, on the picture and on the list. The manual has RECORD start or
    # stop: the second press asks first, so a stray one never ends a recording.

    def record(self):
        rec = recorder.get()
        if rec.active:
            return self._ask_to_stop(_("Recording %s: %s so far. Stop it?") % (
                rec.entry["call"], recorder.length_text(rec.seconds())), self.stop_recording, stop_first=False)
        if self._no_disk():
            return
        w = self.watching
        if not w or self.tuner.busy or self.back_timer.isActive():
            return self._tell(_("Nothing to record yet: watch a repeater or a stream first."))
        try:
            job, events = self._record_source(w)
            mounts = recorder.read_mounts()
            disk = recorder.choose(recorder.disks(mounts, _own_record_folder()),
                                   shut=recorder.unopened(recorder.read_partitions(), mounts))
            now = int(time.time())
            title = next((e["title"] for e in events if guide.is_now(e, now)), "")
            how = (_("SRT stream") if w.get("via_srt") else _("BATC stream") if w.get("via_stream")
                   else "%g MHz" % w["output"]["freq_mhz"])
            _look_after_recording(self.session)
            rec.start(job, w, title, "%s, %s" % (w["call"], how), disk)
            rec.note(events)
        except recorder.Problem as e:
            log("record: %s" % e)
            return self._tell(_(str(e)), 10)
        if self.bar:
            self.bar.recording_started()
        else:
            self["status"].setText(_("Recording %s: press STOP to end it") % w["call"])

    def _no_disk(self):
        """Says so when there is nothing to record on or play from."""
        mounts = recorder.read_mounts()
        if recorder.disks(mounts, _own_record_folder()):
            return False
        shut = recorder.unopened(recorder.read_partitions(), mounts)
        log("record: no USB disk; not opened: %s" % shut)
        self._tell(_(recorder.no_disk_text(shut)), 10 if shut else 8)
        return True

    def _record_source(self, w):
        """(job, guide events) for what is being watched."""
        if w.get("via_stream"):
            s = w.get("srt_stream") if w.get("via_srt") else None
            play = getattr(self, "stream_play", None)
            s = play or s or w.get("stream")         # play: the programme chosen with left/right
            if not s:
                raise recorder.Problem("Lynx does not know this stream's address.")
            return recorder.stream_job(s), (sync.get_srt_guide().now_events() if w.get("via_srt") else [])
        ref = self.session.nav.getCurrentlyPlayingServiceReference()
        if ref is None or not ref.toString().startswith("1:"):
            raise recorder.Problem("Nothing to record yet: watch a repeater or a stream first.")
        try:
            events = guide.from_live(self.session.nav.getCurrentService())
        except Exception:
            events = []
        return recorder.AirJob(self.session.nav, ref), events

    def stop_recording(self, quiet=False):
        rec = recorder.get()
        if not rec.active:
            if not quiet and not self._no_disk():
                self._tell(_("Nothing is being recorded."), 3)
            return
        call = rec.entry["call"]
        got = rec.stop()
        if self.bar:
            self.bar.update()
        if quiet:
            return
        if got:
            self._tell(_("Recording of %s saved: %s, %s.\nPress FILE LIST to play it.") % (
                call, recorder.length_text(got[0]), recorder.size_text(got[1])), 6)
        else:
            self._tell(_("Nothing of %s was recorded.") % call)

    def _tell(self, text, timeout=5):
        self.session.open(MessageBox, text, MessageBox.TYPE_INFO, timeout=timeout)

    def _ask_to_stop(self, text, then, stop_first=True):
        def done(yes):
            self._child_closed()
            self._touched()
            if yes:
                if stop_first:
                    self.stop_recording(quiet=True)
                then()
            elif self.bar and self.watching:
                self.bar.set_entry(self.watching)    # CH+/- had put the next one's name up
                self._select_watched()
        self.idle_timer.stop()
        self.session.openWithCallback(done, MessageBox, text, MessageBox.TYPE_YESNO, default=False)

    def _select_watched(self):
        for i, row in enumerate(self["list"].list or []):
            if row[0]["call"] == self.watching["call"] and row[0].get("preset") == self.watching.get("preset"):
                self["list"].setIndex(i)
                return

    def _watch_recorded(self, e):
        """Back on air to the repeater being recorded: no scan, which would
        need the tuner; just its picture again."""
        self.stream_timer.stop()
        self.diag_timer.stop()
        rec = recorder.get()
        self.back_to = dict(plain_entry(e), locked_sr_ks=rec.entry.get("locked_sr_ks"))
        w = self.watching
        if w and not w.get("via_stream"):
            return self._show(dict(self.back_to))
        if playing_stream(self.session):
            self.session.nav.stopService()
            end_stream_players()
            self.back_timer.start(STREAM_RELEASE_MS, True)      # the decoder, as before a tune
        else:
            self._play_recorded()

    def _play_recorded(self):
        rec = recorder.get()
        if not rec.on_air:                          # stopped meanwhile: tune as usual
            return self.watch(entry=self.back_to)
        self.session.nav.playService(rec.job.ref)
        self["status"].setText(_("Watching %s") % self.back_to["call"])
        self._show(self.back_to)

    def recordings(self):
        """FILE LIST, PLAY, or MENU, Recordings."""
        if self._no_disk() or self.tuner.busy or self.back_timer.isActive():
            return
        self.idle_timer.stop()
        self.session.openWithCallback(self._recording_chosen, LynxRecordings)

    def _recording_chosen(self, path=None, picture=False):
        self._child_closed()
        self._touched()
        if picture:
            return self.to_picture() if self.bar is None else None
        if not path:
            return
        self.idle_timer.stop()
        self.diag_timer.stop()                      # its second try would play the stream over the recording
        self.playing_back = True
        self.chat.follow(None)
        if self.bar:
            self.bar.toggle_off()
        else:
            self.hide()
        ref = eServiceReference("1:0:0:0:0:0:0:0:0:0:" + path.replace("%", "%25").replace(":", "%3a"))
        try:
            self.session.openWithCallback(self._played, _player(), ref, recorder.details(path))
        except Exception as e:
            log("recordings: the player: %s" % e)
            self._played()
            self._tell(_("The recording could not be played: %s") % e)

    def _played(self, files=False):
        """The player closed (STOP, TV, EXIT or the end) and put back what
        was on: to the live picture (Justin: TV always goes there), or with
        FILE LIST to the recordings again."""
        self.playing_back = False
        self._child_closed()
        if self.bar:
            self.chat.follow(chat_room(self.watching, self.sync.streams))
            if not self.bar.visible:
                self.bar.toggle()
        else:
            self.show()
            self._touched()
            if not files:
                self.to_picture()
        if files:
            self.recordings()

    def _progress(self, text):
        self._say(text)

    def _say(self, text):
        """Status line here, and on the Lynx bar while you are watching."""
        self["status"].setText(text)
        if self.bar:
            self.bar.notice(text)

    def _show(self, watching):
        """Open the Lynx bar, or move the open one on to what now plays."""
        self.watching = watching
        self._red()
        self.chat.follow(chat_room(watching, self.sync.streams))
        if cfg.dolby.value == "auto":
            apply_dolby()              # the screen may have changed
        if self.bar:
            self.bar.set_entry(watching)
        else:
            self.bar = self.session.openWithCallback(self._bar_closed, LynxBar, watching, self)

    def _tuned(self, ref, sr_ks, error):
        self._red()
        self._selected()               # yellow's label was blank while tuning: put it back
        e = self.tuning
        if not ref:
            # Nothing on air, but the bar now belongs to this repeater, so its
            # yellow plays this one's stream, not the last one's (Justin,
            # 6 Dec 2026: GB3EN no signal, then GB3JT, and yellow did nothing).
            self.watching = dict(e, locked_sr_ks=None)
            if self.bar:
                self.bar.set_entry(self.watching)
            self._say(_("%s: %s") % (e["call"], error))
            return
        self["status"].setText(_("Watching %s at %d kS/s") % (e["call"], sr_ks))
        self._show(dict(e, locked_sr_ks=sr_ks))

    def step(self, by):
        """From the Lynx bar's CH+/CH-: the next repeater in the list, by
        the same route as now where it has one (stream or on air). The bar
        stays up and changes at once; pressing again moves straight on."""
        was_stream = bool(self.watching and self.watching.get("via_stream"))
        rows = self["list"].list
        if not rows:
            return
        if self.tuner.busy:
            self.tuner.cancel()
        self.stream_timer.stop()
        i = self["list"].getIndex()
        for _n in range(len(rows)):        # past the heading and receivers with no signal
            i = (i + by) % len(rows)
            if remote.playable(rows[i][0]):
                break
        else:
            return
        self["list"].setIndex(i)
        e = rows[i][0]
        if self.bar:
            self.bar.set_entry(dict(e, locked_sr_ks=None, pending=True))
        if e.get("stream_only") or (was_stream and (e.get("srt") or e.get("stream"))):
            self.watch_stream()
        else:
            self.watch()

    def programme(self, by=0):
        """From the Lynx bar's left/right: the next programme on the same
        repeater (a scan finds them all). Returns (number, how many) for
        what plays afterwards, or None when there is only one."""
        w = self.watching
        if w and w.get("via_srt") and not self.tuner.busy:
            return self._srt_programme(by)
        progs = self.tuner.programmes
        if (len(progs) < 2 or self.tuner.busy or not self.watching
                or self.watching.get("via_stream")):
            return None
        cur = self._playing()
        cur = cur.toString() if cur else ""
        i = next((n for n, r in enumerate(progs) if same_service(r, cur)), 0)
        if by:
            i = (i + by) % len(progs)
            self.session.nav.playService(eServiceReference(progs[i]))
            log("programme %d of %d: %s" % (i + 1, len(progs), progs[i]))
        return i + 1, len(progs)

    def _srt_programme(self, by=0):
        """Left/right on an SRT stream: the repeater's next programme, each
        its own stream at the hub (gb3jt-1, gb3jt-2), as on air."""
        play = getattr(self, "stream_play", None) or {}
        progs = play.get("programmes") or []
        if len(progs) < 2:
            return None
        i = getattr(self, "srt_prog_i", 0) % len(progs)
        if by:
            i = (i + by) % len(progs)
            self.srt_prog_i = i
            self.stream_play = dict(progs[i], programmes=progs)
            self.auto_retried = False
            self._play_stream()
            log("SRT programme %d of %d: %s" % (i + 1, len(progs), progs[i]["url"]))
        return i + 1, len(progs)

    def _child_closed(self):
        self.child_closed_at = time.time()

    def _bar_closed(self, leave=False):
        self.bar = None
        self._child_closed()
        self._touched()
        if leave:
            self.close()

    def _adopt_playing(self):
        """Lynx opened over a channel it did not start: if it is a repeater
        or a BATC stream on the list, treat it as watched."""
        if self.watching:
            return
        cur = self._playing()
        if cur is None:
            return
        rows = [r[0] for r in self["list"].list]
        try:
            name = self.session.nav.getCurrentService().info().getName()
        except Exception:
            name = ""
        found = match_playing(rows, cur.toString(), name)
        if found:
            self.watching = found
            self["status"].setText(_("Watching %s") % found["call"])
            self._touched()
        self._red()

    def _something_playing(self):
        return self._playing() is not None

    def _hide_list(self):
        self.hidden = True
        self.hide()
        self["unhide"].setEnabled(True)

    def _unhide(self):
        self.hidden = False
        self["unhide"].setEnabled(False)
        self.show()

    def _red(self):
        """Red: Stop while tuning, Close menu (back to the picture) while
        something plays, nothing otherwise. It never leaves Lynx."""
        if self.tuner.busy or self.stream_timer.isActive():
            self["key_red"].setText(_("Stop"))
        elif self.watching or self._something_playing():
            self["key_red"].setText(_("Close menu"))
        else:
            self["key_red"].setText("")

    def _touched(self):
        """Any use of the list: start its 10 s again if something is playing."""
        self.idle_timer.stop()
        if self.watching and self.bar is None:
            self.idle_timer.start(LIST_IDLE_MS, True)

    def _idle(self):
        if self.session.current_dialog is not self:
            return                       # a menu or settings is open: leave it be
        if self.watching and self.bar is None and not self.tuner.busy and not self.stream_timer.isActive():
            self._show(self.watching)

    def back(self):
        """EXIT or red on the list: stop a tune in progress, never leave
        Lynx. Leaving is MENU, Leave Lynx, so a stray press cannot do it."""
        if time.time() - getattr(self, "child_closed_at", 0) < CHILD_CLOSED_GRACE_S:
            return                       # the tail end of the EXIT that closed a menu
        if self.tuner.busy or self.stream_timer.isActive():
            self.stream_timer.stop()
            self.tuner.cancel()
            self["status"].setText(_("Stopped"))
            self._red()
            return
        if self.watching:
            return self._show(self.watching)     # back to the picture
        if self._something_playing():
            return self._hide_list()             # a channel Lynx does not know
        self["status"].setText(_("To leave Lynx: MENU, then Leave Lynx"))

    def to_picture(self):
        """TV: back to the programme (Justin, 23 Dec 2026). Unlike EXIT it
        never stops a tune: the picture is on its way."""
        if self.tuner.busy or self.stream_timer.isActive() or self.hidden:
            return
        if self.watching:
            self._show(self.watching)
        elif self._something_playing():
            self._hide_list()                    # a channel Lynx does not know

    def leave(self):
        """MENU, Leave Lynx: the one way out. What is playing carries on."""
        if recorder.get().active:                # outside Lynx, STOP would not reach it
            return self._ask_to_stop(_("%s is being recorded. Stop the recording and leave Lynx?")
                                     % recorder.get().entry["call"], self.leave)
        self.stream_timer.stop()
        if self.tuner.busy:
            self.tuner.cancel()
        if not self.watching and self.old_service and self._playing() is None:
            self.session.nav.playService(self.old_service)   # put back what was on
        self.close()

    # On the Lynx bar, the same repeater either way without going back to
    # the list (Justin, 2 Nov 2026): green on air, yellow its BATC stream;
    # yellow again on the stream tries the other player.

    def bar_green(self):
        w = self.watching
        if not w or self.tuner.busy or not w.get("via_stream"):
            return                                   # already on air, or tuning
        if w.get("remote_rx"):
            self._say(_("%s is a remote receiver: nothing to tune on air") % w["call"])
            return
        if not w.get("output"):
            self._say(_("%s is on the BATC streamer only: nothing to tune on air") % w["call"])
            return
        e = plain_entry(w)
        if self.bar:
            self.bar.set_entry(dict(e, locked_sr_ks=None, pending=True))
        self.watch(entry=e)

    def bar_yellow(self):
        w = self.watching
        if not w or self.tuner.busy:
            return
        if w.get("via_stream"):
            return self.other_player()
        # From the streams as they are now, not as they were at the tune: on
        # air the entry kept no SRT stream, and yellow went to BATC every time
        # (Justin, 10 Dec 2026). SRT first when it is live, as from the list.
        e = plain_entry(w)
        if not e.get("preset"):
            e["srt"] = self._srt_for(e) or e.get("srt")
        e["stream"] = self._stream_for(e) or e.get("stream")
        if not (e.get("stream") or e.get("srt")):
            self._say(_("%s is not streaming now") % w["call"])
            return
        log("yellow from on air: %s" % ("SRT" if e.get("srt") else "BATC"))
        self.watch_stream(e)

    def watch_stream(self, entry=None, batc=False):
        """Yellow: the repeater's SRT stream when it is live, else its BATC
        stream (Justin, 6 Dec 2026). batc: the BATC one regardless (MENU)."""
        e = entry or self._current()
        if not e or self.tuner.busy:
            return
        s = e.get("srt") if not batc else None
        s = s or e.get("stream")
        if not s:
            return
        self.back_timer.stop()
        self.stream_entry = e
        self.stream_play = s
        self.srt_prog_i = 0
        self.players = (srt.player_chain if s.get("srt") else streams.player_chain)(cfg.player.value)
        self.player_i = 0
        self.auto_retried = False          # Lynx's own second try, once per stream
        self._play_stream()

    # Yellow on the Lynx bar swaps players by hand. Lynx also does it once by
    # itself when the box's video decoder still has no picture 12 s into a
    # stream (decoder_has_picture(): the test found in the 2 Nov 2026 log),
    # and logs every sign of video meanwhile.

    def _play_stream(self):
        e = self.stream_entry
        s = getattr(self, "stream_play", None) or e["stream"]
        self.stype = self.players[self.player_i]
        self.session.nav.playService(eServiceReference(streams.service_ref(s, self.stype)))
        name = streams.PLAYER_NAMES.get(self.stype, self.stype)
        if s.get("srt"):
            self["status"].setText(_("Watching %s over SRT (%s)") % (e["call"], name))
        else:
            self["status"].setText(_("Watching %s on the BATC streamer (%s)") % (e["call"], name))
        self._show(dict(e, locked_sr_ks=None, via_stream=True, via_srt=bool(s.get("srt")),
                        srt_stream=s if s.get("srt") else None,
                        player=self.stype, other_player=len(self.players) > 1))
        self.diag_left = STREAM_DIAG_S
        self.diag_timer.start(1000, True)

    def other_player(self):
        """Yellow on the Lynx bar while on a stream: the next player."""
        if not (self.watching and self.watching.get("via_stream")) or len(getattr(self, "players", ())) < 2:
            return
        self.player_i = (self.player_i + 1) % len(self.players)
        self._play_stream()

    def _diag(self):
        signs = video_signs(self.session)
        log("video check %s: %s" % (self.stype, signs))
        self.diag_left -= 1
        seconds = STREAM_DIAG_S - self.diag_left
        # The first readings can still hold the last programme's size.
        if seconds >= STREAM_PICTURE_FROM_S and decoder_has_picture(signs):
            return
        if seconds >= STREAM_PICTURE_BY_S:
            if not getattr(self, "auto_retried", True) and self.watching and self.watching.get("via_stream"):
                # Sound but no picture: the player joined between keyframes.
                # What yellow does by hand, done once by itself (Justin, 2 Nov 2026).
                self.auto_retried = True
                log("stream: no picture after %d s on %s; trying again" % (seconds, self.stype))
                if len(self.players) > 1:
                    self.player_i = (self.player_i + 1) % len(self.players)
                self._play_stream()
                self._say(_("No picture yet: trying again"))
            return
        if self.diag_left > 0:
            self.diag_timer.start(1000, True)

    # MENU: every choice in one place

    def menu(self):
        e = self._current()
        choices = []
        if e and e.get("preset"):
            choices.append((_("Watch %s") % e["call"], self.watch))
            choices.append((_("Change preset %s") % e["call"], lambda: self.manual(e)))
            choices.append((_("Delete preset %s") % e["call"], lambda: self.delete_preset(e)))
        elif e and e.get("heading"):
            pass
        elif e and e.get("stream_only"):
            if e.get("srt"):
                choices.append((_("Watch %s over SRT") % e["call"], self.watch_stream))
            if e.get("stream"):
                choices.append((_("Watch %s on the BATC streamer") % e["call"],
                                lambda: self.watch_stream(batc=True)))
        elif e:
            choices.append((_("Watch %s on air") % e["call"], self.watch))
            if e.get("srt"):
                choices.append((_("Watch %s over SRT") % e["call"], self.watch_stream))
            if e.get("stream"):
                choices.append((_("Watch %s on the BATC streamer") % e["call"],
                                lambda: self.watch_stream(batc=True)))
            choices.append((_("Watch %s, trying every symbol rate") % e["call"], self.hunt))
        choices.append((_("Tune by hand (frequency and symbol rate)"), self.manual))
        choices.append((_("Add a stream: a BATC name, or an rtmp:// or srt:// address"), self.add_stream))
        if cfg.streams.value:
            choices.append((_("Update the BATC stream status now (0)"), self.update_streams))
            choices.append((_("Check the SRT streams now"), self.srt.refresh))
        choices.append((_("Programme guide (EPG)"), self.guide))
        if recorder.get().active:
            choices.append((_("Stop recording %s") % recorder.get().entry["call"], self.stop_recording))
        elif self.watching:
            choices.append((_("Record %s to the USB stick") % self.watching["call"], self.record))
        choices.append((_("Recordings"), self.recordings))
        choices.append((_("BATC chat: hide or report"), lambda: self.session.open(ChatSafety, self.chat)))
        choices.append((_("User guide"), self.user_guide))
        choices.append((_("Settings"), self.settings))
        choices.append((_("Check for a newer Lynx now"), lambda: updater(self.session).check(manual=True)))
        choices.append((_("Leave Lynx"), self.leave))
        self.idle_timer.stop()
        self.session.openWithCallback(self._menu_chosen, ChoiceBox, title=_("Lynx"), list=choices)

    def guide(self):
        """EPG: the guide for what is playing, over the list."""
        self.idle_timer.stop()
        self.session.openWithCallback(self._guide_closed, LynxGuide)

    def user_guide(self):
        """Portal: how to use Lynx, over the list."""
        self.idle_timer.stop()
        self.session.openWithCallback(self._guide_closed, LynxManual)

    def _guide_closed(self, picture=False):
        self._child_closed()
        self._touched()
        if picture:
            self.to_picture()                    # TV: past the list, to the programme

    def _menu_chosen(self, choice):
        self._child_closed()
        self._touched()
        if choice:
            choice[1]()

    # Tuning by hand, and presets

    def manual(self, preset_entry=None):
        if self.tuner.busy:
            return
        if preset_entry and preset_entry.get("stream_only"):
            return self.add_stream(preset_entry)
        preset = None
        if preset_entry:
            o = preset_entry["output"]
            preset = {"name": preset_entry["call"], "freq_mhz": o["freq_mhz"], "sr_ks": o.get("sr_ks")}
        self.idle_timer.stop()
        self.session.openWithCallback(self._manual_closed, ManualTune, preset)

    def _manual_closed(self, result=None):
        self._child_closed()
        self.presets = repeaters.load_presets()
        self.refresh()
        self._touched()
        if not result:
            return
        what, x = result
        if what == "watch":
            self.watch(entry=x)
        elif what == "saved":
            self._select_preset(x)

    def add_stream(self, preset_entry=None):
        preset = None
        if preset_entry:
            s = preset_entry["stream"]
            preset = ({"name": preset_entry["call"], "stream": s["key"]} if s.get("key")
                      else {"name": preset_entry["call"], "url": s["url"]})
        self.idle_timer.stop()
        self.session.openWithCallback(self._manual_closed, AddStream, preset)

    def _select_preset(self, name):
        for i, row in enumerate(self["list"].list):
            if row[0].get("preset") and row[0]["call"].lower() == name.lower():
                self["list"].setIndex(i)
                return

    def delete_preset(self, e):
        def done(yes):
            self._child_closed()
            if yes:
                self.presets = repeaters.drop_preset(repeaters.load_presets(), e["call"])
                try:
                    repeaters.save_presets(self.presets)
                except (IOError, OSError) as err:
                    self["status"].setText(_("Could not save the presets: %s") % err)
                self.refresh()
        self.session.openWithCallback(done, MessageBox, _("Delete the preset %s?") % e["call"],
                                      MessageBox.TYPE_YESNO, default=False)

    # Settings

    def settings(self):
        if not self.tuner.busy:
            self.idle_timer.stop()
            self.session.openWithCallback(self._settings_closed, LynxSettings)

    def _welcome(self):
        """The first time Lynx opens, its settings, so the locator and Open
        Lynx at start-up are not missed. Not for a box already set up."""
        if cfg.welcomed.value:
            return
        cfg.welcomed.value = True
        cfg.welcomed.save()
        configfile.save()
        if not cfg.locator.value.strip():
            self.welcome_timer.start(300, True)      # once the list is on screen

    def _welcome_now(self):
        if self.session.current_dialog is self and not self.tuner.busy:
            self.idle_timer.stop()
            self.session.openWithCallback(self._settings_closed, LynxSettings, True)

    def _settings_closed(self, *args):
        self._child_closed()
        self.refresh()
        self._touched()


# The badges, left to right, 50 px nearer MER than they were (Justin, 10 Dec
# 2026): LynxFax (red, as the button that opens it), video, sound, EPG (blue).
TXT_X, VID_X, SND_X, EPG_X = 712, 836, 984, 1102
BADGE_GAP = 12        # between the town and distance and the first badge
WHERE_END = VID_X - BADGE_GAP   # where the town and distance stop without LynxFax
SIGNAL_X = EPG_X + 88           # MER, right-aligned up to 1650
CALL_W = 330          # the large name (was 420): room for the badges (Justin, 8 Dec 2026)


def _bar_skin(with_ppm):
    """The Lynx bar, with the PPM at its left end when it is shown (the
    text moves along to make room) and the magic eye at the right."""
    x = 150 if with_ppm else 40
    ppm = ""
    if with_ppm:
        # All four layers are named widgets: Enigma2 creates named widgets in
        # the order the screen adds them, and plain ePixmaps after all of
        # them, on top (Screen.createGUIScreen). As ePixmaps the housing and
        # screw hid the needles (1 Nov 2026).
        ppm = ('<widget zPosition="1" name="ppm_housing" position="24,10" size="110,110" alphatest="blend" pixmap="%s"/>'
               '<widget zPosition="1" name="ppm_green" position="24,10" size="110,110" alphatest="blend" pixmaps="%s"/>'
               '<widget zPosition="1" name="ppm_red" position="24,10" size="110,110" alphatest="blend" pixmaps="%s"/>'
               '<widget zPosition="1" name="ppm_screw" position="24,10" size="110,110" alphatest="blend" pixmap="%s"/>' % (
                   PPM_PIXMAPS["housing"], ",".join(PPM_PIXMAPS["green"]), ",".join(PPM_PIXMAPS["red"]),
                   PPM_PIXMAPS["screw"]))
    return _scale("""
<screen name="LynxBar" position="60,930" size="1800,130" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="12,130" backgroundColor="#00d0021b"/>
""" + ppm + """
  <widget zPosition="1" name="call" position="%d,8" size="%d,70" font="Regular;54" noWrap="1" foregroundColor="#00ffffff" backgroundColor="#00141414"/>
  <widget zPosition="1" name="where" position="%d,8" size="%d,70" font="Regular;36" valign="center" noWrap="1" foregroundColor="#00ffffff" backgroundColor="#00141414"/>
  <widget zPosition="1" name="txt_badge" position="%d,24" size="116,40" font="Regular;24" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="vid_badge" position="%d,24" size="140,40" font="Regular;24" noWrap="1" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#00304860"/>
  <widget zPosition="1" name="snd_badge" position="%d,24" size="110,40" font="Regular;24" noWrap="1" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#00404048"/>
  <widget zPosition="1" name="epg_badge" position="%d,24" size="78,40" font="Regular;26" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#007b2fbe"/>
  <widget zPosition="1" name="signal" position="%d,8" size="%d,70" font="Regular;36" halign="right" valign="center" foregroundColor="#00ffd200" backgroundColor="#00141414"/>
  <widget zPosition="1" name="tech" position="%d,78" size="%d,44" font="Regular;28" valign="center" foregroundColor="#00c0c0c0" backgroundColor="#00141414"/>
  <widget zPosition="1" name="hint" position="1240,78" size="410,44" font="Regular;20" halign="right" valign="center" foregroundColor="#00909090" backgroundColor="#00141414"/>
  <widget zPosition="2" name="rec_badge" position="1240,80" size="410,40" font="Regular;24" noWrap="1" halign="center" valign="center" foregroundColor="#00d0021b" backgroundColor="#00ffffff"/>
""" % (x, CALL_W, x + CALL_W + 10, WHERE_END - (x + CALL_W + 10), TXT_X, VID_X, SND_X, EPG_X,
       SIGNAL_X, 1650 - SIGNAL_X, x, 1240 - x) + (
        '<widget zPosition="1" name="eye" position="1670,10" size="110,110" alphatest="blend" pixmaps="%s"/>' % ",".join(EYE_PIXMAPS)
        if EYE_PIXMAPS else "") + """
</screen>""")


BAR_SKIN = _bar_skin(False)
BAR_SKIN_PPM = _bar_skin(True) if PPM_PIXMAPS else BAR_SKIN


def live_mark(e):
    """The list's LIVE column: SRT when the SRT stream is live, LIVE for a
    BATC stream, else nothing."""
    if e.get("srt"):
        return _("SRT")
    return _("LIVE") if e.get("stream") else ""


def plain_entry(watching):
    """The list's row for what is being watched, without how it is watched."""
    return dict((k, v) for k, v in watching.items()
                if k not in ("via_stream", "via_srt", "srt_stream", "player", "other_player", "locked_sr_ks", "pending"))


def bar_hint(entry):
    """The Lynx bar's key hint: what green and yellow do from here."""
    if entry.get("via_stream"):
        swap = _("YELLOW player") if entry.get("other_player") else ""
        if entry.get("output"):
            return "  ".join(x for x in (_("GREEN on air"), swap, _("EXIT list")) if x)   # the hint is 410 px wide
        return "  ".join(x for x in (_("CH+/- next"), swap, _("EXIT list")) if x)
    if entry.get("srt") or entry.get("stream"):
        return _("YELLOW stream  CH+/- next  EXIT list")
    return _("CH+/- next   OK hide   EXIT list")


def teletext_hint(hint):
    """The bar's hint with LynxFax first: "press the red button". EXIT list
    makes way (the hint is 410 px wide); EXIT still works."""
    for tail in ("   " + _("EXIT list"), "  " + _("EXIT list")):
        hint = hint.replace(tail, "")
    return _("RED LynxFax") + "   " + hint


def chat_room(entry, listed=()):
    """The BATC stream whose chat goes with what is watched, on air or as a
    stream: the row's own stream, or else the one named after its callsign
    in BATC's list even when it is not streaming now. None if neither."""
    entry = entry or {}
    if entry.get("remote_rx"):
        return None                        # a receiver is not its owner's BATC stream
    s = entry.get("stream")
    if not isinstance(s, dict) and not entry.get("manual"):
        s = streams.chat_for(listed or [], entry.get("call"))
    return s.get("key") if isinstance(s, dict) else None


_BUBBLE_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "bubble")
CHAT_SLOTS = 3                         # bubbles on screen at once, newest at the bottom
CHAT_W = 640                           # as tools/make_bubble.py draws them, at Full HD
BUBBLE = {"pad": 16, "who": 38, "line": 36, "tail": 12, "tip": 14, "lines": 8, "inset": 26,
          "left": 34, "right": 48, "blue": "#000a84ff"}


def _bubble_pixmaps():
    """The bubbles' two ends, (left, right) for 1 to 8 lines; None if missing.
    A plain blue box between them is as wide as the message."""
    if not MultiPixmap:
        return None
    folder = _BUBBLE_DIR if _factor() > 0.8 else os.path.join(_BUBBLE_DIR, "hd")
    n = range(1, BUBBLE["lines"] + 1)
    left = [os.path.join(folder, "left_%d.png" % k) for k in n]
    right = [os.path.join(folder, "right_%d.png" % k) for k in n]
    return (left, right) if all(os.path.exists(p) for p in left + right) else None


BUBBLE_PIXMAPS = _bubble_pixmaps()


def _bubble_lines(height, line):
    """Lines of text in a message 'height' pixels tall: rounded up (a part
    line is still a line to show), 1 to the tallest bubble."""
    import math
    return max(1, min(BUBBLE["lines"], int(math.ceil(height / float(line) - 0.3))))


def _chat_skin():
    b, text_w = BUBBLE, CHAT_W - BUBBLE["tip"] - 2 * BUBBLE["inset"]
    tallest = b["pad"] * 2 + b["who"] + b["line"] * b["lines"] + b["tail"]
    slots = ""
    for i in range(CHAT_SLOTS):
        slots += '<widget name="mid%d" position="0,0" size="%d,100" zPosition="1" backgroundColor="%s"/>' % (
            i, CHAT_W, b["blue"])
        if BUBBLE_PIXMAPS:
            slots += ('<widget name="left%d" position="0,0" size="%d,%d" zPosition="1" alphatest="blend" pixmaps="%s"/>'
                      '<widget name="right%d" position="0,0" size="%d,%d" zPosition="1" alphatest="blend" pixmaps="%s"/>'
                      % (i, b["left"], tallest, ",".join(BUBBLE_PIXMAPS[0]),
                         i, b["right"], tallest, ",".join(BUBBLE_PIXMAPS[1])))
        slots += ('<widget name="who%d" position="%d,%d" size="%d,%d" zPosition="2" font="Regular;26" noWrap="1" '
                  'foregroundColor="#00d6e8ff" transparent="1"/>'
                  '<widget name="said%d" position="%d,%d" size="%d,400" zPosition="2" font="Regular;30" '
                  'foregroundColor="#00ffffff" transparent="1"/>') % (
                      i, b["inset"], b["pad"], text_w, b["who"], i, b["inset"], b["pad"] + b["who"], text_w)
    return _scale('<screen name="LynxChat" position="1240,40" size="%d,820" zPosition="5" flags="wfNoBorder" '
                  'backgroundColor="#ff000000">%s</screen>' % (CHAT_W, slots))


class ChatBubbles(Screen):
    """New BATC chat messages over the picture in blue bubbles, like texts
    on a phone: right-aligned, as wide as the message, each up 10 s (a
    second more for each line past two), then gone."""

    skin = _chat_skin()
    GAP = 12                                         # between bubbles, Full HD pixels

    def __init__(self, session):
        Screen.__init__(self, session)
        import threading
        for i in range(CHAT_SLOTS):
            self["mid%d" % i] = Label()
            if BUBBLE_PIXMAPS:
                self["left%d" % i] = MultiPixmap()
                self["right%d" % i] = MultiPixmap()
            self["who%d" % i] = Label()
            self["said%d" % i] = Label()
        self.lock = threading.Lock()
        # Not "shown": Screen uses that name for whether it is on screen
        # (the first try crashed on it, 2 Nov 2026).
        self.incoming, self.bubbles = [], []        # bubbles: [name, text, hhmm, until]
        self.paused = False                          # the Lynx list is up: no bubbles over it
        self.timer, self._t = _timer(self._tick)
        self.onClose.append(self.timer.stop)
        self.timer.start(500, False)

    def heard(self, name, text, hhmm):
        """From the chat listener's thread: handed over on the next tick."""
        with self.lock:
            self.incoming.append((name, text, hhmm))

    def clear(self):
        with self.lock:
            self.incoming = []
        self.bubbles = []
        self._layout()

    def _tick(self):
        with self.lock:
            new, self.incoming = self.incoming, []
        now = time.time()
        changed = bool(new)
        for name, text, hhmm in new:
            self.bubbles.append([name, text, hhmm, None])
        if len(self.bubbles) > CHAT_SLOTS:
            self.bubbles = self.bubbles[-CHAT_SLOTS:]
        keep = [b for b in self.bubbles if b[3] is None or b[3] > now]
        if len(keep) != len(self.bubbles):
            self.bubbles, changed = keep, True
        if changed:
            self._layout()

    def _parts(self, i):
        names = ["mid", "who", "said"] + (["left", "right"] if BUBBLE_PIXMAPS else [])
        return [self["%s%d" % (n, i)] for n in names]

    def _layout(self):
        from .chat import show_for
        b = BUBBLE
        f = _factor()
        px = lambda v: int(round(v * f))
        text_w = CHAT_W - b["tip"] - 2 * b["inset"]
        y, now = 0, time.time()
        self._fit(px, text_w)
        for i in range(CHAT_SLOTS):
            parts = self._parts(i)
            mid, who, said = parts[:3]
            if i >= len(self.bubbles) or said.instance is None:
                for w in parts:
                    w.hide()
                continue
            msg = self.bubbles[i]
            who.instance.resize(eSize(px(text_w), px(b["who"])))
            who.setText("%s   %s" % (msg[0], msg[2]))
            said.instance.resize(eSize(px(text_w), px(b["line"] * 30)))
            said.setText(msg[1])
            size = said.instance.calculateSize()
            # Longer than the tallest bubble: cut at a word, with "..." (Justin,
            # 2 Nov 2026: long messages were cut off). Once, then kept.
            while size.height() > px(b["line"] * b["lines"]) + px(b["line"]) // 2 and " " in msg[1]:
                body = msg[1][:-3] if msg[1].endswith("...") else msg[1]
                msg[1] = body.rsplit(" ", 1)[0].rstrip(".,;:") + "..."
                said.setText(msg[1])
                size = said.instance.calculateSize()
            lines = _bubble_lines(size.height(), px(b["line"]))
            if msg[3] is None:                    # its clock starts when it first shows
                msg[3] = now + show_for(lines)
            # As wide as the longer of the name line and the message; a message
            # of more than one line keeps the full width, as a narrower box
            # wraps it onto more lines than were counted (Justin, 2 Nov 2026:
            # "not scaling past 3 lines").
            text = min(px(text_w), max(size.width(), who.instance.calculateSize().width()) + px(4))
            if lines > 1:
                text = px(text_w)
            body_w = max(text + 2 * px(b["inset"]), px(b["left"] + b["right"] - b["tip"] + 8))
            body_h = px(b["pad"] * 2 + b["who"] + b["line"] * lines)
            x = px(CHAT_W - b["tip"]) - body_w          # right-aligned, the tail to its right
            if BUBBLE_PIXMAPS:
                left, right = parts[3], parts[4]
                left.setPixmapNum(lines - 1)
                right.setPixmapNum(lines - 1)
                left.instance.move(ePoint(x, px(y)))
                right.instance.move(ePoint(x + body_w - px(b["right"] - b["tip"]), px(y)))
                mid.instance.move(ePoint(x + px(b["left"]), px(y)))
                mid.instance.resize(eSize(body_w - px(b["left"]) - px(b["right"] - b["tip"]), body_h))
            else:                                     # no pictures: a plain blue box
                mid.instance.move(ePoint(x, px(y)))
                mid.instance.resize(eSize(body_w, body_h))
            who.instance.move(ePoint(x + px(b["inset"]), px(y + b["pad"])))
            who.instance.resize(eSize(text, px(b["who"])))
            said.instance.move(ePoint(x + px(b["inset"]), px(y + b["pad"] + b["who"])))
            # A little over the lines' height: the last line's descenders (g, y,
            # p) were clipped (Justin, 13 Nov 2026). It stays inside the bubble's
            # bottom padding.
            said.instance.resize(eSize(text, px(b["line"] * lines + b["pad"] // 2)))
            for w in parts:
                w.show()
            y += b["pad"] * 2 + b["who"] + b["line"] * lines + b["tail"] + self.GAP
        if self.bubbles and not self.paused:
            self.show()
        else:
            self.hide()

    TALL = 820                                       # the overlay's height, Full HD pixels

    def _fit(self, px, text_w):
        """Oldest bubbles go early when three long ones would not fit in the
        overlay (as on Lynx-Tx): the newest message always shows whole."""
        b, said = BUBBLE, self["said0"]
        if said.instance is None:
            return
        while len(self.bubbles) > 1:
            total = 0
            for msg in self.bubbles:
                said.instance.resize(eSize(px(text_w), px(b["line"] * 30)))
                said.setText(msg[1])
                h = said.instance.calculateSize().height()
                lines = _bubble_lines(h, px(b["line"]))
                total += b["pad"] * 2 + b["who"] + b["line"] * lines + b["tail"] + self.GAP
            if total - self.GAP <= self.TALL:
                return
            self.bubbles.pop(0)

    def pause(self, paused):
        self.paused = paused
        self._layout()


class ChatOverlay(object):
    """The bubbles and the listener for the stream being watched."""

    START_MS = 6000                    # let the picture start first (Justin: streams were slower to start)

    def __init__(self, session):
        import collections
        import threading
        from .chat import RECENT, load_hidden
        self.session, self.room, self.listener = session, None, None
        self.dialog = session.instantiateDialog(ChatBubbles)
        self.later, self._l = _timer(self._start)
        self.hidden = load_hidden()
        self.recent = collections.deque(maxlen=RECENT)   # (name, text, hhmm), for hide or report
        self.lock = threading.Lock()

    def heard(self, name, text, hhmm):
        """From the listener's thread: kept for the hide or report screen,
        and shown unless the viewer has hidden that sender."""
        from .chat import is_hidden
        with self.lock:
            self.recent.append((name, text, hhmm))
        if not is_hidden(name, self.hidden):
            self.dialog.heard(name, text, hhmm)

    def messages(self):
        with self.lock:
            return list(self.recent)

    def set_hidden(self, names):
        from .chat import save_hidden
        self.hidden = list(names)
        try:
            save_hidden(self.hidden)
        except (IOError, OSError) as e:
            log("chat: could not save hidden senders: %s" % e)

    def follow(self, room):
        if not cfg.chat.value:
            room = None
        if room == self.room:
            return
        if self.listener:
            self.listener.stop()
            self.listener = None
        self.later.stop()
        self.room = room
        self.dialog.clear()
        if room:
            self.later.start(self.START_MS, True)

    def _start(self):
        if not self.room or self.listener:
            return
        from .chat import Listener
        try:
            self.listener = Listener(self.room, self.heard, log)
            self.listener.start()
        except ValueError:
            self.listener = None

    def close(self):
        self.later.stop()
        self.follow(None)
        self.dialog.hide()
        self.session.deleteDialog(self.dialog)


class StationCaption(Screen):
    """The station on the repeater now, as a lower-third caption over the
    picture (Justin, 21 Dec 2026: "just a pop up with the call-sign" and
    name, not the whole bar), like a broadcaster's name strap: the
    callsign in yellow, the first name in white, on a dark panel above
    where the Lynx bar sits. Shown when Lynx-Tx's On air now names a new
    station in the guide, then gone after CAPTION_MS."""

    skin = _scale(
        '<screen name="LynxCaption" position="60,790" size="1000,110" zPosition="6" '
        'flags="wfNoBorder" backgroundColor="#ff000000">'
        '<eLabel position="0,0" size="1000,110" zPosition="1" backgroundColor="#20102a5c"/>'
        '<eLabel position="0,0" size="12,110" zPosition="2" backgroundColor="#00f5c518"/>'
        '<widget name="call" position="36,14" size="420,82" zPosition="3" font="Regular;64" '
        'foregroundColor="#00f5c518" transparent="1" noWrap="1" valign="center"/>'
        '<widget name="name" position="470,14" size="510,82" zPosition="3" font="Regular;56" '
        'foregroundColor="#00ffffff" transparent="1" noWrap="1" valign="center"/>'
        '</screen>')

    def __init__(self, session):
        Screen.__init__(self, session)
        self["call"] = Label("")
        self["name"] = Label("")
        self.timer, self._t = _timer(self.hide)
        self.onClose.append(self.timer.stop)

    def station(self, title):
        """title: "G8YTZ Justin" (callsign first, as Lynx-Tx writes it)."""
        call, _sp, name = title.partition(" ")
        self["call"].setText(call)
        self["name"].setText(name.strip())
        try:                              # the name straight after the callsign as drawn
            w = self["call"].instance.calculateSize().width()
            x = self["call"].instance.position().x()
            self["name"].instance.move(ePoint(x + w + _px(28), self["name"].instance.position().y()))
        except Exception:
            pass
        self.show()
        self.timer.start(CAPTION_MS, True)


def _px(n):
    return int(round(n * _factor()))


class LynxBar(Screen):
    skin = BAR_SKIN

    def __init__(self, session, entry, owner=None):
        # The PPM's widgets only when it is shown: its own skin name, so the
        # two layouts are never mixed up.
        # Python 3 only: the layers rely on the screen keeping the order they
        # were added in, which Python 2's dictionaries do not.
        self.with_ppm = bool(cfg.ppm.value and PPM_PIXMAPS and sys.version_info >= (3, 7))
        if self.with_ppm:
            self.skin, self.skinName = BAR_SKIN_PPM, "LynxBarPPM"
        Screen.__init__(self, session)
        self.entry, self.owner = entry, owner
        self.notice_text = None
        big, beside = title_text(entry, {})
        self["call"] = Label(big)
        self["where"] = Label(beside)
        self["tech"] = Label(self._tech({}))
        self["signal"] = Label()
        self["epg_badge"] = Label(_("EPG"))      # a guide is there: the EPG key shows it (Justin, 6 Dec 2026)
        self.epg_shown = True
        # The sound: AC3, AC3 5.1, AAC, MP2... (Justin, 8 Dec 2026), on air and on streams.
        self["snd_badge"] = Label()
        self.snd_text = None
        # The video: HEVC 4K, AVC HD... in place of the picture size on the second line.
        self["vid_badge"] = Label()
        self.vid_text = None
        # LynxFax (Justin, 10 Dec 2026): the repeater sends teletext. TEXT
        # or red opens it, the hint says so, and the bar pops up once a tune
        # to tell anyone watching: "press the red button".
        self["txt_badge"] = Label(_("LynxFax"))
        self.txt_text = None
        self.txt_told = False
        # A bound method: Enigma2 exec()s anything else in onLayoutFinish
        # as a string (Screen.createGUIScreen), and a lambda crashed the GUI.
        self.onLayoutFinish.append(self._epg_hide)    # until a guide is seen
        self.onLayoutFinish.append(self._snd_hide)    # until the sound is known
        self.onLayoutFinish.append(self._vid_hide)
        self.onLayoutFinish.append(self._txt_hide)
        self["hint"] = Label()
        # While recording, over the hint: REC, what, how long, and STOP.
        self["rec_badge"] = Label()
        self.rec_text = None
        self.onLayoutFinish.append(self._rec_badge)
        self["record"] = _record_actions(
            lambda: self.owner and self.owner.record(),
            lambda: self.owner and self.owner.stop_recording(),
            lambda: self.owner and self.owner.recordings())
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {
            "ok": self.toggle,
            "green": lambda: self.owner and self.owner.bar_green(),
            "yellow": lambda: self.owner and self.owner.bar_yellow(),
            "red": self.teletext,
            "cancel": lambda: self.close(False),
        }, -1)
        self["teletext"] = _teletext_actions(self.teletext)
        # CH+/CH- and the up/down arrows step through Lynx's own list. The
        # channel keys' action names differ between images, so all are bound.
        nxt, prv = lambda: self._zap(1), lambda: self._zap(-1)
        self["zap"] = ActionMap(["DirectionActions", "InfobarChannelSelection", "ChannelSelectBaseActions"], {
            "up": prv, "down": nxt,
            "zapUp": prv, "zapDown": nxt,
            "switchChannelUp": prv, "switchChannelDown": nxt,
            "nextBouquet": nxt, "prevBouquet": prv,
            # Left/right: the other programmes on the same repeater.
            "left": lambda: self._programme(-1), "right": lambda: self._programme(1),
        }, -1)
        self["epg"] = _epg_actions(lambda: self.session.open(LynxGuide))
        self["portal"] = _portal_actions(lambda: self.session.open(LynxManual))
        self.visible = True
        # Now and next (Justin, 5 Nov 2026): OK cycles the bar, then now and
        # next in place of the technical line, then hidden, as Enigma2's own
        # info bar does; the now and next step only when the repeater sends a
        # guide. The bar pops up for a while when the programme changes.
        self.guide_mode, self.guide_line, self.now_key = False, "", None
        self.quiet_since = None           # nothing on now since (guide.follow)
        self.programme_title = ""         # the last programme on now that was not a station
        self.popped = False
        self.pop_timer, self._popc = _timer(self._pop_end)
        self.onClose.append(self.pop_timer.stop)
        self.caption = session.instantiateDialog(StationCaption)
        self.onClose.append(self._caption_close)
        self.onClose.append(lambda: sync.get_srt_guide().want(None))
        self.timer, self._tc = _timer(self.update)
        self.onShown.append(self._start)
        self.onClose.append(self.timer.stop)
        # The magic eye: SNR above what the locked MODCOD needs.
        self.modcod = {}
        self.eye_amount, self.eye_shown = 0.0, None
        if EYE_PIXMAPS:
            self["eye"] = MultiPixmap()
            self.eye_timer, self._et = _timer(self._eye)
            self.onClose.append(self.eye_timer.stop)
        # The PPM: needles at rest until the sound is metered.
        self.meter, self.ppm_shown, self.ppm_on = None, (None, None), True
        if self.with_ppm:
            from Components.Pixmap import Pixmap
            self["ppm_housing"] = Pixmap()          # bottom to top, in this order
            self["ppm_green"] = MultiPixmap()
            self["ppm_red"] = MultiPixmap()
            self["ppm_screw"] = Pixmap()
            self.meter = PPMMeter()
            self.ppm_timer, self._pt = _timer(self._ppm)
            self.onClose.append(self.ppm_timer.stop)
            self.onClose.append(self.meter.stop)

    def _zap(self, by):
        if self.owner:
            if not self.visible:
                self.toggle()
            self.owner.step(by)

    def _programme(self, by):
        if not self.owner:
            return
        if not self.visible:
            self.toggle()
        if self.owner.programme(by):
            self.update()

    def set_entry(self, entry):
        """Now showing something else (or about to)."""
        self.entry, self.notice_text = entry, None
        self.guide_mode, self.guide_line, self.now_key = False, "", None
        self.quiet_since, self.programme_title = None, ""
        self.txt_told = False             # a new tune: say LynxFax again if it has it
        if entry.get("pending"):
            self.notice_text = _("Tuning...")
        self.update()

    def notice(self, text):
        """Progress or a problem, shown in place of the technical line until
        the next repeater plays."""
        self.notice_text = text
        self.update()

    def _start(self):
        self.update()
        self.timer.start(1000, False)
        if self.meter:
            self.ppm_timer.start(PPM_MS, False)
        if EYE_PIXMAPS:
            self.eye_timer.start(EYE_MS, False)

    def _on_air(self):
        return not (self.entry.get("via_stream") or self.entry.get("pending") or self.notice_text)

    def _margin(self, db):
        return margin_db(db, self.modcod.get("modulation"), self.modcod.get("fec"),
                         self.modcod.get("system", "DVB-S2"))

    def _eye(self):
        if not self.visible:
            return
        on_air = self._on_air()
        db, q, locked = signal(self.session) if on_air else (None, None, False)
        dbm = level(self.session) if on_air and locked else None
        target = eye_closure(locked, db, self._margin(db), dbm)
        self.eye_amount += EYE_EASE * (target - self.eye_amount)
        n = eye_frame(self.eye_amount, bool(locked))
        if n == self.eye_shown:
            return                        # same picture: nothing to do
        self.eye_shown = n
        log("eye %s: snr %s margin %s dbm %s mod %s fec %s target %.2f" % (
            n, db, self._margin(db), dbm, self.modcod.get("modulation"), self.modcod.get("fec"), target))
        self["eye"].setPixmapNum(EYE_FRAMES if n == "off" else n)

    def _ppm_source(self):
        """What the PPM should meter: the on-air programme playing, from its
        demux (with the box's own stream on port 8001 to fall back on), or
        nothing (streams: not yet, it would mean a second connection to BATC)."""
        if self.entry.get("via_stream") or self.entry.get("pending") or self.notice_text:
            return None
        try:
            ref = self.session.nav.getCurrentlyPlayingServiceReference()
            ref = ref and ref.toString()
        except Exception:
            return None
        if not ref or not ref.startswith("1:"):
            return None
        url = "http://127.0.0.1:8001/" + ref
        try:
            from .ppm import tap_plan
            service = self.session.nav.getCurrentService()
            stream = service and service.stream()
            plan = tap_plan(stream and stream.getStreamingData())
        except Exception:
            plan = None
        if plan:
            return ("tap", plan, url)
        # Just after a tune the service may not yet say its PIDs: wait for
        # them rather than start on port 8001 and switch a second later
        # (seen 2 Nov 2026). Port 8001 only where the demux will not open.
        return ("url", url) if self.meter and self.meter.tap_failed else None

    def _show_ppm(self, show):
        """Shows or hides the PPM, sliding the text along to match the
        skin's layout with or without it."""
        if show == self.ppm_on or self["call"].instance is None:
            return
        self.ppm_on = show
        for name in ("ppm_housing", "ppm_green", "ppm_red", "ppm_screw"):
            if show:
                self[name].show()
            else:
                self[name].hide()
        x, f = (150 if show else 40), _factor()
        self.where_at = None              # _fit_where places the town again
        for name, left, width in (("call", x, CALL_W), ("where", x + CALL_W + 10, WHERE_END - (x + CALL_W + 10)),
                                  ("tech", x, 1240 - x)):
            inst = self[name].instance
            if inst is not None:
                inst.move(ePoint(int(round(left * f)), inst.position().y()))
                inst.resize(eSize(int(round(width * f)), inst.size().height()))

    def _ppm(self):
        if not self.visible:
            return
        from .ppm import frame as ppm_frame
        left, right = self.meter.positions()
        shown = (ppm_frame(left), ppm_frame(right))
        if shown != self.ppm_shown:
            self.ppm_shown = shown
            self["ppm_red"].setPixmapNum(shown[0])
            self["ppm_green"].setPixmapNum(shown[1])

    def update(self):
        # Live values every second: what was actually locked and decoded,
        # never the list's idea of FEC or codec.
        self._rec_badge()
        if self.owner and self.owner.playing_back:
            if self.meter:
                self.meter.stop()
            return                        # a recording is on screen: nothing here is about it
        if self.meter:
            # Streams cannot be metered (no copy of their sound to take), so
            # the meter goes and the text closes up (Justin, 2 Nov 2026).
            self._show_ppm(not self.entry.get("via_stream"))
            url = self._ppm_source()
            if url:
                self.meter.start(url)
            else:
                self.meter.stop()
        prog = self.owner.programme() if self.owner and not self.entry.get("pending") else None
        waiting = self.entry.get("pending") or self.notice_text
        self._guide(waiting)
        self._sound(waiting)
        ttx = self._teletext_badge(waiting)
        if prog:
            hint = _("< > programme %d/%d   CH+/- next   EXIT list") % prog
        else:
            hint = bar_hint(self.entry)
            if self.guide_line and not self.guide_mode:
                hint = hint.replace(_("OK hide"), _("OK now/next"))
        if ttx:
            hint = teletext_hint(hint)
        self["hint"].setText(hint)
        p = {} if waiting else live(self.session)
        self.modcod = p
        self._video(waiting, p)
        big, beside = title_text(self.entry, p)
        self["call"].setText(big)
        self["where"].setText(beside)
        self._fit_where(bool(self.txt_text))   # after the name, which may have changed
        if waiting:
            self["signal"].setText("")
            self["tech"].setText(self.notice_text or "")
            return
        if self.entry.get("via_stream"):
            self["signal"].setText(_("SRT stream") if self.entry.get("via_srt") else _("BATC stream"))
        else:
            db = signal(self.session)[0]
            self["signal"].setText(signal_text(self.session, self._margin(db)))
        if self.guide_mode and self.guide_line:
            self["tech"].setText(self.guide_line)
        else:
            self["tech"].setText(self._tech(p))

    def _guide(self, waiting):
        """The live now and next, read each second; pops the bar up when
        the programme changes. On an SRT stream, the guide Lynx reads from
        the stream itself (sync.SrtGuide); nothing on a BATC stream or while
        tuning."""
        events = []
        srt_guide = sync.get_srt_guide()
        srt_guide.want(self.entry.get("srt_stream") if self.entry.get("via_srt") else None)
        if self.entry.get("via_srt"):
            if not waiting:
                srt_guide.keep_up()
                events = srt_guide.now_events()
        elif not (waiting or self.entry.get("via_stream")):
            try:
                events = guide.from_live(self.session.nav.getCurrentService())
            except Exception:
                events = []
        now = int(time.time())
        self._epg_badge(bool(events))
        self.guide_line = guide.now_next(events, now) if events else ""
        if not self.guide_line:
            self.guide_mode = False
        if waiting:
            return
        was = self.now_key
        pop, self.now_key, self.quiet_since = guide.follow(self.now_key, events, now,
                                                           self.quiet_since)
        if self.now_key != was:           # to follow On air now on the box (21 Dec 2026)
            cur = [e for e in events if guide.is_now(e, now)]
            log("guide now: %r (was %r), text %r, pop %s, bar %s" % (
                self.now_key, was, cur[0].get("short") if cur else None, pop, self.visible))
        station = guide.on_air_station(events, now)
        title = "" if station else next((e["title"] for e in events if guide.is_now(e, now)), "")
        if pop and station:
            log("on air now: %s" % station)
            self.caption.station(station)   # a caption, not the whole bar
        elif pop and title != self.programme_title:
            self._pop()
        # The same programme again is not news: back after a station, or the
        # guide flipping between its two parts (the box's log, 23 Dec 2026).
        self.programme_title = title or self.programme_title

    def _epg_hide(self):
        self._epg_badge(False)

    def _txt_hide(self):
        self._badge("txt", "")

    def _teletext_pid(self, waiting):
        """The teletext PID of what is playing, or None: from the player
        (Enigma2's PMT on air; the box's own stream player too), else from
        the stream's own PMT as Lynx read it (the PPM's demux tap on air,
        the guide reads over SRT: gstplayer reports none, 10 Dec 2026).
        Never on a BATC stream, which carries none."""
        if waiting:
            return None
        if self.entry.get("via_stream") and not self.entry.get("via_srt"):
            return None
        # Over SRT only the stream's own PMT: the player's figure is left
        # over from the last tune on air (10 Dec 2026).
        pid = None if self.entry.get("via_srt") else teletext_pid(self.session.nav.getCurrentService())
        how = "player"
        if pid is None:
            seen = {}
            if self.entry.get("via_srt"):
                seen = sync.get_srt_guide().sound_info()
            elif self.meter:
                seen = self.meter.sound_info()
            pid, how = seen.get("teletext"), "stream"
        if (pid, how) != getattr(self, "txt_seen", None):
            self.txt_seen = (pid, how)
            log("teletext: %s" % ("PID %d, from the %s (%s)" % (pid, how, "SRT" if self.entry.get("via_srt") else "on air")
                                  if pid else "none seen"))
        return pid

    def _has_teletext(self, waiting):
        return self._teletext_pid(waiting) is not None

    def _teletext_badge(self, waiting):
        on = self._has_teletext(waiting)
        try:
            self._badge("txt", _("LynxFax") if on else "")
            self._fit_where(on)
        except Exception as e:
            if not getattr(self, "txt_err", None):
                self.txt_err = True
                log("teletext: badge: %s" % e)
        if on and not self.txt_told:
            self.txt_told = True          # once a tune: press the red button
            self._pop()
        return on

    def _fit_where(self, badge):
        """The town and distance straight after the service name, as wide
        as the name actually is (Justin, 10 Dec 2026), and stopping short of
        the first badge: LynxFax when it shows, else the video badge."""
        call, where = self["call"].instance, self["where"].instance
        if call is None or where is None:
            return
        f = _factor()
        x = 150 if self.ppm_on and self.with_ppm else 40
        try:
            name_w = int(call.calculateSize().width() / f)
        except Exception:
            name_w = CALL_W
        left = x + min(max(name_w, 0), CALL_W) + 24
        end = (TXT_X if badge else VID_X) - BADGE_GAP
        key = (left, end)
        if key == getattr(self, "where_at", None):
            return
        self.where_at = key
        where.move(ePoint(int(round(left * f)), where.position().y()))
        where.resize(eSize(int(round(max(end - left, 40) * f)), where.size().height()))

    def teletext(self):
        """TEXT or red: LynxFax, Lynx's own teletext viewer, the same on air
        and over SRT (Justin, 10 Dec 2026): on air it reads the tuner's demux,
        over SRT the stream itself. Every step is logged."""
        log("teletext: key pressed (%s)" % ("SRT" if self.entry.get("via_srt") else
                                            "stream" if self.entry.get("via_stream") else "on air"))
        try:
            source = self._teletext_source()
        except Exception as e:
            log("teletext: could not set up: %s" % e)
            source = None
        if source is None:
            if self.entry.get("via_stream") and not self.entry.get("via_srt"):
                text = _("A BATC stream carries no teletext. Try on air or over SRT.")
            elif self.entry.get("via_srt"):
                text = _("No teletext found in this stream yet. Try again in a few seconds.")
            else:
                text = _("This repeater sends no teletext.")
            self.session.open(MessageBox, text, MessageBox.TYPE_INFO, timeout=5)
            return
        if self.visible:
            self.toggle_off()
        first = None
        try:
            seen = (sync.get_srt_guide().sound_info() if self.entry.get("via_srt")
                    else self.meter.sound_info() if self.meter else {})
            first = seen.get("teletext_page")
        except Exception:
            pass
        try:
            from .ttxview import LynxFax
            self.session.open(LynxFax, source, first)
        except Exception as e:
            log("teletext: viewer failed: %s" % e)
            self.session.open(MessageBox, _("LynxFax could not open: %s") % e, MessageBox.TYPE_ERROR, timeout=10)

    def _teletext_source(self):
        """Where LynxFax reads from: the demux on air, the stream over SRT."""
        from .ttxview import DemuxSource, SrtSource
        pid = self._teletext_pid(False)
        if self.entry.get("via_srt"):
            # Over SRT the viewer reads the stream itself, so it finds the
            # PID there when Lynx has not seen it yet: what Lynx knows of
            # the stream can be half an hour old (GB3OO, 10 Dec 2026).
            st = self.entry.get("srt_stream") or {}
            sp = srt.spec({"srt": sync._parts(st.get("url", ""))})
            log("teletext: SRT source %s, PID %s" % (sp, pid if pid else "to be found"))
            return SrtSource(sp, pid, sync.get_srt_guide().note_teletext) if sp else None
        if pid is None:
            log("teletext: no PID")
            return None
        service = self.session.nav.getCurrentService()
        stream = service and service.stream()
        data = stream and stream.getStreamingData()
        if not data or data.get("demux", -1) < 0:
            log("teletext: no demux in %s" % data)
            return None
        log("teletext: demux source adapter %s demux %s, PID %d" % (data.get("adapter", 0), data["demux"], pid))
        return DemuxSource(int(data.get("adapter", 0) or 0), int(data["demux"]), pid)

    def toggle_off(self):
        self.popped = False
        self.pop_timer.stop()
        self.visible, self.guide_mode = False, False
        self.hide()

    def _rec_badge(self):
        rec = recorder.get()
        self._badge("rec", _("REC %s  %s   STOP ends it") % (
            rec.entry["call"], recorder.length_text(rec.seconds())) if rec.active else "")

    def recording_started(self):
        """Shows the bar for a while, so RECORD is seen to have worked."""
        self._rec_badge()
        self._pop()

    def _snd_hide(self):
        self._snd_badge("")

    def _vid_hide(self):
        self._badge("vid", "")

    def _video(self, waiting, p):
        """The video badge: the codec from the stream's own tables where Lynx
        has read them (the PPM tap on air, the guide reads over SRT), else
        Enigma2's video type; the size from the decoder."""
        if waiting:
            self._badge("vid", "")
            return
        seen = {}
        if self.entry.get("via_srt"):
            seen = sync.get_srt_guide().sound_info()
        elif self.meter and not self.entry.get("via_stream"):
            seen = self.meter.sound_info()
        codec = seen.get("video")
        if not codec:
            try:
                from enigma import iServiceInformation
                info = self.session.nav.getCurrentService().info()
                codec = sound.ENIGMA_VIDEO.get(info.getInfo(iServiceInformation.sVideoType))
            except Exception:
                codec = None
        size = p.get("size")
        self._badge("vid", sound.video_label(codec, size[1] if size else None))

    def _badge(self, which, text):
        if text != getattr(self, which + "_text"):
            setattr(self, which + "_text", text)
            w = self[which + "_badge"]
            w.setText(text)
            if text:
                w.show()
            else:
                w.hide()

    def _sound(self, waiting):
        """The sound badge: the codec Enigma2 or the stream player names for
        the playing track (live, follows a change), with the channels read
        from the stream itself when it agrees: the PPM's demux tap on air,
        the guide reads over SRT."""
        if waiting:
            self._snd_badge("")
            return
        live = None
        try:
            tracks = self.session.nav.getCurrentService().audioTracks()
            if tracks and tracks.getNumberOfTracks() > 0:
                live = sound.from_description(tracks.getTrackInfo(tracks.getCurrentTrack()).getDescription())
        except Exception:
            live = None
        seen = {}
        if self.entry.get("via_srt"):
            seen = sync.get_srt_guide().sound_info()
        elif self.meter and not self.entry.get("via_stream"):
            seen = self.meter.sound_info()
        codec = live or seen.get("codec")
        channels = seen.get("channels") if seen.get("codec") == codec else None
        if self.entry.get("via_srt") or self.entry.get("via_stream"):
            # On a stream, the codec only (Justin, 26 Dec 2026): the channels
            # came from the last read ahead, not live (no demux tap on a
            # stream, and the box's decoder does not say), so Lynx-Tx going
            # from 2.0 to 5.1 left the badge saying 2.0. Back when a stream
            # gets a live tap (it would bring the PPM too).
            channels = None
        self._snd_badge(sound.label(codec, channels))

    def _snd_badge(self, text):
        if text != self.snd_text:
            self.snd_text = text
            self["snd_badge"].setText(text)
            if text:
                self["snd_badge"].show()
            else:
                self["snd_badge"].hide()

    def _epg_badge(self, show):
        if show != self.epg_shown:
            self.epg_shown = show
            if show:
                self["epg_badge"].show()
            else:
                self["epg_badge"].hide()

    def _pop(self):
        """A new programme: if the bar is hidden, show it with now and next
        for a while, then hide it again. If it is up, leave it be."""
        if self.visible:
            return
        self.visible, self.guide_mode, self.popped = True, True, True
        self.show()
        self.pop_timer.start(POP_MS, True)

    def _caption_close(self):
        self.caption.timer.stop()
        self.caption.hide()
        self.session.deleteDialog(self.caption)

    def _pop_end(self):
        if self.popped:
            self.popped = False
            self.visible, self.guide_mode = False, False
            self.hide()

    def _tech(self, p):
        if self.entry.get("via_stream"):
            where = (_("Internet stream over SRT, as transmitted") if self.entry.get("via_srt")
                     else _("Internet stream from the BATC streamer"))
            return where                   # the picture size is in the video badge
        # The supply Lynx puts up the cable (set by polarisation): real, unlike
        # the driver's echoed system, roll-off and FEC on this box.
        supply = _("LNB off") if cfg.supply.value == "off" else "LNB %s V" % cfg.supply.value
        text = "%s   %s" % (tech_text(self.entry["output"]["freq_mhz"], dict(p, size=None),
                                     self.entry["locked_sr_ks"]), supply)
        dbm = level(self.session)
        if dbm is None:
            return text
        if dbm <= LEVEL_FLOOR_DBM:
            # The tuner is at full gain: it cannot tell any lower (H11S,
            # 21 Oct 2026: 20 % at both -39 and -40 dB). The eye still can.
            return text + "   " + _("below %d dBm") % LEVEL_FLOOR_DBM
        return text + "   %.0f dBm" % dbm

    def toggle(self):
        """OK: the bar, then now and next (when there is a guide), then
        hidden. A bar that popped up by itself counts as showing now and
        next, so OK hides it."""
        self.popped = False
        self.pop_timer.stop()
        if not self.visible:
            self.visible, self.guide_mode = True, False
            self.show()
        elif not self.guide_mode and self.guide_line:
            self.guide_mode = True
        else:
            self.visible, self.guide_mode = False, False
            self.hide()
        self.update()


class LynxSettings(ConfigListScreen, Screen):
    skin = _scale("""
<screen name="LynxSettings" position="center,center" size="1300,780" title="Lynx settings" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="1300,90" backgroundColor="#00d0021b"/>
  <eLabel text="Lynx settings" position="40,0" size="1200,90" font="Regular;40" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="config" position="30,110" size="1240,450" font="Regular;30" itemHeight="50" scrollbarMode="showOnDemand" backgroundColor="#00141414"/>
  <widget zPosition="1" name="help" position="40,575" size="1220,110" font="Regular;26" foregroundColor="#00c0c0c0" backgroundColor="#00141414"/>
  <eLabel position="40,710" size="8,44" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="key_red" render="Label" position="56,710" size="300,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel position="400,710" size="8,44" backgroundColor="#0000a03c"/>
  <widget zPosition="1" source="key_green" render="Label" position="416,710" size="300,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel position="760,710" size="8,44" backgroundColor="#00e6b800"/>
  <widget zPosition="1" source="key_yellow" render="Label" position="776,710" size="480,44" font="Regular;30" valign="center" transparent="1"/>
</screen>""")

    def __init__(self, session, welcome=False):
        Screen.__init__(self, session)
        self.setTitle(_("Lynx settings"))
        items = [
            getConfigListEntry(_("Your locator (JO01AJ or JO01)"), cfg.locator),
            getConfigListEntry(_("LNB supply on the cable"), cfg.supply),
            getConfigListEntry(_("9 cm LNB oscillator (MHz)"), cfg.osc_9cm),
            getConfigListEntry(_("3 cm LNB oscillator (MHz)"), cfg.osc_3cm),
            getConfigListEntry(_("Show repeaters listed as off air"), cfg.show_off),
            getConfigListEntry(_("Open Lynx at start-up"), cfg.autostart),
            getConfigListEntry(_("BATC live streams (checked hourly)"), cfg.streams),
            getConfigListEntry(_("Every BATC stream in the list, not only repeaters"), cfg.all_streams),
            getConfigListEntry(_("Remote receivers' hub (address:port)"), cfg.rx_hub),
            getConfigListEntry(_("Player for streams"), cfg.player),
            getConfigListEntry(_("Lynx updates at start-up"), cfg.update_check),
            getConfigListEntry(_("PPM audio meter on the Lynx bar (RF only)"), cfg.ppm),
            getConfigListEntry(_("BATC chat on the picture"), cfg.chat),
            getConfigListEntry(_("Dolby (AC3) sound"), cfg.dolby),
        ]
        ConfigListScreen.__init__(self, items, session=session)
        if welcome:
            text = _("Welcome to Lynx. Enter your locator, so the list is sorted by distance, and switch on "
                     "Open Lynx at start-up to come straight here whenever the box starts. Dolby sound is Stereo, for any TV; "
                     "choose Passed on if the box feeds an AV receiver. Green saves.")
        else:
            text = _("Type the locator with the number keys, or press TEXT for an on-screen keyboard; "
                     "upper or lower case both work. LNB supply off also cuts power to a 19.2E dish on this tuner. "
                     "Lynx-Enigma2 %s") % VERSION
        self["help"] = Label(text)
        self.help_text = text
        self["config"].onSelectionChanged.append(self._help)
        self["key_red"] = StaticText(_("Cancel"))
        self["key_green"] = StaticText(_("Save"))
        self["key_yellow"] = StaticText(_("Format USB stick"))
        self["lynx_actions"] = ActionMap(["SetupActions", "ColorActions"], {
            "save": self.save,
            "green": self.save,
            "yellow": lambda: format_stick(self.session),
            "cancel": self.cancel,
            "red": self.cancel,
        }, -2)

    # Help for a setting that needs more than its name, shown while it is selected.
    HELP = {
        "dolby": _("Repeaters sending 5.1 use Dolby (AC3). Stereo works on every TV and monitor. With an AV "
                   "receiver, choose Passed on for true 5.1; a TV or monitor that can't decode Dolby is then silent. "
                   "This is the box's own audio setting too."
                   + (_(" Automatic asks the screen over HDMI what it accepts.") if DOLBY_AUTO else "")),
    }

    def _help(self):
        cur = self["config"].getCurrent()
        key = "dolby" if cur and cur[1] is cfg.dolby else None
        self["help"].setText(self.HELP.get(key, self.help_text))

    def save(self):
        loc = repeaters.clean_locator(cfg.locator.value)
        if loc and not repeaters.valid_locator(loc):
            self.session.open(MessageBox, _("%s is not a locator. Use four or six characters, such as JO01 or JO01AJ.") % loc,
                              MessageBox.TYPE_ERROR)
            return
        cfg.locator.value = loc
        hub = cfg.rx_hub.value.strip()
        if hub and not remote.parse_hub(hub):
            self.session.open(MessageBox, _("%s is not a hub's address. Use its name and port, such as hub.example.org:9900, "
                                            "or leave it empty.") % hub, MessageBox.TYPE_ERROR)
            return
        cfg.rx_hub.value = hub
        player_changed = cfg.player.isChanged()
        dolby_changed = cfg.dolby.isChanged()
        if cfg.supply.isChanged():
            from . import lnbpower
            if not lnbpower.apply(cfg.supply.value == "off") and cfg.supply.value == "off":
                self.session.open(MessageBox, _("This box's software cannot switch the LNB supply off."),
                                  MessageBox.TYPE_ERROR)
                return
        for item in self["config"].list:
            item[1].save()
        configfile.save()
        if player_changed:
            sync.get().rewrite_bouquet()
        if dolby_changed:
            apply_dolby()
        self.close(True)

    def cancel(self):
        for item in self["config"].list:
            item[1].cancel()
        self.close(False)


class ManualTune(ConfigListScreen, Screen):
    """A frequency and symbol rate typed in. Green watches it; yellow keeps
    it as a preset at the top of the list."""
    skin = _scale("""
<screen name="LynxManualTune" position="center,center" size="1300,560" title="Tune by hand" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="1300,90" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="title" position="40,0" size="1200,90" font="Regular;40" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="config" position="30,110" size="1240,160" font="Regular;30" itemHeight="50" scrollbarMode="showOnDemand" backgroundColor="#00141414"/>
  <widget zPosition="1" name="help" position="40,290" size="1220,180" font="Regular;26" foregroundColor="#00c0c0c0" backgroundColor="#00141414"/>
  <eLabel position="40,490" size="8,44" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="key_red" render="Label" position="56,490" size="300,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel position="400,490" size="8,44" backgroundColor="#0000a03c"/>
  <widget zPosition="1" source="key_green" render="Label" position="416,490" size="300,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel position="760,490" size="8,44" backgroundColor="#00e6b800"/>
  <widget zPosition="1" source="key_yellow" render="Label" position="776,490" size="400,44" font="Regular;30" valign="center" transparent="1"/>
</screen>""")

    def __init__(self, session, preset=None):
        Screen.__init__(self, session)
        self.preset = preset
        if preset:
            freq, sr, name = preset["freq_mhz"], preset.get("sr_ks"), preset["name"]
            sr = str(sr) if sr in repeaters.MANUAL_SR_KS else "any"
        else:
            freq, sr, name = cfg.manual_freq.value, cfg.manual_sr.value, ""
        self.freq = ConfigInteger(default=int(round(freq)), limits=(950, 10500))
        self.sr = ConfigSelection(default=sr, choices=SR_CHOICES)
        self.name = ConfigText(default=name, fixed_size=False)
        title = _("Change preset %s") % name if preset else _("Tune by hand")
        self.setTitle(title)
        self["title"] = Label(title)
        ConfigListScreen.__init__(self, [
            getConfigListEntry(_("Frequency (MHz)"), self.freq),
            getConfigListEntry(_("Symbol rate"), self.sr),
            getConfigListEntry(_("Name, to keep it as a preset"), self.name),
        ], session=session)
        self["help"] = Label(_("Type the frequency with the number keys; left and right choose the symbol rate. "
                               "23 cm goes straight in; 9 cm and 3 cm go through the LNB oscillators in Settings. "
                               "A preset goes at the top of the Lynx list; MENU there changes or deletes it."))
        self["key_red"] = StaticText(_("Cancel"))
        self["key_green"] = StaticText(_("Watch"))
        self["key_yellow"] = StaticText(_("Save preset"))
        self["lynx_actions"] = ActionMap(["SetupActions", "ColorActions"], {
            "ok": self._ok,
            "save": self.watch,
            "green": self.watch,
            "yellow": self.keep,
            "cancel": lambda: self.close(None),
            "red": lambda: self.close(None),
        }, -2)

    def _ok(self):
        """OK watches, as it does on the list (Justin pressed OK and waited,
        21 Oct 2026), except on the name, where it brings up the keyboard."""
        cur = self["config"].getCurrent()
        if cur and cur[1] is self.name:
            ok = getattr(ConfigListScreen, "keyOK", None)
            return ok(self) if ok else None
        self.watch()

    def _sr(self):
        return None if self.sr.value == "any" else int(self.sr.value)

    def _entry(self, name):
        e = repeaters.manual_entry(self.freq.value, self._sr(), name, lnb_osc())
        if not e:
            self.session.open(MessageBox, _("The box cannot tune %d MHz. 23 cm (1240 to 1325 MHz) goes straight in; "
                                            "9 cm and 3 cm need their LNB oscillator set in Settings.") % self.freq.value,
                              MessageBox.TYPE_ERROR)
        return e

    def watch(self):
        e = self._entry(self.name.value)
        if not e:
            return
        cfg.manual_freq.value, cfg.manual_sr.value = self.freq.value, self.sr.value
        cfg.manual_freq.save()
        cfg.manual_sr.save()
        configfile.save()
        self.close(("watch", e))

    def keep(self):
        name = self.name.value.strip() or "%d MHz" % self.freq.value
        if not self._entry(name):
            return
        preset = {"name": name, "freq_mhz": float(self.freq.value), "sr_ks": self._sr()}
        replacing = self.preset["name"] if self.preset else None
        try:
            repeaters.save_presets(repeaters.put_preset(repeaters.load_presets(), preset, replacing))
        except (IOError, OSError) as err:
            self.session.open(MessageBox, _("Could not save the preset: %s") % err, MessageBox.TYPE_ERROR)
            return
        log("preset saved: %s" % preset)
        self.close(("saved", name))


_QR_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "qr")


def _qr_pixmap(name="report.png"):
    path = os.path.join(_QR_DIR if _factor() > 0.8 else os.path.join(_QR_DIR, "hd"), name)
    return path if os.path.exists(path) else None


def _epg_actions(fn):
    """The EPG key, whatever this image calls it: OpenATV's info bar has it
    as EPGPressed, the channel list as showEPGList (which INFO also maps
    to); Lynx's screens take it first (priority -1) and open Lynx's guide."""
    return ActionMap(["InfobarEPGActions", "ChannelSelectEPGActions"],
                     {"EPGPressed": fn, "showEPGList": fn}, -1)


def _teletext_actions(fn):
    """The TEXT key, as the info bar's own teletext takes it."""
    return ActionMap(["InfobarTeletextActions"], {"startTeletext": fn}, -1)


def _tv_actions(fn):
    """The TV key, as the info bar takes it (OpenATV opens the channel list
    there). In Lynx it always goes back to the programme."""
    return ActionMap(["InfobarActions"], {"showTv": fn}, -1)


def _portal_actions(fn):
    """The Portal key (Justin, 23 Dec 2026: the user guide). On the H11S's
    remote it is KEY_CONTEXT_MENU, which OpenATV's table for that remote also
    calls KEY_BOOKMARKS: both are bound, by OpenATV's names for them (showWWW
    is its "portal" for other remotes' keys too)."""
    def pressed():
        log("key: PORTAL")
        fn()
    return ActionMap(["InfobarActions", "ButtonSetupActions"],
                     {"showWWW": pressed, "mark": pressed, "contextMenu": pressed}, -1)


def _record_actions(record, stop, files):
    """RECORD, STOP and FILE LIST (or PLAY), as OpenATV names them. STOP is
    taken as ButtonSetupActions has it: the info bar's own name for it,
    timeshiftStop, comes with the TV key too, which must not stop anything."""
    def key(name, fn):
        def pressed():
            log("key: %s" % name)          # a white cross and no line here: the key never reached Lynx
            fn()
        return pressed
    files = key("FILE LIST", files)        # KEY_FILE or KEY_PVR, or KEY_LIST (showMediaPlayer), by remote
    return ActionMap(["InfobarInstantRecord", "ButtonSetupActions", "InfobarActions", "InfobarSeekActions"],
                     {"instantRecord": key("RECORD", record), "stop": key("STOP", stop),
                      "showMovies": files, "showMediaPlayer": files, "playpauseService": files}, -1)


def _transport_actions(play, stop):
    """PLAY/PAUSE and STOP in the recordings list: the remote's own transport
    keys, not coloured ones (Justin, 23 Dec 2026)."""
    return ActionMap(["InfobarSeekActions", "ButtonSetupActions"], {"playpauseService": play, "stop": stop}, -1)


def _own_record_folder():
    try:
        from Components.UsageConfig import defaultMoviePath, preferredInstantRecordPath
        return preferredInstantRecordPath() or defaultMoviePath()
    except Exception:
        return None


_rec_timer = []


def _look_after_recording(session):
    """Room on the stick, the stick still there, the signal still coming:
    looked at every few seconds, on the list, the picture or elsewhere."""
    rec = recorder.get()

    def told(text):
        try:
            from Screens import Standby
            if Standby.inStandby:
                return                     # nobody there; it is in the log
        except Exception:
            pass
        session.open(MessageBox, text, MessageBox.TYPE_INFO, timeout=20)
    rec.told = told

    def look():
        # On air, the guide Enigma2 has for what is playing: only while that
        # is the programme being recorded, not a stream or another one.
        if rec.on_air:
            try:
                playing = session.nav.getCurrentlyPlayingServiceReference()
                if playing is not None and playing.toString() == rec.job.ref.toString():
                    rec.note(guide.from_live(session.nav.getCurrentService()))
            except Exception as e:             # only the label
                log("record: guide: %s" % e)
        rec.tick()
    if not _rec_timer:
        _rec_timer.extend(_timer(look))
        _rec_timer[0].start(5000, False)


def _clock(pts):
    return recorder.length_text(max(0, pts) // 90000)


def _play_state(state):
    """Enigma2's play state (its last item: ">", "||", ">> 4x") as a word."""
    return {">": _("PLAY"), "||": _("PAUSE"), "END": _("END")}.get(state[3], state[3])


PLAYER_SKIN = """
<screen name="LynxPlayer" position="60,930" size="1800,130" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="12,130" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="call" position="36,8" size="%d,70" font="Regular;54" noWrap="1" foregroundColor="#00ffffff" backgroundColor="#00141414"/>
  <widget zPosition="1" name="where" position="%d,8" size="%d,70" font="Regular;36" valign="center" noWrap="1" foregroundColor="#00ffffff" backgroundColor="#00141414"/>
  <widget zPosition="1" name="vid_badge" position="%d,24" size="140,40" font="Regular;24" noWrap="1" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#00304860"/>
  <widget zPosition="1" name="snd_badge" position="%d,24" size="110,40" font="Regular;24" noWrap="1" halign="center" valign="center" foregroundColor="#00ffffff" backgroundColor="#00404048"/>
  <widget zPosition="1" name="position" position="%d,8" size="%d,70" font="Regular;36" halign="right" valign="center" noWrap="1" foregroundColor="#00ffd200" backgroundColor="#00141414"/>
  <widget zPosition="1" name="play_badge" position="1660,24" size="124,40" font="Regular;24" noWrap="1" halign="center" valign="center" foregroundColor="#00141414" backgroundColor="#00ffffff"/>
  <widget zPosition="1" name="tech" position="36,76" size="780,40" font="Regular;28" valign="center" noWrap="1" foregroundColor="#00c0c0c0" backgroundColor="#00141414"/>
  <widget zPosition="1" name="hint" position="830,76" size="954,40" font="Regular;24" halign="right" valign="center" noWrap="1" foregroundColor="#00909090" backgroundColor="#00141414"/>
  <widget zPosition="1" name="progress" position="36,118" size="1748,6" foregroundColor="#00ffd200" backgroundColor="#00404048"/>
</screen>""" % (CALL_W, 36 + CALL_W + 10, VID_X - BADGE_GAP - (36 + CALL_W + 10), VID_X, SND_X, SND_X + 124, 1646 - (SND_X + 124))


def _player():
    """The box's own movie player, for its winding, sound tracks and resuming,
    but looking and behaving as Lynx (Justin, 23 Dec 2026: "when playing we
    seem to drop out of the Lynx system"): the Lynx bar with the recording's
    details, and no key that leads into the box's own menus and lists. It
    always closes back to Lynx."""
    from Components.ProgressBar import ProgressBar
    from Screens.InfoBar import MoviePlayer

    class LynxPlayer(MoviePlayer):
        skin = _scale(PLAYER_SKIN)
        LEADS_AWAY = ("ButtonSetupButtonActions", "MenuActions", "InstantExtensionsActions", "InstantRecordActions",
                      "PiPActions", "HDMIActions", "EPGActions", "EventViewActions", "AspectSelectionAction")
        READ_BYTES = 188 * 3000
        READ_EVERY_S = 10
        POP_S = 8

        def __init__(self, session, service, details):
            self.pop_until = None          # it came up by itself: when to hide again
            self.details, self.to_files = details, False
            self.scan, self.scanning, self.scanned_at, self.texts = sound.Scanner(), False, None, {}
            MoviePlayer.__init__(self, session, service, fromMovieSelection=False)
            self.skinName = "LynxPlayer"
            call, _sep, title = details["name"].partition(": ")
            self["call"] = Label(call)
            self["where"] = Label(title)
            self["vid_badge"], self["snd_badge"] = Label(), Label()
            self["position"], self["play_badge"] = Label(), Label(_("PLAY"))
            how = details["about"].split(", ", 1)[-1]
            self["tech"] = Label("   ".join(x for x in (
                time.strftime(_("Recorded %a %d %b %H:%M"), time.localtime(details["when"])), how,
                recorder.size_text(details["size"])) if x))
            self["hint"] = Label(_("PLAY/PAUSE   << >> wind   STOP live   FILE LIST recordings   OK hide"))
            self["progress"] = ProgressBar()
            for name in self.LEADS_AWAY:
                if name in self:
                    self[name].setEnabled(False)
            # Those keys show the bar, which says what the keys are, not a white cross.
            bar = self.doShow
            self["lynx_keys"] = ActionMap(
                ["InfoBarMenuActions", "ColorActions", "InfobarInstantRecord", "InfobarEPGActions", "InfobarActions"],
                {"showMenu": bar, "red": bar, "green": bar, "yellow": bar, "blue": bar, "instantRecord": bar,
                 "EPGPressed": bar, "InfoPressed": bar, "showMediaPlayer": self.showMovies}, -2)
            self["portal"] = _portal_actions(
                lambda: self.session.openWithCallback(self._manual_closed, LynxManual))
            self.onPlayStateChanged.append(self._state)
            self.tick, self._tc = _timer(self._tick)
            self.onLayoutFinish.append(self._begin)
            self.onClose.append(self._end)

        def _begin(self):
            self["vid_badge"].hide()
            self["snd_badge"].hide()
            self.tick.start(500, False)

        def _end(self):
            self.tick.stop()

        # How the box's player shows itself: the Lynx bar only

        def _mayShow(self):
            pass                           # its own play state window

        # It stays up until OK hides it, as on air (Justin, 23 Dec 2026), not
        # for the box's own info bar time.

        def startHideTimer(self):
            self.hideTimer.stop()
            self.skipToggleShow = False

        def doTimerHide(self):
            pass

        def OkPressed(self):
            self.toggleShow()

        def toggleShow(self):
            if self.skipToggleShow:        # this OK ended a pause
                self.skipToggleShow = False
                return
            self.pop_until = None
            if self.shown:
                self.hide()
            else:
                self.doShow()

        def openEventView(self, simple=False):
            self.doShow()

        def _state(self, state):
            self["play_badge"].setText(_play_state(state))
            if state[3] != ">" and self.execing and not self.shown:
                # Hidden with OK, then paused or wound: up for that, and a
                # few seconds more.
                self.pop_until = time.time() + self.POP_S
                self.doShow()

        def _tick(self):
            if not self.shown:
                return
            if self.pop_until is not None:
                if self.seekstate != self.SEEK_STATE_PLAY:
                    self.pop_until = time.time() + self.POP_S
                elif time.time() >= self.pop_until:
                    self.pop_until = None
                    self.hide()
                    return
            try:
                service = self.session.nav.getCurrentService()
                seek = service and service.seek()
                if not seek:
                    return
                pos, length = seek.getPlayPosition(), seek.getLength()
            except Exception:
                return
            pos = pos[1] if pos and not pos[0] else 0
            length = length[1] if length and not length[0] else 0
            self["position"].setText("%s / %s" % (_clock(pos), _clock(length)) if length else _clock(pos))
            part = min(1.0, max(0.0, pos / float(length))) if length else 0.0
            self["progress"].setValue(int(part * 100))
            self._badges(service)
            now = time.time()
            if not self.scanning and (self.scanned_at is None or now - self.scanned_at >= self.READ_EVERY_S):
                self.scanned_at, self.scanning = now, True
                import threading
                t = threading.Thread(target=self._read, args=(part,))
                t.daemon = True
                t.start()

        def _read(self, part):
            """What the file itself holds about here: codecs and channels, so
            a change between stereo and 5.1 on the way shows."""
            try:
                self.scan.feed(recorder.sample(self.details["path"], part, self.READ_BYTES))
            except Exception as e:
                log("player: %s" % e)
            self.scanning = False

        def _badges(self, service):
            seen = self.scan.info()
            height = None
            try:
                from enigma import iServiceInformation
                height = service.info().getInfo(iServiceInformation.sVideoHeight)
            except Exception:
                pass
            channels = seen.get("channels")
            if seen.get("codec") == "AAC" and channels == "1.0":
                channels = None            # may be stereo made from mono (HE-AAC v2): do not say
            for name, text in (("vid_badge", sound.video_label(seen.get("video"), height if height and height > 0 else None)),
                               ("snd_badge", sound.label(seen.get("codec"), channels))):
                if self.texts.get(name) != text:
                    self.texts[name] = text
                    self[name].setText(text)
                    if text:
                        self[name].show()
                    else:
                        self[name].hide()

        # Leaving: always to Lynx

        def handleLeave(self, how):
            self.is_closing = True
            self.close(self.to_files)

        def leavePlayerOnExit(self):
            self.leavePlayer()

        def _manual_closed(self, live=False):
            if live:                       # TV in the user guide: the live picture, as from here
                self.leavePlayer()

        def showMovies(self):
            """FILE LIST: Lynx's recordings, not the box's list."""
            self.to_files = True
            self.leavePlayer()

        def up(self):
            pass                           # the box's list, too

        def down(self):
            pass

    return LynxPlayer


class LynxRecordings(Screen):
    """The recordings on the USB stick, newest first. Closes with the path
    to play, or (None, True) for TV: the live picture."""

    skin = _scale("""
<screen name="LynxRecordings" position="center,center" size="1600,860" title="Recordings" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="1600,90" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="title" position="40,0" size="1500,90" font="Regular;40" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="list" render="Listbox" position="30,110" size="1540,620" scrollbarMode="showOnDemand" backgroundColor="#00141414" backgroundColorSelected="#00d0021b" transparent="0">
    <convert type="TemplatedMultiContent">
      {"template": [
        MultiContentEntryText(pos=(12,0), size=(300,62), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER, text=0, color=0xFFD200, color_sel=0xFFFFFF),
        MultiContentEntryText(pos=(320,0), size=(930,62), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER, text=1, color=0xFFFFFF, color_sel=0xFFFFFF),
        MultiContentEntryText(pos=(1260,0), size=(240,62), font=1, flags=RT_HALIGN_RIGHT|RT_VALIGN_CENTER, text=2, color=0xB0B0B0, color_sel=0xFFFFFF)],
       "fonts": [gFont("Regular", 36), gFont("Regular", 28)],
       "itemHeight": 62}
    </convert>
  </widget>
  <widget zPosition="1" name="status" position="30,745" size="1540,44" font="Regular;28" valign="center" foregroundColor="#00ffd200" backgroundColor="#00141414"/>
  <widget zPosition="1" name="hint" position="40,800" size="1100,44" font="Regular;30" valign="center" backgroundColor="#00141414"/>
  <eLabel position="1220,800" size="8,44" backgroundColor="#000060d0"/>
  <widget zPosition="1" source="key_blue" render="Label" position="1236,800" size="300,44" font="Regular;30" valign="center" transparent="1"/>
</screen>""")

    def __init__(self, session):
        Screen.__init__(self, session)
        self.setTitle(_("Recordings"))
        self["title"] = Label(_("Recordings"))
        self["list"] = List([])
        self["status"] = Label()
        self["hint"] = Label(_("PLAY or OK plays    EXIT closes"))
        self["key_blue"] = StaticText(_("Delete"))
        self.rows = []
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {
            "ok": self.play, "blue": self.delete, "cancel": lambda: self.close(None),
        }, -1)
        self["transport"] = _transport_actions(self.play, self.stop)
        self["tv"] = _tv_actions(lambda: self.close(None, True))
        self.onLayoutFinish.append(self.fill)

    def fill(self):
        found = recorder.disks(recorder.read_mounts(), _own_record_folder())
        self.rows = recorder.recordings([d["folder"] for d in found])
        rec = recorder.get()
        self["list"].setList([(
            time.strftime("%a %d %b %H:%M", time.localtime(r["when"])), r["name"],
            _("recording") if rec.active and r["path"] == rec.path else recorder.size_text(r["size"]))
            for r in self.rows])
        room = []
        for d in found:
            try:
                room.append(_("%s free") % recorder.size_text(recorder.free_bytes(d["path"])))
            except OSError:
                pass
        if not found:
            self["status"].setText(_("No USB disk drive installed"))
        elif not self.rows:
            self["status"].setText(_("No recordings yet: RECORD starts one while you watch.   %s") % ", ".join(room))
        else:
            self["status"].setText(_("%d recordings   %s") % (len(self.rows), ", ".join(room)))

    def _row(self):
        i = self["list"].getIndex()
        return self.rows[i] if i is not None and 0 <= i < len(self.rows) else None

    def play(self):
        r = self._row()
        if r:
            self.close(r["path"])

    def stop(self):
        """STOP: ends a recording being made, else closes the list."""
        rec = recorder.get()
        if not rec.active:
            return self.close(None)
        call, got = rec.entry["call"], rec.stop()
        self.fill()
        self["status"].setText(_("Stopped recording %s (%s)") % (call, recorder.length_text(got[0])) if got
                               else _("Stopped: nothing of %s was recorded") % call)

    def delete(self):
        r = self._row()
        rec = recorder.get()
        if not r:
            return
        if rec.active and r["path"] == rec.path:
            self["status"].setText(_("That one is being recorded now: STOP it first."))
            return

        def done(yes):
            if yes:
                try:
                    recorder.delete(r["path"])
                except OSError as e:
                    log("recordings: %s" % e)
                    self["status"].setText(_("It could not be deleted: %s") % e)
                    return
                self.fill()
        self.session.openWithCallback(done, MessageBox, _("Delete %s?") % r["name"],
                                      MessageBox.TYPE_YESNO, default=False)


def teletext_pid(service):
    """The playing service's teletext PID from its PMT (Enigma2 reads the
    teletext descriptor, 0x56), or None. LynxFax from Lynx-Tx, or anyone's."""
    try:
        from enigma import iServiceInformation
        info = service and service.info()
        v = info.getInfo(iServiceInformation.sTXTPID) if info else -1
    except Exception:
        return None
    return v if v is not None and 0 < v < 0x1FFF else None


class LynxGuide(Screen):
    """EPG on the remote: the programme guide for what Lynx is playing.
    Enigma2's EPG cache when it holds anything for this service, otherwise
    the live now and next the stream carries (see guide.py). A BATC stream
    carries no guide."""

    skin = _scale("""
<screen name="LynxGuide" position="center,center" size="1600,860" title="Programme guide" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="1600,90" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="title" position="40,0" size="1500,90" font="Regular;40" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="list" render="Listbox" position="30,110" size="1060,620" scrollbarMode="showOnDemand" backgroundColor="#00141414" backgroundColorSelected="#00d0021b" transparent="0">
    <convert type="TemplatedMultiContent">
      {"template": [
        MultiContentEntryText(pos=(12,0), size=(190,62), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER, text=0, color=0xFFD200, color_sel=0xFFFFFF),
        MultiContentEntryText(pos=(210,0), size=(600,62), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER, text=1, color=0xFFFFFF, color_sel=0xFFFFFF),
        MultiContentEntryText(pos=(815,0), size=(215,62), font=1, flags=RT_HALIGN_RIGHT|RT_VALIGN_CENTER, text=2, color=0xB0B0B0, color_sel=0xFFFFFF)],
       "fonts": [gFont("Regular", 36), gFont("Regular", 28)],
       "itemHeight": 62}
    </convert>
  </widget>
  <widget zPosition="1" name="details" position="1120,110" size="450,620" font="Regular;34" foregroundColor="#00e0e0e0" backgroundColor="#00141414"/>
  <widget zPosition="1" name="status" position="30,745" size="1540,44" font="Regular;28" valign="center" foregroundColor="#00ffd200" backgroundColor="#00141414"/>
  <eLabel position="40,800" size="8,44" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="key_red" render="Label" position="56,800" size="300,44" font="Regular;30" valign="center" transparent="1"/>
</screen>""")

    def __init__(self, session):
        Screen.__init__(self, session)
        self.setTitle(_("Programme guide"))
        self["title"] = Label(_("Programme guide"))
        self["list"] = List([])
        self["details"] = Label()
        self["status"] = Label()
        self["key_red"] = StaticText(_("Close"))
        self.events = []
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {
            "ok": self.close, "cancel": self.close, "red": self.close,
        }, -1)
        self["epg"] = _epg_actions(self.close)       # EPG again closes it
        self["tv"] = _tv_actions(lambda: self.close(True))   # the programme, even if opened from the list
        self["list"].onSelectionChanged.append(self._selected)
        self.onLayoutFinish.append(self.fill)

    def fill(self):
        nav = self.session.nav
        ref = nav.getCurrentlyPlayingServiceReference()
        service = nav.getCurrentService()
        name = ""
        try:
            name = service.info().getName() or ""
        except Exception:
            pass
        if name:
            self["title"].setText(_("Programme guide: %s") % name)
        sref = ref.toString() if ref else ""
        now = int(time.time())
        srt_guide = sync.get_srt_guide()
        if not sref.startswith("1:") and srt_guide.following():
            # An SRT stream: the guide Lynx reads from the stream itself.
            self.events = events = srt_guide.now_events(now)
            if not events:
                self["list"].setList([("", _("Reading the guide from the stream..."), "")])
                self["status"].setText(_("It takes up to half a minute; press EPG again to look."))
                got = srt_guide.guides.get(srt_guide.src) or {}
                if (srt_guide.tried and not srt_guide.reading
                        and (not got or (srt_guide.sid is not None and srt_guide.sid not in got))):
                    self["list"].setList([("", _("This repeater sends no programme guide."), "")])
                    self["status"].setText(_("A repeater sends one only if its transmitter is set up to."))
                return
            self["list"].setList([guide.columns(e, now) for e in events])
            self["status"].setText(_("%d programmes in the guide, read from the SRT stream") % len(events))
            self._selected()
            return
        if not sref.startswith("1:"):
            # 4097, 5001, 5002: a stream player. BATC's streams carry no guide.
            self.events = []
            self["list"].setList([("", _("No guide: a BATC stream carries none."), "")])
            self["status"].setText(_("Watch the repeater on air for its guide, if it sends one."))
            return
        events = guide.from_cache(sref, now)
        whole = True
        if not events:
            events, whole = guide.from_live(service, now), False
        self.events = events
        if not events:
            self["list"].setList([("", _("This repeater sends no programme guide."), "")])
            self["status"].setText(_("A repeater sends one only if its transmitter is set up to."))
            return
        self["list"].setList([guide.columns(e, now) for e in events])
        if whole:
            self["status"].setText(_("%d programmes in the guide") % len(events))
        else:
            self["status"].setText(_("Now and next only so far: the rest arrives within an hour, "
                                     "or at once if the repeater is tuned again"))
        self._selected()

    def _selected(self):
        i = self["list"].getIndex()
        if i is None or i >= len(self.events):
            self["details"].setText("")
            return
        e = self.events[i]
        t = time.localtime(e["begin"])
        when = time.strftime("%A %d %B, %H:%M", t)
        mins = e["duration"] // 60
        self["details"].setText("%s\n%s, %d min\n\n%s" % (e["title"], when, mins,
                                                         guide.description(e)))


class LynxManual(Screen):
    """Portal on the remote, or MENU, User guide: the README as it was when
    this Lynx was installed (see manual.py), its sections at the left and
    the chosen one at the right. A QR code opens it on a phone, pictures and
    all."""

    QR = _qr_pixmap("guide.png")
    skin = _scale("""
<screen name="LynxManual" position="center,center" size="1760,980" title="User guide" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="1760,90" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="title" position="40,0" size="1680,90" font="Regular;40" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="list" render="Listbox" position="30,110" size="560,528" scrollbarMode="showOnDemand" backgroundColor="#00141414" backgroundColorSelected="#00d0021b" transparent="0">
    <convert type="TemplatedMultiContent">
      {"template": [
        MultiContentEntryText(pos=(12,0), size=(530,48), font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER, text=0, color=0xFFFFFF, color_sel=0xFFFFFF)],
       "fonts": [gFont("Regular", 28)],
       "itemHeight": 48}
    </convert>
  </widget>
""" + ('<widget zPosition="1" name="qr" position="30,660" size="222,222" alphatest="off" pixmap="%s"/>' % QR if QR else "") + """
  <widget zPosition="1" name="phone" position="270,660" size="320,222" font="Regular;26" valign="center" foregroundColor="#00b0b0b0" backgroundColor="#00141414"/>
  <widget zPosition="1" name="text" position="630,110" size="1100,780" font="Regular;32" foregroundColor="#00e0e0e0" backgroundColor="#00141414"/>
  <eLabel position="40,916" size="8,44" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="key_red" render="Label" position="56,916" size="300,44" font="Regular;30" valign="center" transparent="1"/>
  <widget zPosition="1" name="hint" position="630,916" size="1100,44" font="Regular;28" halign="right" valign="center" foregroundColor="#00909090" backgroundColor="#00141414"/>
</screen>""")

    def __init__(self, session):
        Screen.__init__(self, session)
        self.setTitle(_("User guide"))
        self["title"] = Label(_("Lynx user guide"))
        self["list"] = List([])
        self["text"] = ScrollLabel()
        if self.QR:
            from Components.Pixmap import Pixmap
            self["qr"] = Pixmap()
        self["phone"] = Label(_("On a phone, with pictures:") + "\n" + manual.URL_TEXT)
        self["key_red"] = StaticText(_("Close"))
        self["hint"] = Label(_("Up, down: section    Left, right: turn the page    TV: picture"))
        self.sections = manual.load()
        back = lambda: self["text"].pageUp()
        on = lambda: self["text"].pageDown()
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions", "DirectionActions"], {
            "ok": on, "cancel": self.close, "red": self.close, "left": back, "right": on,
        }, -1)
        self["portal"] = _portal_actions(self.close)         # Portal again closes it
        self["tv"] = _tv_actions(lambda: self.close(True))   # the programme, even if opened from the list
        self["list"].onSelectionChanged.append(self._selected)
        self.onLayoutFinish.append(self.fill)

    def fill(self):
        if not self.sections:
            log("user guide: no copy beside the plugin")
            self["text"].setText(_("The guide is missing from this box. Install Lynx again to put it back, "
                                   "or read it on a phone."))
            return
        self["list"].setList([(name,) for name, _body in self.sections])
        self["list"].setIndex(manual.first(self.sections))
        self._selected()

    def _selected(self):
        i = self["list"].getIndex()
        if i is not None and i < len(self.sections):
            self["text"].setText(self.sections[i][1])


class ChatSafety(Screen):
    """MENU, BATC chat: hide or report. The last messages heard, OK on one
    hides (or shows again) everything from its sender on this box; and a
    QR code for BATC's own incident report form, which deals with what is
    said (BATC's Online Safety Act policies; posting is for members only).
    Lynx only ever reads the chat."""

    QR = _qr_pixmap()
    skin = _scale("""
<screen name="LynxChatSafety" position="center,center" size="1600,860" title="BATC chat: hide or report" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="1600,90" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="title" position="40,0" size="1500,90" font="Regular;40" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="list" render="Listbox" position="30,110" size="1080,620" scrollbarMode="showOnDemand" backgroundColor="#00141414" backgroundColorSelected="#00d0021b">
    <convert type="StringList"/>
  </widget>
  <widget zPosition="1" name="report" position="1140,110" size="430,190" font="Regular;26" foregroundColor="#00e0e0e0" backgroundColor="#00141414"/>
""" + ('<widget zPosition="1" name="qr" position="1205,310" size="300,300" alphatest="off" pixmap="%s"/>' % QR if QR else "") + """
  <widget zPosition="1" name="url" position="1140,620" size="430,90" font="Regular;24" halign="center" foregroundColor="#00ffd200" backgroundColor="#00141414"/>
  <widget zPosition="1" name="status" position="30,745" size="1540,44" font="Regular;28" valign="center" foregroundColor="#00ffd200" backgroundColor="#00141414"/>
  <eLabel position="40,800" size="8,44" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="key_red" render="Label" position="56,800" size="300,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel position="400,800" size="8,44" backgroundColor="#0000a03c"/>
  <widget zPosition="1" source="key_green" render="Label" position="416,800" size="600,44" font="Regular;30" valign="center" transparent="1"/>
</screen>""")

    def __init__(self, session, overlay):
        Screen.__init__(self, session)
        from .chat import REPORT_TEXT
        self.overlay = overlay
        self.setTitle(_("BATC chat: hide or report"))
        self["title"] = Label(_("BATC chat: hide or report"))
        self["list"] = List([])
        self["report"] = Label(_("To report a message, scan this with a phone, or go to the address "
                                 "below, and choose Streamer chat. BATC deals with what is said; "
                                 "Lynx only reads the chat."))
        if self.QR:
            from Components.Pixmap import Pixmap
            self["qr"] = Pixmap()
        self["url"] = Label(REPORT_TEXT)
        self["status"] = Label()
        self["key_red"] = StaticText(_("Close"))
        self["key_green"] = StaticText(_("OK: hide or show this sender"))
        self["actions"] = ActionMap(["OkCancelActions", "ColorActions"], {
            "ok": self.toggle, "green": self.toggle,
            "cancel": self.close, "red": self.close,
        }, -1)
        self.onLayoutFinish.append(self.fill)

    def fill(self):
        from .chat import is_hidden
        # A hidden sender's messages stay hidden here too (Justin, 2 Nov
        # 2026): one line per hidden sender instead, to show them again.
        rows, held = [], {}
        for name, text, hhmm in reversed(self.overlay.messages()):     # newest first
            if is_hidden(name, self.overlay.hidden):
                held[name.lower()] = held.get(name.lower(), 0) + 1
                continue
            short = text if len(text) <= 60 else text[:57] + "..."
            rows.append(("%s  %s: %s" % (hhmm, name, short), name))
        for name in self.overlay.hidden:
            n = held.get(name.lower(), 0)
            heard = (_(" (%d message)") if n == 1 else _(" (%d messages)")) % n if n else ""
            rows.append((_("%s: hidden%s; OK to show again") % (name, heard), name))
        if not rows:
            rows = [(_("No chat messages heard yet while watching."), None)]
        self.rows = rows
        self["list"].setList([r[0] for r in rows])
        if not self["status"].getText():
            self["status"].setText(_("%d sender(s) hidden on this box") % len(self.overlay.hidden))

    def toggle(self):
        i = self["list"].getIndex()
        if i is None or i >= len(self.rows) or not self.rows[i][1]:
            return
        from .chat import is_hidden
        name = self.rows[i][1]
        hidden = [h for h in self.overlay.hidden if h.lower() != name.lower()]
        if is_hidden(name, self.overlay.hidden):
            self["status"].setText(_("%s shown again") % name)
        else:
            hidden.append(name)
            self["status"].setText(_("Messages from %s are now hidden on this box") % name)
        self.overlay.set_hidden(hidden)
        log("chat: hidden senders now %s" % hidden)
        self.fill()
        self["list"].setIndex(min(i, len(self.rows) - 1))


def _default_name(url):
    """A name for a stream preset given none: the SRT stream id's name
    (read:gb3oo gives GB3OO), else the last part of the address."""
    m = re.search(r"streamid=(?:read:)?([A-Za-z0-9_.-]+)", url)
    part = m.group(1) if m else url.split("?")[0].rstrip("/").split("/")[-1].split(":")[0]
    return part.upper()[:24] or _("Stream")


class AddStream(ConfigListScreen, Screen):
    """A stream kept as a preset: a BATC stream by its name, for a member's
    stream that is not on the repeater list (G4FRE, 23 Oct 2026), or any
    stream by its whole rtmp:// or srt:// address (Justin, 11 Dec 2026)."""
    skin = _scale("""
<screen name="LynxAddStream" position="center,center" size="1300,520" title="Add a stream" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="1300,90" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="title" position="40,0" size="1200,90" font="Regular;40" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="config" position="30,110" size="1240,110" font="Regular;30" itemHeight="50" scrollbarMode="showOnDemand" backgroundColor="#00141414"/>
  <widget zPosition="1" name="help" position="40,240" size="1220,190" font="Regular;26" foregroundColor="#00c0c0c0" backgroundColor="#00141414"/>
  <eLabel position="40,450" size="8,44" backgroundColor="#00d0021b"/>
  <widget zPosition="1" source="key_red" render="Label" position="56,450" size="300,44" font="Regular;30" valign="center" transparent="1"/>
  <eLabel position="400,450" size="8,44" backgroundColor="#0000a03c"/>
  <widget zPosition="1" source="key_green" render="Label" position="416,450" size="300,44" font="Regular;30" valign="center" transparent="1"/>
</screen>""")

    def __init__(self, session, preset=None):
        Screen.__init__(self, session)
        self.preset = preset
        self.key = ConfigText(default=(preset.get("url") or preset.get("stream") or "") if preset else "",
                              fixed_size=False)
        self.label = ConfigText(default=preset["name"] if preset else "", fixed_size=False)
        title = _("Change preset %s") % preset["name"] if preset else _("Add a stream")
        self.setTitle(title)
        self["title"] = Label(title)
        ConfigListScreen.__init__(self, [
            getConfigListEntry(_("BATC name, or the whole address"), self.key),
            getConfigListEntry(_("Name in the list (optional)"), self.label),
        ], session=session)
        self["help"] = Label(_("A BATC stream by its name: for batc.org.uk/live/g4fre, g4fre (marked LIVE "
                               "while it streams). Or any stream by its whole address, such as "
                               "srt://watch.lynx-datv.uk:8890?streamid=read:gb3oo or rtmp://server/live/name. "
                               "Press TEXT for an on-screen keyboard. It goes at the top of the Lynx list."))
        self["key_red"] = StaticText(_("Cancel"))
        self["key_green"] = StaticText(_("Save"))
        self["lynx_actions"] = ActionMap(["SetupActions", "ColorActions"], {
            "save": self.keep,
            "green": self.keep,
            "cancel": lambda: self.close(None),
            "red": lambda: self.close(None),
        }, -2)

    def keep(self):
        got = repeaters.clean_stream(self.key.value)
        if not got:
            self.session.open(MessageBox, _("Type a BATC stream's name, such as g4fre, or a whole address "
                                            "starting rtmp://, rtmps:// or srt://, with no spaces."),
                              MessageBox.TYPE_ERROR)
            return
        kind, value = got
        if kind == "key":
            name = self.label.value.strip() or value.upper()
            preset = {"name": name, "stream": value}
        else:
            name = self.label.value.strip() or _default_name(value)
            preset = {"name": name, "url": value}
        replacing = self.preset["name"] if self.preset else None
        try:
            repeaters.save_presets(repeaters.put_preset(repeaters.load_presets(), preset, replacing))
        except (IOError, OSError) as err:
            self.session.open(MessageBox, _("Could not save the preset: %s") % err, MessageBox.TYPE_ERROR)
            return
        log("stream preset saved: %s" % preset)
        self.close(("saved", name))


class FormatStick(Screen):
    """Erasing the USB stick, once the viewer has agreed: what it is doing,
    then how it went. No key closes it while it works."""

    skin = _scale("""
<screen name="LynxFormat" position="center,center" size="1100,420" title="Format USB stick" backgroundColor="#00141414" flags="wfNoBorder">
  <eLabel position="0,0" size="1100,90" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="title" position="40,0" size="1020,90" font="Regular;40" valign="center" foregroundColor="#00ffffff" backgroundColor="#00d0021b"/>
  <widget zPosition="1" name="text" position="40,120" size="1020,200" font="Regular;32" foregroundColor="#00ffffff" backgroundColor="#00141414"/>
  <widget zPosition="1" name="hint" position="40,350" size="1020,44" font="Regular;28" valign="center" foregroundColor="#00c0c0c0" backgroundColor="#00141414"/>
</screen>""")

    def __init__(self, session, stick):
        Screen.__init__(self, session)
        self.stick, self.said, self.result = stick, _("Starting..."), None
        self.setTitle(_("Format USB stick"))
        self["title"] = Label(_("Format USB stick"))
        self["text"] = Label(self.said)
        self["hint"] = Label(_("Leave the stick in, and the box on."))
        self["actions"] = ActionMap(["OkCancelActions"], {"ok": self.leave, "cancel": self.leave}, -1)
        self.poll, self._pc = _timer(self._poll)
        self.onLayoutFinish.append(self._start)

    def _start(self):
        import threading

        def work():
            try:
                room = usbformat.run(usbformat.Box(), self.stick, self._say)
                self.result = _("Done. The stick is empty, with %s free. RECORD will use it.") % recorder.size_text(room)
            except recorder.Problem as e:
                self.result = _(str(e))
            except Exception as e:
                log("format: %r" % e)
                self.result = _("The USB stick could not be formatted: %s") % e
        t = threading.Thread(target=work)
        t.daemon = True
        t.start()
        self.poll.start(300, False)

    def _say(self, text):
        self.said = _(text)                # from the worker: shown by the timer, on Enigma2's thread

    def _poll(self):
        if self.result is None:
            return self["text"].setText(self.said)
        self.poll.stop()
        self["text"].setText(self.result)
        self["hint"].setText(_("OK or EXIT closes"))

    def leave(self):
        if self.result is not None:
            self.close()


def format_stick(session):
    """Settings, yellow: which stick, what is on it, and are you sure?"""
    if recorder.get().active:
        session.open(MessageBox, _("Lynx is recording. Press STOP first."), MessageBox.TYPE_INFO, timeout=10)
        return
    try:
        stick = usbformat.pick(usbformat.Box())
    except recorder.Problem as e:
        log("format: %s" % e)
        session.open(MessageBox, _(str(e)), MessageBox.TYPE_INFO, timeout=20)
        return

    def agreed(yes):
        if yes:
            session.open(FormatStick, stick)
    session.openWithCallback(
        agreed, MessageBox,
        _("Erase this USB stick?\n\n%s, %s\n%s\n\nEverything on it will be lost for good. It is then formatted as FAT32, "
          "which the box, a Mac and Windows can all read.") % (
              stick["label"], recorder.size_text(stick["size"]), usbformat.contents(stick)),
        MessageBox.TYPE_YESNO, default=False)


class LynxUpdater(object):
    """At start-up, and from MENU: a newer Lynx on GitHub? Then ask (or,
    if set, just install), install it with the README's install line, and
    restart the GUI. Network and install in a worker thread."""

    def __init__(self, session):
        self.session = session
        self.busy = False
        self._result = None
        self.poll, self._pc = _timer(self._poll)
        self.later, self._lc = _timer(self.check)

    def start(self, delay_ms):
        if cfg.update_check.value != "off":
            self.later.start(delay_ms, True)

    def _run(self, job, then):
        import threading
        self.busy, self._result, self._then = True, None, then

        def work():
            try:
                self._result = ("ok", job())
            except Exception as e:
                self._result = ("error", e)
        t = threading.Thread(target=work)
        t.daemon = True
        t.start()
        self.poll.start(500, True)

    def _poll(self):
        if self._result is None:
            self.poll.start(500, True)
            return
        self.busy = False
        kind, value = self._result
        self._then(kind, value)

    def check(self, manual=False):
        if self.busy:
            return
        from . import update
        self.manual = manual

        def job():
            sync.fix_clock()              # no battery clock: HTTPS needs the right date
            return update.latest()
        self._run(job, self._checked)

    def _checked(self, kind, value):
        from . import update
        if kind == "error" or not value:
            log("update check: %s" % (value,))
            if self.manual:
                self._say(_("Could not reach GitHub to check for a newer Lynx."))
            return
        have = update.installed()
        self.latest = value
        if not update.newer(have, value) and not (self.manual and have != value[0]):
            log("update check: up to date (%s)" % (have or "copied from a PC")[:7])
            if self.manual:
                self._say(_("This Lynx is up to date."))
            return
        log("update check: %s available (%s)" % (value[0][:7], value[1]))
        if cfg.update_check.value == "auto" and not self.manual:
            return self._install(True)
        text = _("A newer Lynx is ready (%s):\n%s\n\nInstall it now? The picture stops for about a minute "
                 "while the box restarts its menus.") % (value[1], value[2])
        self.session.openWithCallback(self._install, MessageBox, text, MessageBox.TYPE_YESNO,
                                      timeout=60, default=False)

    def _install(self, yes):
        if not yes:
            return
        rec = getattr(self.session.nav, "RecordTimer", None)
        if rec and rec.isRecording():
            log("update: not now, the box is recording")
            return
        if usbformat.busy:
            log("update: not now, Lynx is formatting a USB stick")
            return
        if recorder.get().active:
            log("update: not now, Lynx is recording")
            self._say(_("Lynx is recording. Update it afterwards with MENU, Check for a newer Lynx now."))
            return
        import subprocess
        from . import update
        log("update: installing %s" % self.latest[0][:7])
        self._say(_("Updating Lynx..."), 30)
        self._run(lambda: subprocess.call(["sh", "-c", update.install_command()]), self._installed)

    def _installed(self, kind, value):
        if kind == "error" or value != 0:
            log("update: install failed (%s); see /tmp/lynx-update.log" % (value,))
            self._say(_("The Lynx update did not install; Lynx is as it was. Details in /tmp/lynx-update.log."))
            return
        log("update: installed; restarting the GUI")
        from Screens.Standby import TryQuitMainloop
        self.session.open(TryQuitMainloop, 3)

    def _say(self, text, timeout=8):
        self.session.open(MessageBox, text, MessageBox.TYPE_INFO, timeout=timeout)


_updater = []


def updater(session):
    if not _updater:
        _updater.append(LynxUpdater(session))
    return _updater[0]
