"""Weather for a plan, through the trainer's own ``datasrc.wx`` fetchers and ``data/wx`` cache.

METAR / TAF per airport, and winds + temperatures aloft per *position*:
``wind_points`` picks whole-degree points along the route, each gets an hourly
point forecast, and every fix uses the nearest point's ``WindsAloftProfile`` for
the hour the flight passes it. All network access stays in ``datasrc.wx``; a
failed fetch falls back to the cached report while it is still usable, and the
reason ends up in ``problems`` rather than raising.
"""

from __future__ import annotations

import datetime as dt
import re
import time
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path

from datasrc import wx
from navmath import Point, destination, great_circle_nm, initial_bearing, norm360
from windsaloft import WindsAloftProfile
from wx_auto import METAR_REFRESH_S, TAF_REFRESH_S, WINDS_ALOFT_REFRESH_S

MAX_STATION_NM = 250.0        # past this the nearest forecast point says little about the position
WIND_STEP_NM = 100.0          # one forecast point at least this often along the route
WIND_HOURS = 48               # hourly forecasts per fetch: a departure up to a day out, plus the flight
MAX_HOUR_GAP_S = 5400.0       # a cached forecast hour further than this from the passing time is no use
_LABEL = {"metar": "METARs", "taf": "TAFs", "windtemp": "Winds aloft"}
_RETRY_S = 300.0              # do not re-ask a failed product more often than this


class ManualWinds:
    """One wind for the whole flight, typed in by the pilot."""

    source = "entered by hand"

    def __init__(self, from_deg: float, kt: float):
        self._p = WindsAloftProfile.uniform(from_deg, kt)

    def at(self, pos: Point, alt_ft: float):
        return (*self._p.wind_at(alt_ft), None)

    def profile(self, pos: Point) -> WindsAloftProfile:
        return self._p


class StationWinds:
    """The nearest forecast point's profile at each position; calm where there is none in range."""

    def __init__(self, stations: list[tuple[str, Point, WindsAloftProfile]]):
        self.stations = stations
        self.used: set[str] = set()
        self.gaps = False

    @property
    def source(self) -> str:
        n = len(self.used)
        return f"NOAA forecast at {n} point{'s' if n > 1 else ''} along the route" if n else "no data, calm"

    def profile(self, pos: Point) -> WindsAloftProfile | None:
        best = min(self.stations, key=lambda s: great_circle_nm(s[1], pos), default=None)
        if best is None or great_circle_nm(best[1], pos) > MAX_STATION_NM:
            self.gaps = True
            return None
        self.used.add(best[0])
        return best[2]

    def at(self, pos: Point, alt_ft: float):
        p = self.profile(pos)
        if p is None:
            return 0.0, 0.0, None
        return (*p.wind_at(alt_ft), p.temp_at(alt_ft))


@dataclass(frozen=True, slots=True)
class WindPoint:
    """Where and when the route needs a winds-aloft forecast."""

    key: str                  # cache key, e.g. ``40N077W``
    pos: Point
    when: dt.datetime


def wind_points(plan, depart: dt.datetime) -> list[WindPoint]:
    """Whole-degree points along ``plan``'s route, so nearby flights share cached forecasts."""
    out: dict[str, WindPoint] = {}

    def add(pos: Point, secs: float) -> None:
        lat, lon = round(pos.lat), (round(pos.lon) + 180) % 360 - 180
        key = f"{abs(lat):02d}{'N' if lat >= 0 else 'S'}{abs(lon):03d}{'E' if lon >= 0 else 'W'}"
        out.setdefault(key, WindPoint(key, Point(lat, lon), depart + dt.timedelta(seconds=secs)))

    prev, secs, since = plan.dep.pos, 0.0, 0.0
    add(prev, secs)
    for leg in plan.legs:
        track, d = initial_bearing(prev, leg.point.pos), WIND_STEP_NM - since
        while d <= leg.dist_nm:
            add(destination(prev, track, d), secs + leg.time_s * d / leg.dist_nm)
            d += WIND_STEP_NM
        since = leg.dist_nm - (d - WIND_STEP_NM)
        prev, secs = leg.point.pos, leg.total_s
    add(prev, secs)
    return list(out.values())


def visibility_m(raw: str) -> int | None:
    """Prevailing visibility of a raw METAR in metres, capped at 9999 as SimBrief sends it."""
    body = raw.split(" RMK")[0]
    m = re.search(r"\s([PM]?)(?:(\d+)\s)?(\d+)(?:/(\d+))?SM\b", body)
    if m:
        whole, num, den = float(m[2] or 0), float(m[3]), float(m[4] or 1)
        if not m[4] and m[2]:                      # "270 10SM": the first number was another group
            whole = 0.0
        return min(9999, int(round((whole + num / den) * 1609.34, -2)))
    m = re.search(r"\s(\d{4})(?:NDV)?\s", body)
    return min(9999, int(m[1])) if m else (9999 if " CAVOK" in body else None)


def ceiling_ft(raw: str) -> int | None:
    """Lowest BKN / OVC / VV layer of a raw METAR, feet AGL."""
    hits = [int(h) * 100 for h in re.findall(r"\s(?:BKN|OVC|VV)(\d{3})", raw.split(" RMK")[0])]
    return min(hits, default=None)


class Weather:
    """Cached reports for the planner. ``refresh`` fetches only what has gone stale."""

    def __init__(self, root: Path | None = None):
        self.root = root or wx.default_data_root()
        self.problems: list[str] = []
        self._tried: dict[tuple[str, str], float] = {}

    def _due(self, kind: str, key: str, refresh_s: float) -> bool:
        if time.monotonic() - self._tried.get((kind, key), -1e9) < _RETRY_S:
            return False
        age = wx.staleness_minutes(wx.load_latest(self.root, kind, key) or {})
        return age is None or age * 60.0 > refresh_s

    def _usable(self, kind: str, key: str) -> bool:
        age = wx.staleness_minutes(wx.load_latest(self.root, kind, key) or {})
        return age is not None and age <= wx.STALE_AFTER_MIN[kind]

    def _try(self, kind: str, keys: list[str], fetch) -> None:
        if not keys:
            return
        for k in keys:
            self._tried[(kind, k)] = time.monotonic()
        try:
            fetch()
        except wx.DataUnavailable as exc:
            if "returned for" not in str(exc):       # "no METAR returned for KXYZ" is normal
                self._note(kind, exc)
        except Exception as exc:                     # noqa: BLE001 - weather must never stop planning
            self._note(kind, exc)

    def _note(self, kind: str, exc: Exception) -> None:
        """One line per product, however many points or stations failed."""
        if not any(p.startswith(_LABEL[kind]) for p in self.problems):
            print(f"weather: {kind}: {type(exc).__name__}: {exc}", flush=True)
            self.problems.append(f"{_LABEL[kind]} could not be updated; the planner window has the details.")

    def refresh(self, idents: list[str], points: list[WindPoint] = ()) -> None:
        self.problems = []
        m = [i for i in idents if self._due("metar", i, METAR_REFRESH_S)]
        t = [i for i in idents if self._due("taf", i, TAF_REFRESH_S)]
        jobs = [("metar", m, lambda: wx.fetch_and_cache_metar(self.root, m)),
                ("taf", t, lambda: wx.fetch_and_cache_taf(self.root, t))]
        for p in points:
            if self._due("windtemp", p.key, WINDS_ALOFT_REFRESH_S):
                jobs.append(("windtemp", [p.key], lambda p=p: wx.fetch_and_cache_winds_aloft(
                    self.root, p.key, p.pos.lat, p.pos.lon, hours=WIND_HOURS)))
        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(lambda j: self._try(*j), jobs))

    def metar(self, ident: str):
        return wx.load_metar(self.root, ident) if self._usable("metar", ident) else None

    def taf(self, ident: str):
        return wx.load_taf(self.root, ident) if self._usable("taf", ident) else None

    def surface_wind(self, ident: str) -> tuple[float | None, float | None]:
        m = self.metar(ident)
        return (m.wind_from_deg, m.wind_kt) if m else (None, None)

    def winds(self, points: list[WindPoint]) -> StationWinds:
        out = []
        for p in points:
            if not self._usable("windtemp", p.key):
                continue
            picked = wx.select_winds_aloft_hour(wx.load_latest(self.root, "windtemp", p.key), on=p.when)
            if picked is None or abs((dt.datetime.fromisoformat(picked[0]) - p.when).total_seconds()) > MAX_HOUR_GAP_S:
                continue
            prof = WindsAloftProfile.from_fd_levels([tuple(x) for x in picked[1]])
            if prof is not None:
                out.append((p.key, p.pos, prof))
        return StationWinds(out)


def to_cli(profile: WindsAloftProfile) -> str:
    """The trainer's ``--winds-aloft`` spelling of a profile (inverse of ``windsaloft.parse_cli``)."""
    return " ".join(f"{w.alt_ft:.0f}:{norm360(w.from_deg):.0f}/{w.kt:.0f}"
                    + ("" if w.temp_c is None else f"/{w.temp_c:.0f}") for w in profile.levels)
