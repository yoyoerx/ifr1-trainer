"""The GNS 430's own pages, windows and screen (guide_pages.py, gns430_screen.py). Section numbers are those of its
Pilot's Guide, 190-00140-00 Rev. P."""
from __future__ import annotations

import os
import sys

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pygame  # noqa: E402

import main as main_mod  # noqa: E402
import sim_model  # noqa: E402
from gns430 import Gns430  # noqa: E402
from gns430_font import FONTS  # noqa: E402
from gns430_screen import Screen430  # noqa: E402
from guide_pages import AUX_ITEMS, MAP_FIELDS, NAV_FIELDS, PAGES_400, public_use  # noqa: E402
from ifr1 import Event, Mode  # noqa: E402
from navdata.model import (Airport, LegType, NavDatabase, NdbNavaid, Procedure, ProcedureLeg, Runway,  # noqa: E402
                           VhfNavaid, Waypoint)
from navdata.nasr import merge_places  # noqa: E402
from navmath import Point, destination, initial_bearing  # noqa: E402
from radios import RadioStack  # noqa: E402
from render import Scene  # noqa: E402


@pytest.fixture
def db():
    d = NavDatabase(source="test")
    for ident, lat in (("ALFA", 40.0), ("BRAVO", 40.5), ("CHAR", 41.0), ("DELT", 41.3)):
        d.add_waypoint(Waypoint(ident, Point(lat, -74.0)))
    d.add_vhf(VhfNavaid("OMN", Point(40.3, -73.8), 113.0, name="OMNI", magvar_deg=-13.0, nav_class="VTHW"))
    d.add_ndb(NdbNavaid("OM", Point(40.2, -73.9), 365.0))
    rwy = Runway("RW05", Point(41.0, -74.0), 50.0, length_ft=5800, width_ft=100)
    d.add_airport(Airport("KEND", Point(41.0, -74.0), name="END FIELD", elev_ft=300, longest_runway_ft=5800,
                          runways={"RW05": rwy}, comms={"TWR": [118.3], "ATIS": [124.875]}))
    d.add_procedure(Procedure(airport="KEND", ident="I05", kind="approach", route_type="I", transitions={
        "ALFA": (ProcedureLeg(10, LegType.IF, fix_ident="ALFA", is_iaf=True),
                 ProcedureLeg(20, LegType.TF, fix_ident="BRAVO", is_faf=True)),
        "": (ProcedureLeg(40, LegType.CF, fix_ident="CHAR", is_map=True),)}))
    d.add_procedure(Procedure(airport="KEND", ident="R05", kind="approach", route_type="R", transitions={
        "": (ProcedureLeg(10, LegType.IF, fix_ident="BRAVO", is_faf=True),
             ProcedureLeg(20, LegType.TF, fix_ident="CHAR", is_map=True))}))
    return d


@pytest.fixture
def g(db):
    unit = Gns430(db)
    unit.load_flight_plan(["ALFA", "BRAVO", "KEND"])
    fly(unit)
    return unit


def fly(g, nm=5.0):
    a, b = g.fpl.waypoints[0].pos, g.fpl.waypoints[1].pos
    brg = initial_bearing(a, b)
    sim = sim_model.SimModel(pos=destination(a, brg, nm), heading_deg=brg, tas_kt=110)
    return main_mod.step_once(g, sim, 0.1, autopilot=True, magvar=-13.0)


def key(g, *pressed, outer=0, inner=0):
    g.handle_event(Event(mode=Mode.FMS1, pressed=pressed, outer=outer, inner=inner))


def to(g, page):
    g.cursor.go_to(next(k for k, v in g.cursor.pages.items() if page in v), page)
    g._guide_page_changed()


@pytest.fixture
def screen(db):
    pygame.init()
    pygame.display.set_mode((64, 64))
    s = Screen430()

    def draw(g, **kw):
        nav, panel, own = fly(g)
        return s.draw(Scene(own=own, nav=nav, panel=panel, gns=g, db=db, magvar=-13.0, radios=RadioStack(), t=600.0,
                            map_range_nm=g.map_range_nm, **kw)).copy()
    return draw


# -- page groups -------------------------------------------------------------
def test_the_large_knob_turns_nav_wpt_aux_nrst_and_fpl_has_its_own_key(g):
    seen = [g.cursor.group_name]
    for _ in range(3):
        key(g, outer=1)
        seen.append(g.cursor.group_name)
    assert seen == ["NAV", "WPT", "AUX", "NRST"]
    to(g, "Position")
    g.page_key("FPL")
    assert g.cursor.page_name == "Flight Plan"
    g.page_key("FPL")                                        # "press the FPL Key again to return" (sec. 6.2)
    assert g.cursor.page_name == "Position"


def test_a_page_key_closes_the_window_that_is_up(g):
    key(g, "DCT")
    g.page_key("PROC")
    assert g._dto_dialog is None and g._proc_dialog is not None
    g.page_key("PROC")
    assert not g.window_open


def test_clr_alone_does_not_leave_a_page(g):
    to(g, "Position")
    key(g, "CLR")
    assert g.cursor.page_name == "Position"


def test_holding_clr_goes_to_default_nav_from_any_window(g):
    to(g, "Map")
    key(g, "KNOB")
    key(g, "DCT")
    g.hold_clr()
    assert g.cursor.page_name == "Default NAV" and not g.knobs_edit


# -- map -----------------------------------------------------------------------
def test_clr_declutters_the_map_in_four_steps(g):
    to(g, "Map")
    levels = []
    for _ in range(4):
        key(g, "CLR")
        levels.append(g.map_declutter)
    assert levels == [1, 2, 3, 0]


def test_the_range_key_steps_through_the_units_own_ranges(g):
    v = g.variant
    assert [v.step_range(20.0, 1), v.step_range(20.0, -1)] == [35.0, 15.0]
    assert v.step_range(2000.0, 1) == 2000.0
    assert v.step_range(v.map_ranges[0], -1) == v.map_ranges[0]


def test_direct_to_an_open_spot_under_the_map_pointer(g):
    to(g, "Map")
    key(g, "KNOB")
    key(g, outer=6, inner=3)
    at = g.map_pan["at"]
    key(g, "DCT")
    assert g._dto_dialog.ident() == "+MAP"
    key(g, "ENT")
    key(g, "ENT")
    assert g.dto.target.ident == "+MAP" and g.dto.target.pos == at


# -- windows and menus ------------------------------------------------------
def test_change_fields_puts_another_field_on_the_default_nav_page(g):
    key(g, "MNU")
    assert g._fpl_menu.options == ["Crossfill?", "Change Fields?", "Restore Defaults?"]
    assert g._fpl_menu.current == "Change Fields?"           # Crossfill is greyed, so the cursor skips it
    key(g, "ENT")
    key(g, outer=1)
    key(g, inner=1)                                           # opens Select Field Type at the present one
    key(g, inner=1)
    key(g, "ENT")
    key(g, "KNOB")
    assert g.nav_fields[0] == NAV_FIELDS[0] and g.nav_fields[1] != NAV_FIELDS[1]
    key(g, "MNU")
    key(g, outer=1)
    key(g, "ENT")
    assert g.nav_fields == list(NAV_FIELDS) and g.map_fields == list(MAP_FIELDS)


def test_spell_n_find_completes_an_identifier(g):
    key(g, "DCT")
    dlg = g._dto_dialog
    dlg.set_ident("")
    dlg.cursor = 0
    key(g, inner=2)                                           # blank -> A -> B
    assert dlg.ident() == "BRAVO"


def test_direct_to_with_a_course(g):
    key(g, "DCT")
    dlg = g._dto_dialog
    dlg.set_ident("CHAR")
    dlg.field, dlg.course = "crs", 30.0
    key(g, "ENT")
    if g._dto_dialog is not None:
        key(g, "ENT")
    nav, _, _ = fly(g)
    assert g.dto.target.ident == "CHAR" and nav.dtk == pytest.approx(30.0, abs=1.5)


def test_remove_window_answers_yes_or_no(g):
    g.page_key("FPL")
    key(g, "KNOB")
    key(g, "CLR")
    assert g._remove_confirm is not None
    key(g, outer=1)                                           # No?
    key(g, "ENT")
    assert g._remove_confirm is None and [w.ident for w in g.fpl.waypoints] == ["ALFA", "BRAVO", "KEND"]
    key(g, "CLR")
    key(g, "ENT")
    assert [w.ident for w in g.fpl.waypoints] == ["ALFA", "KEND"]


# -- procedures ----------------------------------------------------------------
def _pick(g, name):
    g.page_key("PROC")
    assert g._proc_dialog.current == "SELECT APPROACH" or "pproach" in g._proc_dialog.current
    key(g, "ENT")
    while g._proc_dialog.current != name:
        key(g, outer=1)
    key(g, "ENT")
    key(g, "ENT")                                             # the first transition
    assert g._proc_dialog.step == "LOADACT"
    key(g, "ENT")


def test_an_ils_asks_before_it_loads(g):
    _pick(g, "I05")
    assert g._proc_dialog.step == "CAUTION"                   # "NOT APPROVED FOR GPS" (sec. 6.1)
    assert not any(w.proc_kind for w in g.fpl.waypoints)
    key(g, "ENT")
    assert g._proc_dialog is None and any(w.proc_kind == "approach" for w in g.fpl.waypoints)


def test_no_at_the_caution_loads_nothing(g):
    _pick(g, "I05")
    key(g, outer=1)
    key(g, "ENT")
    assert not any(w.proc_kind for w in g.fpl.waypoints)


def test_an_rnav_approach_loads_without_the_caution(g):
    _pick(g, "R05")
    assert g._proc_dialog is None and any(w.proc_kind == "approach" for w in g.fpl.waypoints)


# -- keyboard -------------------------------------------------------------------
def test_the_arrows_turn_the_knobs_only_in_a_window_or_with_the_cursor_on(g):
    assert not g.knobs_edit
    key(g, "DCT")
    assert g.knobs_edit
    g._dto_dialog.set_ident("ALFA")
    g._dto_dialog.cursor = 0
    assert main_mod._native_key(pygame.K_RIGHT, g) and g._dto_dialog.cursor == 1
    assert main_mod._native_key(pygame.K_ESCAPE, g) and g._dto_dialog is None
    to(g, "NAV/COM")
    key(g, "KNOB")
    assert g.knobs_edit and not main_mod._native_key(pygame.K_ESCAPE, g)      # ESC quits, as on every page


# -- data ------------------------------------------------------------------------
def test_city_use_and_fuel_come_from_nasr(db, tmp_path):
    (tmp_path / "APT_BASE.csv").write_text(
        "ARPT_ID,ICAO_ID,CITY,STATE_CODE,FACILITY_USE_CODE,OWNERSHIP_TYPE_CODE,FUEL_TYPES\n"
        'END,KEND,Endville,NJ,PU,PU,"100LL,A"\n')
    (tmp_path / "NAV_BASE.csv").write_text("NAV_ID,NAME,CITY,STATE_CODE\nOMN,OMNI,TOWN,NY\n")
    assert merge_places(db, tmp_path) == 1
    a = db.airport("KEND")
    assert (a.city, a.use, a.fuel) == ("ENDVILLE NJ", "Public", ("Avgas", "Jet"))
    assert db.navaid_city[("OMN", "OMNI")] == "TOWN NY"


def test_private_strips_stay_off_the_map():
    at = Point(40.0, -74.0)
    assert not public_use(Airport("MD56", at)) and public_use(Airport("2W2", at)) and public_use(Airport("KFDK", at))
    assert not public_use(Airport("2W2", at, use="Private")) and public_use(Airport("8MD5", at, use="Public"))


# -- screen ----------------------------------------------------------------------
def test_every_glyph_is_as_tall_as_its_font():
    for name, (height, _, glyphs) in FONTS.items():
        for ch, (_, _, rows) in glyphs.items():
            rows = rows.split("/")
            assert len({len(r) for r in rows}) == 1, (name, ch)


@pytest.mark.parametrize("page", [p for pages in PAGES_400.values() for p in pages])
def test_every_page_draws_at_240_by_128_with_and_without_the_cursor(g, screen, page):
    to(g, page)
    img = screen(g)
    assert img.get_size() == (240, 128)
    assert img.get_at((1, 5)) != img.get_at((1, 127))         # the COM window's edge; the black bottom line
    if page == "Map":
        return
    key(g, "KNOB")
    key(g, outer=1)
    screen(g)


def test_every_page_draws_with_no_flight_plan(db, screen):
    bare, s = Gns430(db), Screen430()
    sim = sim_model.SimModel(pos=Point(40.0, -74.0), heading_deg=0.0, tas_kt=110)
    nav, panel, own = main_mod.step_once(bare, sim, 0.1, autopilot=True, magvar=-13.0)
    for pages in PAGES_400.values():
        for page in pages:
            to(bare, page)
            s.draw(Scene(own=own, nav=nav, panel=panel, gns=bare, db=db, magvar=-13.0, radios=RadioStack()))


def test_every_window_draws_over_its_page(g, screen):
    plain = pygame.image.tobytes(screen(g), "RGB")

    def differs():
        return pygame.image.tobytes(screen(g), "RGB") != plain

    key(g, "MNU")
    assert differs()
    key(g, "CLR")
    key(g, "DCT")
    assert differs()
    for field in ("ident", "fpl", "nrst", "crs", "act"):
        g._dto_dialog.field = field
        screen(g)
    key(g, "MNU")
    screen(g)
    g._close_windows()
    g.page_key("PROC")
    for _ in range(5):
        assert differs()
        key(g, "ENT")
    g._close_windows()
    g.page_key("FPL")
    key(g, "MNU")
    screen(g)
    g._close_windows()
    key(g, "KNOB")
    key(g, "CLR")
    screen(g)
    g._close_windows()
    g._leg_confirm = {"row": 1}
    screen(g)
    g._close_windows()
    g.closest_point = g._closest_point_of_plan()
    screen(g)


@pytest.mark.parametrize("item", [n for items in AUX_ITEMS.values() for n, there in items if there])
def test_every_aux_page_draws(g, screen, item):
    to(g, next(p for p, items in AUX_ITEMS.items() if (item, True) in items))
    g.aux_open = item
    screen(g)
    key(g, "CLR")
    assert g.aux_open == ""


def test_the_map_draws_at_every_range_and_declutter_level(g, screen):
    to(g, "Map")
    for rng in g.variant.map_ranges:
        g.map_range_nm = rng
        screen(g)
    g.map_range_nm = 20.0
    pics = set()
    for level in range(4):
        g.map_declutter = level
        pics.add(pygame.image.tobytes(screen(g), "RGB"))
    assert len(pics) > 1
    key(g, "KNOB")
    screen(g)
