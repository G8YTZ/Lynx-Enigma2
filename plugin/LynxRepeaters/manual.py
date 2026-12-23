# Lynx-Enigma2: the user guide, on the box.
#
# Copyright (C) 2026 Justin Cockett, G8YTZ
#
# This program is free software; you can redistribute it and/or modify it
# under the terms of the GNU General Public License as published by the Free
# Software Foundation; either version 2 of the License, or (at your option)
# any later version. See LICENSE.
"""Portal on the remote (Justin, 23 Dec 2026) opens the user guide. The box
has no browser for GitHub's page, so Lynx shows the same README itself: the
installer puts a copy beside the plugin, so it is always the guide to the
version installed, and it needs no network. This turns its Markdown (only
what the README uses) into sections of plain text with Enigma2's colour
codes. A paragraph with WEB_ONLY in it is left out here, as are pictures.
No Enigma2 imports, so it tests on any PC.
"""
from __future__ import absolute_import, division, print_function

import io
import os
import re

HERE = os.path.dirname(os.path.abspath(__file__))
FILES = (os.path.join(HERE, "README.md"),                 # as installed
         os.path.join(HERE, "..", "..", "README.md"))     # in the repository
URL_TEXT = "github.com/\nG8YTZ/Lynx-Enigma2"             # tools/make_qr.py draws the code
FIRST = "The remote at a glance"                          # where it opens
WEB_ONLY = "<!-- web only -->"
PLAIN, BOLD = "\\c00e0e0e0", "\\c00ffd200"

_ITEM = re.compile(r"^( *)(-|\d+\.) +(.*)$")
_HEADING = re.compile(r"^(#{1,3}) +(.*)$")
_CODE = re.compile(r"(`[^`]+`)")


def inline(text):
    """Links as their words, bold in yellow, code as it is."""
    out = []
    for part in _CODE.split(text):
        if part.startswith("`") and part.endswith("`") and len(part) > 2:
            out.append(part[1:-1])
            continue
        part = re.sub(r"\[([^\]]+)\]\([^)]*\)", r"\1", part)
        out.append(re.sub(r"\*\*(.+?)\*\*", lambda m: BOLD + m.group(1) + PLAIN, part))
    return "".join(out)


def _cells(line):
    return [c.strip() for c in line.strip().strip("|").split("|")]


def _table(lines):
    """Each row as its first cell, then the others under it by their
    headings: three columns side by side are too narrow on a TV."""
    head, out = _cells(lines[0]), []
    for line in lines[2:]:
        cells = _cells(line)
        row = [BOLD + cells[0].replace("**", "") + PLAIN]
        for name, cell in zip(head[1:], cells[1:]):
            if cell:
                row.append("    %s: %s" % (name, inline(cell)))
        out.append("\n".join(row))
    return out


def _code(lines):
    # Enigma2 would read \n or \t in a command as a new line or a tab.
    if any("\\" in line for line in lines):
        return "    (A long command: copy it from the guide on GitHub.)"
    return "\n".join("    " + line.strip() for line in lines)


def _body(lines):
    """A section's lines as text, a blank line between paragraphs."""
    blocks, para, i = [], [], 0

    def flush():
        if para and WEB_ONLY not in " ".join(para):
            blocks.append(inline(" ".join(para)))
        del para[:]
    while i < len(lines):
        line = lines[i]
        s = line.strip()
        i += 1
        item = _ITEM.match(line)
        if s.startswith("```"):
            flush()
            code = []
            while i < len(lines) and not lines[i].strip().startswith("```"):
                code.append(lines[i])
                i += 1
            i += 1
            blocks.append(_code(code))
        elif s.startswith("|"):
            flush()
            table = [s]
            while i < len(lines) and lines[i].strip().startswith("|"):
                table.append(lines[i])
                i += 1
            blocks.extend(_table(table))
        elif not s or s.startswith("!["):
            flush()
        elif item:
            flush()
            mark = u"\u2022" if item.group(2) == "-" else item.group(2)
            blocks.append("%s%s %s" % (" " * (2 * len(item.group(1))), mark, inline(item.group(3))))
        else:
            para.append(s)
    flush()
    return "\n\n".join(blocks)


def parse(text):
    """[(heading, text)] in the README's order; a heading with nothing of
    its own under it is left out."""
    found, code = [["About Lynx", []]], False
    for line in text.splitlines():
        if line.strip().startswith("```"):
            code = not code
        h = None if code else _HEADING.match(line)
        if h and len(h.group(1)) == 1:
            continue                       # the title: the screen has its own
        if h:
            found.append([h.group(2).replace("**", "").replace("`", ""), []])
        else:
            found[-1][1].append(line)
    out = [(name, _body(lines)) for name, lines in found]
    return [(name, body) for name, body in out if body]


def load(files=FILES):
    """The guide's sections, or [] when no copy is there."""
    from .repeaters import _native
    for path in files:
        try:
            with io.open(path, encoding="utf-8") as f:
                return [(_native(n), _native(b)) for n, b in parse(f.read())]
        except (IOError, OSError):
            continue
    return []


def first(sections):
    """Which section to open on."""
    return next((i for i, s in enumerate(sections) if s[0] == FIRST), 0)
