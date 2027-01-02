"""Flying the loaded approach again from near its start (F153)."""
from types import SimpleNamespace as NS

import pygame
import pytest

import main as main_mod
import navdata
import restart
from autopilot import Lat, Vert
from navdata.model import Airport, LegType, NavDatabase, Procedure, ProcedureLeg, Runway, Waypoint
from navmath import Point, angle_diff, cross_track_nm, destination, great_circle_nm, initial_bearing

THR = Point(40.0, -76.0)
FAF = destination(THR, 270.0, 5.0)
IAF = destination(THR, 270.0, 13.0)


@pytest.fixture
def db(monkeypatch):
    d = NavDatabase()
    apt = Airport("KTST", THR, elev_ft=500)
    apt.runways["RW09"] = Runway("RW09", THR, 90.0, length_ft=6000.0, width_ft=150.0)
    d.add_airport(apt)
    for ident, pos in (("START", destination(THR, 250.0, 60.0)), ("IAFIX", IAF), ("FAFIX", FAF), ("MISSD", destination(THR, 90.0, 12.0))):
        d.add_waypoint(Waypoint(ident, pos))
    L = ProcedureLeg
    d.add_procedure(Procedure("KTST", "R09", "approach", "R", {
        "IAFIX": (L(10, LegType.IF, fix_ident="IAFIX", is_iaf=True, alt_desc="+", alt1_ft=4000),
                  L(20, LegType.TF, fix_ident="FAFIX", alt1_ft=2600)),
        "": (L(10, LegType.IF, fix_ident="FAFIX", is_faf=True, alt1_ft=2600),
             L(20, LegType.TF, fix_ident="RW09", is_map=True),
             L(30, LegType.DF, fix_ident="MISSD"))}))
    monkeypatch.setattr(navdata, "load", lambda *a, **k: d)
    monkeypatch.setattr(main_mod, "_cached_pressures", lambda db: [])
    monkeypatch.setattr(main_mod, "_local_magvar", lambda db, pos: -10.0)
    return d


def world(*extra, approach="KTST R09 IAFIX"):
    w = main_mod.World(main_mod.parse_args(["--no-device", "--plan", "START KTST", *(["--approach", approach] if approach else []), *extra]))
    w._tops = NS(elevation_ft=lambda p: 400.0)
    w.ground = None
    w.tick(.1)
    return w


def fly(w, seconds, until=lambda f: False):
    for _ in range(int(seconds / .25)):
        f = w.tick(.25)
        if until(f):
            break
    return f


def test_before_the_initial_approach_fix_in_line_with_the_first_leg(db):
    w = world()
    assert w.restart("iaf")
    own = w.sim.state
    assert great_circle_nm(own.pos, IAF) == pytest.approx(5.0, abs=.01) and own.altitude_ft == 4000
    assert abs(angle_diff(own.track_deg, initial_bearing(own.pos, IAF))) < .1
    f = w.tick(.1)
    assert f.nav.mode == "DTO" and f.nav.to_ident == "IAFIX" and w.gps_follow
    f = fly(w, 400, lambda f: f.nav.to_ident == "FAFIX")
    assert f.nav.to_ident == "FAFIX" and abs(f.nav.xtk_nm) < .1


@pytest.mark.parametrize("wind, side, sign, heading", [("0/0", "left", 1, 130), ("0/0", "right", -1, 70),
                                                       ("360/30", "left", 1, 110), ("360/30", "right", -1, 60)])
def test_a_vector_meets_the_final_course_outside_the_faf(db, side, sign, heading, wind):
    w = world("--wind", wind)
    w.sim.tas = 70.0                                                     # slowed down for the last landing
    assert w.restart(side)
    own = w.sim.state
    assert own.altitude_ft == 2600 and not w.gps_follow
    assert own.heading_deg + 10 == pytest.approx(heading)                # magnetic, variation 10 west
    assert 20 < abs(angle_diff(own.track_deg, 90)) <= 30.6
    f = w.tick(.1)
    assert f.nav.to_ident == "FAFIX" and f.nav.xtk_nm * sign < -.5 and f.nav.dtk == pytest.approx(90, abs=.3)
    f = fly(w, 300, lambda f: f.nav.xtk_nm * sign > 0)                   # nobody turns: it flies the heading across the course
    assert great_circle_nm(f.own.pos, FAF) == pytest.approx(3.0, abs=.15)
    assert abs(cross_track_nm(IAF, FAF, f.own.pos)) < .05


def test_a_start_without_an_altitude_takes_the_next_one():
    L = ProcedureLeg
    proc = Procedure("KTST", "R09", "approach", "R", {"A": (L(10, LegType.IF, fix_ident="A", is_iaf=True), L(20, LegType.TF, fix_ident="B", alt1_ft=3000)),
                                                      "C": (L(10, LegType.IF, fix_ident="C", alt_desc="B", alt1_ft=6000, alt2_ft=4000),)})
    assert restart.published_ft(proc, "A") == 3000 and restart.published_ft(proc, "C") == 4000 and restart.published_ft(proc, "Z") is None


def test_high_ground_raises_the_vector_and_moves_it_out(db):
    w = world()
    w._tops = NS(elevation_ft=lambda p: 2900.0)
    w.restart("left")
    own = w.sim.state
    meet = great_circle_nm(destination(own.pos, own.track_deg, restart.VECTOR_NM), FAF)
    assert own.altitude_ft == 3900 and 2600 + 300 * (meet - 1) >= 3900


def test_after_a_crash_late_in_the_missed_approach_everything_starts_over(db):
    w = world()
    w.ap.press_hdg(), w.ap.press_alt(), w.tick(.1)
    w.ap.press_apr()
    g = w.gns
    g.fpl.active, g.suspended, g.cdi_source, g._auto_vloc_done = len(g.fpl) - 1, True, "VLOC", True
    w.paused, w.ground_status, w.touchdown = True, "CRASHED", "x"
    w.baro_inhg = 30.10
    closed = []
    w.score.new_attempt = lambda: closed.append(w.sim.pos)
    before = w.sim.pos
    assert w.restart("iaf") and closed == [before] and w.attempt == 2
    assert not w.paused and not w.ground_status and not w.touchdown
    f = w.tick(.1)
    assert f.nav.mode == "DTO" and f.nav.cdi_source == "GPS" and not g._in_missed_approach()
    assert w.ap.lateral is Lat.HDG and w.ap.vertical is Vert.ALT and not w.ap.alert
    assert f.sixpack.altitude_ft == pytest.approx(4000, abs=2) and f.own.altitude_ft == pytest.approx(3820, abs=2)
    fly(w, 30)
    assert w.sim.state.altitude_ft == pytest.approx(3820, abs=5)
    assert w.restart("left") and w.attempt == 3


def test_it_says_why_it_cannot(db):
    w = world(approach=None)
    w.open_restart()
    assert w.restart_open and not w.restart_choices() and "No approach" in w.restart_blocked() and not w.restart("iaf")
    w = world()
    w.xp_drive = NS()
    before = w.sim.pos
    assert "X-Plane" in w.restart_blocked() and not w.restart("iaf") and w.sim.pos == before and w.attempt == 1


def test_both_units_go_back(db):
    w = world("--dual")
    w.gns2.load_procedure("KTST", "R09", "IAFIX")
    w.restart("left")
    w.tick(.1)
    assert w.gns2.dto.vtf and w.gns.dto.vtf and w.gns2.nav.to_ident == "FAFIX"


def test_the_key_the_digits_and_the_clicks(db):
    from render import Renderer, Scene
    w, ui = world(), {"time_warp": 10, "running": True, "map_range": 20.0}
    key = lambda k: main_mod._on_key(NS(key=k, mod=0), w, ui)  # noqa: E731
    key(pygame.K_BACKSLASH)
    assert w.restart_open and [p.kind for p in w.restart_places] == list(restart.KINDS)
    key(pygame.K_ESCAPE)
    assert not w.restart_open and ui["running"]
    key(pygame.K_BACKSLASH), key(pygame.K_3)
    assert not w.restart_open and w.attempt == 2 and ui["time_warp"] == 1 and "HEADING 070" in w.restart_note
    key(pygame.K_2)
    assert w.attempt == 2 and ui["time_warp"] == 5                       # closed: time warp again
    key(pygame.K_BACKSLASH)
    pygame.init()
    r = Renderer(pygame.display.set_mode((1000, 640)))
    f = w.tick(.1)
    r.draw(Scene(own=f.own, nav=f.nav, panel=f.panel, gns=w.gns, db=w.db, restart=w))
    click = lambda pos: r.restart_click(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=pos))  # noqa: E731
    assert click(r._restart_hits[0].center) == 0 and click((2, 2)) is None
    box = r._restart_hits["window"]
    assert click((box.x + 2, box.bottom - 3)) == -1
