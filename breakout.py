"""breakout.py - what the pilot would see out of the window near the airport (F150).

The trainer draws no outside view, so near the landing airport a status line says it in words: in cloud, broken out,
approach lights in sight, runway in sight. The ceiling and visibility come from the airport's METAR, or the nearest one,
or are set by hand. Pure: positions, altitudes (true, MSL) and reports in, text out; no clock and no files.
"""

from __future__ import annotations

import math
import random
import re
from dataclasses import dataclass

from navmath import Point, angle_diff, destination, great_circle_nm, initial_bearing, reciprocal, runway_distance_nm

__all__ = ["Sky", "Lookout", "parse_range", "lights_length_ft", "RANGE_NM"]

RANGE_NM = 15.0                # the line shows this close to the airport
STATION_NM = 30.0              # a METAR further from the airport than this says nothing about its weather
VIEW_DEG = 110.0               # to each side of the nose: what the windshield and side windows show
DEFAULT_VIS_SM = 10.0          # no visibility reported
_JUMP_NM = 2.0                 # moved this far in one step: put back to fly the approach again
_BASE_EDGE_FT = 20.0           # so the line does not flicker at the cloud base
_SM_NM = 1609.344 / 1852.0
_FT_NM = 1.0 / 6076.115

# Lengths of the approach light systems (AIM 2-1-1, Figure 2-1-1), by NASR's APCH_LGT_SYSTEM_CODE. Lead-in lights and
# the rest count as none.
_LONG = {"ALSAF": 3000, "ALSF1": 2400, "ALSF2": 2400, "MALSR": 2400, "SSALR": 2400, "SSALSR": 2400}
_SHORT = {"MALS": 1400, "MALSF": 1400, "SSALS": 1400, "SSALF": 1400, "SALS": 1500, "SALSF": 1500, "ODALS": 1500}
_ILS_LIGHTS_FT = 2400.0        # no lighting data: a runway with an ILS is taken to have the usual system


def lights_length_ft(airport, runway) -> float:
    """How far the approach lights reach out from ``runway``'s threshold; 0 without any."""
    code = airport.approach_lights.get(runway.number)
    if code is None:
        return _ILS_LIGHTS_FT if runway.ils_category > 0 else 0.0
    code = re.sub(r"[^A-Z0-9]", "", code.upper())
    return float(_LONG.get(code) or _SHORT.get(code) or 0.0)


def _number(text: str) -> float:
    num, _, den = text.strip().partition("/")
    return float(num) / float(den) if den else float(num)


def parse_range(text, name: str) -> tuple[float, float] | None:
    """``"300"``, ``"1/2"`` or ``"200-600"`` as lowest and highest; ``None`` when blank."""
    text = str(text if text is not None else "").strip()
    if not text:
        return None
    try:
        parts = [_number(p) for p in text.split("-")]
        lo, hi = (parts * 2)[:2] if len(parts) == 1 else parts
    except (ValueError, ZeroDivisionError):
        raise ValueError(f"{name} must be a number or a range such as 200-600, not {text!r}") from None
    if not 0.0 <= lo <= hi or not math.isfinite(hi):
        raise ValueError(f"{name} must go up from 0 or more, not {text!r}")
    return lo, hi


def _miles(sm: float) -> str:
    """1.5 as ``1 1/2``, the way a METAR gives visibility."""
    eighths = round(sm * 8)
    if sm >= 3 or not eighths % 8:
        return f"{sm:.0f}"
    whole, part = divmod(eighths, 8)
    cut = math.gcd(part, 8)
    return (f"{whole} " if whole else "") + f"{part // cut}/{8 // cut}"


@dataclass(frozen=True, slots=True)
class Sky:
    """One station's ceiling (feet above it, ``None`` = no ceiling) and visibility (statute miles)."""

    station: str
    pos: Point
    elev_ft: float
    ceiling_ft: float | None
    visibility_sm: float | None


class Lookout:
    """Follows one flight. ``state`` is "" (too far out), "no weather", "cloud", "clear", "lights" or "runway"."""

    def __init__(self, ceiling: tuple[float, float] | None = None, visibility: tuple[float, float] | None = None,
                 rng: random.Random | None = None):
        self._ceiling, self._visibility = ceiling, visibility
        self._rng = rng or random.Random()
        self._pos: Point | None = None
        self.state = self.text = self.weather = ""
        self.new_weather()

    def new_weather(self) -> None:
        """Pick again from the ranges set by hand."""
        self.ceiling_ft = None if self._ceiling is None else round(self._rng.uniform(*self._ceiling), -1)
        self.visibility_sm = None if self._visibility is None else self._rng.uniform(*self._visibility)

    def _sky(self, airport, reports) -> tuple[Sky | None, str]:
        """The weather at ``airport`` and how the line words it."""
        near = min(((great_circle_nm(airport.pos, r.pos), i) for i, r in enumerate(reports)), default=None)
        metar = reports[near[1]] if near is not None and near[0] <= STATION_NM else None
        if metar is None and self.ceiling_ft is None and self.visibility_sm is None:
            return None, ""
        base = None if metar is None or metar.ceiling_ft is None else metar.elev_ft + metar.ceiling_ft
        vis = None if metar is None else metar.visibility_sm
        elev = float(airport.elev_ft or 0.0)
        if self.ceiling_ft is not None:
            base = elev + self.ceiling_ft
        if self.visibility_sm is not None:
            vis = self.visibility_sm
        sky = Sky(airport.ident, airport.pos, elev, None if base is None else base - elev,
                  DEFAULT_VIS_SM if vis is None else vis)
        if any(r is not None and r[0] != r[1] for r in (self._ceiling, self._visibility)):
            return sky, ""                             # drawn at random: finding out is the exercise
        by_hand = self.ceiling_ft is not None or self.visibility_sm is not None
        who = airport.ident if by_hand else metar.station
        ceiling = "NO CEILING" if sky.ceiling_ft is None else f"CEILING {max(0.0, sky.ceiling_ft):.0f}"
        return sky, f"{who} {ceiling} VIS {_miles(sky.visibility_sm)}"

    def update(self, pos: Point, alt_ft: float, heading_deg: float, airport, runway_ident: str, reports) -> None:
        """``runway_ident`` ("RW08") is the approach's own; "" looks for any runway of ``airport``."""
        if self._pos is not None and great_circle_nm(self._pos, pos) > _JUMP_NM:
            self.new_weather()
            self.state = ""
        self._pos = pos
        if airport is None or great_circle_nm(pos, airport.pos) > RANGE_NM:
            if self.state:
                self.new_weather()                     # the next approach gets its own
            self.state = self.text = self.weather = ""
            return
        sky, self.weather = self._sky(airport, reports)
        if sky is None:
            self.state, self.text = "no weather", f"NO METAR NEAR {airport.ident}"
            return
        if sky.ceiling_ft is not None:
            edge = _BASE_EDGE_FT if self.state == "cloud" else -_BASE_EDGE_FT if self.state in ("clear", "lights", "runway") else 0.0
            if alt_ft >= sky.elev_ft + sky.ceiling_ft - edge:
                self.state, self.text = "cloud", "IN CLOUD"
                return
        one = airport.runways.get(runway_ident)
        runways = [one] if one is not None else list(airport.runways.values())
        up = (alt_ft - sky.elev_ft) * _FT_NM
        name = f"RUNWAY {one.number}" if one is not None else "RUNWAY"
        reach = sky.visibility_sm * _SM_NM
        if any(self._sees(pos, heading_deg, airport, r, 0.0, up, reach * (1.05 if self.state == "runway" else 1.0)) for r in runways):
            self.state, self.text = "runway", f"{name} IN SIGHT"
        elif any(self._sees(pos, heading_deg, airport, r, lights_length_ft(airport, r), up,
                            reach * (1.05 if self.state == "lights" else 1.0)) for r in runways if lights_length_ft(airport, r)):
            self.state, self.text = "lights", "APPROACH LIGHTS IN SIGHT"
        else:
            self.state = "clear"
            self.text = ("BROKEN OUT, " if sky.ceiling_ft is not None else "") + f"{name} NOT IN SIGHT"

    @staticmethod
    def _sees(pos: Point, heading: float, airport, rwy, lights_ft: float, up_nm: float, reach_nm: float) -> bool:
        """Whether any of the runway, or of the ``lights_ft`` in front of it, is near enough and not behind."""
        true = rwy.bearing_deg + airport.magvar_deg
        if lights_ft:
            start, length = destination(rwy.threshold, reciprocal(true), lights_ft * _FT_NM), lights_ft
        else:
            start, length = rwy.threshold, float(rwy.length_ft or 0.0)
        if math.hypot(runway_distance_nm(start, true, length, pos), up_nm) > reach_nm:
            return False
        ends = (start, destination(start, true, length * _FT_NM))
        return any(abs(angle_diff(heading, initial_bearing(pos, e))) <= VIEW_DEG for e in ends)
