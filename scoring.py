"""scoring.py - a grade for each approach flown.

:class:`ScoreTracker` is fed one :class:`Sample` per loop. It notices when the airplane starts down a final approach, and
when that ends: landing, missed approach, turning away, crash, or a restart. Each becomes an :class:`ApproachResult` in
``results``. Everything else (en route, vectors, sitting on the ground) is not graded. Pure: no I/O, and ``dt``-based, so
time warp changes nothing.

The tolerances are those of the FAA's Instrument Rating - Airplane standards, FAA-S-ACS-8C (November 2023): no more than
3/4-scale deflection of the course or glideslope needle from the final approach fix (IR.VI.A.S12, IR.VI.B.S12), and
altitudes within 100 ft (IR.VI.A.S9). An item scores 70 or more when it stayed within its tolerance throughout.
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field

from navmath import along_track_nm, angle_diff, cross_track_nm, destination, great_circle_nm, initial_bearing, reciprocal

__all__ = ["ApproachResult", "Final", "Needle", "Sample", "ScoreTracker", "ils_final", "loaded_final"]

NEEDLE_TOL = 0.75            # of full scale, either needle
ALT_TOL_FT = 100.0
PASS = 70                    # an item at the edge of its tolerance
_BLIP_S = 2.0                # a needle outside for less than this is not counted as outside
_NO_NEEDLE_S = 15.0          # flagged needle allowed: the time to notice and go missed
_WRONG_SOURCE_S = 10.0       # CDI on the wrong source for longer than this is a fault
_VISUAL_FT = 200.0           # above the runway: below this it is flown by eye, and the needles are too sensitive to grade
_MIN_S = 20.0                # a shorter stretch of final is not an approach
_JOIN_NM = 1.0               # a final cannot begin closer to the runway than this
_CLIMB_FT = 400.0            # this far above the lowest point: gone around
_JUMP_NM = 0.5               # moved this far in one tick: repositioned, not flown
_CIRCLE_NM, _CIRCLE_FT = 4.0, 1500.0     # turning away from the final inside this may be circling to another runway
_ILS_FINAL_NM = 5.0          # an ILS flown without its approach loaded has no final approach fix: graded from here
_FAST_DESCENT_FPM, _LOW_FT = 1000.0, 1000.0
_WEIGHTS = {"course": 40.0, "glidepath": 40.0, "altitudes": 20.0}


@dataclass(frozen=True)
class Final:
    """The final approach to grade against."""

    name: str                                # "KFDK ILS 23"
    start: object                            # Point: the final approach fix
    end: object                              # Point: the runway threshold or missed approach point
    elev_ft: float
    source: str = ""                         # what the CDI must show: GPS | VLOC | "" (either)
    faf_index: int = -1                      # in the flight plan; -1 = the approach is not loaded
    map_index: int = -1
    floors: dict = field(default_factory=dict)      # flight plan index -> (ident, lowest altitude there)


@dataclass(frozen=True)
class Sample:
    dt: float
    pos: object
    altitude_ft: float                       # true: what a correctly set altimeter reads
    track_deg: float
    gs_kt: float
    ias_kt: float
    vs_fpm: float
    to_index: int = -1                       # the flight plan waypoint being flown to, -1 = none
    vectors: bool = False                    # vectors-to-final: fixes before the final approach fix are not flown
    final: Final | None = None               # the approach that could be being flown now
    source: str = "GPS"                      # the CDI's
    course: float | None = None              # needle, -1..+1, + = fly right; None = flagged
    glide: float | None = None               # needle, -1..+1, + = fly up; None = no glideslope
    steering: str = "by hand"
    ground: str = ""                         # LANDED | CRASHED


def _floor(leg) -> int | None:
    """The lowest altitude a procedure leg allows at its fix (ARINC 424 altitude description)."""
    if leg.alt_desc in ("-", "Y"):
        return None
    return leg.alt2_ft if leg.alt_desc in ("B", "C") else leg.alt1_ft


def loaded_final(gns, label=str) -> Final | None:
    """The approach loaded in a ``gpsnav.GpsNav``, or None without one. ``label`` words its ident."""
    wps = gns.fpl.waypoints
    faf = next((i for i, w in enumerate(wps) if w.is_faf and w.proc_kind == "approach"), None)
    if faf is None:
        return None
    end = next((i for i, w in enumerate(wps) if w.is_map and i > faf), None)
    if end is None or great_circle_nm(wps[faf].pos, wps[end].pos) < 1.0:
        return None
    airport, ident = gns._proc_airport, wps[faf].proc_ident
    apt, proc = gns.db.airport(airport), gns.db.procedure(airport, ident)
    rwy = apt.runways.get(wps[end].ident) if apt is not None else None
    elev = next((float(x.elev_ft) for x in (rwy, apt) if x is not None and x.elev_ft is not None), 0.0)
    before = {}                              # the lowest altitude at each fix, up to the missed approach point
    for legs in (proc.transitions.items() if proc is not None else ()):
        for leg in legs[1]:
            if leg.is_map:
                break
            if leg.fix_ident and _floor(leg) is not None:
                before[leg.fix_ident] = max(_floor(leg), before.get(leg.fix_ident, 0))
    floors = {i: (w.ident, before[w.ident]) for i, w in enumerate(wps[:end])
              if w.proc_kind == "approach" and not w.synthetic and w.ident in before}
    source = "VLOC" if gns.approach_is_localizer else "" if gns.approach_freq else "GPS"
    return Final(f"{airport} {label(ident)}", wps[faf].pos, wps[end].pos, elev, source, faf, end, floors)


def ils_final(receiver) -> Final | None:
    """The ILS a ``radios.NavReceiver`` is receiving, for an approach flown without loading it in the GPS."""
    ref = getattr(receiver, "gs_ref", None)
    if ref is None or not getattr(receiver, "is_localizer", False):
        return None
    threshold, elev = ref[0], ref[1]
    course = receiver.course_deg + getattr(receiver, "station_magvar", 0.0)
    return Final(f"ILS {receiver.station_ident}", destination(threshold, reciprocal(course), _ILS_FINAL_NM), threshold,
                 float(elev), "VLOC")


@dataclass(frozen=True)
class Needle:
    """How one needle was held. ``worst`` keeps its sign: + = it asked to fly right, or up."""

    average: float
    worst: float
    outside_s: float
    points: int

    @classmethod
    def grade(cls, samples: list[tuple[float, float]], lost_s: float = 0.0) -> "Needle | None":
        """``samples`` are (seconds, deflection); ``lost_s`` is time with the needle flagged."""
        total = sum(dt for dt, _ in samples)
        if total <= 0.0:
            return None
        average = sum(dt * abs(v) for dt, v in samples) / total
        rms = math.sqrt(sum(dt * v * v for dt, v in samples) / total)
        outside = sum(dt for dt, v in samples if abs(v) > NEEDLE_TOL)
        lost = lost_s if lost_s > _NO_NEEDLE_S else 0.0
        if outside > _BLIP_S or lost:
            points = round((PASS - 1) * (1.0 - min(1.0, (outside + lost) / (total + lost))))
        else:
            points = round(100.0 - (100 - PASS) * min(1.0, rms / NEEDLE_TOL))
        return cls(average, max((v for _, v in samples), key=abs), outside, points)


@dataclass(frozen=True)
class ApproachResult:
    name: str
    ending: str                              # "landed", "missed approach", ...
    score: int = 0
    course: Needle | None = None
    glidepath: Needle | None = None
    fixes: tuple = ()                        # (ident, altitude flown, lowest allowed)
    lowest_ft: float = 0.0                   # above the runway
    ias: tuple[float, float] = (0.0, 0.0)
    steering: tuple = ()                     # (who, share of the time), most first
    faults: tuple[str, ...] = ()
    notes: tuple[str, ...] = ()

    @property
    def within(self) -> bool:
        return self.score >= PASS

    def headline(self) -> str:
        return (f"{self.name}: {self.score} of 100, {'within' if self.within else 'outside'} instrument rating tolerances, "
                f"{self.ending}")

    def details(self) -> list[str]:
        out = []
        for what, n, sides in (("course needle", self.course, ("left of course", "right of course")),
                               ("glidepath needle", self.glidepath, ("low", "high"))):
            if n is not None:
                side = f" ({sides[0] if n.worst > 0 else sides[1]})" if abs(n.worst) >= 0.05 else ""
                late = f", outside 3/4 scale for {n.outside_s:.0f} s" if n.outside_s > _BLIP_S else ""
                out.append(f"{what}: average {n.average * 100:.0f}% of full scale, most {abs(n.worst) * 100:.0f}%{side}{late}")
        if self.fixes:
            out.append("altitudes: " + ", ".join(f"{i} at {a:,.0f} ft (lowest allowed {f:,.0f})" for i, a, f in self.fixes))
        who = ", ".join(f"{k} {v * 100:.0f}%" for k, v in self.steering if v >= 0.01)
        out.append(f"lowest {max(0.0, self.lowest_ft):,.0f} ft above the runway, {self.ias[0]:.0f} to {self.ias[1]:.0f} kt, "
                   f"steered {who}")
        return out + [f"outside tolerances: {f}" for f in self.faults] + [f"note: {n}" for n in self.notes]

    def lines(self) -> list[str]:
        return [self.headline()] + [f"  {d}" for d in self.details()]


def _altitude_points(fixes) -> int | None:
    if not fixes:
        return None
    short = max(0.0, max(floor - alt for _, alt, floor in fixes))
    if short <= ALT_TOL_FT:
        return round(100.0 - (100 - PASS) * short / ALT_TOL_FT)
    return max(0, round(PASS - 1 - (short - ALT_TOL_FT) / 5.0))


class _Attempt:
    """One final approach being flown."""

    def __init__(self, final: Final):
        self.final = final
        self.length_nm = great_circle_nm(final.start, final.end)
        self.samples: list[Sample] = []      # the needles count up to `graded`
        self.graded: int | None = None
        self.low_ft = math.inf
        self.low_at = 0                      # the last sample near the lowest point: what follows is the climb out
        self.circling = False
        self.was_index = -1

    def place(self, s: Sample) -> tuple[float, float, float]:
        """Along the final from its start, off to the side, and how far the track is from its course."""
        f = self.final
        return (along_track_nm(f.start, f.end, s.pos), abs(cross_track_nm(f.start, f.end, s.pos)),
                abs(angle_diff(s.track_deg, initial_bearing(f.start, f.end))))

    def joined(self, s: Sample) -> bool:
        f = self.final
        if 0 <= s.to_index < f.faf_index and not (s.source == f.source == "VLOC"):
            return False                     # on its way to an earlier fix, and only passing over the final
        along, side, off = self.place(s)
        return 0.0 <= along <= self.length_nm - _JOIN_NM and side < 1.0 and off < 60.0

    def add(self, s: Sample) -> str:
        """Take one sample; returns how the approach ended, or "" while it goes on."""
        height = s.altitude_ft - self.final.elev_ft
        self.samples.append(s)
        if height < self.low_ft:
            self.low_ft = height
        if height <= self.low_ft + 20.0:
            self.low_at = len(self.samples)
        was, self.was_index = self.was_index, s.to_index
        if s.ground == "CRASHED":
            return "crashed"
        if s.ground or (s.gs_kt < 40.0 and height < 150.0):       # X-Plane's own landing has no LANDED
            return "landed after circling" if self.circling else "landed"
        along, side, off = self.place(s)
        if self.graded is None and (height < _VISUAL_FT or along > self.length_nm):
            self.graded = len(self.samples)
        if height > self.low_ft + _CLIMB_FT:
            return "missed approach"
        if self.final.map_index >= 0 and 0 <= was <= self.final.map_index < s.to_index:
            return "missed approach"
        near = great_circle_nm(s.pos, self.final.end) < _CIRCLE_NM and height < _CIRCLE_FT
        if self.circling:
            return "" if near else "broken off while circling"
        if side > 2.0 or off > 90.0 or along > self.length_nm + 1.0:
            if not near:
                return f"broken off {great_circle_nm(s.pos, self.final.end):.1f} nm from the runway"
            self.circling = True
            self.graded = self.graded or len(self.samples)
        return ""

    def result(self, ending: str, fixes) -> ApproachResult | None:
        climbed = ending not in ("landed", "landed after circling", "crashed")
        flown = self.samples[:min(self.graded or len(self.samples), self.low_at if climbed else len(self.samples))]
        if sum(s.dt for s in flown) < _MIN_S and ending != "crashed":
            return None
        f = self.final
        course = Needle.grade([(s.dt, s.course) for s in flown if s.course is not None],
                              sum(s.dt for s in flown if s.course is None))
        glide = Needle.grade([(s.dt, s.glide) for s in flown if s.glide is not None])
        if glide is not None:                # the step-down fixes past the final approach fix are for flying without one
            fixes = {i: v for i, v in fixes.items() if i <= f.faf_index}
        fixes = tuple(fixes[i] for i in sorted(fixes))
        faults, notes = [], []
        if f.source:
            wrong = sum(s.dt for s in flown if s.source != f.source)
            if wrong > _WRONG_SOURCE_S:
                faults.append(f"CDI on {'GPS' if f.source == 'VLOC' else 'VLOC'} for {wrong:.0f} s of an approach flown on {f.source}")
        lost = sum(s.dt for s in flown if s.course is None)
        if course is None:
            faults.append("no course needle on the final approach")
        elif lost > _NO_NEEDLE_S:
            faults.append(f"course needle flagged for {lost:.0f} s")
        sink = max((-s.vs_fpm for s in self.samples if s.altitude_ft - f.elev_ft < _LOW_FT), default=0.0)
        if sink > _FAST_DESCENT_FPM + 50.0:
            notes.append(f"descending {sink:,.0f} ft/min below 1,000 ft")
        items = {"course": course.points if course else None, "glidepath": glide.points if glide else None,
                 "altitudes": _altitude_points(fixes)}
        items = {k: v for k, v in items.items() if v is not None}
        weight = sum(_WEIGHTS[k] for k in items)
        score = round(sum(_WEIGHTS[k] * v for k, v in items.items()) / weight) if weight else 0
        worst = min(items.values(), default=0)
        if worst < PASS:                     # one item outside its tolerance is not made up for by the others
            score = min(score, worst)
        if faults:
            score = min(score, PASS - 1)
        if ending == "crashed" or course is None:
            score = 0
        by: dict[str, float] = {}
        for s in self.samples:
            by[s.steering] = by.get(s.steering, 0.0) + s.dt
        total = sum(by.values()) or 1.0
        speeds = [s.ias_kt for s in flown] or [0.0]
        return ApproachResult(f.name, ending, score, course, glide, fixes, self.low_ft, (min(speeds), max(speeds)),
                              tuple(sorted(((k, v / total) for k, v in by.items()), key=lambda kv: -kv[1])),
                              tuple(faults), tuple(notes))


class ScoreTracker:
    def __init__(self) -> None:
        self.results: list[ApproachResult] = []
        self._clear()

    def _clear(self) -> None:
        self._attempt: _Attempt | None = None
        self._left = True                    # off the final since the last attempt ended, so a new one can begin
        self._pos = None
        self._fixes: dict[int, tuple] = {}   # flight plan index -> (ident, altitude when last flown to, lowest allowed)
        self._name = ""

    def new_attempt(self) -> None:
        """The airplane is about to be put somewhere else: close what was being flown and start clean."""
        self._close("restarted")
        self._clear()

    def finish(self) -> list[ApproachResult]:
        """The session ends. Returns every approach flown."""
        self._close("still flying at the end")
        return self.results

    def _close(self, ending: str) -> None:
        if self._attempt is not None:
            result = self._attempt.result(ending, self._fixes)
            if result is not None:
                self.results.append(result)
        self._attempt, self._left, self._fixes = None, False, {}

    def sample(self, s: Sample) -> None:
        if self._pos is not None and great_circle_nm(self._pos, s.pos) > max(_JUMP_NM, s.gs_kt * s.dt / 1800.0):
            self.new_attempt()
        self._pos = s.pos
        if self._attempt is not None:
            self._note_altitude(s, self._attempt.final)
            ending = self._attempt.add(s)
            if ending:
                self._close(ending)
            return
        if s.final is None or s.ground:
            return
        if s.final.name != self._name:
            self._name, self._fixes = s.final.name, {}
        self._note_altitude(s, s.final)
        attempt = _Attempt(s.final)
        if not attempt.joined(s):
            self._left = True
        elif self._left and s.altitude_ft > s.final.elev_ft + _VISUAL_FT:
            self._attempt = attempt
            attempt.add(s)

    def _note_altitude(self, s: Sample, final: Final) -> None:
        """The altitude at a fix is the last one while it was the fix flown to."""
        floor = final.floors.get(s.to_index)
        if floor is not None and not (s.vectors and s.to_index < final.faf_index):
            self._fixes[s.to_index] = (floor[0], s.altitude_ft, floor[1])
