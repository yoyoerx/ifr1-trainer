"""planner_plans.py - the flights saved in the planner (`batc/`), put in the Flight Plan Catalog of the units.

The planner writes them to ``data/batc/trainer-plans.json`` as waypoints; `main` polls that file, so a flight saved while
the trainer runs shows up too. A unit keeps its own copies (`unit_memory`), and the pilot can edit or delete them there:

* saved again in the planner: the unit gets the new version;
* deleted on the unit: stays deleted until it is saved again in the planner;
* deleted in the planner: deleted on the unit, unless it was edited there.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

from gpsnav import FlightPlan, GpsNav, PlanWaypoint
from navmath import Point, cross_track_nm
from stored_plans import COMMENT_CELLS, auto_comment

FILE_NAME = "trainer-plans.json"     # in data/batc


def comment_for(name: str) -> str:
    """The planner's name in the letters and length of a comment line."""
    return " ".join(re.sub(r"[^A-Z0-9/.-]+", " ", name.upper()).split())[:COMMENT_CELLS].rstrip()


def thin(waypoints: list, limit: int) -> list:
    """At most ``limit`` waypoints: the ones that bend the route least go first, and never the first or last."""
    out = list(waypoints)
    while len(out) > max(2, limit):
        out.pop(min(range(1, len(out) - 1), key=lambda i: abs(cross_track_nm(out[i - 1].pos, out[i + 1].pos, out[i].pos))))
    return out


def _mark(plan: FlightPlan) -> list:
    """What tells an edited plan from the one that was put in. A list, as JSON gives it back."""
    return [plan.comment, *([w.ident, round(w.pos.lat, 5), round(w.pos.lon, 5)] for w in plan.waypoints)]


def _read(path: Path) -> dict[str, tuple[float, list[PlanWaypoint]]]:
    """Name -> (when it was saved, waypoints)."""
    out = {}
    for d in json.loads(path.read_text(encoding="utf-8"))["plans"]:
        wps = [PlanWaypoint(str(w["ident"]), Point(float(w["lat"]), float(w["lon"])), str(w["kind"])) for w in d["waypoints"]]
        if wps:
            out[str(d["name"])] = (float(d["saved"]), wps)
    return out


def sync(unit: GpsNav, plans: dict) -> list[str]:
    """Bring one unit's catalog up to date; the names that found no empty place come back."""
    cat, seen = unit.fpl_catalog, unit.planner_seen

    def place(name):
        return next((i for i, p in enumerate(cat) if p is not None and p.source == name), None)

    for name in [n for n in seen if n not in plans]:
        i = place(name)
        if i is not None:
            if _mark(cat[i]) == seen[name]["plan"]:
                cat[i] = None
            else:
                cat[i].source = ""                     # edited on the unit: now the pilot's own
        del seen[name]
    left_out = []
    for name, (saved, wps) in plans.items():
        wps = thin(wps, unit.variant.plan_max)
        new = FlightPlan(wps, 1, comment=comment_for(name) or auto_comment(wps), source=name)
        old, i = seen.get(name), place(name)
        if old is not None and saved <= old["saved"]:
            if i is None or _mark(cat[i]) != old["plan"] or _mark(new) == old["plan"]:
                continue                               # deleted or edited on the unit, or nothing new
        if i is None:
            i = next((k for k, p in enumerate(cat) if p is None), None)
        if i is None:
            left_out.append(name)
            continue
        cat[i] = new
        seen[name] = {"saved": saved, "plan": _mark(new)}
    return left_out


class PlannerPlans:
    def __init__(self, path: Path, units):
        self.path, self.units = Path(path), [u for u in units if u is not None]
        self._stamp = None                             # of the file as last read
        self._plans: dict = {}
        self._todo: dict[int, bool] = {}               # units still to do -> tell the pilot if the catalog is full
        self._waiting: dict[int, list[str]] = {}       # no empty place for these yet

    def poll(self) -> None:
        """Cheap when nothing changed: one look at the file's date."""
        try:
            st = self.path.stat()
            stamp = (st.st_mtime_ns, st.st_size)
            if stamp != self._stamp:
                self._plans = _read(self.path)
                self._stamp = stamp
                self._todo = dict.fromkeys(range(len(self.units)), True)
        except FileNotFoundError:
            return
        except (OSError, ValueError, TypeError, KeyError) as exc:
            if self._stamp != "bad":
                print(f"note: could not read the planner's flights ({exc})")
            self._stamp = "bad"
            return
        for k, unit in enumerate(self.units):
            if k not in self._todo and self._waiting.get(k) and None in unit.fpl_catalog:
                self._todo[k] = False
            if k not in self._todo or unit.catalog_in_use():
                continue
            tell = self._todo.pop(k)
            self._waiting[k] = sync(unit, self._plans)
            if tell and self._waiting[k]:
                unit.messages.append("FLIGHT PLAN CATALOG FULL")
                print(f"note: no empty place in the {unit.variant.name}'s catalog for: {', '.join(self._waiting[k])}")


__all__ = ["FILE_NAME", "PlannerPlans", "comment_for", "sync", "thin"]
