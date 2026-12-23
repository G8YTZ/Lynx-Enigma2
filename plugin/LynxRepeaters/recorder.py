# Lynx-Enigma2: record what Lynx is showing to a USB stick.
#
# Copyright (C) 2026 Justin Cockett, G8YTZ
#
# This program is free software; you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation; either version 2 of the License, or (at your option)
# any later version. See LICENSE.
"""RECORD and STOP on the remote (Justin, 23 Dec 2026). One recording at a
time, a transport stream (.ts) in the stick's "movie" folder with Enigma2's
own .meta beside it, so the box's movie list shows it too. Three sources:

  AirJob      on air: Enigma2's own recorder, which shares the tuner with
              the picture
  SrtJob      an SRT stream: its bytes exactly as sent, over a second
              connection to the hub
  FfmpegJob   a BATC stream (or any other address): the box's ffmpeg copies
              it into a transport stream, over a second connection

The box's own stream players (5001, 5002) cannot record, hence the last two.

No Enigma2 imports here, so it tests on any PC. Python 2.7 and 3.
"""
from __future__ import absolute_import, division, print_function

import io
import os
import re
import signal
import subprocess
import threading
import time

from . import eit, guide, srt
from .log import log

FOLDER = "movie"                    # where Enigma2 looks for recordings
START_FREE = 500 * 1000 * 1000      # less room than this: do not start
STOP_FREE = 100 * 1000 * 1000       # down to this: stop, with the file whole
FAT_LIMIT = 3900 * 1000 * 1000      # FAT32 holds files up to 4 GB: go on in another
FIRST_S = 25                        # nothing at all by then: it is not going to
QUIET_S = 600                       # nothing new for this long: finish by itself
RETRY_S = 3                         # an SRT stream that dropped: join again after this
MARKER = "lynx-rec"                 # in ffmpeg's command line, to find a stray one
ERRORS = "/tmp/lynx-rec.log"
LABEL_MAX = 60                      # the names on one line of the recordings list
SIDECARS = (".meta", ".ap", ".sc", ".cuts", ".eit")


# Justin's words (23 Dec 2026), for RECORD, STOP and FILE LIST alike
NO_DISK = "No USB disk drive installed. Put a USB stick in the box and wait a few seconds."


class Problem(Exception):
    """Why it cannot record, in words for the viewer."""


# Where to record

def _mounts(text):
    out = []
    for line in text.splitlines():
        f = line.split()
        if len(f) >= 4:
            where = re.sub(r"\\([0-7]{3})", lambda m: chr(int(m.group(1), 8)), f[1])
            out.append((f[0], where, f[2], f[3].split(",")))
    return out


def disks(mounts_text, own_folder=None):
    """The mounted sticks and discs a recording could go on, as dicts:
    every USB (or SATA) one, then the box's own recording folder when that
    is on something else mounted (a network share or a card). Never the
    box's internal flash."""
    out, mounts = [], _mounts(mounts_text)
    for dev, where, fs, opts in mounts:
        if dev.startswith("/dev/sd") and where.startswith(("/media/", "/mnt/", "/autofs/")):
            if not any(d["dev"] == dev for d in out):
                out.append({"dev": dev, "path": where, "fs": fs, "ro": "ro" in opts,
                            "folder": os.path.join(where, FOLDER)})
    if own_folder and not out:
        own = os.path.normpath(os.path.realpath(own_folder))
        over = [m for m in mounts if m[1] != "/" and (own + "/").startswith(m[1].rstrip("/") + "/")]
        if over:
            dev, where, fs, opts = max(over, key=lambda m: len(m[1]))
            if fs in ("nfs", "nfs4", "cifs") or dev.startswith("/dev/mmcblk1"):
                out.append({"dev": dev, "path": where, "fs": fs, "ro": "ro" in opts, "folder": own})
    return out


def free_bytes(path):
    s = os.statvfs(path)
    return s.f_bavail * s.f_frsize


def read_mounts():
    with open("/proc/mounts") as f:
        return f.read()


def total_bytes(path):
    s = os.statvfs(path)
    return s.f_blocks * s.f_frsize


def read_partitions():
    try:
        with open("/proc/partitions") as f:
            return f.read()
    except (IOError, OSError):
        return ""


def unopened(partitions_text, mounts_text):
    """[(device, bytes)] of the USB partitions the box has not mounted,
    largest first: usually a format it cannot read. A stick prepared on a Mac
    has a small first partition the box does mount, and that one looks full."""
    sizes = {}
    for line in partitions_text.splitlines():
        f = line.split()
        if len(f) == 4 and f[2].isdigit() and re.match(r"sd[a-z]+\d*$", f[3]):
            sizes[f[3]] = int(f[2]) * 1024
    mounted = set(m[0] for m in _mounts(mounts_text))
    out = []
    for name, size in sizes.items():
        parts = [n for n in sizes if n != name and re.match(re.escape(name) + r"\d+$", n)]
        if size and not parts and "/dev/" + name not in mounted:
            out.append(("/dev/" + name, size))
    return sorted(out, key=lambda x: x[1], reverse=True)


def no_disk_text(shut=()):
    """Why there is nothing to record on: no stick, or one the box cannot open."""
    if not shut:
        return NO_DISK
    return ("The box cannot open this USB stick (%s, %s): it is probably in a format the box does not read. "
            "Lynx can format it, which erases it: Settings, then yellow." % (shut[0][0], size_text(shut[0][1])))


def choose(found, free=None, total=None, shut=()):
    """The disc to record on: the one with most room. Problem if none will do.
    shut: unopened(), to explain a stick whose main partition is not mounted."""
    if not found:
        raise Problem(no_disk_text(shut))
    free, total = free or free_bytes, total or total_bytes
    usable = []
    for d in found:
        if d["ro"]:
            continue
        try:
            usable.append((free(d["path"]), d))
        except OSError as e:
            log("record: %s: %s" % (d["path"], e))
    if not usable:
        raise Problem("The USB stick cannot be written to. It may be locked, or need checking on a computer.")
    room, best = max(usable, key=lambda x: x[0])
    if room < START_FREE:
        size = total(best["path"])
        log("record: %s at %s (%s): %s free of %s; not opened: %s" % (
            best["dev"], best["path"], best["fs"], size_text(room), size_text(size), list(shut)))
        if shut and shut[0][1] > size:
            raise Problem("The box can only open a small part of this USB stick (%s, %s). It cannot open the main part "
                          "(%s), probably because of its format. Lynx can format it, which erases it: Settings, then yellow."
                          % (best["path"], size_text(size), size_text(shut[0][1])))
        if size < 2 * START_FREE:
            raise Problem("The USB stick at %s is too small to record on: %s in all." % (best["path"], size_text(size)))
        raise Problem("The USB stick at %s is full: %s free of %s. Press FILE LIST to delete some recordings, "
                      "or delete other files on a computer." % (best["path"], size_text(room), size_text(size)))
    return best


def size_text(n):
    return "%.1f GB" % (n / 1e9) if n >= 1e9 else "%d MB" % (n // 1000000)


def length_text(seconds):
    s = int(max(0, seconds))
    return "%d:%02d:%02d" % (s // 3600, s % 3600 // 60, s % 60)


def file_name(call, title, when, part=1):
    """As Enigma2 names its own, in characters a FAT stick takes."""
    bits = [time.strftime("%Y%m%d %H%M%S", time.localtime(when)), call]
    if title:
        bits.append(title)
    name = " - ".join(bits)
    if part > 1:
        name += " part %d" % part
    name = re.sub(r"[^A-Za-z0-9 ._+()&',-]", "_", name)
    return name[:120].strip(" .") + ".ts"


def write_meta(path, name, description, when):
    """Enigma2's description of a recording: reference, name, description,
    time and tags, a line each."""
    clean = [" ".join((x or "").split()) for x in (name, description)]
    with io.open(path + ".meta", "w", encoding="utf-8") as f:
        f.write(u"1:0:1:0:0:0:0:0:0:0:\n%s\n%s\n%d\nLynx\n" % (clean[0], clean[1], int(when)))


def names_text(names, most=LABEL_MAX):
    """"G8YTZ Justin, G4ABC Dave and 3 more": as many as fit, the first
    always (cut if need be)."""
    text = guide.clip(names[0], most)
    for i, n in enumerate(names[1:], 1):
        if len(text) + 2 + len(n) > most:
            return "%s and %d more" % (text, len(names) - i)
        text += ", " + n
    return text


def rename(path, name):
    """Another name in a finished recording's .meta, the rest left as it is
    (on air Enigma2 writes it, with the real service reference). Only a
    label: a stick gone or full leaves the recording as it was."""
    meta, new = path + ".meta", path + ".meta.new"
    try:
        with open(meta, "rb") as f:
            lines = f.read().split(b"\n")
        if len(lines) < 2:
            return
        clean = " ".join(name.split())
        lines[1] = clean if isinstance(clean, bytes) else clean.encode("utf-8")
        with open(new, "wb") as f:
            f.write(b"\n".join(lines))
            f.flush()
            os.fsync(f.fileno())
        os.rename(new, meta)
    except (IOError, OSError) as e:
        log("record: label: %s" % e)
        try:
            os.remove(new)
        except OSError:
            pass


def recordings(folders):
    """Every .ts recording in these folders, newest first."""
    out = []
    for folder in folders:
        try:
            names = os.listdir(folder)
        except OSError:
            continue
        for n in names:
            path = os.path.join(folder, n)
            if not n.endswith(".ts"):
                continue
            try:
                st = os.stat(path)
            except OSError:
                continue
            name, about, when = n[:-3], "", st.st_mtime
            try:
                with io.open(path + ".meta", encoding="utf-8", errors="replace") as f:
                    lines = f.read().split("\n")
                name, about = lines[1].strip() or name, lines[2].strip()
                when = int(lines[3]) or when
            except (IOError, OSError, IndexError, ValueError):
                pass
            out.append({"path": path, "name": name, "about": about, "when": when, "size": st.st_size})
    out.sort(key=lambda r: r["when"], reverse=True)
    return out


def details(path):
    """One recording, as recordings() gives it."""
    for r in recordings([os.path.dirname(path)]):
        if r["path"] == path:
            return r
    return {"path": path, "name": os.path.basename(path)[:-3], "about": "", "when": time.time(), "size": 0}


def sample(path, part, count):
    """Transport stream packets from this far (0 to 1) into a recording,
    starting on a packet."""
    with open(path, "rb") as f:
        f.seek(0, os.SEEK_END)
        size = f.tell()
        f.seek(max(0, min(int(size * part), size - count)) // 188 * 188)
        data = f.read(count)
    for i in range(min(188, max(0, len(data) - 376))):
        if data[i:i + 1] == data[i + 188:i + 189] == data[i + 376:i + 377] == b"\x47":
            return data[i:]
    return data


def delete(path):
    """A recording and Enigma2's files beside it."""
    if os.path.exists(path):
        os.remove(path)
    for p in [path + s for s in SIDECARS] + [path[:-3] + ".eit"]:
        try:
            os.remove(p)
        except OSError:
            pass


# The three ways of recording: start(path, name, description, when), stop(),
# failed (words, once it has ended by itself), and events(): the guide in
# what is being recorded, if the job sees it.

class AirJob(object):
    on_air = True

    def __init__(self, nav, ref):
        self.nav, self.ref = nav, ref
        self.service, self.failed = None, None

    def copy(self):
        return AirJob(self.nav, self.ref)

    def events(self):
        return []                              # Enigma2 has it: see screens._look_after_recording

    def start(self, path, name, description, when):
        service = self.nav.recordService(self.ref)
        if service is None:
            raise Problem("The box cannot record this programme.")
        # The end time only labels the recording: STOP ends it.
        err = service.prepare(path, int(when), int(when) + 3600, -1, name, description, "Lynx")
        if not err:
            err = service.start()
        if err:
            self.nav.stopRecordService(service)
            raise Problem("The box could not start recording (error %s)." % err)
        self.service = service

    def stop(self):
        service, self.service = self.service, None
        if service is not None:
            self.nav.stopRecordService(service)
            subprocess.Popen(["sync"])             # so the stick can be taken out


class SrtJob(object):
    on_air = False
    CHUNK = 188 * 1024

    def __init__(self, sp, read=srt.read, programme=None):
        self.sp, self.read, self.programme = sp, read, programme
        self.guide = eit.Reader()
        self.failed, self.stopping = None, threading.Event()
        self.thread = None

    def copy(self):
        return SrtJob(self.sp, self.read, self.programme)

    def events(self):
        services = self.guide.services
        if self.programme is not None and self.programme not in services:
            return []
        return self.guide.events(self.programme)

    def _look(self, data):
        """The guide's own packets, out of what is being saved (the bar's
        guide over SRT is not read again until a programme runs out)."""
        b = bytearray(data)
        for i in range(0, len(b) - 187, 188):
            if b[i] == 0x47 and b[i + 2] == eit.EIT_PID and not b[i + 1] & 0x1F:
                self.guide.feed(b[i:i + 188])

    def start(self, path, name, description, when):
        write_meta(path, name, description, when)
        self.out = open(path, "wb")
        self.thread = threading.Thread(target=self._run)
        self.thread.daemon = True
        self.thread.start()

    def _run(self):
        held = []                                  # bytes not yet written
        count = [0]

        def write():
            data = b"".join(held)
            del held[:]
            count[0] = 0
            self.out.write(data)
            self.out.flush()                       # the file's size shows it is running

        def feed(data):
            held.append(data)
            count[0] += len(data)
            if count[0] >= self.CHUNK:
                write()
            try:
                self._look(data)
            except Exception as e:                 # only the label: never the recording
                log("record: guide: %s" % e)
        try:
            while not self.stopping.is_set():
                self.read(self.sp, 86400, feed, self.stopping.is_set)
                write()
                self.stopping.wait(RETRY_S)        # dropped: join again
        except (IOError, OSError) as e:
            self.failed = str(e)
        finally:
            try:
                self.out.flush()
                os.fsync(self.out.fileno())
                self.out.close()
            except (IOError, OSError, ValueError) as e:
                self.failed = self.failed or str(e)

    def stop(self):
        self.stopping.set()
        if self.thread:
            self.thread.join(3)


class FfmpegJob(object):
    on_air = False

    def __init__(self, url):
        self.url, self.proc, self._failed = url, None, None

    def copy(self):
        return FfmpegJob(self.url)

    def events(self):
        return []                                  # a BATC stream carries no guide

    def command(self, path):
        # A long look at the start: some repeaters' keyframes are far apart,
        # and a picture not found by then would be left out.
        return ["ffmpeg", "-nostdin", "-hide_banner", "-loglevel", "error", "-y",
                "-analyzeduration", "10000000", "-probesize", "10000000", "-i", self.url,
                "-map", "0:v?", "-map", "0:a?", "-c", "copy", "-metadata", "comment=" + MARKER,
                "-flush_packets", "1", "-f", "mpegts", path]

    def start(self, path, name, description, when):
        write_meta(path, name, description, when)
        try:
            with open(ERRORS, "w") as errors:
                self.proc = subprocess.Popen(self.command(path), stdout=errors, stderr=errors, preexec_fn=os.setsid)
        except (OSError, ValueError) as e:
            log("record: ffmpeg: %s" % e)
            raise Problem("This box has no ffmpeg, which recording a BATC stream needs.")

    @property
    def failed(self):
        if self._failed is None and self.proc and self.proc.poll() is not None:
            try:
                with open(ERRORS) as f:
                    lines = [x.strip() for x in f if x.strip()]
            except (IOError, OSError):
                lines = []
            self._failed = lines[-1][:160] if lines else "the stream ended"
        return self._failed

    def stop(self):
        proc = self.proc
        if proc and proc.poll() is None:
            for sig, wait in ((signal.SIGTERM, 2.0), (signal.SIGKILL, 1.0)):
                try:
                    os.killpg(proc.pid, sig)
                except OSError:
                    break
                end = time.time() + wait
                while proc.poll() is None and time.time() < end:
                    time.sleep(0.05)
                if proc.poll() is not None:
                    break
        subprocess.Popen(["sync"])


def stream_job(stream):
    """The job for one of Lynx's streams (streams.py, srt.py)."""
    url = stream.get("url") or ""
    if url.startswith("srt://") and "&" not in url:
        from .sync import _parts
        sp = srt.spec({"srt": _parts(url)})
        if sp:
            return SrtJob(sp, programme=stream.get("programme"))
    return FfmpegJob(url)


def stop_strays():
    """An ffmpeg still recording after the GUI crashed or restarted."""
    os.system("pkill -f 'comment=%s' >/dev/null 2>&1" % MARKER)


class Recorder(object):
    """The one recording. tick() every few seconds looks after it; told(text,
    good) is called when it ends by itself."""

    def __init__(self):
        self.job, self.entry, self.path = None, None, None
        self.told = None
        self.clock = time.time
        self.stations, self.titles = [], []       # heard in this part, for its label

    @property
    def active(self):
        return self.job is not None

    @property
    def on_air(self):
        return self.job is not None and self.job.on_air

    def holds(self, entry):
        """Is this on-air entry the very carrier being recorded?"""
        return bool(self.on_air and entry.get("box_khz")
                    and entry.get("box_khz") == self.entry.get("box_khz"))

    def seconds(self):
        return self.clock() - self.began if self.active else 0

    def start(self, job, entry, title, description, disk):
        """disk: from choose(). Raises Problem."""
        if self.active:
            raise Problem("%s is already being recorded." % self.entry["call"])
        folder = disk["folder"]
        try:
            if not os.path.isdir(folder):
                os.makedirs(folder)
        except OSError as e:
            log("record: %s: %s" % (folder, e))
            raise Problem("The USB stick cannot be written to. It may be locked, or need checking on a computer.")
        self.entry, self.disk, self.title, self.description = entry, disk, title, description
        self.began, self.part, self.done_bytes = self.clock(), 1, 0
        self._open(job)
        log("record: %s to %s (%s)" % (entry["call"], self.path, disk["fs"]))

    def _open(self, job):
        now = self.clock()
        path = os.path.join(self.disk["folder"], file_name(self.entry["call"], self.title, self.began, self.part))
        name = self._name(self.title, self.part)
        try:
            job.start(path, name, self.description, now)
        except (IOError, OSError) as e:
            log("record: %s: %s" % (path, e))
            raise Problem("The USB stick cannot be written to. It may be locked, or need checking on a computer.")
        self.job, self.path = job, path
        self.size, self.grew = 0, now
        self.stations, self.titles = [], []

    def note(self, events):
        """What the guide of the programme being recorded says is on now
        (Justin, 23 Dec 2026: labelled with the incoming callsign, or the
        Media player's track): each one once, for the label. The carousel's
        stills, 30 to 60 s each, are left out as they are from the pop-up."""
        now = self.clock()
        on = [e for e in events if e["title"] and guide.is_now(e, now)]
        if not self.active or not on:
            return
        e = max(on, key=lambda x: x["begin"])      # an old one can linger past its end
        if guide.on_air_station([e], now):
            names = self.stations
        elif guide.worth_a_pop([e], now) or e["short"].startswith("From the media player"):
            names = self.titles
        else:
            return
        if e["title"] not in names:
            names.append(e["title"])

    def _label(self, path, part, names):
        """Once a part is finished: the stations heard in it, else what was
        on (names); as it was if the guide said nothing."""
        if names:
            rename(path, self._name(names_text(names), part))

    def _name(self, title, part):
        name = self.entry["call"] + (": " + title if title else "")
        return name + (" (part %d)" % part if part > 1 else "")

    def stop(self):
        """Ends it. (seconds, bytes) recorded, or None if nothing was."""
        if not self.active:
            return None
        self.note(self.job.events())
        seconds, job = self.seconds(), self.job
        self.job = None
        job.stop()
        try:
            size = os.path.getsize(self.path)
        except OSError:
            size = 0
        if not size:
            try:
                delete(self.path)
            except OSError:
                pass
        else:
            self._label(self.path, self.part, self.stations or self.titles)
        total = self.done_bytes + size
        log("record: stopped after %d s, %d bytes" % (seconds, total))
        return (seconds, total) if total else None

    def _end(self, why):
        call = self.entry["call"]
        got = self.stop()
        log("record: ended by itself: %s" % why)
        if self.told:
            if got:
                self.told("%s The recording of %s up to then is kept (%s, %s)." % (
                    why, call, length_text(got[0]), size_text(got[1])))
            else:
                self.told("%s Nothing of %s was recorded." % (why, call))

    def _present(self):
        dev = self.disk["dev"]
        return not dev.startswith("/dev/") or os.path.exists("/sys/class/block/" + os.path.basename(dev))

    def tick(self):
        if not self.active:
            return
        now = self.clock()
        self.note(self.job.events())
        try:
            # Enigma2 and ffmpeg make the file only when something arrives.
            size = os.path.getsize(self.path) if self.size or os.path.exists(self.path) else 0
            room = free_bytes(self.disk["folder"])
            here = self._present()
        except OSError:
            here = False
        if not here:
            return self._end("The USB stick has gone.")
        if size != self.size:
            self.size, self.grew = size, now
        if self.job.failed:
            log("record: %s" % self.job.failed)
            return self._end("The stream ended, or could not be recorded." if room > STOP_FREE
                             else "The USB stick is full.")
        if room < STOP_FREE:
            return self._end("The USB stick is full.")
        if not size and self.part == 1 and now - self.grew > FIRST_S:
            return self._end("Nothing arrived to record.")
        if now - self.grew > QUIET_S:
            return self._end("No signal for %d minutes." % (QUIET_S // 60))
        if self.disk["fs"] in ("vfat", "msdos") and size > FAT_LIMIT:
            old, old_size, old_path = self.job, size, self.path
            heard = self.stations or self.titles
            self.part += 1
            try:
                self._open(old.copy())             # the next part first: no gap
            except Problem as e:
                self.part -= 1
                return self._end(str(e))
            old.stop()
            self._label(old_path, self.part - 1, heard)
            self.done_bytes += old_size
            log("record: on to part %d" % self.part)


_the = []


def get():
    if not _the:
        _the.append(Recorder())
    return _the[0]
