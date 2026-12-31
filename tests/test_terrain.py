"""TERRAIN on the GNS 430 (terrain.py and its page). Section numbers are those of the Pilot's Guide, 190-00140-00 Rev. P."""
from __future__ import annotations

import os
import sys

import pytest

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

import pygame  # noqa: E402

import terrain as tr  # noqa: E402
from gns430 import Gns430  # noqa: E402
from gns430_screen import Screen430  # noqa: E402
from navmath import Point, destination  # noqa: E402
from instruments import Ownship  # noqa: E402
from radios import RadioStack  # noqa: E402
from render import Scene  # noqa: E402
from test_gns430 import db, fly, key, to  # noqa: E402, F401

HERE = Point(40.0, -74.5)


@pytest.fixture
def grid(tmp_path):
    """Sea level everywhere in two tiles, but a 3,000 ft ridge along the row of cells from 40.25 N."""
    flat = [20] * tr.CELLS ** 2                         # 20 steps of 20 ft above -400
    ridge = list(flat)
    ridge[30 * tr.CELLS:31 * tr.CELLS] = [170] * tr.CELLS
    void = list(flat)
    void[0] = tr.NO_DATA
    tr.write(tmp_path / "t.bin", {(40, -75): tr.pack_tile(ridge), (39, -75): tr.pack_tile(void), (40, -74): tr.pack_tile(flat)})
    return tr.TerrainGrid(tmp_path / "t.bin")


def ahead(grid, obstacles=None, *, alt=2500.0, vs=0.0, nm=1.5, phase="ENR", **k):
    """Flying north toward the ridge, ``nm`` south of it, at 120 kt: 2 nm a minute."""
    pos = destination(Point(40.25, -74.5), 180.0, nm)
    return tr.look_ahead(grid, obstacles or tr.Obstacles(), pos, 0.0, 120.0, alt, vs, phase, **k)


def test_elevation_comes_back_from_the_packed_grid(grid):
    assert grid.elevation_ft(HERE) == 0
    assert grid.elevation_ft(Point(40.255, -74.5)) == 3000
    assert grid.elevation_ft(Point(39.001, -74.999)) is None            # no data in this cell
    assert grid.elevation_ft(Point(10.0, 10.0)) is None                 # no tile


def test_the_shipped_grid_knows_real_heights():
    g = tr.TerrainGrid()
    assert g.elevation_ft(Point(46.8529, -121.7604)) == pytest.approx(14410, abs=60)       # Mount Rainier
    assert g.elevation_ft(Point(39.4176, -77.3743)) == pytest.approx(306, abs=40)          # Frederick airport


def test_red_yellow_and_black_follow_the_aircraft_altitude():
    """Red: above, or within 100 ft below. Yellow: 100 to 1000 ft below (Table 11-1)."""
    assert [tr.severity(e, 3000.0) for e in (3500, 2900, 2899, 2000, 1999)] == [2, 2, 1, 1, 0]
    table = tr.color_table(3000.0)
    at = lambda ft: table[(ft - tr.BASE_FT) // tr.STEP_FT]                                  # noqa: E731
    assert (at(2900), at(2880), at(2000), at(1980)) == (2, 1, 1, 0)


def test_flying_at_a_ridge_is_an_advisory_and_then_a_caution(grid):
    assert ahead(grid, nm=3.0) is None
    first, then = ahead(grid, nm=1.6), ahead(grid, nm=0.7)
    assert (first.text, first.caution) == ("TERRAIN ADVISORY", False)
    assert (then.text, then.caution) == ("TERRAIN AHEAD", True)
    assert first.points[0].lat == pytest.approx(40.25, abs=0.01)


@pytest.mark.parametrize("phase, vs, clear, low", [
    ("ENR", 0.0, 3720, 3680), ("TERM", 0.0, 3360, 3340), ("DEP", 0.0, 3110, 3090)])
def test_the_clearance_depends_on_the_phase_of_flight(grid, phase, vs, clear, low):
    """Table 11-4."""
    assert ahead(grid, alt=clear, vs=vs, phase=phase) is None
    assert ahead(grid, alt=low, vs=vs, phase=phase) is not None


def test_a_descent_that_ends_in_the_ridge_is_seen_before_it_is_low(grid):
    assert ahead(grid, alt=4000.0) is None
    assert ahead(grid, alt=4000.0, vs=-1500.0) is not None


def test_obstacles_on_the_path_alert_and_those_beside_it_do_not(grid):
    pos = destination(Point(40.25, -74.5), 180.0, 10.0)
    tower = lambda brg: tr.Obstacles([tr.Obstacle(destination(pos, brg, 1.0), 900.0, 900.0, True)])       # noqa: E731
    look = lambda o: tr.look_ahead(grid, o, pos, 0.0, 120.0, 1000.0, 0.0, "ENR")           # noqa: E731
    assert look(tower(0.0)).text == "OBSTACLE AHEAD"
    assert look(tower(60.0)) is None


def test_no_alert_just_before_landing(grid):
    """Inhibited below 200 ft within 0.5 nm of the runway, and below 125 ft within 1.0 nm (sec. 11.3)."""
    look = lambda alt, nm: tr.look_ahead(grid, tr.Obstacles(), HERE, 0.0, 90.0, alt, -100.0, "APR", threshold_nm=nm)  # noqa: E731
    assert look(150.0, 0.4) is None and look(110.0, 0.9) is None
    assert look(220.0, 2.0).text == "TOO LOW - TERRAIN"


def test_the_premature_descent_curve():
    """Figure 11-5."""
    assert tr.pda_floor_ft(0.4) == 0 and tr.pda_floor_ft(15.1) == 0
    assert tr.pda_floor_ft(5.0) == 350 and tr.pda_floor_ft(15.0) == 700
    values = [tr.pda_floor_ft(d / 10) for d in range(6, 151)]
    assert values == sorted(values)


@pytest.fixture
def g(db, grid):                                                                            # noqa: F811
    unit = Gns430(db, terrain=tr.TerrainUnit(grid, tr.Obstacles()))
    unit.load_flight_plan(["ALFA", "BRAVO", "KEND"])
    fly(unit)
    return unit


def scene(g):
    own = Ownship(pos=g._pos, track_deg=0.0, heading_deg=0.0, gs_kt=120.0, altitude_ft=2500.0)
    return Scene(own=own, nav=g._nav, panel=None, gns=g, db=g.db, magvar=-13.0, radios=RadioStack(), t=600.0)


def toward_ridge(g, nm=0.7, alt=2500.0):
    g.update(destination(Point(40.25, -74.5), 180.0, nm), 0.0, 120.0, 1.0)
    g.update_terrain(alt, 0.0, 1.0)


def test_only_a_unit_with_the_option_has_the_page(db, g):                                   # noqa: F811
    assert "TERRAIN" not in Gns430(db).cursor.pages["NAV"]
    assert g.cursor.pages["NAV"][:3] == ["Default NAV", "Map", "TERRAIN"] and len(g.cursor.pages["NAV"]) == 7
    assert "Terrain Database Versions" in [n for n, _ in g.aux_items("Utility")]
    assert "Terrain Database Versions" not in [n for n, _ in Gns430(db).aux_items("Utility")]


def test_ent_on_the_alert_window_goes_to_the_terrain_page_and_clr_stays(g):
    to(g, "Map")
    toward_ridge(g)
    assert g.terrain.popup and g.window_open
    key(g, "CLR")
    assert g.cursor.page_name == "Map" and not g.terrain.popup
    toward_ridge(g)
    assert not g.terrain.popup                          # acknowledged: the same alert does not come up again
    toward_ridge(g, nm=8.0)
    toward_ridge(g)
    key(g, "ENT")
    assert g.cursor.page_name == "TERRAIN" and not g.terrain.popup


def test_a_worse_alert_asks_again(g):
    to(g, "Map")
    toward_ridge(g, nm=1.6)
    key(g, "CLR")
    toward_ridge(g, nm=0.7)
    assert g.terrain.popup and g.terrain.alert.caution


def test_the_terrain_page_has_no_window_and_zooms_to_the_impact_point(g):
    to(g, "TERRAIN")
    g.terrain.range_nm = 50.0
    toward_ridge(g, nm=1.6)
    assert not g.terrain.popup and g.terrain.range_nm == 2.0


def test_inhibit_and_the_page_menu(g):
    to(g, "TERRAIN")
    key(g, "MNU")
    assert g._fpl_menu.options == ["Inhibit Terrain?", "View 360°?", "Hide Aviation Data?"]
    key(g, "ENT")
    toward_ridge(g)
    assert g.terrain.status() == ("TER INHB", "white") and g.terrain.alert is None
    key(g, "MNU")
    assert g._fpl_menu.current == "Enable Terrain?"
    key(g, outer=1)
    key(g, "ENT")
    assert g.terrain.wide
    key(g, "CLR")
    assert not g.terrain.aviation


def test_the_range_key_moves_the_terrain_range_on_its_page_only(g):
    to(g, "TERRAIN")
    assert g.turn_range(20.0, 1) == 20.0 and g.terrain.range_nm == 25.0
    to(g, "Map")
    assert g.turn_range(20.0, 1) == 35.0 and g.terrain.range_nm == 25.0


def test_status_without_position_or_data(g, tmp_path):
    g.update(Point(10.0, 10.0), 0.0, 120.0, 1.0)
    g.update_terrain(2500.0, 0.0, 1.0)
    assert g.terrain.status()[0] == "TER N/A"
    g.terrain.grid = tr.TerrainGrid(tmp_path / "none.bin")
    assert g.terrain.status()[0] == "TER FAIL"


@pytest.mark.parametrize("wide", [False, True])
def test_the_page_and_its_windows_draw(g, wide):
    pygame.init()
    pygame.display.set_mode((64, 64))
    screen = Screen430()
    to(g, "TERRAIN")
    g.terrain.wide = wide
    g.terrain.obstacles = tr.Obstacles([tr.Obstacle(destination(HERE, 10.0, 2.0), agl, 2450.0, lit)
                                        for agl in (300.0, 1200.0) for lit in (False, True)])
    for r in tr.RANGES_NM:
        g.terrain.range_nm = r
        toward_ridge(g)
        assert screen.draw(scene(g)).get_size() == (240, 128)
    colors = {tuple(screen.s.get_at((x, y)))[:3] for x in range(56, 239, 3) for y in range(20, 118, 3)}
    g.terrain.range_nm = 2.0
    screen.draw(scene(g))
    colors |= {tuple(screen.s.get_at((x, y)))[:3] for x in range(56, 239) for y in range(20, 118)}
    assert (240, 28, 28) in colors                      # the ridge is red
    to(g, "Map")
    toward_ridge(g, nm=8.0)
    toward_ridge(g)
    screen.draw(scene(g))
    to(g, "Utility")
    g.terrain.popup = False
    g.aux_open = "Terrain Database Versions"
    screen.draw(scene(g))


def test_a_dive_near_an_airport_is_not_taken_for_a_landing():
    grid = tr.TerrainGrid.__new__(tr.TerrainGrid)
    grid.elevation_ft = lambda p: 500
    look = lambda gs, vs: tr.look_ahead(grid, tr.Obstacles(), HERE, 0.0, gs, 1100.0, vs, "APR", threshold_nm=1.8)  # noqa: E731
    assert look(300.0, -1500.0).text == "TERRAIN AHEAD"
    assert look(110.0, -2000.0).text == "TERRAIN AHEAD"
    assert look(90.0, -500.0) is None                      # a normal base leg


def test_the_option_reaches_the_unit_from_the_command_line(monkeypatch):
    """The switch was read and then dropped before it got to the unit."""
    import main as main_mod
    from navdata.model import Airport, NavDatabase
    db = NavDatabase(source="test")
    db.add_airport(Airport("KBOS", Point(42.36, -71.01), elev_ft=20, magvar_deg=-14.0))
    monkeypatch.setattr(main_mod.navdata, "load", lambda *a, **k: db)
    monkeypatch.setattr(main_mod, "_load_obstacles", tr.Obstacles)
    pages = lambda *argv: main_mod.World(main_mod.parse_args([*argv, "--no-device"])).gns.variant.pages["NAV"]
    for argv in (["--layout", "n7153w", "--terrain"], ["--unit", "430", "--terrain"], ["--terrain"],
                 ["--unit", "530w", "--dual", "--terrain"]):
        assert pages(*argv)[2] == "TERRAIN"
    assert "TERRAIN" not in pages("--layout", "n7153w")


def test_ground_data_round_trips_and_blends(tmp_path):
    n = 120
    rows = [[25 + (c >= 60) for c in range(n)] for _ in range(n)]            # 100 ft, 120 ft east of 0.5
    tr.write(tmp_path / "g.bin", {(39, -78): tr.pack_ground(rows)}, tr.GroundGrid.magic)
    g = tr.GroundGrid(tmp_path / "g.bin")
    assert g.elevation_ft(Point(39.5, -77.8)) == pytest.approx(100.0)
    assert g.elevation_ft(Point(39.5, -77.5)) == pytest.approx(110.0)        # half way between the two
    assert g.elevation_ft(Point(39.999, -77.001)) == pytest.approx(120.0)    # the edge of the data
    assert g.elevation_ft(Point(45.0, -77.5)) is None
    assert not tr.TerrainGrid(tmp_path / "g.bin")                            # the other file's reader refuses it


def test_the_bundled_ground_matches_known_places():
    g = tr.GroundGrid()
    assert g.elevation_ft(Point(39.417, -77.374)) == pytest.approx(290, abs=40)       # Frederick
    assert g.elevation_ft(Point(46.853, -121.760)) > 13500                             # Mount Rainier
    assert g.elevation_ft(Point(36.25, -116.83)) < -200                                # Death Valley
