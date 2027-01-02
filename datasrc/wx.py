"""Fetch live FAA/NWS aviation weather: METARs, TAFs, and winds/temps aloft.

Unlike ``datasrc/faa.py`` (28-day AIRAC nav data, cached for weeks) this
product is time-sensitive - a METAR is stale in an hour, a winds-aloft (FD)
forecast covers a 6/12/24-hour window. There is no "cycle"; each fetch is
cached under its own timestamp plus a ``latest.json`` pointer per key so the
trainer always has *something* even offline, with an explicit staleness
warning instead of a hard expiry.

Sources (public, no key required):

* METAR / TAF -- the NWS Aviation Weather Center's Data API
  (``aviationweather.gov/api/data/...``), JSON format.
* Winds / temperatures aloft -- a point forecast for one station from NOAA
  model data. The NWS stopped issuing the coded "FB" (formerly "FD")
  winds/temps-aloft tables for CONUS, Alaska and Hawaii on 2026-11-03, when
  the NAM model they were built from was retired (NWS SCN 26-47); AWC's
  ``windtemp`` endpoint no longer serves them. AWC's suggested replacement
  is the GFA wind/temperature layer, which is graphical-only (no point or
  text API). So the trainer now asks Open-Meteo's NOAA GFS/HRRR endpoint
  (``api.open-meteo.com/v1/gfs``, free, no key, JSON) for wind, temperature
  and geopotential height on standard pressure levels at the station's
  lat/lon, and :func:`model_to_fb_levels` interpolates those to the familiar
  FB altitudes (3000-39000 ft). The fetch keeps the next 24 hourly
  forecasts, and :func:`load_winds_aloft_profile` flies the hour nearest
  "now", so a cached fetch stays useful for a day.

  :func:`decode_fd_text` / :func:`decode_fd_group` (the legacy FD/FB text
  decoder, ddff[tt] groups per NWS WSOM Ch. D-1) are kept for reading an
  archived or pasted table, but nothing fetches FD text any more.

Nothing here runs in the trainer loop -- network access goes through
``_http_get`` / ``_http_get_text`` so tests can stub it, same convention as
``datasrc/faa.py``.

CLI::

    python -m datasrc.wx metar KLNS KJFK
    python -m datasrc.wx taf KLNS
    python -m datasrc.wx winds-aloft KBOS          # station resolved via nav data
    python -m datasrc.wx winds-aloft KBOS --lat 42.36 --lon -71.01
    python -m datasrc.wx status
"""

from __future__ import annotations

import argparse
import datetime as dt
import json
import math
import re
import sys
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path

USER_AGENT = "octavi-ifr-trainer/0.1 (weather updater)"
HTTP_TIMEOUT = 30
STALE_AFTER_MIN = {"metar": 75, "taf": 6 * 60, "windtemp": 8 * 60}

AWC_BASE = "https://aviationweather.gov/api/data/"
OPEN_METEO_GFS_URL = "https://api.open-meteo.com/v1/gfs"


class DataUnavailable(RuntimeError):
    """The requested product/station is not published or not reachable."""


# --------------------------------------------------------------------------- #
# HTTP (stubbed in tests)                                                    #
# --------------------------------------------------------------------------- #
def _http_get_text(url: str, *, timeout: int = HTTP_TIMEOUT) -> str:
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return resp.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise DataUnavailable(f"404 Not Found: {url}") from exc
        if exc.code == 400:
            # AWC and Open-Meteo both return 400 (not 404) for a bad query
            # param, with a JSON body naming it: AWC uses
            # {"status":"error","error":"..."}, Open-Meteo
            # {"error":true,"reason":"..."}. Surface that message
            # (best-effort; fall back to the raw body/reason if it isn't
            # JSON) as a clean DataUnavailable instead of a raw traceback.
            body = exc.read().decode("utf-8", "replace")
            try:
                j = json.loads(body)
                detail = j.get("reason") or j.get("error", body)
            except (json.JSONDecodeError, AttributeError):
                detail = body or exc.reason
            raise DataUnavailable(f"400 Bad Request: {url} ({detail})") from exc
        # anything else (429 rate limit, 5xx outage, ...) is still "not
        # available right now" - report it cleanly, with the server's reason
        # when it gave one (Open-Meteo: {"reason": "Daily API request limit
        # exceeded..."}), rather than a traceback.
        body = exc.read().decode("utf-8", "replace") if exc.fp else ""
        try:
            detail = json.loads(body).get("reason") or body
        except (json.JSONDecodeError, AttributeError):
            detail = body
        raise DataUnavailable(f"HTTP {exc.code} {exc.reason}: {url}"
                              + (f" ({detail.strip()})" if detail.strip() else "")) from exc
    except urllib.error.URLError as exc:
        raise DataUnavailable(f"cannot reach {url}: {exc.reason}") from exc


# --------------------------------------------------------------------------- #
# FD (winds/temps aloft) text decode                                        #
# --------------------------------------------------------------------------- #
# the standard forecast levels the FD product reports (feet, except the top
# few which are pressure-altitude flight levels printed the same way)
FD_LEVELS = (3000, 6000, 9000, 12000, 18000, 24000, 30000, 34000, 39000)

_FD_GROUP_RE = re.compile(r"^(?P<ddff>\d{4})(?P<temp>[+-]?\d{1,2})?$")


def decode_fd_group(code: str, level_ft: int) -> tuple[float | None, float | None, float | None]:
    """Decode one ``ddfftt`` group -> ``(from_deg, kt, temp_c)``.

    ``9900`` (or blank) means light-and-variable / not forecast for this
    level-and-station -> ``(None, None, None)``. Temperature is omitted at
    3000 ft (too close to standard-day surface temp to be useful) and is
    always negative below 24 000 ft unless a ``+`` sign is present; at or
    above 24 000 ft a bare number is still negative (the product drops the
    sign there too in the classic teletype encoding), but a leading ``+`` is
    honoured if present.
    """
    code = code.strip()
    if not code or code in ("9900", "990000", "00000"):
        return None, None, None
    m = _FD_GROUP_RE.match(code)
    if not m:
        return None, None, None
    dd = int(m["ddff"][0:2])
    ff = int(m["ddff"][2:4])
    if dd >= 51:                     # >=100 kt encoding
        dd -= 50
        ff += 100
    from_deg = float((dd * 10) % 360)
    kt = float(ff)
    temp_c = None
    traw = m["temp"]
    if traw is not None and level_ft >= 6000:      # 3000 ft column carries no temp
        if traw.startswith("+"):
            temp_c = float(traw[1:])
        elif traw.startswith("-"):
            temp_c = float(traw)
        else:
            temp_c = -float(traw)
    return from_deg, kt, temp_c


@dataclass(frozen=True, slots=True)
class WindsAloftStation:
    ident: str
    # one 4-tuple per FD_LEVELS entry actually present in the row
    levels: tuple[tuple[int, float | None, float | None, float | None], ...]


def decode_fd_text(text: str) -> list[WindsAloftStation]:
    """Parse a raw NWS FD product body into per-station level rows.

    The product is a fixed-width table: a header line naming the level
    columns (``FT  3000 6000 9000 ...``), then one line per station: a
    3-4 char station id followed by one whitespace-padded group per level
    it forecasts (stations near/above a level's altitude, or too far from
    its data source, are left blank).
    """
    stations: list[WindsAloftStation] = []
    header_cols: list[int] | None = None
    for raw_line in text.splitlines():
        line = raw_line.rstrip()
        if not line.strip():
            continue
        if line.lstrip().upper().startswith("FT "):
            # column layout: station field (~4 wide) then one 7-char field/level
            # Each station group is RIGHT-aligned under its header number
            # (header "  6000" over group "9900+08"), not left-aligned - the
            # original left-edge slicing read the wrong columns on real NWS
            # text and kept only the last level (39000 ft), which then got
            # applied at every altitude (135 kt at 5000 ft on EMI-KLNS).
            header_cols = [m.end() for m in re.finditer(r"\d{3,5}", line)]
            continue
        if header_cols is None:
            continue                                    # preamble / data-basis line
        ident = line[:3].strip()
        if not ident or not ident.isalpha():
            continue
        levels: list[tuple[int, float | None, float | None, float | None]] = []
        for level_ft, col in zip(FD_LEVELS, header_cols):
            field_text = line[max(4, col - 7):col].strip() if col > 4 else ""
            if not field_text:
                continue
            from_deg, kt, temp_c = decode_fd_group(field_text, level_ft)
            if from_deg is None:            # light-and-variable / not forecast
                continue
            levels.append((level_ft, from_deg, kt, temp_c))
        if levels:
            stations.append(WindsAloftStation(ident, tuple(levels)))
    return stations


# --------------------------------------------------------------------------- #
# METAR / TAF                                                                #
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class Metar:
    station: str
    raw: str
    obs_time: str = ""
    wind_from_deg: float | None = None
    wind_kt: float | None = None
    wind_gust_kt: float | None = None
    temp_c: float | None = None
    dewpoint_c: float | None = None
    altim_inhg: float | None = None
    flight_category: str = ""

    @classmethod
    def from_json(cls, d: dict) -> "Metar":
        altim = d.get("altim")            # AWC reports altim in hPa
        return cls(
            station=str(d.get("icaoId") or d.get("station_id") or ""),
            raw=str(d.get("rawOb") or d.get("raw_text") or ""),
            obs_time=str(d.get("obsTime") or d.get("observation_time") or ""),
            wind_from_deg=_num(d.get("wdir")),
            wind_kt=_num(d.get("wspd")),
            wind_gust_kt=_num(d.get("wgst")),
            temp_c=_num(d.get("temp")),
            dewpoint_c=_num(d.get("dewp")),
            altim_inhg=(_num(altim) * 0.02953) if _num(altim) is not None else None,
            flight_category=str(d.get("fltCat") or ""),
        )


def visibility_sm(raw: str) -> float | None:
    """Prevailing visibility of a raw METAR in statute miles; ``None`` when it gives none in miles."""
    m = re.search(r"\s([PM]?)(?:(\d+)\s)?(\d+)(?:/(\d+))?SM\b", raw.split(" RMK")[0])
    if m is None:
        return None
    whole = float(m[2] or 0) if m[4] else 0.0          # "270 10SM": the first number was another group
    return whole + float(m[3]) / float(m[4] or 1)


def ceiling_ft(raw: str) -> int | None:
    """Lowest BKN / OVC / VV layer of a raw METAR, feet AGL."""
    hits = [int(h) * 100 for h in re.findall(r"\s(?:BKN|OVC|VV)(\d{3})", raw.split(" RMK")[0])]
    return min(hits, default=None)


@dataclass(frozen=True, slots=True)
class Taf:
    station: str
    raw: str
    issue_time: str = ""
    valid_from: str = ""
    valid_to: str = ""

    @classmethod
    def from_json(cls, d: dict) -> "Taf":
        return cls(
            station=str(d.get("icaoId") or d.get("station_id") or ""),
            raw=str(d.get("rawTAF") or d.get("raw_text") or ""),
            issue_time=str(d.get("issueTime") or d.get("issue_time") or ""),
            valid_from=str(d.get("validTimeFrom") or ""),
            valid_to=str(d.get("validTimeTo") or ""),
        )


def _num(v) -> float | None:
    try:
        return float(v) if v is not None and v != "" else None
    except (TypeError, ValueError):
        return None


def fetch_metar(idents: list[str], *, get_text=_http_get_text) -> list[Metar]:
    url = AWC_BASE + "metar?ids=" + urllib.parse.quote(",".join(idents)) + "&format=json"
    data = json.loads(get_text(url))
    if not data:
        raise DataUnavailable(f"no METAR returned for {','.join(idents)}")
    return [Metar.from_json(d) for d in data]


def fetch_taf(idents: list[str], *, get_text=_http_get_text) -> list[Taf]:
    url = AWC_BASE + "taf?ids=" + urllib.parse.quote(",".join(idents)) + "&format=json"
    data = json.loads(get_text(url))
    if not data:
        raise DataUnavailable(f"no TAF returned for {','.join(idents)}")
    return [Taf.from_json(d) for d in data]


# --------------------------------------------------------------------------- #
# winds / temps aloft: model point forecast (replaces the retired FB tables)  #
# --------------------------------------------------------------------------- #
# Standard pressure levels requested from the model, surface to ~45 000 ft.
# Enough of them that linear interpolation to the FB altitudes stays within a
# few hundred feet of a real model level all the way up.
MODEL_PRESSURE_LEVELS_HPA = (1000, 975, 950, 925, 900, 850, 800, 750, 700, 650,
                             600, 550, 500, 450, 400, 350, 300, 250, 200, 150)
WINDS_ALOFT_HOURS = 24        # hourly forecasts kept per fetch
FB_TRANSITION_FT = 18000      # FB levels at/above this are flight levels (pressure altitude)
FB_MIN_AGL_FT = 1500          # FB omits a level within 1500 ft of the station's elevation
_M_TO_FT = 3.28084


def pressure_altitude_ft(hpa: float) -> float:
    """ISA pressure altitude (ft) of a pressure level - what a flight level
    means. Valid through the tropopause and a little above (FL390 and up is
    within ~0.1 % of the stratospheric formula), which covers every FB level."""
    return 145366.45 * (1.0 - (hpa / 1013.25) ** 0.190284)


@dataclass(frozen=True, slots=True)
class ModelLevel:
    """One model pressure level at the station: its height MSL (from
    geopotential height), wind (meteorological FROM, degrees true) and
    temperature."""
    hpa: float
    height_ft: float
    from_deg: float
    kt: float
    temp_c: float | None = None


def _uv(from_deg: float, kt: float) -> tuple[float, float]:
    r = math.radians(from_deg)
    return kt * math.sin(r), kt * math.cos(r)


def model_to_fb_levels(levels: list[ModelLevel], *, ground_ft: float = 0.0,
                       fb_levels: tuple[int, ...] | None = None
                       ) -> list[tuple[int, float, float, float | None]]:
    """Interpolate model pressure levels to the classic FB table altitudes.

    Returns ``(alt_ft, from_deg, kt, temp_c)`` rows - the same shape
    :func:`decode_fd_text` produced, so :meth:`windsaloft.WindsAloftProfile.from_fd_levels`
    takes either. As on the old FB table, levels below 18 000 ft are feet
    MSL (matched against each model level's geopotential height) and levels
    from 18 000 up are flight levels (matched against each pressure level's
    standard pressure altitude). A level within 1500 ft of ``ground_ft`` is
    left out, as the FB table did. Wind is interpolated through its u/v
    components so 350 and 010 blend through 360, not 180. Pure - no I/O.
    """
    fb_levels = FD_LEVELS if fb_levels is None else fb_levels
    out: list[tuple[int, float, float, float | None]] = []
    for alt in fb_levels:
        if alt < ground_ft + FB_MIN_AGL_FT:
            continue
        if alt >= FB_TRANSITION_FT:
            keyed = sorted(((pressure_altitude_ft(lv.hpa), lv) for lv in levels),
                           key=lambda t: t[0])
        else:
            keyed = sorted(((lv.height_ft, lv) for lv in levels), key=lambda t: t[0])
        for (h0, lo), (h1, hi) in zip(keyed, keyed[1:]):
            if h0 <= alt <= h1:
                f = 0.0 if h1 == h0 else (alt - h0) / (h1 - h0)
                u0, v0 = _uv(lo.from_deg, lo.kt)
                u1, v1 = _uv(hi.from_deg, hi.kt)
                u, v = u0 + (u1 - u0) * f, v0 + (v1 - v0) * f
                kt = math.hypot(u, v)
                from_deg = (math.degrees(math.atan2(u, v)) % 360.0) if kt > 1e-9 else lo.from_deg
                temp = None
                if lo.temp_c is not None and hi.temp_c is not None:
                    temp = lo.temp_c + (hi.temp_c - lo.temp_c) * f
                out.append((alt, round(from_deg, 1), round(kt, 1),
                            None if temp is None else round(temp, 1)))
                break
    return out


@dataclass(frozen=True, slots=True)
class WindsAloftForecast:
    """An hourly winds/temps-aloft point forecast for one station."""
    station: str
    lat: float
    lon: float
    elevation_ft: float
    # one (valid time ISO-8601 UTC, FB rows) pair per forecast hour, in time order
    hours: tuple[tuple[str, tuple[tuple[int, float, float, float | None], ...]], ...]
    source: str = "NOAA GFS/HRRR via Open-Meteo"


def winds_aloft_url(lat: float, lon: float, *, hours: int = WINDS_ALOFT_HOURS,
                    model: str | None = None) -> str:
    hourly = ",".join(f"{var}_{p}hPa" for p in MODEL_PRESSURE_LEVELS_HPA
                      for var in ("wind_speed", "wind_direction", "temperature",
                                  "geopotential_height"))
    q = {"latitude": f"{lat:.4f}", "longitude": f"{lon:.4f}", "hourly": hourly,
         "wind_speed_unit": "kn", "temperature_unit": "celsius",
         "timeformat": "unixtime", "timezone": "GMT",
         "past_hours": "1", "forecast_hours": str(int(hours))}
    if model:
        q["models"] = model
    return OPEN_METEO_GFS_URL + "?" + urllib.parse.urlencode(q, safe=",")


def parse_winds_aloft_json(station: str, lat: float, lon: float, text: str
                           ) -> WindsAloftForecast:
    """Decode an Open-Meteo pressure-level response into FB rows per hour."""
    try:
        data = json.loads(text)
    except json.JSONDecodeError as exc:
        raise DataUnavailable(f"winds aloft for {station}: response is not JSON ({exc})") from exc
    hourly = data.get("hourly") or {}
    times = hourly.get("time") or []
    elev_m = data.get("elevation")
    ground_ft = float(elev_m) * _M_TO_FT if isinstance(elev_m, (int, float)) else 0.0

    def col(var: str, p: int) -> list:
        return hourly.get(f"{var}_{p}hPa") or []

    cols = {p: (col("geopotential_height", p), col("wind_direction", p),
                col("wind_speed", p), col("temperature", p))
            for p in MODEL_PRESSURE_LEVELS_HPA}
    hours = []
    for i, t in enumerate(times):
        mlevels = []
        for p, (gh, wd, ws, tc) in cols.items():
            try:
                h, d, k = gh[i], wd[i], ws[i]
            except IndexError:
                continue
            if h is None or d is None or k is None:
                continue
            temp = tc[i] if i < len(tc) else None
            mlevels.append(ModelLevel(float(p), float(h) * _M_TO_FT, float(d), float(k),
                                      None if temp is None else float(temp)))
        rows = model_to_fb_levels(mlevels, ground_ft=ground_ft)
        if rows:
            valid = dt.datetime.fromtimestamp(int(t), dt.timezone.utc).isoformat()
            hours.append((valid, tuple(rows)))
    if not hours:
        raise DataUnavailable(f"no winds-aloft data in the model response for {station}")
    return WindsAloftForecast(station.upper(), float(lat), float(lon), round(ground_ft),
                              tuple(hours))


def fetch_winds_aloft(station: str, lat: float, lon: float, *,
                      hours: int = WINDS_ALOFT_HOURS, model: str | None = None,
                      get_text=_http_get_text) -> WindsAloftForecast:
    """Fetch an hourly winds/temps-aloft point forecast for ``station`` at
    ``lat``/``lon`` (the station ident is only a label/cache key here)."""
    return parse_winds_aloft_json(station, lat, lon,
                                  get_text(winds_aloft_url(lat, lon, hours=hours, model=model)))


# --------------------------------------------------------------------------- #
# cache                                                                      #
# --------------------------------------------------------------------------- #
def default_data_root() -> Path:
    return Path(__file__).resolve().parents[1] / "data"


def wx_dir(root: Path) -> Path:
    return root / "wx"


def _now_stamp() -> str:
    return dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")


def _cache(root: Path, kind: str, key: str, payload: dict) -> Path:
    d = wx_dir(root) / kind
    d.mkdir(parents=True, exist_ok=True)
    payload = dict(payload, fetched_at=dt.datetime.now(dt.timezone.utc).isoformat())
    dated = d / f"{key}_{_now_stamp()}.json"
    dated.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    (d / f"{key}_latest.json").write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    return dated


def load_latest(root: Path, kind: str, key: str) -> dict | None:
    p = wx_dir(root) / kind / f"{key}_latest.json"
    if not p.exists():
        return None
    return json.loads(p.read_text(encoding="utf-8"))


def staleness_minutes(payload: dict, *, on: dt.datetime | None = None) -> float | None:
    fetched = payload.get("fetched_at")
    if not fetched:
        return None
    on = on or dt.datetime.now(dt.timezone.utc)
    return (on - dt.datetime.fromisoformat(fetched)).total_seconds() / 60.0


def load_metar(root: Path, ident: str) -> Metar | None:
    """The most recently cached METAR for one station, or ``None``."""
    payload = load_latest(root, "metar", ident.upper())
    if payload is None or not payload.get("stations"):
        return None
    return Metar(**payload["stations"][0])


def load_taf(root: Path, ident: str) -> Taf | None:
    """The most recently cached TAF for one station, or ``None``."""
    payload = load_latest(root, "taf", ident.upper())
    if payload is None or not payload.get("stations"):
        return None
    return Taf(**payload["stations"][0])


def fetch_and_cache_metar(root: Path, idents: list[str], *, get_text=None) -> list[Metar]:
    """Fetch + cache METARs for ``idents``, one file per station. Shared by
    the CLI and by :mod:`wx_auto`'s background poller."""
    reports = fetch_metar(idents, get_text=get_text or _http_get_text)
    for m in reports:
        _cache(root, "metar", m.station, {"stations": [asdict(m)]})
    return reports


def fetch_and_cache_taf(root: Path, idents: list[str], *, get_text=None) -> list[Taf]:
    """Fetch + cache TAFs for ``idents``, one file per station."""
    reports = fetch_taf(idents, get_text=get_text or _http_get_text)
    for t in reports:
        _cache(root, "taf", t.station, {"stations": [asdict(t)]})
    return reports


def fetch_and_cache_winds_aloft(root: Path, station: str, lat: float, lon: float, *,
                                hours: int = WINDS_ALOFT_HOURS, model: str | None = None,
                                get_text=None) -> WindsAloftForecast:
    """Fetch + cache an hourly winds/temps-aloft forecast for one station."""
    fc = fetch_winds_aloft(station, lat, lon, hours=hours, model=model,
                           get_text=get_text or _http_get_text)
    _cache(root, "windtemp", fc.station,
           {"station": fc.station, "lat": fc.lat, "lon": fc.lon,
            "elevation_ft": fc.elevation_ft, "source": fc.source, "model": model or "",
            "hours": [{"valid": v, "levels": [list(r) for r in rows]} for v, rows in fc.hours]})
    return fc


def select_winds_aloft_hour(payload: dict, *, on: dt.datetime | None = None
                            ) -> tuple[str, list] | None:
    """The cached forecast hour nearest ``on`` (default now) as
    ``(valid_iso, rows)``, or ``None`` if the payload has no hours (e.g. a
    cache file left over from the retired FD-table fetch)."""
    hours = payload.get("hours") or []
    if not hours:
        return None
    on = on or dt.datetime.now(dt.timezone.utc)
    best = min(hours, key=lambda h: abs((dt.datetime.fromisoformat(h["valid"]) - on)
                                        .total_seconds()))
    return best["valid"], best.get("levels", [])


def load_winds_aloft_profile(root: Path, station: str, *, on: dt.datetime | None = None):
    """Bridge a cached winds-aloft fetch to a :class:`windsaloft.WindsAloftProfile`
    for the forecast hour nearest ``on`` (default now), or ``None`` if nothing
    usable is cached for ``station``."""
    from windsaloft import WindsAloftProfile
    payload = load_latest(root, "windtemp", station.upper())
    if payload is None:
        return None
    picked = select_winds_aloft_hour(payload, on=on)
    if picked is None:
        return None
    return WindsAloftProfile.from_fd_levels([tuple(lv) for lv in picked[1]])


def resolve_station_position(ident: str, *, data_dir: Path | None = None
                             ) -> tuple[float, float] | None:
    """Look ``ident`` up in the cached FAA nav data (airport, VOR, NDB or
    fix) and return its ``(lat, lon)``, or ``None``. Reads the local CIFP
    cache only - no network."""
    import navdata
    db = navdata.load(data_dir=data_dir, comms=False)
    hit = db.airport(ident.upper()) or next(iter(db.find(ident)), None)
    return None if hit is None else (hit.pos.lat, hit.pos.lon)


# --------------------------------------------------------------------------- #
# CLI                                                                        #
# --------------------------------------------------------------------------- #
def _cmd_metar(root: Path, idents: list[str]) -> int:
    try:
        reports = fetch_and_cache_metar(root, idents)
    except DataUnavailable as exc:
        print(f"unavailable: {exc}", file=sys.stderr)
        return 2
    for m in reports:
        print(m.raw or f"{m.station}: (no data)")
    return 0


def _cmd_taf(root: Path, idents: list[str]) -> int:
    try:
        reports = fetch_and_cache_taf(root, idents)
    except DataUnavailable as exc:
        print(f"unavailable: {exc}", file=sys.stderr)
        return 2
    for t in reports:
        print(t.raw or f"{t.station}: (no data)")
    return 0


def _cmd_winds_aloft(root: Path, station: str, lat: float | None, lon: float | None,
                     model: str | None) -> int:
    if (lat is None) != (lon is None):
        print("give both --lat and --lon, or neither", file=sys.stderr)
        return 2
    if lat is None:
        try:
            pos = resolve_station_position(station, data_dir=root)
        except FileNotFoundError as exc:
            print(f"cannot look up {station}: {exc}\n"
                  f"(or pass its position: --lat LAT --lon LON)", file=sys.stderr)
            return 2
        if pos is None:
            print(f"{station} is not in the cached nav data - pass --lat LAT --lon LON",
                  file=sys.stderr)
            return 2
        lat, lon = pos
    try:
        fc = fetch_and_cache_winds_aloft(root, station, lat, lon, model=model)
    except DataUnavailable as exc:
        print(f"unavailable: {exc}", file=sys.stderr)
        return 2
    valid, rows = select_winds_aloft_hour(
        {"hours": [{"valid": v, "levels": r} for v, r in fc.hours]})
    print(f"{fc.station} ({fc.lat:.2f}, {fc.lon:.2f}, elev {fc.elevation_ft:.0f} ft) "
          f"- {fc.source}, {len(fc.hours)} hourly forecasts cached")
    print(f"valid {valid}:")
    for alt, d, k, t in rows:
        print(f"  {alt:>5} ft  {d:03.0f}@{k:02.0f}" + (f" {t:+.0f}C" if t is not None else ""))
    return 0


def _cmd_status(root: Path) -> int:
    d = wx_dir(root)
    if not d.is_dir():
        print(f"no cached weather under {d}")
        return 1
    found = False
    for kind_dir in sorted(p for p in d.iterdir() if p.is_dir()):
        for f in sorted(kind_dir.glob("*_latest.json")):
            payload = json.loads(f.read_text(encoding="utf-8"))
            age = staleness_minutes(payload)
            stale = age is not None and age > STALE_AFTER_MIN.get(kind_dir.name, 60)
            tag = "STALE" if stale else "fresh"
            found = True
            print(f"{kind_dir.name:9s} {f.stem[:-7]:12s} "
                  f"{age:.0f} min ago  [{tag}]" if age is not None else
                  f"{kind_dir.name:9s} {f.stem[:-7]:12s} (no timestamp)")
    if not found:
        print(f"no cached weather under {d}")
        return 1
    return 0


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(prog="python -m datasrc.wx", description=__doc__)
    p.add_argument("--data-dir", type=Path, default=default_data_root(),
                   help=f"cache root (default: {default_data_root()})")
    sub = p.add_subparsers(dest="cmd", required=True)

    m = sub.add_parser("metar", help="fetch + cache current METARs")
    m.add_argument("idents", nargs="+", help="ICAO station idents, e.g. KLNS KJFK")

    t = sub.add_parser("taf", help="fetch + cache current TAFs")
    t.add_argument("idents", nargs="+", help="ICAO station idents")

    w = sub.add_parser("winds-aloft",
                       help="fetch + cache an hourly winds/temps-aloft point forecast")
    w.add_argument("station", help="airport/navaid ident, e.g. KBOS or BOS - its position "
                   "comes from the cached FAA nav data unless --lat/--lon are given")
    w.add_argument("--lat", type=float, default=None, help="station latitude (deg N)")
    w.add_argument("--lon", type=float, default=None, help="station longitude (deg E, west negative)")
    w.add_argument("--model", default=None,
                   help="Open-Meteo model id to force (default: its best NOAA blend, "
                        "HRRR near-term then GFS)")

    sub.add_parser("status", help="report what weather is cached and how stale")

    args = p.parse_args(argv)
    root: Path = args.data_dir

    if args.cmd == "metar":
        return _cmd_metar(root, args.idents)
    if args.cmd == "taf":
        return _cmd_taf(root, args.idents)
    if args.cmd == "winds-aloft":
        return _cmd_winds_aloft(root, args.station, args.lat, args.lon, args.model)
    if args.cmd == "status":
        return _cmd_status(root)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
