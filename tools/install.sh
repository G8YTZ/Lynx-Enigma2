#!/bin/sh
# Lynx-Enigma2: install or update Lynx, run on the box itself.
#
#   opkg update && opkg upgrade
#   wget -qO- https://raw.githubusercontent.com/G8YTZ/Lynx-Enigma2/main/tools/install.sh | sh
#
# (the first line brings the box's own software up to date first)
#
# Installs the stream players (ServiceApp, gstplayer, exteplayer3) from the
# box's feed, downloads the latest Lynx from GitHub, puts the plugin and the
# repeater list in place, and restarts the GUI. Settings are kept: they live in the
# box's own settings file. Run it again at any time to update.
#
# Copyright (C) 2026 Justin Cockett, G8YTZ. GPL-2.0-or-later; see LICENSE.
set -e

# A box with no battery-backed clock starts at its image's build date (2021 on
# the Zgemma H11S). HTTPS then fails (certificates "not yet valid"), and so did
# the stream players' install on a new box (13 Nov 2026). Set it first.
if [ "$(date +%Y)" -lt 2025 ]; then
    for n in /usr/sbin/ntpdate /usr/bin/ntpdate /sbin/ntpdate; do
        if [ -x "$n" ]; then
            echo "Lynx: the box's clock says $(date +%Y); setting it"
            "$n" -b pool.ntp.org >/dev/null 2>&1 || true
            break
        fi
    done
fi

# The commit main is at, so the download matches it and Lynx can tell
# later whether there is a newer one (its start-up update check).
SHA=""
if [ -z "$LYNX_TARBALL" ]; then
    SHA=$(wget -qO- https://api.github.com/repos/G8YTZ/Lynx-Enigma2/commits/main 2>/dev/null \
          | grep -m1 '"sha"' | sed 's/.*"sha": *"\([0-9a-f]\{40\}\)".*/\1/')
    case "$SHA" in
        [0-9a-f][0-9a-f][0-9a-f][0-9a-f]*) ;;
        *) SHA="" ;;
    esac
fi
if [ -n "$SHA" ]; then
    URL=https://github.com/G8YTZ/Lynx-Enigma2/archive/$SHA.tar.gz
else
    URL=${LYNX_TARBALL:-https://github.com/G8YTZ/Lynx-Enigma2/archive/refs/heads/main.tar.gz}
fi
DEST=${LYNX_DEST:-/usr/lib/enigma2/python/Plugins/Extensions/LynxRepeaters}
WORK=/tmp/lynx-install.$$

# The stream players Lynx uses for BATC streams, from the box's own feed.
# Already there: opkg leaves them alone. Not available: Lynx still works,
# with the box's own player for streams.
if [ -z "$LYNX_NO_PLAYERS" ] && command -v opkg >/dev/null 2>&1; then
    echo "Lynx: making sure the stream players are installed"
    OPKG_LOG=/tmp/lynx-opkg.log
    opkg update >"$OPKG_LOG" 2>&1 || true
    # One package at a time, so one the feed cannot supply does not stop the
    # rest (Ian's SF8008 on OpenATV 8.0.1, 26 Dec 2026: the feed listed
    # gstplayer2 but would not serve it, and nothing else went on).
    # The DVB media sink hands gstplayer's picture and sound to the box's
    # decoder: without it a stream plays with no picture (a new box, 13 Nov 2026).
    # SRT for repeaters' Lynx-Edge streams (6 Dec 2026): the GStreamer plugin
    # brings libsrt, which Lynx also uses to see whether a stream is live.
    for p in exteplayer3 gstplayer gstreamer1.0-plugin-dvbmediasink \
             gstreamer1.0-plugins-bad-srt enigma2-plugin-systemplugins-serviceapp; do
        opkg install "$p" >>"$OPKG_LOG" 2>&1 || true
    done
    # ServiceApp needs both players by its package, but works with either.
    # If one is missing from the feed, put ServiceApp on without it.
    if ! opkg list-installed 2>/dev/null | grep -q "^enigma2-plugin-systemplugins-serviceapp "; then
        if opkg list-installed 2>/dev/null | grep -qE "^(exteplayer3|gstplayer2?) "; then
            echo "Lynx: installing ServiceApp without the player the feed lacks"
            opkg install --nodeps enigma2-plugin-systemplugins-serviceapp >>"$OPKG_LOG" 2>&1 || true
        fi
    fi
    # mkfs.vfat, for Settings, Format USB stick (23 Dec 2026).
    opkg install dosfstools >/dev/null 2>&1 || true
fi
PLAYERS_OK=1
if [ -z "$LYNX_NO_PLAYERS" ] && command -v opkg >/dev/null 2>&1; then
    MISSING=""
    for p in enigma2-plugin-systemplugins-serviceapp exteplayer3 gstreamer1.0-plugins-bad-srt; do
        opkg list-installed 2>/dev/null | grep -q "^$p " || MISSING="$MISSING $p"
    done
    # gstplayer comes as gstplayer or gstplayer2, depending on the image.
    opkg list-installed 2>/dev/null | grep -qE "^gstplayer2? " || MISSING="$MISSING gstplayer"
    [ -n "$MISSING" ] && PLAYERS_OK=""
    if command -v gst-inspect-1.0 >/dev/null 2>&1; then
        gst-inspect-1.0 dvbvideosink >/dev/null 2>&1 || PLAYERS_OK=""
    fi
fi

echo "Lynx: downloading"
rm -rf "$WORK"
mkdir -p "$WORK"
trap 'rm -rf "$WORK"' EXIT
case "$URL" in
    http*) wget -q -O "$WORK/lynx.tar.gz" "$URL" ;;
    *) cp "$URL" "$WORK/lynx.tar.gz" ;;            # a local file, for testing
esac
tar -xzf "$WORK/lynx.tar.gz" -C "$WORK"
SRC=$(ls -d "$WORK"/*/plugin/LynxRepeaters 2>/dev/null | head -1)
if [ -z "$SRC" ] || [ ! -f "$SRC/plugin.py" ]; then
    echo "Lynx: the download did not contain the plugin; nothing changed." >&2
    exit 1
fi
TOP=${SRC%/plugin/LynxRepeaters}

echo "Lynx: installing to $DEST"
mkdir -p "$DEST"
rm -rf "$DEST/__pycache__"
rm -f "$DEST"/*.pyc "$DEST"/*.pyo
cp "$SRC"/*.py "$DEST/"
rm -rf "$DEST/eye"
cp -R "$SRC/eye" "$DEST/"
rm -rf "$DEST/ppm"
cp -R "$SRC/ppm" "$DEST/"
rm -rf "$DEST/bubble"
cp -R "$SRC/bubble" "$DEST/"
rm -rf "$DEST/qr"
cp -R "$SRC/qr" "$DEST/"
rm -rf "$DEST/fonts"
cp -R "$SRC/fonts" "$DEST/"
cp "$TOP/data/repeaters.json" "$DEST/"
cp "$TOP/README.md" "$DEST/"                      # the user guide: Portal on the remote
if [ -n "$SHA" ]; then
    echo "$SHA" > "$DEST/version.txt"
else
    rm -f "$DEST/version.txt"
fi

if [ -z "$PLAYERS_OK" ]; then
    echo ""
    echo "************************************************************"
    echo "  Lynx is installed, but some of the stream players did not."
    echo "  Missing:${MISSING:- the DVB media sink}"
    echo "  BATC and SRT streams may not play. To fix, run:"
    echo ""
    echo "    opkg update"
    echo "    opkg install enigma2-plugin-systemplugins-serviceapp \\"
    echo "        gstplayer exteplayer3 gstreamer1.0-plugin-dvbmediasink \\"
    echo "        gstreamer1.0-plugins-bad-srt"
    echo ""
    echo "  then run this installer again. If opkg says a package \"is not"
    echo "  available\", the image's own feed lacks it: try again in a day or two."
    echo "************************************************************"
    if [ -s /tmp/lynx-opkg.log ]; then
        # What opkg said, so the cause shows (Ian's SF8008, 26 Dec 2026:
        # the warning alone did not say why).
        echo ""
        echo "  opkg said (all of it in /tmp/lynx-opkg.log):"
        grep -iE "error|unknown|not found|cannot|failed|collect" /tmp/lynx-opkg.log | tail -12 | sed 's/^/    /'
    fi
    echo ""
fi

if [ -n "$LYNX_NO_RESTART" ]; then
    echo "Lynx: installed (GUI not restarted)"
    exit 0
fi
echo "Lynx: installed; restarting the GUI"
/sbin/init 4
sleep 2
killall -9 enigma2 2>/dev/null || true
sleep 1
/sbin/init 3
