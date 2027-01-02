"""The status line that says what is in sight near the airport (F150)."""
import json
import datetime as dt
import random
from types import SimpleNamespace as NS

import pygame
import pytest

import main as main_mod
from breakout import Lookout, Sky, lights_length_ft, parse_range
from datasrc import wx
from navdata.model import Airport, NavDatabase, Runway
from navmath import Point, destination
from render import WIN_H, WIN_W, Renderer
from test_render import _bare_world, _scene, db  # noqa: F401

THR = Point(40.0, -76.0)
FT = 1 / 6076.115


def airport(ils=1, lights=None):
    far = destination(THR, 90.0, 6000 * FT)
    apt = Airport("KTST", THR, elev_ft=500)
    apt.runways["RW09"] = Runway("RW09", THR, 90.0, length_ft=6000, width_ft=150, ils_category=ils)
    apt.runways["RW27"] = Runway("RW27", far, 270.0, length_ft=6000, width_ft=150)
    apt.approach_lights = lights or {}
    return apt


def out(nm):
    """On the final for runway 09, this far from its threshold."""
    return destination(THR, 270.0, nm)


def sky(ceiling, vis):
    return [Sky("KTST", THR, 500.0, ceiling, vis)]


def look(lk, nm, agl, apt, reports=(), heading=90.0, runway="RW09"):
    lk.update(out(nm), 500.0 + agl, heading, apt, runway, reports)
    return lk.state


def test_an_ils_to_minimums_goes_from_cloud_to_lights_to_runway():
    lk, apt, r = Lookout(), airport(), sky(600, 0.5)
    seen = []
    for i in range(400):                                   # down a 3 degree glidepath from 4 nm
        nm = 4.0 - i * 0.01
        seen.append((look(lk, nm, 50 + nm * 318, apt, r), 50 + nm * 318))
    order = [s for i, (s, _) in enumerate(seen) if not i or seen[i - 1][0] != s]
    assert order == ["cloud", "clear", "lights", "runway"]
    at = {s: agl for s, agl in reversed(seen)}             # height where each began
    assert at["clear"] == pytest.approx(580, abs=5)
    assert 200 < at["lights"] < 330                        # the lights show before the 200 ft decision height, the runway after it
    assert at["runway"] < 200


def test_what_the_line_says():
    lk, apt = Lookout(), airport()
    look(lk, 3, 1000, apt, sky(800, 2.5))
    assert (lk.text, lk.weather) == ("IN CLOUD", "KTST CEILING 800 VIS 2 1/2")
    look(lk, 3, 700, apt, sky(800, 2.5))
    assert lk.text == "BROKEN OUT, RUNWAY 09 NOT IN SIGHT"
    look(lk, 1, 400, apt, sky(800, 2.5))
    assert lk.text == "RUNWAY 09 IN SIGHT"
    look(lk, 1, 400, apt, sky(800, 2.5), runway="")
    assert lk.text == "RUNWAY IN SIGHT"
    look(lk, 12, 3000, apt, sky(None, 10.0))
    assert (lk.text, lk.weather) == ("RUNWAY 09 NOT IN SIGHT", "KTST NO CEILING VIS 10")
    look(lk, 12, 3000, apt)
    assert lk.text == "NO METAR NEAR KTST"
    look(lk, 16, 3000, apt, sky(None, 10.0))
    assert lk.text == lk.weather == ""


def test_the_runway_behind_is_not_in_sight():
    lk, apt = Lookout(), airport()
    east = destination(THR, 90.0, 2.0)
    lk.update(east, 1000.0, 90.0, apt, "RW09", sky(None, 10.0))
    assert lk.state == "clear"
    lk.update(east, 1000.0, 270.0, apt, "RW09", sky(None, 10.0))
    assert lk.state == "runway"


def test_a_ragged_base_does_not_flicker():
    lk, apt = Lookout(), airport()
    assert [look(lk, 3, a, apt, sky(800, 1.0)) for a in (820, 790, 775, 790, 810, 825)] == ["cloud", "cloud", "clear", "clear", "clear", "cloud"]


def test_the_ceiling_is_measured_from_the_station_that_reports_it():
    lk, apt = Lookout(), airport()
    hill = [Sky("KHIL", destination(THR, 0.0, 10.0), 900.0, 300, 3.0)]
    assert look(lk, 2, 750, apt, hill) == "cloud" and lk.weather == "KHIL CEILING 700 VIS 3"
    far = [Sky("KFAR", destination(THR, 0.0, 40.0), 900.0, 300, 3.0)]
    assert look(lk, 2, 750, apt, far) == "no weather"


def test_set_by_hand_wins_over_the_metar_and_a_range_is_kept_secret():
    apt = airport()
    lk = Lookout((400, 400), None)
    assert look(lk, 3, 500, apt, sky(None, 2.0)) == "cloud" and lk.weather == "KTST CEILING 400 VIS 2"
    lk = Lookout((200, 600), (0.5, 2), random.Random(1))
    first = lk.ceiling_ft, lk.visibility_sm
    look(lk, 3, 1000, apt)
    assert lk.state == "cloud" and lk.weather == "" and 200 <= first[0] <= 600 and 0.5 <= first[1] <= 2
    look(lk, 2.9, 900, apt)
    assert (lk.ceiling_ft, lk.visibility_sm) == first
    look(lk, 10, 2000, apt)                                # put back to fly it again
    assert (lk.ceiling_ft, lk.visibility_sm) != first


def test_approach_lights_come_from_nasr_and_else_from_the_ils():
    apt = airport()
    assert [lights_length_ft(apt, r) for r in apt.runways.values()] == [2400, 0]
    apt = airport(lights={"09": "", "27": "MALSF"})
    assert [lights_length_ft(apt, r) for r in apt.runways.values()] == [0, 1400]


def test_nasr_runway_ends(tmp_path):
    from navdata.nasr import merge_runways
    d = NavDatabase(source="test")
    d.add_airport(airport())
    (tmp_path / "APT_BASE.csv").write_text('"ARPT_ID","ICAO_ID"\n"TST","KTST"\n')
    (tmp_path / "APT_RWY.csv").write_text('"ARPT_ID","RWY_ID","SURFACE_TYPE_CODE","RWY_LGT_CODE"\n"TST","09/27","ASPH","HIGH"\n')
    merge_runways(d, tmp_path)
    assert d.airport("KTST").approach_lights == {}         # a cycle downloaded before the file was kept
    (tmp_path / "APT_RWY_END.csv").write_text('"ARPT_ID","RWY_ID","RWY_END_ID","APCH_LGT_SYSTEM_CODE"\n"TST","09/27","09","MALSR"\n"TST","09/27","27",""\n')
    merge_runways(d, tmp_path)
    assert d.airport("KTST").approach_lights == {"09": "MALSR", "27": ""}


@pytest.mark.parametrize("raw, ceiling, vis", [
    ("METAR KMRB 310253Z 00000KT 1 1/2SM BR FEW002 BKN008 OVC012 01/M04 A3017 RMK CIG 004V010", 800, 1.5),
    ("METAR KMRB 310253Z 00000KT M1/4SM FG VV001 01/01 A3017", 100, 0.25),
    ("METAR KMRB 310253Z AUTO 27010KT 10SM CLR 01/M04 A3017", None, 10),
    ("METAR KMRB 310253Z AUTO 01/M04 A3017", None, None)])
def test_reading_a_metar(raw, ceiling, vis):
    assert (wx.ceiling_ft(raw), wx.visibility_sm(raw)) == (ceiling, vis)


def test_ranges():
    assert parse_range("", "x") is None and parse_range(300, "x") == (300, 300)
    assert parse_range("1/2-2", "x") == (0.5, 2) and parse_range("200-600", "x") == (200, 600)
    for bad in ("600-200", "low", "1/0", "-5"):
        with pytest.raises(ValueError):
            parse_range(bad, "x")
    cfg = main_mod.parse_args(["--ceiling", "200-600", "--visibility", "1/2"])
    assert cfg.ceiling == (200, 600) and cfg.visibility == (0.5, 0.5)


def test_in_flight_from_the_cached_metar(db, tmp_path, monkeypatch):  # noqa: F811
    db.add_airport(airport())
    d = wx.wx_dir(tmp_path) / "metar"
    d.mkdir(parents=True)
    (d / "KTST_latest.json").write_text(json.dumps({
        "fetched_at": dt.datetime.now(dt.timezone.utc).isoformat(),
        "stations": [{"station": "KTST", "raw": "METAR KTST 010000Z 09005KT 1SM OVC004 01/01 A2992", "altim_inhg": None}]}))
    real = main_mod._cached_skies
    monkeypatch.setattr(main_mod, "_cached_skies", lambda d: real(d, tmp_path))
    monkeypatch.setattr(main_mod, "_cached_pressures", lambda d: [])
    w = _bare_world(db)
    w.tick(0.1)                                            # a bare world has no lookout
    w.lookout = Lookout()
    w.gns.load_flight_plan(["ALFA", "KTST"])
    w.sim = main_mod.simmod.SimModel(pos=out(3.0), heading_deg=90.0, altitude_ft=1500.0, tas_kt=100.0)
    w.tick(0.1)
    assert (w.lookout.text, w.lookout.weather) == ("IN CLOUD", "KTST CEILING 400 VIS 1")


def test_the_landing_target(db):  # noqa: F811
    from gns530 import Gns530
    db.add_airport(airport())
    g = Gns530(db)
    assert g.landing_target() == (None, "")
    g.load_flight_plan(["ALFA", "KTST"])
    assert g.landing_target()[0].ident == "KTST"
    g._approach_active, g._proc_airport = True, "KTST"
    from dataclasses import replace
    for proc, rwy in (("I09", "RW09"), ("R27-Z", "RW27"), ("H09LZ", ""), ("VOR-A", "")):
        g.fpl.waypoints[0] = replace(g.fpl.waypoints[0], proc_kind="approach", proc_ident=proc)
        assert g.landing_target()[1] == rwy


def test_the_line_is_drawn_and_moves_below_a_full_bar(db):  # noqa: F811
    pygame.init()
    surf = pygame.display.set_mode((WIN_W, WIN_H))
    r = Renderer(surf)
    sc = _scene(db)
    r.draw(sc)
    plain = pygame.surfarray.array2d(surf).copy()
    sc.lookout = NS(text="APPROACH LIGHTS IN SIGHT", weather="KTST CEILING 400 VIS 1", state="lights")
    r.draw(sc)
    lit = pygame.surfarray.array2d(surf).copy()
    changed = (plain != lit).any(axis=0)
    assert changed[:24].any() and not changed[24:].any()
    sc.nav = main_mod.replace(sc.nav, annunciators=tuple(f"ANNUNCIATOR {i}" for i in range(6)))
    sc.lookout.text = ""
    r.draw(sc)
    plain = pygame.surfarray.array2d(surf).copy()
    sc.lookout.text = "APPROACH LIGHTS IN SIGHT"
    r.draw(sc)
    changed = (plain != pygame.surfarray.array2d(surf)).any(axis=0)
    assert changed[25:46].any() and not changed[:24].any()


def test_the_planner_offers_and_checks_them():
    from batc import launch
    from batc.route import PlanError
    args = launch.arguments({"ceiling": "200-600", "visibility": "1/2"})
    assert args[args.index("--ceiling") + 1] == "200-600" and args[args.index("--visibility") + 1] == "1/2"
    assert "--ceiling" not in launch.arguments({})
    for bad in ({"ceiling": "600-200"}, {"ceiling": "low"}, {"visibility": "2-1/2"}):
        with pytest.raises(PlanError):
            launch.clean(bad)
