"""The GNS 530's own pages, windows and screen (guide_pages.py, gns530_screen.py). Section numbers are those of its
Pilot's Guide, 190-00181-00."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pygame  # noqa: E402

import main as main_mod  # noqa: E402
import terrain as tr  # noqa: E402
from gns430 import Gns430  # noqa: E402
from gns530 import Gns530, Gns530W  # noqa: E402
from gns530_font import FONTS  # noqa: E402
from gns530_screen import Screen530  # noqa: E402
from guide_pages import (AUX_ITEMS_500, MAP_FIELDS_500, MAP_SETUP, MAP_SETUP_500, NAV_FIELDS_500,  # noqa: E402
                         PAGES_400, PAGES_500, with_terrain)
from navdata.model import Airspace  # noqa: E402
from navmath import destination  # noqa: E402
from radios import RadioStack  # noqa: E402
from render import Scene  # noqa: E402
from test_gns430 import db, fly, key, to  # noqa: E402, F401


@pytest.fixture(params=[Gns530, Gns530W], ids=["530", "530W"])
def g(db, request):                                                                        # noqa: F811
    unit = request.param(db, terrain=tr.TerrainUnit())
    unit.load_flight_plan(["ALFA", "BRAVO", "KEND"])
    fly(unit)
    return unit


@pytest.fixture
def screen(db):                                                                            # noqa: F811
    pygame.init()
    pygame.display.set_mode((64, 64))
    s = Screen530()

    def draw(g, **kw):
        nav, panel, own = fly(g)
        return s.draw(Scene(own=own, nav=nav, panel=panel, gns=g, db=db, magvar=-13.0, radios=RadioStack(), t=600.0,
                            map_range_nm=g.map_range_nm, **kw)).copy()
    return draw


def rgb(img):
    return pygame.image.tobytes(img, "RGB")


# -- pages and keys ------------------------------------------------------------
def test_the_page_groups_are_those_of_the_530(db):                                         # noqa: F811
    assert len(PAGES_500["NAV"]) == 4 and len(PAGES_500["AUX"]) == 3 and PAGES_500["VNAV"] == ["VNAV"]
    assert "VNAV" in PAGES_400["NAV"] and "VNAV" not in PAGES_500["NAV"]
    unit, seen = Gns530(db), []
    for _ in range(5):
        seen.append(unit.cursor.group_name)
        key(unit, outer=1)
    assert seen == ["NAV", "WPT", "AUX", "NRST", "NRST"]


def test_the_vnav_key_opens_its_page_and_returns(g):
    to(g, "Map")
    g.page_key("VNAV")
    assert (g.cursor.group_name, g.cursor.page_name) == ("VNAV", "VNAV")
    g.page_key("VNAV")
    assert g.cursor.page_name == "Map"


def test_the_units_differ_in_their_delivered_fields(db):                                   # noqa: F811
    unit = Gns530(db)
    assert unit.nav_fields == list(NAV_FIELDS_500) and unit.map_fields == list(MAP_FIELDS_500)
    assert Gns430(db).nav_fields != unit.nav_fields


def test_the_default_nav_map_has_its_own_range(g):
    g.nav_autozoom = False
    g.nav_range_nm = 50.0
    assert g.turn_range(20.0, 1) == 20.0 and g.nav_range_nm > 50.0         # the Map page's range stays
    for _ in range(20):
        g.turn_range(20.0, 1)
    assert g.nav_range_nm == g.variant.nav_ranges[-1]
    to(g, "Map")
    assert g.turn_range(20.0, 1) == 35.0


def test_map_setup_has_the_same_settings_in_fewer_groups(g, screen):
    """Figure 3-18."""
    names = lambda setup: sorted(row[0] for rows in setup.values() for row in rows)  # noqa: E731
    assert names(MAP_SETUP) == names(MAP_SETUP_500)
    to(g, "Map")
    key(g, "MNU")
    key(g, "ENT")
    seen = set()
    for _ in MAP_SETUP_500:
        seen.add(g.map_setup["group"])
        key(g, inner=1)
        key(g, inner=1)
        screen(g)
        key(g, "ENT")
        screen(g)
    assert seen == set(MAP_SETUP_500)


# -- the airspace under the map pointer (sec. 3.4) -----------------------------
@pytest.mark.parametrize("cls", [Gns530, Gns430])
def test_ent_on_an_open_spot_in_an_airspace_reviews_it(db, cls, screen):                   # noqa: F811
    unit = cls(db)
    unit.load_flight_plan(["ALFA", "BRAVO"])
    _, _, own = fly(unit)
    ring = tuple(destination(own.pos, b, 12.0) for b in range(0, 360, 15))
    db.airspaces.append(Airspace("TST", "TEST CLASS C", "C", 0, 4000, (ring,)))
    to(unit, "Map")
    key(unit, "KNOB")
    key(unit, outer=3, inner=3)
    assert unit.map_pointer_entry() is None and unit.map_pointer_airspace().ident == "TST"
    if cls is Gns530:
        screen(unit)
    key(unit, "ENT")
    assert unit._fpl_menu.current == "Review Airspace?"
    key(unit, "ENT")
    assert unit._airspace_info.airspace.ident == "TST"
    unit._airspace_info = None
    key(unit, outer=60)
    assert unit.map_pointer_airspace() is None


# -- every screen draws --------------------------------------------------------
def test_every_glyph_is_as_tall_as_its_font():
    for name, (height, _, glyphs) in FONTS.items():
        for ch, rows in glyphs.items():
            rows = rows[2].split("/")
            assert len({len(r) for r in rows}) == 1, (name, ch)


@pytest.mark.parametrize("page", [p for pages in with_terrain(PAGES_500).values() for p in pages])
def test_every_page_draws_at_320_by_234_with_and_without_the_cursor(g, screen, page):
    to(g, page)
    assert screen(g).get_size() == (320, 234)
    key(g, "MNU")
    screen(g)
    g._close_windows()
    key(g, "KNOB")
    key(g, outer=1)
    screen(g)


def test_every_page_draws_with_no_flight_plan(db):                                         # noqa: F811
    pygame.init()
    pygame.display.set_mode((64, 64))
    bare, s = Gns530(db), Screen530()
    sim = main_mod.simmod.SimModel(pos=db.airport("KEND").pos, heading_deg=0.0, tas_kt=110)
    nav, panel, own = main_mod.step_once(bare, sim, 0.1, autopilot=True, magvar=-13.0)
    for pages in PAGES_500.values():
        for page in pages:
            to(bare, page)
            s.draw(Scene(own=own, nav=nav, panel=panel, gns=bare, db=db, magvar=-13.0, radios=RadioStack()))


def test_every_window_draws_over_its_page(g, screen):
    plain = rgb(screen(g))
    key(g, "DCT")
    assert rgb(screen(g)) != plain
    for name in ("ident", "fpl", "nrst", "crs", "act"):
        g._dto_dialog.field = name
        screen(g)
    g._close_windows()
    g.page_key("PROC")
    for _ in range(5):
        assert rgb(screen(g)) != plain
        key(g, "ENT")
    g._close_windows()
    g.page_key("FPL")
    key(g, "KNOB")
    key(g, "CLR")
    screen(g)
    g._close_windows()
    g._leg_confirm = {"row": 1}
    screen(g)


@pytest.mark.parametrize("item", [n for items in AUX_ITEMS_500.values() for n, there in items if there])
def test_every_aux_page_draws(g, screen, item):
    to(g, next(p for p, items in AUX_ITEMS_500.items() if (item, True) in items))
    g.aux_open = item
    screen(g)
    key(g, "CLR")
    assert g.aux_open == ""


def test_a_loaded_approach_draws_in_the_flight_plan(g, screen):
    g.load_procedure("KEND", "I05", "ALFA")
    to(g, "Flight Plan")
    before = rgb(screen(g))
    key(g, "KNOB")
    for _ in range(len(g.fpl) + 2):
        key(g, outer=1)
        screen(g)
    assert rgb(screen(g)) != before


def test_the_maps_draw_at_every_range(g, screen):
    for rng in g.variant.nav_ranges:
        g.nav_autozoom, g.nav_range_nm = False, rng
        screen(g)
    to(g, "Map")
    for rng in g.variant.map_ranges:
        g.map_range_nm = rng
        screen(g)
    pics = set()
    g.map_range_nm = 20.0
    for level in range(4):
        g.map_declutter = level
        pics.add(rgb(screen(g)))
    assert len(pics) > 1


def test_the_screen_fits_the_cutout_of_the_drawn_front():
    from gns530_bezel import SCREEN
    assert Gns530.VARIANT.screen_frac == pytest.approx(SCREEN, abs=1e-3)
