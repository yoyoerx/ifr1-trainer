"""Flights saved in the planner, in the units' Flight Plan Catalog (planner_plans.py)."""

import json
import os

import pytest

import planner_plans
from gns430 import Gns430
from gns530 import Gns530W
from gpsnav import CATALOG_SIZE, PlanWaypoint
from navdata.model import NavDatabase
from navmath import Point
from planner_plans import PlannerPlans, comment_for, thin
from unit_memory import UnitMemory


@pytest.fixture
def path(tmp_path):
    return tmp_path / planner_plans.FILE_NAME


def _write(path, *flights):
    """Each flight: (name, saved, idents)."""
    old = path.stat().st_mtime_ns if path.exists() else 0
    path.write_text(json.dumps({"plans": [
        {"name": n, "saved": t, "waypoints": [{"ident": w, "kind": "wpt", "lat": 40.0 + i, "lon": -77.0} for i, w in enumerate(ids)]}
        for n, t, ids in flights]}))
    os.utime(path, ns=(old + 10**9, old + 10**9))


def _plans(unit):
    return {p.comment: [w.ident for w in p.waypoints] for p in unit.fpl_catalog if p is not None}


def test_saved_flights_are_recalled_from_the_catalog(path):
    a, b = Gns430(NavDatabase()), Gns530W(NavDatabase())
    pp = PlannerPlans(path, [a, b, None])
    pp.poll()                                                     # no planner, no file
    _write(path, ("Home to Hagerstown!", 1, ["K2W2", "EMI", "KHGR"]))
    pp.poll()
    assert _plans(a) == _plans(b) == {"HOME TO HAGERSTO": ["K2W2", "EMI", "KHGR"]}
    assert a.catalog_load(0) and [w.ident for w in a.fpl.waypoints] == ["K2W2", "EMI", "KHGR"]


def test_who_wins_when_both_sides_change(path):
    g = Gns430(NavDatabase())
    pp = PlannerPlans(path, [g])
    _write(path, ("A", 1, ["X", "Y"]), ("B", 1, ["X", "Z"]), ("C", 1, ["Y", "Z"]), ("D", 1, ["Y", "X"]))
    pp.poll()
    g.catalog_delete(0)
    g.fpl_catalog[1].waypoints.pop()
    g.catalog_set_comment(2, "MINE")
    _write(path, ("A", 1, ["X", "Y"]), ("B", 2, ["X", "Q"]), ("D", 1, ["Y", "X", "W"]))
    pp.poll()
    # A deleted here: stays so. B saved again: new. C gone there but edited here: kept. D same save, route read anew.
    assert _plans(g) == {"B": ["X", "Q"], "MINE": ["Y", "Z"], "D": ["Y", "X", "W"]}
    _write(path, ("A", 3, ["X", "Y"]))
    pp.poll()
    assert _plans(g) == {"A": ["X", "Y"], "MINE": ["Y", "Z"]}


def test_deletions_last_between_runs(path, tmp_path):
    a, b = Gns430(NavDatabase()), Gns430(NavDatabase())
    mem = UnitMemory(tmp_path / "m.json", [a])
    _write(path, ("A", 1, ["X", "Y"]), ("B", 1, ["X", "Z"]))
    PlannerPlans(path, [a]).poll()
    a.catalog_delete(0)
    mem.save()
    UnitMemory(tmp_path / "m.json", [b])
    PlannerPlans(path, [b]).poll()
    assert _plans(b) == {"B": ["X", "Z"]}
    _write(path)
    PlannerPlans(path, [b]).poll()
    assert _plans(b) == {}


def test_a_full_catalog_takes_the_rest_when_a_place_is_free(path):
    g = Gns430(NavDatabase())
    g.open_stored(0)                                              # the pilot is in the catalog: wait
    _write(path, *((f"P{i}", 1, ["X", "Y"]) for i in range(CATALOG_SIZE + 1)))
    pp = PlannerPlans(path, [g])
    pp.poll()
    assert _plans(g) == {"": []}
    g.close_stored()
    pp.poll()
    pp.poll()
    assert len(_plans(g)) == CATALOG_SIZE and g.messages == ["FLIGHT PLAN CATALOG FULL"]
    g.catalog_delete(3)
    pp.poll()
    assert g.fpl_catalog[3].comment == f"P{CATALOG_SIZE}"


def test_a_long_route_keeps_its_ends_and_bends(path):
    wps = [PlanWaypoint(f"W{i}", Point(40.0, -80.0 + i * 0.1)) for i in range(40)]
    wps[20] = PlanWaypoint("BEND", Point(41.0, -78.0))
    got = [w.ident for w in thin(wps, 31)]
    assert len(got) == 31 and got[0] == "W0" and got[-1] == "W39" and "BEND" in got
    a, b = Gns430(NavDatabase()), Gns530W(NavDatabase())
    _write(path, ("LONG", 1, [f"W{i}" for i in range(40)]))
    PlannerPlans(path, [a, b]).poll()
    assert (len(a.fpl_catalog[0].waypoints), len(b.fpl_catalog[0].waypoints)) == (31, 40)


def test_a_damaged_file_changes_nothing(path):
    g = Gns430(NavDatabase())
    pp = PlannerPlans(path, [g])
    _write(path, ("A", 1, ["X", "Y"]))
    pp.poll()
    path.write_text('{"plans": [{}]}')
    pp.poll()
    assert _plans(g) == {"A": ["X", "Y"]}


def test_comment_uses_the_units_letters():
    assert comment_for("  2W2 - KHGR (ILS 27), night") == "2W2 - KHGR ILS 2"
