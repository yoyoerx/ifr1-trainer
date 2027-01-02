"""gpsnav.py - the variant-independent GPS/RNAV navigator core.

This is the trainer's "brain": it consumes decoded IFR-1 events (see
``ifr1.Event``) and an ownship position feed, maintains the flight plan /
Direct-To / OBS / CDI-source state, and each loop exposes a :class:`NavState`
snapshot for ``instruments.py`` and ``render.py``.

The avionics logic is identical between the Garmin GNS 530 and GNS 430 - only
the display differs (screen size, number of visible data rows, bezel layout).
That view configuration lives in :class:`Variant`; ``gns530.py`` and
``gns430.py`` are thin wrappers that bind one to :class:`GpsNav`.

Scope of this module:

* flight plan: append / insert / delete / activate-leg, load a CIFP procedure
* Direct-To (present position -> a fix, incl. a fix already in the plan)
* automatic waypoint sequencing with turn anticipation; SUSP at the end
* OBS mode (course select through the active fix, no sequencing, TO/FROM)
* CDI source flag GPS <-> VLOC (auto-switch on approach is a later slice)
* nav-data-expiry annunciation
* a light NAV/WPT/AUX/NRST page + big/small-knob + CRSR cursor scaffold

Conventions (see ARCHITECTURE.md sec.4): angles are degrees 0..360 **true**
unless a name ends ``_mag``; cross-track ``+`` == ownship is right of course.
Magnetic display variation is applied downstream in ``instruments.py``.
"""

from __future__ import annotations

import dataclasses
import math
import re
from dataclasses import dataclass, field, replace
from datetime import date
from enum import Enum

from navmath import (
    along_track_nm,
    angle_diff,
    arc_length_nm,
    arc_progress_deg,
    arc_sweep_deg,
    arc_track,
    arc_xtk_nm,
    cross_track_nm,
    destination,
    great_circle_nm,
    hold_entry,
    initial_bearing,
    intersect_radials,
    norm360,
    reciprocal,
    standard_rate_lead_nm,
    turn_anticipation_nm,
)
from startup import TEST_BRG, TEST_DIS_NM, TEST_DTK
from guide_pages import (AUX_ITEMS, AUX_ITEMS_500, AUX_ITEMS_500W, KNOB_GROUPS_400, MAP_FIELDS, MAP_FIELDS_500, MAP_RANGES_NM, MAP_SETUP,
                         MAP_SETUP_500, NAV_FIELDS, NAV_FIELDS_500, NAV_RANGES_NM, PAGES_400, PAGES_500, PAGES_500W,
                         GuidePages, direct_origin, public_use)
from navdata.model import Airspace, LegType, NavDatabase, Point

try:  # ifr1 imports `hid`; keep gpsnav importable (and testable) without it
    from ifr1 import Event, Mode
except Exception:  # pragma: no cover - exercised only when hidapi is absent
    Event = None  # type: ignore

    class Mode(int, Enum):  # minimal stand-in matching ifr1.Mode values
        COM1 = 0
        COM2 = 1
        NAV1 = 2
        NAV2 = 3
        FMS1 = 4
        FMS2 = 5
        AP = 6
        XPDR = 7


__all__ = [
    "PlanWaypoint",
    "FlightPlan",
    "DirectTo",
    "DirectToEntry",
    "ProcSelect",
    "FplMenu",
    "VnavProfile",
    "VnavStatus",
    "GlidePath",
    "VARIANT_530W",
    "NavState",
    "PageCursor",
    "Variant",
    "VARIANT_530",
    "VARIANT_430",
    "GpsNav",
    "CATALOG_SIZE",
]

def _clampf(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


_STEEP_TURN_LEAD_S = 60.0         # Pilot's Guide p.175: the message comes "approximately one minute" ahead
_COURSE_SELECT_MSG_DEG = 10.0   # Pilot's Guide p.175: "Set course to" only if the selected course differs by more than this
# distance (nm) inside which a fly-over / final fix is considered "reached"
_FIX_CAPTURE_NM = 0.30
# how far ahead of a sequence point the "WPT" alert starts (seconds of flight)
_WPT_ALERT_SEC = 10.0
# a hold's inbound leg (see _step_hold): once actual distance-to-fix has
# opened back up by this much past its closest point of approach, the
# aircraft is past the fix and moving away - treat the CPA as "reached"
# rather than waiting indefinitely for an exact _FIX_CAPTURE_NM hit that a
# wide entry (e.g. a teardrop's ~210 deg return turn) may never quite land.
# Inbound turn hands back to normal intercept steering (nav_intercept_deg,
# clamped to +-45 deg either side of the raw DTK) once within this many
# degrees of the true inbound course. Must stay under 45 deg: normal
# steering has no memory of which way the aircraft was already turning, so
# it always takes whatever it computes as the shortest path to its target
# heading - if this threshold ever let go while more than 45 deg off, that
# target (inbound +-45 deg intercept) could land on the FAR side of the
# aircraft's current track, and "shortest path there" would be a turn
# REVERSAL partway through the hold's own return turn (playtest report: a
# left-turn teardrop entry correctly turned left, then flipped to right
# turns about halfway around). 100 deg was nowhere near safe.
_HOLD_TURN_DONE_DEG = 15.0
_HOLD_CPA_MARGIN_NM = 1.0

# GPS CDI full-scale (each side), by phase of flight - GNS 530 Pilot's Guide
# 190-00181-00 sec.3.3 / 10.4: 5.0 nm enroute, 1.0 nm terminal, 0.30 nm approach.
_CDI_ENROUTE_NM = 5.0
_CDI_TERMINAL_NM = 1.0
_CDI_APPROACH_NM = 0.30
# arm terminal within this range of the destination; approach within this of the
# active fix once an approach procedure is loaded. Sec.10.4 also arms terminal
# scale within the same 30 nm of the *departure* airport (ramping 1.0 -> 5.0 nm
# outbound), symmetric with the arrival-side ramp.
_CDI_APPROACH_ARM_NM = 2.0
# AUX > Setup > CDI/Alarms: Auto (phase-of-flight, the default/only mode
# until now) or a fixed ceiling the scale never widens past - `None` is Auto.
_CDI_ALARM_CHOICES: tuple[float | None, ...] = (None, _CDI_ENROUTE_NM, _CDI_TERMINAL_NM, _CDI_APPROACH_NM)
# the scale slews toward its target rather than stepping (sec.6.2 "gradual ...
# transition"): 5.0 -> 1.0 nm in ~30 s.
_CDI_RAMP_NM_PER_S = (5.0 - 1.0) / 30.0

# Flight Plan Catalog: stored plans FPL 01-19 (FPL 00 is always the active
# plan, `GpsNav.fpl` itself) - Pilot's Guide sec.5.2.
CATALOG_SIZE = 19


# --------------------------------------------------------------------------- #
# flight-plan data
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class _RwyFix:
    """A runway-threshold 'fix' (``RW08``) for a procedure leg - not in the
    navaid stores, so `_resolve_proc_fix` builds one from the airport."""

    ident: str
    pos: Point


@dataclass(frozen=True, slots=True)
class PlanWaypoint:
    """One waypoint in a flight plan, already resolved to a position.

    Procedure metadata (all default off for a plain enroute fix) lets the
    sequencer stop at the right places and the renderer annotate the leg.
    """

    ident: str
    pos: Point
    kind: str = "wpt"            # wpt | apt | vor | ndb | ppos (Direct-To origin)
    is_iaf: bool = False
    is_faf: bool = False
    is_map: bool = False         # missed-approach point -> SUSP on arrival
    fly_over: bool = False
    hold: bool = False           # a holding pattern here - flown, not just SUSPed
    manual: bool = False         # manual-termination leg (FM/VM) -> SUSP on arrival
    synthetic: bool = False      # position synthesised from a non-fix leg
    # hold geometry (only meaningful when ``hold`` is set) - HF (hold-in-lieu of
    # a procedure turn) flies exactly one circuit then auto-continues; HM/HA
    # (e.g. a missed-approach hold) repeats until the pilot releases SUSP.
    hold_single_circuit: bool = False
    hold_inbound_true: float | None = None
    hold_turn: str = "R"
    hold_leg_min: float | None = None    # time-based outbound leg length
    hold_leg_nm: float | None = None     # DME-based outbound leg length (overrides time)
    # A DME / constant-radius arc (ARINC AF / RF) ENDING at this fix: the leg from
    # the previous fix is flown around ``arc_centre`` (``arc_turn`` R = clockwise),
    # not as a straight line. The radius is centre -> this fix.
    arc_centre: Point | None = None
    arc_turn: str = "R"
    # Which loaded procedure (if any) this leg belongs to - "" for a plain
    # enroute fix. Lets the FPL page group/annotate procedure legs and remove
    # a whole procedure at once (Pilot's Guide sec.4 p.58-59: "Remove
    # Approach?"/"Remove Arrival?"/"Remove Departure?", and the CLR-key
    # shortcut on a procedure's title).
    proc_kind: str = ""          # approach | star | sid
    proc_ident: str = ""

    @classmethod
    def from_entry(cls, entry, **flags) -> "PlanWaypoint":
        """Build from any nav-db entry that has ``.ident`` and ``.pos``."""
        kind = {
            "Airport": "apt",
            "VhfNavaid": "vor",
            "NdbNavaid": "ndb",
            "UserWaypoint": "user",
        }.get(type(entry).__name__, "wpt")
        return cls(entry.ident, entry.pos, kind, **flags)

    @property
    def stop_here(self) -> bool:
        """The sequencer suspends rather than auto-advancing past this fix."""
        return self.is_map or self.hold or self.manual


@dataclass
class FlightPlan:
    """An ordered list of waypoints. The active leg runs
    ``waypoints[active - 1] -> waypoints[active]``.
    """

    waypoints: list[PlanWaypoint] = field(default_factory=list)
    active: int = 1             # index of the TO waypoint
    comment: str = ""           # catalog label, e.g. "KBOS/KJFK" (Pilot's Guide sec.5.2)
    source: str = ""            # the planner's name of a stored plan that came from there (planner_plans.py)

    def __len__(self) -> int:
        return len(self.waypoints)

    def clear(self) -> None:
        self.waypoints.clear()
        self.active = 1

    def append(self, wp: PlanWaypoint) -> None:
        self.waypoints.append(wp)

    def insert(self, index: int, wp: PlanWaypoint) -> None:
        index = max(0, min(index, len(self.waypoints)))
        self.waypoints.insert(index, wp)
        if index < self.active:
            self.active += 1

    def delete(self, index: int) -> None:
        if not 0 <= index < len(self.waypoints):
            return
        self.waypoints.pop(index)
        if index < self.active:
            self.active -= 1
        self.active = max(1, min(self.active, max(1, len(self.waypoints) - 1)))

    def index_of(self, ident: str) -> int:
        ident = ident.strip().upper()
        for i, wp in enumerate(self.waypoints):
            if wp.ident == ident:
                return i
        return -1

    def activate_leg(self, to_index: int) -> None:
        if 1 <= to_index < len(self.waypoints):
            self.active = to_index

    @property
    def has_active_leg(self) -> bool:
        return 1 <= self.active < len(self.waypoints)

    @property
    def from_wp(self) -> PlanWaypoint | None:
        return self.waypoints[self.active - 1] if self.has_active_leg else None

    @property
    def to_wp(self) -> PlanWaypoint | None:
        return self.waypoints[self.active] if self.has_active_leg else None

    def wp_after_active(self) -> PlanWaypoint | None:
        i = self.active + 1
        return self.waypoints[i] if 0 <= i < len(self.waypoints) else None


@dataclass(frozen=True, slots=True)
class DirectTo:
    """An active Direct-To: a straight course from ``origin`` to ``target``.

    ``course`` is frozen at activation (a real GNS holds the original DTK, so
    off-course flight shows as cross-track, not a moving needle).
    """

    target: PlanWaypoint
    origin: Point
    course: float               # true, deg
    fpl_index: int = -1         # >=0 if the target is also in the flight plan
    vtf: bool = False           # vectors-to-final: the course is the final approach course, not one from the airplane


# --------------------------------------------------------------------------- #
# derived nav state (what instruments / render consume)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class NavState:
    valid: bool = False                 # is there a navigable active leg?
    mode: str = "NOWPT"                 # LEG | DTO | OBS | SUSP | NOWPT
    cdi_source: str = "GPS"             # GPS | VLOC
    from_ident: str = ""
    to_ident: str = ""
    dtk: float | None = None           # desired track, true deg
    brg: float | None = None           # bearing to the TO fix, true deg
    xtk_nm: float | None = None        # + == right of course
    tke: float | None = None           # track angle error, signed deg
    dist_nm: float | None = None       # distance to the TO fix
    dtg_nm: float | None = None        # distance to go along the active leg
    to_from: str = ""                  # TO | FROM (OBS only; else TO)
    wpt_alert: bool = False            # "WPT" - sequence imminent ("NEXT DTK ...")
    turn_anticipation: bool = False
    turn_now: bool = False             # at the turn point ("TURN TO ...")
    next_dtk: float | None = None      # DTK of the leg after the sequence
    turn_deg: float | None = None      # that turn, + = right; None = this is where the guidance ends
    turn_in_s: float | None = None     # seconds until it begins
    cdi_scale_nm: float | None = None  # GPS CDI full-scale each side (5.0/1.0/0.30)
    annunciators: tuple[str, ...] = ()  # SUSP / OBS / WPT / LOI ...
    service: str = ""                  # WAAS unit only: ENR / TERM / LPV / L/VNAV / LP / LNAV (level of service)


@dataclass(frozen=True, slots=True)
class GlidePath:
    """The WAAS unit's vertical guidance (an LPV / L/VNAV glidepath), the same convention as an ILS
    glideslope: ``vdev`` -1..+1, **+ = below the path = fly up**."""

    valid: bool = False
    vdev: float = 0.0
    service: str = ""            # "LPV" | "L/VNAV" | "LNAV+V" | "LP+V" (the last two are advisory)
    gpa_deg: float = 0.0
    height_error_ft: float = 0.0  # + = above the path


# vertical full-scale of the GPS glidepath needle: the trainer assumes the ILS-equivalent +/-0.7 deg (the 500W
# Pilot's Guide says the LPV "can be flown identically to a standard ILS" but gives no vertical scale)
_GP_FULL_SCALE_DEG = 0.7
# The 530W's SBAS condition, a training control (the trainer has no GPS integrity data): the guide describes what
# the unit does when integrity falls, not when it does (500W Pilot's Guide p.114-115, messages sec.).
SBAS_STATES = ("OK", "ADV LOST", "DEGRADED", "LOSS")
_DOWNGRADE_LEAD_S = 60.0           # "Approach downgraded" comes 60 s before the FAF
_MISSED_STRAIGHT_DEG = 30.0        # a missed approach turning more than this onto its first waypoint annunciates TERM, not MAPR
_ADVISORY_TCH_FT = 50.0            # LNAV+V / LP+V threshold crossing height (not published; trainer's assumption)
_WAAS_ENROUTE_NM = 2.0             # 500W Pilot's Guide: ENR 2.0 nm, TERM 1.0 nm, approach 0.3 nm
_MAP_FULL_SCALE_NM = 350.0 / 6076.115   # "CDI scaling continues to tighten from 0.3 NM to 350 feet" at the MAP


# --------------------------------------------------------------------------- #
# page / cursor scaffold
# --------------------------------------------------------------------------- #
# each WPT sub-page resolves only its own category (Pilot's Guide sec.4.2:
# the Airport/Intersection/NDB/VOR pages are separate lookups) - the value
# matches navdata.NavDatabase.find/nearest_fix's ``kind`` argument.
_NRST_OPENABLE = frozenset({"Nearest APT", "Nearest VOR", "Nearest NDB", "Nearest INT", "Nearest User"})
_WPT_PAGES = ("Airport", "Airport Runway", "Airport Freq", "Intersection", "NDB", "VOR")
_WPT_PAGE_KIND = {"Airport": "airport", "Airport Runway": "airport", "Airport Freq": "airport", "Intersection": "waypoint",
                  "NDB": "ndb", "VOR": "vhf", "User Waypoint": "user"}


# --------------------------------------------------------------------------- #
# frequencies the pages can put in the standby COM / VLOC window (Pilot's Guide sec.1 "Auto-Tuning", p.23-25)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True)
class FreqEntry:
    """One tunable frequency: ``radio`` is "COM" or "VLOC" (which standby field ENT fills)."""
    label: str
    mhz: float
    radio: str
    note: str = ""            # "RX" = receive only (the guide's ATIS example)


# the Airport Frequency page lists "ATIS, clearance delivery, ground control, tower, unicom, approach and departure"
# (p.95) plus the CTAF the Nearest Airport page shows; ILS / LOC frequencies follow
_COM_LISTING = (("ATIS", "ATIS"), ("ASOS", "ASOS"), ("AWOS", "AWOS"), ("CLNC", "CLEARANCE"), ("GND", "GROUND"), ("TWR", "TOWER"),
                ("CTAF", "CTAF"), ("UNICOM", "UNICOM"), ("APP", "APPROACH"), ("DEP", "DEPARTURE"))


# Nearest Airspace Page alert conditions and their MSG-queue wording (Pilot's Guide p.121-122), most severe
# first - "inside" wins over "near_ahead" wins over "near" wins over "ahead".
_AIRSPACE_SEVERITY = {"ahead": 1, "near": 2, "near_ahead": 3, "inside": 4}
_AIRSPACE_ALERT_MSG = {
    "ahead": "Airspace ahead - less than 10 minutes",
    "near_ahead": "Airspace near and ahead",
    "near": "Near airspace less than 2nm",
    "inside": "Inside Airspace",
}


def airport_frequencies(db, apt) -> list[FreqEntry]:
    """The Airport Frequency / NAV/COM list for one airport: its COM frequencies, then each runway's ILS/LOC."""
    out: list[FreqEntry] = []
    for use, label in _COM_LISTING:
        for mhz in apt.comms.get(use, []):
            out.append(FreqEntry(label, mhz, "COM", "RX" if use in ("ATIS", "ASOS", "AWOS") else ""))
    for ident, rwy in sorted(apt.runways.items()):
        if rwy.ils_ident:
            for n in db.vhf.get(rwy.ils_ident, [])[:1]:
                out.append(FreqEntry(f"{'ILS' if rwy.ils_category else 'LOC'} {rwy.number}", n.freq_mhz, "VLOC"))
    return out


# the Airport Location / Nearest Airport "Approach" field: ILS, MLS, LOC, LDA, SDF, GPS, VOR, RNAV ("RNV"), LORAN,
# NDB, TACAN, ... (p.91), best first; keyed by the ARINC 424 approach-ident prefix. A CIFP "R" (RNAV (GPS)) is a GPS approach.
_APPROACH_KIND = {"I": "ILS", "L": "LOC", "B": "LOC", "X": "LDA", "U": "SDF", "R": "GPS", "P": "GPS", "J": "GPS",
                  "V": "VOR", "S": "VOR", "D": "VOR", "H": "RNV", "N": "NDB", "Q": "NDB", "T": "TCN"}
_APPROACH_RANK = ("ILS", "LOC", "LDA", "SDF", "GPS", "VOR", "RNV", "NDB", "TCN")
# route types that genuinely fly a ground-based facility's own fixed course - the only ones
# `_approach_vloc_freq` may auto-tune a runway's ILS for (F76). RNAV (GPS)/RNP ("R"/"P"/"J"/"H")
# and VOR/NDB ("V"/"S"/"D"/"N"/"Q"/"T") approaches have no reason to share an unrelated runway
# ILS's course, even when that runway happens to have one.
_APPROACH_ILS_FAMILY = {"I", "L", "B", "X", "U"}


def best_approach(db, ident: str) -> str:
    """Best available instrument approach at an airport, "VFR" when it has none (p.91)."""
    kinds = {_APPROACH_KIND[i[:1]] for i in db.approach_idents(ident) if i[:1] in _APPROACH_KIND}
    return next((k for k in _APPROACH_RANK if k in kinds), "VFR")


def airport_com_freq(apt) -> FreqEntry | None:
    """What the Nearest Airport page shows: "Tower or CTAF Frequency" (p.116)."""
    for use, label in (("TWR", "TOWER"), ("CTAF", "CTAF"), ("UNICOM", "UNICOM")):
        if apt.comms.get(use):
            return FreqEntry(label, apt.comms[use][0], "COM")
    return None


@dataclass
class PageCursor:
    """Big-knob selects the page group / moves the cursor between fields;
    small-knob selects the page / edits the active field. CRSR toggles."""

    group: int = 0
    page: int = 0
    cursor_on: bool = False
    field: int = 0
    # last page shown in each OTHER group, keyed by group index - the real
    # 530 is "sticky": leaving a group and coming back returns to whichever
    # page you were last on there, it doesn't reset to page 1 every time.
    # (dataclasses.field, fully qualified: this class's own `field` attribute
    # above shadows the bare name by the time this line executes.)
    _last_page: dict = dataclasses.field(default_factory=dict)
    pages: dict = dataclasses.field(default_factory=lambda: PAGES_500)   # the unit's own (`Variant.pages`)
    knob_groups: int | None = None      # how many of them the big knob reaches; None = all
    _before_fpl: tuple | None = None    # (group, page) the FPL key was pressed on

    @property
    def group_name(self) -> str:
        return list(self.pages)[self.group]

    @property
    def page_name(self) -> str:
        return self.pages[self.group_name][self.page]

    def go_to(self, group: str, page: str | None = None) -> None:
        """Show ``page`` (default: the first) of page group ``group``, cursor off."""
        self.group = list(self.pages).index(group)
        self.page = self.pages[group].index(page) if page else 0
        self.cursor_on = False
        self.field = 0

    def on_outer(self, delta: int) -> None:
        """Big knob: page group / cursor field. The GNS knobs do NOT wrap -
        they stop at the ends of the list."""
        if not delta:
            return
        if self.cursor_on:
            self.field = max(0, self.field + (1 if delta > 0 else -1))
        else:
            top = (self.knob_groups or len(self.pages)) - 1
            if self.group > top:            # a key's own group: the knob goes back among the ordinary ones
                self.group = (self._before_fpl or (0, 0))[0]
            else:
                self._last_page[self.group] = self.page
            self.group = max(0, min(top, self.group + delta))
            n = len(self.pages[self.group_name])
            self.page = min(self._last_page.get(self.group, 0), n - 1)

    def on_inner(self, delta: int) -> None:
        """Small knob: page within the group (no wrap)."""
        if not delta:
            return
        if self.cursor_on:
            return  # field editing is render-tier; nothing to do yet
        pages = self.pages[self.group_name]
        self.page = max(0, min(len(pages) - 1, self.page + delta))

    def toggle_cursor(self) -> None:
        self.cursor_on = not self.cursor_on
        self.field = 0

    def go_to_default_nav(self) -> None:
        """Jump to NAV group / Default NAV page (GNS "hold CLR" shortcut)."""
        self.go_to("NAV")

    def go_to_flight_plan(self) -> None:
        """Jump to the Flight Plan page (in the FPL group, on a unit that has one)."""
        if self.page_name not in ("Flight Plan", "Flight Plan Catalog"):
            self._before_fpl = (self.group, self.page)
        self.go_to("FPL" if "FPL" in self.pages else "NAV", "Flight Plan")

    def flight_plan_key(self) -> None:
        """FPL key: the Flight Plan page, and "press the FPL Key again to return to the previous page"
        (GNS 430 Pilot's Guide sec. 6.2)."""
        if "FPL" in self.pages and self.group_name == "FPL":
            self.group, self.page = self._before_fpl or (0, 0)
            self.cursor_on = False
        else:
            self.go_to_flight_plan()

    def go_to_vnav(self) -> None:
        """Jump to the VNAV page (ALT bezel key), in the NAV group or, on a unit that has one, its own."""
        group = "VNAV" if "VNAV" in self.pages else "NAV"
        if group == "VNAV" and self.group_name not in ("VNAV", "FPL"):
            self._before_fpl = (self.group, self.page)
        self.go_to(group, "VNAV")

    def vnav_key(self) -> None:
        """VNAV key: as the FPL key, pressed again it goes back (a guess: the 530 guide does not say)."""
        if self.group_name == "VNAV":
            self.group, self.page = self._before_fpl or (0, 0)
            self.cursor_on = False
        else:
            self.go_to_vnav()


# --------------------------------------------------------------------------- #
# Direct-To identifier entry (Select Direct-To Waypoint page)
# --------------------------------------------------------------------------- #
_IDENT_CHARS = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789"
_IDENT_LEN = 6


@dataclass
class DirectToEntry:
    """The editable identifier buffer behind the Direct-To page: the big knob
    moves the cursor, the small knob spins the character under it."""

    chars: list[str] = field(default_factory=lambda: [" "] * _IDENT_LEN)
    cursor: int = 0
    confirming: bool = False   # True once ENT has confirmed the ident -> "Activate?"
    # set when DCT was pressed with the Flight Plan cursor on a leg's TO waypoint:
    # a second DCT press turns this dialog into the "Activate Leg?" window
    leg_row: int | None = None
    # the rest is for the page itself (guide_pages.GuidePages)
    field: str = "ident"            # where the cursor is: ident | fpl | nrst | crs | act
    row: int = 0                    # in the FPL / NRST window
    course: float | None = None     # pilot-selected course, true
    target: object = None           # a PlanWaypoint not in the database ("+MAP"), or that of ``entry``
    entry: object = None            # the database entry found by its name or city, which may share its identifier
    typed: list | None = None       # the facility name or city being spelled: [characters, position, entry or None]

    def set_ident(self, ident: str) -> None:
        self.chars[:] = list(ident.strip().upper()[:_IDENT_LEN].ljust(_IDENT_LEN))
        self.cursor = 0
        self.course = self.target = self.entry = self.typed = None

    @classmethod
    def seeded(cls, ident: str = "") -> "DirectToEntry":
        buf = list(ident.strip().upper()[:_IDENT_LEN].ljust(_IDENT_LEN))
        cur = max(0, min(_IDENT_LEN - 1, len(ident.strip()) - 1)) if ident.strip() else 0
        return cls(buf, cur)

    def ident(self) -> str:
        return "".join(self.chars).strip()

    def move_cursor(self, delta: int) -> None:
        self.cursor = max(0, min(_IDENT_LEN - 1, self.cursor + delta))

    def scroll_char(self, delta: int) -> None:
        cur = self.chars[self.cursor]
        i = _IDENT_CHARS.find(cur if cur in _IDENT_CHARS else " ")
        self.chars[self.cursor] = _IDENT_CHARS[(i + delta) % len(_IDENT_CHARS)]


# --------------------------------------------------------------------------- #
# PROC key - approach / arrival / departure selector
# --------------------------------------------------------------------------- #
# Menu labels; the ACTIVATE choices only appear once an approach is loaded.
_PROC_APPROACH = "SELECT APPROACH"
_PROC_ARRIVAL = "SELECT ARRIVAL"
_PROC_DEPARTURE = "SELECT DEPARTURE"
_PROC_ACT_APPR = "ACTIVATE APPROACH"
_PROC_ACT_VTF = "ACTIVATE VECTORS-TO-FINAL"
_PROC_VECTORS = "VECTORS"
_PROC_MENU_KIND = {_PROC_APPROACH: "approach", _PROC_ARRIVAL: "star",
                   _PROC_DEPARTURE: "sid"}


def _step_row(sel: int, delta: int, n: int, disabled) -> int:
    """Move ``delta`` rows down a list of ``n``, over the disabled ones; it stops at the ends."""
    for _ in range(abs(delta)):
        i = sel + (1 if delta > 0 else -1)
        while 0 <= i < n and i in disabled:
            i += 1 if delta > 0 else -1
        if not 0 <= i < n:
            break
        sel = i
    return sel


@dataclass
class ProcSelect:
    """Modal state behind the PROC key: a wizard (menu -> pick procedure ->
    pick transition -> Load?/Activate?) that ends in
    :meth:`GpsNav.load_procedure` (and, for "Activate?", `_activate_approach`
    right after). Only display state lives here - the database lookups are
    :class:`GpsNav`'s job.

    The final Load?/Activate? step mirrors the Pilot's Guide (190-00181-00
    Rev. H) sec.5 verbatim, p.61 step 5: "Rotate the large right knob to
    highlight 'Load?' or 'Activate?' (approaches only) and press ENT.
    ('Load?' adds the procedure to the flight plan without immediately using
    it for navigation guidance... 'Activate?' adds the procedure to the
    flight plan and begins navigating [it].)" - SIDs/STARs only ever offer
    "Load?" at this step (arrivals/departures are activated later, the same
    way any other flight-plan leg is)."""

    airport: str = ""
    step: str = "MENU"                    # MENU | PROC | TRANS | LOADACT
    kind: str = ""                        # approach | star | sid  (step PROC on)
    proc_ident: str = ""                  # chosen procedure (step TRANS on)
    transition: str | None = None         # chosen transition (step LOADACT)
    has_trans_step: bool = True           # False if TRANS was skipped (no choices)
    activate: bool = False                # what was picked at LOADACT, while the CAUTION window asks
    options: list[str] = field(default_factory=list)
    sel: int = 0
    disabled: frozenset = frozenset()     # rows shown greyed out, which the cursor skips

    def move(self, delta: int) -> None:
        if delta and self.options:
            self.sel = _step_row(self.sel, delta, len(self.options), self.disabled)

    @property
    def current(self) -> str:
        return self.options[self.sel] if 0 <= self.sel < len(self.options) else ""

    @property
    def title(self) -> str:
        if self.step == "MENU":
            return f"PROCEDURES  {self.airport}".rstrip()
        if self.step == "PROC":
            return f"{self.airport}  {self.kind.upper()}"
        if self.step == "TRANS":
            return f"{self.proc_ident}  TRANSITION"
        return f"{self.proc_ident}  LOAD/ACTIVATE"


# --------------------------------------------------------------------------- #
# MNU key - page-context menu (Flight Plan / Flight Plan Catalog)
# --------------------------------------------------------------------------- #


@dataclass
class FplMenu:
    """The small pop-up the MNU key opens on the Flight Plan / Flight Plan
    Catalog pages (Pilot's Guide sec.5.2): big knob picks a row, ENT applies
    it, CLR or a second MNU press cancels without doing anything."""

    options: list[str] = field(default_factory=list)
    sel: int = 0
    leg_row: int | None = None      # the FPL waypoint the cursor was on (ACTIVATE LEG)
    disabled: frozenset = frozenset()   # rows shown greyed out, which the cursor skips
    title: str = "PAGE MENU"
    dto: bool = False               # opened over the Direct-to page

    def move(self, delta: int) -> None:
        if delta and self.options:
            self.sel = _step_row(self.sel, delta, len(self.options), self.disabled)

    @property
    def current(self) -> str:
        return self.options[self.sel] if 0 <= self.sel < len(self.options) else ""


@dataclass
class AirspaceInfo:
    """The Airspace Information Page + its Frequency Page (Pilot's Guide p.122-123): ENT on a highlighted
    Nearest Airspace Page row opens this - a modal overlay, like ``FplMenu``/the Direct-To dialog. The airspace
    itself is held by reference (not looked up by ident+class) so a duplicate-ident shelf - Class B areas are
    published as several overlapping records, one per altitude tier - keeps its own floor/ceiling correctly."""

    airspace: Airspace
    sel: int = 0            # 0 = "View Frequencies?", 1 = "Done?" (scrolled together, p.123 steps 6-7)
    freqs_open: bool = False
    freq_sel: int = 0       # 0..len(freqs)-1 = a frequency; len(freqs) = the Frequency Page's own "Done?" row


# --------------------------------------------------------------------------- #
# VNAV - a straight-line descent/climb profile to a flight-plan fix
# --------------------------------------------------------------------------- #
# The real GNS 530's VNAV page (Pilot's Guide sec.10/11, "Vertical
# Navigation") programs a vertical SPEED ("VS Profile" / "Vertical Speed
# Desired", ft/min - default a 400 fpm descent rate), not a flight-path
# angle - there is no angle field on the real unit at all. The live "VSR"
# (Vertical Speed Required) readout is what tells the pilot the rate needed
# right now to stay on that profile; this trainer's earlier angle_deg field
# was a misremembered invention, not the real GNS 530 behavior - corrected
# per playtest feedback (round 5), cross-checked against the Pilot's Guide's
# actual field labels.
_VNAV_MIN_VS_FPM = -2000.0
_VNAV_MAX_VS_FPM = 2000.0
_VNAV_DEFAULT_VS_FPM = -400.0
_VNAV_MIN_GS_KT = 35.0          # Pilot's Guide: VNAV needs > 35 kt groundspeed
_FT_PER_NM = 6076.115949


@dataclass(frozen=True, slots=True)
class VnavProfile:
    """The pilot-entered VNAV target: cross ``target_ident`` at
    ``target_alt_ft``, descending/climbing at ``vs_fpm`` (+ = climb,
    - = descend - Pilot's Guide's "VS Profile"/"Vertical Speed Desired"
    field; this trainer's version has no "distance before" offset field)."""

    target_ident: str = ""
    target_alt_ft: float = 0.0
    vs_fpm: float = _VNAV_DEFAULT_VS_FPM
    armed: bool = False


@dataclass(frozen=True, slots=True)
class VnavStatus:
    """What `GpsNav.vnav_status()` reports each tick - deliberately decoupled
    from `update()`/`NavState` because altitude isn't otherwise part of this
    core's state (`update()` only ever sees pos/track/gs)."""

    valid: bool = False                      # armed, target resolved, ahead of us, GS usable
    target_ident: str = ""
    target_alt_ft: float = 0.0
    vs_fpm: float = _VNAV_DEFAULT_VS_FPM
    distance_to_target_nm: float | None = None
    required_alt_ft: float | None = None     # ideal altitude at the present position
    tod_distance_nm: float | None = None     # distance-to-go needed to fly the profile
    distance_to_tod_nm: float | None = None  # + = TOD ahead; - = past TOD, should descend
    deviation_ft: float | None = None        # actual - required; + = above the path
    alert: bool = False                      # within 1 nm of the top of descent
    required_vs_fpm: float | None = None     # VSR - live rate needed right now, independent of vs_fpm
    time_to_tod_min: float | None = None     # ETE to the top of descent at current GS


# --------------------------------------------------------------------------- #
# unit view configuration (530 vs 430)
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class Variant:
    """How one physical unit displays the shared :class:`GpsNav` state.

    The state machine does not branch on this - only ``render.py`` and the
    thin ``gns530`` / ``gns430`` wrappers read it.
    """

    name: str                       # "GNS 530" / "GNS 430"
    short: str                      # "530" / "430" (CLI / labels)
    screen_rows: int                # data / flight-plan rows the screen shows
    screen_px: tuple[int, int]      # nominal screen pixel size (render scales)
    bezel_aspect: float             # faceplate width / height
    screen_frac: tuple[float, float, float, float]  # screen cutout (x0,y0,x1,y1)
    pages: dict[str, list[str]] = field(default_factory=lambda: PAGES_500)
    # A WAAS/SBAS unit (GNS 530W): en-route CDI 2.0 nm, angular final-approach scaling, LPV / L/VNAV
    # vertical guidance and level-of-service annunciations (500W Series Pilot's Guide 190-00357-00).
    # The state machine reads this as a capability flag, not a fork of its logic.
    waas: bool = False
    knob_groups: int | None = None            # page groups the large knob reaches (None = all of ``pages``)
    map_ranges: tuple[float, ...] = ()        # the RNG key's steps, nm top to bottom (empty = a free zoom)
    nav_ranges: tuple[float, ...] = ()        # the same for a map on the Default NAV page (empty = it has none)
    nav_fields: tuple[str, ...] = NAV_FIELDS  # the data fields as delivered: Default NAV page ...
    map_fields: tuple[str, ...] = MAP_FIELDS  # ... and Map page
    aux_items: dict[str, tuple] = field(default_factory=lambda: AUX_ITEMS)      # the lists on the AUX pages
    map_setup: dict[str, tuple] = field(default_factory=lambda: MAP_SETUP)      # the groups of the Map Setup window
    alarms_with_cdi: bool = False             # the airspace alarms are on the CDI/Alarms page, not on one of their own
    terminal_nm: float = 30.0                 # the terminal area: the CDI scale, and no airspace alerts on an approach
    nearest_max: int = 9                      # entries on the NRST pages
    schedule_digits: int = 5                  # a time in the Scheduler: hhhmm, or hhhmmss
    plan_max: int = 31                        # waypoints in a stored flight plan
    full_menus: bool = False                  # a menu lists what does not apply now too, greyed out

    def step_range(self, rng: float, step: int) -> float:
        """The map range after one press of RNG: ``step`` +1 zooms out, -1 zooms in."""
        if not self.map_ranges:
            return max(2.0, min(160.0, rng * 1.5 ** step))
        if step > 0:
            return next((r for r in self.map_ranges if r > rng * 1.001), self.map_ranges[-1])
        return next((r for r in reversed(self.map_ranges) if r < rng * 0.999), self.map_ranges[0])


# The real GNS 530 faceplate is 165 x 120 mm; the 430 is 165 x 69 mm (same
# width, ~half the height -> the moving-map / data screen shows far fewer rows).
VARIANT_530 = Variant(
    name="GNS 530",
    short="530",
    screen_rows=12,
    screen_px=(320, 234),
    bezel_aspect=1080.0 / 782.0,
    # as gns530_bezel.SCREEN, which draws this front
    screen_frac=(0.1741, 0.0972, 0.8426, 0.7724),
    pages=PAGES_500,
    knob_groups=KNOB_GROUPS_400,
    map_ranges=MAP_RANGES_NM,
    nav_ranges=NAV_RANGES_NM,
    nav_fields=NAV_FIELDS_500,
    map_fields=MAP_FIELDS_500,
    aux_items=AUX_ITEMS_500,
    map_setup=MAP_SETUP_500,
    full_menus=True,
    schedule_digits=7,
    alarms_with_cdi=True,
)

# the same faceplate and keys; the 500W guide has a second setup page, 25 nearest and a terminal area of 31 nm
VARIANT_530W = replace(VARIANT_530, name="GNS 530W", waas=True, pages=PAGES_500W, aux_items=AUX_ITEMS_500W, terminal_nm=31.0,
                       nearest_max=25, plan_max=100)

VARIANT_430 = Variant(
    name="GNS 430",
    short="430",
    screen_rows=5,
    screen_px=(240, 128),
    bezel_aspect=610.0 / 268.0,
    # as gns430_bezel.SCREEN, which draws this front
    screen_frac=(0.2475, 0.1194, 0.7984, 0.7873),
    pages=PAGES_400,
    knob_groups=KNOB_GROUPS_400,
    map_ranges=MAP_RANGES_NM,
)


# --------------------------------------------------------------------------- #
# the state machine
# --------------------------------------------------------------------------- #
class GpsNav(GuidePages):
    _menu_class, _entry_class, _plan_waypoint_class = FplMenu, DirectToEntry, PlanWaypoint

    def __init__(self, db: NavDatabase, *, today: date | None = None,
                 variant: Variant = VARIANT_530):
        self.db = db
        self.today = today
        self.variant = variant
        self.fpl = FlightPlan()
        self.dto: DirectTo | None = None
        self.suspended = False
        self.obs_active = False
        self.obs_course = 0.0           # true deg
        self.cdi_source = "GPS"
        self.cursor = PageCursor(pages=variant.pages, knob_groups=variant.knob_groups)
        self._guide_init()
        self.messages: list[str] = []
        self._course_msg: str | None = None     # the live "Set course to ###" message, if posted
        self._steep_key: tuple | None = None    # the leg "Steep turn ahead" was last posted for
        self._dto_dialog: DirectToEntry | None = None
        self._proc_dialog: ProcSelect | None = None   # PROC key selector overlay
        self._proc_airport = ""                        # airport of the last-loaded procedure
        self.wpt_entry = DirectToEntry.seeded("")   # WPT-page identifier lookup
        self.nrst_sel = 0                            # selection row on a NRST page
        self._wpt_return: tuple[int, int] | None = None   # (group, page) to CLR back to from a WPT page opened off a NRST row
        self.nrst_col = 0                            # 0 = identifier, 1 = frequency (Nearest APT / VOR)
        self.nrst_facility = 0                       # ARTCC/FSS: which of the 5 nearest (small knob, p.119)
        self.nrst_freq_sel = 0                        # ARTCC/FSS: highlighted frequency within that facility (large knob)
        self.wpt_field = 0                           # WPT pages: 0 = identifier, 1 = frequency list
        self.wpt_sel = 0                             # ... the highlighted frequency
        self.navcom_apt = 0                          # NAV/COM page: which flight-plan airport
        self.navcom_sel = -1                         # -1 = the airport field, >=0 a frequency row
        self.tune_requests: list[tuple[str, float, str]] = []   # ("COM"|"VLOC", MHz, label) for main.py
        self._fpl_edit: dict | None = None           # {"row": int, "buf": DirectToEntry?}
        self._leg_confirm: dict | None = None        # "Activate Leg?" window: {"row": int}
        self._remove_confirm: dict | None = None     # "REMOVE WAYPOINT"/"Remove Approach?" etc.: {"kind": ..., "row": int|None}
        self._restart_confirm: dict | None = None    # "Restart Approach?" window (PROC reactivating a flown approach): {"vtf": bool}
        self._fpl_menu: FplMenu | None = None    # MNU pop-up: Flight Plan / Catalog page
        self.fpl_catalog: list[FlightPlan | None] = [None] * CATALOG_SIZE  # FPL 01-19
        self.planner_seen: dict[str, dict] = {}      # what planner_plans.py put in the catalog
        self.cat_sel = 0                             # selected row on the Catalog page
        self.vnav = VnavProfile()                    # the VNAV page's pilot-entered target
        self.vnav_field = 0                          # 0=target 1=altitude 2=angle
        self.wx_sel = 0                               # selected station on the Weather page
        self.wx_scroll = 0                            # line offset into that station's METAR/TAF text
        self.chart_airport_sel = 0                    # selected airport on the Charts page
        self.chart_sel = 0                            # selected chart within that airport
        self._expiry_warned = False
        self._approach_active = False    # an approach procedure is loaded
        self.approach_freq: float | None = None   # VLOC freq the GNS loads to standby
        self.approach_ref: str = ""               # ... its ident (ILS / VOR)
        # A localizer has a fixed course (OBS is ignored once VLOC is tuned to
        # one) - a VOR/NDB-referenced approach does not, and needs a pilot-set
        # OBS/course card same as any other VOR radial. Only ever True via
        # `_approach_vloc_freq`'s ILS path (a runway's own `ils_ident`), so
        # `main.World._auto_vloc`'s GPS->VLOC CDI auto-switch (500W Pilot's
        # Guide p.117-118: "When the ILS approach is activated... the GNS
        # 530W automatically switches") can gate on it and only apply where
        # the guide actually documents it.
        self.approach_is_localizer: bool = False
        self._auto_vloc_done = False              # one-shot GPS->VLOC CDI switch
        self._susp_at: tuple | None = None  # (active, ident) we auto-suspended at
        self._airspace_alert_key: tuple | None = None   # (ident, category) of the last airspace alert posted
        self._airspace_info: AirspaceInfo | None = None  # Airspace Information Page modal (F65)
        self._hold_state: dict | None = None  # in-progress holding-pattern circuit
        self.cdi_alarm_max_nm: float | None = None  # AUX>Setup>CDI/Alarms override; None = Auto
        self._cdi_scale = _CDI_ENROUTE_NM  # live (slewed) GPS CDI full-scale, nm
        self._cdi_scale_init = False       # snap once instead of slewing from the
                                            # enroute default seeded above (a fresh
                                            # start near the departure airport should
                                            # read 1.0 nm immediately, not visibly
                                            # ramp 5.0 -> 1.0 over the first few seconds)
        self._nav = NavState()
        self._path = None                        # PathPoint of the loaded RNAV approach (WAAS vertical data)
        self._service: frozenset = frozenset()   # the levels of service that approach publishes
        self._advisory = None                    # (runway ident, descent angle deg) for LNAV+V / LP+V
        self._vtf_wait = False                   # 530W: vectors-to-final activated past the FAF, not sequencing yet
        self.sbas = "OK"                         # 530W: OK | ADV LOST | DEGRADED | LOSS (see SBAS_STATES)
        self._downgraded = False                 # "Approach downgraded - Use LNAV minima" has happened
        self._aborted = False                    # "Abort Approach - Loss of Navigation" has happened
        # last ownship sample (set by update())
        self._pos: Point | None = None
        self._track = 0.0
        self._gs = 0.0

    # -- flight-plan editing ---------------------------------------------
    def load_flight_plan(self, idents: list[str], *, ref: Point | None = None) -> list[str]:
        """Replace the flight plan with these fix idents. Returns the idents that
        could not be resolved (kept out of the plan)."""
        self.fpl.clear()
        self.dto = None
        self.suspended = False
        self._approach_active = False
        self.approach_freq = None
        self.approach_ref = ""
        self.approach_is_localizer = False
        self._auto_vloc_done = False
        self._susp_at = None
        self._hold_state = None
        self._proc_airport = ""
        self._path, self._service, self._advisory = None, frozenset(), None
        self._downgraded = self._aborted = False
        self.vnav = VnavProfile()
        missing: list[str] = []
        anchor = ref
        for ident in idents:
            entry = self._resolve(ident, anchor)
            if entry is None:
                missing.append(ident)
                continue
            self.fpl.append(PlanWaypoint.from_entry(entry))
            anchor = entry.pos
        self.fpl.active = 1 if len(self.fpl) >= 2 else 1
        return missing

    def load_procedure(self, airport: str, ident: str, transition: str | None = None,
                       *, append: bool = True) -> int:
        """Append a CIFP procedure to the flight plan.

        Fix-terminating legs resolve directly; non-fix legs (course/heading to
        altitude / DME / radial / intercept, DME arcs, procedure turns, holds,
        manual terminations) get a **synthesised** fix so the whole procedure
        loads. The missed-approach point, holds and manual legs are flagged so
        the sequencer suspends there instead of running on.
        Returns the number of waypoints added.
        """
        proc = self.db.procedure(airport, ident)
        if proc is None:
            return 0
        self._proc_airport = airport            # remember it for the PROC menu
        if not append:
            self.fpl.clear()
            self._approach_active = False
        kind = getattr(proc, "kind", "")
        if append and kind:
            # "Select Approach?"/"Select Arrival?"/"Select Departure?" replace
            # the current procedure of that kind rather than stacking a second
            # copy of it onto the flight plan (Pilot's Guide sec.4 p.56-57:
            # "or replace the current approach/arrival/departure with a new
            # selection").
            self.remove_procedure(kind)
        is_appr = kind == "approach"
        if is_appr:
            self._approach_active = True
            self._auto_vloc_done = False
            self._path = getattr(self.db, "path_points", {}).get((airport, ident))
            self._service = getattr(self.db, "approach_service", {}).get((airport, ident), frozenset())
            self._advisory = self._advisory_angle(proc)
            self._downgraded = self._aborted = False
        apt = self.db.airport(airport)
        anchor = (self.fpl.waypoints[-1].pos if self.fpl.waypoints
                  else (apt.pos if apt is not None else None))
        prev_true = None
        added = 0
        legs = proc.assemble(transition)
        for leg in legs:
            for wp, brg in self._expand_leg(leg, anchor, prev_true, apt):
                if kind:
                    wp = replace(wp, proc_kind=kind, proc_ident=ident)
                last = self.fpl.waypoints[-1] if self.fpl.waypoints else None
                if last is not None and last.ident == wp.ident and not wp.synthetic:
                    self.fpl.waypoints[-1] = replace(   # IF then HF at the same fix
                        last, is_iaf=last.is_iaf or wp.is_iaf,
                        is_faf=last.is_faf or wp.is_faf, is_map=last.is_map or wp.is_map,
                        fly_over=last.fly_over or wp.fly_over, hold=last.hold or wp.hold,
                        manual=last.manual or wp.manual,
                        hold_single_circuit=last.hold_single_circuit or wp.hold_single_circuit,
                        hold_inbound_true=(wp.hold_inbound_true if wp.hold
                                           else last.hold_inbound_true),
                        hold_turn=(wp.hold_turn if wp.hold else last.hold_turn),
                        hold_leg_min=(wp.hold_leg_min if wp.hold else last.hold_leg_min),
                        hold_leg_nm=(wp.hold_leg_nm if wp.hold else last.hold_leg_nm),
                        proc_kind=wp.proc_kind or last.proc_kind,
                        proc_ident=wp.proc_ident or last.proc_ident)
                    anchor = last.pos
                    continue
                self.fpl.append(wp)
                anchor = wp.pos
                if brg is not None:
                    prev_true = brg
                added += 1
        if not self.fpl.has_active_leg and len(self.fpl) >= 2:
            self.fpl.active = 1
        if is_appr:
            route_type = getattr(proc, "route_type", "") or (ident[:1] if ident else "")
            self.approach_freq, self.approach_ref, self.approach_is_localizer = \
                self._approach_vloc_freq(legs, apt, route_type)
        return added

    def procedure_preview(self, airport: str, ident: str, transition: str | None) -> list[PlanWaypoint]:
        """The waypoints a procedure would load, without touching the flight plan (the picture on its page)."""
        proc, apt = self.db.procedure(airport, ident), self.db.airport(airport)
        out: list[PlanWaypoint] = []
        anchor, prev = apt.pos if apt is not None else None, None
        for leg in (proc.assemble(transition) if proc is not None else []):
            for wp, brg in self._expand_leg(leg, anchor, prev, apt):
                if wp.synthetic:
                    continue
                if not out or out[-1].ident != wp.ident:
                    out.append(wp)
                anchor, prev = wp.pos, brg if brg is not None else prev
            if out and out[-1].is_map:
                break
        return out

    def remove_procedure(self, kind: str) -> str:
        """Remove every leg of the currently-loaded procedure of ``kind``
        ("approach"/"star"/"sid") from the active flight plan - Pilot's Guide
        sec.4 p.58 "Remove Approach?"/"Remove Arrival?"/"Remove Departure?",
        and the equivalent CLR-key shortcut on the procedure's title (p.59).
        Returns the removed procedure's ident, or "" if none of that kind
        was loaded."""
        idxs = [i for i, w in enumerate(self.fpl.waypoints) if w.proc_kind == kind]
        if not idxs:
            return ""
        proc_ident = self.fpl.waypoints[idxs[0]].proc_ident
        dto_target = self.dto.fpl_index if self.dto is not None else None
        for i in reversed(idxs):                    # delete back-to-front: indices stay valid
            self.fpl.delete(i)
        if dto_target is not None and dto_target in idxs:
            self.dto = None                          # its Direct-To target no longer exists
        if kind == "approach":
            self._approach_active = False
            self.approach_freq = None
            self.approach_ref = ""
            self.approach_is_localizer = False
            self._auto_vloc_done = False
            self._path, self._service, self._advisory = None, frozenset(), None
            self._downgraded = self._aborted = False
        return proc_ident

    def _approach_vloc_freq(self, legs, apt, route_type: str = "") -> tuple[float | None, str, bool]:
        """The VLOC frequency the GNS auto-loads to standby for a VOR/ILS
        approach: the runway's ILS, else a VOR/LOC referenced by the final
        legs. The third element is True only for the ILS path - a localizer
        has a fixed course (no OBS needed); a VOR/NDB reference does not.

        F76 (validation sweep: KIND RNP (RNAV) approach H05LZ, autopilot
        steering ~35 deg off its own course): rule 1 used to fire for *any*
        approach ending on a runway that happens to have its own ILS,
        including RNAV (GPS)/RNP approaches with no ground-based reference
        at all and no reason to share that ILS's course - H05LZ's own final
        course is 84 true, nothing like RW05L's separate ILS at 50. Once
        that ILS's frequency got staged and (wrongly) flagged as a fixed-
        course localizer, `_auto_vloc`'s GPS->VLOC auto-switch treated it
        as if H05LZ *were* that ILS, steering onto its unrelated course.
        Gated to the ILS/LOC/LDA/SDF family (a real ground-based approach
        that genuinely flies that facility's own course); RNAV/RNP/VOR/NDB
        approaches skip straight to rule 2, which returns nothing when
        there is no `recnav_ident` on the final segment - matching the real
        530W, which only auto-switches CDI source for a loaded ILS."""
        # 1) a runway leg -> that runway's ILS localizer (ILS/LOC/LDA/SDF only)
        if apt is not None and route_type in _APPROACH_ILS_FAMILY:
            for leg in legs:
                rwy = apt.runways.get((leg.fix_ident or "").strip().upper())
                if rwy is not None and rwy.ils_ident:
                    for n in self.db.vhf.get(rwy.ils_ident, []):
                        return n.freq_mhz, n.ident, True
        # 2) a recommended navaid on the final segment (FAF onward)
        seen_faf = False
        for leg in legs:
            seen_faf = seen_faf or leg.is_faf
            if seen_faf and leg.recnav_ident:
                e = self._resolve(leg.recnav_ident, apt.pos if apt is not None else self._pos, kind="db")
                if e is not None and getattr(e, "freq_mhz", None):
                    return e.freq_mhz, e.ident, False
        return None, "", False

    # -- procedure-leg synthesis --------------------------------------
    def _magvar_at(self, pos: Point | None) -> float:
        if pos is None:
            return 0.0
        try:
            navs = self.db.nearest_navaids(pos, 1, max_nm=250.0)
            return float(getattr(navs[0], "magvar_deg", 0.0)) if navs else 0.0
        except Exception:                          # pragma: no cover - defensive
            return 0.0

    def _leg_course_true(self, leg, anchor: Point | None, prev_true: float | None) -> float:
        if leg.course_mag is not None and anchor is not None:
            return norm360(leg.course_mag + self._magvar_at(anchor))
        return prev_true if prev_true is not None else 0.0

    def _recnav_pos(self, leg) -> Point | None:
        if not leg.recnav_ident:
            return None
        ref = self._pos or (self.fpl.waypoints[-1].pos if self.fpl.waypoints else None)
        e = self._resolve(leg.recnav_ident, ref, kind="db")
        return e.pos if e is not None else None

    def _resolve_proc_fix(self, ident: str, anchor, apt):
        """Resolve a procedure-leg fix ident. A runway fix (``RW08``) isn't in
        the navaid stores - take its threshold from the airport."""
        entry = self._resolve(ident, anchor, kind="db")
        if entry is None and apt is not None and ident.strip().upper().startswith("RW"):
            rwy = apt.runways.get(ident.strip().upper())
            if rwy is not None:
                return _RwyFix(ident.strip().upper(), rwy.threshold)
        return entry

    def _expand_leg(self, leg, anchor: Point | None, prev_true: float | None, apt=None):
        """Yield ``(PlanWaypoint, outbound_true | None)`` for one procedure leg."""
        lt = leg.leg_type
        flags = dict(is_iaf=leg.is_iaf, is_faf=leg.is_faf, is_map=leg.is_map,
                     fly_over=leg.is_flyover)
        crs = self._leg_course_true(leg, anchor, prev_true)

        # --- legs that already end on a real fix -------------------------
        if leg.terminates_at_fix and leg.fix_ident:
            entry = self._resolve_proc_fix(leg.fix_ident, anchor, apt)
            if entry is None:
                return
            hold = lt in (LegType.HF,)
            wp = PlanWaypoint.from_entry(
                entry, hold=hold, hold_single_circuit=hold,
                hold_inbound_true=(crs if hold else None),
                hold_turn=(leg.turn or "R").strip().upper() or "R",
                hold_leg_min=(leg.time_min if hold and leg.time_min is not None else None),
                hold_leg_nm=(leg.distance_nm if hold and leg.distance_nm is not None else None),
                **flags)
            if lt in (LegType.AF, LegType.RF) and anchor is not None:
                centre = self._recnav_pos(leg)
                if centre is not None:
                    wp = replace(wp, arc_centre=centre,
                                 arc_turn=(leg.turn or "R").strip().upper() or "R")
            if wp.arc_centre is not None:      # the course leaving an arc is its tangent
                yield wp, arc_track(wp.arc_centre, wp.arc_turn, entry.pos)
                return
            yield wp, (initial_bearing(anchor, entry.pos) if anchor is not None else None)
            return

        if anchor is None:
            return

        # --- holds / manual terminations: keep the fix, flag it ---------
        if lt in (LegType.HM, LegType.HA, LegType.FM, LegType.VM):
            if leg.fix_ident:
                entry = self._resolve(leg.fix_ident, anchor, kind="db")
                if entry is not None:
                    is_hold = lt in (LegType.HM, LegType.HA)
                    yield PlanWaypoint.from_entry(
                        entry, hold=is_hold, hold_single_circuit=False,
                        hold_inbound_true=(crs if is_hold else None),
                        hold_turn=(leg.turn or "R").strip().upper() or "R",
                        hold_leg_min=(leg.time_min if is_hold and leg.time_min is not None else None),
                        hold_leg_nm=(leg.distance_nm if is_hold and leg.distance_nm is not None else None),
                        manual=lt in (LegType.FM, LegType.VM), **flags), None
                    return
            p = destination(anchor, crs, 3.0)
            yield PlanWaypoint("(MANUAL)", p, "wpt", manual=True, synthetic=True, **flags), crs
            return

        # --- to-altitude: a point ahead on course/heading -------------
        if lt in (LegType.CA, LegType.VA, LegType.FA):
            alt = leg.alt1_ft or 0
            dist = _clampf(alt / 320.0 if alt else 3.0, 1.5, 10.0)
            start = anchor
            if lt is LegType.FA and leg.fix_ident:
                e = self._resolve(leg.fix_ident, anchor, kind="db")
                if e is not None:
                    yield PlanWaypoint.from_entry(e, **flags), None
                    start = e.pos
            label = f"({alt // 100:02d}00)" if alt else "(ALT)"
            yield PlanWaypoint(label, destination(start, crs, dist), "wpt",
                               synthetic=True, **flags), crs
            return

        # --- to-DME-distance: endpoint at rho from the recnav ---------
        if lt in (LegType.CD, LegType.VD, LegType.FD, LegType.FC):
            start = anchor
            if lt is LegType.FC and leg.fix_ident:
                e = self._resolve(leg.fix_ident, anchor, kind="db")
                if e is not None:
                    yield PlanWaypoint.from_entry(e, **flags), None
                    start = e.pos
            if lt is LegType.FC:
                dist = leg.distance_nm or 4.0
            else:
                rec = self._recnav_pos(leg)
                dist = leg.rho or leg.distance_nm or 5.0
                if rec is not None and leg.rho:
                    # march along the course until DME(rec) == rho
                    d, p = 0.0, start
                    for _ in range(40):
                        p = destination(start, crs, d)
                        if great_circle_nm(p, rec) >= leg.rho:
                            break
                        d += 0.5
                    yield PlanWaypoint(f"D{leg.rho:04.1f}", p, "wpt",
                                       synthetic=True, **flags), crs
                    return
            yield PlanWaypoint(f"D{dist:04.1f}", destination(start, crs, dist), "wpt",
                               synthetic=True, **flags), crs
            return

        # --- to-radial: intersect the course with the radial --------
        if lt in (LegType.CR, LegType.VR):
            rec = self._recnav_pos(leg)
            if rec is not None and leg.theta is not None:
                rad_true = norm360(leg.theta + self._magvar_at(rec))
                hit = intersect_radials(anchor, crs, rec, rad_true)
                if hit is not None:
                    yield PlanWaypoint(f"R{leg.theta:03.0f}", hit, "wpt",
                                       synthetic=True, **flags), crs
                    return
            yield PlanWaypoint("(RADIAL)", destination(anchor, crs, 5.0), "wpt",
                               synthetic=True, **flags), crs
            return

        # --- to-intercept: a short lead on course/heading ----------
        if lt in (LegType.CI, LegType.VI):
            yield PlanWaypoint("(INTC)", destination(anchor, crs, 3.0), "wpt",
                               synthetic=True, **flags), crs
            return

        # --- procedure turn: a single outbound extremity ----------
        if lt is LegType.PI:
            base = anchor
            if leg.fix_ident:
                e = self._resolve(leg.fix_ident, anchor, kind="db")
                if e is not None:
                    base = e.pos
            out = leg.course_mag
            out_true = norm360((out if out is not None else crs) + self._magvar_at(base))
            far = destination(base, out_true, leg.distance_nm or 4.0)
            side = -45.0 if leg.turn == "L" else 45.0
            tip = destination(far, norm360(out_true + 180.0 + side), 1.8)
            # hold_turn/hold_inbound_true aren't otherwise meaningful with
            # hold=False (no HILPT is actually flown for a PI leg) - stashed
            # here purely so render.py's map can draw a proper procedure-turn
            # barb oriented the same way the real course reversal is flown,
            # instead of an undifferentiated dot.
            yield PlanWaypoint("PT", tip, "wpt", synthetic=True,
                               hold_turn=(leg.turn or "R").strip().upper() or "R",
                               hold_inbound_true=norm360(out_true + 180.0),
                               **flags), \
                norm360(out_true + 180.0)
            return

        # unknown / VI-with-no-data: skip quietly

    def direct_to(self, target: str | PlanWaypoint, *, from_pos: Point | None = None, vtf: bool = False) -> bool:
        """Activate Direct-To. ``target`` is a fix ident or a PlanWaypoint.

        If the target is already in the flight plan, the plan is kept and
        sequencing resumes into it after the fix is reached.
        """
        origin = from_pos or self._pos
        if origin is None:
            return False
        if isinstance(target, PlanWaypoint):
            wp = target
            # the very entry passed in, not the first with its ident: an approach often repeats an
            # en-route fix, and sequencing must resume from the approach's copy
            fpl_index = next((i for i, x in enumerate(self.fpl.waypoints) if x is wp),
                             self.fpl.index_of(wp.ident))
        else:
            fpl_index = self.fpl.index_of(target)
            if fpl_index >= 0:
                wp = self.fpl.waypoints[fpl_index]
            else:
                entry = self._resolve(target, origin)
                if entry is None:
                    return False
                wp = PlanWaypoint.from_entry(entry)
        self.dto = DirectTo(wp, origin, initial_bearing(origin, wp.pos), fpl_index, vtf)
        self._vtf_wait = False
        self.suspended = False
        self.obs_active = False
        self._hold_state = None           # Direct-To abandons any hold in progress
        self._susp_at = None              # and a hold or missed approach point it goes back to counts again
        return True

    def cancel_direct_to(self) -> None:
        """Drop the Direct-To. If a flight plan is still loaded, resume it along
        the leg closest to the present position (GNS 530 Pilot's Guide sec.4)."""
        self.dto = None
        self._hold_state = None
        if self._pos is not None and len(self.fpl) >= 2:
            self.fpl.active = self._closest_leg(self._pos)

    def _closest_leg(self, pos: Point) -> int:
        """Index of the TO waypoint of the flight-plan leg nearest ``pos``."""
        best_i, best_d = self.fpl.active, float("inf")
        for i in range(1, len(self.fpl)):
            a = self.fpl.waypoints[i - 1].pos
            wb = self.fpl.waypoints[i]
            b = wb.pos
            if wb.arc_centre is not None:
                r = great_circle_nm(wb.arc_centre, b)
                sweep = arc_sweep_deg(wb.arc_centre, a, b, wb.arc_turn)
                prog = arc_progress_deg(wb.arc_centre, a, wb.arc_turn, pos)
                if prog < 0.0:
                    d = great_circle_nm(pos, a)
                elif prog > sweep:
                    d = great_circle_nm(pos, b)
                else:
                    d = abs(arc_xtk_nm(wb.arc_centre, wb.arc_turn, r, pos))
                if d < best_d:
                    best_i, best_d = i, d
                continue
            seg = great_circle_nm(a, b)
            along = along_track_nm(a, b, pos)
            if along < 0.0:
                d = great_circle_nm(pos, a)
            elif along > seg:
                d = great_circle_nm(pos, b)
            else:
                d = abs(cross_track_nm(a, b, pos))
            if d < best_d:
                best_i, best_d = i, d
        return best_i

    # -- modes ---------------------------------------------------------
    def set_obs(self, course_deg: float, *, on: bool = True) -> None:
        self.obs_course = norm360(course_deg)
        self.obs_active = on
        if on:
            self.suspended = False
            self.dto = None
            self._hold_state = None       # OBS overrides any hold in progress

    def clear_obs(self) -> None:
        self.obs_active = False

    def toggle_obs(self) -> None:
        """OBS key: enable OBS (course seeded from the current DTK / track), or
        cancel it and resume automatic sequencing."""
        if not self.awake:
            return
        if self.obs_active:
            self.clear_obs()
        else:
            seed = self._nav.dtk if self._nav.dtk is not None else self._track
            self.set_obs(seed)

    def nudge_obs(self, delta_deg: float) -> None:
        """Step the selected OBS course (no-op unless OBS is active)."""
        if self.obs_active:
            self.set_obs(self.obs_course + delta_deg)

    def toggle_suspend(self) -> None:
        """SUSP key. While a hold is actively being flown this arms/disarms an
        exit at the next inbound crossing (the GNS doesn't rip you out mid-turn);
        otherwise it's the plain SUSP/resume toggle used at a MAP or manual leg."""
        if not self.awake:
            return
        if self._hold_state is not None:
            self._hold_state["exit_requested"] = not self._hold_state["exit_requested"]
            return
        self.suspended = not self.suspended

    def toggle_cdi_source(self) -> None:
        if not self.awake:
            return
        self.cdi_source = "VLOC" if self.cdi_source == "GPS" else "GPS"

    def _check_steep_turn(self, has_next: bool, change: float, anticip_nm: float, dtg: float,
                          on_arc: bool, is_dto: bool, to_id: str) -> None:
        """GNS 530 Pilot's Guide p.175: "Steep turn ahead - This message appears approximately one
        minute prior to a turn in one of the following three conditions: 1) the turn requires a
        bank angle in excess of 25 degrees in order to stay on course, 2) the turn requires a
        course change greater than 175 degrees, or 3) during a DME arc approach the turn
        anticipation distance exceeds 90 seconds." Posted once per leg."""
        gs = self._gs
        if not has_next or gs < 30.0 or change < 1.0:
            return
        if max(0.0, dtg - anticip_nm) / gs * 3600.0 > _STEEP_TURN_LEAD_S:
            return
        key = (self.fpl.active, to_id, is_dto)
        if key == self._steep_key:
            return
        steep = change > 175.0
        if not steep and on_arc:
            steep = anticip_nm / gs * 3600.0 > 90.0
        if not steep and anticip_nm > 0.0:
            # the bank that fits this turn into the lead actually available (25 deg is the
            # unconstrained lead `turn_anticipation_nm` assumes)
            radius_m = anticip_nm / math.tan(math.radians(change / 2.0)) * 1852.0
            bank = math.degrees(math.atan((gs * 0.514444) ** 2 / (9.80665 * radius_m)))
            steep = bank > 25.5
        if steep:
            self._steep_key = key
            self.messages.append("Steep turn ahead")

    def check_course_select(self, pointer_mag: float | None, magvar: float) -> None:
        """GNS 530 Pilot's Guide p.175: "Set course to [###] - The course select for the external
        CDI (or HSI) should be set to the specified course. The message only occurs when the
        current selected course is greater than 10 degrees different from the desired track."
        ``pointer_mag`` is the external course select (None = not read / slaved to the DTK).
        The message is condition-driven: posted when it starts to apply or the required course
        changes, withdrawn when the pointer is set right (or the guidance stops applying)."""
        want = None
        nav = self._nav
        if (self.navigating and pointer_mag is not None and self.cdi_source == "GPS" and not self.obs_active
                and nav is not None and getattr(nav, "valid", False) and nav.dtk is not None):
            dtk_mag = norm360(nav.dtk - magvar)
            if abs(angle_diff(pointer_mag, dtk_mag)) > _COURSE_SELECT_MSG_DEG:
                want = f"Set course to {dtk_mag:03.0f}\u00b0"
        if want == self._course_msg:
            return
        if self._course_msg in self.messages:
            self.messages.remove(self._course_msg)
        self._course_msg = want
        if want is not None:
            self.messages.append(want)

    def ack_messages(self) -> list[str]:
        msgs, self.messages = self.messages, []
        return msgs

    def peek_messages(self) -> list[str]:
        """Read the message queue without clearing it (for the Message page)."""
        return list(self.messages)

    # -- IFR-1 events -------------------------------------------------
    @property
    def window_open(self) -> bool:
        """Whether a window over the page owns the keys (every overlay `handle_event` checks first)."""
        return not self.awake or any(x is not None for x in (
            self._proc_dialog, self._leg_confirm, self._remove_confirm, self._restart_confirm,
            self._dto_dialog, self._airspace_info, self._fpl_menu, self.closest_point)) \
            or (self.terrain is not None and self.terrain.popup)

    def handle_event(self, ev) -> None:
        """Apply one ``ifr1.Event``. Only FMS modes drive the GPS pages here;
        COM/NAV/XPDR tuning and the AP row are ``main.py``'s job."""
        if getattr(ev, "mode", None) not in (Mode.FMS1, Mode.FMS2):
            return
        pressed = tuple(getattr(ev, "pressed", ()))
        outer = getattr(ev, "outer", 0)
        inner = getattr(ev, "inner", 0)

        if not self.awake:
            self._startup_event(pressed, outer, inner)
            return
        if self.terrain is not None and self.terrain.popup:
            self._terrain_popup_event(pressed)
            return

        # the PROC selector is a modal overlay - it owns every input
        if self._proc_dialog is not None:
            self._proc_event(pressed, outer, inner)
            return

        # the "Activate Leg?" window (DCT twice on a highlighted FPL waypoint)
        if (self._remove_confirm or self._restart_confirm):
            window = self._remove_confirm or self._restart_confirm
            self._yes_no(window, outer, inner)
            if window.get("no") and "ENT" in pressed:         # "Yes? or No?"
                pressed = ("CLR",)
        if self._leg_confirm is not None:
            for btn in pressed:
                if btn == "ENT":
                    self._activate_leg(self._leg_confirm["row"])
                    self._leg_confirm = None
                elif btn in ("CLR", "DCT"):
                    self._leg_confirm = None
            return

        # "REMOVE WAYPOINT" / "Remove Approach?" etc. confirmation window
        # (CLR on the Flight Plan page, or MNU > Remove Approach/Arrival/
        # Departure) - Pilot's Guide sec.4 p.58-59
        if self._remove_confirm is not None:
            for btn in pressed:
                if btn == "ENT":
                    self._apply_remove_confirm()
                elif btn in ("CLR", "DCT", "MNU"):
                    self._remove_confirm = None
            return

        # "Restart Approach?" window - PROC > Activate Approach/Vectors-To-
        # Final while that same approach is already being flown, prior to
        # the MAP (Pilot's Guide sec.5 p.62)
        if self._restart_confirm is not None:
            for btn in pressed:
                if btn == "ENT":
                    rc = self._restart_confirm
                    self._restart_confirm = None
                    self._activate_approach(vtf=rc["vtf"])
                elif btn in ("CLR", "DCT", "MNU"):
                    self._restart_confirm = None
            return

        if self._fpl_menu is not None:
            self._menu_event(pressed, outer + inner)
            return

        # the Direct-To dialog is a modal overlay - it owns every input
        if self._dto_dialog is not None:
            self._guide_dto_event(pressed, outer, inner)
            return
        # the Airspace Information Page (+ its Frequency Page) is a modal overlay - opened by ENT on a
        # highlighted Nearest Airspace Page row (p.123)
        if self._airspace_info is not None:
            self._airspace_info_event(pressed, outer)
            return

        if self._guide_event(pressed, outer, inner):
            return

        page = self.cursor.page_name
        if self._wpt_return is not None and page not in (*_WPT_PAGES, "User Waypoint"):
            self._wpt_return = None
        for btn in pressed:
            if btn == "SWAP":
                self.toggle_cdi_source()
            elif btn == "DCT":
                self._begin_direct_to()
            elif btn == "KNOB":
                self.cursor.toggle_cursor()
                self._on_cursor_toggle(page)
            elif btn == "ENT":
                self._page_ent(page)
            elif btn == "CLR":
                self._page_clr(page)

        if not self.cursor.cursor_on:
            self.cursor.on_outer(outer)
            self.cursor.on_inner(inner)
            if self.cursor.page_name != page:
                self._guide_page_changed()
        elif outer or inner:
            self._page_edit(page, outer, inner)

    def _menu_event(self, pressed: tuple, turn: int) -> None:
        for btn in pressed:
            if btn == "ENT":
                self._apply_fpl_menu()
            elif btn in ("CLR", "MNU"):
                self._fpl_menu = None
        if self._fpl_menu is not None:
            self._fpl_menu.move(turn)

    # -- page-tier cursor editing ----------------------------------
    def _on_cursor_toggle(self, page: str) -> None:
        if self.cursor.cursor_on:
            if page == "Flight Plan":
                self._fpl_edit = {"row": max(1, self.fpl.active)}
            elif page == "Flight Plan Catalog":
                self.cat_sel = 0
            elif page == "VNAV":
                self.vnav_field = 0
            elif page.startswith("Nearest"):
                self.nrst_sel = 0
        else:
            self._fpl_edit = None
        self.nrst_col = self.wpt_field = self.wpt_sel = 0        # the cursor always (re)starts on the identifier
        self.nrst_facility = self.nrst_freq_sel = 0
        self.navcom_sel = -1

    def _page_edit(self, page: str, outer: int, inner: int) -> None:
        if page == "Flight Plan":
            ed = self._fpl_edit or {"row": 1}
            self._fpl_edit = ed
            buf = ed.get("buf")
            if buf is None and inner:
                buf = ed["buf"] = DirectToEntry.seeded("")    # the small knob starts an identifier (sec. 5.1)
            if buf is not None:
                buf.move_cursor(outer)
                self._edit_ident(buf, inner)
            elif outer:
                n = len(self.fpl.waypoints)
                ed["row"] = max(0, min(n, ed["row"] + outer))
        elif page in _WPT_PAGES:
            rows = self.wpt_runways() if page == "Airport Runway" else self.wpt_frequencies(page)
            if self.wpt_field == 0:
                # "Rotate the large right knob to highlight the frequency field" (p.105) - off the end of the identifier
                if (outer > 0 and rows and self.wpt_entry.cursor >= len(self.wpt_entry.ident()) - 1):
                    self.wpt_field, self.wpt_sel = 1, 0
                else:
                    self.wpt_entry.move_cursor(outer)
                    self._edit_ident(self.wpt_entry, inner, _WPT_PAGE_KIND.get(page))
            elif page == "Airport Runway":
                # "Rotate the small right knob to display a window listing all runways ... continue rotating to select" (p.93)
                if inner:
                    self.wpt_sel = (self.wpt_sel + inner) % len(rows)
                if outer < 0:
                    self.wpt_field = 0
            elif outer:
                if self.wpt_sel + outer < 0:
                    self.wpt_field = 0
                else:
                    self.wpt_sel = min(len(rows) - 1, self.wpt_sel + outer)
        elif page == "NAV/COM":
            rows = self.navcom_frequencies()
            if self.navcom_sel < 0:
                idents = self.navcom_airports()
                if inner and idents:               # "Rotate the small right knob to ... select the desired airport" (p.24)
                    self.navcom_apt = (self.navcom_apt + inner) % len(idents)
                if outer > 0 and rows:
                    self.navcom_sel = 0
            elif outer:
                self.navcom_sel = -1 if self.navcom_sel + outer < 0 else min(len(rows) - 1, self.navcom_sel + outer)
        elif page in ("Nearest ARTCC", "Nearest FSS"):
            # "Rotate the small right knob to select the desired center [FSS], then rotate the large right knob to
            # highlight the desired frequency" (p.119) - the opposite knob assignment from the other NRST pages.
            hits = self.nearest_for_page(page)
            if inner and hits:
                self.nrst_facility = max(0, min(len(hits) - 1, self.nrst_facility + inner))
                self.nrst_freq_sel = 0
            if outer and hits and 0 <= self.nrst_facility < len(hits):
                freqs = hits[self.nrst_facility].freqs
                self.nrst_freq_sel = max(0, min(max(0, len(freqs) - 1), self.nrst_freq_sel + outer))
        elif page.startswith("Nearest"):
            if outer:
                hits = self.nearest_for_page(page)
                if page in ("Nearest APT", "Nearest VOR") and hits:
                    # identifier then frequency, row by row: "highlight the COM frequency associated with the desired
                    # airport" (p.116) / "the frequency associated with the desired VOR" (p.118)
                    sel, col = self.nrst_sel, self.nrst_col
                    for _ in range(abs(outer)):
                        if outer > 0:
                            if col == 0:
                                col = 1
                            elif sel < len(hits) - 1:
                                sel, col = sel + 1, 0
                        elif col == 1:
                            col = 0
                        elif sel > 0:
                            sel, col = sel - 1, 1
                    self.nrst_sel, self.nrst_col = sel, col
                else:
                    self.nrst_sel = max(0, min(max(0, len(hits) - 1), self.nrst_sel + outer))
        elif page == "Flight Plan Catalog":
            if outer:
                self.cat_sel = max(0, min(len(self.fpl_catalog) - 1, self.cat_sel + outer))
        elif page == "VNAV":
            if outer:
                self.vnav_field = max(0, min(2, self.vnav_field + outer))
            if inner:
                self._vnav_edit(inner)

    def _edit_ident(self, buf: DirectToEntry, delta: int, kind: str | None = None) -> None:
        """Small knob on an identifier: it also completes it from the database (Spell'N'Find)."""
        self._spell(buf, delta, kind)

    def _page_ent(self, page: str) -> None:
        if page == "Flight Plan":
            ed = self._fpl_edit
            if ed is None:
                return
            buf = ed.get("buf")
            if buf is None:
                # Pilot's Guide sec.5.1: "turn the large right knob to select
                # the point to add the new waypoint - if an existing waypoint
                # is highlighted, the new waypoint is placed directly in
                # front of this waypoint." So the field always opens blank -
                # entering an identifier here INSERTS, it never overwrites
                # the highlighted waypoint (delete-then-CLR is how an
                # existing one is actually changed).
                ed["buf"] = DirectToEntry.seeded("")
                return
            ident = buf.ident()
            ed["buf"] = None
            if not ident:
                return
            ref = self.fpl.waypoints[-1].pos if self.fpl.waypoints else self._pos
            entry = self._resolve(ident, ref)
            if entry is None:
                self.messages.append(f"NO WAYPOINT: {ident}")
                return
            row = ed["row"]
            wp = PlanWaypoint.from_entry(entry)
            self.fpl.insert(row, wp)
            ed["row"] = row + 1     # cursor follows onto the (now shifted-down) old row
        elif page in (*_WPT_PAGES, "User Waypoint") and self._wpt_return is not None and not self.cursor.cursor_on:
            self._page_clr(page)                   # "Done?" is highlighted
        elif page in _WPT_PAGES:
            rows = self.wpt_frequencies(page)
            if self.wpt_field == 1 and 0 <= self.wpt_sel < len(rows):
                self._tune(rows[self.wpt_sel])     # ENT on a highlighted frequency: it goes to the standby field
            elif page == "Airport Freq":
                if rows and self.cursor.cursor_on:                         # "Press ENT when finished" - on to the frequency list (p.25)
                    self.wpt_field, self.wpt_sel = 1, 0
            # otherwise ENT just accepts the identifier; Direct-To is the D-> key, not ENT
        elif page == "NAV/COM":
            rows = self.navcom_frequencies()
            if self.navcom_sel >= 0 and self.navcom_sel < len(rows):
                self._tune(rows[self.navcom_sel])
            elif rows and self.cursor.cursor_on:   # ENT on the airport field: on to its frequency list
                self.navcom_sel = 0
        elif page in ("Nearest ARTCC", "Nearest FSS"):
            hits = self.nearest_for_page(page)
            if hits and 0 <= self.nrst_facility < len(hits):
                freqs = self.facility_frequencies(hits[self.nrst_facility])
                if 0 <= self.nrst_freq_sel < len(freqs):
                    self._tune(freqs[self.nrst_freq_sel])
        elif page == "Nearest Airspace":
            # ENT on a highlighted row opens the Airspace Information Page (p.122) - not a direct tune
            hits = self.nearest_for_page(page)
            if hits and 0 <= self.nrst_sel < len(hits):
                self._airspace_info = AirspaceInfo(airspace=hits[self.nrst_sel])
        elif page.startswith("Nearest"):
            hits = self.nearest_for_page(page)
            if hits and 0 <= self.nrst_sel < len(hits):
                if self.nrst_col == 1:
                    fr = self.nearest_frequency(page, hits[self.nrst_sel])
                    if fr is not None:
                        self._tune(fr)
                    return
                if page in _NRST_OPENABLE:
                    self._open_wpt_page(page, hits[self.nrst_sel])
        elif page == "Flight Plan Catalog":
            if self.cursor.cursor_on:
                self.open_stored(self.cat_sel)         # its own page (sec. 5.1); MENU > Activate Flight Plan? flies it
        elif page == "VNAV":
            if self.vnav.target_ident:
                self.vnav = replace(self.vnav, armed=not self.vnav.armed)

    def _page_clr(self, page: str) -> None:
        if page == "Flight Plan" and self._fpl_edit is not None:
            ed = self._fpl_edit
            if ed.get("buf") is not None:
                ed["buf"] = None
                return
            row = ed["row"]
            if 0 <= row < len(self.fpl.waypoints):
                # CLR pops a confirmation window before anything is actually
                # removed (Pilot's Guide sec.4 p.49 "REMOVE WAYPOINT", p.59
                # the same key on a procedure's title) - it doesn't delete
                # immediately.
                self._remove_confirm = {"kind": "waypoint", "row": row}
            return
        if page == "Flight Plan Catalog":
            self.catalog_delete(self.cat_sel)
            return
        if page == "VNAV":
            self._clear_vnav()
            return
        if page in (*_WPT_PAGES, "User Waypoint") and self._wpt_return is not None:
            if self._wpt_return == "user list":
                self._wpt_return = None
                self.open_user_list()
                return
            self.cursor.group, self.cursor.page = self._wpt_return
            self._wpt_return = None
            self.cursor.cursor_on = True
            return
        self._cancel()

    def _clear_vnav(self) -> None:
        self.vnav = VnavProfile()

    def _vnav_edit(self, delta: int) -> None:
        """VNAV page, cursor on: outer picks the field (`vnav_field`), inner
        edits it - target fix (stepped through the remaining flight plan),
        target altitude (+-100 ft), or VS profile (+-100 fpm)."""
        if self.vnav_field == 0:
            ahead = ([w.ident for w in self.fpl.waypoints[self.fpl.active:]]
                     if self.fpl.has_active_leg else [])
            if not ahead:
                return
            cur = ahead.index(self.vnav.target_ident) if self.vnav.target_ident in ahead else -1
            cur = max(0, min(len(ahead) - 1, cur + delta))
            self.vnav = replace(self.vnav, target_ident=ahead[cur], armed=False)
        elif self.vnav_field == 1:
            alt = max(0.0, self.vnav.target_alt_ft + delta * 100.0)
            self.vnav = replace(self.vnav, target_alt_ft=alt)
        else:
            vs = _clampf(self.vnav.vs_fpm + delta * 100.0, _VNAV_MIN_VS_FPM, _VNAV_MAX_VS_FPM)
            self.vnav = replace(self.vnav, vs_fpm=vs)

    def _cycle_cdi_alarm(self, delta: int) -> None:
        """Setup page, cursor on: inner knob steps through CDI/Alarms'
        Auto / 5.0 / 1.0 / 0.30 nm choices."""
        cur = (_CDI_ALARM_CHOICES.index(self.cdi_alarm_max_nm)
               if self.cdi_alarm_max_nm in _CDI_ALARM_CHOICES else 0)
        cur = max(0, min(len(_CDI_ALARM_CHOICES) - 1, cur + (1 if delta > 0 else -1)))
        self.cdi_alarm_max_nm = _CDI_ALARM_CHOICES[cur]

    def set_cdi_scale(self, nm: float | None) -> None:
        """The CDI scale kept from the last run, if the unit has such a one."""
        if nm in _CDI_ALARM_CHOICES:
            self.cdi_alarm_max_nm = nm

    # -- Flight Plan Catalog (Pilot's Guide sec.5.2): store / recall / -----
    # invert / delete whole plans. FPL 00 is always the active plan (`self.
    # fpl`); slots 0..CATALOG_SIZE-1 here are shown to the pilot as 01-19.
    def _apply_fpl_menu(self) -> None:
        menu = self._fpl_menu
        if menu is None:
            return
        self._fpl_menu = None
        self._guide_menu_apply(menu)

    def _delete_plan(self) -> None:
        self.fpl.clear()
        self.dto = None
        self._hold_state = None
        self.suspended = False

    def _copy_plan(self, plan: FlightPlan | None) -> None:
        """Copy a plan (the active or a stored one) to the first empty catalog place."""
        if plan is None or not plan.waypoints:
            return
        for i, slot in enumerate(self.fpl_catalog):
            if slot is None:
                wps = plan.waypoints
                self.fpl_catalog[i] = FlightPlan(list(wps), 1,
                                                 comment=plan.comment or f"{wps[0].ident}/{wps[-1].ident}")
                return
        self.messages.append("FLIGHT PLAN CATALOG FULL")

    def invert_flight_plan(self) -> None:
        """MNU > Invert Flight Plan: reverse waypoint order and fly it
        back-to-front. Any Direct-To or hold in progress is abandoned - the
        plan geometry underneath just changed."""
        if len(self.fpl.waypoints) < 2:
            return
        self.fpl.waypoints.reverse()
        self.fpl.active = 1
        self.dto = None
        self._hold_state = None
        self.suspended = False

    def catalog_store(self, slot: int, comment: str | None = None) -> bool:
        """Copy the active flight plan into catalog slot ``slot`` (0-based;
        shown to the pilot as FPL 01-19). ``comment`` overrides the
        auto-generated "ORIGIN/DEST" label (Pilot's Guide sec.5.2 comment
        line) - pass None to keep the plan's own comment, or auto-generate one."""
        if not 0 <= slot < len(self.fpl_catalog) or not self.fpl.waypoints:
            return False
        wps = self.fpl.waypoints
        label = comment if comment is not None else (
            self.fpl.comment or f"{wps[0].ident}/{wps[-1].ident}")
        self.fpl_catalog[slot] = FlightPlan(list(wps), 1, comment=label)
        return True

    def catalog_store_first_empty(self) -> bool:
        """Store the active plan into the first free catalog slot."""
        for i, slot in enumerate(self.fpl_catalog):
            if slot is None:
                return self.catalog_store(i)
        return False

    def catalog_load(self, slot: int) -> bool:
        """Recall stored plan ``slot`` as the new active flight plan (FPL 00).
        No-op (returns False) on an empty slot, same as the real unit."""
        if not 0 <= slot < len(self.fpl_catalog):
            return False
        stored = self.fpl_catalog[slot]
        if stored is None:
            return False
        self.fpl = FlightPlan(list(stored.waypoints), 1, comment=stored.comment)
        self.dto = None
        self._hold_state = None
        self.suspended = False
        return True

    def catalog_delete(self, slot: int) -> bool:
        if not 0 <= slot < len(self.fpl_catalog):
            return False
        self.fpl_catalog[slot] = None
        return True

    def catalog_set_comment(self, slot: int, text: str) -> bool:
        """Set a stored plan's comment line."""
        if not 0 <= slot < len(self.fpl_catalog) or self.fpl_catalog[slot] is None:
            return False
        self.fpl_catalog[slot].comment = text.strip().upper()[:16]
        return True

    def catalog_in_use(self) -> bool:
        """A stored plan's page, a menu or a question is up: not the time to change the catalog from outside."""
        return self.stored is not None or self._fpl_menu is not None or self._remove_confirm is not None

    def catalog_sort(self) -> None:
        """MNU > Sort Catalog: alphabetize stored plans by comment, packing
        empty slots to the end."""
        filled = sorted((p for p in self.fpl_catalog if p is not None),
                        key=lambda p: (p.comment or "").upper())
        self.fpl_catalog = filled + [None] * (len(self.fpl_catalog) - len(filled))

    def crossfill(self, other: "GpsNav", *, empty: bool = False) -> bool:
        """Copy the active flight plan, with its loaded approach and any Direct-To, to another GNS unit (sec. 10.2).
        ``empty``: also when there is none, which automatic crossfill needs to pass on a deletion."""
        if not (self.fpl.waypoints or self.dto is not None or empty):
            return False
        other.fpl = FlightPlan(list(self.fpl.waypoints), self.fpl.active, comment=self.fpl.comment)
        for name in ("dto", "_approach_active", "approach_freq", "approach_ref", "approach_is_localizer", "_proc_airport",
                     "_path", "_service", "_advisory"):
            setattr(other, name, getattr(self, name))
        other._hold_state = other._susp_at = None
        other._auto_vloc_done = other._downgraded = other._aborted = other.suspended = False
        self._send_users(other, [*self.fpl.waypoints, *([self.dto.target] if self.dto is not None else [])])
        return True

    # -- VNAV: a straight-line descent profile to a flight-plan fix -------
    # Deliberately decoupled from `update()` - altitude isn't otherwise part
    # of this core's state, and this keeps `NavState`/`update()`'s signature
    # untouched for every existing caller. `main`/`render` call this each
    # tick with the ownship altitude.
    def _distance_to_index(self, i: int) -> float | None:
        """Route distance from the present position to `fpl.waypoints[i]`,
        or None if that fix isn't ahead of the active leg (already passed, or
        there's no active leg / position yet)."""
        wps = self.fpl.waypoints
        if not (0 <= i < len(wps)) or self._pos is None or not self.fpl.has_active_leg:
            return None
        if i < self.fpl.active:
            return None
        act = wps[self.fpl.active]
        if act.arc_centre is not None:
            r = great_circle_nm(act.arc_centre, act.pos)
            flown = math.radians(arc_progress_deg(
                act.arc_centre, wps[self.fpl.active - 1].pos, act.arc_turn, self._pos)) * r
            dist = max(0.0, self._leg_nm(wps[self.fpl.active - 1], act) - flown)
        else:
            dist = great_circle_nm(self._pos, act.pos)
        for k in range(self.fpl.active, i):
            dist += self._leg_nm(wps[k], wps[k + 1])
        return dist

    @staticmethod
    def _leg_nm(a: PlanWaypoint, b: PlanWaypoint) -> float:
        """Length of the leg a -> b: the arc for a DME arc, else the great circle."""
        if b.arc_centre is not None:
            return arc_length_nm(b.arc_centre, a.pos, b.pos, b.arc_turn)
        return great_circle_nm(a.pos, b.pos)

    def vnav_set(self, target_ident: str, target_alt_ft: float,
                 vs_fpm: float = _VNAV_DEFAULT_VS_FPM) -> bool:
        """Program + arm a VNAV profile directly (the page does the same
        thing one field at a time). False (no-op) if the fix isn't in the
        active flight plan."""
        ident = target_ident.strip().upper()
        if self.fpl.index_of(ident) < 0:
            return False
        vs = _clampf(vs_fpm, _VNAV_MIN_VS_FPM, _VNAV_MAX_VS_FPM)
        self.vnav = VnavProfile(ident, max(0.0, target_alt_ft), vs, armed=True)
        return True

    def vnav_status(self, alt_ft: float | None = None, gs_kt: float | None = None) -> VnavStatus:
        prof = self.vnav
        base = VnavStatus(target_ident=prof.target_ident, target_alt_ft=prof.target_alt_ft,
                           vs_fpm=prof.vs_fpm)
        if not prof.armed or not prof.target_ident:
            return base
        i = self.fpl.index_of(prof.target_ident)
        dist = self._distance_to_index(i) if i >= 0 else None
        if dist is None:
            return base
        base = replace(base, distance_to_target_nm=dist)
        # Pilot's Guide: VNAV needs > 35 kt groundspeed - converting a ft/min
        # profile into a ground-track altitude profile is undefined below
        # that (same reason the real unit requires it).
        if gs_kt is None or gs_kt <= _VNAV_MIN_GS_KT or alt_ft is None or prof.vs_fpm == 0:
            return base
        ft_per_nm = prof.vs_fpm * 60.0 / gs_kt        # signed: - = descending, + = climbing
        required_alt = prof.target_alt_ft - ft_per_nm * dist
        to_lose = alt_ft - prof.target_alt_ft
        tod_nm = max(0.0, to_lose / -ft_per_nm) if ft_per_nm else None
        to_tod = dist - tod_nm if tod_nm is not None else None
        dev = alt_ft - required_alt
        time_min = dist / gs_kt * 60.0
        # VSR (Vertical Speed Required): the live rate needed RIGHT NOW to
        # reach target_alt_ft at the target, at the current groundspeed -
        # independent of the pilot's chosen vs_fpm profile, same as the real
        # unit's VSR readout (it's a "how am I doing" gauge, not an echo).
        req_vs = -to_lose / time_min if time_min > 0 else None
        time_to_tod = max(0.0, to_tod) / gs_kt * 60.0 if to_tod is not None else None
        return VnavStatus(
            valid=True, target_ident=prof.target_ident, target_alt_ft=prof.target_alt_ft,
            vs_fpm=prof.vs_fpm, distance_to_target_nm=dist, required_alt_ft=required_alt,
            tod_distance_nm=tod_nm, distance_to_tod_nm=to_tod, deviation_ft=dev,
            alert=to_tod is not None and abs(to_tod) <= 1.0,
            required_vs_fpm=req_vs, time_to_tod_min=time_to_tod,
        )

    def nearest_for_page(self, page: str) -> list:
        """The nearest-N entries a NRST page shows (closest first)."""
        if self._pos is None:
            return []
        n = self.variant.nearest_max
        if page == "Nearest APT":
            near = self.db.nearest_airports(self._pos, 60 if n <= 9 else 150, max_nm=200.0)
            return [a for a in near if public_use(a)][:n]
        if page == "Nearest VOR":
            return list(self.db.nearest_navaids(self._pos, n, max_nm=200.0, ndb=False))
        if page == "Nearest NDB":
            return list(self.db.nearest_navaids(self._pos, n, max_nm=200.0, vhf=False))
        if page == "Nearest INT":
            return list(self.db.nearest_waypoints(self._pos, n, max_nm=100.0))
        if page == "Nearest User":
            return self.nearest_user(self._pos, n)
        if page == "Nearest ARTCC":
            return list(self.db.nearest_centers(self._pos, 5, max_nm=200.0))
        if page == "Nearest FSS":
            return list(self.db.nearest_fss(self._pos, 5, max_nm=200.0))
        if page == "Nearest Airspace":
            return list(self.db.nearest_airspaces(self._pos, 4, max_nm=100.0))
        return []

    # -- frequency auto-tuning (Pilot's Guide sec.1 "Auto-Tuning", p.23-25; sec.7 p.116-118) --
    def _tune(self, fr: FreqEntry) -> None:
        """ENT on a highlighted frequency: it goes to the STANDBY field of the COM or VLOC window (the pilot then
        presses the flip-flop key) - main.py applies the request to the radio stack."""
        self.tune_requests.append((fr.radio, fr.mhz, fr.label))

    def pop_tune_requests(self) -> list[tuple[str, float, str]]:
        out, self.tune_requests = self.tune_requests, []
        return out

    def facility_frequencies(self, facility) -> list[FreqEntry]:
        """The tunable frequency list for one Nearest ARTCC / FSS row."""
        if hasattr(facility, "artcc"):                             # CenterSite
            return [FreqEntry(f"{facility.ident[:8]} {band}", mhz, "COM") for mhz, band in facility.freqs]
        return [FreqEntry(facility.ident[:10], mhz, "COM") for mhz in facility.freqs]   # Fss

    def airspace_controlling(self, aw) -> tuple[str, tuple[float, ...]] | None:
        """(facility name, frequencies) controlling ``aw`` - F64. ``None`` if not cached (no `--kinds
        airspace`/`nasr` data, or this particular airspace's controller isn't in the FAA data)."""
        return self.db.controlling_agency(aw)

    def airspace_freq_entry(self, aw, index: int) -> FreqEntry | None:
        """The Airspace Information Page's Frequency Page (p.123): the controlling agency's frequency at
        ``index``, or ``None`` if there's no controlling-agency data at all for this airspace."""
        agency = self.airspace_controlling(aw)
        if agency is None:
            return None
        name, freqs = agency
        if not 0 <= index < len(freqs):
            return None
        return FreqEntry(name[:10], freqs[index], "COM")

    def _airspace_info_event(self, pressed: tuple, outer: int) -> None:
        """The Airspace Information Page (p.122) and, nested inside it, the Frequency Page (p.123). Large knob
        scrolls; on the info page, ENT opens "View Frequencies?" or (on "Done?") closes back to the Nearest
        Airspace Page; on the frequency page, ENT tunes the highlighted frequency or (on its own "Done?") backs
        out to the info page. CLR is the guide's stated alternative to "Done?"+ENT at either level."""
        info = self._airspace_info
        if info.freqs_open:
            agency = self.airspace_controlling(info.airspace)
            n_freqs = len(agency[1]) if agency else 0
            if outer:
                info.freq_sel = max(0, min(n_freqs, info.freq_sel + outer))   # n_freqs itself = "Done?"
            for btn in pressed:
                if btn == "ENT":
                    if info.freq_sel < n_freqs:
                        fr = self.airspace_freq_entry(info.airspace, info.freq_sel)
                        if fr is not None:
                            self._tune(fr)
                    else:
                        info.freqs_open = False
                        info.freq_sel = 0
                elif btn == "CLR":
                    info.freqs_open = False
                    info.freq_sel = 0
            return
        if outer:
            info.sel = max(0, min(1, info.sel + outer))     # 0 = "View Frequencies?", 1 = "Done?"
        for btn in pressed:
            if btn == "ENT":
                if info.sel == 0:
                    info.freqs_open = True
                    info.freq_sel = 0
                else:
                    self._airspace_info = None
            elif btn == "CLR":
                self._airspace_info = None

    def _review_airspace(self, airspace) -> None:
        """Open the Airspace Information Page from the map."""
        if airspace is not None:
            self._airspace_info = AirspaceInfo(airspace=airspace)

    def _open_wpt_page(self, page: str, entry) -> None:
        """ENT on a highlighted Nearest identifier "display[s] the Airport Location Page" / the waypoint's database
        page (p.117); CLR returns to the Nearest page ("Done?" ENT or CLR)."""
        target = {"Nearest APT": "Airport", "Nearest VOR": "VOR", "Nearest NDB": "NDB", "Nearest INT": "Intersection",
                  "Nearest User": "User Waypoint"}[page]
        if target == "User Waypoint":
            self.user_select(entry.ident)
        self._wpt_return = (self.cursor.group, self.cursor.page)
        self.wpt_entry = DirectToEntry.seeded(entry.ident)
        self.cursor.go_to("WPT", target)
        self.wpt_field = self.wpt_sel = self.nrst_col = 0

    def best_approach(self, ident: str) -> str:
        cache = self.__dict__.setdefault("_best_appr", {})
        if ident not in cache:
            cache[ident] = best_approach(self.db, ident)
        return cache[ident]

    def nearest_frequency(self, page: str, entry) -> FreqEntry | None:
        """The frequency a Nearest-page row offers: an airport's tower / CTAF, a VOR's frequency."""
        if page == "Nearest APT":
            return airport_com_freq(entry)
        if page == "Nearest VOR" and getattr(entry, "freq_mhz", None):
            return FreqEntry("VOR", entry.freq_mhz, "VLOC")
        return None

    def wpt_frequencies(self, page: str) -> list[FreqEntry]:
        """The tunable rows on a WPT page: the Airport Frequency list, or the VOR page's one frequency field."""
        ent = self.lookup(self.wpt_entry.ident(), page) if page in ("Airport Freq", "VOR") else None
        if ent is None:
            return []
        if page == "Airport Freq":
            return airport_frequencies(self.db, ent)
        return [FreqEntry("VOR", ent.freq_mhz, "VLOC")] if getattr(ent, "freq_mhz", None) else []

    def wpt_runways(self) -> list:
        """The Airport Runway page's runway ends for the looked-up airport, by designation."""
        apt = self.lookup(self.wpt_entry.ident(), "Airport Runway")
        return [r for _, r in sorted(apt.runways.items())] if apt is not None else []

    def navcom_airports(self) -> list[str]:
        """The NAV/COM page's airports: departure, en route and arrival along the flight plan (p.24)."""
        return self.wx_station_idents(max_n=9)

    def navcom_airport(self):
        idents = self.navcom_airports()
        return self.db.airport(idents[self.navcom_apt % len(idents)]) if idents else None

    def navcom_role(self) -> str:
        idents = self.navcom_airports()
        if not idents:
            return ""
        i = self.navcom_apt % len(idents)
        return "Departure" if i == 0 and len(idents) > 1 else ("Arrival" if i == len(idents) - 1 else "Enroute")

    def navcom_frequencies(self) -> list[FreqEntry]:
        apt = self.navcom_airport()
        return airport_frequencies(self.db, apt) if apt is not None else []

    def wx_station_idents(self, *, max_n: int = 6) -> list[str]:
        """Airport idents the Weather page shows: every airport in the active
        flight plan (departure, enroute stops, destination), route order,
        deduplicated - falling back to the nearest airport if no plan is
        loaded. Capped at ``max_n`` so a long plan doesn't run off the page."""
        idents: list[str] = []
        for wp in self.fpl.waypoints:
            ident = wp.ident.upper()
            if ident in idents:
                continue
            if self.db.airport(ident) is not None:
                idents.append(ident)
        if not idents and self._pos is not None:
            near = self.db.nearest_airports(self._pos, 1, max_nm=200.0)
            if near:
                idents.append(near[0].ident)
        return idents[:max_n]

    def _begin_direct_to(self) -> None:
        """Open the Select Direct-To Waypoint page. The GNS pre-fills the active
        TO waypoint (or the current Direct-To target); the knobs then edit the
        identifier and ENT resolves + activates it."""
        seed = ""
        leg_row = None
        row = self._fpl_cursor_row()
        if row is not None:
            # Flight Plan page, cursor on a waypoint: DCT acts on THAT waypoint
            # (Pilot's Guide sec.3 p.47 "highlight the desired waypoint, then press
            # direct-to"); a second DCT press activates its leg (sec.4 p.60).
            seed = self.fpl.waypoints[row].ident
            leg_row = row if row >= 1 else None
        elif self._nearest_row() is not None:
            # a NRST list row highlighted: "press the direct-to key ... ENT to accept the selected waypoint's
            # identifier and ENT a second time to begin navigating" (p.115)
            seed = self._nearest_row().ident
        elif self._shown_wpt() is not None:
            seed = self._shown_wpt().ident
        elif self.dto is not None:
            seed = self.dto.target.ident
        elif (self.fpl.has_active_leg and not self.suspended
              and self.fpl.to_wp is not None):
            seed = self.fpl.to_wp.ident
        self._dto_dialog = DirectToEntry.seeded(seed)
        self._dto_dialog.leg_row = leg_row

    def _shown_wpt(self):
        """The waypoint of a WPT page that is up: "from any page displaying a single airport, navaid or user waypoint"
        the Direct-to key offers that one (sec. 4.4)."""
        page = self.cursor.page_name
        if page == "User Waypoint":
            return self.user_wpts.get(self.user_page["name"])
        return self.lookup(self.wpt_entry.ident(), page) if page in _WPT_PAGES else None

    def _nearest_row(self):
        page = self.cursor.page_name
        # Direct-To only ever targets a fix (p.115: airport, VOR, NDB, intersection or user waypoint) - not an
        # ARTCC/FSS ground station or an airspace, which aren't waypoints.
        if not (self.cursor.cursor_on and page in _NRST_OPENABLE):
            return None
        hits = self.nearest_for_page(page)
        return hits[self.nrst_sel] if 0 <= self.nrst_sel < len(hits) else None

    def _fpl_cursor_row(self) -> int | None:
        """Index of the flight-plan waypoint under the Flight Plan page's cursor
        (None when that page/cursor isn't up, the cursor is in an entry field, or
        it sits on the blank end-of-plan row)."""
        ed = self._fpl_edit
        if (ed is None or not self.cursor.cursor_on or ed.get("buf") is not None
                or self.cursor.page_name != "Flight Plan"):
            return None
        row = ed.get("row", -1)
        return row if 0 <= row < len(self.fpl.waypoints) else None

    def _apply_remove_confirm(self) -> None:
        """"Yes?"+ENT on the REMOVE WAYPOINT / Remove Approach / Remove
        Arrival / Remove Departure confirmation window."""
        rc = self._remove_confirm
        self._remove_confirm = None
        if rc is None:
            return
        if rc["kind"] == "plan":
            self._delete_plan()
        elif rc["kind"] == "stored":
            self.catalog_delete(rc["row"])
        elif rc["kind"] == "catalog":
            self.fpl_catalog = [None] * len(self.fpl_catalog)
        elif rc["kind"] == "stored_wp":
            if self.stored is not None:
                self.stored_remove(rc["row"])
        elif rc["kind"] in ("checklist", "checklists"):
            self._check_delete(rc["row"])
        elif rc["kind"] == "user":
            self.user_delete(rc["row"])
        elif rc["kind"] == "user_rename":
            self.user_rename(rc["row"], rc["new"])
        elif rc["kind"] == "user_all":
            for ident in [i for i in self.user_wpts if not self.user_active(i)]:
                self.user_delete(ident)
        elif rc["kind"] == "waypoint":
            row = rc["row"]
            if 0 <= row < len(self.fpl.waypoints):
                wp = self.fpl.waypoints[row]
                if wp.proc_kind:
                    # highlighting any leg of a loaded procedure and pressing
                    # CLR removes the whole procedure, same as its title
                    # (Pilot's Guide sec.4 p.59) - not just that one leg.
                    self.remove_procedure(wp.proc_kind)
                else:
                    self.fpl.delete(row)
            ed = self._fpl_edit
            if ed is not None:
                ed["row"] = max(0, min(row, len(self.fpl.waypoints)))
        else:
            self.remove_procedure(rc["kind"])

    def _activate_leg(self, row: int) -> None:
        """Activate Leg? confirmed: navigate the flight-plan leg ending at ``row``
        (previous waypoint -> row), skipping whatever came before it. Unlike a
        Direct-To the course is the plan's own leg, not present position -> fix."""
        if not (1 <= row < len(self.fpl.waypoints)):
            return
        self.dto = None
        self.suspended = False
        self._susp_at = None
        self._hold_state = None
        self.fpl.activate_leg(row)

    def _confirm(self) -> None:
        """ENT on the Select Direct-To Waypoint page. Per the Pilot's Guide
        sec.4.1 this is always two presses - the first confirms the entered
        identifier and highlights "Activate?", the second actually activates
        - with no shortcut even when re-centring on the already-active
        waypoint ("press the Direct-to Key, followed by the ENT Key twice")."""
        dlg = self._dto_dialog
        if dlg is None:
            return
        ident = dlg.ident()
        if not ident:
            return                                     # empty buffer: keep editing
        if not dlg.confirming:
            if dlg.target is None and self.lookup(ident) is None:
                self.messages.append(f"NO WAYPOINT: {ident}")
                return
            dlg.confirming = True                       # -> "Activate?" highlighted
            return
        if self.direct_to(dlg.target or ident):
            if dlg.course is not None:                  # flown on the course the pilot dialed (sec. 4.1)
                self.dto = replace(self.dto, course=dlg.course,
                                   origin=direct_origin(self.dto.target.pos, self._pos, dlg.course))
            self._dto_dialog = None
        else:
            self.messages.append(f"NO WAYPOINT: {ident}")
            dlg.confirming = False                      # back to the identifier field

    def lookup(self, ident: str, page: str | None = None):
        """Resolve an identifier against the nav database near present
        position (for the Direct-To page's live preview, or a WPT sub-page's
        own category - e.g. the VOR page must only ever resolve a VHF
        navaid, not an airport or intersection that happens to share the
        identifier). Returns the entry or None."""
        if not ident or not ident.strip():
            return None
        return self._resolve(ident, self._pos, kind=_WPT_PAGE_KIND.get(page))

    def _cancel(self) -> None:
        if self._dto_dialog is not None and self._dto_dialog.confirming:
            self._dto_dialog.confirming = False    # back out of "Activate?" to editing
        elif self._dto_dialog is not None:
            self._dto_dialog = None
        # Note: a bare CLR press does NOT cancel an active Direct-To (no
        # dialog open) - the Pilot's Guide's only documented way to do that
        # is DCT > MENU > "Cancel Direct-To NAV?" > ENT (sec.3 p.47-48),
        # handled by `_guide_menu_apply`. An earlier CLR shortcut here (F14)
        # was a keyboard-convenience approximation, not the real unit's
        # behavior - dropped (F73).
        elif self.cursor.cursor_on:
            self.cursor.toggle_cursor()
        else:                                   # nothing to cancel -> Default NAV
            self.cursor.go_to_default_nav()

    # -- PROC key: approach / arrival / departure selection --------
    def _proc_target_airport(self) -> str:
        """Which airport the PROC menu works on: the plan's destination airport
        (last fix, or any airport fix in the plan), then the airport of a
        procedure already loaded, then the nearest airport to present position."""
        wps = self.fpl.waypoints

        def _is_apt(w) -> bool:
            return w.kind == "apt" or self.db.airport(w.ident) is not None

        if wps and _is_apt(wps[-1]):
            return wps[-1].ident
        if self._proc_airport and self.db.procs(self._proc_airport):
            return self._proc_airport
        for w in wps:
            if _is_apt(w):
                return w.ident
        if self._pos is not None:
            near = self.db.nearest_airports(self._pos, 1, max_nm=200.0)
            if near:
                return near[0].ident
        return ""

    def begin_proc_select(self) -> bool:
        """Open the PROC selector for the destination airport. Returns False
        (and posts a message) when there is nothing to select."""
        apt = self._proc_target_airport()
        if not apt:
            self.messages.append("NO DESTINATION FOR PROC")
            return False
        # the page always lists the same five (Figure 6-1); what is not available is greyed out
        menu = [_PROC_ACT_VTF, _PROC_ACT_APPR, _PROC_APPROACH, _PROC_ARRIVAL, _PROC_DEPARTURE]
        grey = {i for i, k in ((2, "approach"), (3, "star"), (4, "sid"))
                if not self.db.procs(self._proc_airport_for(k), k)}
        grey |= set() if self._approach_active else {0, 1}
        sel = 1 if self._approach_active else next((i for i in range(5) if i not in grey), 2)
        self._proc_dialog = ProcSelect(airport=apt, step="MENU", options=menu, sel=sel, disabled=frozenset(grey))
        return True

    def _proc_event(self, pressed, outer: int, inner: int) -> None:
        dlg = self._proc_dialog
        if dlg is None:
            return
        for btn in pressed:
            if btn == "ENT":
                self._proc_advance()
                if self._proc_dialog is None:
                    return
            elif btn in ("CLR", "DCT", "MNU"):
                self._proc_back()
                if self._proc_dialog is None:
                    return
        if self._proc_dialog is not None:
            self._proc_dialog.move((outer or 0) + (inner or 0))

    def _proc_back(self) -> None:
        dlg = self._proc_dialog
        if dlg is None or dlg.step == "MENU":
            self._proc_dialog = None
            return
        if dlg.step == "CAUTION":
            self._proc_begin_loadact()
        elif dlg.step == "LOADACT":
            if dlg.has_trans_step:
                dlg.step = "TRANS"
                proc = self.db.procedure(dlg.airport, dlg.proc_ident)
                names = list(proc.transition_names()) if proc is not None else []
                if dlg.kind == "approach":
                    names = [_PROC_VECTORS, *names]
                dlg.options = names
                dlg.sel = 0
            else:                                   # TRANS itself was skipped
                dlg.step = "PROC"
                dlg.options = sorted(p.ident for p in self.db.procs(dlg.airport, dlg.kind))
                dlg.sel = 0
                dlg.proc_ident = ""
        elif dlg.step == "TRANS":
            dlg.step = "PROC"
            dlg.options = sorted(p.ident for p in self.db.procs(dlg.airport, dlg.kind))
            dlg.sel = 0
            dlg.proc_ident = ""
        else:                                       # PROC -> MENU
            self.begin_proc_select()

    def _proc_advance(self) -> None:
        dlg = self._proc_dialog
        if dlg is None or not dlg.current or dlg.sel in dlg.disabled:
            return
        if dlg.step == "MENU":
            choice = dlg.current
            if choice in _PROC_MENU_KIND:
                self._proc_choose_kind(_PROC_MENU_KIND[choice])
            elif choice in (_PROC_ACT_APPR, _PROC_ACT_VTF):
                vtf = choice == _PROC_ACT_VTF
                self._proc_dialog = None
                if self._approach_being_flown():
                    # "If you reactivate the approach currently being flown
                    # using the PROC key, prior to reaching the MAP a Restart
                    # Approach confirmation window appears." (p.62)
                    self._restart_confirm = {"vtf": vtf}
                else:
                    self._activate_approach(vtf=vtf)
            return
        if dlg.step == "PROC":
            dlg.proc_ident = dlg.current
            proc = self.db.procedure(dlg.airport, dlg.proc_ident)
            names = list(proc.transition_names()) if proc is not None else []
            if dlg.kind == "approach":
                # VECTORS = load the final segment only (radar vectors to it)
                names = [_PROC_VECTORS, *names]
            if not names:                           # nothing to choose -> Load?/Activate?
                dlg.transition = None
                dlg.has_trans_step = False
                self._proc_begin_loadact()
                return
            dlg.step = "TRANS"
            dlg.has_trans_step = True
            dlg.options = names
            dlg.sel = 0
            return
        if dlg.step == "TRANS":
            # VECTORS is not a real transition key, so Procedure.assemble()
            # falls through to the common segment alone.
            dlg.transition = dlg.current
            self._proc_begin_loadact()
            return
        # step == "LOADACT" - Pilot's Guide p.61 step 5: "Load?" (add to the
        # flight plan without activating) or, approaches only, "Activate?"
        # (add it AND immediately fly it - the same as loading, then an
        # Activate Approach/Vectors-to-Final from the PROC menu, in one step).
        if dlg.step == "CAUTION":
            if dlg.current == "Yes?":
                self._proc_load(dlg.transition, activate=dlg.activate)
            else:
                self._proc_begin_loadact()
            return
        if dlg.kind == "approach" and dlg.proc_ident[:1] in _APPROACH_ILS_FAMILY:
            # "a reminder window appears indicating that GPS guidance on such approaches is strictly for
            # monitoring only" (GNS 430 Pilot's Guide sec. 5.2)
            dlg.step, dlg.activate = "CAUTION", dlg.current == "Activate?"
            dlg.options, dlg.sel = ["Yes?", "No?"], 0
            return
        if dlg.current == "Activate?":
            self._proc_load(dlg.transition, activate=True)
        else:
            self._proc_load(dlg.transition, activate=False)

    def _proc_begin_loadact(self) -> None:
        """Enter the final PROC-wizard step: Pilot's Guide p.61 step 5,
        "Rotate the large right knob to highlight 'Load?' or 'Activate?'
        (approaches only) and press ENT." SIDs/STARs only ever get "Load?"
        here - they're activated later the same way any other flight-plan
        leg is, not through this step (p.62: "To later activate a departure
        or arrival, follow the steps on page 60")."""
        dlg = self._proc_dialog
        if dlg is None:
            return
        dlg.step = "LOADACT"
        dlg.options = ["Load?", "Activate?"] if dlg.kind == "approach" else ["Load?"]
        dlg.sel = 0                                 # "Load?" is the default highlight

    def _proc_load(self, transition: str | None, *, activate: bool = False) -> None:
        dlg = self._proc_dialog
        if dlg is None:
            return
        n = self.load_procedure(dlg.airport, dlg.proc_ident, transition, append=True)
        kind, proc_ident = dlg.kind, dlg.proc_ident
        self._proc_dialog = None
        if not n:
            self.messages.append(f"PROC LOAD FAILED: {proc_ident}")
            return
        tag = f" {transition}" if transition else ""
        if activate:
            # p.62's "Activate Approach?" (or, when the loaded transition was
            # VECTORS and so has no IAF, this naturally reduces to "Activate
            # Vectors-to-Final?" instead - `_activate_approach` already picks
            # whichever fix is actually present, and posts its own message).
            self._activate_approach(vtf=False)
        else:
            self.messages.append(f"{kind.upper()} LOADED: {proc_ident}{tag}")
            self.cursor.go_to_flight_plan()

    def _approach_being_flown(self) -> bool:
        """The loaded approach is the one currently providing navigation
        guidance, and the MAP hasn't been passed yet - "the approach
        currently being flown ... prior to reaching the MAP" (p.62). If the
        MAP has already been passed, PROC > Activate proceeds without a
        restart confirmation (it "proceeds to the transition waypoint")."""
        if not self._approach_active or not self.fpl.has_active_leg:
            return False
        wps = self.fpl.waypoints
        iaf = next((i for i, w in enumerate(wps) if w.is_iaf), None)
        map_i = next((i for i, w in enumerate(wps) if w.is_map), None)
        if iaf is None:
            return False
        active = self._active_index()
        if map_i is not None and active > map_i:
            return False
        return active >= iaf

    def _activate_approach(self, *, vtf: bool) -> None:
        """PROC > Activate Approach / Vectors-To-Final: drop SUSP and steer
        direct from present position to the first approach fix (the FAF for
        VTF, else the first IAF).

        This is a Direct-To, not an "Activate Leg?" - Pilot's Guide sec.6
        p.6-2: "Once an approach is selected, it may be activated for
        navigation from the Procedures Page. Activating the approach
        overrides the 'enroute' portion of the active flight plan,
        proceeding directly to the 'approach' portion (for a full approach,
        directly to the initial approach fix)." Unlike the plan's own
        "Activate Leg?" (sec.5 p.5-10/5-15, which flies the leg's course
        from whatever fix precedes the highlighted one - a deliberate
        point-to-point join, F46/F66), an approach is normally activated
        well after the aircraft has left its enroute course (typically
        after being vectored off it), so joining the leg from a now-stale
        prior fix would send the aircraft to intercept a course it isn't
        anywhere near. Reported directly from playtesting: the trainer
        joined the leg (prior fix -> IAF) instead of steering direct to the
        IAF, which is wrong once the aircraft has diverged from that leg
        (e.g. after vectors) - matches the guide's own contrast between the
        two features and the previous fpl.activate_leg() call here, which
        was actually the Activate-Leg mechanism, not Activate Approach.
        `direct_to` already resumes normal flight-plan sequencing once the
        IAF/FAF is reached (its own docstring), so the rest of the approach
        flies exactly as before."""
        wps = self.fpl.waypoints
        faf = next((i for i, w in enumerate(wps) if w.is_faf), None)
        iaf = next((i for i, w in enumerate(wps) if w.is_iaf), None)
        target = faf if (vtf and faf is not None) else (iaf if iaf is not None else faf)
        if target is None or target < 1:
            self.messages.append("NO APPROACH LOADED")
            return
        self.suspended = False
        self._susp_at = None
        self._hold_state = None
        if target == faf and (vtf or iaf is None):
            self._vectors_to_final(target)
        else:
            self.direct_to(wps[target])
        self.messages.append(
            "VECTORS-TO-FINAL" if vtf else f"APPROACH ACTIVE: {wps[target].ident}")

    def _vectors_to_final(self, faf: int) -> None:
        """Guidance along the final approach course, extended back from the FAF: "with 'vectors to final' selected, the
        CDI needle remains off center until the aircraft is established on the final approach course" (sec. 6.5)."""
        wps = self.fpl.waypoints
        fix, pos = wps[faf].pos, self._pos or wps[faf].pos
        course = self.final_course(faf)
        back = destination(fix, reciprocal(course), max(5.0, great_circle_nm(pos, fix)))
        self.direct_to(wps[faf], from_pos=back, vtf=True)
        if self.variant.waas and along_track_nm(back, fix, pos) > great_circle_nm(back, fix):
            # "If Vectors-to-Final is activated while on the FROM side of the FAF, automatic waypoint sequencing is
            # suspended" and resumes on the TO side, within full-scale deflection (500W guide p. 118)
            self._vtf_wait = self.suspended = True

    def final_course(self, faf: int) -> float:
        """The true final approach course at the FAF, ``faf`` in the flight plan."""
        wps = self.fpl.waypoints
        fix, pos = wps[faf].pos, self._pos or wps[faf].pos
        after = next((w.pos for w in wps[faf + 1:] if great_circle_nm(fix, w.pos) > 0.1), None)
        course = initial_bearing(fix, after) if after is not None else initial_bearing(pos, fix)
        before = wps[faf - 1]
        if before.proc_kind == "approach" and not before.is_iaf and wps[faf].arc_centre is None \
                and great_circle_nm(before.pos, fix) > 0.5:
            inbound = initial_bearing(before.pos, fix)     # the last leg before the FAF may be a few degrees off the final one
            if abs(angle_diff(inbound, course)) <= 30.0:
                course = inbound
        return course

    def restart_approach(self, index: int, pos: Point, *, vtf: bool) -> None:
        """The airplane was put at ``pos`` to fly the loaded approach again (F153): as after PROC's Activate, with what
        the last attempt left behind cleared. ``index`` is the waypoint to go to."""
        self._pos = pos
        self.fpl.active = max(1, index)
        self._susp_at = self._steep_key = self._restart_confirm = None
        self.cdi_source, self._auto_vloc_done = "GPS", False
        self._downgraded = self._aborted = False
        self._cdi_scale_init = False                  # the scale for here at once, not ramped from there
        if vtf:
            self._vectors_to_final(index)
        else:
            self.direct_to(self.fpl.waypoints[index])

    # -- the per-loop update ----------------------------------------
    def set_no_fix(self, lost: bool, powered: bool = True, message: str = "Poor GPS coverage") -> None:
        """The satellite signals are lost. Nothing is said while it has no position yet anyway."""
        if lost and powered and not self.no_fix:
            self.messages.append(message)
        self._lost = lost

    def update(self, pos: Point, track_deg: float, gs_kt: float,
               dt: float | None = None) -> NavState:
        self._step_startup(dt)
        if not self.awake:
            self._nav = self._test_signals() if self.start_page == "selftest" else NavState(cdi_source=self.cdi_source)
            return self._nav
        self._xfill_auto_send()
        self.update_scheduler(dt)
        self.burn_fuel(dt)
        if self.no_fix:                             # the last position stays; nothing is computed from it
            self._nav = NavState(cdi_source=self.cdi_source, annunciators=("INTEG", *self._annunciators(False)))
            if self.terrain is not None:
                self.terrain.lose_position()
            return self._nav
        nav = self._update_core(pos, track_deg, gs_kt, dt)
        self._check_airspace_alerts(pos, track_deg, gs_kt)
        if self.variant.waas:
            self._check_sbas_integrity(pos, gs_kt)
            nav = self._nav = replace(nav, service=self.level_of_service())   # LPV / LNAV / MAPR / ENR ...
        return nav

    def _test_signals(self) -> NavState:
        """What the instruments are sent during the self-test, to be compared with its page (sec. 1.3)."""
        var = self._magvar_at(self._pos)
        return NavState(valid=True, mode="TEST", dtk=norm360(TEST_DTK + var), brg=norm360(TEST_BRG + var), xtk_nm=_CDI_ENROUTE_NM / 2.0,
                        tke=0.0, dist_nm=TEST_DIS_NM, dtg_nm=TEST_DIS_NM, to_from="TO", cdi_scale_nm=_CDI_ENROUTE_NM,
                        annunciators=("OBS", "SUSP", "WPT", "MSG"))

    # -- Nearest Airspace alerts (all variants, not just WAAS - p.121-122) --
    def _check_airspace_alerts(self, pos: Point, track_deg: float, gs_kt: float) -> None:
        """"Once one of the described conditions exists, the message annunciator flashes" (p.122): posts one
        message on each *change* of condition (a new airspace, or an existing one's category getting worse or
        better) - not every tick, so the MSG queue isn't spammed while inside/near an area."""
        if not self.db.airspaces or self.alarms_quiet():
            return
        lookahead_nm = max(2.0, gs_kt / 60.0 * 10.0 + 5.0)   # bound the candidate search to the projection range
        best = None
        for aw in self.db.nearest_airspaces(pos, 6, max_nm=lookahead_nm, keep=self.alarms_enabled):
            cat = aw.alert_category(pos, track_deg, gs_kt)
            if cat is None:
                continue
            sev = _AIRSPACE_SEVERITY[cat]
            if best is None or sev > best[0]:
                best = (sev, aw.ident, cat)
        key = (best[1], best[2]) if best is not None else None
        if key != self._airspace_alert_key:
            self._airspace_alert_key = key
            if key is not None:
                self.messages.append(_AIRSPACE_ALERT_MSG[key[1]])

    def _update_core(self, pos: Point, track_deg: float, gs_kt: float,
                     dt: float | None = None) -> NavState:
        self._pos, self._track, self._gs = pos, norm360(track_deg), max(0.0, gs_kt)
        self._check_expiry()

        if self._hold_state is not None:
            return self._step_hold(pos, dt)

        leg = self._active_leg()          # (from_pt, to_pt, from_id, to_id, is_dto) or None
        if leg is None:
            scale = self._step_cdi_scale(
                self._target_cdi_scale(self._dist_to_destination(pos),
                                        self._dist_to_faf(pos),
                                        self._dist_to_departure(pos)), dt)
            self._nav = NavState(cdi_source=self.cdi_source,
                                 cdi_scale_nm=scale,
                                 annunciators=self._annunciators(False))
            return self._nav

        a, b, from_id, to_id, is_dto = leg

        dist = great_circle_nm(pos, b)
        scale = self._step_cdi_scale(
            self._target_cdi_scale(self._dist_to_destination(pos),
                                    self._dist_to_faf(pos) if self._approach_active else dist,
                                    self._dist_to_departure(pos)), dt)

        if self.obs_active:
            self._nav = self._obs_state(b, from_id, to_id, scale)
            return self._nav

        arc = None if is_dto else self._active_arc()     # (centre, turn) | None
        brg = initial_bearing(pos, b)
        if arc is not None:
            # DME arc (AF/RF): the path is the circle about the navaid - DTK is its
            # tangent at ownship, XTK the distance off the circle, DTG the arc left.
            centre, aturn = arc
            radius = great_circle_nm(centre, b)
            dtk = arc_track(centre, aturn, pos)
            xtk = arc_xtk_nm(centre, aturn, radius, pos)
            leg_len = arc_length_nm(centre, a, b, aturn)
            along = math.radians(arc_progress_deg(centre, a, aturn, pos)) * radius
            dtg = max(0.0, leg_len - along)
            end_dtk = arc_track(centre, aturn, b)
        else:
            dtk = self.dto.course if is_dto else initial_bearing(a, b)
            xtk = cross_track_nm(a, b, pos)
            leg_len = great_circle_nm(a, b)
            along = along_track_nm(a, b, pos)
            dtg = max(0.0, leg_len - along)
            end_dtk = dtk
        tke = angle_diff(self._track, dtk)
        if self._vtf_wait and (not self.suspended or along <= leg_len and abs(xtk) <= scale):
            self._vtf_wait = self.suspended = False

        nxt = self._next_after_active(is_dto)
        nxt_course = self._course_out_of(b, is_dto)
        course_change = abs(angle_diff(nxt_course, end_dtk)) if nxt_course is not None else 0.0
        # turn_anticipation_nm blows up (tan) as course_change -> 180 deg (a near
        # reversal, e.g. into a hold): cap it at a sane lead distance rather than
        # cutting the corner tens of miles early. Also cap it to at most half the
        # CURRENT leg's own length - an unusually short leg (e.g. two waypoints
        # under a mile apart) must not anticipate a turn before ownship has had
        # any chance to actually get established on the leg in the first place.
        # The airplane turns at standard rate, wider than 25 deg of bank below about 170 kt.
        lead = max(turn_anticipation_nm(self._gs, course_change), standard_rate_lead_nm(self._gs, course_change))
        anticip = min(lead, 5.0, leg_len * 0.5) if nxt else 0.0
        alert_dist = anticip + self._gs / 3600.0 * _WPT_ALERT_SEC
        self._check_steep_turn(bool(nxt), course_change, anticip, dtg, arc is not None,
                               is_dto, to_id)

        # a MAP / hold / manual-termination fix: stop here (GNS 530 Pilot's Guide
        # sec.6.2 - 'SUSP' at the MAP / after a hold circuit) instead of running on.
        # A hold is actually flown (see _start_hold); MAP/manual legs just SUSP.
        # Uses the same (capped) anticip as _should_sequence below so this check
        # always wins the race and short-circuits it via self.suspended.
        # The (active, ident) latch means un-suspending doesn't immediately re-trip.
        # A Direct-To (or "Activate Approach?") to such a fix of the plan stops there too (F159), except Vectors-To-Final,
        # which is for going straight in.
        if is_dto:
            row = -1 if self.dto.vtf else self.dto.fpl_index
            to_wp = self.fpl.waypoints[row] if 0 <= row < len(self.fpl) else None
        else:
            row, to_wp = self.fpl.active, self.fpl.to_wp if self.fpl.has_active_leg else None
        if to_wp is not None and to_wp.stop_here:
            # a fly-TO fix by definition - no turn-anticipation corner cut (a
            # hold's "next leg" is a ~180 deg reversal that would otherwise cut
            # it many miles early). Overrun still sequences once un-suspended
            # (pilot commits to the miss) or after a hold's circuit completes.
            key = (row, to_wp.ident)
            # The missed approach point is reached when it is crossed: the decision is made there, and the course and
            # the distance must hold up to it. Other fixes count as reached a little early, as elsewhere.
            at_map = to_wp.is_map and not to_wp.hold
            if along >= leg_len if at_map else dtg <= _FIX_CAPTURE_NM:
                if not self.suspended and self._susp_at != key:
                    self._susp_at = key
                    if to_wp.hold:
                        # a Direct-To begun over the fix has no course to speak of: what counts is where the airplane is heading
                        arrival = self._track if is_dto and leg_len <= _FIX_CAPTURE_NM else dtk
                        self.fpl.active, self.dto = row, None       # the plan goes on from here after the hold
                        self._start_hold(to_wp, arrival, self._gs)
                        return self._update_core(pos, track_deg, gs_kt, dt)
                    else:
                        self.suspended = True
            seq_now = not self.suspended and (self._susp_at == key or not at_map) and \
                self._should_sequence(along, leg_len, dtg, 0.0, None)
        else:
            seq_now = not self.suspended and self._should_sequence(along, leg_len, dtg, anticip, nxt)
        if seq_now:
            self._sequence(is_dto)
            return self._update_core(pos, track_deg, gs_kt, dt)  # recompute on the new leg

        past_map = self.suspended and to_wp is not None and to_wp.is_map and along > leg_len
        ends = not nxt or (to_wp is not None and to_wp.stop_here and not to_wp.hold)
        turning = bool(nxt) and course_change > 5.0
        # "NEXT DTK ..." over the wide alert band; "TURN TO ..." once inside ~1.5x
        # the turn-anticipation distance, just before the leg sequences.
        turn_now = turning and anticip > 0.0 and dtg <= anticip * 1.5
        self._nav = NavState(
            valid=True,
            mode="DTO" if is_dto else ("SUSP" if self.suspended else "LEG"),
            cdi_source=self.cdi_source,
            from_ident=from_id,
            to_ident=to_id,
            dtk=dtk,
            brg=brg,
            xtk_nm=xtk,
            tke=tke,
            dist_nm=dist,
            dtg_nm=dtg,
            to_from="FROM" if self._vtf_wait or past_map else "TO",
            wpt_alert=bool(nxt) and dtg <= alert_dist,
            turn_anticipation=turning and dtg <= alert_dist,
            turn_now=turn_now,
            next_dtk=nxt_course,
            turn_deg=None if ends or nxt_course is None else angle_diff(nxt_course, end_dtk),
            turn_in_s=max(0.0, dtg - max(anticip, _FIX_CAPTURE_NM)) / self._gs * 3600.0 if self._gs >= 30.0 and not self.suspended else None,
            cdi_scale_nm=scale,
            annunciators=self._annunciators(True),
        )
        return self._nav

    # -- holding pattern: fly it, don't just sit there (GNS 530W behaviour) --
    def _start_hold(self, wp: PlanWaypoint, arrival_true: float, gs_kt: float) -> None:
        """Enter the hold at ``wp``: pick the AIM 5-3-9 entry (direct / teardrop /
        parallel) from the arrival course and fly it. A single-circuit
        hold-in-lieu-of-PT (ARINC ``HF``) auto-continues once re-established
        inbound; ``HM``/``HA`` keep circling until the pilot releases SUSP."""
        inbound = wp.hold_inbound_true if wp.hold_inbound_true is not None else arrival_true
        turn = (wp.hold_turn or "R").strip().upper() or "R"
        sign = 1.0 if turn != "L" else -1.0
        outbound = reciprocal(inbound)
        entry = hold_entry(inbound, arrival_true, turn)   # navmath: AIM 5-3-9 sectors
        if entry == "teardrop":
            leg_hdg = norm360(outbound - 30.0 * sign)      # offset inbound-ward
        else:                                              # direct / parallel entry
            leg_hdg = outbound
        if wp.hold_leg_nm:
            leg_nm = wp.hold_leg_nm
        else:
            leg_min = wp.hold_leg_min if wp.hold_leg_min is not None else 1.0
            leg_nm = max(0.5, (gs_kt if gs_kt > 20.0 else 90.0) / 60.0 * leg_min)
        self._hold_state = {
            "fix": wp.pos, "ident": wp.ident, "inbound": inbound, "outbound": outbound,
            "sign": sign, "leg_nm": leg_nm, "phase": "OUTBOUND", "leg_hdg": leg_hdg,
            "single_circuit": wp.hold_single_circuit, "lap": 1, "exit_requested": False,
            "min_dist_to_fix": None,   # closest approach seen this INBOUND leg - see _step_hold
            "entry": entry,
            "turn_dir": sign, "turn_done": True,   # set per lap when the INBOUND leg begins
        }
        self.suspended = True

    def _complete_hold_lap(self) -> None:
        """Recrossed the fix established inbound. A single-circuit hold (or a
        repeating one the pilot has asked to leave) resumes normal sequencing;
        otherwise fly one more standard circuit (outbound - turn - inbound)."""
        hs = self._hold_state
        if hs is None:
            return
        if hs["single_circuit"] or hs["exit_requested"]:
            self._hold_state = None
            self.suspended = False
            self._sequence(False)
        else:
            hs["phase"] = "OUTBOUND"
            hs["leg_hdg"] = hs["outbound"]       # subsequent laps fly the standard leg
            hs["lap"] += 1
            hs["min_dist_to_fix"] = None

    def _step_hold(self, pos: Point, dt: float | None) -> NavState:
        """NavState while actively flying a hold - a synthetic outbound or
        inbound leg, so `follow_leg` / a coupled autopilot fly it exactly like
        any other leg (dtk/xtk-driven), no special-casing needed downstream."""
        hs = self._hold_state
        fix = hs["fix"]
        if hs["phase"] == "OUTBOUND":
            a, b, dtk = fix, destination(fix, hs["leg_hdg"], hs["leg_nm"]), hs["leg_hdg"]
        else:                                       # INBOUND: intercept the course to the fix
            a, b, dtk = destination(fix, hs["outbound"], 60.0), fix, hs["inbound"]
        xtk = cross_track_nm(a, b, pos)
        leg_len = great_circle_nm(a, b)
        along = along_track_nm(a, b, pos)
        if hs["phase"] == "INBOUND" and not hs["turn_done"]:
            if abs(angle_diff(self._track, hs["inbound"])) > _HOLD_TURN_DONE_DEG:
                # still swinging round to the inbound course: steer a course
                # 80 deg ahead of the track IN the hold's turn direction, so
                # the (shortest-turn) follower keeps turning that way
                dtk = norm360(self._track + hs["turn_dir"] * 80.0)
                xtk = 0.0
            else:
                hs["turn_done"] = True
        tke = angle_diff(self._track, dtk)

        if hs["phase"] == "OUTBOUND":
            dtg = max(0.0, leg_len - along)
            if along >= leg_len - 0.05:
                hs["phase"] = "INBOUND"
                # The turn back onto the inbound course goes in the hold's
                # own direction (a teardrop's ~210 deg return turn, and every
                # racetrack lap) - except a parallel entry's first turn, which
                # AIM 5-3-8 flies the OPPOSITE way (toward the non-holding
                # side). The sim only ever takes the shortest turn, which is
                # the wrong way round for exactly these cases.
                hs["turn_dir"] = -hs["sign"] if (hs["entry"] == "parallel" and hs["lap"] == 1)                     else hs["sign"]
                hs["turn_done"] = False
        else:
            # Capture (and the DTG/DIS readout) on the INBOUND leg uses
            # straight-line distance to the fix itself, not along-track
            # progress on this 60 nm reference line: with a real cross-track
            # offset (e.g. still mid-turn out of the entry), along-track
            # alone reads near-zero while the aircraft is still miles off
            # the inbound centerline, so the hold "completed" and sequenced
            # onto the next leg - pointed straight at it, cutting a corner -
            # well before the aircraft ever got near the fix.
            #
            # A wide entry (a teardrop's ~210 deg return turn especially)
            # can leave the intercept still converging as the aircraft
            # passes abeam the fix, so an exact _FIX_CAPTURE_NM hit isn't
            # guaranteed - waiting for one can fly the aircraft past the fix
            # and away forever. Track the closest approach instead: capture
            # on a clean close pass (real hit), or once distance has opened
            # back up past that closest point by _HOLD_CPA_MARGIN_NM (the
            # aircraft is now moving away - this is as close as it's getting).
            #
            # Only while ESTABLISHED inbound (`turn_done`): mid-turn, straight-
            # line distance to the fix swings up and down non-monotonically as
            # the aircraft sweeps around the entry/return arc, well before it's
            # anywhere near actually tracking inbound - a dip-then-rebound
            # there used to read as "past the CPA" and complete the lap dozens
            # of degrees into the turn. That reset `phase` to OUTBOUND and
            # recursed into a brand new `_start_hold()`, which recomputes the
            # AIM 5-3-9 entry sector from whatever direction the aircraft
            # happened to be pointed mid-turn - landing on "parallel" flips
            # `turn_dir` to the OPPOSITE of the hold's own direction (the
            # legitimate AIM 5-3-8 exception, triggered illegitimately).
            # Playtest report: a left-turn teardrop hold turned left, then
            # flipped to right turns partway around the return turn.
            if hs["turn_done"]:
                dtg = great_circle_nm(pos, fix)
                if hs["min_dist_to_fix"] is None or dtg < hs["min_dist_to_fix"]:
                    hs["min_dist_to_fix"] = dtg
                past_cpa = dtg > hs["min_dist_to_fix"] + _HOLD_CPA_MARGIN_NM
                if dtg <= _FIX_CAPTURE_NM or past_cpa:
                    self._complete_hold_lap()
                    return self._update_core(pos, self._track, self._gs, dt)   # new lap, or resumed leg
            else:
                dtg = great_circle_nm(pos, fix)

        scale = self._step_cdi_scale(
            self._target_cdi_scale(self._dist_to_destination(pos),
                                    self._dist_to_faf(pos) if self._approach_active
                                    else great_circle_nm(pos, fix),
                                    self._dist_to_departure(pos)), dt)
        to_wp = self.fpl.to_wp
        self._nav = NavState(
            valid=True, mode="HOLD", cdi_source=self.cdi_source,
            from_ident="", to_ident=to_wp.ident if to_wp is not None else hs["ident"],
            dtk=dtk, brg=initial_bearing(pos, b), xtk_nm=xtk, tke=tke,
            dist_nm=great_circle_nm(pos, fix), dtg_nm=dtg, to_from="TO",
            cdi_scale_nm=scale, annunciators=self._annunciators(True),
        )
        return self._nav

    # -- CDI full-scale (phase of flight) -------------------------
    def _dist_to_destination(self, pos: Point) -> float | None:
        """Great-circle nm to the last plan waypoint (or an off-plan DTO fix)."""
        if self.dto is not None and self.dto.fpl_index < 0:
            return great_circle_nm(pos, self.dto.target.pos)
        if self.fpl.waypoints:
            return great_circle_nm(pos, self.fpl.waypoints[-1].pos)
        return None

    def landing_target(self) -> tuple[object, str]:
        """``(airport, runway ident)`` this flight is going to land at: an off-plan Direct-To airport, the loaded
        approach's, or the last one of the plan. ``(None, "")`` without one; no runway for a circling approach."""
        if self.dto is not None and self.dto.fpl_index < 0:
            return self.db.airport(self.dto.target.ident), ""
        wps = self.fpl.waypoints
        if self._approach_active:
            apt = self.db.airport(self._proc_airport)
            legs = [w for w in wps if w.proc_kind == "approach"]
            if apt is not None and legs:
                m = re.match(r"[A-Z](\d\d[LRC]?)", legs[0].proc_ident)
                name = f"RW{m[1]}" if m else ""
                return apt, name if name in apt.runways else ""
        return (self.db.airport(wps[-1].ident) if wps else None), ""

    def _dist_to_departure(self, pos: Point) -> float | None:
        """Great-circle nm to the first plan waypoint (the departure airport).

        A stand-alone Direct-To (no flight plan) has no departure point.
        """
        if self.dto is not None and self.dto.fpl_index < 0:
            return None
        if self.fpl.waypoints:
            return great_circle_nm(pos, self.fpl.waypoints[0].pos)
        return None

    @staticmethod
    def _advisory_angle(proc):
        """The published descent angle to the runway of an RNAV (GPS) approach - what a WAAS unit draws as
        the LNAV+V / LP+V advisory glidepath (500W Pilot's Guide p.117). ``(runway ident, degrees)``."""
        if getattr(proc, "route_type", "") != "R":
            return None
        for leg in proc.assemble(None):
            va = getattr(leg, "vertical_angle_deg", None)
            if leg.fix_ident.startswith("RW") and va is not None and va < 0.0:
                return leg.fix_ident, -va
        return None

    def _vertical_service(self):
        """``(label, geometry)`` for the loaded approach on a WAAS unit: geometry is ``(ltp, elev_ft, tch_ft,
        gpa_deg, course_true)`` for a service with vertical guidance, else ``None``. LPV / L/VNAV fly the SBAS
        path point; LNAV+V / LP+V fly the published descent angle to the threshold (advisory only)."""
        if not self.waas_on:
            return "LNAV", None                  # "will not be able to fly WAAS approaches" (500W guide p. 194)
        pp = self._path
        if pp is not None and ("LPV" in self._service or "LNAV/VNAV" in self._service):
            apt = self.db.airport(pp.airport)
            rwy = apt.runways.get(pp.runway) if apt is not None else None
            elev = float(rwy.elev_ft) if rwy is not None and rwy.elev_ft is not None else (
                float(apt.elev_ft or 0) if apt is not None else 0.0)
            label = "LPV" if "LPV" in self._service else "L/VNAV"
            return label, (pp.ltp, elev, pp.tch_ft, pp.gpa_deg, initial_bearing(pp.ltp, pp.fpap))
        lp = "LP" in self._service
        adv = self._advisory
        if adv is not None and self._approach_active:
            rwy_id, gpa = adv
            apt = self.db.airport(self._proc_airport)
            rwy = apt.runways.get(rwy_id) if apt is not None else None
            faf = next((w for w in self.fpl.waypoints if w.is_faf), None)
            if rwy is not None and faf is not None:
                elev = float(rwy.elev_ft) if rwy.elev_ft is not None else float(apt.elev_ft or 0)
                # the advisory path crosses the threshold at 50 ft (trainer's assumption: no TCH is published)
                return ("LP+V" if lp else "LNAV+V",
                        (rwy.threshold, elev, _ADVISORY_TCH_FT, gpa, initial_bearing(faf.pos, rwy.threshold)))
        return ("LP" if lp else "LNAV"), None

    def published_service(self, airport: str, ident: str) -> tuple[str, str]:
        """The Airport Approach Page of a WAAS unit (500W guide p. 129): the best service an RNAV approach gives, and its
        WAAS approach ID such as ``W31A``."""
        proc = self.db.procedure(airport, ident) if self.variant.waas and ident else None
        if proc is None or getattr(proc, "route_type", "") != "R":
            return "", ""
        published = getattr(self.db, "approach_service", {}).get((airport, ident), frozenset())
        pp = getattr(self.db, "path_points", {}).get((airport, ident))
        if not self.waas_on:
            return "LNAV", ""
        if pp is not None and published & {"LPV", "LNAV/VNAV"}:
            return "LPV" if "LPV" in published else "L/VNAV", pp.ref_path_id
        return ("LP" if "LP" in published else "LNAV") + ("+V" if self._advisory_angle(proc) else ""), pp.ref_path_id if pp else ""

    def _waas_final_scale(self, dist_to_faf: float) -> float:
        """CDI full-scale on a WAAS unit once inside 2 nm of the FAF (500W Pilot's Guide sec.5 and
        Appendix C): 0.3 nm, or the angular scale (an LP/LPV path point's course width, widening
        with distance from the FPAP like a localizer) if that is smaller, tightening toward
        350 ft at the MAP."""
        pos = self._pos
        pp = self._path if self.waas_on and ("LPV" in self._service or "LP" in self._service) else None
        if pp is not None and pos is not None:
            width_nm = pp.course_width_m / 1852.0
            origin_nm = max(great_circle_nm(pp.ltp, pp.fpap), 0.5)
            angular = width_nm * great_circle_nm(pos, pp.fpap) / origin_nm
            return max(_MAP_FULL_SCALE_NM, min(_CDI_APPROACH_NM, angular))
        map_i = next((i for i, w in enumerate(self.fpl.waypoints) if w.is_map), None)
        faf_i = next((i for i, w in enumerate(self.fpl.waypoints) if w.is_faf), None)
        if pos is None or map_i is None or faf_i is None or map_i <= faf_i:
            return _CDI_APPROACH_NM
        total = great_circle_nm(self.fpl.waypoints[faf_i].pos, self.fpl.waypoints[map_i].pos)
        left = great_circle_nm(pos, self.fpl.waypoints[map_i].pos)
        frac = 1.0 if total <= 0.0 else min(1.0, left / total)
        return _MAP_FULL_SCALE_NM + (_CDI_APPROACH_NM - _MAP_FULL_SCALE_NM) * frac

    # -- SBAS integrity / missed approach (GNS 530W) --------------------------
    def set_sbas(self, state: str) -> str:
        """Set the (simulated) SBAS condition. ``ADV LOST``: the LP+V advisory guidance is not within tolerance;
        ``DEGRADED``: WAAS integrity below the LPV / L/VNAV / LNAV+V / LP limits; ``LOSS``: below even the
        non-precision limits."""
        if state not in SBAS_STATES:
            raise ValueError(f"SBAS state must be one of {SBAS_STATES}")
        self.sbas = state
        return state

    def cycle_sbas(self) -> str:
        return self.set_sbas(SBAS_STATES[(SBAS_STATES.index(self.sbas) + 1) % len(SBAS_STATES)])

    def _map_index(self):
        return next((i for i, w in enumerate(self.fpl.waypoints) if w.is_map), None)

    def _in_missed_approach(self) -> bool:
        """The OBS key has sequenced past the MAP: the active leg is in the missed approach procedure."""
        map_i = self._map_index()
        return bool(self._approach_active and map_i is not None and self.fpl.active > map_i)

    def _missed_label(self) -> str:
        """MAPR or TERM (500W Pilot's Guide p.100 c): "MAPR will be annunciated for missed approach procedures in
        which the first leg is a climb straight ahead to a waypoint, whereas TERM will be annunciated for missed
        approach procedures requiring a turn". In the CIFP nearly every missed approach opens with a CA climb along
        the final course, so what decides it is the turn onto the first *waypoint* the climb is going to: a
        bearing from the MAP more than 30 deg off the final course means a turn is required (the trainer's
        threshold - the guide gives none; about half of US approaches come out each way)."""
        wps = self.fpl.waypoints
        map_i = self._map_index()
        if map_i is None or map_i < 1:
            return "MAPR"
        nxt = next((w for w in wps[map_i + 1:] if not w.synthetic), None)
        if nxt is None:
            return "MAPR"
        final = initial_bearing(wps[map_i - 1].pos, wps[map_i].pos)
        return "TERM" if abs(angle_diff(initial_bearing(wps[map_i].pos, nxt.pos), final)) > _MISSED_STRAIGHT_DEG else "MAPR"

    def _check_sbas_integrity(self, pos: Point, gs_kt: float) -> None:
        """What the 530W does when WAAS integrity falls (500W Pilot's Guide p.114, messages "Approach downgraded
        - Use LNAV minima" / "Abort Approach - Loss of Navigation"):
        - 60 s before the FAF, a LPV / L/VNAV / LNAV+V / LP / LP+V approach is downgraded to LNAV: the message, the
          annunciation LNAV, the glidepath flagged;
        - once past the FAF a loss of WAAS integrity aborts instead of downgrading, and if the non-precision limits
          cannot be met it aborts at any time; the unit reverts to terminal limits (1.0 nm, TERM)."""
        if not (self._approach_active and self.sbas in ("DEGRADED", "LOSS")) or self._aborted:
            return
        if self._in_missed_approach():
            return
        faf_i = next((i for i, w in enumerate(self.fpl.waypoints) if w.is_faf), None)
        if faf_i is None:
            return
        if self.sbas == "LOSS" or self.fpl.active > faf_i:
            if self.sbas == "LOSS" or not self._downgraded:
                self._aborted = True
                self.messages.append("Abort Approach - Loss of Navigation")
            return
        if self._downgraded or self._vertical_service()[0] == "LNAV":
            return
        to_faf = great_circle_nm(pos, self.fpl.waypoints[faf_i].pos)
        if to_faf / max(gs_kt, 30.0) * 3600.0 <= _DOWNGRADE_LEAD_S:
            self._downgraded = True
            self.messages.append("Approach downgraded - Use LNAV minima")

    def level_of_service(self, dist_nm: float | None = None) -> str:
        """The WAAS unit's flight-mode annunciation (500W Pilot's Guide p.85): ENR / TERM, then on an
        approach LPV / L/VNAV / LP / LNAV. Empty on a non-WAAS unit."""
        if not self.variant.waas:
            return ""
        if self._aborted:
            return "TERM"
        if self._in_missed_approach():
            return self._missed_label()
        if self._downgraded and self._approach_active and self._pos is not None:
            return "LNAV"
        faf_d = self._dist_to_faf(self._pos) if (self._pos is not None and self._approach_active) else None
        if self._approach_active and faf_d is not None and faf_d <= _CDI_APPROACH_ARM_NM:
            return self._vertical_service()[0]
        scale = self._cdi_scale
        return "ENR" if scale is None or scale > _CDI_TERMINAL_NM + 0.01 else "TERM"

    def glidepath(self, alt_ft: float) -> GlidePath:
        """LPV / L/VNAV vertical guidance for the loaded RNAV approach (WAAS unit only): a glidepath of
        the path point's GPA through its TCH above the landing threshold point, valid from 2 nm before the
        FAF (when the approach annunciation appears) until the missed approach point."""
        if self.start_page == "selftest":
            return GlidePath(True, 0.5)
        pos = self._pos
        if not (self.variant.waas and self._approach_active and pos is not None):
            return GlidePath()
        service, geo = self._vertical_service()
        if self._downgraded or self._aborted or self._in_missed_approach():
            return GlidePath()                           # vertical guidance discontinued, the indicator flagged
        faf_d = self._dist_to_faf(pos)
        if geo is None or faf_d is None or faf_d > _CDI_APPROACH_ARM_NM:
            return GlidePath(service=service if geo is not None else "")
        if service == "LP+V" and self.sbas == "ADV LOST":
            # "the advisory vertical guidance could be removed without annunciation due to the vertical guidance
            # not being within tolerances. This does not constitute a downgrade" (p.115): still LP+V, no glidepath
            return GlidePath(service=service)
        ltp, elev, tch, gpa, course = geo
        d_nm = great_circle_nm(pos, ltp)
        if d_nm < 0.10 or abs(angle_diff(initial_bearing(pos, ltp), course)) > 90.0:
            return GlidePath(service=service, gpa_deg=gpa)     # in the flare / past the threshold
        path_ft = elev + tch + d_nm * 6076.115 * math.tan(math.radians(gpa))
        angle = math.degrees(math.atan2(alt_ft - (elev + tch), d_nm * 6076.115))
        dev = _clampf(-(angle - gpa) / _GP_FULL_SCALE_DEG, -1.0, 1.0)
        return GlidePath(True, dev, service, gpa, alt_ft - path_ft)

    def _active_index(self) -> int:
        """The flight-plan index of the waypoint actually being flown to: a
        Direct-To a fix that is in the plan makes that fix the active one,
        even though ``fpl.active`` still names the leg flown before it (it
        only moves once the Direct-To fix is reached and sequencing resumes).
        PROC > Activate Approach / Vectors-To-Final are such Direct-Tos
        (sec.6 p.6-2), so approach-phase checks read this, not ``fpl.active``."""
        if self.dto is not None and self.dto.fpl_index >= 0:
            return self.dto.fpl_index
        return self.fpl.active

    def _dist_to_faf(self, pos: Point) -> float | None:
        """Great-circle nm to the loaded approach's FAF while actually flying
        the leg that ends there, or ``0.0`` once it has already been
        sequenced past (so the 0.30 nm approach scale, once armed, stays
        armed for the rest of the approach - through the FAF->MAP leg -
        instead of widening again just because that leg's own endpoint, the
        MAP, is farther away than the arm distance).

        Deliberately ``None`` (no approach-scale evaluation at all) before
        the FAF's own leg is active: an earlier version used the FAF's
        straight-line distance regardless of which leg was active, and an
        earlier leg's flight path can pass within the 2 nm arm distance of
        the FAF's coordinates by pure incidental geometry - e.g. on KLNS
        I08, LRP->DALAC happens to track within ~0.3 nm of POLCU (the FAF)
        well before DALAC's hold has even been reached - which armed and
        then un-armed the 0.30 nm scale on a leg that has nothing to do with
        the final approach segment. ``None`` also when no FAF is in the plan.

        A Direct-To a flight-plan fix counts as flying the leg that ends
        there: PROC > Vectors-To-Final is a Direct-To the FAF (sec.6 p.6-2)
        and leaves ``fpl.active`` on whatever enroute leg came before it, so
        reading ``fpl.active`` alone kept the approach CDI scale and the
        LPV / L/VNAV glidepath from arming inside 2 nm of the FAF on a VTF."""
        faf_i = next((i for i, w in enumerate(self.fpl.waypoints) if w.is_faf), None)
        active = self._active_index()
        if faf_i is None or active < faf_i:
            return None
        if active > faf_i:
            return 0.0
        return great_circle_nm(pos, self.fpl.waypoints[faf_i].pos)

    def _target_cdi_scale(self, dist_to_dest: float | None,
                          dist_to_fix: float | None,
                          dist_to_dep: float | None = None) -> float:
        if self.variant.waas and self._in_missed_approach():
            # once the OBS key sequences to the missed approach: "CDI scaling will change to 0.3 NM full scale
            # deflection if MAPR is annunciated, or 1.0 NM if TERM is annunciated" (p.100)
            auto = _CDI_APPROACH_NM if self._missed_label() == "MAPR" else _CDI_TERMINAL_NM
        elif (self._approach_active and dist_to_fix is not None
                and dist_to_fix <= _CDI_APPROACH_ARM_NM):
            auto = _CDI_APPROACH_NM
            if self.variant.waas:
                auto = self._waas_final_scale(dist_to_fix)
                if self._aborted:                       # "will revert to terminal limits" (p.114)
                    auto = _CDI_TERMINAL_NM
        else:
            near_dest = dist_to_dest is not None and dist_to_dest <= self.variant.terminal_nm
            near_dep = dist_to_dep is not None and dist_to_dep <= self.variant.terminal_nm
            enroute = _WAAS_ENROUTE_NM if self.variant.waas else _CDI_ENROUTE_NM
            auto = _CDI_TERMINAL_NM if (near_dest or near_dep) else enroute
        # AUX>Setup>CDI/Alarms: a fixed ceiling never widens past, but a
        # tighter phase (e.g. genuinely on an armed approach) still tightens
        # further than it - the selected value caps the scale, it doesn't
        # override a legitimately tighter one.
        if self.cdi_alarm_max_nm is not None:
            return min(auto, self.cdi_alarm_max_nm)
        return auto

    def _step_cdi_scale(self, target: float, dt: float | None) -> float:
        """Slew the live scale toward ``target``; snap when ``dt`` is unknown
        or this is the first sample (a fresh start already inside a scale
        arm - e.g. near the departure airport - should read that scale
        immediately rather than visibly ramping down from the enroute
        default seeded in ``__init__``)."""
        if not self._cdi_scale_init:
            self._cdi_scale = target
            self._cdi_scale_init = True
            return self._cdi_scale
        if not dt or dt <= 0.0:
            self._cdi_scale = target
            return self._cdi_scale
        step = _CDI_RAMP_NM_PER_S * dt
        if abs(target - self._cdi_scale) <= step:
            self._cdi_scale = target
        else:
            self._cdi_scale += step if target > self._cdi_scale else -step
        return self._cdi_scale

    @property
    def nav(self) -> NavState:
        return self._nav

    # -- internals -------------------------------------------------
    def _resolve(self, ident: str, ref: Point | None, *, kind: str | None = None):
        """``kind`` "db": the database only, for a procedure's fixes, which a pilot's own waypoint must not replace."""
        ident = ident.strip().upper()
        own = self.user_wpts.get(ident) if kind in (None, "user") else None
        if kind == "user":
            return own
        if own is not None:
            pub = self._resolve(ident, ref, kind="db")
            nearer = pub is not None and ref is not None and great_circle_nm(ref, pub.pos) < great_circle_nm(ref, own.pos)
            return pub if nearer else own
        kind = None if kind == "db" else kind
        if ref is not None:
            return self.db.nearest_fix(ident, ref, kind=kind)
        hits = self.db.find(ident, kind=kind)
        return hits[0] if hits else None

    def _active_leg(self):
        """Return (from_pt, to_pt, from_id, to_id, is_dto) or None."""
        if self.dto is not None:
            return (self.dto.origin, self.dto.target.pos, "", self.dto.target.ident, True)
        if self.fpl.has_active_leg:
            f, t = self.fpl.from_wp, self.fpl.to_wp
            return (f.pos, t.pos, f.ident, t.ident, False)
        return None

    def _active_arc(self):
        """``(centre, turn)`` when the active flight-plan leg is a DME arc."""
        if self.dto is not None or not self.fpl.has_active_leg:
            return None
        w = self.fpl.to_wp
        return (w.arc_centre, w.arc_turn) if w.arc_centre is not None else None

    def _course_out_of(self, b: Point, is_dto: bool) -> float | None:
        """True course of the leg after the active one, at its start ``b`` (the
        tangent when that next leg is itself an arc), or None if there is none."""
        if is_dto:
            nxt = self._next_after_active(True)
            return initial_bearing(b, nxt) if nxt is not None else None
        w = self.fpl.wp_after_active()
        if w is None:
            return None
        if w.arc_centre is not None:
            return arc_track(w.arc_centre, w.arc_turn, b)
        return initial_bearing(b, w.pos)

    def _next_after_active(self, is_dto: bool) -> Point | None:
        if is_dto:
            if self.dto and self.dto.fpl_index >= 0:
                nxt = self.dto.fpl_index + 1
                if nxt < len(self.fpl):
                    return self.fpl.waypoints[nxt].pos
            return None
        w = self.fpl.wp_after_active()
        return w.pos if w else None

    @staticmethod
    def _should_sequence(along: float, leg_len: float, dtg: float,
                         anticip: float, nxt: Point | None) -> bool:
        if along >= leg_len + 0.01:            # overflew the fix
            return True
        if nxt is not None:
            return dtg <= max(anticip, _FIX_CAPTURE_NM)
        return dtg <= _FIX_CAPTURE_NM           # last leg: sequence -> SUSP

    def _sequence(self, is_dto: bool) -> None:
        if is_dto:
            idx = self.dto.fpl_index if self.dto else -1
            self.dto = None
            if idx >= 0 and idx + 1 < len(self.fpl):
                self.fpl.active = idx + 1
            else:
                self.suspended = True
            return
        if self.fpl.active + 1 < len(self.fpl):
            self.fpl.active += 1
        else:
            self.suspended = True

    def _obs_state(self, fix: Point, from_id: str, to_id: str,
                   scale: float | None = None) -> NavState:
        far = destination(fix, norm360(self.obs_course + 180.0), 100.0)
        xtk = cross_track_nm(far, fix, self._pos)
        along = along_track_nm(far, fix, self._pos)
        dist = great_circle_nm(self._pos, fix)
        return NavState(
            valid=True,
            mode="OBS",
            cdi_source=self.cdi_source,
            from_ident=from_id,
            to_ident=to_id,
            dtk=norm360(self.obs_course),
            brg=initial_bearing(self._pos, fix),
            xtk_nm=xtk,
            tke=angle_diff(self._track, self.obs_course),
            dist_nm=dist,
            dtg_nm=max(0.0, 100.0 - along),
            to_from="TO" if along < 100.0 else "FROM",
            cdi_scale_nm=scale,
            annunciators=self._annunciators(True),
        )

    def _annunciators(self, have_leg: bool) -> tuple[str, ...]:
        ann: list[str] = []
        if self.obs_active:
            ann.append("OBS")
        if self.suspended:
            ann.append("SUSP")
        if self.today and self.db.expires and self.today >= self.db.expires:
            ann.append("NAV DATA EXPIRED")
        return tuple(ann)

    def _check_expiry(self) -> None:
        if self._expiry_warned or not (self.today and self.db.expires):
            return
        if self.today >= self.db.expires:
            self.messages.append(
                f"NAV DATA EXPIRED {self.db.expires:%m-%d-%y} - VERIFY ALL DATA"
            )
            self._expiry_warned = True
