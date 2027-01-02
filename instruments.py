"""instruments.py - CDI / HSI / bearing-pointer / DME / marker computation.

Pure functions plus one assembler (:func:`compute_panel`). Given ownship state,
the GPS/RNAV :class:`gns530.NavState`, and whatever is tuned in the VLOC / ADF
receivers, produce a :class:`Panel` snapshot that ``render.py`` draws verbatim.

Sign conventions (ARCHITECTURE.md sec.4):

* cross-track ``+`` == ownship is RIGHT of the desired course.
* CDI ``deflection`` is ``-1..+1`` as a fraction of full scale, ``+`` == the
  needle is deflected RIGHT, i.e. the course is to the right / "fly right".
  Being right of course therefore gives a negative (left) deflection.
* All displayed bearings/courses/headings are **magnetic**
  (``magnetic = true - magvar``; magvar east-positive).
"""

from __future__ import annotations

import math
from dataclasses import dataclass
from enum import Enum

from navmath import (
    Point,
    along_track_nm,
    cross_track_nm,
    destination,
    great_circle_nm,
    initial_bearing,
    norm360,
    reciprocal,
)

__all__ = [
    "Phase",
    "GPS_FULL_SCALE_NM",
    "VOR_FULL_SCALE_DEG",
    "LOC_FULL_SCALE_DEG",
    "GS_FULL_SCALE_DEG",
    "Ownship",
    "TunedNav",
    "TunedAdf",
    "MarkerBeacon",
    "CDI",
    "BearingPointer",
    "DME",
    "Markers",
    "Panel",
    "NavHead",
    "SixPack",
    "gps_cdi_deflection",
    "vor_cdi",
    "glideslope_deviation",
    "bearing_to_station",
    "dme_slant",
    "nav_head",
    "six_pack",
    "compute_panel",
]

GS_FULL_SCALE_DEG = 0.7          # +/- 0.7 deg = full deflection (0.35 deg/dot)

FEET_PER_NM = 6076.115

# GPS course-deviation full-scale (each side), by flight phase
class Phase(str, Enum):
    ENROUTE = "ENR"
    TERMINAL = "TERM"
    APPROACH = "APPR"


# GNS 530 Pilot's Guide 190-00181-00 sec.3.3 / 10.4: 5.0 nm enroute, 1.0 nm
# terminal, 0.30 nm approach. gpsnav.NavState.cdi_scale_nm (a slewed value) wins
# when present; this table is the fallback for callers that pass a bare Phase.
GPS_FULL_SCALE_NM = {Phase.ENROUTE: 5.0, Phase.TERMINAL: 1.0, Phase.APPROACH: 0.30}
VOR_FULL_SCALE_DEG = 10.0     # 5 dots, 2 deg / dot
LOC_FULL_SCALE_DEG = 2.5      # localizer is ~4x more sensitive


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


# --------------------------------------------------------------------------- #
# inputs
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class Ownship:
    pos: Point
    track_deg: float = 0.0        # true
    heading_deg: float = 0.0      # true
    gs_kt: float = 0.0
    altitude_ft: float = 0.0
    magvar_deg: float = 0.0       # local variation, east positive

    def mag(self, true_deg: float) -> float:
        return norm360(true_deg - self.magvar_deg)


@dataclass(frozen=True, slots=True)
class TunedNav:
    """State of one VLOC receiver."""

    ident: str = ""
    pos: Point | None = None
    station_magvar_deg: float = 0.0   # station declination (VOR); 0 for a localizer
    course_deg: float = 0.0           # course the needle deviates from, MAGNETIC (OBS, or the ILS front course)
    card_deg: float | None = None     # the HSI card as set by the pilot, if it can differ from `course_deg`
    is_localizer: bool = False
    has_dme: bool = False
    elev_ft: float = 0.0

    @property
    def tuned(self) -> bool:
        return self.pos is not None


@dataclass(frozen=True, slots=True)
class TunedAdf:
    ident: str = ""
    pos: Point | None = None

    @property
    def tuned(self) -> bool:
        return self.pos is not None


@dataclass(frozen=True, slots=True)
class MarkerBeacon:
    kind: str            # "OM" | "MM" | "IM"
    pos: Point


# --------------------------------------------------------------------------- #
# outputs
# --------------------------------------------------------------------------- #
@dataclass(frozen=True, slots=True)
class CDI:
    source: str = "GPS"              # GPS | VLOC
    deflection: float = 0.0          # -1..+1 fraction of full scale; + = fly right
    full_scale_nm: float | None = None    # set for GPS (linear)
    full_scale_deg: float | None = None   # set for VOR / LOC (angular)
    to_from: str = "OFF"            # TO | FROM | OFF
    valid: bool = False
    course_deg: float = 0.0         # selected course / DTK, magnetic (HSI pointer)
    vdev: float = 0.0               # WAAS unit: LPV / L/VNAV glidepath deviation, -1..+1, + = fly up
    vdev_valid: bool = False
    service: str = ""               # WAAS unit: level-of-service annunciation (ENR / TERM / LPV ...)


@dataclass(frozen=True, slots=True)
class BearingPointer:
    source: str = "OFF"             # VOR | ADF | GPS | OFF
    bearing_deg: float | None = None   # magnetic, TO the station / active waypoint
    valid: bool = False


@dataclass(frozen=True, slots=True)
class DME:
    distance_nm: float | None = None
    speed_kt: float | None = None
    time_min: float | None = None
    ident: str = ""
    valid: bool = False


@dataclass(frozen=True, slots=True)
class Markers:
    outer: bool = False
    middle: bool = False
    inner: bool = False


@dataclass(frozen=True, slots=True)
class Panel:
    cdi: CDI
    hsi_heading_deg: float
    bearing1: BearingPointer
    bearing2: BearingPointer
    dme: DME
    markers: Markers
    annunciators: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class NavHead:
    """One VOR/LOC indicator (CDI or HSI) fed from a `radios.NavReceiver`."""

    valid: bool = False
    is_localizer: bool = False
    ident: str = ""
    course_deg: float = 0.0          # displayed course (LOC front course, else OBS), magnetic
    obs_deg: float = 0.0
    deflection: float = 0.0         # -1..+1, + = fly right
    to_from: str = "OFF"
    full_scale_deg: float = VOR_FULL_SCALE_DEG
    gs_deflection: float = 0.0      # -1..+1, + = fly up
    gs_valid: bool = False
    dme_nm: float | None = None
    dme_time_min: float | None = None
    bearing_deg: float | None = None   # magnetic bearing TO the station


@dataclass(frozen=True, slots=True)
class SixPack:
    airspeed_kt: float = 0.0
    pitch_deg: float = 0.0
    bank_deg: float = 0.0
    altitude_ft: float = 0.0        # indicated: what the altimeter reads at its setting
    pressure_alt_ft: float = 0.0    # the altimeter at 29.92 (what the transponder reports)
    vsi_fpm: float = 0.0            # the rate itself from `six_pack`; `VerticalSpeed` adds the needle's lag
    heading_deg: float = 0.0        # magnetic
    turn_rate_dps: float = 0.0
    slip_skid: float = 0.0
    compass_deg: float | None = None   # wet compass (`WetCompass`), magnetic; None = no errors modelled


# --------------------------------------------------------------------------- #
# primitives
# --------------------------------------------------------------------------- #
def gps_cdi_deflection(xtk_nm: float, full_scale_nm: float) -> float:
    """Linear GPS deviation. ``xtk_nm`` +ve (right of course) -> -ve (fly left)."""
    if full_scale_nm <= 0:
        return 0.0
    return _clamp(-xtk_nm / full_scale_nm, -1.0, 1.0)


def bearing_to_station(ac_pos: Point, station_pos: Point, ac_magvar_deg: float) -> float:
    """Magnetic bearing from the aircraft to the station."""
    return norm360(initial_bearing(ac_pos, station_pos) - ac_magvar_deg)


def vor_cdi(
    station_pos: Point,
    station_magvar_deg: float,
    ac_pos: Point,
    course_mag_deg: float,
    *,
    full_scale_deg: float = VOR_FULL_SCALE_DEG,
    passage_nm: float = 0.25,
) -> tuple[float, str, bool]:
    """Angular CDI deviation for a VOR / localizer.

    Returns ``(deflection, to_from, valid)``. Built from the aircraft's position
    relative to the selected course *line through the station* (unambiguous in
    every quadrant), then expressed as an angle.
    """
    course_true = norm360(course_mag_deg + station_magvar_deg)
    behind = destination(station_pos, reciprocal(course_true), 100.0)
    xtk = cross_track_nm(behind, station_pos, ac_pos)          # + = right of course
    along = along_track_nm(behind, station_pos, ac_pos)         # ~100 at the station
    dist = great_circle_nm(ac_pos, station_pos)
    if dist < passage_nm:
        return 0.0, "OFF", False
    dev_deg = math.degrees(math.atan2(xtk, max(dist, 0.1)))
    deflection = _clamp(-dev_deg / full_scale_deg, -1.0, 1.0)
    to_from = "TO" if along < 100.0 else "FROM"
    return deflection, to_from, True


def glideslope_deviation(
    threshold: Point,
    threshold_elev_ft: float,
    gs_angle_deg: float,
    ac_pos: Point,
    ac_alt_ft: float,
    *,
    full_scale_deg: float = GS_FULL_SCALE_DEG,
) -> tuple[float, bool]:
    """``(deflection, valid)`` for an ILS glideslope needle.

    ``+`` deflection == the needle is **above** centre == the aircraft is
    **below** the glidepath == "fly up". Invalid within ~0.1 nm of the
    threshold (in the flare) or when above a sane intercept angle.
    """
    d_nm = great_circle_nm(ac_pos, threshold)
    if d_nm < 0.10:
        return 0.0, False
    height_ft = ac_alt_ft - threshold_elev_ft
    actual = math.degrees(math.atan2(height_ft / FEET_PER_NM, d_nm))
    if actual > gs_angle_deg + 3.0 or actual < -1.0:
        return _clamp(-(actual - gs_angle_deg) / full_scale_deg, -1.0, 1.0), False
    err = actual - gs_angle_deg               # + == above path
    return _clamp(-err / full_scale_deg, -1.0, 1.0), True


def dme_slant(
    ac_pos: Point, ac_alt_ft: float, station_pos: Point, station_elev_ft: float, gs_kt: float
) -> tuple[float, float | None]:
    """``(slant_range_nm, time_min)``; time is ``None`` below 30 kt closure proxy."""
    ground = great_circle_nm(ac_pos, station_pos)
    dalt_nm = (ac_alt_ft - station_elev_ft) / FEET_PER_NM
    slant = math.hypot(ground, dalt_nm)
    time_min = slant / gs_kt * 60.0 if gs_kt > 30.0 else None
    return slant, time_min


def marker_state(ac_pos: Point, ac_alt_ft: float, beacons) -> Markers:
    """Light a lamp when within the (approximate) footprint of a beacon.

    Footprints are elliptical in reality; a circular radius is close enough for
    a 2D trainer. No lamp above 3000 ft AGL-ish (we only have MSL - use a
    generous 5000 ft gate)."""
    radius = {"OM": 0.40, "MM": 0.22, "IM": 0.15}
    o = m = i = False
    if ac_alt_ft <= 5000.0:
        for b in beacons:
            if great_circle_nm(ac_pos, b.pos) <= radius.get(b.kind, 0.25):
                o |= b.kind == "OM"
                m |= b.kind == "MM"
                i |= b.kind == "IM"
    return Markers(o, m, i)


# --------------------------------------------------------------------------- #
# assembler
# --------------------------------------------------------------------------- #
def compute_panel(
    own: Ownship,
    nav,                       # gns530.NavState (duck-typed) or None
    *,
    nav1: TunedNav | None = None,
    nav2: TunedNav | None = None,
    adf: TunedAdf | None = None,
    phase: Phase = Phase.ENROUTE,
    markers=(),
    gps_course_deg: float | None = None,     # HSI course pointer (mag) shown on a GPS CDI; None = the DTK
    gps_glidepath=None,                      # gpsnav.GlidePath from a WAAS unit, or None
) -> Panel:
    nav1 = nav1 or TunedNav()
    source = getattr(nav, "cdi_source", "GPS") if nav is not None else "GPS"

    # -- CDI ----------------------------------------------------------
    if source == "VLOC" and nav1.tuned:
        fs = LOC_FULL_SCALE_DEG if nav1.is_localizer else VOR_FULL_SCALE_DEG
        dfl, tf, ok = vor_cdi(
            nav1.pos, nav1.station_magvar_deg, own.pos, nav1.course_deg, full_scale_deg=fs
        )
        cdi = CDI(
            source="VLOC", deflection=dfl, full_scale_deg=fs, to_from=tf, valid=ok,
            course_deg=norm360(nav1.course_deg if nav1.card_deg is None else nav1.card_deg),
        )
    elif nav is not None and getattr(nav, "valid", False) and nav.xtk_nm is not None:
        fs_nm = getattr(nav, "cdi_scale_nm", None) or GPS_FULL_SCALE_NM[phase]
        cdi = CDI(
            source="GPS",
            deflection=gps_cdi_deflection(nav.xtk_nm, fs_nm),
            full_scale_nm=fs_nm,
            to_from=getattr(nav, "to_from", "TO") or "TO",
            valid=True,
            course_deg=(norm360(gps_course_deg) if gps_course_deg is not None
                        else own.mag(nav.dtk) if nav.dtk is not None else 0.0),
            vdev=getattr(gps_glidepath, "vdev", 0.0),
            vdev_valid=bool(getattr(gps_glidepath, "valid", False)),
            service=getattr(nav, "service", "") or "",
        )
    else:
        cdi = CDI(source=source, valid=False)

    # -- bearing pointers ------------------------------------------
    if nav1.tuned:
        b1 = BearingPointer("VOR", bearing_to_station(own.pos, nav1.pos, own.magvar_deg), True)
    else:
        b1 = BearingPointer()
    if adf is not None and adf.tuned:
        b2 = BearingPointer("ADF", bearing_to_station(own.pos, adf.pos, own.magvar_deg), True)
    elif nav2 is not None and nav2.tuned:
        b2 = BearingPointer("VOR", bearing_to_station(own.pos, nav2.pos, own.magvar_deg), True)
    elif nav is not None and getattr(nav, "valid", False) and getattr(nav, "brg", None) is not None:
        b2 = BearingPointer("GPS", own.mag(nav.brg), True)
    else:
        b2 = BearingPointer()

    # -- DME -------------------------------------------------------
    if nav1.tuned and nav1.has_dme:
        d_nm, t_min = dme_slant(own.pos, own.altitude_ft, nav1.pos, nav1.elev_ft, own.gs_kt)
        dme = DME(d_nm, own.gs_kt if own.gs_kt > 30 else None, t_min, nav1.ident, True)
    elif nav is not None and getattr(nav, "dist_nm", None) is not None:
        t_min = nav.dist_nm / own.gs_kt * 60.0 if own.gs_kt > 30 else None
        dme = DME(nav.dist_nm, own.gs_kt if own.gs_kt > 30 else None, t_min,
                  getattr(nav, "to_ident", "") or "", True)
    else:
        dme = DME()

    ann = tuple(getattr(nav, "annunciators", ()) or ()) if nav is not None else ()
    return Panel(
        cdi=cdi,
        hsi_heading_deg=own.mag(own.heading_deg),
        bearing1=b1,
        bearing2=b2,
        dme=dme,
        markers=marker_state(own.pos, own.altitude_ft, markers),
        annunciators=ann,
    )


# --------------------------------------------------------------------------- #
# steam panel: one NAV head, and the six-pack
# --------------------------------------------------------------------------- #
def nav_head(receiver, ac_pos: Point, ac_alt_ft: float, gs_kt: float,
             ac_magvar_deg: float) -> NavHead:
    """Build a :class:`NavHead` from a ``radios.NavReceiver`` (duck-typed)."""
    if receiver is None or not getattr(receiver, "tuned", False):
        # untuned/off: the card still shows the pilot's OBS setting (a real
        # CDI's card follows the OBS knob whether or not a station is received)
        obs = norm360(getattr(receiver, "obs_deg", 0.0))
        return NavHead(valid=False, obs_deg=obs, course_deg=obs)

    is_loc = bool(getattr(receiver, "is_localizer", False))
    fs = LOC_FULL_SCALE_DEG if is_loc else VOR_FULL_SCALE_DEG
    course = float(getattr(receiver, "course_deg", receiver.obs_deg))
    magvar = float(getattr(receiver, "station_magvar", 0.0))
    dfl, tf, ok = vor_cdi(receiver.station_pos, magvar, ac_pos, course, full_scale_deg=fs)

    gs_dfl, gs_ok = 0.0, False
    ref = getattr(receiver, "gs_ref", None)
    if ref is not None:
        thr, elev, ang = ref
        gs_dfl, gs_ok = glideslope_deviation(thr, elev, ang, ac_pos, ac_alt_ft)

    dme_nm = dme_t = None
    if getattr(receiver, "has_dme", False):
        dme_nm, dme_t = dme_slant(ac_pos, ac_alt_ft, receiver.station_pos, 0.0, gs_kt)

    return NavHead(
        valid=ok,
        is_localizer=is_loc,
        ident=getattr(receiver, "station_ident", ""),
        course_deg=norm360(getattr(receiver, "card_deg", course)),   # the card; the needle used `course`
        obs_deg=norm360(getattr(receiver, "obs_deg", 0.0)),
        deflection=dfl,
        to_from="OFF" if is_loc else tf,          # a localizer has no TO/FROM
        full_scale_deg=fs,
        gs_deflection=gs_dfl,
        gs_valid=gs_ok,
        dme_nm=dme_nm,
        dme_time_min=dme_t,
        bearing_deg=bearing_to_station(ac_pos, receiver.station_pos, ac_magvar_deg),
    )


def gps_nav_head(nav, panel, card_deg: float = 0.0) -> NavHead:
    """A :class:`NavHead`-shaped view of the GPS CDI, for a NAV1 round head
    that's slaved to the GNS's own CDI/VLOC switch - the same real-world
    wiring as a GPS-slaved analog CDI: the needle shows GPS course deviation
    while the GNS's CDI source is GPS, and only the tuned NAV1 VOR/LOC
    receiver (the plain `nav_head()` builder above) once the CDI key selects
    VLOC. ``panel.cdi`` already carries this exact switch (`compute_panel`
    picks GPS or VLOC deflection there); this just repackages it as a
    NavHead so `render.draw_nav_head`/`draw_hsi_head` don't need a second
    drawing path. ``nav`` supplies the to-waypoint ident/distance (GPS has
    no VOR-style DME, but the "distance to the active fix" fills the same
    display slot); ``panel`` supplies the already-computed CDI deflection.
    ``card_deg`` (magnetic) is where the card sits while there is no GPS
    course to show - the receiver's own OBS setting, so the card stays where
    the pilot left it with the flag in view (same as `nav_head`'s untuned
    case, FINDINGS F36) instead of snapping to north."""
    cdi = getattr(panel, "cdi", None)
    if cdi is None or not getattr(cdi, "valid", False):
        card = norm360(card_deg)
        return NavHead(valid=False, course_deg=card, obs_deg=card)
    course = getattr(cdi, "course_deg", 0.0)
    return NavHead(
        valid=True,
        is_localizer=False,
        ident=(getattr(nav, "to_ident", "") or "").upper(),
        course_deg=course,
        obs_deg=course,
        deflection=getattr(cdi, "deflection", 0.0),
        to_from=getattr(cdi, "to_from", "TO") or "TO",
        full_scale_deg=VOR_FULL_SCALE_DEG,
        gs_deflection=getattr(cdi, "vdev", 0.0),          # a WAAS unit's glidepath drives the same needle
        gs_valid=bool(getattr(cdi, "vdev_valid", False)),
        dme_nm=getattr(nav, "dist_nm", None),
    )


_KT_FPS, _G_FPS2 = 1.68781, 32.174
_CARD_TILT_MAX = math.tan(math.radians(18.0))   # the float touches the bowl beyond this


def compass_pull(acc_n: float, acc_e: float, dip_deg: float) -> tuple[float, float]:
    """Where the north end of a wet compass's card is pulled, in degrees east of
    magnetic north, and how hard (1 = as in level, unaccelerated flight).

    The card hangs level with the *apparent* vertical, so accelerating
    (``acc_n``/``acc_e``, ft/s2, magnetic axes) tilts it and lets the
    downward part of the earth's field (``dip_deg``) turn it. That one effect
    is both the northerly turning error and the acceleration error."""
    an, ae = acc_n / _G_FPS2, acc_e / _G_FPS2
    tilt = math.hypot(an, ae)
    if tilt > _CARD_TILT_MAX:
        an, ae = an * _CARD_TILT_MAX / tilt, ae * _CARD_TILT_MAX / tilt
    size = math.sqrt(1.0 + an * an + ae * ae)
    dn, de, dd = -an / size, -ae / size, 1.0 / size          # apparent down
    z = math.tan(math.radians(dip_deg))                      # field: 1 north, z down
    along = dn + z * dd
    bn, be, bd = 1.0 - along * dn, -along * de, z - along * dd      # its part in the plane of the card
    return math.degrees(math.atan2(be, bn)), math.sqrt(bn * bn + be * be + bd * bd)


class WetCompass:
    """The magnetic compass: a card that swings, damped by the fluid, toward
    `compass_pull`. Stepped with the session's ``dt``, so it behaves the same
    under time warp."""

    PERIOD_S = 4.0          # free swing in level flight
    DAMPING = 0.45          # of critical: it overshoots a little and settles
    SMOOTH_S = 1.0          # acceleration is taken over about this long (an X-Plane feed comes in steps)
    JUMP_KT = 40.0          # a bigger change than this in one step is a reposition, not flying

    def __init__(self):
        self._vel: tuple[float, float] | None = None
        self.offset = 0.0                      # card's north, degrees east of magnetic north
        self._rate = 0.0

    def update(self, heading_mag: float, tas_kt: float, dip_deg: float, dt: float) -> float:
        """The heading it shows, degrees magnetic."""
        h = math.radians(heading_mag)
        v = (tas_kt * math.cos(h), tas_kt * math.sin(h))
        if self._vel is None or math.dist(v, self._vel) > self.JUMP_KT:
            self._vel, self.offset, self._rate = v, 0.0, 0.0
        if dt > 0.0:
            f = 1.0 - math.exp(-dt / self.SMOOTH_S)
            acc = [(new - old) * _KT_FPS / self.SMOOTH_S for new, old in zip(v, self._vel)]
            self._vel = tuple(old + (new - old) * f for new, old in zip(v, self._vel))
            target, pull = compass_pull(*acc, dip_deg)
            w = math.tau / self.PERIOD_S
            err = math.degrees(math.sin(math.radians(target - self.offset)))
            self._rate += (w * w * pull * err - 2.0 * self.DAMPING * w * self._rate) * dt
            self.offset = (self.offset + self._rate * dt + 180.0) % 360.0 - 180.0
        return norm360(heading_mag - self.offset)


class VerticalSpeed:
    """The VSI's calibrated leak: the needle starts to move at once (trend), and reads the rate once it has settled, 6 to
    9 seconds later (FAA-H-8083-25, ch. 8). Stepped with the session's ``dt``, so time warp does not change it."""

    LAG_S = 2.0             # the needle is within 2% of a steady rate after four of these
    JUMP_FT = 300.0         # a bigger change of altitude in one step is a reposition, not flying

    def __init__(self):
        self.fpm: float | None = None
        self._alt = 0.0

    def update(self, vs_fpm: float, altitude_ft: float, dt: float) -> float:
        """What the needle shows, fpm."""
        if self.fpm is None or abs(altitude_ft - self._alt) > self.JUMP_FT:
            self.fpm = vs_fpm
        elif dt > 0.0:
            self.fpm += (vs_fpm - self.fpm) * (1.0 - math.exp(-dt / self.LAG_S))
        self._alt = altitude_ft
        return self.fpm


STD_INHG = 29.92
_FT_PER_INHG = 1000.0


def altimeter_error_ft(setting_inhg: float, pressure_inhg: float) -> float:
    """Indicated minus true altitude: about 1000 ft for each inch the setting is above the
    actual sea-level pressure."""
    return (setting_inhg - pressure_inhg) * _FT_PER_INHG


def six_pack(own, magvar_deg: float = 0.0, baro_inhg: float = STD_INHG,
             pressure_inhg: float = STD_INHG) -> SixPack:
    """Snapshot the six primary flight instruments from a `sim_model.Ownship`."""
    hdg = norm360(getattr(own, "heading_deg", 0.0) - magvar_deg)
    return SixPack(
        # the ASI reads indicated airspeed; fall back to TAS if a feed omits it
        airspeed_kt=getattr(own, "ias_kt", None) or getattr(own, "tas_kt", 0.0),
        pitch_deg=getattr(own, "pitch_deg", 0.0),
        bank_deg=getattr(own, "bank_deg", 0.0),
        altitude_ft=getattr(own, "altitude_ft", 0.0) + altimeter_error_ft(baro_inhg, pressure_inhg),
        pressure_alt_ft=getattr(own, "altitude_ft", 0.0) + altimeter_error_ft(STD_INHG, pressure_inhg),
        vsi_fpm=getattr(own, "vs_fpm", 0.0),
        heading_deg=hdg,
        turn_rate_dps=getattr(own, "turn_rate_dps", 0.0),
        slip_skid=getattr(own, "slip_skid", 0.0),
    )
