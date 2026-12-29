"""Flight form -> checked route with a vertical profile, winds and times.

Pure apart from the objects passed in: ``db`` is a ``navdata.NavDatabase`` and
``winds`` anything with ``at(pos, alt_ft) -> (from_deg_true, kt, temp_c | None)``.
Units follow ARCHITECTURE.md section 4 (nm / kt / ft, degrees true unless ``_mag``).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

import wmm
from navdata.model import Airport, NavDatabase, NdbNavaid, VhfNavaid
from navmath import (Point, destination, great_circle_nm, initial_bearing, norm360,
                     wind_components, wind_triangle)
from windsaloft import isa_temp_c


class PlanError(ValueError):
    """Something the pilot has to fix; the message is shown as-is."""


@dataclass(frozen=True, slots=True)
class PlanPoint:
    ident: str
    kind: str                 # apt | vor | ndb | wpt | ltlg (top of climb / descent)
    pos: Point
    via: str = "DCT"          # airway or procedure that leads here
    region: str = ""
    freq: str = ""
    name: str = ""
    proc: str = ""            # SID / STAR ident when the point belongs to one


@dataclass(frozen=True, slots=True)
class Leg:
    """One navlog row: the point flown to, and how."""

    point: PlanPoint
    stage: str                # CLB | CRZ | DSC
    alt_ft: int
    dist_nm: float
    track: float
    heading: float
    magvar: float
    tas: float
    gs: float
    wind: tuple[float, float]
    oat_c: float
    time_s: float
    total_s: float
    flow: float
    burn: float
    total_burn: float


@dataclass(slots=True)
class Plan:
    form: dict
    dep: Airport
    arr: Airport
    alt: Airport | None
    dep_rwy: str
    arr_rwy: str
    sid: str
    sid_trans: str
    star: str
    star_trans: str
    points: list[PlanPoint]
    legs: list[Leg]
    route: str
    cruise_ft: int
    warnings: list[str] = field(default_factory=list)

    @property
    def distance_nm(self) -> float:
        return sum(x.dist_nm for x in self.legs)

    @property
    def time_s(self) -> float:
        return self.legs[-1].total_s

    @property
    def burn_lb(self) -> float:
        return self.legs[-1].total_burn


def magvar_at(pos: Point, fallback: float = 0.0) -> float:
    v = wmm.declination(pos.lat, pos.lon)
    return fallback if v is None else v


def find_airport(db: NavDatabase, ident: str) -> Airport | None:
    ident = (ident or "").strip().upper()
    if not ident:
        return None
    return db.airport(ident) or (db.airport("K" + ident) if len(ident) == 3 else None)


def resolve(db: NavDatabase, ident: str, ref: Point, region: str = ""):
    """Closest navaid / waypoint called ``ident``; localizers are not route fixes."""
    hits = [h for h in db.find(ident, near=ref)
            if not isinstance(h, Airport) and not (isinstance(h, VhfNavaid) and h.is_localizer)]
    if region:
        hits = [h for h in hits if h.region == region] or hits
    return hits[0] if hits else None


def _point(entry, via: str = "DCT", proc: str = "") -> PlanPoint:
    if isinstance(entry, Airport):
        kind, freq = "apt", ""
    elif isinstance(entry, VhfNavaid):
        kind, freq = "vor", f"{entry.freq_mhz:.3f}"
    elif isinstance(entry, NdbNavaid):
        kind, freq = "ndb", f"{entry.freq_khz:g}"
    else:
        kind, freq = "wpt", ""
    return PlanPoint(entry.ident, kind, entry.pos, via, entry.region, freq, entry.name or entry.ident, proc)


def pick_runway(apt: Airport, wind_from: float | None, wind_kt: float | None) -> str:
    """Best headwind among the longer runways, else the longest. ``""`` if none are known."""
    rwys = [r for r in apt.runways.values() if r.length_ft]
    if not rwys:
        return ""
    longest = max(r.length_ft for r in rwys)
    rwys = [r for r in rwys if r.length_ft >= 0.6 * longest]
    if wind_from is not None and wind_kt:
        def headwind(r):
            return wind_components(norm360(r.bearing_deg + apt.magvar_deg), wind_from, wind_kt)[0]
        best = max(headwind(r) for r in rwys)
        rwys = [r for r in rwys if headwind(r) > best - 1.0]
    return max(rwys, key=lambda r: r.length_ft).number


def split_transitions(proc) -> tuple[dict, dict, tuple]:
    """(runway transitions, enroute transitions, common legs) of a SID / STAR."""
    rwy = {k: v for k, v in proc.transitions.items() if re.match(r"RW\d\d", k)}
    enr = {k: v for k, v in proc.transitions.items() if k not in rwy and k not in ("", "ALL")}
    return rwy, enr, proc.transitions.get("", ()) or proc.transitions.get("ALL", ())


def serves_runway(trans: str, rwy: str) -> bool:
    """Does the runway transition ``RW33B`` / ``RW10`` cover runway ``33L`` / ``10``?"""
    t = trans[2:]
    return t == rwy or (t.endswith("B") and rwy[:-1] == t[:-1] and rwy[-1:] in ("L", "R", "C"))


def _procedure(db, apt: Airport, kind: str, ident: str, trans: str, rwy: str, warn: list[str]) -> list[PlanPoint]:
    proc = next((p for p in db.procs(apt.ident, kind) if p.ident == ident), None)
    if proc is None:
        raise PlanError(f"{apt.ident} has no {kind.upper()} named {ident} in cycle {db.cycle}.")
    by_rwy, by_enr, common = split_transitions(proc)
    match = next((k for k in by_rwy if serves_runway(k, rwy)), None)
    if by_rwy and match is None:
        warn.append(f"{ident} does not list runway {rwy or '(none)'}.")
    if trans and trans not in by_enr:
        # "transition" may just name the common route's own first / last fix
        ends = {legs[-1 if kind == "sid" else 0].fix_ident for legs in [common, *by_rwy.values()] if legs}
        if trans not in ends:
            raise PlanError(f"{ident} has no transition {trans}. Available: {', '.join(sorted(by_enr)) or 'none'}.")
    r, e = by_rwy.get(match, ()), by_enr.get(trans, ())
    legs = [*r, *common, *e] if kind == "sid" else [*e, *common, *r]
    out: list[PlanPoint] = []
    ref = apt.pos
    for leg in legs:
        fx = leg.fix_ident
        if not fx or fx.startswith("RW") or fx == apt.ident or (out and out[-1].ident == fx):
            continue
        entry = resolve(db, fx, ref, leg.fix_region)
        if entry is None:
            warn.append(f"{ident}: fix {fx} is not in the nav data, skipped.")
            continue
        out.append(_point(entry, ident, ident))
        ref = entry.pos
    return out


def _airway(db, name: str, start: PlanPoint, end: str) -> tuple[list, int]:
    """Airway points after ``start`` through ``end`` and the highest MEA between them."""
    awy = db.airway(name)
    idents = awy.fix_idents()
    fail = PlanError(f"Airway {name} does not connect {start.ident} to {end} in cycle {db.cycle}.")
    if start.ident not in idents or end not in idents:
        raise fail
    i, j = idents.index(start.ident), idents.index(end)
    lo, hi = min(i, j), max(i, j)
    span = awy.points[lo:hi + 1]
    # A point with no outbound distance ends a published segment: the next record
    # with the same ident is a different stretch (or a different airway elsewhere).
    if any(p.distance_nm is None for p in span[:-1]):
        raise fail
    mea = max((p.min_alt_ft or 0 for p in span[:-1]), default=0)
    pts = span[1:] if i <= j else tuple(reversed(span[:-1]))
    return list(pts), mea


def _number(form: dict, key: str, default: float = 0.0) -> float:
    try:
        return float(str(form.get(key) or default).replace(",", ""))
    except ValueError:
        raise PlanError(f"{key.replace('_', ' ').capitalize()} must be a number.") from None


def build(db: NavDatabase, form: dict, winds, surface_wind=lambda ident: (None, None)) -> Plan:
    """Check ``form`` against the nav data and lay out the flight. Raises :class:`PlanError`."""
    warn: list[str] = []
    dep, arr = find_airport(db, form.get("orig")), find_airport(db, form.get("dest"))
    for apt, key, label in ((dep, "orig", "Departure"), (arr, "dest", "Destination")):
        if apt is None:
            raise PlanError(f"{label} airport \"{form.get(key) or ''}\" is not in the FAA data (US only).")
    alt = None
    if (form.get("altn") or "").strip():
        alt = find_airport(db, form["altn"])
        if alt is None:
            raise PlanError(f"Alternate airport \"{form['altn']}\" is not in the FAA data (US only).")

    rwys = []
    for key, apt in (("orig_rwy", dep), ("dest_rwy", arr)):
        r = (form.get(key) or "").strip().upper()
        if r and apt.runways and "RW" + r not in apt.runways:
            raise PlanError(f"{apt.ident} has no runway {r}.")
        rwys.append(r or pick_runway(apt, *surface_wind(apt.ident)))
    dep_rwy, arr_rwy = rwys

    ac = form.get("aircraft") or {}
    tas, flow = _number(ac, "tas"), _number(ac, "burn")
    climb, descent = _number(ac, "climb"), _number(ac, "descent")
    if tas < 30 or climb < 50 or descent < 50 or flow < 0:
        raise PlanError("The aircraft needs a cruise speed, climb rate and descent rate.")
    cruise = int(_number(form, "altitude"))
    if 0 < cruise < 1000:
        cruise *= 100                                # flight level
    dep_elev, arr_elev = dep.elev_ft or 0, arr.elev_ft or 0
    if not max(dep_elev, arr_elev) < cruise <= 60000:
        raise PlanError("Enter a cruise altitude in feet, above both airports.")

    # -- route text ---------------------------------------------------------
    get = lambda k: (form.get(k) or "").strip().upper()                     # noqa: E731
    sid, sid_tr, star, star_tr = get("sid"), get("sid_trans"), get("star"), get("star_trans")
    toks = [t.split("/")[0] for t in re.split(r"[\s.]+", get("route")) if t]
    while toks and toks[0] in (dep.ident, "DCT"):
        toks.pop(0)
    while toks and toks[-1] in (arr.ident, "DCT"):
        toks.pop()
    sids = {p.ident: p for p in db.sids(dep.ident)}
    stars = {p.ident: p for p in db.stars(arr.ident)}
    if toks and toks[0] in sids:
        sid = toks.pop(0)
    if toks and toks[-1] in stars:
        star = toks.pop()
    if sid in sids and not sid_tr and toks and toks[0] in split_transitions(sids[sid])[1]:
        sid_tr = toks[0]
    if star in stars and not star_tr and toks and toks[-1] in split_transitions(stars[star])[1]:
        star_tr = toks[-1]

    pts = [_point(dep, "")]
    if sid:
        pts += _procedure(db, dep, "sid", sid, sid_tr, dep_rwy, warn)
    max_mea, direct_nm = 0, great_circle_nm(dep.pos, arr.pos)
    i = 0
    while i < len(toks):
        t, prev = toks[i], pts[-1]
        if t == "DCT" or t == prev.ident:
            i += 1
            continue
        if db.airway(t) is not None:
            if i + 1 >= len(toks) or prev.kind == "apt":
                raise PlanError(f"Airway {t} needs a fix before and after it.")
            span, mea = _airway(db, t, prev, toks[i + 1])
            for ap in span:
                entry = resolve(db, ap.fix_ident, pts[-1].pos, ap.fix_region)
                if entry is not None:
                    pts.append(_point(entry, t))
            max_mea = max(max_mea, mea)
            i += 2
            continue
        entry = resolve(db, t, prev.pos) or db.airport(t)
        if entry is None:
            raise PlanError(f"\"{t}\" is not a fix or airway in cycle {db.cycle}.")
        d = great_circle_nm(prev.pos, entry.pos)
        if d > max(300.0, 1.5 * direct_nm):
            warn.append(f"{t} is {d:.0f} NM from {prev.ident}. Check that it is the fix you mean.")
        pts.append(_point(entry))
        i += 1
    if star:
        sp = _procedure(db, arr, "star", star, star_tr, arr_rwy, warn)
        if sp and pts[-1].ident == sp[0].ident:
            sp = sp[1:]
        elif sp:
            sp[0] = replace(sp[0], via="DCT")        # flown direct from the last route fix
        pts += sp
    pts.append(_point(arr))

    if max_mea > cruise:
        warn.append(f"Cruise altitude is below an airway minimum of {max_mea:,} ft on this route.")
    if (form.get("rules") or "I") == "I" and cruise < 41000 and cruise % 1000 == 0 and dep.ident != arr.ident:
        course = norm360(initial_bearing(dep.pos, arr.pos) - dep.magvar_deg)
        if (cruise // 1000) % 2 != (1 if course < 180 else 0):
            warn.append(f"{cruise:,} ft is unusual for a {course:03.0f} degree magnetic course "
                        f"({'odd' if course < 180 else 'even'} thousands are standard).")

    legs = _fly(pts, dep_elev, arr_elev, cruise, tas, flow, climb, descent, winds, warn)
    return Plan(form, dep, arr, alt, dep_rwy, arr_rwy, sid, sid_tr, star, star_tr, pts, legs,
                _route_text(pts, sid, star), cruise, warn)


def _fly(pts, dep_elev, arr_elev, cruise, tas, flow, climb, descent, winds, warn) -> list[Leg]:
    dist = [0.0]
    for a, b in zip(pts, pts[1:]):
        dist.append(dist[-1] + great_circle_nm(a.pos, b.pos))
    total = dist[-1]
    if total < 1.0:
        raise PlanError("The route has no length. Add at least one fix for a local flight.")
    ctas, dtas = tas * 0.85, tas * 0.95
    up = (cruise - dep_elev) / climb / 60.0 * ctas
    down = (cruise - arr_elev) / descent / 60.0 * dtas
    top = float(cruise)
    if up + down > total:
        k = total / (up + down)
        up, down = up * k, down * k
        floor = max(dep_elev, arr_elev)
        top = floor + (cruise - floor) * k
        warn.append(f"The route is too short to reach {cruise:,} ft at this climb rate.")
    toc, tod = up, total - down

    def alt_at(d: float) -> float:
        if d < toc:
            return dep_elev + (top - dep_elev) * d / max(toc, 0.01)
        if d > tod:
            return arr_elev + (top - arr_elev) * (total - d) / max(total - tod, 0.01)
        return top

    full, at = [pts[0]], [0.0]
    for b, a, d0, d1 in zip(pts[1:], pts, dist, dist[1:]):
        for ident, name, d in (("TOC", "TOP OF CLIMB", toc), ("TOD", "TOP OF DESCENT", tod)):
            if d0 < d <= d1 and d1 - d0 > 0.01:
                pos = destination(a.pos, initial_bearing(a.pos, b.pos), d - d0)
                full.append(PlanPoint(ident, "ltlg", pos, b.via, name=name, proc=b.proc))
                at.append(d)
        full.append(b)
        at.append(d1)

    legs: list[Leg] = []
    t_total = b_total = 0.0
    for a, b, d0, d1 in zip(full, full[1:], at, at[1:]):
        stage = "CLB" if d1 <= toc + 1e-6 else "DSC" if d0 >= tod - 1e-6 else "CRZ"
        speed = {"CLB": ctas, "CRZ": tas, "DSC": dtas}[stage]
        ff = flow * {"CLB": 1.35, "CRZ": 1.0, "DSC": 0.6}[stage]
        track = initial_bearing(a.pos, b.pos) if d1 - d0 > 0.01 else (legs[-1].track if legs else 0.0)
        mid = destination(a.pos, track, (d1 - d0) / 2)
        w_from, w_kt, _ = winds.at(mid, alt_at((d0 + d1) / 2))
        heading, gs, _ = wind_triangle(speed, track, w_from, w_kt)
        gs = max(gs, 30.0)
        secs = (d1 - d0) / gs * 3600.0
        burn = ff * secs / 3600.0
        t_total += secs
        b_total += burn
        alt = alt_at(d1)
        w_from, w_kt, oat = winds.at(b.pos, alt)
        legs.append(Leg(b, stage, arr_elev if b is full[-1] else int(round(alt, -2)), d1 - d0, track, heading,
                        magvar_at(b.pos), speed, gs, (w_from, w_kt), isa_temp_c(alt) if oat is None else oat,
                        secs, t_total, ff, burn, b_total))
    return legs


def _route_text(pts: list[PlanPoint], sid: str, star: str) -> str:
    out: list[str] = []
    body = [p for p in pts[1:-1] if not p.proc]
    if sid:
        out.append(sid)
        out += [p.ident for p in pts if p.proc == sid][-1:]
    for p, nxt in zip(body, [*body[1:], None]):
        if p.via != "DCT" and nxt is not None and nxt.via == p.via:
            continue                                 # inside an airway: only its exit fix is written
        out += [p.via, p.ident]
    if star:
        first = next((p for p in pts if p.proc == star), None)
        if first is not None and first.via == "DCT":
            out += ["DCT", first.ident]
        out.append(star)
    else:
        out.append("DCT")
    return " ".join(out)


def runway_wind_notes(plan: Plan, surface_wind) -> None:
    """Warn when a runway the pilot picked has a clear tailwind."""
    for apt, rwy in ((plan.dep, plan.dep_rwy), (plan.arr, plan.arr_rwy)):
        r = apt.runways.get("RW" + rwy)
        w_from, w_kt = surface_wind(apt.ident)
        if r is None or w_from is None or not w_kt:
            continue
        head = wind_components(norm360(r.bearing_deg + apt.magvar_deg), w_from, w_kt)[0]
        if head < -5.0:
            plan.warnings.append(f"{apt.ident} runway {rwy} has a {-head:.0f} kt tailwind in the latest METAR.")


__all__ = ["Leg", "Plan", "PlanError", "PlanPoint", "build", "find_airport", "magvar_at",
           "pick_runway", "resolve", "runway_wind_notes", "serves_runway", "split_transitions"]
