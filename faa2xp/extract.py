"""Read FAACIFP18 into X-Plane-shaped records (pure; no X-Plane files touched).

The row layouts are Laminar's: XP-NAV1200, XP-FIX1200, XP-MSA1150 and XP-MORA1150 (developer.x-plane.com, "Navdata in
X-Plane 11 and 12")."""

from __future__ import annotations

import csv
from dataclasses import dataclass, field

from navdata.arinc424 import opt_int, parse_latlon, parse_magvar
from navdata.cifp import (
    _airway_point_from_line, _leg_from_line, _localizer_from_pi_line,
    _ndb_from_line, _path_point_from_line, _vhf_from_line, iter_lines,
)
from navmath import initial_bearing, norm360

_FT_PER_M = 3.28084
# MSA centre: CIFP section and subsection -> X-Plane's point type
_MSA_TYPE = {"D ": 3, "DB": 2, "PN": 2, "PA": 1, "EA": 11, "PC": 11, "PG": 10}


@dataclass
class NavRow:
    type: int
    lat: float
    lon: float
    elev: int
    freq: int               # an SBAS channel on the path points (14, 16)
    range_nm: float         # ... and here the FPAP length offset in m (14) or the crossing height in ft (16)
    bearing: float
    ident: str
    area: str
    region: str
    name: str


@dataclass
class FixRow:
    lat: float
    lon: float
    ident: str
    area: str      # "ENRT" or the airport ICAO
    region: str
    code: int
    name: str


@dataclass
class AwyRow:
    a_ident: str
    a_region: str
    a_type: int
    b_ident: str
    b_region: str
    b_type: int
    direction: str
    level: int
    base_fl: int
    top_fl: int
    name: str


@dataclass
class HoldRow:
    ident: str
    region: str
    area: str
    type: int
    course: float
    time_min: float
    length_nm: float
    turn: str
    min_alt: int
    max_alt: int
    speed: int


@dataclass
class MsaRow:
    type: int
    ident: str
    region: str
    airport: str
    north: str                                    # "M" or "T"
    sectors: tuple[tuple[int, int, int], ...]     # bearing to the centre where it starts, hundreds of ft, nm


@dataclass
class Extracted:
    nav: list[NavRow] = field(default_factory=list)
    fix: list[FixRow] = field(default_factory=list)
    awy: list[AwyRow] = field(default_factory=list)
    hold: list[HoldRow] = field(default_factory=list)
    msa: list[MsaRow] = field(default_factory=list)
    mora: dict[tuple[int, int], list[int | None]] = field(default_factory=dict)   # (lat, lon) -> 30 values, 100 ft
    notes: list[str] = field(default_factory=list)


_CAT = {1: "ILS-cat-I", 2: "ILS-cat-II", 3: "ILS-cat-III"}


def _range_for(cls_char: str) -> int:
    return {"H": 130, "L": 40, "T": 25}.get(cls_char, 40)


def vhf_rows(n) -> list[NavRow]:
    """Rows for one D-section navaid: VOR/VORTAC/TACAN -> 3 (+12 for VOR/DME), DME -> 13."""
    c = (n.nav_class or "").ljust(4)
    common = (n.pos.lat, n.pos.lon, n.elev_ft or 0)
    f100 = round(n.freq_mhz * 100)
    rows: list[NavRow] = []
    if c[0] == "V":
        rng = _range_for(c[2])
        label = "VOR/DME" if c[1] == "D" else "VORTAC" if c[1] == "T" else "VOR"
        rows.append(NavRow(3, *common, f100, rng, n.magvar_deg, n.ident, "ENRT", n.region, f"{n.name} {label}"))
        if c[1] in ("D", "T"):   # X-Plane also lists the DME half of a VORTAC (name suffix "VORTAC DME")
            rows.append(NavRow(12, *common, f100, rng, 0.0, n.ident, "ENRT", n.region,
                               f"{n.name} {label}" + (" DME" if c[1] == "T" else "")))
    elif c[0] in ("T", "M"):
        rows.append(NavRow(3, *common, f100, _range_for(c[1]), n.magvar_deg, n.ident, "ENRT", n.region, f"{n.name} TACAN"))
    elif c[0] == "D":
        rows.append(NavRow(13, *common, f100, _range_for(c[1]), 0.0, n.ident, "ENRT", n.region, f"{n.name} DME"))
    return rows


def fix_code(ln: str) -> int:
    """X-Plane's waypoint type: the three characters of ARINC 424 field 5.42 as a little-endian number."""
    return int.from_bytes(ln[26:29].ljust(3).encode("ascii", "replace"), "little")


def path_rows(ln: str, ln2: str) -> list[NavRow]:
    """FPAP (14) and LTP (16) rows from the two records of an SBAS approach's path point."""
    if ln2[46:49].strip() not in ("LPV", "LP") or not ln2[49:61].strip().isdigit():
        return []
    p = _path_point_from_line(ln)
    fpap_elev, ltp_elev = (int(int(ln2[i:i + 6]) / 10.0 * _FT_PER_M) for i in (34, 40))
    course, rwy = initial_bearing(p.ltp, p.fpap), p.runway.removeprefix("RW")
    end = (p.approach, p.airport, ln[10:12].strip())
    chan = int(ln2[49:61])
    return [NavRow(14, p.fpap.lat, p.fpap.lon, fpap_elev, chan, float(ln[98:102].strip() or 0), course, *end, f"{rwy} {ln2[46:49].strip()}"),
            NavRow(16, p.ltp.lat, p.ltp.lon, ltp_elev, chan, p.tch_ft, round(p.gpa_deg * 100) * 1000.0 + course, *end,
                   f"{rwy} {p.ref_path_id}")]


def msa_row(ln: str) -> MsaRow | None:
    """A P.S record: up to seven sectors of begin, end, altitude and radius from column 43."""
    typ = _MSA_TYPE.get(ln[20:22])
    sectors = []
    for i in range(42, 42 + 7 * 11, 11):
        f = ln[i:i + 11]
        if not f.isdigit():
            break
        sectors.append((int(f[:3]) % 360, int(f[6:9]), int(f[9:11])))
    if typ is None or not sectors:
        return None
    return MsaRow(typ, ln[13:18].strip(), ln[18:20].strip(), ln[6:10].strip(), ln[119:120].strip() or "M", tuple(sectors))


def localizer_elevations(path) -> dict[tuple[str, str], int]:
    """(localizer ident without its I, runway) -> antenna elevation in ft, from the NASR file ``ILS_BASE.csv``."""
    out = {}
    with open(path, encoding="latin-1", newline="") as fh:
        for r in csv.DictReader(fh):
            try:
                out[r["ILS_LOC_ID"].strip(), r["RWY_END_ID"].strip()] = round(float(r["SITE_ELEVATION"]))
            except (KeyError, ValueError):
                continue
    return out


def ils_rows(ln: str, apt_elev: dict[str, int], loc_elev: dict | None = None) -> list[NavRow]:
    """LOC (4/5) and, when the record carries a glide slope, GS (6) rows from a P.I record. The localizer's elevation is
    NASR's; without it, and for a glide slope without one of its own, the airport's."""
    loc = _localizer_from_pi_line(ln)
    if not loc.ident or loc.loc_bearing_deg is None:
        return []
    var = parse_magvar(ln[90:95]) if ln[90:95].strip() else 0.0
    true_brg = norm360(loc.loc_bearing_deg + var)
    apt = loc.airport_ident
    rwy = loc.runway_ident[2:] if loc.runway_ident.startswith("RW") else loc.runway_ident
    elev = (loc_elev or {}).get((loc.ident[1:], rwy), apt_elev.get(apt, 0))
    f100 = round(loc.freq_mhz * 100)
    label = _CAT.get(loc.ils_category, "LOC")
    # X-Plane packs the rounded magnetic bearing into the LOC field as N*360 + true bearing
    packed = round(loc.loc_bearing_deg) * 360 + true_brg
    rows = [NavRow(4 if loc.ils_category else 5, loc.pos.lat, loc.pos.lon, elev, f100, 18,
                   packed, loc.ident, apt, loc.region, f"{rwy} {label}")]
    gs_lat, gs_lon, ang = ln[55:64].strip(), ln[64:74].strip(), ln[87:90].strip()
    if gs_lat and gs_lon and ang.isdigit():
        gp = parse_latlon(gs_lat, gs_lon)
        # GS field: glide angle * 100000 + true bearing (3.00 deg -> 300000)
        gs_elev = opt_int(ln[97:102])
        rows.append(NavRow(6, gp.lat, gp.lon, apt_elev.get(apt, 0) if gs_elev is None else gs_elev, f100, 18, int(ang) * 1000.0 + true_brg,
                           loc.ident, apt, loc.region, f"{rwy} GS"))
    return rows


def _awy_type(sec: str, sub: str) -> int:
    return 3 if (sec, sub) == ("D", " ") else 2 if sec == "D" else 11


def awy_rows(ident: str, pts: list) -> list[AwyRow]:
    """Consecutive-pair segments of one airway; ``pts`` = [(AirwayPoint, (section, subsection))].

    A point with no outbound distance ends a published segment (it is the record
    flagged ``E`` in column 41): the next one belongs to a separate stretch, often
    another airway with the same name (V457 is in both Pennsylvania and Alaska).
    """
    high = ident[:1] in ("J", "Q")
    out = []
    for (pa, sa), (pb, sb) in zip(pts, pts[1:]):
        if pa.distance_nm is None:
            continue
        base = pa.min_alt_ft // 100 if pa.min_alt_ft else (180 if high else 20)
        top = pa.max_alt_ft // 100 if pa.max_alt_ft else (450 if high else 180)
        out.append(AwyRow(pa.fix_ident, pa.fix_region, _awy_type(*sa), pb.fix_ident, pb.fix_region,
                          _awy_type(*sb), "N", 2 if high or base >= 180 else 1, base, top, ident))
    return out


def hold_row(leg, area: str, vhf: set, ndb: set) -> HoldRow | None:
    if leg.course_mag is None or not leg.fix_ident:
        return None
    key = (leg.fix_ident, leg.fix_region)
    typ = 3 if key in vhf else 2 if key in ndb else 11
    lo = hi = 0
    if leg.alt1_ft is not None:
        if leg.alt_desc == "-":
            hi = leg.alt1_ft
        elif leg.alt_desc == "B":
            hi, lo = leg.alt1_ft, leg.alt2_ft or 0
        else:
            lo = leg.alt1_ft
    time_min = leg.time_min or 0.0
    length = leg.distance_nm or 0.0
    if not time_min and not length:
        time_min = 1.0
    return HoldRow(leg.fix_ident, leg.fix_region, area, typ, leg.course_mag, time_min, length,
                   "L" if leg.turn == "L" else "R", lo, hi, leg.speed_kt or 0)


def extract(source, ils_base=None) -> Extracted:
    """One pass over a CIFP file (path or iterable of lines). ``ils_base`` is NASR's ``ILS_BASE.csv``."""
    loc_elev = localizer_elevations(ils_base) if ils_base is not None else {}
    path_first: dict[str, str] = {}               # airport + approach -> its first record
    msa_seen: set = set()
    lines = list(iter_lines(source))
    out = Extracted()
    apt_elev: dict[str, int] = {}
    for ln in lines:
        if len(ln) > 61 and ln[0] == "S" and ln[4] == "P" and ln[12] == "A":
            apt_elev[ln[6:10].strip()] = opt_int(ln[56:61]) or 0
    vhf_keys: set = set()
    ndb_keys: set = set()
    awy_acc: dict[tuple[str, str], list] = {}   # (airway, coverage area): areas number their points separately
    hold_legs: list[tuple] = []
    seen_fix: set = set()
    for ln in lines:
        if len(ln) < 14 or ln[0] != "S":
            continue
        sec, sub_de, sub_p = ln[4], ln[5], ln[12]
        try:
            if sec == "D" and sub_de == " ":
                n = _vhf_from_line(ln)
                if ln[28:29] == "I" or ln[27:28] == "I":        # the DME of an ILS
                    out.nav.append(NavRow(12, n.pos.lat, n.pos.lon, n.elev_ft or 0, round(n.freq_mhz * 100), 25, 0.0, n.ident,
                                          ln[6:10].strip(), n.region, f"{n.name} DME-ILS"))
                    continue
                vhf_keys.add((n.ident, n.region))
                out.nav += vhf_rows(n)
            elif sec == "D" and sub_de == "B":
                n = _ndb_from_line(ln)
                ndb_keys.add((n.ident, n.region))
                out.nav.append(NavRow(2, n.pos.lat, n.pos.lon, 0, round(n.freq_khz), 25, 0.0,
                                      n.ident, "ENRT", n.region, f"{n.name} NDB"))
            elif sec == "P" and sub_p == "I":
                out.nav += ils_rows(ln, apt_elev, loc_elev)
            elif sec == "P" and sub_p == "P":
                if ln[24:27] == "001":
                    path_first[ln[6:24]] = ln
                elif ln[24:27] == "002" and ln[6:24] in path_first:
                    out.nav += path_rows(path_first[ln[6:24]], ln)
            elif sec == "P" and sub_p == "S":
                m = msa_row(ln)
                if m is not None and (m.type, m.ident, m.region, m.airport) not in msa_seen:
                    msa_seen.add((m.type, m.ident, m.region, m.airport))
                    out.msa.append(m)
            elif sec == "A" and sub_de == "S":
                lat = int(ln[14:16]) * (-1 if ln[13] == "S" else 1)
                lon = int(ln[17:20]) * (-1 if ln[16] == "W" else 1)
                out.mora[lat, lon] = [int(v) if v.isdigit() else None                 # UNK: not surveyed
                                      for v in (ln[30 + 3 * i:33 + 3 * i] for i in range(30))]
            elif (sec == "E" and sub_de == "A") or (sec == "P" and sub_p == "C"):
                ident = ln[13:18].strip()
                area = "ENRT" if sec == "E" else ln[6:10].strip()
                region = ln[19:21].strip()
                k = (ident, region, area)
                if k in seen_fix:
                    continue
                seen_fix.add(k)
                pos = parse_latlon(ln[32:41], ln[41:51])
                out.fix.append(FixRow(pos.lat, pos.lon, ident, area, region,
                                      fix_code(ln), ident))
            elif sec == "E" and sub_de == "R":
                ident, pt = _airway_point_from_line(ln)
                awy_acc.setdefault((ident, ln[1:4]), []).append((pt, (ln[36:37], ln[37:38])))
            elif sec == "P" and sub_p in ("D", "E", "F") and ln[47:49] in ("HA", "HF", "HM"):
                hold_legs.append((ln[6:10].strip(), _leg_from_line(ln)))
        except ValueError:
            out.notes.append(f"skipped malformed record {ln[:30]!r}")
    for (ident, _area), pts in awy_acc.items():
        pts.sort(key=lambda p: p[0].seq)
        out.awy += awy_rows(ident, pts)
    seen_hold: set = set()
    for apt, leg in hold_legs:
        row = hold_row(leg, apt, vhf_keys, ndb_keys)
        if row is None:
            continue
        k = (row.ident, row.region, row.area, row.course, row.turn, row.time_min, row.length_nm)
        if k not in seen_hold:
            seen_hold.add(k)
            out.hold.append(row)
    return out
