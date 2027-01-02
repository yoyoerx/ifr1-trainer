"""In-memory nav database types, shared by every loader (FAA CIFP, NASR, X-Plane).

Kept deliberately small and loader-agnostic: a loader's job is to fill these in.
Positions are ``navmath.Point`` (decimal degrees). Magnetic variation is degrees,
**east positive** -- so ``true = magnetic + magvar`` (matches ``navmath``).
"""

from __future__ import annotations

import math
from dataclasses import dataclass, field
from datetime import date
from enum import Enum

from navmath import Point, destination, distance_to_polygon_nm, great_circle_nm, point_in_polygon

__all__ = [
    "CenterSite",
    "Fss",
    "Airspace",
    "SUA_KINDS",
    "Waypoint",
    "VhfNavaid",
    "NdbNavaid",
    "Runway",
    "Airport",
    "LegType",
    "ProcedureLeg",
    "Procedure",
    "PathPoint",
    "AirwayPoint",
    "Airway",
    "NavDatabase",
]


@dataclass(frozen=True, slots=True)
class Waypoint:
    """An enroute or terminal fix (no transmitter)."""

    ident: str
    pos: Point
    region: str = ""          # ICAO region code, e.g. "K6"
    name: str = ""
    kind: str = "WPT"         # WPT | terminal | etc. (raw ARINC usage later)

    def distance_nm(self, other: Point) -> float:
        return great_circle_nm(self.pos, other)


@dataclass(frozen=True, slots=True)
class VhfNavaid:
    """VOR / VOR-DME / VORTAC / DME -- and, from CIFP section P·I, ILS/LOC."""

    ident: str
    pos: Point
    freq_mhz: float
    region: str = ""
    name: str = ""
    magvar_deg: float = 0.0   # east positive
    elev_ft: int | None = None
    nav_class: str = ""       # raw 4-char ARINC facility class (`I...` = localizer)
    # localizer-only (CIFP section P·I), 0/blank for a VOR:
    loc_bearing_deg: float | None = None   # localizer course, MAGNETIC
    runway_ident: str = ""                 # runway it serves, e.g. "RW08"
    airport_ident: str = ""                # ICAO of that airport
    ils_category: int = 0                  # 0 LOC-only, 1/2/3 CAT I/II/III

    @property
    def is_localizer(self) -> bool:
        return (self.nav_class or "")[:1] == "I" or self.loc_bearing_deg is not None

    @property
    def has_dme(self) -> bool:
        return "D" in self.nav_class or "T" in self.nav_class

    def distance_nm(self, other: Point) -> float:
        return great_circle_nm(self.pos, other)


@dataclass(frozen=True, slots=True)
class NdbNavaid:
    ident: str
    pos: Point
    freq_khz: float
    region: str = ""
    name: str = ""
    magvar_deg: float = 0.0

    def distance_nm(self, other: Point) -> float:
        return great_circle_nm(self.pos, other)


@dataclass(frozen=True, slots=True)
class Runway:
    """One runway end."""

    ident: str                # "RW04L"
    threshold: Point
    bearing_deg: float        # magnetic
    length_ft: int | None = None
    width_ft: int | None = None
    ils_ident: str = ""       # e.g. "IHIQ" (blank if none)
    ils_category: int = 0     # 0 none/LOC, 1 CAT I, 2 CAT II, 3 CAT III
    elev_ft: int | None = None    # threshold elevation, MSL (CIFP section P.G)

    @property
    def number(self) -> str:
        """"04L" from "RW04L"."""
        return self.ident[2:] if self.ident.startswith("RW") else self.ident

    @property
    def has_ils(self) -> bool:
        return bool(self.ils_ident)


@dataclass(slots=True)
class Airport:
    ident: str                # ICAO, e.g. "KJFK"
    pos: Point                # airport reference point
    region: str = ""
    name: str = ""
    iata: str = ""
    elev_ft: int | None = None
    magvar_deg: float = 0.0   # east positive
    longest_runway_ft: int | None = None
    transition_alt_ft: int | None = None
    runways: dict[str, Runway] = field(default_factory=dict)
    comms: dict[str, list[float]] = field(default_factory=dict)  # "TWR"/"GND"/"ATIS"/... -> MHz
    # NASR APT_RWY: runway pair ("08/26", "18L/36R") -> (surface, lighting) as the GNS words them
    rwy_info: dict[str, tuple[str, str]] = field(default_factory=dict)
    # NASR APT_RWY_END: runway end ("08") -> its approach light system ("MALSR", "" = none); empty when NASR has no row
    approach_lights: dict[str, str] = field(default_factory=dict)
    # NASR APT_BASE: "FREDERICK MD", "Public" / "Private" / "Military", and the fuel sold as the GNS words it
    city: str = ""
    use: str = ""
    fuel: tuple[str, ...] = ()

    def runway_info(self, end_ident: str) -> tuple[str, str]:
        """(surface, lighting) for a runway end ("RW08"); ("Unknown", "Unknown") when NASR has none."""
        num = end_ident[2:] if end_ident.startswith("RW") else end_ident
        for pair, info in self.rwy_info.items():
            if num in pair.split("/"):
                return info
        return ("Unknown", "Unknown")

    def distance_nm(self, other: Point) -> float:
        return great_circle_nm(self.pos, other)

    @property
    def size_class(self) -> str:
        """"Large" / "Medium" / "Small" - the Map Setup page's own airport
        classification (Pilot's Guide sec.2 p.36): "Large airports are those
        with a runway longer than 8100 feet. Medium airports include those
        with a runway longer than 5000 feet or with a control tower." Small
        is everything else. Used to declutter the moving map the same way
        the real unit's Waypoint group settings do."""
        rwy = self.longest_runway_ft or 0
        if rwy > 8100:
            return "Large"
        if rwy > 5000 or "TWR" in self.comms:
            return "Medium"
        return "Small"

    def comm(self, *uses: str) -> float | None:
        """First frequency for any of the given comm uses (e.g. ``comm("TWR")``)."""
        for u in uses:
            if self.comms.get(u):
                return self.comms[u][0]
        return None


@dataclass(frozen=True, slots=True)
class CenterSite:
    """One ARTCC remote air/ground (RCAG) communication site - what the GNS 530's Nearest Center page calls a
    "point of communication" (Pilot's Guide p.119, F62): not the ARTCC's own facility, one of the ground stations
    it transmits/receives through. No ARINC identifier exists for these; the site name doubles as one."""

    artcc: str                 # "ZDC"
    ident: str                 # RCAG site name, e.g. "BALTIMORE"
    pos: Point
    freqs: tuple[tuple[float, str], ...] = ()   # (MHz, "LOW" | "HIGH" | "LOW/HIGH")


@dataclass(frozen=True, slots=True)
class Fss:
    """One Flight Service remote comm outlet (RCO) - the GNS 530's Nearest FSS Page's "point of communication"
    (Pilot's Guide p.119), same idea as ``CenterSite`` for ARTCCs (F62). ``voice_call`` is what a pilot actually
    calls on the air ("Leesburg Radio"), which the FAA's RCO-level record does not itself carry - it's the
    controlling FSS's own callsign (FSS_BASE.csv)."""

    fss_id: str                # controlling FSS, "DCA"
    voice_call: str            # "LEESBURG"
    ident: str                 # RCO site name, e.g. "BUCK'S ELBOW MOUNTAIN"
    pos: Point
    freqs: tuple[float, ...] = ()


# ARINC 424 restrictive airspace types, as the GNS words them (Pilot's Guide sec. 8.7)
SUA_KINDS = {"A": "ALERT", "C": "CAUTION", "D": "DANGER", "M": "MOA", "P": "PROHIBITED", "R": "RESTRICTED",
             "T": "TRAINING", "W": "WARNING", "U": "UNSPECIFIED"}


@dataclass(frozen=True, slots=True)
class Airspace:
    """One Class B/C/D or special-use airspace area (Pilot's Guide p.121 "Nearest Airspace Page"; F62, F98)."""

    ident: str
    name: str
    cls: str                   # "B" | "C" | "D", or a special-use kind of `SUA_KINDS`
    floor_ft: int | None       # None = unknown; 0 = surface
    ceiling_ft: int | None
    rings: tuple[tuple[Point, ...], ...] = ()
    # (min_lat, max_lat, min_lon, max_lon) over every ring, computed once at
    # construction - a cheap reject before the point-in-polygon/edge-distance
    # math in `distance_nm`. Nationwide Class B/C/D totals ~42k boundary
    # points (F62); without this, a per-tick nearest-airspace scan (every
    # gpsnav.update() call, for the airspace-alert check, F63) walks all of
    # them 30x/sec regardless of range - the trainer's actual perf bottleneck
    # once that alert check shipped (playtest: CPU pegged, ~19-20 fps).
    bbox: tuple[float, float, float, float] | None = field(default=None, compare=False, repr=False)
    agency: str = ""           # special use: who controls it, e.g. "FAA SEATTLE ARTCC"
    floor_agl: bool = False    # the limit is above the ground, not sea level
    ceiling_agl: bool = False

    @property
    def title(self) -> str:
        """What the unit calls it: "CLASS B", "MOA", "RESTRICTED AREA"."""
        return f"CLASS {self.cls}" if len(self.cls) == 1 else self.cls if self.cls == "MOA" else f"{self.cls} AREA"

    @property
    def alarm(self) -> str:
        """Which line of the unit's airspace alarms, and of its map setup, this airspace belongs to."""
        return {"B": "class_b", "C": "class_c", "D": "class_d", "RESTRICTED": "restricted", "PROHIBITED": "restricted",
                "MOA": "moa"}.get(self.cls, "other")

    def holds_altitude(self, alt_ft: float, buffer_ft: float = 0.0) -> bool:
        """Whether ``alt_ft`` is between the limits, or within ``buffer_ft`` of them. A limit above the ground is
        taken as if it were above sea level for the floor, and leaves the top open: the ground here is unknown."""
        return (self.floor_ft is None or alt_ft >= self.floor_ft - buffer_ft) and \
            (self.ceiling_ft is None or self.ceiling_agl or alt_ft <= self.ceiling_ft + buffer_ft)

    def __post_init__(self) -> None:
        if self.bbox is not None:
            return
        pts = [p for ring in self.rings for p in ring]
        if pts:
            lats = [p.lat for p in pts]
            lons = [p.lon for p in pts]
            object.__setattr__(self, "bbox", (min(lats), max(lats), min(lons), max(lons)))

    def near(self, pos: Point, margin_nm: float) -> bool:
        """Cheap non-wrapping bounding-box test: could this airspace be
        within ``margin_nm`` of ``pos``? False negatives only possible within
        the box itself crossing the antimeridian (not a concern for any
        Class B/C/D area in the continental US or Alaska outside the
        westernmost Aleutians) - a deliberate trade for O(1) rejection."""
        if self.bbox is None:
            return True                  # no boundary data - don't filter it out
        lat_pad = margin_nm / 60.0
        lon_pad = lat_pad / max(math.cos(math.radians(pos.lat)), 0.1)
        min_lat, max_lat, min_lon, max_lon = self.bbox
        return (min_lat - lat_pad <= pos.lat <= max_lat + lat_pad
                and min_lon - lon_pad <= pos.lon <= max_lon + lon_pad)

    def distance_nm(self, pos: Point) -> float:
        return distance_to_polygon_nm(pos, [list(r) for r in self.rings])

    def time_to_entry_s(self, pos: Point, track_deg: float, gs_kt: float, *,
                        lookahead_s: float = 600.0, step_s: float = 15.0) -> float | None:
        """Seconds until the projected course (straight line at ``track_deg``/``gs_kt``) first enters this
        airspace, ``None`` if that doesn't happen within ``lookahead_s`` (the guide's "next ten minutes",
        p.121). ``0.0`` if already inside. Below 30 kt the projection is too noisy to mean anything (taxiing,
        a stationary test) and is skipped."""
        if self.distance_nm(pos) <= 0.0:
            return 0.0
        if gs_kt < 30.0:
            return None
        rings = [list(r) for r in self.rings]
        t = 0.0
        while t <= lookahead_s:
            if point_in_polygon(destination(pos, track_deg, gs_kt / 3600.0 * t), rings):
                return t
            t += step_s
        return None

    def alert_category(self, pos: Point, track_deg: float, gs_kt: float) -> str | None:
        """One of "inside" / "near_ahead" / "near" / "ahead", or ``None`` - the four Nearest Airspace Page alert
        conditions (Pilot's Guide p.121-122), most severe first."""
        d = self.distance_nm(pos)
        if d <= 0.0:
            return "inside"
        entering = self.time_to_entry_s(pos, track_deg, gs_kt) is not None
        if d < 2.0:
            return "near_ahead" if entering else "near"
        return "ahead" if entering else None


class LegType(str, Enum):
    """ARINC 424 path/terminator codes for procedure legs.

    Defined now so `navdata` and `gns530` can reference them; procedure parsing
    (CIFP section P subsections D/E/F) lands in a later M3 slice.
    """

    IF = "IF"  # initial fix
    TF = "TF"  # track to fix
    CF = "CF"  # course to fix
    DF = "DF"  # direct to fix
    FA = "FA"  # fix to altitude
    FC = "FC"  # fix to distance on course
    FD = "FD"  # fix to DME distance
    FM = "FM"  # fix to manual termination
    VA = "VA"  # heading to altitude
    VI = "VI"  # heading to intercept
    VM = "VM"  # heading to manual termination
    VD = "VD"  # heading to DME distance
    VR = "VR"  # heading to radial
    CA = "CA"  # course to altitude
    CD = "CD"  # course to DME distance
    CI = "CI"  # course to intercept
    CR = "CR"  # course to radial
    RF = "RF"  # constant-radius arc
    AF = "AF"  # arc to fix (DME arc)
    PI = "PI"  # procedure turn
    HA = "HA"  # hold to altitude
    HF = "HF"  # hold, single circuit to fix
    HM = "HM"  # hold, manual termination

    @classmethod
    def parse(cls, code: str) -> "LegType | str":
        """Coerce a 2-char ARINC code to a ``LegType``; unknown -> the raw string."""
        code = (code or "").strip().upper()
        try:
            return cls(code)
        except ValueError:
            return code


@dataclass(frozen=True, slots=True)
class ProcedureLeg:
    """One leg of a SID / STAR / approach, from a CIFP procedure record."""

    seq: int
    leg_type: "LegType | str"
    fix_ident: str = ""
    fix_region: str = ""
    fix_section: str = ""       # 'P' terminal, 'D' navaid, 'E' enroute
    turn: str = ""              # 'L' | 'R' | 'E' (either) | ''
    recnav_ident: str = ""      # recommended navaid (course/arc legs)
    recnav_region: str = ""
    theta: float | None = None  # deg, bearing from recnav
    rho: float | None = None    # nm, distance from recnav
    course_mag: float | None = None
    distance_nm: float | None = None
    time_min: float | None = None
    alt_desc: str = ""          # '+', '-', 'B', 'H', '' (at) ...
    alt1_ft: int | None = None
    alt2_ft: int | None = None
    speed_kt: int | None = None
    is_iaf: bool = False
    is_faf: bool = False
    is_map: bool = False        # missed approach point
    is_flyover: bool = False
    vertical_angle_deg: float | None = None   # published descent angle (negative = descending), ARINC 5.70

    @property
    def terminates_at_fix(self) -> bool:
        lt = self.leg_type
        return isinstance(lt, LegType) and lt in (
            LegType.IF, LegType.TF, LegType.CF, LegType.DF, LegType.RF, LegType.AF, LegType.HF
        )


@dataclass(frozen=True, slots=True)
class Procedure:
    """A SID, STAR, or instrument approach for one airport.

    ``transitions`` maps a transition identifier to its ordered legs. The key
    ``""`` is the segment common to every transition (an approach's final +
    missed-approach; a SID's common route). ``assemble()`` splices a chosen
    transition onto the common segment.
    """

    airport: str
    ident: str                 # "I04R", "DEEZZ6", "CAMRN5"
    kind: str                  # 'approach' | 'sid' | 'star'
    route_type: str            # raw ARINC route-type char
    transitions: dict[str, tuple[ProcedureLeg, ...]] = field(default_factory=dict)

    def transition_names(self) -> list[str]:
        return [k for k in self.transitions if k]

    def assemble(self, transition: str | None = None) -> list[ProcedureLeg]:
        legs: list[ProcedureLeg] = []
        if transition and transition in self.transitions:
            legs += self.transitions[transition]
        elif transition is None and self.transition_names():
            legs += self.transitions[self.transition_names()[0]]
        legs += self.transitions.get("", ())
        return legs


@dataclass(frozen=True, slots=True)
class PathPoint:
    """A GPS approach's final-approach path point (CIFP section P.P, ARINC 424 "path point" records)
    - the geometry an SBAS receiver flies for LPV / LNAV/VNAV: a glidepath of ``gpa_deg`` through
    ``tch_ft`` above the landing threshold point, along the course from ``ltp`` to ``fpap``."""

    airport: str
    approach: str                 # CIFP approach ident, e.g. "R23-Z"
    runway: str                   # "RW23"
    ref_path_id: str              # e.g. "W23A"
    ltp: Point                    # landing threshold point
    gpa_deg: float                # glidepath angle
    tch_ft: float                 # threshold crossing height above the LTP
    fpap: Point                   # flight path alignment point (beyond the far end)
    course_width_m: float = 0.0   # lateral full-scale width at the threshold
    ellipsoid_height_m: float = 0.0


@dataclass(frozen=True, slots=True)
class AirwayPoint:
    seq: int
    fix_ident: str
    fix_region: str = ""
    fix_section: str = ""          # 'D' navaid, 'E' enroute waypoint
    course_mag: float | None = None    # outbound, toward the next point
    distance_nm: float | None = None   # to the next point
    min_alt_ft: int | None = None      # MEA
    max_alt_ft: int | None = None


@dataclass(frozen=True, slots=True)
class Airway:
    ident: str                    # "V16", "J121", "T263"
    points: tuple[AirwayPoint, ...] = ()

    def fix_idents(self) -> list[str]:
        return [p.fix_ident for p in self.points]

    def segment(self, from_ident: str, to_ident: str) -> list[AirwayPoint]:
        """Points between two fixes, inclusive, oriented from -> to.

        Empty if either fix is not on the airway.
        """
        idents = self.fix_idents()
        try:
            i = idents.index(from_ident.strip().upper())
            j = idents.index(to_ident.strip().upper())
        except ValueError:
            return []
        return list(self.points[i : j + 1]) if i <= j else list(reversed(self.points[j : i + 1]))


@dataclass
class NavDatabase:
    """Everything a loader produced, plus the cycle it came from.

    Idents are not globally unique (e.g. NDB "AA" exists in several regions), so
    every store maps ``ident -> list``.
    """

    cycle: str | None = None
    effective: date | None = None
    expires: date | None = None
    source: str = ""          # "FAA CIFP", "X-Plane", ...

    waypoints: dict[str, list[Waypoint]] = field(default_factory=dict)
    vhf: dict[str, list[VhfNavaid]] = field(default_factory=dict)
    ndb: dict[str, list[NdbNavaid]] = field(default_factory=dict)
    airports: dict[str, Airport] = field(default_factory=dict)  # ICAO idents are unique
    airways: dict[str, Airway] = field(default_factory=dict)  # ident -> Airway
    centers: list[CenterSite] = field(default_factory=list)   # ARTCC RCAG sites (F62)
    fss: list[Fss] = field(default_factory=list)
    airspaces: list[Airspace] = field(default_factory=list)   # Class B/C/D (F62) and special use (F98)
    # (FAA airport id, "B"|"C"|"D") -> (controlling facility name, its frequencies) - F64
    airspace_controlling: dict[tuple[str, str], tuple[str, tuple[float, ...]]] = field(default_factory=dict)
    # GPS approach vertical data, keyed (airport, approach ident): the SBAS path point, and which
    # levels of service the procedure publishes ("LPV", "LNAV/VNAV", "LNAV", "LP")
    path_points: dict[tuple[str, str], PathPoint] = field(default_factory=dict)
    approach_service: dict[tuple[str, str], frozenset] = field(default_factory=dict)
    navaid_city: dict[tuple[str, str], str] = field(default_factory=dict)   # NASR: (ident, name) -> "WESTMINSTER MD"

    # Procedures are parsed lazily: raw CIFP record lines are kept here, keyed by
    # (airport, kind, ident), and turned into `Procedure` objects on first
    # request (a session touches only a handful, and eager parsing of every US
    # procedure leg is ~20 s). See `add_procedure_lines` / `procedure`.
    _proc_lines: dict[tuple[str, str, str], list[str]] = field(default_factory=dict)
    _proc_cache: dict[tuple[str, str, str], Procedure] = field(default_factory=dict)

    notes: list[str] = field(default_factory=list)  # parser warnings, skip counts

    # -- population helpers ------------------------------------------------
    def add_waypoint(self, wp: Waypoint) -> None:
        self.waypoints.setdefault(wp.ident, []).append(wp)

    def add_vhf(self, nav: VhfNavaid) -> None:
        self.vhf.setdefault(nav.ident, []).append(nav)

    def add_ndb(self, nav: NdbNavaid) -> None:
        self.ndb.setdefault(nav.ident, []).append(nav)

    def add_airport(self, apt: Airport) -> None:
        self.airports[apt.ident] = apt

    def add_procedure_lines(self, airport: str, kind: str, ident: str, lines: list[str]) -> None:
        self._proc_lines[(airport, kind, ident)] = lines

    def add_procedure(self, proc: Procedure) -> None:
        """Insert an already-built procedure (used by non-CIFP loaders / tests)."""
        self._proc_cache[(proc.airport, proc.kind, proc.ident)] = proc
        self._proc_lines.setdefault((proc.airport, proc.kind, proc.ident), [])

    def add_airway(self, awy: Airway) -> None:
        self.airways[awy.ident] = awy

    def add_center(self, site: CenterSite) -> None:
        self.centers.append(site)

    def add_fss(self, fss: Fss) -> None:
        self.fss.append(fss)

    def add_airspace(self, aw: Airspace) -> None:
        self.airspaces.append(aw)

    # -- counts -------------------------------------------------------
    def __len__(self) -> int:
        return (
            sum(len(v) for v in self.waypoints.values())
            + sum(len(v) for v in self.vhf.values())
            + sum(len(v) for v in self.ndb.values())
            + len(self.airports)
        )

    def counts(self) -> dict[str, int]:
        return {
            "waypoints": sum(len(v) for v in self.waypoints.values()),
            "vhf": sum(len(v) for v in self.vhf.values()),
            "ndb": sum(len(v) for v in self.ndb.values()),
            "airports": len(self.airports),
            "runways": sum(len(a.runways) for a in self.airports.values()),
            "procedures": len(self._proc_lines),
            "airways": len(self.airways),
            "airport_comms": sum(1 for a in self.airports.values() if a.comms),
        }

    # -- lookup ---------------------------------------------------------
    def airport(self, ident: str) -> Airport | None:
        return self.airports.get(ident.strip().upper())

    def _build_procedure(self, key: tuple[str, str, str]) -> Procedure:
        cached = self._proc_cache.get(key)
        if cached is not None:
            return cached
        from .cifp import build_procedure  # lazy: breaks the model<->cifp cycle

        proc = build_procedure(*key, self._proc_lines[key])
        self._proc_cache[key] = proc
        return proc

    def procs(self, airport: str, kind: str | None = None) -> list[Procedure]:
        apt = airport.strip().upper()
        keys = [k for k in self._proc_lines if k[0] == apt and (kind is None or k[1] == kind)]
        return [self._build_procedure(k) for k in keys]

    def approach_idents(self, airport: str) -> list[str]:
        """Approach identifiers for an airport without assembling the procedures ("I23", "R05", "L23")."""
        apt = airport.strip().upper()
        return [k[2] for k in self._proc_lines if k[0] == apt and k[1] == "approach"]

    def approaches(self, airport: str) -> list[Procedure]:
        return self.procs(airport, "approach")

    def sids(self, airport: str) -> list[Procedure]:
        return self.procs(airport, "sid")

    def stars(self, airport: str) -> list[Procedure]:
        return self.procs(airport, "star")

    def procedure(self, airport: str, ident: str) -> Procedure | None:
        apt, ident = airport.strip().upper(), ident.strip().upper()
        for k in self._proc_lines:
            if k[0] == apt and k[2] == ident:
                return self._build_procedure(k)
        return None

    def airway(self, ident: str) -> Airway | None:
        return self.airways.get(ident.strip().upper())

    # -- nearest-N -----------------------------------------------------
    @staticmethod
    def _nearest(items, ref: Point, n: int, max_nm: float | None):
        if max_nm is not None:
            # cheap bounding-box prefilter before the haversine sort
            dlat = max_nm / 60.0 * 1.3
            clat = max(math.cos(math.radians(ref.lat)), 0.02)
            dlon = dlat / clat
            items = [
                it for it in items
                if abs(it.pos.lat - ref.lat) <= dlat
                and abs((it.pos.lon - ref.lon + 180.0) % 360.0 - 180.0) <= dlon
            ]
        scored = sorted(((great_circle_nm(it.pos, ref), it) for it in items), key=lambda t: t[0])
        if max_nm is not None:
            scored = [t for t in scored if t[0] <= max_nm]
        return [it for _, it in scored[:n]]

    def nearest_airports(self, ref: Point, n: int = 9, *, max_nm: float | None = None):
        return self._nearest(self.airports.values(), ref, n, max_nm)

    def nearest_navaids(self, ref: Point, n: int = 9, *, max_nm: float | None = None,
                        vhf: bool = True, ndb: bool = True, loc: bool = False):
        """Nearest navaids to ``ref``. Localizers are **excluded** unless
        ``loc=True`` (they're not a Direct-To / NRST-VOR target)."""
        pool: list = []
        if vhf:
            pool += (nav for lst in self.vhf.values() for nav in lst
                     if loc or not nav.is_localizer)
        if ndb:
            pool += (nav for lst in self.ndb.values() for nav in lst)
        return self._nearest(pool, ref, n, max_nm)

    def nearest_waypoints(self, ref: Point, n: int = 9, *, max_nm: float | None = None):
        pool = [wp for lst in self.waypoints.values() for wp in lst]
        return self._nearest(pool, ref, n, max_nm)

    def nearest_centers(self, ref: Point, n: int = 5, *, max_nm: float | None = None):
        return self._nearest(self.centers, ref, n, max_nm)

    def nearest_fss(self, ref: Point, n: int = 5, *, max_nm: float | None = None):
        return self._nearest(self.fss, ref, n, max_nm)

    def nearest_airspaces(self, ref: Point, n: int = 4, *, max_nm: float | None = None, keep=None):
        """By distance to the nearest boundary (``0.0`` when inside), not centroid - matches what a pilot cares
        about ("Nearest Airspace" alerts on proximity to the boundary, p.121).

        A ``max_nm`` bound also gates a cheap per-airspace bounding-box
        reject (`Airspace.near`) before the expensive boundary-distance math
        runs - with no bound (e.g. the Nearest Airspace Page browsing
        unfiltered) every airspace is still scored, same as before. ``keep``: a test an airspace must pass."""
        pool = ([aw for aw in self.airspaces if aw.near(ref, max_nm)]
                if max_nm is not None else self.airspaces)
        if keep is not None:
            pool = [aw for aw in pool if keep(aw)]
        scored = sorted(((aw.distance_nm(ref), i), aw) for i, aw in enumerate(pool))
        if max_nm is not None:
            scored = [t for t in scored if t[0][0] <= max_nm]
        return [aw for _, aw in scored[:n]]

    def controlling_agency(self, aw: Airspace) -> tuple[str, tuple[float, ...]] | None:
        """(facility name, frequencies) for the agency that controls ``aw`` (F64) - a Class B/C TRACON's own
        "CLASS B"/"CLASS C"-tagged FRQ.csv frequencies, or a Class D's own tower. ``None`` if not cached."""
        if aw.agency:
            return aw.agency, ()
        return self.airspace_controlling.get((aw.ident, aw.cls))

    def find(self, ident: str, *, near: Point | None = None, kind: str | None = None):
        """All navaids / waypoints / airports matching ``ident``
        (VHF, then NDB, then fix, then airport).

        With ``near`` given, results are sorted by distance from that point.
        ``kind`` (one of "vhf" / "ndb" / "waypoint" / "airport") restricts
        the search to that single category - e.g. the GNS WPT group's VOR
        page should only ever resolve a VHF navaid, not any airport or
        intersection that happens to share the identifier. ``None`` (the
        default) searches every category, as before.
        """
        ident = ident.strip().upper()
        hits: list = []
        if kind in (None, "vhf"):
            hits += self.vhf.get(ident, [])
        if kind in (None, "ndb"):
            hits += self.ndb.get(ident, [])
        if kind in (None, "waypoint"):
            hits += self.waypoints.get(ident, [])
        if kind in (None, "airport") and ident in self.airports:
            hits.append(self.airports[ident])
        if near is not None:
            hits.sort(key=lambda e: great_circle_nm(e.pos, near))
        return hits

    def nearest_fix(self, ident: str, ref: Point, *, kind: str | None = None):
        """The single closest entry matching ``ident`` to ``ref``, or ``None``.

        This is how ARINC procedure legs resolve a bare fix ident.
        """
        hits = self.find(ident, near=ref, kind=kind)
        return hits[0] if hits else None
