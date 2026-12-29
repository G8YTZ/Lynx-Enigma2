#!/usr/bin/env python3
# Lynx-Enigma2: watch what the satellite tuner is doing, on the box itself.
#
# Copyright (C) 2026 Justin Cockett, G8YTZ. GPL-2.0-or-later; see LICENSE.
"""Shows, once a second, the frequency and symbol rate the tuner has been
given, whether it has locked, and the signal level, while Lynx (or anything
else on the box) tunes. Enigma2's own signal figures only exist once a
channel is locked and playing, so they say nothing about a tune that fails.

  python3 tuner_check.py [seconds]      (120 if not given; Ctrl-C stops it)

It opens the tuner read only, beside Enigma2: it cannot tune, or change the
LNB supply. Frequencies are what arrives at the socket: 1322 MHz reads 1322.

The kernel remembers the last tune after the tuner is let go, so a tuner
nobody holds is reported as idle, with what it was last given (Justin's first
trial, 29 Dec 2026, showed one such for 39 s as if it were a tune).
"""
from __future__ import absolute_import, division, print_function

import ctypes
import errno
import fcntl
import glob
import os
import sys
import time

DTV_FREQUENCY, DTV_SYMBOL_RATE, DTV_DELIVERY_SYSTEM = 3, 8, 17
DTV_STAT_SIGNAL_STRENGTH, DTV_STAT_CNR = 62, 63
SCALE_DECIBEL, SCALE_RELATIVE = 1, 2
SYSTEMS = {5: "DVB-S", 6: "DVB-S2"}
HAS_SIGNAL, HAS_CARRIER, HAS_LOCK = 0x01, 0x02, 0x10
SETTINGS = "/etc/enigma2/settings"
WANTED = ("config.Nims.0.", "config.plugins.lynxrepeaters.supply")


class _Stat(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("scale", ctypes.c_uint8), ("value", ctypes.c_int64)]


class _Stats(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("len", ctypes.c_uint8), ("stat", _Stat * 4)]


class _Buffer(ctypes.Structure):
    _fields_ = [("data", ctypes.c_uint8 * 32), ("len", ctypes.c_uint32),
                ("reserved1", ctypes.c_uint32 * 3), ("reserved2", ctypes.c_void_p)]


class _Union(ctypes.Union):
    _fields_ = [("data", ctypes.c_uint32), ("st", _Stats), ("buffer", _Buffer)]


class Property(ctypes.Structure):
    _pack_ = 1
    _layout_ = "ms"
    _fields_ = [("cmd", ctypes.c_uint32), ("reserved", ctypes.c_uint32 * 3),
                ("u", _Union), ("result", ctypes.c_int)]


class Properties(ctypes.Structure):
    _fields_ = [("num", ctypes.c_uint32), ("props", ctypes.POINTER(Property))]


def _ior(nr, size):
    return (2 << 30) | (size << 16) | (ord("o") << 8) | nr


FE_READ_STATUS = _ior(69, 4)
FE_READ_SIGNAL_STRENGTH = _ior(71, 2)
FE_GET_PROPERTY = _ior(83, ctypes.sizeof(Properties))


def get(fd, cmd):
    """One property of the tuner, or None if its driver will not say."""
    p = (Property * 1)()
    p[0].cmd = cmd
    try:
        fcntl.ioctl(fd, FE_GET_PROPERTY, Properties(1, p))
    except (IOError, OSError):
        return None
    return p[0].u


def number(fd, cmd):
    u = get(fd, cmd)
    return u.data if u else None


def stats(fd, cmd):
    """{scale: value} for a signal statistic."""
    u = get(fd, cmd)
    if not u:
        return {}
    return dict((u.st.stat[i].scale, u.st.stat[i].value) for i in range(min(u.st.len, 4)))


def dbm_from_strength(strength):
    """As plugin/LynxRepeaters/rs6060.py level_dbm(): the RS6060 driver's
    0 to 65535 strength back to dBm. Uncalibrated, and right for that tuner only."""
    pct = strength / 656.0
    if pct < 5:
        return None
    if pct < 65:
        gain = 8500 - (pct - 5) * 100 / 3.0
    elif pct < 90:
        gain = 6500 - (pct - 65) * 200 / 3.0
    else:
        gain = 4500 - (pct - 90) * 500
    return -gain / 100.0 + 2.79


def in_use(path):
    """Whether another program (Enigma2) has the tuner open."""
    for link in glob.glob("/proc/[0-9]*/fd/*"):
        if link.split("/")[2] == str(os.getpid()):
            continue
        try:
            if os.readlink(link) == path:
                return True
        except (IOError, OSError):
            pass
    return False


def read(fd):
    """What the tuner says now, or None when it will not answer."""
    status = ctypes.c_uint32()
    try:
        fcntl.ioctl(fd, FE_READ_STATUS, status)
    except (IOError, OSError):
        return None
    out = {"status": status.value, "khz": number(fd, DTV_FREQUENCY), "sr": number(fd, DTV_SYMBOL_RATE),
           "system": number(fd, DTV_DELIVERY_SYSTEM)}
    level = stats(fd, DTV_STAT_SIGNAL_STRENGTH)
    strength, out["why"] = level.get(SCALE_RELATIVE), None
    if not strength:
        raw = ctypes.c_uint16()
        try:
            fcntl.ioctl(fd, FE_READ_SIGNAL_STRENGTH, raw)
            strength = raw.value
        except (IOError, OSError) as e:
            strength, out["why"] = None, errno.errorcode.get(e.errno, str(e.errno))
    out["strength"], out["dbm"] = strength, level.get(SCALE_DECIBEL)
    out["cnr"] = stats(fd, DTV_STAT_CNR).get(SCALE_DECIBEL)
    return out


def describe(r, rs6060=True, used=True):
    if r is None:
        return "asleep: the tuner does not answer"
    if not r["khz"]:
        return "not tuned yet"
    if not used or r.get("why") == "EAGAIN":     # EAGAIN: the kernel has no tune running
        return "idle, nothing is tuning (last given %.3f MHz, %g kS/s, %s)" % (
            r["khz"] / 1000.0, (r["sr"] or 0) / 1000.0, SYSTEMS.get(r["system"], "system %s" % r["system"]))
    lock = ("LOCKED" if r["status"] & HAS_LOCK else
            "no lock, but some signal seen" if r["status"] & (HAS_SIGNAL | HAS_CARRIER) else "no lock")
    parts = ["%.3f MHz" % (r["khz"] / 1000.0), "%g kS/s" % ((r["sr"] or 0) / 1000.0),
             SYSTEMS.get(r["system"], "system %s" % r["system"]), lock]
    dbm = r["dbm"] / 1000.0 if r["dbm"] else (dbm_from_strength(r["strength"]) if rs6060 and r["strength"] else None)
    parts.append("level " + ("not given (%s)" % r.get("why") if r["strength"] is None and dbm is None else
                             "%s (strength %s of 65535)" % ("about %.0f dBm" % dbm if dbm is not None else "very low",
                                                            r["strength"])))
    if r["cnr"] and r["status"] & HAS_LOCK:
        parts.append("MER %.1f dB" % (r["cnr"] / 1000.0))
    return ", ".join(parts)


def settings(path=SETTINGS):
    try:
        with open(path) as f:
            return [line.strip() for line in f if line.startswith(WANTED)]
    except (IOError, OSError):
        return []


def main(seconds=120):
    is_rs6060 = False
    for name in glob.glob("/sys/bus/i2c/devices/*/name"):
        try:
            with open(name) as f:
                is_rs6060 = is_rs6060 or f.read().strip() == "rs6060"
        except (IOError, OSError):
            pass
    print("Tuner chip RS6060: %s" % ("yes" if is_rs6060 else "not found"))
    for line in settings():
        print(line)
    tuners = []
    for path in sorted(glob.glob("/dev/dvb/adapter*/frontend*")):
        try:
            tuners.append((path, os.open(path, os.O_RDONLY | os.O_NONBLOCK)))
        except (IOError, OSError) as e:
            print("%s: %s" % (path, e))
    if not tuners:
        print("No tuner could be opened.")
        return 1
    print("Watching for %d seconds. Now choose the repeater in Lynx." % seconds)
    idle = {}
    try:
        end = time.time() + seconds
        while time.time() < end:
            for path, fd in tuners:
                text = describe(read(fd), is_rs6060, in_use(path))
                # An idle tuner is said once; a tune, every second.
                if idle.get(path) != text:
                    print("%s %s: %s" % (time.strftime("%H:%M:%S"), path.split("/dev/dvb/")[1], text))
                idle[path] = text if text.startswith(("idle", "asleep", "not tuned")) else None
            sys.stdout.flush()
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        for _path, fd in tuners:
            os.close(fd)
    return 0


if __name__ == "__main__":
    sys.exit(main(int(sys.argv[1]) if len(sys.argv) > 1 else 120))
