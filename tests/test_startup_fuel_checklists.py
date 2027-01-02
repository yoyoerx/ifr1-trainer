"""Switching a GNS on and off, Fuel Planning, Checklists, and SUSP at the missed approach point. Section numbers are those of
the GNS 430 Pilot's Guide, 190-00140-00 Rev. P."""
from __future__ import annotations

from dataclasses import replace

import pygame
import pytest

import main as main_mod
import startup
import unit_settings
from gns430 import Gns430
from gns530 import Gns530
from gns430_screen import Screen430
from gns530_screen import Screen530
from navmath import Point, destination, initial_bearing
from radios import RadioStack
from render import Scene
from test_gns430 import db, fly, g, key, to  # noqa: F401
from test_photo_controls import rig  # noqa: F401  (fixture)

P = Point(40.1, -74.0)
LISTS = [("TAKEOFF", ["FUEL SELECT BOTH", "SET TRIM", "FLAPS", "MIXTURE RICH"]), ("LANDING", ["GUMPS"])]


@pytest.fixture(params=["430", "530"])
def unit(request, db):  # noqa: F811
    """One of each, as the letters of the two screens differ."""
    pygame.init()
    pygame.display.set_mode((64, 64))
    u = (Gns430 if request.param == "430" else Gns530)(db)
    u.load_flight_plan(["ALFA", "BRAVO", "KEND"])
    nav, panel, own = fly(u)
    s = (Screen430 if request.param == "430" else Screen530)()
    u.draw = lambda t=600.0: s.draw(Scene(own=own, nav=u._nav, panel=panel, gns=u, db=db, magvar=-13.0, radios=RadioStack(), t=t)).copy()
    return u


def same(a, b):
    return pygame.image.tobytes(a, "RGB") == pygame.image.tobytes(b, "RGB")


def open_aux(u, page, name):
    to(u, page)
    key(u, "KNOB")
    u.aux_sel = [n for n, _ in u.aux_items(page)].index(name)
    key(u, "ENT")
    assert u.aux_open == name


def spell(u, text):
    """Each character with the small knob, and the large one to the next."""
    from scheduler import _TEXT_CHARS
    for i, c in enumerate(text):
        if i:
            key(u, outer=1)
        e = u.check_edit
        was = e[0][e[1]] if e is not None else " "
        key(u, inner=_TEXT_CHARS.index(c) - _TEXT_CHARS.index(was))


def enter(u, digits):
    for i, d in enumerate(digits):
        if i:
            key(u, outer=1)
        was = u.fuel_edit[0][u.fuel_edit[1]] if u.fuel_edit else u.fuel_digits(u.fuel_places()[u.fuel_sel])[0]
        key(u, inner=(d - was) or 10)
    key(u, "ENT")


# -- SUSP at the missed approach point (sec. 6.2) ------------------------------------
def test_susp_comes_when_the_missed_approach_point_is_crossed(g):  # noqa: F811
    wps = g.fpl.waypoints
    g.fpl.waypoints = [wps[0], replace(wps[1], is_map=True), wps[2]]
    g.fpl.active = 1
    a, b = wps[0].pos, wps[1].pos
    brg = initial_bearing(a, b)
    before = g.update(destination(b, brg + 180.0, 0.05), brg, 90.0, 1.0)
    assert not g.suspended and g.fpl.active == 1 and before.to_from == "TO" and before.dtg_nm == pytest.approx(0.05, abs=.01)
    past = g.update(destination(b, brg, 0.05), brg, 90.0, 1.0)
    assert g.suspended and g.fpl.active == 1 and past.to_from == "FROM"
    g.update(destination(b, brg, 1.0), brg, 90.0, 1.0)
    assert g.suspended and g.fpl.active == 1
    g.toggle_suspend()
    g.update(destination(b, brg, 1.1), brg, 90.0, 1.0)
    assert not g.suspended and g.fpl.active == 2


def test_a_missed_approach_point_passed_to_one_side_counts_as_crossed(g):  # noqa: F811
    wps = g.fpl.waypoints
    g.fpl.waypoints = [wps[0], replace(wps[1], is_map=True), wps[2]]
    g.fpl.active = 1
    brg = initial_bearing(wps[0].pos, wps[1].pos)
    g.update(destination(destination(wps[1].pos, brg, 0.02), brg + 90.0, 0.6), brg, 90.0, 1.0)
    assert g.suspended


# -- Fuel Planning (sec. 10.2) ---------------------------------------------------------
def test_fuel_for_the_active_plan_and_for_a_leg(unit):
    open_aux(unit, "Flight Planning", "Fuel Planning")
    key(unit, outer=2)
    enter(unit, [0, 0, 0, 5, 0])                                 # FOB, then the cursor goes on to the flow
    enter(unit, [0, 1, 0, 0])
    enter(unit, [1, 2, 0])
    assert (unit.fuel_fob, unit.fuel_ff, unit.fuel_gs) == (50.0, 10.0, 120.0)
    r, (a, b, dist) = unit.fuel_results(), unit.fuel_trip()
    assert (a, b) == ("ALFA", "KEND") and dist == pytest.approx(60.0, abs=.2)
    assert r["REQ"] == pytest.approx(5.0, abs=.02) and r["LFOB"] == pytest.approx(45.0, abs=.02)
    assert r["EFF"] == 12.0 and r["RNG"] == 600.0 and r["ENDUR"] == 5.0 and r["LRES"] == pytest.approx(4.5, abs=.01)
    unit.fuel_sel = 1
    key(unit, inner=2)
    assert unit.fuel_trip()[:2] == ("BRAVO", "KEND")
    cum = unit.draw()
    key(unit, inner=-1)
    assert unit.fuel_trip()[:2] == ("ALFA", "BRAVO") and not same(cum, unit.draw())


def test_fuel_from_point_to_point(unit):
    unit.fuel_fob, unit.fuel_ff, unit.fuel_gs = 30.0, 10.0, 100.0
    open_aux(unit, "Flight Planning", "Fuel Planning")
    key(unit, "MNU")
    assert unit._fpl_menu.current == "Point to Point?"
    key(unit, "ENT")
    assert unit.fuel_trip() == ("P.POS", "", None) and unit.fuel_results()["REQ"] == 0.0
    unit.draw()
    key(unit, outer=1)
    key(unit, inner=2)
    unit.fuel_ident.set_ident("CHAR")
    unit.draw()
    key(unit, "ENT")
    assert unit.fuel_trip()[1] == "CHAR" and unit.fuel_results()["REQ"] > 0.0
    key(unit, "MNU")
    key(unit, "ENT")
    assert unit.fuel_by_plan


def test_the_flow_is_taken_off_the_fuel_on_board(unit):
    unit.fuel_fob, unit.fuel_ff = 10.0, 9.0
    unit.update(P, 0.0, 100.0, 1200.0)
    assert unit.fuel_fob == pytest.approx(7.0)


def test_a_result_is_changed_on_the_430_only(db):  # noqa: F811
    for u, there in ((Gns430(db), True), (Gns530(db), False)):      # the 530 offers it with a fuel computer (530 guide p. 10-4)
        open_aux(u, "Flight Planning", "Fuel Planning")
        key(u, "MNU")
        key(u, outer=1)
        assert (u._fpl_menu.current == "Change Fields?") is there
        key(u, "ENT")
        if there:
            key(u, outer=5)
            key(u, inner=-1)
            key(u, inner=1)
            key(u, "ENT")
            assert u.fuel_fields[5] == "LFOB" and u.aux_list is None
            key(u, "MNU")
            u._fpl_menu.sel = 2
            key(u, "ENT")
            assert u.fuel_fields[5] == "ENDUR"


# -- Checklists (sec. 10.3) ----------------------------------------------------------------
def test_a_checklist_is_made_followed_and_changed(unit):
    open_aux(unit, "Utility", "Checklists")
    blank = unit.draw()
    key(unit, "MNU")
    assert unit._fpl_menu.current == "Create New Checklist?"          # nothing to copy yet
    key(unit, "ENT")
    spell(unit, "RUN-UP")
    key(unit, "ENT")
    for item in ("MAGS", "FLAPS UP"):
        spell(unit, item)
        unit.draw()
        key(unit, "ENT")
    assert unit.checklists == [("RUN-UP", ["MAGS", "FLAPS UP"])] and unit.check_row == 2
    key(unit, outer=-1)
    spell(unit, "CARB HEAT")                                     # a new step before the one under the cursor
    unit.draw()
    key(unit, "ENT")
    assert unit.checklists[0][1] == ["MAGS", "CARB HEAT", "FLAPS UP"]
    key(unit, outer=-5)
    key(unit, "ENT")
    key(unit, "ENT")
    assert unit.check_done == {0, 1} and unit.check_row == 2
    unit.draw()
    key(unit, "MNU")
    key(unit, "ENT")                                             # Edit Item?
    key(unit, outer=6)
    key(unit, inner=-3)
    key(unit, "ENT")
    assert unit.checklists[0][1][2] == "FLAPS RP"
    key(unit, "KNOB")
    assert unit.check_open is None and unit.aux_open == "Checklists"
    assert not same(blank, unit.draw())
    key(unit, "KNOB")
    assert unit.aux_open == ""


def test_checklists_are_copied_sorted_and_deleted(unit):
    unit.checklists = [(n, list(i)) for n, i in LISTS]
    open_aux(unit, "Utility", "Checklists")
    key(unit, "MNU")
    key(unit, "ENT")                                             # Copy Checklist?
    assert [n for n, _ in unit.checklists] == ["TAKEOFF", "LANDING", "TAKEOFF"]
    key(unit, "MNU")
    unit._fpl_menu.sel = 4
    assert unit._fpl_menu.current == "Sort List By Name?"
    key(unit, "ENT")
    assert unit.check_order() == [1, 0, 2]
    key(unit, "MNU")
    unit._fpl_menu.sel = 2
    key(unit, "ENT")
    unit.draw()
    key(unit, "ENT")                                             # the first by name
    assert [n for n, _ in unit.checklists] == ["TAKEOFF", "TAKEOFF"]
    key(unit, "MNU")
    unit._fpl_menu.sel = 3
    key(unit, "ENT")
    unit.draw()
    key(unit, "ENT")
    assert unit.checklists == []


def test_no_more_than_nine_lists_of_thirty_items(unit):
    unit.checklists = [(f"L{i}", ["X"] * 30) for i in range(9)]
    open_aux(unit, "Utility", "Checklists")
    key(unit, outer=20)
    assert unit.check_sel == 8
    unit.draw()
    key(unit, "ENT")
    key(unit, outer=40)
    key(unit, inner=1)
    assert unit.check_row == 29 and unit.check_edit is None
    unit.draw()


def test_fuel_and_checklists_are_kept(db):  # noqa: F811
    a, b = Gns430(db), Gns430(db)
    a.checklists, a.fuel_cap, a.fuel_fob, a.fuel_ff = [(n, list(i)) for n, i in LISTS], 50.0, 41.26, 10.5
    unit_settings.restore(b, unit_settings.store(a))
    assert b.checklists == a.checklists and (b.fuel_cap, b.fuel_fob, b.fuel_ff) == (50.0, 41.3, 10.5)


# -- switching on (sec. 1.3) ---------------------------------------------------------------------
def run(u, seconds):
    for _ in range(round(seconds)):
        u.update(P, 0.0, 100.0, 1.0)


def test_switching_on_goes_through_the_startup_pages(unit):
    unit.catalog_store(0)
    unit.messages.append("X")
    unit.set_power(False)
    unit.update(P, 0.0, 100.0, 1.0)
    assert not unit.fpl.waypoints and unit.fpl_catalog[0] is not None and not unit.messages
    key(unit, "ENT")
    unit.page_key("FPL")
    assert not unit.start_page and not unit.nav.valid and unit.nav.annunciators == ()
    unit.set_power(True)
    pages, shots = [], []
    for _ in range(int(startup.TYPE_S + startup.SOFTWARE_S) + 30):
        if unit.start_page != (pages or [""])[-1]:
            pages.append(unit.start_page)
            shots.append(unit.draw())
        run(unit, 1)
    assert pages == ["type", "software", "database"]             # which waits for ENT
    assert not any(same(a, b) for a, b in zip(shots, shots[1:]))
    key(unit, "ENT")
    run(unit, 1)
    n = unit.nav
    assert unit.start_page == "selftest" and n.valid and n.to_from == "TO" and n.dist_nm == 10.0
    assert n.xtk_nm / n.cdi_scale_nm == 0.5 and unit.glidepath(3000.0).vdev == 0.5
    assert not unit.navigating
    shots.append(unit.draw())
    key(unit, "ENT")
    assert unit.cursor.page_name == "Satellite Status" and unit.no_fix
    acquiring = unit.draw()
    run(unit, startup.ACQUIRE_S)
    assert unit.cursor.page_name == "Map" and unit.navigating and not unit.messages
    to(unit, "Satellite Status")
    assert not same(acquiring, unit.draw())


def test_fuel_and_checklists_from_the_self_test_page(unit):
    unit.checklists = [(n, list(i)) for n, i in LISTS]
    unit.begin_startup()
    run(unit, 10)
    key(unit, "ENT")
    key(unit, outer=-5)
    for d in ((0, 0, 0, 5, 0), None, (0, 1, 0, 5)):
        if d is None:
            key(unit, outer=1)
            continue
        for i, v in enumerate(d):
            key(unit, outer=int(i > 0))
            key(unit, inner=v or 10)
        unit.draw()
        key(unit, "ENT")
    assert (unit.fuel_cap, unit.fuel_fob, unit.fuel_ff) == (50.0, 0.0, 10.5)
    key(unit, "ENT")                                             # Set Full Fuel?
    assert unit.fuel_fob == 50.0
    unit.draw()
    key(unit, "ENT")                                             # Go To Chklist?
    assert unit.awake and unit.aux_open == "Checklists"
    key(unit, "ENT")
    assert unit.check_open == 0
    key(unit, "KNOB")
    key(unit, "KNOB")
    assert unit.cursor.page_name == "Satellite Status" and not unit.aux_open


def test_the_switch_in_the_airplane(rig):  # noqa: F811
    _, w, _ = rig
    assert w.tick(0.1).nav.valid and w.gns.awake                 # a flight begins with everything running
    w.systems.switch["gns"] = False
    w.tick(0.1)
    assert not w.gns.power_on and not w.gns.fpl.waypoints
    w.systems.switch["gns"] = True
    for _ in range(100):
        w.tick(0.1)
    key(w.gns, "ENT")
    f = w.tick(0.1)
    assert w.gns.start_page == "selftest" and f.panel.cdi.valid and abs(f.panel.cdi.deflection) == pytest.approx(0.5, abs=.01)
    assert not main_mod._guidance(f.nav).valid and w.radios.nav1.station_pos is None
    heading = w.sim.heading
    w.gps_follow = True
    for _ in range(50):
        w.tick(0.1)
    assert abs(w.sim.heading - heading) < 1.0                    # the test needles are not flown


def test_a_flight_can_begin_with_the_startup_pages(db, monkeypatch):  # noqa: F811
    import navdata
    monkeypatch.setattr(navdata, "load", lambda *a, **k: db)
    w = main_mod.World(main_mod.parse_args(["--gns-startup", "--dual", "--no-device", "--plan", "ALFA BRAVO CHAR"]))
    w.tick(0.1)
    assert w.gns.start_page == w.gns2.start_page == "type"
    assert len(w.gns.fpl.waypoints) == 3                         # the plan that was asked for stays
