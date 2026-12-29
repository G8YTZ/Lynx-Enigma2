"""Run with: python3 -m pytest tests (or python3 tests/test_plugin.py)."""
import json
import os
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path[:0] = [HERE, os.path.join(HERE, "..", "plugin")]

import fake_enigma as fe                        # noqa: E402  (installs "enigma")
from LynxRepeaters import repeaters, tuning     # noqa: E402

DATA = repeaters.load()


def test_locator():
    assert repeaters.valid_locator("jo01aj") and repeaters.valid_locator("IO92")
    assert not repeaters.valid_locator("JO1") and not repeaters.valid_locator("ZZ01AA")
    assert not repeaters.valid_locator("JO01AZ")


def test_rows_from_petts_wood():
    home = repeaters.locator_to_latlon("JO01AJ")
    rows = repeaters.rows(DATA, home)
    calls = [r["call"] for r in rows]
    assert calls[0] == "GB3EN"                 # North London is nearest on air
    assert "GB3JV" not in calls                # off air hidden by default
    assert "GB3FT" not in calls                # 500 kS/s, below the tuner
    assert all(r["km"] is not None for r in rows)
    assert rows == sorted(rows, key=lambda r: r["km"])
    oo = next(r for r in rows if r["call"] == "GB3OO")
    assert oo["box_khz"] == 11054000 and 70 < oo["km"] < 100 and oo["note"] == ""
    assert next(r for r in rows if r["call"] == "GB3ET")["approx"]
    tg = next(r for r in rows if r["call"] == "GB3TG")
    assert tg["note"] == "Needs an LNB with a 9 GHz oscillator"
    assert "GB3JV" in [r["call"] for r in repeaters.rows(DATA, home, show_off=True)]


def test_rows_without_locator():
    rows = repeaters.rows(DATA)
    assert [r["call"] for r in rows] == sorted(r["call"] for r in rows)


def test_pick_service():
    assert tuning.pick_service(["1:0:2:2:1:1:1:0:0:0:", "1:0:19:3:1:1:1:0:0:0:"]).startswith("1:0:19")
    assert tuning.pick_service(["1:0:2:2:1:1:1:0:0:0:"]).startswith("1:0:2")
    assert tuning.pick_service([]) is None


def test_symbol_rates():
    oo = {"output": {"sr_ks": 2000}}
    assert tuning.symbol_rates(oo) == [2000]
    assert tuning.symbol_rates(oo, hunt=True)[0] == 2000 and len(tuning.symbol_rates(oo, hunt=True)) == 6
    assert tuning.symbol_rates({"output": {"sr_ks": None}}) == list(repeaters.COMMON_SR_KS)


class Nav:
    def __init__(self):
        self.playing, self.stopped = None, 0

    def stopService(self):
        self.stopped += 1

    def playService(self, ref):
        self.playing = ref


class Session:
    def __init__(self):
        self.nav = Nav()


def _tune(call, hunt=False, supply="13"):
    s, log, result = Session(), [], []
    t = tuning.RepeaterTuner(s, log.append, lambda *a: result.append(a))
    e = next(r for r in repeaters.rows(DATA, show_off=True) if r["call"] == call)
    fe.SCANS.clear()
    t.tune(e, supply, hunt)
    fe.run()
    return s, log, result, t


def test_two_programmes_play_the_first_and_list_both():
    # Lynx-Tx's programme 2 (Service ID 2, HEVC 0x1F) found before programme 1.
    old = list(fe.WORLD["refs"])
    fe.WORLD.update(sr=2000, start=0, refs=["1:0:1F:2:1:FF01:C02B2E:0:0:0:",
                                            "1:0:1:1:1:FF01:C02B2E:0:0:0:",
                                            "1:0:2:3:1:FF01:C02B2E:0:0:0:"])
    try:
        s, log, result, t = _tune("GB3OO")
        assert s.nav.playing == "1:0:1:1:1:FF01:C02B2E:0:0:0:"
        assert t.programmes == ["1:0:1:1:1:FF01:C02B2E:0:0:0:", "1:0:1F:2:1:FF01:C02B2E:0:0:0:"]
        assert tuning.same_service("1:0:1F:2:1:FF01:C02B2E:0:0:0:", "1:0:1F:2:1:FF01:C02B2E:0:0:0:x:")
    finally:
        fe.WORLD["refs"] = old


def test_tune_gb3oo():
    fe.WORLD.update(sr=2000, start=0)
    s, log, result, t = _tune("GB3OO", supply="18")
    assert result == [("1:0:1:1:1:FF01:C02B2E:0:0:0:", 2000, None)]   # TV, not radio
    assert s.nav.playing == "1:0:1:1:1:FF01:C02B2E:0:0:0:" and s.nav.stopped == 1
    p = fe.SCANS[0][2]
    assert p.frequency == 11054000 and p.orbital_position == 192 and p.polarisation == 0
    assert p.system == 1 and not t.busy


def test_hunt_unknown_rate():
    fe.WORLD.update(sr=4000, start=0)
    s, log, result, t = _tune("GB3DO")                 # no symbol rate listed
    assert result[0][1] == 4000
    # Each rate as DVB-S2 then DVB-S; the fake locks at 4000 whatever the system.
    assert [p.symbol_rate for _, _, p in fe.SCANS] == [2000000, 2000000, 1500000, 1500000,
                                                        1000000, 1000000, 4000000]
    assert len(log) == 7


def test_listed_dvbs_but_sending_s2():
    """GB3SQ listed as DVB-S; Justin's DVB-S2 test on the same frequency and
    rate locks only when asked for DVB-S2 (9 Nov 2026)."""
    fe.WORLD.update(sr=4000, start=0, system=1)
    try:
        s, log, result, t = _tune("GB3SQ")
        assert result and result[0][0] and result[0][1] == 4000
        assert [p.system for _, _, p in fe.SCANS] == [0, 1]
    finally:
        fe.WORLD.pop("system", None)


def test_no_signal():
    fe.WORLD.update(sr=9999, start=0)
    s, log, result, t = _tune("GB3OO")
    assert result == [(None, None, "No signal at 2000 kS/s")] and s.nav.playing is None


def test_tuner_busy():
    fe.WORLD.update(sr=2000, start=-1)
    s, log, result, t = _tune("GB3OO")
    assert result[0][0] is None and "busy" in result[0][2]
    fe.WORLD["start"] = 0


def test_dvb_s_and_9cm():
    fe.WORLD.update(sr=2000, start=0)
    _tune("GB3ET")
    assert fe.SCANS[0][2].system == 0                   # DVB-S
    fe.WORLD.update(sr=2000)
    s, log, result, t = _tune("GB3JV")                   # 3404 MHz via a 5150 LNB
    assert fe.SCANS[0][2].frequency == (5150 - 3404 + 9750) * 1000



class FakeFE:
    def getAll(self, original):
        assert original is False
        return {"symbol_rate": 1000000, "system": 1, "modulation": 1, "fec_inner": 3}


class FakeInfo:
    def getInfo(self, what):
        return {"w": 1920, "h": 1080}[what]


class FakeService:
    def frontendInfo(self):
        return FakeFE()

    def info(self):
        return FakeInfo()


def test_live_tech_line():
    import types
    fe.mod.iServiceInformation = types.SimpleNamespace(sVideoWidth="w", sVideoHeight="h")
    s = Session()
    s.nav.getCurrentService = lambda: FakeService()
    p = tuning.live(s)                         # no Tools.Transponder here: fallbacks
    assert p == {"sr_ks": 1000, "system": "DVB-S2", "modulation": "QPSK", "fec": "3/4", "size": (1920, 1080)}
    assert tuning.tech_text(1312, p) == "1312 MHz   1000 kS/s   DVB-S2 QPSK   FEC 3/4   1920x1080"
    assert tuning.tech_text(1312, {}, 2000) == "1312 MHz   2000 kS/s"


class EchoFE:
    """The H11S's driver: hands back what was asked for, FEC still auto."""
    def getAll(self, original):
        return {"symbol_rate": 1000000, "system": 1, "modulation": 1, "fec_inner": 0}


def test_echoing_driver_shows_no_mode():
    import types
    fe.mod.iServiceInformation = types.SimpleNamespace(sVideoWidth="w", sVideoHeight="h")
    svc = FakeService()
    svc.frontendInfo = lambda: EchoFE()
    s = Session()
    s.nav.getCurrentService = lambda: svc
    p = tuning.live(s)
    assert p == {"sr_ks": 1000, "size": (1920, 1080)}
    assert tuning.tech_text(1312, p) == "1312 MHz   1000 kS/s   1920x1080"



def test_title_text():
    e = {"call": "GB3EN", "town": "North London", "km": 25.4, "approx": False}
    assert tuning.title_text(e, {}) == ("GB3EN", "North London   25 km")
    assert tuning.title_text(e, {"name": "gb3en"}) == ("GB3EN", "North London   25 km")
    assert tuning.title_text(e, {"name": "GB3EN Test Card"}) == ("GB3EN Test Card", "North London   25 km")
    assert tuning.clean_name("\x86GB3EN\x87 ") == "GB3EN"
    assert tuning.title_text(e, {"name": "G8YTZ Lynx-Tx"}) == ("G8YTZ Lynx-Tx", "GB3EN   North London   25 km")


API_SAMPLE = {
    "repeaters": [
        {"active": 1, "stream_listed": "1", "stream_title": "GB3OO Folkestone", "stream_output_url": "gb3oo",
         "stream_type_repeater": "1"},
        {"active": 1, "stream_listed": "1", "stream_title": "GB3HV Alton", "stream_output_url": "gb3hv-hd",
         "stream_type_repeater": "1"},
        {"active": 0, "stream_listed": "1", "stream_title": "GB3TV", "stream_output_url": "gb3tv"},
        {"active": 1, "stream_listed": "0", "stream_title": "Hidden", "stream_output_url": "hidden"},
    ],
    "members": [
        {"active": 1, "stream_listed": "1", "stream_title": "G8YTZ shack", "stream_output_url": "g8ytz"},
        {"active": 1, "stream_listed": "1", "stream_title": "Nasty", "stream_output_url": "x\" :evil"},
    ],
    "count": 6,
}


def test_streams_parse_and_match():
    from LynxRepeaters import streams
    got = streams.parse(API_SAMPLE)
    assert [g["key"] for g in got] == ["gb3hv-hd", "gb3oo", "g8ytz", "gb3tv"]   # repeaters first; bad names dropped
    assert [g["key"] for g in streams.live_only(got)] == ["gb3hv-hd", "gb3oo", "g8ytz"]
    assert "gb3tv" not in streams.bouquet_text(got)                     # offline: not in BATC Live
    assert got[1]["url"] == "rtmp://rtmp.batc.org.uk/live/gb3oo"
    assert streams.for_call(got, "GB3OO")["key"] == "gb3oo"
    assert streams.for_call(got, "GB3HV")["key"] == "gb3hv-hd"
    assert streams.for_call(got, "GB3H") is None and streams.for_call(got, "GB3TV") is None
    assert streams.service_ref(got[1]) == "4097:0:1:0:0:0:0:0:0:0:rtmp%3a//rtmp.batc.org.uk/live/gb3oo:GB3OO Folkestone"


def test_streams_bouquet_files():
    import tempfile
    from LynxRepeaters import streams
    d = tempfile.mkdtemp()
    with open(os.path.join(d, "bouquets.tv"), "w") as f:
        f.write('#NAME User - bouquets (TV)\n#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "userbouquet.favourites.tv" ORDER BY bouquet\n')
    got = streams.parse(API_SAMPLE)
    assert streams.write_bouquet(got, d) is True
    assert streams.write_bouquet(got, d) is False                        # nothing changed second time
    tv = open(os.path.join(d, "bouquets.tv")).read()
    assert tv.count(streams.BOUQUET) == 1 and "favourites" in tv
    b = open(os.path.join(d, streams.BOUQUET)).read().splitlines()
    assert b[0] == "#NAME BATC Live" and b[1].startswith("#SERVICE 4097:") and len(b) == 7
    path = os.path.join(d, "cache.json")
    streams.save(got, path, now=1234)
    assert streams.load(path) == (got, 1234)
    assert streams.load(os.path.join(d, "missing.json")) == ([], 0)


def test_sync_updates_and_keeps_list_on_error(monkeypatch=None):
    import tempfile
    from LynxRepeaters import streams, sync
    d = tempfile.mkdtemp()
    streams.CACHE, streams.BOUQUET_DIR = os.path.join(d, "c.json"), d
    fe.mod.eDVBDB = type("DB", (), {"getInstance": staticmethod(lambda: type("I", (), {"reloadBouquets": lambda self: None})())})
    sync.StreamSync.instance = None
    s = sync.get()
    assert s.stale() and s.streams == []
    calls = []
    s.listeners.append(lambda: calls.append(1))
    streams.fetch = lambda timeout=15: streams.parse(API_SAMPLE)
    s.refresh()
    s._worker.join()
    fe.run()
    assert len(s.streams) == 4 and len(streams.live_only(s.streams)) == 3 and not s.stale() and calls == [1]
    def boom(timeout=15):
        raise IOError("no network")
    streams.fetch = boom
    s.refresh()
    s._worker.join()
    fe.run()
    assert len(s.streams) == 4 and calls == [1, 1] and s.last_error == "no network"   # last list kept; told it failed
    s.fetched = time.time() + 5 * 365 * 86400                             # clock gone back to 2021
    assert s.stale()


def test_stream_player_choice():
    import tempfile
    from LynxRepeaters import streams
    d = tempfile.mkdtemp()
    streams.SERVICEAPP, streams.EXTEPLAYER3 = os.path.join(d, "ServiceApp"), os.path.join(d, "exteplayer3")
    streams.GSTPLAYER = os.path.join(d, "gstplayer")
    assert streams.player_chain("auto") == [4097]              # nothing installed
    os.mkdir(streams.SERVICEAPP)
    open(streams.EXTEPLAYER3, "w").close()
    open(streams.GSTPLAYER, "w").close()
    assert streams.player_chain("auto") == [5001, 5002]        # gstplayer then exteplayer3: Justin, 20 Oct
    assert streams.player_type("auto") == 5001
    os.remove(streams.GSTPLAYER)
    assert streams.player_chain("auto") == [5002]
    open(streams.GSTPLAYER, "w").close()
    assert streams.player_chain("exteplayer3") == [5002]
    assert streams.player_type("builtin") == 4097 and streams.player_type("gstplayer") == 5001
    s = {"name": "GB3HV", "url": "rtmp://rtmp.batc.org.uk/live/gb3hv"}
    assert streams.service_ref(s, 5002).startswith("5002:0:1:0:0:0:0:0:0:0:rtmp%3a//")
    assert "#SERVICE 5002:" in streams.bouquet_text([s], 5002)


def test_fix_clock_only_when_wrong():
    from LynxRepeaters import sync
    calls = []
    sync.subprocess = type("SP", (), {"call": staticmethod(lambda args: calls.append(args) or 0)})
    sync.NTPDATE = (sys.executable,)                      # any file that exists
    assert sync.fix_clock() is False and calls == []      # this PC's clock is fine
    old = sync.SANE_YEAR
    sync.SANE_YEAR = 9999
    assert sync.fix_clock() is True and calls[0][1:] == ["-b", "pool.ntp.org"]
    sync.SANE_YEAR = old


def test_stream_only_repeaters():
    from LynxRepeaters import streams
    got = streams.parse({"r": [
        {"active": 1, "stream_listed": "1", "stream_title": "DB0OZ Bremen", "stream_output_url": "db0oz", "stream_type_repeater": "1"},
        {"active": 1, "stream_listed": "1", "stream_title": "GB3OO Folkestone", "stream_output_url": "gb3oo", "stream_type_repeater": "1"},
        {"active": 1, "stream_listed": "1", "stream_title": "Oscar 100 net", "stream_output_url": "oscar100net", "stream_type_repeater": "1"},
        {"active": 1, "stream_listed": "1", "stream_title": "G8YTZ shack", "stream_output_url": "g8ytz"}]})
    only = streams.stream_only(got, ["GB3OO", "GB3EN"])
    assert [(x["call"], x["town"]) for x in only] == [("DB0OZ", "Bremen"), ("Oscar 100 net", "")]
    assert only[0]["stream"]["key"] == "db0oz"
    got.append({"name": "G4FRE Orpington", "key": "g4fre", "url": "x", "repeater": False, "live": False})
    every = streams.stream_only(got, ["GB3OO", "GB3EN", "g8ytz"], everything=True)
    assert [x["call"] for x in every] == ["DB0OZ", "Oscar 100 net", "G4FRE"]     # live first, then offline
    assert [x["call"] for x in streams.stream_only([dict(got[0], live=False)], [])] == []


def test_match_playing():
    rows = repeaters.rows(DATA, show_off=True)
    for e in rows:
        e["stream"] = {"key": "gb3hv", "name": "GB3HV"} if e["call"] == "GB3HV" else None
    ref = "1:0:1:1:1:FF01:C02B2E:0:0:0:"                                      # 1304 MHz: GB3KM, GB3OO, GB3SQ
    oo = tuning.match_playing(rows, ref, "GB3OO Folkestone")
    assert oo["call"] == "GB3OO" and oo["locked_sr_ks"] == 2000
    vert = "1:0:1:1:1:FF01:C0AB2E:0:0:0:"          # the same at 13 V (vertical): Enigma2 sets bit 15
    assert tuning.match_playing(rows, vert, "GB3OO Folkestone")["call"] == "GB3OO"   # seen on the box, 1 Nov 2026
    assert tuning.match_playing(rows, ref, "Test card")["call"] == rows[[e["box_khz"] for e in rows].index(11054000)]["call"]
    hv = tuning.match_playing(rows, "5001:0:1:0:0:0:0:0:0:0:rtmp%3a//rtmp.batc.org.uk/live/gb3hv:GB3HV Alton")
    assert hv["call"] == "GB3HV" and hv["via_stream"]
    assert tuning.match_playing(rows, "1:0:19:283D:3FB:1:C00000:0:0:0:") is None   # BBC One HD
    assert tuning.match_playing(rows, "") is None


def test_no_tuner_set_up():
    import types
    nm = types.SimpleNamespace(nim_slots=[types.SimpleNamespace(slot=0, isCompatible=lambda t: True)],
                               getSatListForNim=lambda slot: [])          # tuner A "not configured"
    comps = types.ModuleType("Components")
    nimmod = types.ModuleType("Components.NimManager")
    nimmod.nimmanager = nm
    sys.modules["Components"], sys.modules["Components.NimManager"] = comps, nimmod
    try:
        assert tuning.find_tuner() is None
        s, log, result, t = _tune("GB3OO")
        assert result == [(None, None, tuning.NO_TUNER)] and s.nav.stopped == 0 and fe.SCANS == []
        nm.getSatListForNim = lambda slot: [(192, "Astra", 0)]
        assert tuning.find_tuner() == 0
    finally:
        del sys.modules["Components"], sys.modules["Components.NimManager"]


def test_any_satellite_with_a_universal_lnb():
    """Astra 28.2E (the UK's) does as well as 19.2E; an LNB that is not
    universal is refused with a reason (Ian's Octagon, 11 Dec 2026)."""
    import types

    def val(v):
        return types.SimpleNamespace(value=v)

    lnb = types.SimpleNamespace(lof=val("universal_lnb"), lofl=val(9750))
    dvbs = types.SimpleNamespace(configMode=val("simple"),
                                 advanced=types.SimpleNamespace(sat={282: types.SimpleNamespace(lnb=val("1"))},
                                                                lnb={1: lnb}))
    cfgmod = types.ModuleType("Components.config")
    cfgmod.config = types.SimpleNamespace(Nims=[types.SimpleNamespace(dvbs=dvbs)])
    nm = types.SimpleNamespace(nim_slots=[types.SimpleNamespace(slot=0, isCompatible=lambda t: True)],
                               getSatListForNim=lambda slot: [(282, "Astra 2", 0)])
    nimmod = types.ModuleType("Components.NimManager")
    nimmod.nimmanager = nm
    sys.modules["Components"] = types.ModuleType("Components")
    sys.modules["Components.NimManager"], sys.modules["Components.config"] = nimmod, cfgmod
    try:
        assert tuning.find_tuner() == 0 and repeaters.BOX_ORBPOS == 282      # Simple, 28.2E
        p = tuning.transponder({"output": {}, "box_khz": 11054000}, 2000)
        assert p.orbital_position == 282
        dvbs.configMode = val("advanced")                                     # Advanced, universal
        assert tuning.find_tuner() == 0
        lnb.lof = val("c_band")                                               # not universal
        assert tuning.find_tuner() is None and tuning.find_tuner_why() == tuning.NOT_UNIVERSAL
        lnb.lof, lnb.lofl = val("user_defined"), val(9750)                    # user defined at 9750
        assert tuning.find_tuner() == 0
        nm.getSatListForNim = lambda slot: [(282, "Astra 2", 0), (192, "Astra 1", 0)]
        dvbs.configMode = val("simple")
        assert tuning.find_tuner() == 0 and repeaters.BOX_ORBPOS == 192      # 19.2E still preferred
        nm.getSatListForNim = lambda slot: []
        assert tuning.find_tuner() is None and tuning.find_tuner_why() == tuning.NO_TUNER
    finally:
        repeaters.BOX_ORBPOS = 192
        for m in ("Components", "Components.NimManager", "Components.config"):
            sys.modules.pop(m, None)


def test_waits_for_stream_to_let_go():
    fe.WORLD.update(sr=2000, start=0)
    killed = []
    real_call = tuning.subprocess.call
    tuning.subprocess.call = lambda args, **kw: killed.append(args) or 1   # nothing left running
    s, log, result = Session(), [], []

    class Ref(str):
        def toString(self):
            return str(self)
    s.nav.getCurrentlyPlayingServiceReference = lambda: Ref("5001:0:1:0:0:0:0:0:0:0:rtmp%3a//rtmp.batc.org.uk/live/gb3en:GB3EN")
    t = tuning.RepeaterTuner(s, log.append, lambda *a: result.append(a))
    e = next(r for r in repeaters.rows(DATA) if r["call"] == "GB3OO")
    fe.SCANS.clear()
    t.tune(e)
    assert fe.SCANS == [] and "letting the stream go" in log[0]          # nothing tuned yet
    fe.run()
    assert len(fe.SCANS) == 1 and result[0][0]                             # then it tunes and plays
    assert ["killall", "gstplayer2"] in killed
    tuning.subprocess.call = real_call


def test_rs6060_decode_and_find():
    import tempfile
    from LynxRepeaters import rs6060
    # 0x19 = 0x39 and 0x76 = 0x30 in the dump taken with Lynx-Tx on 8PSK 3/4, pilots, 0.35.
    assert rs6060.decode_pls(0x39, 0x30) == {"system": "DVB-S2", "modulation": "8PSK", "fec": "3/4",
                                             "pilots": True, "short_frames": False, "rolloff": "0.35"}
    apsk = rs6060.decode_pls(0x4D, 0x32)                                        # live, 01:05
    assert (apsk["modulation"], apsk["fec"], apsk["pilots"], apsk["rolloff"]) == ("16APSK", "3/4", True, "0.20")
    qpsk = rs6060.decode_pls((7 << 2) | 1, 0x32)
    assert (qpsk["modulation"], qpsk["fec"], qpsk["rolloff"]) == ("QPSK", "3/4", "0.20")
    assert rs6060.decode_pls(0x00) == {} and rs6060.decode_pls(0x85) == {}      # dummy frame, DVB-S2X
    assert rs6060.decode_s(2 << 5) == {"system": "DVB-S", "modulation": "QPSK", "fec": "3/4"}
    assert rs6060.decode_s(7 << 5) == {}
    d = tempfile.mkdtemp()
    for e, name in (("i2c-2", "hi-i2c"), ("2-006b", "rs6060")):
        os.mkdir(os.path.join(d, e))
        open(os.path.join(d, e, "name"), "w").write(name + "\n")
    assert rs6060.find(d) == (2, 0x6B)
    assert rs6060.find(os.path.join(d, "nothing")) is None


def test_bar_uses_demodulator_when_driver_echoes():
    import types
    from LynxRepeaters import rs6060
    fe.mod.iServiceInformation = types.SimpleNamespace(sVideoWidth="w", sVideoHeight="h")
    svc = FakeService()
    svc.frontendInfo = lambda: EchoFE()
    s = Session()
    s.nav.getCurrentService = lambda: svc
    real = rs6060.modcod
    rs6060.modcod = lambda: rs6060.decode_pls(0x39, 0x30)
    try:
        p = tuning.live(s)
        assert tuning.tech_text(1304, p) == "1304 MHz   1000 kS/s   DVB-S2 8PSK   FEC 3/4   pilots   roll-off 0.35   1920x1080"
    finally:
        rs6060.modcod = real


def test_level_from_strength():
    from LynxRepeaters import rs6060
    got = [round(rs6060.level_dbm(p * 656)) for p in (20, 32, 56, 72, 85)]
    assert got == [-77, -73, -65, -58, -49]          # Justin's -40 to 0 dB steps, 21 Oct 2026
    assert rs6060.level_dbm(0) is None


def test_magic_eye():
    from LynxRepeaters import eye
    assert round(eye.margin_db(9.54, "8PSK", "2/3"), 2) == 2.92
    assert eye.margin_db(9.54, None, None) is None
    assert round(eye.margin_db(9.0, "QPSK", "3/4", "DVB-S"), 1) == 2.1
    assert eye.closure(False, 19.0, 11.0) == 0.0                 # no lock: wide open, dark
    assert eye.closure(True, 19.0, 12.0) == 1.0                  # plenty in hand: closed
    assert eye.closure(True, 10.0, None) == 0.5                  # MODCOD unknown: SNR alone
    # Justin's sweep, 21 Oct 2026 (8PSK 2/3): it must open steadily as he
    # turns down, not sit closed until -30 dB as margin alone did.
    sweep = [eye.closure(True, snr, eye.margin_db(snr, "8PSK", "2/3"), dbm)
             for snr, dbm in ((19.03, -49), (19.03, -58), (19.03, -65), (17.55, -73), (9.03, -77))]
    assert sweep == sorted(sweep, reverse=True) and sweep[0] > 0.9 and 0.5 < sweep[3] < 0.7 and sweep[4] < 0.4
    assert eye.frame(0.0, True) == 0 and eye.frame(1.0, True) == eye.FRAMES - 1 and eye.frame(0.7, False) == "off"
    here = os.path.join(HERE, "..", "plugin", "LynxRepeaters", "eye")
    for folder in (here, os.path.join(here, "hd")):
        names = ["eye_%02d.png" % n for n in range(eye.FRAMES)] + ["eye_off.png"]
        assert all(os.path.exists(os.path.join(folder, n)) for n in names)

def test_manual_entry():
    e = repeaters.manual_entry(1249, 1500)
    assert e["call"] == "1249 MHz" and e["town"] == "Tuned by hand" and not e["preset"]
    assert e["box_khz"] == 10999000 and e["band"] == "23cm" and e["output"]["sr_ks"] == 1500
    assert tuning.symbol_rates(e) == [1500]
    p = repeaters.manual_entry(1312, None, " Lynx-Tx ")
    assert p["call"] == "Lynx-Tx" and p["preset"] and tuning.symbol_rates(p)[0] == 2000
    assert repeaters.manual_entry(1500)["band"] == "direct"           # any IF straight in
    assert repeaters.manual_entry(10400)["box_khz"] == (1400 + 9750) * 1000
    assert repeaters.manual_entry(800) is None                        # below the tuner
    assert repeaters.manual_entry(10400, lnb_osc={"3cm": 9750}) is None


def test_presets(tmp=None):
    import tempfile
    path = os.path.join(tmp or tempfile.mkdtemp(), "lynx_presets.json")
    assert repeaters.load_presets(path) == []
    a = {"name": "Lynx-Tx", "freq_mhz": 1312.0, "sr_ks": 1000}
    b = {"name": "Test", "freq_mhz": 1249.0, "sr_ks": None}
    ps = repeaters.put_preset(repeaters.put_preset([], a), b)
    ps = repeaters.put_preset(ps, dict(a, sr_ks=2000))               # same name: replaced in place
    assert [p["name"] for p in ps] == ["Lynx-Tx", "Test"] and ps[0]["sr_ks"] == 2000
    ps = repeaters.put_preset(ps, dict(b, name="Renamed"), replacing="test")
    assert [p["name"] for p in ps] == ["Lynx-Tx", "Renamed"]
    repeaters.save_presets(ps, path)
    assert repeaters.load_presets(path) == ps
    assert repeaters.drop_preset(ps, "lynx-tx") == ps[1:]
    with open(path, "w") as f:
        f.write('{"presets": [{"name": "", "freq_mhz": 1249}, {"name": "x", "freq_mhz": "y"}, {"oops": 1}]}')
    assert repeaters.load_presets(path) == []
    with open(path, "w") as f:
        f.write("not json")
    assert repeaters.load_presets(path) == []


def test_locator_as_typed():
    assert repeaters.clean_locator(" jo 01aj ") == "JO01AJ"
    assert repeaters.valid_locator("jo01 aj") and repeaters.valid_locator("Jo01Aj")
    assert repeaters.locator_to_latlon("jo01aj") == repeaters.locator_to_latlon("JO01AJ")


def test_stream_presets():
    import tempfile
    from LynxRepeaters import streams
    path = os.path.join(tempfile.mkdtemp(), "p.json")
    ps = repeaters.put_preset([], {"name": "G4FRE", "stream": "g4fre"})
    ps = repeaters.put_preset(ps, {"name": "Lynx-Tx", "freq_mhz": 1312.0, "sr_ks": 1000})
    repeaters.save_presets(ps, path)
    assert repeaters.load_presets(path) == ps
    assert repeaters._preset({"name": "x", "stream": "rtmp://evil host/x"}) is None
    live = [{"name": "G4FRE Orpington", "key": "G4FRE", "url": streams.RTMP % "G4FRE", "repeater": False}]
    s = streams.member_stream(live, "g4fre", "G4FRE")
    assert s["live"] and s["name"] == "G4FRE Orpington"
    s = streams.member_stream([], "g4fre", "Dave")
    assert not s["live"] and s["url"] == "rtmp://rtmp.batc.org.uk/live/g4fre" and s["name"] == "Dave"
    assert streams.member_stream([], "no spaces allowed") is None


def test_stream_presets_by_address():
    """Any stream by its whole address, rtmp or srt (Justin, 11 Dec 2026)."""
    import tempfile
    from LynxRepeaters import streams, sync
    cs = repeaters.clean_stream
    hub = "srt://watch.lynx-datv.uk:8890?streamid=read:gb3oo"
    assert cs(hub) == ("url", hub)
    assert cs("SRT://watch.lynx-datv.uk:8890?streamid=read:gb3oo") == ("url", hub)
    assert cs("rtmp://example.org/live/abc") == ("url", "rtmp://example.org/live/abc")
    assert cs("srt://1.2.3.4:9000?streamid=#!::r=live/x,m=request&latency=1200000")[0] == "url"
    # BATC's own, by address or page or name: kept by name, so it can show LIVE.
    assert cs("rtmp://rtmp.batc.org.uk/live/g4fre") == ("key", "g4fre")
    assert cs("https://batc.org.uk/live/g4fre") == ("key", "g4fre")
    assert cs(" g4fre ") == ("key", "g4fre")
    for bad in ("http://example.org/x.m3u8", "srt://host:1?x=a b", "rtmp://host/x;reboot",
                "srt://host/\"x", "file:///etc/passwd", ""):
        assert cs(bad) is None, bad
    path = os.path.join(tempfile.mkdtemp(), "p.json")
    ps = repeaters.put_preset([], {"name": "GB3OO", "url": hub})
    repeaters.save_presets(ps, path)
    assert repeaters.load_presets(path) == ps
    assert repeaters._preset({"name": "x", "url": "srt://evil host/"}) is None
    s = streams.url_stream(hub, "GB3OO")
    assert s["srt"] and s["key"] is None and s["url"] == hub
    assert "%3a" in streams.service_ref(s, 5001) and ":read:" not in streams.service_ref(s, 5001)
    assert sync._parts(s["url"]) == {"host": "watch.lynx-datv.uk", "port": 8890, "name": "gb3oo"}
    r = streams.url_stream("rtmp://example.org/live/abc", "Abc")
    assert not r["srt"] and r["key"] is None
    # Opening over a stream with such a preset in the list: no crash, and
    # the preset itself is recognised by its address.
    from LynxRepeaters import tuning
    rows = [{"call": "GB3OO", "stream": s, "stream_only": True},
            {"call": "G4FRE", "stream": streams.member_stream([], "g4fre", "G4FRE"), "stream_only": True}]
    got = tuning.match_playing(rows, streams.service_ref(rows[1]["stream"], 5001))
    assert got["call"] == "G4FRE"
    got = tuning.match_playing(rows, streams.service_ref(s, 5001))
    assert got["call"] == "GB3OO" and got["via_srt"]
    assert tuning.match_playing(rows, streams.service_ref(streams.url_stream(hub + "x", "X"), 5001)) is None


def test_update_check():
    import tempfile
    from LynxRepeaters import update
    sha = "c2c666c" + "0" * 33
    got = update.parse({"sha": sha, "commit": {"committer": {"date": "2026-10-23T11:00:00Z"},
                                                "message": "Key 0: update now\n\nmore"}})
    assert got == (sha, "2026-10-23", "Key 0: update now")
    assert update.parse({"sha": "nonsense"}) is None
    d = tempfile.mkdtemp()
    v = os.path.join(d, "version.txt")
    assert update.installed(v) is None
    with open(v, "w") as f:
        f.write("a" * 40 + "\n")
    assert update.installed(v) == "a" * 40
    assert update.newer("a" * 40, got) and not update.newer(sha, got)
    assert not update.newer(None, got)                    # copied from a PC: left alone
    assert "LYNX_NO_RESTART=1" in update.install_command()


def test_lnb_power_off():
    from LynxRepeaters import lnbpower
    calls = []

    class RealSec(object):
        def addLNB(self): calls.append(("lnb",))
        def addSatellite(self, o): calls.append(("sat", o))
        def setVoltageMode(self, m): calls.append(("v", m))
        def clear(self): calls.append(("clear",))

    class RealClass(object):
        DELAY = 7
        @staticmethod
        def getInstance(): return RealSec()

    class NM(object):
        secClass = RealClass
        switchParam = type("SP", (), {"HV": 0, "_14V": 1, "_0V": 3})

    def update():                        # what SecConfigure.update does, cut down
        sec = NM.secClass.getInstance()
        sec.clear()
        for orb in (192, 130):
            sec.addLNB()
            sec.addSatellite(orb)
            sec.setVoltageMode(NM.switchParam.HV)
    NM.nimmanager = type("N", (), {"sec": type("S", (), {"update": staticmethod(update)})})
    lnbpower._state.update(off=False, installed=False)
    assert lnbpower.apply(False, NM) and calls == []      # never touched: nothing done
    assert lnbpower.apply(True, NM)
    assert [c for c in calls if c[0] == "v"] == [("v", 3), ("v", 0)]   # 19.2E off; 13E untouched
    assert NM.secClass.DELAY == 7                          # everything else passes through
    del calls[:]
    assert lnbpower.apply(False, NM)
    assert [c for c in calls if c[0] == "v"] == [("v", 0), ("v", 0)]
    NM2 = type("NM2", (), {"secClass": RealClass, "switchParam": type("SP", (), {"HV": 0})})
    lnbpower._state.update(off=False, installed=False)
    assert not lnbpower.apply(True, NM2)                   # an image without 0 V


def test_chat():
    from LynxRepeaters import chat
    opened = '0{"sid":"abc","upgrades":["websocket"],"pingInterval":25000,"pingTimeout":5000}'
    text = chat.encode_payload([opened, "40"])
    assert chat.decode_payload(text) == [opened, "40"]
    smile = u"42[\"message\",{\"time\":\"2026-11-01T18:35:12.000Z\",\"name\":\"KD6ILO_Mario\",\"message\":\"hi \U0001F600 there\"}]"
    assert chat.js_len(smile) == len(smile) + 1          # the emoji counts two, as in JavaScript
    both = chat.decode_payload(chat.encode_payload([smile, "3"]))
    assert both == [smile, "3"]
    evs = list(chat.events(both + ['42["history",{"history":[],"nicks":[]}]', "42[bad"]))
    assert [e[0] for e in evs] == ["message", "history"]
    name, said, hhmm = chat.message(evs[0][1])
    assert name == "KD6ILO_Mario" and said.startswith("hi ") and len(hhmm) == 5 and hhmm[2] == ":"
    assert chat.message({"name": "", "message": "x"}) is None and chat.message("x") is None
    from LynxRepeaters import streams
    listed = [{"key": "gb3oo", "name": "GB3OO Folkestone", "live": False}]
    assert streams.chat_for(listed, "GB3OO")["key"] == "gb3oo"           # off line: its chat is still there
    assert streams.chat_for(listed, "GB3HV") is None and streams.chat_for(listed, None) is None
    assert chat.show_for(1) == 10 and chat.show_for(2) == 10 and chat.show_for(4) == 12
    try:
        chat.Listener("../etc", lambda *a: None)
        raise AssertionError("a bad room name was accepted")
    except ValueError:
        pass


def test_chat_catch_up():
    """A dropped session loses nothing: the next one's history fills the gap,
    and nothing is shown twice or from before Lynx started (3 Nov 2026)."""
    import json
    from LynxRepeaters import chat
    def msg(t, text):
        return {"time": "2026-11-03T22:%s.000Z" % t, "name": "G4KLB", "message": text}
    def hist(*ms):
        return '42' + json.dumps(["history", {"history": list(ms), "nicks": []}])
    def said(m):
        return '42' + json.dumps(["message", m])
    heard = []
    L = chat.Listener("gb3oo", lambda n, t, h: heard.append(t))
    L.running = True
    sessions = [
        ['0{"sid":"a","pingInterval":25000}', hist(msg("00:00", "before Lynx")), said(msg("01:00", "one"))],
        ['0{"sid":"b","pingInterval":25000}', hist(msg("00:00", "before Lynx"), msg("01:00", "one"),
                                                   msg("02:00", "said while down")), said(msg("03:00", "three"))],
    ]
    for packets in sessions:
        first = list(packets)
        calls = {"n": 0}
        def get(timeout, first=first, calls=calls):
            calls["n"] += 1
            if calls["n"] == 1:
                return first
            raise IOError("dropped")
        L._get = get
        L._ping = lambda: None
        try:
            L._session()
        except IOError:
            pass
    assert heard == ["one", "said while down", "three"], heard
    assert chat.epoch("2026-11-03T22:01:00.250Z") - chat.epoch("2026-11-03T22:01:00Z") == 0.25


def test_net_skips_a_dead_address():
    """A dead IPv6 route costs 3 s once, then nothing (Colin G4KLB, 4 Nov 2026)."""
    import socket
    import threading
    import time
    from LynxRepeaters import net
    server = socket.socket()
    server.bind(("127.0.0.1", 0))
    server.listen(4)
    port = server.getsockname()[1]
    def serve():
        try:
            for _ in range(2):
                server.accept()[0].close()
        except (OSError, socket.error):
            pass
    t = threading.Thread(target=serve)
    t.daemon = True
    t.start()
    real = socket.getaddrinfo
    dead = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("10.255.255.1", port))
    live = (socket.AF_INET, socket.SOCK_STREAM, 6, "", ("127.0.0.1", port))
    socket.getaddrinfo = lambda *a, **k: [dead, live]
    old, net.CONNECT_S = net.CONNECT_S, 0.3
    try:
        net._LAST[:] = [None, None]
        t = time.time()
        net.connect("batc.test", port, 10).close()
        first = time.time() - t
        t = time.time()
        net.connect("batc.test", port, 10).close()
        again = time.time() - t
    finally:
        socket.getaddrinfo, net.CONNECT_S = real, old
        server.close()
    # The dead one costs at most the per-address limit (less where the
    # network refuses it at once, as some test machines do).
    assert first < 2, first
    assert again < 0.2, again                       # then went straight to the one that worked


def test_both_systems_tried():
    """At each rate the list's system first, then the other (9 Nov 2026)."""
    from LynxRepeaters import tuning
    sq = {"output": {"sr_ks": 4000, "mode": "DVB-S"}}
    assert tuning.attempts(sq) == [(4000, "DVB-S"), (4000, "DVB-S2")]
    s2 = {"output": {"sr_ks": 2000, "mode": "DVB-S2"}}
    assert tuning.attempts(s2) == [(2000, "DVB-S2"), (2000, "DVB-S")]
    assert tuning.attempts({"output": {"sr_ks": 1500}})[0] == (1500, "DVB-S2")
    hunt = tuning.attempts(sq, hunt=True)
    assert len(hunt) == 2 * len(tuning.symbol_rates(sq, hunt=True))
    sq["box_khz"] = 11054000
    assert tuning.transponder(sq, 4000, "13", "DVB-S2").system == getattr(tuning.S, "System_DVB_S2", 1)
    assert tuning.transponder(sq, 4000, "13").system == getattr(tuning.S, "System_DVB_S", 0)


def test_chat_hidden():
    import os
    import tempfile
    from LynxRepeaters import chat
    path = os.path.join(tempfile.mkdtemp(), "hidden.json")
    assert chat.load_hidden(path) == []                       # none yet
    chat.save_hidden(["M0ABC", "g4xyz", "m0abc"], path)
    names = chat.load_hidden(path)
    assert sorted(n.lower() for n in names) == ["g4xyz", "m0abc"]
    assert chat.is_hidden("G4XYZ", names) and chat.is_hidden(" m0abc ", names)
    assert not chat.is_hidden("G8YTZ", names)
    assert chat.REPORT_URL == "https://batc.org.uk/incident-report-form/"


def test_ppm_tap():
    from LynxRepeaters import ppm
    data = {"pids": [(0, "pat"), (0x1000, "pmt"), (0x100, "video"), (0x101, "audio"), (0x102, "audio"),
                     (0x100, "pcr")], "adapter": 0, "demux": 2, "default_audio_pid": 0x102}
    assert ppm.tap_plan(data) == (0, 2, [0, 0x1000, 0x102])
    data["default_audio_pid"] = -1
    assert ppm.tap_plan(data) == (0, 2, [0, 0x1000, 0x101])
    assert ppm.tap_plan({"pids": [(0, "pat"), (0x1000, "pmt"), (0x100, "video")], "demux": 0}) is None
    assert ppm.tap_plan(None) is None
    assert len(ppm.pes_filter(0x101)) == 20 and ppm.pes_filter(0x101)[:2] == b"\x01\x01"
    cmd = ppm.command("pipe:0")
    i = cmd.index("-i")
    assert cmd[i + 1] == "pipe:0" and cmd[i - 2:i] == ["-f", "mpegts"]
    assert "-f" not in ppm.command("http://x")[:ppm.command("http://x").index("-i")]


def test_ppm():
    from LynxRepeaters import ppm
    m = ppm.Ballistics()
    for _ in range(500):                                 # 1 s of tone at -18 dBFS, in 2 ms blocks
        m.update(10 ** (-18 / 20.0), 0.002)
    assert abs(m.position - 4) < 0.01                     # PPM 4 = -18 dBFS (EBU R68)
    for _ in range(325):                                  # 650 ms of silence: one decay time constant
        m.update(0, 0.002)
    assert abs(m.dbfs - (-18 + 20 * __import__("math").log10(__import__("math").exp(-1)))) < 0.2
    fast = ppm.Ballistics()
    fast.update(1.0, 0.0017)                              # one attack time constant: 63 %
    assert abs(fast.level - (1 - __import__("math").exp(-1))) < 0.01
    assert ppm.angle(4) == 0 and ppm.angle(1) == -40 and ppm.angle(7) == 40
    assert ppm.angle(0) == -43 and ppm.angle(9) == 43     # overshoot, as Lynx Rx
    assert ppm.frame(-20) == 0 and ppm.frame(4) == 43 and ppm.frame(20) == ppm.FRAMES - 1
    r = ppm.Reader()
    for t in range(200):
        r.line("frame:%d    pts:%d   pts_time:%.3f" % (t, t * 96, t * 0.002))
        r.line("lavfi.astats.1.Peak_level=-18.000000")
        r.line("lavfi.astats.2.Peak_level=-inf")
    left, right = r.positions()
    assert abs(left - 4) < 0.05 and right < 0
    cmd = ppm.command("http://127.0.0.1:8001/1:0:1:1:1:FF01:C0AB2E:0:0:0:")
    assert cmd[0] == "ffmpeg" and "comment=" + ppm.MARKER in cmd and "-vn" in cmd
    box = """Formats:
 D.. = Demuxing supported
 .E. = Muxing supported
 ..d = Is a device
 ---
  E  ac3             raw AC-3
  E  adts            ADTS AAC (Advanced Audio Coding)
  Ed alsa            ALSA audio output
  E  matroska        Matroska
  E  mpegts          MPEG-TS (MPEG-2 Transport Stream)
  Ed video4linux2,v4l2 Video4Linux2 output device
"""                                                   # OpenATV 8.0.1's ffmpeg, 1 Nov 2026 (cut down)
    have = ppm.muxers(box)
    assert {"ac3", "adts", "alsa", "matroska", "mpegts", "v4l2"} <= have and "null" not in have
    assert ppm.discard(have) == ("matroska", "pcm_s16le")
    enc = ppm.encoders(" A....D aac                  AAC (Advanced Audio Coding)\n A....D mp2   MP2\n")
    assert enc == {"aac", "mp2"} and ppm.discard(have, enc) == ("mpegts", "mp2")
    assert ppm.discard(ppm.muxers(" DE null            raw null video\n")) == ("null", None)
    cmd = ppm.command("http://x", ("matroska", "pcm_s16le"))
    assert cmd[-6:] == ["-c:a", "pcm_s16le", "-f", "matroska", "-y", "/dev/null"]



def test_guide_rows_and_fallback():
    """The EPG key's guide: sorted, nothing over, now marked, an hour left
    plain; the live now and next when the cache has nothing."""
    from LynxRepeaters import guide
    now = 1793750400 + 25 * 60                   # 4 Nov 2026 00:25 UTC
    lt = time.gmtime                             # GMT: the box's local time in November
    ev = [guide.event(2, now + 35 * 60, 3600, "BBC Test Card HD"),
          guide.event(1, now - 25 * 60, 3600, "Philips PM5644 Test Card", "Short", "Short and longer"),
          guide.event(9, now - 3 * 3600, 3600, "Over already"),
          guide.event(3, now + 95 * 60, 1800, "Repeater News"),
          guide.event(1, now - 25 * 60, 3600, "Philips PM5644 Test Card")]
    t = guide.tidy(ev, now)
    assert [e["title"] for e in t] == ["Philips PM5644 Test Card", "BBC Test Card HD", "Repeater News"]
    assert guide.row(t[0], now, lt) == "Wed 00:00   Philips PM5644 Test Card  (now, 35 min left)"
    assert guide.row(t[1], now, lt) == "Wed 01:00   BBC Test Card HD"
    assert guide.row(t[2], now, lt) == "Wed 02:00   Repeater News  (30 min)"
    assert guide.description(t[0]) == "Short and longer"
    assert guide.columns(t[0], now, lt) == ("Wed 00:00", "Philips PM5644 Test Card", "now, 35 min left")
    assert guide.columns(t[1], now, lt) == ("Wed 01:00", "BBC Test Card HD", "")
    assert guide.columns(t[2], now, lt) == ("Wed 02:00", "Repeater News", "30 min")

    class Ev(object):
        def __init__(self, i, b, d, n):
            self.i, self.b, self.d, self.n = i, b, d, n
        getEventId = lambda s: s.i
        getBeginTime = lambda s: s.b
        getDuration = lambda s: s.d
        getEventName = lambda s: s.n
        getShortDescription = lambda s: ""
        getExtendedDescription = lambda s: ""

    class Info(object):
        def getEvent(self, i):
            return [Ev(1, now - 1500, 3600, "Philips PM5644 Test Card"),
                    Ev(2, now + 2100, 3600, "BBC Test Card HD")][i]

    class Service(object):
        def info(self):
            return Info()

    live = guide.from_live(Service(), now)
    assert [e["title"] for e in live] == ["Philips PM5644 Test Card", "BBC Test Card HD"]
    assert guide.from_live(None, now) == []
    assert guide.from_cache("1:0:1:1:1:FF01:C0AB2E:0:0:0:", now) == []   # no cache off the box


# Formatting a USB stick (23 Dec 2026): never the wrong disk

def _usb_box(tmp_path, drives, mounts="", swaps=""):
    """A box with these drives: {name: {port, removable, size, parts, model, ro}}."""
    from LynxRepeaters import usbformat
    root = tmp_path / ("box%d" % len(list(tmp_path.iterdir())))
    (root / "sys" / "block").mkdir(parents=True)
    (root / "dev").mkdir()
    for i, (name, d) in enumerate(sorted(drives.items())):
        real = root / "sys" / "devices" / d.get("port", "soc/ehci/usb1/1-1/1-1:1.0/host0") / "block" / name
        (real / "device").mkdir(parents=True)
        size = d.get("size", 32 * 10 ** 9)
        for f, v in (("removable", d.get("removable", 1)), ("size", size // 512), ("ro", d.get("ro", 0)),
                     ("dev", "250:%d" % (i * 16)), ("device/vendor", "SanDisk "), ("device/model", d.get("model", "Cruzer") + "  ")):
            (real / f).write_text("%s\n" % v)
        for n, part in enumerate(d.get("parts", [size - 10 ** 6]), 1):
            (real / (name + str(n))).mkdir()
            (real / (name + str(n)) / "size").write_text("%d\n" % (part // 512))
            (real / (name + str(n)) / "dev").write_text("250:%d\n" % (i * 16 + n))
        (root / "sys" / "block" / name).symlink_to(real)
        (root / "dev" / name).write_bytes(bytes(bytearray([i + 1])) * 8192)
    (root / "mounts").write_text(mounts.replace("/dev/", str(root / "dev") + "/"))
    (root / "swaps").write_text("Filename Type Size Used Priority\n" + swaps.replace("/dev/", str(root / "dev") + "/"))
    (root / "fstab").write_text("")
    (root / "known").write_text("")
    box = usbformat.Box()
    box.sys, box.dev, box.media = str(root / "sys"), str(root / "dev"), str(root / "media")
    box.mounts, box.swaps, box.fstab, box.known = [str(root / n) for n in ("mounts", "swaps", "fstab", "known")]
    return box


SATA = {"port": "soc/ahci/ata1/host1", "removable": 0, "size": 10 ** 12}


def test_format_only_ever_a_usb_stick(tmp_path, monkeypatch):
    import pytest
    from LynxRepeaters import usbformat as uf
    monkeypatch.setattr(uf, "tool", lambda name: "/sbin/" + name)

    def refused(why, *a, **k):
        with pytest.raises(uf.Problem, match=why):
            uf.pick(_usb_box(tmp_path, *a, **k))
    # The stick is taken, whatever else is there and whatever its letter
    s = uf.pick(_usb_box(tmp_path, {"sda": SATA, "mmcblk0": {}, "mmcblk1": {}, "sdb": {},
                                    "sdc": {"removable": 0, "model": "Hard disk"}}))
    assert (s["name"], s["label"], s["size"]) == ("sdb", "SanDisk Cruzer", 32 * 10 ** 9)
    refused("No USB disk drive", {"mmcblk0": {}, "mmcblk1": {}, "sda": SATA})
    refused("No USB disk drive", {"sda": dict(SATA, removable=1)})              # not on USB
    refused("No USB disk drive", {"sda": {"size": 0}})                          # a reader with no card
    refused("says it is a hard disk .SanDisk Expansion", {"sda": {"removable": 0, "model": "Expansion"}})
    refused("There are 2 USB sticks", {"sda": {}, "sdb": {"size": 8 * 10 ** 9}})
    refused("write-protected", {"sda": {"ro": 1}})
    refused("too small", {"sda": {"size": 10 ** 8}})
    refused("too big", {"sda": {"size": 5 * 10 ** 12}})
    # One the box needs: mounted as part of its system, swap, or its software on it
    refused("for itself", {"sda": {}}, "/dev/sda1 /usr ext4 rw 0 0\n")
    refused("for itself", {"sda": {}}, "/dev/sda1 /media/.FlashExpander ext4 rw 0 0\n")
    refused("for itself", {"sda": {}}, "", "/dev/sda1 partition 1 0 -1\n")
    refused("for itself", {"sda": {}}, "/dev/sda1 /media/usb ext4 rw 0 0\n", "/media/usb/swapfile file 1 0 -1\n")
    images = tmp_path / "images"
    (images / "linuxrootfs2").mkdir(parents=True)
    (tmp_path / "root").mkdir()
    monkeypatch.setattr(uf.Box, "media", str(tmp_path))
    box = _usb_box(tmp_path, {"sda": {}}, "/dev/sda1 %s ext4 rw 0 0\n" % images)
    box.media = str(tmp_path)
    with pytest.raises(uf.Problem, match="for itself"):
        uf.pick(box)
    st = os.stat("/").st_dev                                                    # root by number, "/dev/root" in mounts
    box = _usb_box(tmp_path, {"sda": {}})
    with open(os.path.join(box.sys, "block", "sda", "sda1", "dev"), "w") as f:
        f.write("%d:%d" % (os.major(st), os.minor(st)))
    with pytest.raises(uf.Problem, match="for itself"):
        uf.pick(box)
    monkeypatch.setattr(uf, "tool", lambda name: None)
    refused("dosfstools", {"sda": {}})


def test_format_refuses_a_stick_swapped_after_the_question(tmp_path, monkeypatch):
    import pytest
    from LynxRepeaters import recorder, usbformat as uf
    monkeypatch.setattr(uf, "tool", lambda name: "/sbin/" + name)
    monkeypatch.setattr(recorder, "_the", [])
    ran = []
    monkeypatch.setattr(uf, "_run", lambda args: ran.append(args) or True)
    box = _usb_box(tmp_path, {"sda": {}})
    agreed = uf.pick(box)
    dev = os.path.join(box.dev, "sda")
    for change in ({"sda": {"model": "Ultra"}}, {"sda": {"size": 16 * 10 ** 9}}, {"sdb": {}},
                   {"sda": {"port": "soc/ehci/usb1/1-2/1-2:1.0/host0"}}, {"sda": {}, "sdb": {}}, {"sda": {"parts": []}}, {}):
        with pytest.raises(uf.Problem):
            uf.run(_usb_box(tmp_path, change), agreed)
    with open(dev, "r+b") as f:                 # the same make and size in the same socket, another stick
        f.seek(440)
        f.write(b"other")
    before = open(dev, "rb").read()
    with pytest.raises(uf.Problem, match="changed.*Nothing was erased"):
        uf.run(box, agreed)
    # And the last look, at the open device itself: this one is not even a device
    with pytest.raises(uf.Problem, match="Nothing was erased"):
        uf.run(box, uf.pick(box))
    assert open(dev, "rb").read() == before and not ran and not uf.busy
    assert not [n for n in os.listdir(box.dev) if n.startswith("nomount")]
    # Never while recording
    rec = recorder.get()
    rec.job = object()
    with pytest.raises(uf.Problem, match="Lynx is recording"):
        uf.run(box, uf.pick(box))


def test_format_keeps_the_box_knowing_the_stick(tmp_path):
    from LynxRepeaters import usbformat as uf
    box = _usb_box(tmp_path, {})
    fstab = "/dev/root / auto defaults 1 1\nUUID=AAAA-1111 /media/hdd ext4 defaults 0 0\nUUID=BBBB-2222 /media/usb auto defaults 0 0\n"
    with open(box.fstab, "w") as f:
        f.write(fstab)
    with open(box.known, "w") as f:
        f.write("BBBB-2222:/media/usb\nAAAA-1111:/media/hdd\n")
    uf._remember(box, ["CCCC-0000"], "1234-5678")
    assert open(box.fstab).read() == fstab
    uf._remember(box, ["AAAA-1111"], "1234-5678")
    assert open(box.fstab).read() == fstab.replace("UUID=AAAA-1111 /media/hdd ext4", "UUID=1234-5678 /media/hdd auto")
    assert open(box.known).read() == "BBBB-2222:/media/usb\n1234-5678:/media/hdd\n"


def test_recordings_on_the_transport_keys(monkeypatch):
    import types
    from unittest import mock
    screens, _ttx, ActionMap = _load_screens(monkeypatch)
    rec = screens.recorder.Recorder()
    monkeypatch.setattr(screens.recorder, "_the", [rec])
    lst = screens.LynxRecordings(mock.MagicMock())
    keys = lst["actions"].actions
    assert "blue" in keys and not set(keys) & {"red", "green", "yellow"}
    lst.rows, lst.fill = [{"path": "/media/usb/movie/a.ts"}], lambda: None
    lst["list"] = types.SimpleNamespace(getIndex=lambda: 0)
    lst["status"] = mock.MagicMock()
    lst["transport"].actions["playpauseService"]()
    assert lst.closed == ("/media/usb/movie/a.ts",)
    lst.closed = None
    rec.job, rec.entry = object(), {"call": "GB3OO"}
    monkeypatch.setattr(rec, "stop", lambda: setattr(rec, "job", None) or (5, 100))
    lst["transport"].actions["stop"]()              # ends the recording, and stays
    assert not rec.active and lst.closed is None
    lst["transport"].actions["stop"]()
    assert lst.closed == (None,)


def test_format_asks_first(monkeypatch):
    from unittest import mock
    screens, _ttx, ActionMap = _load_screens(monkeypatch)
    monkeypatch.setattr(screens.recorder, "_the", [])
    stick = {"label": "SanDisk Cruzer", "size": 32 * 10 ** 9, "mounts": [], "partitions": []}
    monkeypatch.setattr(screens.usbformat, "pick", lambda box: stick)
    session = mock.MagicMock()
    screens.format_stick(session)
    (cb, _box, text, _kind), kw = session.openWithCallback.call_args
    assert kw == {"default": False} and "SanDisk Cruzer, 32.0 GB" in str(text)
    cb(False)
    cb(None)
    assert not session.open.called
    cb(True)
    assert session.open.call_args[0] == (screens.FormatStick, stick)


if __name__ == "__main__":
    for name, fn in sorted(globals().items()):
        if name.startswith("test_"):
            fn()
            print("ok", name)


def test_now_next_line():
    """The Lynx bar's now and next: titles clipped at a word, times local,
    the key changing when the programme does, nothing without a guide."""
    from LynxRepeaters import guide
    now = 1793750400 + 25 * 60                   # 4 Nov 2026 00:25 UTC
    lt = time.gmtime
    ev = guide.tidy([guide.event(1, now - 25 * 60, 3600, "Colin's monologue"),
                     guide.event(2, now + 35 * 60, 1800, "4K test card")], now)
    assert guide.now_next(ev, now, lt) == "Now: Colin's monologue  00:00-01:00   Next: 4K test card  01:00"
    assert guide.now_next(ev[1:], now, lt) == "Next: 4K test card  01:00"
    assert guide.now_next([], now, lt) == ""
    assert guide.now_key(ev, now) == (now - 25 * 60, "Colin's monologue")
    assert guide.now_key(ev, now + 40 * 60) == (now + 35 * 60, "4K test card")
    assert guide.now_key(ev[1:], now) is None
    long_title = "The Very Long Amateur Television Programme About Everything"
    c = guide.clip(long_title, 30)
    assert len(c) <= 30 and c.endswith("...") and c.startswith("The Very Long")
    assert guide.clip("Short", 30) == "Short"
    assert guide.clip(u"Café society on the air tonight from Kent", 20).endswith(u"...")


def test_pop_when_a_station_appears_in_an_empty_guide():
    """GB3JT sends programme 1's guide with nothing scheduled; Lynx-Tx's On
    air now puts "G8YTZ Justin" in it. Once the empty guide has held a
    while, the station's arrival pops the bar; not straight after a tune."""
    from LynxRepeaters import guide
    t = 1797800000
    st = guide.tidy([guide.event(9, t + 20, 6 * 3600, "G8YTZ Justin")], t + 20)
    pop, key, q = guide.follow(None, [], t, None)            # just tuned, nothing on
    assert (pop, key, q) == (False, None, t)
    pop, key, q = guide.follow(key, [], t + 5, q)
    assert key is None                                       # still settling
    pop, key, q = guide.follow(key, st, t + 25, q)           # soon after a tune: no pop
    assert not pop and key[1] == "G8YTZ Justin"
    pop, key, q = guide.follow(None, [], t, None)
    pop, key, q = guide.follow(key, [], t + 16, q)
    assert key == guide.NOTHING_ON
    pop, key, q = guide.follow(key, st, t + 30, q)
    assert pop and key[1] == "G8YTZ Justin"
    pop, key, q = guide.follow(key, st, t + 31, q)
    assert not pop                                           # the same station: once
    pop, key, q = guide.follow(key, [], t + 32, q)           # lost for a moment
    assert not pop and key[1] == "G8YTZ Justin"
    pop, key, q = guide.follow(key, st, t + 33, q)           # back: no second pop
    assert not pop
    pop, key, q = guide.follow(key, [], t + 7 * 3600, q)     # gone: nothing on again,
    pop, key, q = guide.follow(key, [], t + 7 * 3600 + 16, q)   # once it has held
    assert key == guide.NOTHING_ON and not pop


def test_short_station_still_pops():
    """A station 4 min 14 s long so far (Lynx-Tx extends it each minute)
    still pops; an ordinary short programme does not."""
    from LynxRepeaters import guide
    t = 1797830926
    prog = [guide.event(1, t - 600, 3600, "Philips PM5644 Test Card")]
    st = [guide.event(9, t, 254, "G8YTZ Justin", "Live on GB3JT")]
    still = [guide.event(3, t, 60, "Baddesley Clinton Hall Moat")]
    old = guide.now_key(prog, t - 1)
    assert guide.follow(old, st, t + 1, None)[0]
    assert not guide.follow(old, still, t + 1, None)[0]


def test_on_air_station_caption():
    """Lynx-Tx's On air now ("G8YTZ Justin", text "Live on GB3JT") is a
    station for the caption; an ordinary programme is not."""
    from LynxRepeaters import guide
    t = 1797800000
    st = [guide.event(9, t - 60, 3600, "G8YTZ Justin", "Live on GB3JT")]
    prog = [guide.event(1, t - 60, 3600, "Repeater News", "The week's news")]
    assert guide.on_air_station(st, t) == "G8YTZ Justin"
    assert guide.on_air_station(prog, t) == ""
    assert guide.on_air_station([], t) == ""


def test_station_caption_with_the_bar_hidden(monkeypatch):
    """The callsign caption shows over the picture whether the Lynx bar is
    up or hidden (Justin, 23 Dec 2026), and leaves the bar as it was."""
    from unittest import mock
    screens, _ttx, _map = _load_screens(monkeypatch)
    guide = screens.guide
    now = int(time.time())
    sched = [guide.event(1, now - 600, 3600, "Morse Lessons 19-21")]
    station = [guide.event(2, now - 5, 300, "G8YTZ Justin", "Live on GB3JT")]
    for visible in (False, True):
        bar = mock.MagicMock()
        bar.entry, bar.visible, bar.now_key, bar.quiet_since = {}, visible, None, None
        bar.programme_title = ""
        for events in (sched, station, station):
            monkeypatch.setattr(guide, "from_live", lambda service: events)
            screens.LynxBar._guide(bar, None)
        bar.caption.station.assert_called_once_with("G8YTZ Justin")
        assert not bar._pop.called and bar.visible is visible
        # The same programme back after the station, and its other part (the
        # guide can flip between them): no pop. A different one pops.
        rest = [guide.event(3, now - 2, 2000, "Morse Lessons 19-21")]
        for events in (rest, sched, rest):
            monkeypatch.setattr(guide, "from_live", lambda service: events)
            screens.LynxBar._guide(bar, None)
        assert not bar._pop.called
        other = [guide.event(4, now - 1, 2000, "Surround Sound Test")]
        monkeypatch.setattr(guide, "from_live", lambda service: other)
        screens.LynxBar._guide(bar, None)
        bar._pop.assert_called_once_with()


def test_no_pop_for_carousel_stills():
    """A still on the carousel (30 s) does not pop the bar; a programme does."""
    from LynxRepeaters import guide
    now = 1793750400
    stills = [guide.event(1, now - 10, 30, "IMG_6716"), guide.event(2, now + 20, 30, "IMG_6717")]
    show = [guide.event(1, now - 10, 3600, "Colin's monologue")]
    assert not guide.worth_a_pop(stills, now)
    assert guide.worth_a_pop(show, now)
    assert not guide.worth_a_pop([], now)


def test_srt_streams():
    """Repeaters' SRT streams (Lynx-Edge public viewing, 6 Dec 2026): the
    address built from checked parts, live ones only, players in order."""
    from LynxRepeaters import srt
    jt = next(r for r in DATA if r["call"] == "GB3JT")
    sp = srt.spec(jt)
    assert sp == ("watch.lynx-datv.uk", 8890, "gb3jt")
    assert srt.url(sp) == "srt://watch.lynx-datv.uk:8890?streamid=read:gb3jt"
    assert srt.spec({"srt": {"host": "evil host", "name": "gb3jt"}}) is None
    assert srt.spec({"srt": {"host": "a.b", "name": "GB3JT&x=1"}}) is None
    assert srt.spec({"srt": {"host": "a.b", "port": "nope", "name": "gb3jt"}}) is None
    assert srt.spec({"call": "GB3XX"}) is None
    live = srt.live_streams(DATA, probe_fn=lambda sp: sp[2] == "gb3jt")
    assert list(live) == ["GB3JT"] and live["GB3JT"]["srt"] and live["GB3JT"]["name"] == "GB3JT"
    assert len(live["GB3JT"]["programmes"]) == 1        # no per-programme streams: the whole one
    # Per-programme streams at the hub: each live one, in order, programme 1 first.
    live = srt.live_streams(DATA, probe_fn=lambda sp: sp[2] in ("gb3jt-1", "gb3jt-2"))
    jt = live["GB3JT"]
    assert jt["url"].endswith("read:gb3jt-1") and jt["programme"] == 1
    assert [p["programme"] for p in jt["programmes"]] == [1, 2]
    assert srt.programmes({"srt": {"programmes": "x"}}) == 1 and srt.programmes({}) == 1
    # The Enigma2 service: colons escaped, as for the BATC streams.
    from LynxRepeaters import streams
    ref = streams.service_ref(live["GB3JT"], 5002)
    assert ref == "5002:0:1:0:0:0:0:0:0:0:srt%3a//watch.lynx-datv.uk%3a8890?streamid=read%3agb3jt-1:GB3JT"
    assert srt.player_chain("gstplayer") == [5001]
    assert srt.player_chain()[-1] == 4097          # the box's own player always last


def test_srt_probe_without_libsrt():
    """No libsrt on the box: the probe says None (not known), never raises."""
    from LynxRepeaters import srt
    saved = list(srt._lib)
    srt._lib[:] = [None]
    try:
        assert srt.probe(("watch.lynx-datv.uk", 8890, "gb3jt")) is None
        assert srt.live_streams(DATA, probe_fn=srt.probe) == {}
    finally:
        srt._lib[:] = saved


def test_srt_watch_keeps_a_stream_through_one_miss():
    """A stream that was live survives one missed check (yellow does not
    flip to BATC on a lost packet), and goes on the second."""
    from LynxRepeaters import sync
    w = sync.SrtWatch([r for r in DATA if r["call"] == "GB3JT"])
    s = {"name": "GB3JT", "url": "srt://x", "srt": True}
    for result, expect in (({"GB3JT": s}, True), ({}, True), ({}, False), ({"GB3JT": s}, True)):
        w._result = result
        w._check()
        assert ("GB3JT" in w.live) == expect
    sync.SrtWatch.instance = None


def _eit_section(sid, events, table=0x50):
    """An EIT section as eitinject sends one: events as (id, unix start,
    seconds, title bytes)."""
    import struct
    from LynxRepeaters import eit

    def bcd(n):
        return ((n // 10) << 4) | (n % 10)
    body = b""
    for eid, begin, dur, title in events:
        mjd, secs = 40587 + begin // 86400, begin % 86400
        start = struct.pack(">H", mjd) + bytes(bytearray([bcd(secs // 3600), bcd(secs // 60 % 60), bcd(secs % 60)]))
        d = bytes(bytearray([bcd(dur // 3600), bcd(dur // 60 % 60), bcd(dur % 60)]))
        sed = b"eng" + bytes(bytearray([len(title)])) + title + b"\x00"
        desc = b"\x4d" + bytes(bytearray([len(sed)])) + sed
        body += struct.pack(">H", eid) + start + d + struct.pack(">H", 0x8000 | len(desc)) + desc
    rest = struct.pack(">HBBBHHBB", sid, 0xC1, 0, 0, 1, 0xFF01, 0, table) + body
    head = bytes(bytearray([table])) + struct.pack(">H", 0xF000 | (len(rest) + 4))
    sec = head + rest
    return sec + struct.pack(">I", eit.crc32_mpeg(sec))


def _ts_packets(section, pid=0x12, cc=0):
    out, data, first = [], b"\x00" + section, True
    while data:
        chunk, data = data[:184], data[184:]
        chunk += b"\xff" * (184 - len(chunk))
        head = bytes(bytearray([0x47, (0x40 if first else 0) | (pid >> 8), pid & 0xFF, 0x10 | (cc & 15)]))
        out.append(head + chunk)
        first, cc = False, cc + 1
    return out


def test_eit_from_the_stream():
    """The guide in an SRT stream (6 Dec 2026): EIT sections gathered from
    transport packets in any lump size, CRC checked, MJD/BCD times, DVB text
    (UTF-8 marked 0x15), a section over two packets, others ignored."""
    from LynxRepeaters import eit, guide
    t0 = 1765055400                                          # 6 Dec 2025 21:10 UTC
    evs = [(i, t0 + 3600 * i, 3600, ("\x15Programme %d – Café" % i).encode("utf-8")) for i in range(9)]
    pkts = _ts_packets(_eit_section(1, evs))
    assert len(pkts) > 1                                     # spans packets
    bad = bytearray(_eit_section(2, evs[:1]))
    bad[20] ^= 1                                             # CRC fails: ignored
    other = _ts_packets(_eit_section(9, evs[:1]), pid=0x100)  # not the EIT PID
    stream = b"".join(other + pkts + _ts_packets(bytes(bad), cc=len(pkts)))
    r = eit.Reader()
    for i in range(0, len(stream), 1316):
        r.feed(stream[i:i + 1316][:700])
        r.feed(stream[i:i + 1316][700:])
    assert list(r.services) == [1] and r.sections == 1
    got = guide.tidy(r.events(), t0 + 600)
    assert [e["title"] for e in got][:2] == [u"Programme 0 – Café", u"Programme 1 – Café"]
    assert got[0]["begin"] == t0 and got[0]["duration"] == 3600
    assert r.events(7) == r.events(1)                         # unknown service: the lowest
    assert eit.text(b"plain") == u"plain" and eit.text(b"\x05\xe7a") == u"ça"
    assert eit.start_time(b"\xff" * 5) == 0


def test_srt_guide_follows_the_stream():
    """SrtGuide reads the repeater's whole stream (stubbed here), so every
    programme's guide is there when left/right changes programme. Guides are
    read ahead while nothing plays over SRT (a read beside a playing stream
    made its sound glitch, Justin, 6 Dec 2026); while one plays, only a
    stream with no guide yet is read, once."""
    from LynxRepeaters import srt, sync
    t0 = int(time.time()) // 3600 * 3600
    one = [(i, t0 + 3600 * i, 3600, b"Prog %d" % i) for i in range(3)]
    two = [(50, t0, 3600, b"Still A")]
    data = b"".join(_ts_packets(_eit_section(1, one)) + _ts_packets(_eit_section(2, two, table=0x4E)))
    seen = []

    def fake_read(sp, seconds, feed, enough=None):
        seen.append(sp[2])
        if sp[2] in ("gone", "gb3xx"):
            return False if sp[2] == "gone" else True
        feed(data)
        return True
    saved, srt.read = srt.read, fake_read
    try:
        g = sync.SrtGuide()

        def run(src, seconds, quiet=None):     # a read, done at once
            g.reading = src
            g._read(src, seconds, quiet)
            g._check()
        g._start = run
        host = ("watch.lynx-datv.uk", 8890)
        p1 = srt.stream("GB3JT", host + ("gb3jt-1",), 1)
        p2 = srt.stream("GB3JT", host + ("gb3jt-2",), 2)
        oo = srt.stream("GB3OO", host + ("gb3oo",))
        # Read ahead after a check, nothing playing: the whole streams, once each.
        g.prefetch([p1, oo])
        assert seen == ["gb3jt", "gb3oo"]
        g.prefetch([p1, oo])                   # read recently: not again
        assert seen == ["gb3jt", "gb3oo"]
        # Watching: the guide is there at once, no read beside the stream.
        g.want(p2)
        assert seen == ["gb3jt", "gb3oo"] and g.tried
        assert [e["title"] for e in g.now_events()] == ["Still A"]
        g.want(p1)                             # left/right: at once
        assert [e["title"] for e in g.now_events()] == ["Prog 0", "Prog 1", "Prog 2"]
        g.keep_up()                            # programme 1's schedule has something on: no read
        assert seen == ["gb3jt", "gb3oo"]
        # Programme 2's carousel: its now and next runs out; a short read for the
        # new one (no sound to glitch), not more than every STALE_GAP_S.
        g.want(p2)
        g.keep_up(t0 + 3600 + 1)
        assert seen == ["gb3jt", "gb3oo", "gb3jt"]
        g.keep_up(t0 + 3600 + 5)
        assert len(seen) == 3
        g.want(p1)
        # A check while watching does not read beside the stream...
        g.read_at.clear()
        n = len(seen)
        g.prefetch([p1])
        assert len(seen) == n
        # ...but once the stream stops, the waiting read goes ahead.
        g.want({"name": "GB3JT", "url": "rtmp://x", "live": True})
        assert not g.following() and g.now_events() == [] and seen[-1] == "gb3jt"
        # A stream with no guide read yet: one read while it plays, then no more.
        xx = srt.stream("GB3XX", host + ("gb3xx",))
        g.want(xx)
        assert seen[-1] == "gb3xx" and g.tried and g.now_events() == []
        n = len(seen)
        g.want(xx)
        assert len(seen) == n
        # No whole stream at the hub: the programme's own instead.
        g.want(srt.stream("GB3YY", host + ("gone-1",), 1))
        assert seen[-2:] == ["gone", "gone-1"] and g.src[2] == "gone-1"
    finally:
        srt.read = saved
        sync.SrtGuide.instance = None


def _psi_packet(pid, section):
    body = bytearray([0x47, 0x40 | (pid >> 8), pid & 0xFF, 0x10, 0x00]) + section
    return bytes(body + bytearray([0xFF] * (188 - len(body))))


def _section(table, ext, payload):
    n = 5 + len(payload) + 4
    return bytearray([table, 0xB0 | (n >> 8), n & 0xFF, ext >> 8, ext & 0xFF, 0xC1, 0, 0]) + payload + bytearray(4)


def test_sound_badge():
    from LynxRepeaters import sound
    pat = _section(0x00, 1, bytearray([0, 1, 0xE1, 0x00]))                       # programme 1, PMT 0x100
    es = bytearray([0x06, 0xE1, 0x02, 0xF0, 0x03, 0x6A, 0x01, 0x00])               # AC-3 in private data
    pmt = _section(0x02, 1, bytearray([0xE1, 0x01, 0xF0, 0x00]) + bytearray([0x24, 0xE1, 0x01, 0xF0, 0x00]) + es)
    # A PES with an AC-3 frame: acmod 7 (3/2), cmixlev, surmixlev, lfeon 1: 5.1.
    pes = bytearray([0, 0, 1, 0xBD, 0, 0, 0x80, 0x80, 5, 0x21, 0, 1, 0, 1])
    frame = bytearray([0x0B, 0x77, 0, 0, 0x1C, 0x40, 0xE1, 0x00])
    body = bytearray([0x47, 0x41, 0x02, 0x10]) + pes + frame
    audio = bytes(body + bytearray([0xFF] * (188 - len(body))))
    s = sound.Scanner()
    s.feed(_psi_packet(0, pat) + _psi_packet(0x100, pmt) + audio)
    assert s.info() == {"pid": 0x102, "codec": "AC3", "channels": "5.1", "video": "HEVC"}
    assert sound.video_label("HEVC", 2160) == "HEVC 4K" and sound.video_label("AVC", 1080) == "AVC HD"
    assert sound.video_label(None, 576) == "SD" and sound.video_label("MPEG2") == "MPEG2"
    assert sound.label("AC3", "5.1") == "AC3 5.1"
    assert sound.label("AAC", "2.0") == "AAC 2.0" and sound.label("AC3", "2.0") == "AC3 2.0"
    assert sound.label("AC3") == "AC3"
    # Lynx-Tx's 5.1 mode: the same PID turning from AC-3 5.1 to 2.0 (acmod 2,
    # dsurmod, lfeon 0), no new PMT: the badge follows.
    frame2 = bytearray([0x0B, 0x77, 0, 0, 0x1C, 0x40, 0x40, 0x00])
    body2 = bytearray([0x47, 0x41, 0x02, 0x11]) + pes + frame2
    s.feed(bytes(body2 + bytearray([0xFF] * (188 - len(body2)))))
    assert s.info()["channels"] == "2.0"
    s.feed(audio)
    assert s.info()["channels"] == "5.1"
    assert sound.from_description("AC3+") == "E-AC3"
    assert sound.from_description("A_MPEG/L3") == "MP3"
    assert sound.from_description("MPEG") == "MP2"
    # The same PID turning into AAC (Lynx-Tx's format switch): codec follows, channels read again.
    es2 = bytearray([0x0F, 0xE1, 0x02, 0xF0, 0x00])
    s.feed(_psi_packet(0x100, _section(0x02, 1, bytearray([0xE1, 0x01, 0xF0, 0x00]) + es2)))
    assert s.info() == {"pid": 0x102, "codec": "AAC", "channels": None, "video": None}


def _edid(sads):
    """A minimal EDID: base block and one CEA block listing these audio formats."""
    base = bytearray(b"\x00\xff\xff\xff\xff\xff\xff\x00") + bytearray(120)
    base[126] = 1
    cea = bytearray(128)
    cea[0], cea[1] = 0x02, 0x03
    blocks = bytearray()
    if sads is not None:
        body = bytearray()
        for fmt in sads:
            body += bytearray([(fmt << 3) | 1, 0x07, 0x50])
        blocks = bytearray([(1 << 5) | len(body)]) + body
    cea[4:4 + len(blocks)] = blocks
    cea[2] = 4 + len(blocks)
    return bytes(base + cea)


def _hub_messages(*rx):
    return [json.dumps(d).encode("utf-8") for d in ({"v": 1, "n": len(rx)},) + rx]


def test_remote_hub_address():
    """The BATC's hub is built in; another is typed in Settings, or learned
    from a receiver's preset."""
    from LynxRepeaters import remote, screens
    assert remote.parse_hub(remote.DEFAULT_HUB) == ("172.239.118.160", 9900)
    # The box's Config is a stand-in here, so read that the setting starts with it.
    src = open(screens.__file__.replace(".pyc", ".py"), "rb").read().decode("utf-8")
    assert "cfg.rx_hub = ConfigText(default=remote.DEFAULT_HUB" in src
    assert remote.parse_hub(" hub.example.org ") == ("hub.example.org", 9900)
    assert remote.parse_hub("srt://hub.example.org:9000/") == ("hub.example.org", 9000)
    for bad in ("", None, "hub example", "hub:99999", "hub:0", "rtmp://hub", "hub;reboot"):
        assert remote.parse_hub(bad) is None
    presets = [{"name": "A", "freq_mhz": 1249.0}, {"name": "OO", "url": "srt://a.example:8890?streamid=read:gb3oo"},
               {"name": "RX", "url": "srt://hub.example.org:9900?streamid=read:rx-g4xyz"}]
    assert remote.hub_from_presets(presets) == ("hub.example.org", 9900)
    assert remote.hub_from_presets(presets[:2]) is None


def test_remote_list_checked():
    from LynxRepeaters import remote
    town = "Crystal%20Palace%0A"
    good = _hub_messages({"name": "rx-g4xyz-2", "town": town, "locator": "JO01AK", "live": True, "rx": "438.013 G4XYZ"},
                         {"name": "rx-m0abc", "town": "", "locator": "nonsense", "live": False, "rx": "437 search"},
                         {"name": "rx&bad", "live": True})
    got = remote.parse(good)
    assert [r["name"] for r in got] == ["rx-g4xyz-2", "rx-m0abc"]           # a name that is not one: left out
    assert got[0] == {"name": "rx-g4xyz-2", "town": "Crystal Palace", "locator": "JO01AK", "live": True,
                      "mhz": 438.013, "receiving": "G4XYZ"}
    assert got[1]["locator"] == "" and got[1]["receiving"] == "" and not got[1]["live"]
    assert remote.parse(good[:-1]) is None                                  # cut short: not a list
    assert remote.parse([b"not json"]) is None and remote.parse([b'{"v":2,"n":0}']) is None
    assert remote.parse(_hub_messages()) == []
    # One lost, then all of it again: made whole from both, the last word counting.
    again = _hub_messages(dict(json.loads(good[1].decode("utf-8")), live=False))[1:]
    late = remote.parse(good[2:] + good[:1] + again)
    assert [r["name"] for r in late] == ["rx-m0abc", "rx-g4xyz-2"] and not late[1]["live"]
    es = remote.entries(got, ("hub.example.org", 9900), repeaters.locator_to_latlon("JO01AJ"))
    assert [e["call"] for e in es] == ["G4XYZ-2", "M0ABC"] and es[0]["km"] < 10 and es[1]["km"] is None
    assert es[0]["srt"]["url"] == "srt://hub.example.org:9900?streamid=read:rx-g4xyz-2"
    assert es[1]["srt"] is None
    assert remote.playable(es[0]) and not remote.playable(es[1]) and not remote.playable({"heading": True})
    # The box carries on with one after a restart: recognised by its address.
    ref = "5002:0:1:0:0:0:0:0:0:0:srt%3a//hub.example.org%3a9900?streamid=read%3arx-g4xyz-2:G4XYZ-2"
    found = tuning.match_playing([{"call": "X", "heading": True}] + es, ref)
    assert found["call"] == "G4XYZ-2" and found["via_srt"] and found["srt_stream"]["key"] == "rx-g4xyz-2"
    assert tuning.match_playing(es, ref.replace("xyz-2:", "xyz-22:")) is None


def test_remote_receivers_scanned():
    """Checked with the SRT streams; one missed answer keeps the list, a
    second shows none live; a new hub drops the old one's."""
    from LynxRepeaters import sync
    w = sync.SrtWatch([])
    hub = ("hub.example.org", 9900)
    assert w.follow_hub(hub) and not w.follow_hub(hub)
    rx = [{"name": "rx-g4xyz", "town": "", "locator": "", "live": True, "mhz": None, "receiving": ""}]

    def check(answer):
        w._result, w._hub_result = {}, answer
        w._check()
        return [r["live"] for r in w.receivers], w.hub_ok
    assert check((hub, rx)) == ([True], True)
    assert check((hub, None)) == ([True], True)
    assert check((hub, None)) == ([False], False)
    assert check((hub, rx)) == ([True], True)
    assert w.follow_hub(("other.example.org", 9900)) and w.receivers == []
    assert check((hub, rx)) == ([], None)                   # a late answer from the old hub
    assert w.follow_hub(None)
    assert check(None) == ([], None)
    sync.SrtWatch.instance = None


def test_dolby_choice():
    """Dolby out of the HDMI (8 Dec 2026): Automatic passes AC-3 on to a
    screen that lists it, decodes to stereo for one that doesn't, and leaves
    the box alone when there is no EDID to tell."""
    from LynxRepeaters import dolby
    receiver, monitor = _edid([1, 2, 7]), _edid([1])
    assert dolby.audio_formats(receiver) == set([1, 2, 7])
    assert dolby.choose("auto", receiver) == "passthrough"
    assert dolby.choose("auto", monitor) == "downmix"
    assert dolby.choose("auto", _edid(None)) == "downmix"      # CEA block, no audio listed: PCM at most
    assert dolby.choose("auto", None) is None
    assert dolby.choose("auto", bytes(bytearray(b"\x00\xff\xff\xff\xff\xff\xff\x00") + bytearray(120))) is None
    assert dolby.choose("downmix") == "downmix" and dolby.choose("box") is None


def test_exteplayer3_without_srt():
    """Justin's second H11S (9 Dec 2026): exteplayer3 says Protocol not found."""
    import os
    from LynxRepeaters import srt
    real = os.path.exists, os.path.isdir
    try:
        os.path.exists = lambda p: True
        os.path.isdir = lambda p: True
        del srt._ext_srt[:]
        assert srt.player_chain()[:2] == [5002, 5001]           # not yet known: as before
        assert srt.exteplayer3_has_srt(lambda: '{"FF_ERROR":{"msg":"Protocol not found","code":-1330794744}}') is False
        assert srt.player_chain() == [5001, 4097]
        del srt._ext_srt[:]
        assert srt.exteplayer3_has_srt(lambda: "") is True
        assert srt.player_chain()[:2] == [5002, 5001]
    finally:
        os.path.exists, os.path.isdir = real
        del srt._ext_srt[:]


def test_teletext_from_pmt():
    """LynxFax: the teletext PID from the stream's own PMT (stream type 0x06
    with descriptor 0x56), for players that report none (gstplayer over SRT)."""
    from LynxRepeaters import sound
    pat = _section(0x00, 1, bytearray([0x00, 0x01, 0xE1, 0x00]))
    ttx = bytearray([0x06, 0xE1, 0x03, 0xF0, 0x07, 0x56, 0x05]) + bytearray(b"eng") + bytearray([0x09, 0x00])
    aac = bytearray([0x0F, 0xE1, 0x02, 0xF0, 0x00])          # sound first, as Lynx-Tx's PMT has it
    pmt = _section(0x02, 1, bytearray([0xE1, 0x01, 0xF0, 0x00]) + bytearray([0x24, 0xE1, 0x01, 0xF0, 0x00]) + aac + ttx)
    s = sound.Scanner()
    s.feed(_psi_packet(0, pat) + _psi_packet(0x100, pmt))
    assert s.info().get("teletext") == 0x103
    assert s.info().get("teletext_page") == 0x100          # the initial page (type 1, magazine 1, 00)
    assert s.info().get("video") == "HEVC" and s.info().get("codec") == "AAC"


def test_lynxfax_decoder():
    """LynxFax: Lynx's own teletext decoder on Lynx-Tx's real output (PID
    0x103, 200 packets from a test stream, 10 Dec 2026)."""
    from LynxRepeaters import ttx
    data = open(os.path.join(os.path.dirname(__file__), "data", "lynxfax.ts"), "rb").read()
    d = ttx.Decoder(0x103)
    for i in range(0, len(data), 1316):            # as SRT delivers it
        d.feed(data[i:i + 1316])
    assert 0x100 in d.numbers() and 0x300 in d.numbers()
    p = d.page(0x100)
    assert p.links[:4] == [0x200, 0x300, 0x100, 0x100]
    text = ttx.page_text(p)
    assert "LynxFax" in text and "Logbook: stations worked" in text
    assert "LynxFax" in bytes(d.clock()).decode("ascii")                # the live header (the clock)
    cells = ttx.layout(p.rows[1])
    assert cells[1].bg == 4 and ttx.has_double(cells)              # blue band, double height
    rule = ttx.layout(p.rows[4])
    assert rule[1].mosaic == 12 and rule[1].fg == 4                # blue mosaic line, middle blocks


def test_lynxfax_layout_attributes():
    from LynxRepeaters import ttx
    row = bytearray(b"\x01Red\x1d\x07White on red\x1c\x12\x7f\x1a\x7f\x1e\x13\x0b x")
    cells = ttx.layout(row)
    assert cells[1].ch == "R" and cells[1].fg == 1 and cells[1].bg == 0
    assert cells[4].bg == 1 and cells[6].fg == 7 and cells[6].bg == 1   # new background at once
    i = 20                                                          # after \x1c black, \x12 green mosaic
    assert cells[i].mosaic == 63 and not cells[i].separated and cells[i].bg == 0
    assert cells[i + 2].mosaic == 63 and cells[i + 2].separated
    assert cells[i + 4].mosaic == 63                               # held mosaic in a control cell
    assert ttx.layout(b"#")[0].ch == u"£"                    # English: # is the pound sign


def test_lynxfax_srt_finds_its_pid(monkeypatch):
    """LynxFax over SRT: when Lynx has not yet seen teletext in the stream
    (its last read was before LynxFax went on air: GB3OO, 10 Dec 2026),
    the viewer finds the PID in the stream's own PMT and tells the bar."""
    import types
    import enigma

    def stub(name, **kw):
        m = types.ModuleType(name)
        m.__dict__.update(kw)
        monkeypatch.setitem(sys.modules, name, m)
    for k, v in (("gFont", lambda n, z: (n, z)), ("RT_HALIGN_CENTER", 1), ("RT_VALIGN_CENTER", 2),
                 ("addFont", lambda *a: None)):
        monkeypatch.setattr(enigma, k, v, raising=False)
    stub("Components")
    stub("Components.ActionMap", ActionMap=object)
    stub("Components.Sources")
    stub("Components.Sources.CanvasSource", CanvasSource=object)
    stub("Screens")
    stub("Screens.Screen", Screen=object)
    stub("LynxRepeaters.screens", _factor=lambda: 1.0, _scale=lambda x: x)
    monkeypatch.delitem(sys.modules, "LynxRepeaters.ttxview", raising=False)
    import importlib
    ttxview = importlib.import_module("LynxRepeaters.ttxview")
    monkeypatch.delitem(sys.modules, "LynxRepeaters.ttxview")
    pat = _section(0x00, 1, bytearray([0x00, 0x01, 0xE1, 0x00]))
    ttxd = bytearray([0x06, 0xE1, 0x03, 0xF0, 0x07, 0x56, 0x05]) + bytearray(b"eng") + bytearray([0x09, 0x00])
    pmt = _section(0x02, 1, bytearray([0xE1, 0x01, 0xF0, 0x00]) + bytearray([0x0F, 0xE1, 0x02, 0xF0, 0x00]) + ttxd)
    data = open(os.path.join(os.path.dirname(__file__), "data", "lynxfax.ts"), "rb").read()
    told = []
    s = ttxview.SrtSource(("hub", 8890, "read:gb3oo"), None, told.append)
    s._feed(data[:1880])                                # teletext before the PMT: not yet
    assert s.pid is None and not told
    s._feed(_psi_packet(0, pat) + _psi_packet(0x100, pmt))
    assert s.pid == 0x103 and told == [0x103]
    s._feed(data)
    assert 0x100 in s.decoder.numbers()


def test_lynxfax_flash():
    """Flash (0x08, from the next cell) and steady (0x09, at its own cell):
    the Christmas candles' flames (10 Dec 2026)."""
    from LynxRepeaters import ttx
    cells = ttx.layout(bytearray(b"\x03\x08\x7fA\x09B") + bytearray(b" " * 34))
    assert [c.flash for c in cells[:6]] == [False, False, True, True, False, False]
    assert cells[3].ch == "A" and cells[5].ch == "B"
    m = ttx.layout(bytearray(b"\x13\x08\x7f\x09\x7f") + bytearray(b" " * 35))
    assert m[2].mosaic == 63 and m[2].flash and m[4].mosaic == 63 and not m[4].flash


def test_revive_a_stalled_srt_stream():
    """A frozen SRT stream is played again by itself; a moving one, a satellite
    channel or an RTMP stream is left alone (GB3JT on a Zgemma, 13 Dec 2026)."""
    from LynxRepeaters import revive

    class Ref(object):
        def __init__(self, stype, path):
            self.type, self.path = stype, path

        def getPath(self):
            return self.path

        def toString(self):
            return "%d:%s" % (self.type, self.path)

        def getName(self):
            return "GB3JT"

    class Seek(object):
        pos = 0

        def getPlayPosition(self):
            return (0, Seek.pos)

    class Service(object):
        def seek(self):
            return Seek()

    class Nav(object):
        def __init__(self, ref):
            self.ref, self.calls = ref, []

        def getCurrentlyPlayingServiceReference(self):
            return self.ref

        def getCurrentService(self):
            return Service()

        def stopService(self):
            self.calls.append("stop")

        def playService(self, ref):
            self.calls.append("play")

    class Session(object):
        def __init__(self, ref):
            self.nav = Nav(ref)

    clock = [1000.0]
    real = revive.time.time
    revive.time.time = lambda: clock[0]
    try:
        def run(ref, moving, seconds=30):
            s = Session(ref)
            r = revive.Revive(s)
            for _ in range(seconds // 2):
                if moving:
                    Seek.pos += 90000
                r.tick()
                if r.pending is not None:
                    r._play_again()
                clock[0] += 2
            return s.nav.calls

        srt = Ref(5001, "srt%3a//watch.lynx-datv.uk%3a8890?streamid=read%3agb3jt-1")
        assert run(srt, moving=True) == []
        calls = run(srt, moving=False)
        assert calls[:2] == ["stop", "play"] and calls.count("stop") <= 2     # GAP_S apart
        assert run(Ref(5001, "rtmp://rtmp.batc.org.uk/live/gb3oo"), moving=False) == []
        assert run(Ref(1, ""), moving=False) == []
    finally:
        revive.time.time = real


def test_guide_now_note_until():
    """More than an hour left reads as the end time, not hundreds of minutes
    (a Media player clip with nothing after it: Justin, 15 Dec 2026)."""
    import time
    from LynxRepeaters import guide
    now = 1797370020                                  # Tue 21:27 UTC
    long_one = {"begin": now - 60, "duration": 334 * 60, "title": "Clip"}
    short = {"begin": now - 60, "duration": 13 * 60, "title": "Short"}
    assert guide.columns(long_one, now, time.gmtime)[2] == "now, until 03:00"
    assert guide.columns(short, now, time.gmtime)[2] == "now, 12 min left"
    assert guide.row(long_one, now, time.gmtime).endswith("(now, until 03:00)")


def test_he_aac_v2_reads_stereo():
    """HE-AAC v2's ADTS header says mono; ffmpeg decoding two channels makes it 2.0."""
    from LynxRepeaters import ppm, sound
    info = {"codec": "AAC", "channels": "1.0", "pid": 0x102}
    assert sound.decoded_fix(info, 2)["channels"] == "2.0"
    assert sound.decoded_fix(info, 1)["channels"] == "1.0"
    assert sound.decoded_fix(info, 0)["channels"] == "1.0"
    assert sound.decoded_fix({"codec": "AC3", "channels": "1.0"}, 2)["channels"] == "1.0"
    assert info["channels"] == "1.0"
    r = ppm.Reader()
    for line in ("pts_time:0.002", "lavfi.astats.1.Peak_level=-20.0", "lavfi.astats.2.Peak_level=-20.0",
                 "pts_time:0.004"):
        r.line(line)
    assert r.decoded == 2
    r.line("lavfi.astats.1.Peak_level=-20.0")
    r.line("pts_time:0.006")
    assert r.decoded == 1


def test_ffmpeg_channels_for_srt():
    """Over SRT ffmpeg's stream listing says what HE-AAC v2 decodes to."""
    from LynxRepeaters import sound
    text = ("Input #0, mpegts, from 'pipe:0':\n"
            "  Stream #0:0[0x100]: Video: hevc (Main) ([36][0][0][0] / 0x0024), yuv420p(tv), 1280x720\n"
            "  Stream #0:1[0x101]: Audio: aac (HE-AACv2) ([15][0][0][0] / 0x000F), 48000 Hz, stereo, fltp, 31 kb/s\n")
    assert sound.ffmpeg_channels(text) == 2
    assert sound.ffmpeg_channels(text.replace("stereo", "mono")) == 1
    assert sound.ffmpeg_channels(text.replace("stereo", "5.1(side)")) == 0
    assert sound.ffmpeg_channels("") == 0


def test_video_badge_720p():
    from LynxRepeaters import sound
    assert sound.video_label("HEVC", 720) == "HEVC 720p"
    assert sound.video_label("AVC", 1080) == "AVC HD"


def test_srt_sound_with_one_programme_of_another_number():
    """GB3UV: one programme, not numbered 1; the badge still gets its sound."""
    from LynxRepeaters import sync
    g = sync.SrtGuide.__new__(sync.SrtGuide)
    g.src, g.sid = ("h", 1, "gb3uv"), 1
    g.sounds = {g.src: {4: {"codec": "AAC", "channels": "2.0"}}}
    assert g.sound_info()["channels"] == "2.0"
    g.sounds = {g.src: {4: {"codec": "AAC"}, 5: {"codec": "AC3"}}}
    assert g.sound_info() == {}


def _load_screens(monkeypatch):
    """screens.py and ttxview.py against stand-ins for Enigma2's Python."""
    import importlib
    import types
    from unittest import mock
    import enigma

    class ActionMap(object):
        def __init__(self, contexts, actions, prio=0):
            self.contexts, self.actions, self.prio = contexts, actions, prio

    class Screen(dict):
        def __init__(self, session):
            self.session, self.closed = session, None
            self.onClose, self.onLayoutFinish, self.onShown, self.onHide = [], [], [], []

        def setTitle(self, title):
            pass

        def close(self, *args):
            self.closed = args

    def stub(name, **kw):
        m = mock.MagicMock()
        m.__name__ = name
        for k, v in kw.items():
            setattr(m, k, v)
        monkeypatch.setitem(sys.modules, name, m)
    for k in ("eTimer", "ePoint", "eSize", "gFont", "addFont"):
        monkeypatch.setattr(enigma, k, mock.MagicMock(), raising=False)
    monkeypatch.setattr(enigma, "getDesktop", lambda n: types.SimpleNamespace(
        size=lambda: types.SimpleNamespace(width=lambda: 1920, height=lambda: 1080)), raising=False)
    for k in ("RT_HALIGN_CENTER", "RT_VALIGN_CENTER"):
        monkeypatch.setattr(enigma, k, 0, raising=False)
    for name in ("Components", "Components.Sources", "Components.Sources.List", "Components.Sources.StaticText",
                 "Components.Sources.CanvasSource", "Components.Label", "Components.ScrollLabel", "Components.config", "Components.MultiContent",
                 "Components.Pixmap", "Screens", "Screens.ChoiceBox", "Screens.MessageBox"):
        stub(name)
    stub("Components.ActionMap", ActionMap=ActionMap)
    stub("Components.ConfigList", ConfigListScreen=type("ConfigListScreen", (object,), {}))
    stub("Screens.Screen", Screen=Screen)
    for name in ("LynxRepeaters.screens", "LynxRepeaters.ttxview"):
        monkeypatch.delitem(sys.modules, name, raising=False)
    try:
        screens = importlib.import_module("LynxRepeaters.screens")
        ttxview = importlib.import_module("LynxRepeaters.ttxview")
    finally:
        for name in ("screens", "ttxview"):
            sys.modules.pop("LynxRepeaters." + name, None)
    return screens, ttxview, ActionMap


def test_tv_key_goes_to_the_programme(monkeypatch):
    """TV (23 Dec 2026): out of LynxFax, the guide and the list, to the
    programme; from a guide opened over the list, past the list too. EXIT
    there still goes back to the list, and TV never stops a tune."""
    from unittest import mock
    import types
    screens, ttxview, ActionMap = _load_screens(monkeypatch)

    def press(screen, action, context):
        """The key as Enigma2 gives it: the lowest priority number first."""
        maps = [m for m in screen.values() if isinstance(m, ActionMap)
                and context in m.contexts and action in m.actions]
        min(maps, key=lambda m: m.prio).actions[action]()
    tv, leave = ("showTv", "InfobarActions"), ("cancel", "OkCancelActions")

    fax = ttxview.LynxFax(mock.MagicMock(), mock.MagicMock(), 0x100)
    press(fax, *tv)
    assert fax.closed == ()

    done = []
    lst = screens.RepeaterList.__new__(screens.RepeaterList)
    lst.tuner = types.SimpleNamespace(busy=False, cancel=lambda: done.append("stopped"))
    lst.stream_timer = types.SimpleNamespace(isActive=lambda: False)
    lst.watching, lst.hidden = {"call": "GB3OO"}, False
    lst._touched, lst._show = lambda: None, lambda e: done.append(e["call"])
    lst._something_playing, lst._hide_list = lambda: True, lambda: done.append("hidden")
    for key, expect in ((tv, ["GB3OO"]), (leave, [])):
        guide = screens.LynxGuide(mock.MagicMock())
        press(guide, *key)
        del done[:]
        lst._guide_closed(*guide.closed)
        assert done == expect
    del done[:]
    lst.tuner.busy = True
    lst.to_picture()
    assert done == []                       # a tune in progress carries on
    lst.tuner.busy, lst.watching = False, None
    lst.to_picture()
    assert done == ["hidden"]               # a channel Lynx does not know


# The user guide on the Portal key (23 Dec 2026)

def test_manual_reads_the_readme():
    """Every section of the real README, with no Markdown left showing."""
    import re
    from LynxRepeaters import manual
    sections = manual.load()
    names = [n for n, _b in sections]
    assert names[manual.first(sections)] == "The remote at a glance"
    for n in ("About Lynx", "The list", "The Lynx bar", "Recording to a USB stick", "5. Troubleshooting"):
        assert n in names
    assert "For developers" not in names        # web only
    for name, body in sections:
        left = re.sub(r"\\c[0-9a-f]{8}", "", body)
        for bad in ("**", "](", "```", "<!--", "![", "`", "\\", "|--"):
            assert bad not in left, (name, bad)
    remote = dict(sections)["The remote at a glance"]
    assert manual.BOLD + "Portal" + manual.PLAIN + "\n    In the list: This guide" in remote
    assert manual.load(["/nowhere"]) == []


def test_manual_markdown():
    from LynxRepeaters import manual
    got = dict(manual.parse(
        "# T\nHello\nthere [you](http://x).\n\n## Empty\n### One\n- **A:** b\n  - `**c**`\n![p](q)\n"
        "```\n# not a heading\n```\n```\ntr '\\n'\n```\nGone <!-- web only -->\n"))
    assert got["About Lynx"] == "Hello there you."
    assert "Empty" not in got
    B, P, dot = manual.BOLD, manual.PLAIN, u"\u2022"
    assert got["One"].split("\n\n") == [
        dot + " " + B + "A:" + P + " b", "    " + dot + " **c**", "    # not a heading",
        "    (A long command: copy it from the guide on GitHub.)"]


def test_portal_key(monkeypatch):
    """Portal, by any of its names, opens the guide and closes it again; TV
    goes past the list to the programme; a missing copy says so."""
    from unittest import mock
    screens, _ttxview, ActionMap = _load_screens(monkeypatch)
    opened = []
    keys = screens._portal_actions(lambda: opened.append(1))
    for action in ("showWWW", "mark", "contextMenu"):
        keys.actions[action]()
    assert len(opened) == 3 and keys.prio < 0

    lst = screens.RepeaterList.__new__(screens.RepeaterList)
    lst.session, lst.idle_timer = mock.MagicMock(), mock.MagicMock()
    lst.user_guide()
    lst.session.openWithCallback.assert_called_with(lst._guide_closed, screens.LynxManual)

    g = screens.LynxManual(mock.MagicMock())
    g["list"].getIndex = lambda: 1
    g.fill()
    g["text"].setText.assert_called_with(g.sections[1][1])
    g["portal"].actions["showWWW"]()
    assert g.closed == ()
    g["tv"].actions["showTv"]()
    assert g.closed == (True,)
    g.sections = []
    g.fill()
    assert "missing" in str(g["text"].setText.call_args)


# Recording to a USB stick (23 Dec 2026)

MOUNTS = """/dev/root / ext4 rw,relatime 0 0
tmpfs /media tmpfs rw 0 0
/dev/mmcblk0p9 /media/mmc ext4 rw 0 0
/dev/sda1 /media/usb vfat rw,relatime 0 0
/dev/sdb1 /media/My\\040Stick ext4 ro 0 0
nas:/tv /media/net nfs rw 0 0
"""


def test_record_stick_from_a_mac():
    """Its small EFI partition is mounted and looks full; the main one is not."""
    import pytest
    from LynxRepeaters import recorder as rec
    parts = """major minor  #blocks  name

 179        0    7634944 mmcblk0
   8        0   62500000 sda
   8        1     204800 sda1
   8        2   62290000 sda2
"""
    mounts = "/dev/root / ext4 rw 0 0\n/dev/sda1 /media/usb vfat rw 0 0\n"
    shut = rec.unopened(parts, mounts)
    assert shut == [("/dev/sda2", 62290000 * 1024)]
    with pytest.raises(rec.Problem, match="small part.*209 MB.*main part .63.8 GB"):
        rec.choose(rec.disks(mounts), free=lambda p: 2e8, total=lambda p: 209e6, shut=shut)
    assert rec.unopened(parts, mounts + "/dev/sda2 /media/usb2 ext4 rw 0 0\n") == []
    assert "cannot open" in rec.no_disk_text(rec.unopened(parts, "/dev/root / ext4 rw 0 0\n"))
    assert rec.no_disk_text(rec.unopened("", "")) == rec.NO_DISK


def test_record_where():
    import pytest
    from LynxRepeaters import recorder as rec
    d = rec.disks(MOUNTS, "/media/net/movie")
    assert [x["path"] for x in d] == ["/media/usb", "/media/My Stick"]      # never the box's own flash
    assert rec.choose(d, free=lambda p: 8e9)["folder"] == "/media/usb/movie"
    with pytest.raises(rec.Problem, match="cannot be written"):
        rec.choose(d[1:], free=lambda p: 8e9)
    with pytest.raises(rec.Problem, match="/media/usb is full: 100 MB free of 32.0 GB"):
        rec.choose(d[:1], free=lambda p: 1e8, total=lambda p: 32e9)
    with pytest.raises(rec.Problem, match="too small"):
        rec.choose(d[:1], free=lambda p: 1e8, total=lambda p: 2e8)
    with pytest.raises(rec.Problem, match="No USB disk drive"):
        rec.choose(rec.disks("/dev/root / ext4 rw 0 0", "/hdd/movie"))
    none = "\n".join(l for l in MOUNTS.splitlines() if "/dev/sd" not in l)
    assert [x["path"] for x in rec.disks(none, "/media/net/movie")] == ["/media/net"]
    assert rec.disks(none, "/media/mmc/movie") == []
    name = rec.file_name("GB3OO/P", u"Net: 7\u20448?", 0)
    assert name.endswith(".ts") and not set(name) & set('/:?*"<>|')


class FakeJob(object):
    def __init__(self, on_air=False, size=1000):
        self.on_air, self.size, self.failed, self.stopped = on_air, size, None, 0
        self.copies = []

    def copy(self):
        self.copies.append(FakeJob(self.on_air, 10))
        return self.copies[-1]

    def start(self, path, name, description, when):
        self.path, self.name = path, name
        with open(path, "wb") as f:
            f.truncate(self.size)

    def stop(self):
        self.stopped += 1

    def events(self):
        return []


def _recorder(tmp_path, monkeypatch, size=1000, fs="ext4"):
    from LynxRepeaters import recorder as rec
    r, now, job, said, room = rec.Recorder(), [1000.0], FakeJob(size=size), [], [9e9]
    r.clock, r.told = (lambda: now[0]), said.append
    monkeypatch.setattr(rec, "free_bytes", lambda p: room[0])
    disk = {"dev": "test", "path": str(tmp_path), "fs": fs, "ro": False, "folder": str(tmp_path / "movie")}
    r.start(job, {"call": "GB3OO", "box_khz": 1}, "The Net", "GB3OO", disk)
    return r, now, job, said, room


def test_record_ends_by_itself(tmp_path, monkeypatch):
    # Full
    r, now, job, said, room = _recorder(tmp_path, monkeypatch)
    now[0] += 65
    r.tick()
    assert r.active and not said
    room[0] = 5e7
    r.tick()
    assert not r.active and job.stopped == 1 and "full" in said[0] and "0:01:05" in said[0]
    # Nothing arrives: no empty file left
    r, now, job, said, room = _recorder(tmp_path, monkeypatch, size=0)
    now[0] += 30
    r.tick()
    assert not r.active and "Nothing arrived" in said[0] and not os.path.exists(job.path)
    # The file not there yet is not a stick pulled out
    r, now, job, said, room = _recorder(tmp_path, monkeypatch)
    os.remove(job.path)
    r.tick()
    assert r.active and not said
    # The stick pulled out
    r, now, job, said, room = _recorder(tmp_path, monkeypatch)
    r.tick()
    os.remove(job.path)
    r.tick()
    assert not r.active and "has gone" in said[0]
    # A long silence: kept
    r, now, job, said, room = _recorder(tmp_path, monkeypatch)
    r.tick()
    now[0] += 500
    r.tick()
    assert r.active
    now[0] += 200
    r.tick()
    assert not r.active and "No signal" in said[0] and os.path.exists(job.path)


def test_record_past_4_gb_on_a_fat_stick(tmp_path, monkeypatch):
    r, now, job, said, room = _recorder(tmp_path, monkeypatch, size=3950000000, fs="vfat")
    r.tick()
    second = job.copies[0]
    assert r.active and job.stopped == 1 and r.job is second and "part 2" in second.path
    assert r.stop()[1] == 3950000010
    from LynxRepeaters import recorder as rec
    assert len(rec.recordings([str(tmp_path / "movie")])) == 2
    rec.delete(second.path)
    assert len(rec.recordings([str(tmp_path / "movie")])) == 1


def test_record_srt_bytes_as_sent(tmp_path):
    """Every byte, through a drop and a reconnection, and its .meta."""
    from LynxRepeaters import recorder as rec
    calls, sent = [], []

    def read(sp, seconds, feed, enough):
        calls.append(sp)
        for n in range(300):
            data = bytes(bytearray([0x47, n % 256])) * 658
            sent.append(data)
            feed(data)
        if len(calls) == 2:
            job.stopping.set()
        return True
    job = rec.SrtJob(("h", 1, "gb3oo"), read)
    was, rec.RETRY_S = rec.RETRY_S, 0.01
    try:
        path = str(tmp_path / "x.ts")
        job.start(path, u"GB3OO: Caf\u00e9", "SRT", 1700000000)
        job.thread.join(5)
    finally:
        rec.RETRY_S = was
    with open(path, "rb") as f:
        assert f.read() == b"".join(sent) and len(calls) == 2 and not job.failed
    got = rec.recordings([str(tmp_path)])[0]
    assert got["name"] == u"GB3OO: Caf\u00e9" and got["when"] == 1700000000


def _meta(path, name):
    with open(path + ".meta", "wb") as f:
        f.write(("1:0:19:1:2:3:4:0:0:0:\n%s\nabout\n1700000000\ntag\nlast" % name).encode("utf-8"))


def _meta_lines(path):
    with open(path + ".meta", "rb") as f:
        return f.read().decode("utf-8").split("\n")


def test_record_label_from_the_callsigns(tmp_path, monkeypatch):
    """The stations heard, in order and once each; Enigma2's other lines kept."""
    from LynxRepeaters import guide
    r, now, job, said, room = _recorder(tmp_path, monkeypatch)
    _meta(job.path, job.name)
    slot = guide.event(1, 0, 7200, "Test Card")
    dave = guide.event(2, 1000, 200, "G4ABC Dave", "Live on GB3OO")
    zoe = guide.event(3, 1100, 300, u"G8YTZ Zo\u00eb", "Live on GB3OO")
    r.note([slot])
    r.note([guide.event(9, 990, 60, "Baddesley Clinton")])      # a carousel still
    r.note([slot, dave])
    now[0] = 1150.0
    r.note([slot, dave, zoe])                                   # Dave's not yet ended in the guide
    r.note([slot, zoe])
    r.stop()
    assert _meta_lines(job.path) == ["1:0:19:1:2:3:4:0:0:0:", u"GB3OO: G4ABC Dave, G8YTZ Zo\u00eb",
                                     "about", "1700000000", "tag", "last"]
    # No station: the Media player's tracks, a short one too
    r, now, job, said, room = _recorder(tmp_path, monkeypatch)
    _meta(job.path, job.name)
    r.note([guide.event(4, 900, 200, "Song One", "From the media player, 3 min, repeating")])
    r.stop()
    assert _meta_lines(job.path)[1] == "GB3OO: Song One"
    # Nothing in the guide: as it began. No .meta (the stick gone): no fuss
    r, now, job, said, room = _recorder(tmp_path, monkeypatch)
    _meta(job.path, job.name)
    r.stop()
    assert _meta_lines(job.path)[1] == "GB3OO: The Net"
    r, now, job, said, room = _recorder(tmp_path, monkeypatch)
    os.remove(job.path + ".meta")
    r.note([dave])
    assert r.stop() and not [n for n in os.listdir(str(tmp_path / "movie")) if n.endswith(".new")]


def test_record_label_by_part(tmp_path, monkeypatch):
    from LynxRepeaters import guide
    r, now, job, said, room = _recorder(tmp_path, monkeypatch, size=3950000000, fs="vfat")
    _meta(job.path, job.name)
    r.note([guide.event(2, 900, 300, "G4ABC Dave", "Live on GB3OO")])
    r.tick()
    second = job.copies[0]
    assert _meta_lines(job.path)[1] == "GB3OO: G4ABC Dave"
    _meta(second.path, second.name)
    r.note([guide.event(3, 950, 300, "G8YTZ Justin", "Live on GB3OO")])
    r.stop()
    assert _meta_lines(second.path)[1] == "GB3OO: G8YTZ Justin (part 2)"
    assert _meta_lines(job.path)[1] == "GB3OO: G4ABC Dave"


def test_record_label_length():
    from LynxRepeaters import recorder as rec
    names = ["G%dABC Christopher" % i for i in range(9)]
    text = rec.names_text(names)
    assert text == "G0ABC Christopher, G1ABC Christopher, G2ABC Christopher and 6 more"
    assert rec.names_text(["x" * 90]).endswith("...")


def test_record_srt_hears_the_callsign():
    """Out of the bytes being saved, for its own programme only."""
    from LynxRepeaters import recorder as rec
    job = rec.SrtJob(("h", 1, "gb3jt"), programme=1)
    now = int(time.time())
    filler = b"\x47\x01\x01\x10" + b"\x00" * 184
    two = b"".join(_ts_packets(_eit_section(2, [(5, now - 60, 600, b"Still")], 0x4E)))
    job._look(filler * 3 + two + filler)
    assert job.events() == []
    one = b"".join(_ts_packets(_eit_section(1, [(6, now - 60, 600, b"G8YTZ Justin")], 0x4E)))
    job._look(filler + one)
    assert [e["title"] for e in job.events()] == ["G8YTZ Justin"]
    assert job.copy().programme == 1


def test_record_keys(monkeypatch):
    """RECORD starts; RECORD again asks; STOP stops; TV never does. On one
    tuner, another repeater on air asks first, the same one needs no scan,
    and a stream leaves the recording running."""
    import types
    from unittest import mock
    screens, _ttx, ActionMap = _load_screens(monkeypatch)
    rec = screens.recorder.Recorder()
    monkeypatch.setattr(screens.recorder, "_the", [rec])
    monkeypatch.setattr(screens.recorder, "read_mounts", lambda: MOUNTS)
    monkeypatch.setattr(screens.recorder, "free_bytes", lambda p: 9e9)
    monkeypatch.setattr(screens, "_look_after_recording", lambda s: None)
    monkeypatch.setattr(screens, "stop_stray_meters", lambda: None)
    started, asked, shown, tuned = [], [], [], []

    def start(job, entry, title, description, disk):
        rec.job, rec.entry, rec.began = job, entry, time.time()
        started.append((type(job).__name__, entry["call"], disk["folder"]))
    monkeypatch.setattr(rec, "start", start)

    def stop():
        rec.job = None
        return 60, 10 ** 8
    monkeypatch.setattr(rec, "stop", stop)

    oo = {"call": "GB3OO", "box_khz": 11054000, "output": {"freq_mhz": 1304}, "locked_sr_ks": 2000}
    hv = {"call": "GB3HV", "box_khz": 11058000, "output": {"freq_mhz": 1308},
          "stream": {"url": "rtmp://rtmp.batc.org.uk/live/gb3hv", "key": "gb3hv"}}
    lst = screens.RepeaterList.__new__(screens.RepeaterList)
    timer = types.SimpleNamespace(isActive=lambda: False, stop=lambda: None, start=lambda *a: None)
    lst.tuner = types.SimpleNamespace(busy=False, tune=lambda e, v, h: tuned.append(e["call"]))
    lst.stream_timer = lst.back_timer = lst.diag_timer = lst.idle_timer = timer
    lst.bar, lst.watching, lst.chat, lst.hidden = None, oo, mock.MagicMock(), False
    lst.session = mock.MagicMock()
    lst.session.nav.RecordTimer.isRecording.return_value = False
    lst.session.nav.getCurrentlyPlayingServiceReference.return_value.toString.return_value = "1:0:1:1:1:1:1:0:0:0:"
    lst.session.openWithCallback = lambda cb, *a, **k: asked.append(cb)
    lst._touched, lst._show = lambda: None, lambda e: shown.append(e["call"])
    lst.update({"status": mock.MagicMock(), "key_red": mock.MagicMock()})

    m = screens._record_actions(lst.record, lst.stop_recording, None)
    assert "showTv" not in m.actions and "timeshiftStop" not in m.actions
    # No stick: each key says so (Justin, 23 Dec 2026), none is silent
    said = []
    lst._tell = lambda text, timeout=5: said.append(text)
    monkeypatch.setattr(screens.recorder, "read_mounts", lambda: "/dev/root / ext4 rw 0 0")
    m.actions["instantRecord"]()
    m.actions["stop"]()
    lst.recordings()
    assert len(said) == 3 and all(t.startswith("No USB disk drive installed") for t in said) and not started
    monkeypatch.setattr(screens.recorder, "read_mounts", lambda: MOUNTS)
    m.actions["instantRecord"]()
    assert started == [("AirJob", "GB3OO", "/media/usb/movie")]
    m.actions["instantRecord"]()
    asked.pop()(False)
    assert rec.active and len(started) == 1
    lst.watch(entry=oo)                              # its picture, no scan
    assert shown == ["GB3OO"] and not tuned
    lst.watch(entry=hv)
    asked.pop()(False)
    assert rec.active and not tuned
    lst.watch(entry=hv)
    asked.pop()(True)
    assert not rec.active and tuned == ["GB3HV"]
    lst.watching, lst.stream_play = dict(hv, via_stream=True), hv["stream"]
    lst.record()
    assert started[-1][:2] == ("FfmpegJob", "GB3HV")
    lst.watch(entry=oo)                              # a stream's recording does not hold the tuner
    assert tuned[-1] == "GB3OO" and rec.active and not asked
    m.actions["stop"]()
    assert not rec.active


def test_playing_a_recording_stays_in_lynx(tmp_path, monkeypatch):
    """The box's player in the Lynx bar's clothes: details, position, and no
    key into the box's own menus; FILE LIST goes back to Lynx's recordings."""
    import types
    from unittest import mock
    screens, _ttx, ActionMap = _load_screens(monkeypatch)

    class Widget(object):
        def __init__(self, text=""):
            self.text, self.on, self.value = text, True, None

        def setText(self, t):
            self.text = t

        def setValue(self, v):
            self.value = v

        def show(self):
            self.on = True

        def hide(self):
            self.on = False
    monkeypatch.setattr(screens, "Label", Widget)

    class MoviePlayer(dict):
        SEEK_STATE_PLAY = (0, 0, 0, ">")

        def __init__(self, session, service, fromMovieSelection=True):
            self.session, self.onPlayStateChanged, self.onLayoutFinish, self.onClose = session, [], [], []
            self.seekstate, self.shown, self.execing, self.skipToggleShow = self.SEEK_STATE_PLAY, True, True, False
            self.left, self.hideTimer = None, mock.MagicMock()
            for n in ("ButtonSetupButtonActions", "MenuActions", "SeekActions"):
                self[n] = mock.MagicMock()

        def doShow(self):
            self.shown = True

        def show(self):
            self.shown = True

        def hide(self):
            self.shown = False

        def leavePlayer(self):
            self.handleLeave("ask")

        def close(self, *a):
            self.left = a
    for name, kw in (("Screens.InfoBar", {"MoviePlayer": MoviePlayer}), ("Components.ProgressBar", {"ProgressBar": Widget})):
        m = types.ModuleType(name)
        for k, v in kw.items():
            setattr(m, k, v)
        monkeypatch.setitem(sys.modules, name, m)

    path = str(tmp_path / "a.ts")
    with open(path, "wb") as f:
        f.write(b"\x47" + b"\0" * 187)
    screens.recorder.write_meta(path, u"GB3OO: Sunday net", u"GB3OO, 1304 MHz", 1797000000)
    session = mock.MagicMock()
    seek = session.nav.getCurrentService.return_value.seek.return_value
    seek.getPlayPosition.return_value, seek.getLength.return_value = (0, 90000 * 65), (0, 90000 * 650)
    session.nav.getCurrentService.return_value.info.return_value.getInfo.return_value = 1080
    p = screens._player()(session, None, screens.recorder.details(path))
    assert (p["call"].text, p["where"].text) == ("GB3OO", "Sunday net")
    assert "1304 MHz" in p["tech"].text and "STOP" in p["hint"].text
    p["ButtonSetupButtonActions"].setEnabled.assert_called_with(False)
    p["MenuActions"].setEnabled.assert_called_with(False)
    assert not p["SeekActions"].setEnabled.called
    p._begin()
    p.scan = mock.MagicMock()
    p.scan.info.return_value = {"codec": "AC3", "channels": "5.1", "video": "HEVC"}
    p._tick()
    assert p["position"].text == "0:01:05 / 0:10:50" and p["progress"].value == 10
    assert p["snd_badge"].text == "AC3 5.1" and p["snd_badge"].on and p["vid_badge"].text.startswith("HEVC")
    p.OkPressed()
    assert not p.shown
    p.seekstate = (0, 4, 0, ">> 4x")
    p._state(p.seekstate)
    assert p.shown and p["play_badge"].text == ">> 4x"
    # It came up by itself, so it goes again a few seconds after play resumes
    p.pop_until = 0
    p._tick()
    assert p.shown and p.pop_until > 0
    p.seekstate = p.SEEK_STATE_PLAY
    p._tick()
    assert p.shown
    p.pop_until = 0
    p._tick()
    assert not p.shown
    # Brought up with OK it stays, whatever the box's own timer says
    p.OkPressed()
    p.startHideTimer()
    p.doTimerHide()
    p._tick()
    assert p.shown and p.pop_until is None and p.hideTimer.stop.called and not p.hideTimer.start.called
    p.hide()
    p["lynx_keys"].actions["showMenu"]()
    assert p.shown and p.left is None
    p.leavePlayerOnExit()
    assert p.left == (False,)
    p.showMovies()
    assert p.left == (True,)
    # Back in Lynx: FILE LIST opens the recordings, anything else the live picture
    lst = screens.RepeaterList.__new__(screens.RepeaterList)
    did = []
    lst.bar, lst.playing_back = None, True
    lst._child_closed = lst.show = lst._touched = lambda: None
    lst.to_picture, lst.recordings = lambda: did.append("live"), lambda: did.append("files")
    lst._played(False)
    lst._played(True)
    lst._played()
    assert did == ["live", "files", "live"]


def test_recording_sample_starts_on_a_packet(tmp_path):
    from LynxRepeaters import recorder as rec
    path = str(tmp_path / "a.ts")
    with open(path, "wb") as f:
        f.write(b"junk" + (b"\x47" + b"\1" * 187) * 100)
    for part in (0, 0.5, 1):
        d = rec.sample(path, part, 188 * 10)
        assert d[:1] == b"\x47" and d[188:189] == b"\x47" and len(d) >= 188 * 9



def test_tuner_check_reads_and_describes():
    import ctypes
    import importlib.util
    path = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tools", "tuner_check.py")
    spec = importlib.util.spec_from_file_location("tuner_check", path)
    t = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(t)
    # As linux/dvb/frontend.h lays them out (the union starts at 16, the statistics are packed)
    assert t.Property.u.offset == 16 and ctypes.sizeof(t._Stats) == 37
    assert ctypes.sizeof(t.Property) == (76 if ctypes.sizeof(ctypes.c_void_p) == 8 else 72)
    r = dict(status=0, khz=1322000, sr=2000000, system=6, strength=56 * 656, dbm=None, cnr=None)
    assert t.describe(r) == ("1322.000 MHz, 2000 kS/s, DVB-S2, no lock, "
                             "level about -65 dBm (strength 36736 of 65535)")
    r.update(status=0x1F, cnr=18600)
    assert "LOCKED" in t.describe(r) and t.describe(r).endswith("MER 18.6 dB")
    assert t.describe(None).startswith("asleep")
    # Nobody holds the tuner: what it was last given is not a tune
    idle = "idle, nothing is tuning (last given 1322.000 MHz, 2000 kS/s, DVB-S2)"
    assert t.describe(r, used=False) == idle
    r.update(status=0, strength=None, cnr=None, why="EAGAIN")
    assert t.describe(r) == idle
    assert t.describe(dict(r, why="ERANGE")).endswith("no lock, level not given (ERANGE)")
