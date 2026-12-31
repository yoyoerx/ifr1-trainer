"""unit_memory.py - what a GNS keeps when it is switched off: user waypoints and stored flight plans, in a JSON file.

`main` makes one for the units on the panel; each has its own memory, as two real units do. Written when something
changed, and swapped in whole, so a crash cannot leave half a file.
"""

from __future__ import annotations

import json
from dataclasses import asdict, fields
from pathlib import Path

from gpsnav import FlightPlan, PlanWaypoint
from navdata.model import Point

FILE_NAME = "gns-memory.json"
_FIELDS = {f.name: f for f in fields(PlanWaypoint)}
_POINTS = ("pos", "arc_centre")


def _pack(plan: FlightPlan | None) -> dict | None:
    if plan is None:
        return None
    rows = []
    for w in plan.waypoints:
        d = asdict(w)
        rows.append({k: v for k, v in d.items() if k in ("ident", "pos", "kind") or v != _FIELDS[k].default})
    return {"comment": plan.comment, "waypoints": rows}


def _unpack(d, same_cycle: bool) -> FlightPlan | None:
    """A stored plan; procedures of an older data cycle are left out, as on the unit after a new data card."""
    if not isinstance(d, dict):
        return None
    wps = []
    for r in d.get("waypoints", ()):
        r = {k: v for k, v in r.items() if k in _FIELDS}
        for k in _POINTS:
            if r.get(k) is not None:
                r[k] = Point(float(r[k]["lat"]), float(r[k]["lon"]))
        w = PlanWaypoint(**r)
        if same_cycle or not w.proc_kind:
            wps.append(w)
    return FlightPlan(wps, 1, comment=str(d.get("comment", "")))


class UnitMemory:
    def __init__(self, path: Path, units, cycle: str = ""):
        self.path, self.units, self.cycle = Path(path), [u for u in units if u is not None], cycle
        self._warned = False
        self._load()
        self._saved = self._text()

    def _load(self) -> None:
        try:
            rows = json.loads(self.path.read_text(encoding="utf-8"))["units"]
        except (OSError, ValueError, TypeError, KeyError):
            rows = []                              # no file yet, or not ours
        self._others = rows[len(self.units):] if isinstance(rows, list) else []     # the second unit's, without --dual
        for unit, d in zip(self.units, rows if isinstance(rows, list) else ()):
            try:
                unit.set_user_store(d.get("user_waypoints"))
                same = d.get("cycle") == self.cycle
                plans = [_unpack(p, same) for p in d.get("flight_plans", ())][:len(unit.fpl_catalog)]
                unit.fpl_catalog[:len(plans)] = plans
            except (AttributeError, TypeError, ValueError, KeyError) as exc:
                print(f"note: could not read all of {self.path.name} ({exc})")

    def _text(self) -> str:
        rows = [{"cycle": self.cycle, "user_waypoints": u.user_store(), "flight_plans": [_pack(p) for p in u.fpl_catalog]}
                for u in self.units]
        return json.dumps({"units": rows + self._others}, indent=1)

    def save(self) -> None:
        text = self._text()
        if text == self._saved:
            return
        tmp = self.path.with_suffix(".tmp")
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(text, encoding="utf-8")
            tmp.replace(self.path)
            self._saved = text
        except OSError as exc:
            if not self._warned:
                print(f"note: could not save user waypoints and stored flight plans ({exc})")
            self._warned = True


__all__ = ["FILE_NAME", "UnitMemory"]
