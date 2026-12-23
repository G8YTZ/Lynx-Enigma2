# Lynx-Enigma2: erase and format a USB stick, and nothing else.
#
# Copyright (C) 2026 Justin Cockett, G8YTZ
#
# This program is free software; you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation; either version 2 of the License, or (at your option)
# any later version. See LICENSE.
"""Settings, Format USB stick (Justin, 23 Dec 2026: the box's own Device
Manager leaves "too much possibility to make a mistake and erase the wrong
disk"). There is no list to choose from:

  - only a stick: on USB, and one the kernel calls removable. Never the
    box's flash, a card in its slot, a SATA disc or a USB hard disk
  - only when it is the only stick plugged in
  - never one the box runs from or keeps its own software on
  - what the viewer agreed to is what is erased: the same port, size, name
    and contents, looked at again just before, and written through the very
    file that was checked, which the kernel gives only if nothing uses it

One FAT32 partition, which the box, a Mac and Windows all read.

No Enigma2 imports here, so it tests on any PC. Python 2.7 and 3.
"""
from __future__ import absolute_import, division, print_function

import fcntl
import os
import re
import stat
import struct
import subprocess
import time

from . import recorder
from .log import log
from .recorder import Problem, size_text

SECTOR = 512
START = 2048                            # sectors: the partition begins at 1 MiB
MIN_BYTES = 1000 * 1000 * 1000
MAX_BYTES = 2 * 1000 ** 4               # as far as this kind of partition table goes
WIPE_HEAD = 4 << 20                     # clears the old partition table and file system
WIPE_TAIL = 1 << 20                     # and the spare table a Mac's format keeps at the end
LABEL = "LYNX"
BLKRRPART, BLKFLSBUF = 0x125F, 0x1261
TOOLS = ("/sbin", "/usr/sbin", "/bin", "/usr/bin")
NO_TOOL = "This box has no FAT32 formatter. Install Lynx again to add it (package dosfstools)."

busy = []                               # non-empty while a stick is being formatted


class Box(object):
    """Where the kernel shows its devices; a test gives its own."""
    sys, dev, media = "/sys", "/dev", "/media"
    mounts, swaps, fstab = "/proc/mounts", "/proc/swaps", "/etc/fstab"
    known = "/etc/udev/known_devices"   # OpenATV's list of sticks it has met

    def read(self, path):
        try:
            with open(path) as f:
                return f.read()
        except (IOError, OSError, UnicodeDecodeError):
            return ""

    def block(self, name):
        return os.path.join(self.sys, "block", name)

    def sizeof(self, folder):
        n = self.read(os.path.join(folder, "size")).strip()
        return int(n) * SECTOR if n.isdigit() else 0

    def partitions(self, name):
        try:
            return sorted(n for n in os.listdir(self.block(name)) if re.match(re.escape(name) + r"\d+$", n))
        except OSError:
            return []


def find(box):
    """(sticks, others): USB sticks as dicts, and the names of the other
    USB drives, which Lynx will not format."""
    sticks, others = [], []
    try:
        names = sorted(os.listdir(os.path.join(box.sys, "block")))
    except OSError:
        names = []
    for name in names:
        if not re.match(r"sd[a-z]+$", name):
            continue
        folder = box.block(name)
        port = os.path.realpath(folder)
        size = box.sizeof(folder)
        if not re.search(r"/usb\d+/", port) or not size:
            continue                    # SATA, or a card reader with no card
        label = " ".join((box.read(os.path.join(folder, "device", "vendor")) + " "
                          + box.read(os.path.join(folder, "device", "model"))).split()) or "USB stick"
        if box.read(os.path.join(folder, "removable")).strip() != "1":
            others.append("%s, %s" % (label, size_text(size)))
            continue
        sticks.append({"name": name, "port": port, "size": size, "label": label,
                       "number": box.read(os.path.join(folder, "dev")).strip(),
                       "locked": box.read(os.path.join(folder, "ro")).strip() == "1",
                       "partitions": [(p, box.sizeof(os.path.join(folder, p))) for p in box.partitions(name)]})
    return sticks, others


def _mark(path):
    """A few bytes that tell one stick from another and that merely using it
    does not change: its partition table and the disk's own number."""
    with open(path, "rb") as f:
        head = f.read(1024)
    if len(head) < 1024:
        raise IOError("short read")
    return head[440:512] + head[568:584]


def _in_use(box, stick):
    """[(device, mount point)] of this stick. Problem if the box needs it."""
    devices = [stick["name"]] + [p for p, _ in stick["partitions"]]
    numbers = set(box.read(os.path.join(box.block(stick["name"]), *([] if p == stick["name"] else [p]) + ["dev"])).strip()
                  for p in devices)
    needed = Problem("The box is using this USB stick for itself, so Lynx will not format it.")
    for path in ("/", "/usr", "/etc", "/boot", "/home", "/var"):       # "/" may be shown as /dev/root
        try:
            d = os.stat(path).st_dev
        except OSError:
            continue
        if "%d:%d" % (os.major(d), os.minor(d)) in numbers:
            raise needed
    paths = [os.path.join(box.dev, p) for p in devices]
    mounts = [(m[0], m[1]) for m in recorder._mounts(box.read(box.mounts)) if os.path.realpath(m[0]) in
              [os.path.realpath(p) for p in paths]]
    swaps = [line.split()[0] for line in box.read(box.swaps).splitlines()[1:] if line.split()]
    for dev, where in mounts:
        if not where.startswith((box.media.rstrip("/") + "/", "/media/", "/mnt/", "/autofs/")) or "FlashExpander" in where:
            raise needed
        if any(s.startswith(where.rstrip("/") + "/") for s in swaps):
            raise needed
        try:
            names = os.listdir(where)
        except OSError:
            names = []
        if any(n.startswith(("linuxrootfs", "STARTUP")) or "FlashExpander" in n for n in names):
            raise needed
    if any(s in paths for s in swaps):
        raise needed
    return mounts


def pick(box):
    """The one stick there is to format. Problem says why there is none."""
    sticks, others = find(box)
    if not sticks:
        if others:
            raise Problem("Lynx formats USB sticks only, and this drive says it is a hard disk (%s). "
                          "Format it on a computer, as MS-DOS (FAT32)." % others[0])
        raise Problem(recorder.NO_DISK)
    if len(sticks) > 1:
        raise Problem("There are %d USB sticks in the box (%s). Take out the ones you want to keep, then try again."
                      % (len(sticks), "; ".join("%s, %s" % (s["label"], size_text(s["size"])) for s in sticks)))
    stick = sticks[0]
    if stick["locked"]:
        raise Problem("This USB stick is write-protected. Check it for a small lock switch.")
    if stick["size"] < MIN_BYTES:
        raise Problem("This USB stick is too small to record on (%s)." % size_text(stick["size"]))
    if stick["size"] > MAX_BYTES:
        raise Problem("This USB drive is too big for Lynx to format (%s)." % size_text(stick["size"]))
    if not tool("mkfs.vfat"):
        raise Problem(NO_TOOL)
    stick["mounts"] = _in_use(box, stick)
    try:
        stick["mark"] = _mark(os.path.join(box.dev, stick["name"]))
    except (IOError, OSError) as e:
        log("format: %s: %s" % (stick["name"], e))
        raise Problem("This USB stick cannot be read. It may be faulty.")
    return stick


def contents(stick):
    """What the viewer will lose, in words."""
    used, names = 0, []
    for _, where in stick["mounts"]:
        try:
            used += recorder.total_bytes(where) - recorder.free_bytes(where)
            names += [n for n in sorted(os.listdir(where)) if not n.startswith(".") and n != "lost+found"]
        except OSError:
            continue
    if not stick["mounts"]:
        return "The box cannot open it, so Lynx cannot say what is on it."
    text = "Nothing seen on it."
    if names:
        text = "On it: %s%s (%s used)." % (", ".join(names[:5]), " and %d more" % (len(names) - 5) if len(names) > 5 else "",
                                           size_text(used))
    if len(stick["mounts"]) < len(stick["partitions"]):
        text += " Part of it cannot be opened by the box, so there may be more."
    return text


def tool(name):
    for folder in TOOLS:
        p = os.path.join(folder, name)
        if os.access(p, os.X_OK):
            return p
    return None


def _run(args):
    p = subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    out = p.communicate()[0].decode("utf-8", "replace").strip()
    log("format: %s: %s %s" % (" ".join(args), p.returncode, out[-300:]))
    return p.returncode == 0


def table(sectors, number):
    """A PC partition table with one FAT32 partition over the whole stick."""
    size = min(sectors - START, 0xFFFFFFFF)
    entry = struct.pack("<B3sB3sII", 0, b"\xfe\xff\xff", 0x0C, b"\xfe\xff\xff", START, size)
    return b"\0" * 440 + number + b"\0\0" + entry + b"\0" * 48 + b"\x55\xaa"


def _serial(path):
    """The file system's own number, as /etc/fstab has it, or None."""
    try:
        with open(path, "rb") as f:
            head = f.read(2048)
    except (IOError, OSError):
        return None
    n = head[67:71] if head[82:87] == b"FAT32" else head[39:43] if head[54:57] == b"FAT" else None
    if n:
        h = "%08X" % struct.unpack("<I", n)[0]
        return h[:4] + "-" + h[4:]
    if head[1080:1082] == b"\x53\xef":
        h = "".join("%02x" % b for b in bytearray(head[1128:1144]))
        return "-".join((h[:8], h[8:12], h[12:16], h[16:20], h[20:]))
    return None


def _same(box, stick):
    """The stick as it is now, if it is still the one agreed to."""
    now = pick(box)
    for k in ("name", "port", "size", "label", "number", "partitions", "mark"):
        if now[k] != stick[k]:
            log("format: refused, %s was %r and is %r" % (k, stick[k], now[k]))
            raise Problem("The USB stick has changed since you were asked. Nothing was erased. Please start again.")
    return now


def _wait(test, seconds):
    until = time.time() + seconds
    while time.time() < until:
        if test():
            return True
        time.sleep(0.2)
    return test()


def _write(box, stick):
    """The old contents out, the new partition table in. Everything goes
    through one open file: a stick swapped after the check is never written."""
    path = os.path.join(box.dev, stick["name"])
    try:
        fd = os.open(path, os.O_RDWR | os.O_EXCL)       # refused while anything has it mounted
    except OSError as e:
        log("format: %s: %s" % (path, e))
        raise Problem("Something on the box is using the USB stick. Nothing was erased. "
                      "Take it out, put it back and try again.")
    try:
        st = os.fstat(fd)
        number = "%d:%d" % (os.major(st.st_rdev), os.minor(st.st_rdev))
        head = os.read(fd, 1024)
        if (not stat.S_ISBLK(st.st_mode) or number != stick["number"]
                or os.lseek(fd, 0, os.SEEK_END) != stick["size"]
                or head[440:512] + head[568:584] != stick["mark"]):
            raise Problem("The USB stick has changed since you were asked. Nothing was erased. Please start again.")
        log("format: erasing %s (%s, %s)" % (path, stick["label"], size_text(stick["size"])))
        try:
            for start, count in ((0, WIPE_HEAD), (stick["size"] - WIPE_TAIL, WIPE_TAIL)):
                os.lseek(fd, start, os.SEEK_SET)
                _all(fd, b"\0" * count)
            os.lseek(fd, 0, os.SEEK_SET)
            _all(fd, table(stick["size"] // SECTOR, os.urandom(4)))
            os.fsync(fd)
            fcntl.ioctl(fd, BLKFLSBUF, 0)
        except (IOError, OSError) as e:
            log("format: writing: %s" % e)
            raise Problem("The USB stick could not be written to. It may be faulty.")
        for _ in range(10):
            try:
                fcntl.ioctl(fd, BLKRRPART, 0)
                return
            except (IOError, OSError) as e:
                log("format: new partition table: %s" % e)
                time.sleep(0.5)
        raise Problem("The USB stick was erased but not finished. Take it out, put it back and format it again.")
    finally:
        os.close(fd)


def _all(fd, data):
    while data:
        data = data[os.write(fd, data):]


def _new_partition(box, stick):
    """The path of the partition just made, once the box shows it."""
    name = stick["name"] + "1"
    folder, path = os.path.join(box.block(stick["name"]), name), os.path.join(box.dev, name)

    def there():
        try:
            d = os.stat(path)
        except OSError:
            return False
        return (box.partitions(stick["name"]) == [name]
                and os.path.realpath(box.block(stick["name"])) == stick["port"]
                and box.read(os.path.join(folder, "start")).strip() == str(START)
                and stat.S_ISBLK(d.st_mode)
                and box.read(os.path.join(folder, "dev")).strip() == "%d:%d" % (os.major(d.st_rdev), os.minor(d.st_rdev)))
    if not _wait(there, 10):
        raise Problem("The USB stick was erased but not finished. Take it out, put it back and format it again.")
    return path


def _remember(box, old, new):
    """The box mounts a stick it knows by its file system's number, which has
    just changed: put the new one in its place, and nothing else."""
    for path, before, after in ((box.fstab, "UUID=%s", "UUID=%s"), (box.known, "%s:", "%s:")):
        text = box.read(path)
        lines = text.splitlines(True)
        for i, line in enumerate(lines):
            for o in old:
                if line.startswith(before % o) and (path != box.fstab or line.split()[0] == before % o):
                    lines[i] = line.replace(before % o, after % new, 1)
                    f = lines[i].split()
                    if path == box.fstab and len(f) > 2 and f[2] != "auto":
                        f[2] = "auto"
                        lines[i] = " ".join(f) + "\n"
        if "".join(lines) != text:
            try:
                with open(path + ".lynx", "w") as f:
                    f.write("".join(lines))
                    f.flush()
                    os.fsync(f.fileno())
                os.chmod(path + ".lynx", stat.S_IMODE(os.stat(path).st_mode))
                os.rename(path + ".lynx", path)
                log("format: %s now has %s" % (path, new))
            except (IOError, OSError) as e:
                log("format: %s: %s" % (path, e))


def _mounted(box, path):
    for m in recorder._mounts(box.read(box.mounts)):
        if os.path.realpath(m[0]) == os.path.realpath(path):
            return m[1]
    return None


def run(box, agreed, say=lambda text: None):
    """Formats the stick pick() gave and the viewer agreed to. Returns the
    room on it, in bytes. Problem says what went wrong, and whether anything
    was erased."""
    if busy:
        raise Problem("A USB stick is already being formatted.")
    if recorder.get().active:
        raise Problem("Lynx is recording. Press STOP first.")
    busy.append(agreed["name"])
    hold = os.path.join(box.dev, "nomount." + agreed["name"])     # OpenATV: leave this one alone for now
    held = False
    try:
        stick = _same(box, agreed)
        if not os.path.exists(hold):
            open(hold, "w").close()
            held = True
        old = [s for s in (_serial(os.path.join(box.dev, p)) for p in
                           [stick["name"]] + [p for p, _ in stick["partitions"]]) if s]
        was = [w for _, w in stick["mounts"]]
        say("Getting the stick ready...")
        for _, where in stick["mounts"]:
            if not _run([tool("umount") or "umount", where]):     # never forced: busy means somebody needs it
                for dev, back in stick["mounts"]:
                    if not _mounted(box, dev):
                        _run([tool("mount") or "mount", dev, back])
                raise Problem("Something on the box is using the USB stick. Nothing was erased. "
                              "Stop any recording or time shift, then try again.")
        stick = _same(box, agreed)
        say("Erasing...")
        _write(box, stick)
        part = _new_partition(box, stick)
        say("Formatting...")
        if not _run([tool("mkfs.vfat"), "-F", "32", "-n", LABEL, part]):
            raise Problem("The USB stick was erased, but could not be formatted. It may be faulty.")
        new = _serial(part)
        if new:
            _remember(box, old, new)
    except (IOError, OSError) as e:
        log("format: %s" % e)
        raise Problem("The USB stick could not be formatted: %s" % e)
    finally:
        del busy[:]
        if held:
            try:
                os.remove(hold)
            except OSError:
                pass
    say("Checking...")
    where = _mounted(box, part)
    if not where:
        taken = [m[1] for m in recorder._mounts(box.read(box.mounts))]
        where = next(w for w in was + [os.path.join(box.media, "usb%s" % (n or "")) for n in range(20)] if w not in taken)
        if not os.path.isdir(where):
            os.makedirs(where)
        if not _run([tool("mount") or "mount", "-t", "vfat", part, where]) or not _mounted(box, part):
            raise Problem("The USB stick is formatted. Take it out and put it back, and the box should open it.")
    try:
        folder = os.path.join(where, recorder.FOLDER)
        if not os.path.isdir(folder):
            os.makedirs(folder)
        room = recorder.free_bytes(where)
    except OSError as e:
        log("format: %s: %s" % (where, e))
        raise Problem("The USB stick is formatted. Take it out and put it back before you record.")
    log("format: done, %s free at %s" % (size_text(room), where))
    return room
