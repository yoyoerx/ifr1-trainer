"""restart.py - where to put the airplane to fly the loaded approach again (F153).

Works out the places; `main.World.restart` moves the airplane there. Two kinds: a few miles before the initial approach
fix, in line with the first leg, and on a vector to the final approach course from either side. No I/O, no state.
"""
from __future__ import annotations

import math
from dataclasses import dataclass

from navmath import Point, angle_diff, arc_track, destination, great_circle_nm, initial_bearing, norm360, reciprocal

__all__ = ["KINDS", "Place", "approach_fixes", "first_course", "published_ft", "before_iaf", "on_vectors"]

KINDS = ("iaf", "left", "right")
IAF_NM = 5.0                     # how far before the initial approach fix
INTERCEPT_DEG = 30.0             # of the track, the most allowed 2 miles or more outside the approach gate (FAA JO 7110.65, 5-9-2)
VECTOR_NM = 5.0                  # flown on the vector before the final approach course comes in
GATES_NM = (3.0, 5.0, 8.0, 12.0)     # where it meets the course, before the final approach fix; the gate is a mile out, and 5-9-1 asks for 2 more
CLEARANCE_FT = 1000.0            # above the highest ground around: an estimate, not a minimum vectoring altitude
_FT_PER_NM = 300.0               # a 3 degree path, to stay below it where the course is met
_NO_ALTITUDE_FT = 2000.0         # above the field, for an approach without altitudes


@dataclass(frozen=True, slots=True)
class Place:
    kind: str
    pos: Point
    track: float                 # true
    altitude_ft: float           # as the altimeter reads with the right setting
    fix: str
    heading_mag: float | None = None        # the vector, rounded as a controller gives it; None: whatever holds the track


def approach_fixes(wps) -> tuple[int | None, int | None]:
    """Where the loaded approach starts and its final approach fix, as indexes into the flight plan."""
    idx = [i for i, w in enumerate(wps) if w.proc_kind == "approach"]
    faf = next((i for i in idx if wps[i].is_faf), None)
    iaf = next((i for i in idx if wps[i].is_iaf), None)
    if iaf is None and idx and not wps[idx[0]].is_faf and not wps[idx[0]].synthetic:
        iaf = idx[0]                              # a transition from a fix that is not marked as an IAF
    if iaf is not None and faf is not None and iaf >= faf:
        iaf = None
    return iaf, faf


def first_course(wps, i: int) -> float | None:
    """The true course flown away from waypoint ``i``; into a hold there, its inbound course, for a direct entry."""
    at = wps[i]
    if at.hold and at.hold_inbound_true is not None:
        return at.hold_inbound_true
    nxt = next((w for w in wps[i + 1:] if great_circle_nm(at.pos, w.pos) > 0.1), None)
    if nxt is None:
        return None
    if nxt.arc_centre is not None:
        return arc_track(nxt.arc_centre, nxt.arc_turn, at.pos)
    return initial_bearing(at.pos, nxt.pos)


def published_ft(proc, ident: str, *, faf: bool = False) -> float | None:
    """The altitude the procedure gives at a fix, the lower one of a block."""
    if proc is None:
        return None
    found = []
    for legs in proc.transitions.values():
        for n, leg in enumerate(legs):
            if leg.fix_ident == ident and (leg.is_faf if faf else not leg.is_map):
                # a start without an altitude: the next one is that segment's minimum
                given = leg if leg.alt1_ft or faf else next((x for x in legs[n + 1:] if x.alt1_ft and not x.is_map), leg)
                if given.alt1_ft:
                    found.append((not leg.is_iaf, n, given))
    leg = min(found, key=lambda f: f[:2])[2] if found else None
    return None if leg is None else float(leg.alt2_ft if leg.alt_desc == "B" and leg.alt2_ft else leg.alt1_ft)


def _no_altitude_ft(field_ft: float) -> float:
    return 100.0 * math.ceil((field_ft + _NO_ALTITUDE_FT) / 100.0)


def _clear_ft(ground, points) -> float:
    """The lowest hundred that clears the highest ground within 3 nm of these points."""
    tops = [ground(destination(p, b, d)) for p in points for b, d in [(0.0, 0.0)] + [(k * 45.0, r) for k in range(8) for r in (1.5, 3.0)]]
    top = max((t for t in tops if t is not None), default=None)
    return 0.0 if top is None else 100.0 * math.ceil((top + CLEARANCE_FT) / 100.0)


def _between(a: Point, b: Point) -> list[Point]:
    d, brg = great_circle_nm(a, b), initial_bearing(a, b)
    n = max(1, math.ceil(d / 2.0))
    return [destination(a, brg, d * k / n) for k in range(n + 1)]


def before_iaf(wps, i: int, proc, ground, field_ft: float) -> Place | None:
    """In line with the approach's first leg, `IAF_NM` before its first fix."""
    course = first_course(wps, i)
    if course is None:
        return None
    fix = wps[i]
    pos = destination(fix.pos, reciprocal(course), IAF_NM)
    alt = max(published_ft(proc, fix.ident) or _no_altitude_ft(field_ft), _clear_ft(ground, _between(pos, fix.pos)))
    return Place("iaf", pos, initial_bearing(pos, fix.pos), alt, fix.ident)


def on_vectors(side: str, fix, course: float, proc, ground, field_ft: float, magvar: float, track_of) -> Place:
    """On a heading that meets the final approach course outside the fix, coming from its ``side``. ``track_of`` gives the
    true track a true heading makes at an altitude, in the wind there, so that the wind does not move the meeting point."""
    sign = 1.0 if side == "left" else -1.0
    at_fix = published_ft(proc, fix.ident, faf=True) or _no_altitude_ft(field_ft)

    def vector(alt: float) -> tuple[float, float]:
        """(heading, true track): the multiple of 10 degrees whose track cuts the course most, within the limit."""
        cuts = []
        for h in range(10, 361, 10):
            track = track_of(norm360(h + magvar), alt)
            cuts.append((sign * angle_diff(track, course), float(h), track))
        return max(c for c in cuts if c[0] <= INTERCEPT_DEG + 0.5)[1:]

    for gate in GATES_NM:
        meet, alt = destination(fix.pos, reciprocal(course), gate), at_fix
        for _ in range(2):                        # the height depends on the place, and the wind on the height
            heading, track = vector(alt)
            pos = destination(meet, reciprocal(track), VECTOR_NM)
            alt = max(at_fix, _clear_ft(ground, _between(pos, meet)))
        if alt <= at_fix + _FT_PER_NM * (gate - 1.0):
            break                                 # still below the glideslope where it meets the course
    return Place(side, pos, track, alt, fix.ident, heading)
