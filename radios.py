"""radios.py - the COM / NAV radio stack and transponder.

Pure state: no I/O, no db held. `NavReceiver.resolve(db, pos)` is called each
loop (cheap, cached on frequency) to bind the active NAV frequency to a VOR or
localizer in the nav database, and - for a localizer - to pair it with a runway
so we get a front-course and a glideslope reference.

Frequencies are MHz floats. Tuning is split the way a real radio's dual knob
works: the outer knob steps the MHz digits (wrapping within the band), the inner
knob steps the kHz digits (wrapping within 1 MHz).
"""

from __future__ import annotations

from dataclasses import dataclass, field

from navmath import Point, angle_diff, great_circle_nm, initial_bearing, norm360

__all__ = ["AudioPanel", "ComRadio", "NavReceiver", "Transponder", "RadioStack",
           "MORSE_CODE", "morse_pattern", "morse_is_keyed", "ident_segments", "ident_slot", "station_clock"]

COM_MIN, COM_MAX, COM_STEP_KHZ = 118.0, 136.990, 25
NAV_MIN, NAV_MAX, NAV_STEP_KHZ = 108.0, 117.950, 50
_XPDR_MODES = ("OFF", "SBY", "ON", "ALT", "GND")

_LOC_RANGE_NM = 25.0           # localizer beam usable range
_LOC_CONE_DEG = 35.0          # ... within this of the runway centreline (either end)

# FAA standard VOR/DME service volumes by facility class (AIM 1-1-8). The class
# is the 3rd char of the ARINC 424 facility field (T terminal / L low / H high);
# a High VOR is a stacked set of cylinders keyed on altitude.
_SSV_TERMINAL_NM = 25.0
_SAME_AIRPORT_NM = 5.0        # two localizers closer than this belong to one airport
_OPPOSED_DEG = 150.0          # ... and serve opposite landing directions if their courses differ by more
_OVERHEAD_NM = 2.0            # passing over the antenna, where the beam is too narrow to stay in
_SSV_LOW_NM = 40.0
_SSV_HIGH = (                  # (min_alt_ft, radius_nm), highest floor first
    (45000, 100.0),
    (18000, 130.0),
    (14500, 100.0),
    (0, 40.0),
)
_RESOLVE_MOVE_NM = 0.5         # re-scan once the aircraft has moved this far ...
_RESOLVE_ALT_FT = 500.0       # ... or changed altitude this much
_SSV_HYSTERESIS = 1.15        # keep a locked station out to this * its SSV radius


def _navaid_range_nm(nav, ac_alt_ft: float) -> float:
    """Usable radius of a VOR/DME for the aircraft's altitude: the smaller of
    the facility's service volume and radio line of sight."""
    cls = getattr(nav, "nav_class", "") or ""
    r = cls[2] if len(cls) > 2 else ""
    if r == "T":
        ssv = _SSV_TERMINAL_NM
    elif r == "H":
        ssv = next(rad for floor, rad in _SSV_HIGH if ac_alt_ft >= floor)
    else:                                   # L, or an unspecified enroute VOR
        ssv = _SSV_LOW_NM
    elev = getattr(nav, "elev_ft", None) or 0
    los = 1.23 * (max(ac_alt_ft, 0.0) ** 0.5 + max(float(elev), 0.0) ** 0.5)
    return min(ssv, los)


def _round_khz(mhz: float) -> float:
    return round(mhz * 1000.0) / 1000.0


def _tune(mhz: float, lo: float, hi: float, *, mhz_delta: int = 0, khz_delta_steps: int = 0,
          step_khz: int = 25) -> float:
    """Step the MHz part and the kHz part independently, each wrapping in place."""
    mhz = _round_khz(mhz)
    whole = int(mhz)                       # truncate - never round the MHz digits up
    frac_khz = round((mhz - whole) * 1000.0)
    lo_w, hi_w = int(lo), int(hi)
    if mhz_delta:
        whole = lo_w + (whole - lo_w + mhz_delta) % (hi_w - lo_w + 1)
    if khz_delta_steps:
        n = 1000 // step_khz
        frac_khz = ((frac_khz // step_khz + khz_delta_steps) % n) * step_khz
    return _round_khz(whole + frac_khz / 1000.0)


@dataclass
class ComRadio:
    active_mhz: float = 118.000
    standby_mhz: float = 121.500

    def swap(self) -> None:
        self.active_mhz, self.standby_mhz = self.standby_mhz, self.active_mhz

    def set_emergency(self) -> None:
        """COM flip-flop held: 121.500 MHz active, previous active -> standby
        (GNS 530 Pilot's Guide sec.1.2)."""
        if self.active_mhz != 121.500:
            self.standby_mhz = self.active_mhz
        self.active_mhz = 121.500

    def tune(self, *, mhz: int = 0, khz: int = 0) -> None:
        self.standby_mhz = _tune(self.standby_mhz, COM_MIN, COM_MAX,
                                 mhz_delta=mhz, khz_delta_steps=khz, step_khz=COM_STEP_KHZ)


@dataclass
class NavReceiver:
    active_mhz: float = 110.00
    standby_mhz: float = 108.00
    obs_deg: float = 0.0                 # selected course, magnetic

    # resolved (filled by resolve()):
    station_ident: str = ""
    station_name: str = ""
    station_pos: Point | None = None
    station_magvar: float = 0.0          # 0 for a localizer
    is_localizer: bool = False
    has_dme: bool = False
    loc_course_deg: float | None = None  # localizer front course (from the paired runway)
    gs_ref: tuple | None = None          # (threshold Point, threshold_elev_ft, gs_angle_deg)
    _resolved_freq: float | None = field(default=None, repr=False)
    _resolved_pos: Point | None = field(default=None, repr=False)
    _resolved_alt: float | None = field(default=None, repr=False)
    _resolved_prefer_ident: str = field(default="", repr=False)
    _station: object = field(default=None, repr=False)   # the bound VhfNavaid
    _last_loc: object = field(default=None, repr=False)  # localizer held while in its beam or over its antenna

    # -- tuning -----------------------------------------------------
    def swap(self) -> None:
        self.active_mhz, self.standby_mhz = self.standby_mhz, self.active_mhz
        self._resolved_freq = None
        self._resolved_pos = None

    def tune(self, *, mhz: int = 0, khz: int = 0) -> None:
        self.standby_mhz = _tune(self.standby_mhz, NAV_MIN, NAV_MAX,
                                 mhz_delta=mhz, khz_delta_steps=khz, step_khz=NAV_STEP_KHZ)

    def set_obs(self, deg: float) -> None:
        self.obs_deg = norm360(deg)

    def turn_obs(self, delta: float) -> None:
        self.obs_deg = norm360(self.obs_deg + delta)

    @property
    def tuned(self) -> bool:
        return self.station_pos is not None

    @property
    def course_deg(self) -> float:
        """The course the CDI/HSI is deviating from: the localizer front course
        if we have it, otherwise the OBS setting. (A localizer's needle is the beam itself; it
        does not move with the OBS card - only a VOR's does.)"""
        return self.loc_course_deg if self.loc_course_deg is not None else self.obs_deg

    dead: bool = False              # no power, or the receiver has failed
    gs_dead: bool = False           # the glideslope receiver alone has

    def set_dead(self, dead: bool, gs_dead: bool = False) -> None:
        if (dead, gs_dead) != (self.dead, self.gs_dead):
            self.dead, self.gs_dead = dead, gs_dead
            self._resolved_freq = None      # look again

    manual_course: bool = False     # True: the HSI card is only what the pilot sets (see `card_deg`)

    @property
    def card_deg(self) -> float:
        """The course pointer (the HSI/CDI card), for display. The autopilot flies `course_deg`.
        With `manual_course` it is always the pilot's OBS setting: S-TEC POH sec.3.3.3 has the pilot
        "Set Course Pointer to FRONT INBOUND LOC course". Otherwise it follows the beam."""
        return self.obs_deg if self.manual_course else self.course_deg

    @property
    def has_gs(self) -> bool:
        return self.gs_ref is not None

    # -- binding to nav data -------------------------------------
    def resolve(self, db, ac_pos: Point, ac_alt_ft: float = 1500.0, *,
                prefer_ident: str = "", track_deg: float | None = None) -> None:
        """Bind the active frequency to a *receivable* station, re-evaluated as
        the aircraft moves.

        * A VOR/DME is usable inside its altitude-dependent service volume
          (terminal 25, low 40, high 40/100/130 nm) and radio line of sight.
        * A localizer is directional - usable only inside its beam.

        The currently-locked station is kept (with hysteresis) until it drops
        out of range or a decisively closer co-frequency station appears, so the
        receiver does not flicker at a service-volume edge but *does* pick up a
        new emitter when you fly into its area and time out when you leave.

        ``prefer_ident``: the GNS's own expectation for the frequency it staged
        (`GpsNav.approach_ref`, e.g. "ISGC" for a loaded ILS 19L) - see F75.
        ``track_deg``: the aircraft's true track, which tells the two ends of a
        runway apart when no approach is loaded - see F93.
        """
        if self.dead:
            self._station = None
            self._bind(db, None)
            return
        f = _round_khz(self.active_mhz)
        moved = (self._resolved_pos is None
                 or great_circle_nm(ac_pos, self._resolved_pos) > _RESOLVE_MOVE_NM)
        alt_changed = (self._resolved_alt is None
                       or abs(ac_alt_ft - self._resolved_alt) > _RESOLVE_ALT_FT)
        if (f == self._resolved_freq and not moved and not alt_changed
                and prefer_ident == self._resolved_prefer_ident):
            return
        self._resolved_freq, self._resolved_pos, self._resolved_alt = f, ac_pos, ac_alt_ft
        self._resolved_prefer_ident = prefer_ident

        # Sort key: (no published course, not the GNS-expected station,
        # beam-alignment error, distance). Three things can make raw
        # nearest-distance the wrong way to pick among several same-
        # frequency candidates (F74/F75, playtest: KJFK and KIAD ILS/LOC,
        # autopilot violently swinging off course right as the CDI
        # auto-switched to VLOC near the FAF):
        #
        # 1. An airport's ILS often appears twice under the same ident+
        #    frequency - once as the real Section P·I precision-approach
        #    record (course + runway, correct), once as a plain Section D
        #    navaid-directory duplicate of the same transmitter with no
        #    course data at all. `_bind` has to guess a runway pairing from
        #    a course-less duplicate's own (not the antenna's real)
        #    position, which can resolve to the wrong runway's course
        #    entirely. A record with real course data is always preferred.
        # 2. Real airports legitimately reuse one ILS frequency between two
        #    runways whose beams point in very different directions (KJFK's
        #    109.5 serves both 22R's IJOC, course 221, and 04R's IJFK,
        #    course 44) - never simultaneously receivable in reality, because
        #    an aircraft is only ever meaningfully *on* one of the two beams
        #    at a time. `_localizer_receivable`'s cone check (same fold used
        #    here) is deliberately generous per-station (front *or* back, to
        #    admit a genuine back-course approach to *that* station), so both
        #    can pass it independently - but the aircraft's alignment with
        #    the beam it is actually flying is (almost always) far tighter
        #    than with an unrelated station's, so ranking by that error picks
        #    the right one instead of by which antenna sits a few tenths of a
        #    mile closer.
        # 3. F75 (playtest validation sweep, KIAD ILS 19L): the *most common*
        #    real-world case - one frequency shared between the two ends of
        #    the SAME runway (19L's ISGC and 01R's IIAD both on 110.1, an
        #    intentional, standard FAA setup; only one end is ever really "on
        #    the air" at a time in reality, which this trainer's static
        #    navdata doesn't model). Both stations sit almost exactly on the
        #    same physical line, so #2's alignment check can't meaningfully
        #    tell them apart - small, ordinary wind-drift noise in the
        #    aircraft's track was enough to flip which one read (very
        #    slightly) better aligned mid-approach, snapping the CDI onto the
        #    *reciprocal* course outright. Real geometry can never fully
        #    solve this (both readings are genuinely, if fleetingly, valid);
        #    what actually disambiguates it is knowing which station the GNS
        #    itself is expecting for the approach it staged this frequency
        #    for - so that always wins outright when it's a candidate.
        def _key(n, ac_pos):
            d = great_circle_nm(n.pos, ac_pos)
            not_expected = bool(prefer_ident) and n.ident != prefer_ident
            if not _is_localizer(n):
                return (False, not_expected, 0.0, d)
            brg = getattr(n, "loc_bearing_deg", None)
            if brg is None:
                return (True, not_expected, 0.0, d)
            apt = db.airport(getattr(n, "airport_ident", "") or "")
            on_course = norm360(brg + (apt.magvar_deg if apt is not None else 0.0))
            off = abs(angle_diff(initial_bearing(n.pos, ac_pos), on_course))
            align_err = min(off, 180.0 - off)
            return (False, not_expected, align_err, d)

        # F89: with the expected localizer known, another one on the same frequency at that airport is
        # the other end of the runway (or another runway) and is off the air, also where the expected
        # one is still out of range. Its antenna can be the nearer one, and was then received alone.
        expected = [n for n in db.vhf.get(prefer_ident, ()) if _is_localizer(n) and abs(n.freq_mhz - f) < 0.005]

        # F93: with none expected, the end whose approach the aircraft is on is the one on the air.
        on_freq = [n for lst in db.vhf.values() for n in lst if abs(n.freq_mhz - f) < 0.005 and _is_localizer(n)]
        held = self._last_loc
        if held is not None and not (_localizer_receivable(db, held, ac_pos)
                                     or great_circle_nm(held.pos, ac_pos) < _OVERHEAD_NM):
            self._last_loc = None                        # left the beam: nothing to hold on to
        silent = [] if expected else _silent_ends(db, on_freq, ac_pos, track_deg, self._last_loc)

        def _off_air(n) -> bool:
            if not _is_localizer(n):
                return False
            if any(n is s or (getattr(n, "loc_bearing_deg", None) is None and n.ident == s.ident
                              and great_circle_nm(n.pos, s.pos) < _SAME_AIRPORT_NM) for s in silent):
                return True
            return (n.ident != prefer_ident
                    and any(great_circle_nm(n.pos, e.pos) < _SAME_AIRPORT_NM for e in expected))

        best, best_key = None, (True, True, 0.0, 1e9)
        for lst in db.vhf.values():
            for n in lst:
                if abs(n.freq_mhz - f) >= 0.005:
                    continue
                if _off_air(n) or not _receivable(db, n, ac_pos, ac_alt_ft):
                    continue
                key = _key(n, ac_pos)
                if key < best_key:
                    best, best_key = n, key

        cur = self._station
        if (cur is not None and abs(cur.freq_mhz - f) < 0.005 and not _off_air(cur)
                and _receivable(db, cur, ac_pos, ac_alt_ft, hysteresis=True)):
            cur_key = _key(cur, ac_pos)
            # a strictly better `best` (real course data / the GNS-expected
            # station / more tightly beam-aligned than `cur`) always wins, no
            # hysteresis; otherwise stay locked to `cur` unless `best` is
            # decisively closer at the same quality
            better = best is not None and best_key[:3] < cur_key[:3]
            if not better and (best is None or best_key[3] >= cur_key[3] * 0.7):
                best, best_key = cur, cur_key

        self._station = best
        if getattr(best, "loc_bearing_deg", None) is not None:
            self._last_loc = best
        self._bind(db, best)

    def _bind(self, db, station) -> None:
        self.loc_course_deg = None
        self.gs_ref = None
        if station is None:
            self.station_ident = self.station_name = ""
            self.station_pos = None
            self.station_magvar = 0.0
            self.is_localizer = self.has_dme = False
            return
        self.station_ident = station.ident
        self.station_name = getattr(station, "name", "")
        self.station_pos = station.pos
        self.is_localizer = bool(getattr(station, "is_localizer", None)) or \
            (getattr(station, "nav_class", "") or "")[:1] == "I"
        self.has_dme = getattr(station, "has_dme", False)
        self.station_magvar = getattr(station, "magvar_deg", 0.0)
        if self.is_localizer:
            # CIFP section P·I gives the course + runway directly; fall back to
            # the geometric pairing for section-D localizers.
            brg = getattr(station, "loc_bearing_deg", None)
            apt = db.airport(getattr(station, "airport_ident", "") or "")
            rwy = (apt.runways.get(getattr(station, "runway_ident", ""))
                   if apt is not None else None)
            if brg is None or rwy is None:
                rwy, apt = _pair_runway(db, station.pos)
                brg = rwy.bearing_deg if rwy is not None else brg
            if not self.station_magvar and apt is not None:
                # loc_bearing_deg (P.I) is magnetic like any other ARINC course
                # field, but doesn't carry its own magvar - use the airport's
                # published station declination (how the course was actually
                # encoded), not a smooth WMM model, which can be off by several
                # degrees and put the CDI persistently off-centre.
                self.station_magvar = apt.magvar_deg
            if brg is not None:
                self.loc_course_deg = norm360(brg)
            if rwy is not None:
                elev = (apt.elev_ft if apt and apt.elev_ft is not None else 0)
                self.gs_ref = None if self.gs_dead else (rwy.threshold, float(elev), 3.0)


@dataclass
class Transponder:
    code: int = 1200            # four octal digits
    mode: str = "ALT"
    identing: bool = False
    cursor: int = 3             # digit under edit, 0 (MSD) .. 3 (LSD)

    def set_mode(self, mode: str) -> None:
        if mode in _XPDR_MODES:
            self.mode = mode

    def cycle_mode(self, delta: int = 1) -> None:
        self.mode = _XPDR_MODES[(_XPDR_MODES.index(self.mode) + delta) % len(_XPDR_MODES)]

    def move_cursor(self, delta: int) -> None:
        self.cursor = max(0, min(3, self.cursor + (1 if delta > 0 else -1)))

    def ident(self) -> None:
        """Flip-flop key in XPDR mode: fire the IDENT pulse."""
        self.identing = True

    def edit_digit(self, index: int, delta: int) -> None:
        """index 0..3, most-significant first; each digit is octal 0-7."""
        digs = [(self.code // 1000) % 10, (self.code // 100) % 10,
                (self.code // 10) % 10, self.code % 10]
        if not 0 <= index < 4:
            return
        digs[index] = (digs[index] + delta) % 8
        self.code = digs[0] * 1000 + digs[1] * 100 + digs[2] * 10 + digs[3]

    @property
    def squawk(self) -> str:
        return f"{self.code:04d}"


@dataclass
class KeyTuner:
    """Dials a frequency or a squawk on the keyboard: digits in, `accept` puts them in the radio.
    A frequency goes to standby, like the knobs' (swap it in as usual); a squawk is on the air at once."""
    radios: "RadioStack"
    which: str = "com1"
    digits: str = ""
    open: bool = False
    bad: bool = False               # what was typed is not a channel of this radio

    ORDER = ("com1", "com2", "nav1", "nav2", "xpdr")

    def cycle(self, step: int = 1) -> None:
        """Open on the radio used last, or go on to the next one."""
        if self.open:
            self.which = self.ORDER[(self.ORDER.index(self.which) + step) % len(self.ORDER)]
        self.open, self.digits, self.bad = True, "", False

    def close(self) -> None:
        self.open, self.digits, self.bad = False, "", False

    def type(self, digit: str) -> None:
        room = 4 if self.which == "xpdr" else 6
        if len(self.digits) < room and digit.isdigit() and not (self.which == "xpdr" and digit in "89"):
            self.digits += digit
        self.bad = False

    def backspace(self) -> None:
        self.digits, self.bad = self.digits[:-1], False

    def mhz(self) -> float | None:
        """The channel typed so far, zeros filled in, or None. The third decimal of a COM channel can be left out,
        as on a radio's display: 121.72 is 121.725."""
        if len(self.digits) < 3:
            return None
        lo, hi, step = (COM_MIN, COM_MAX, COM_STEP_KHZ) if self.which.startswith("com") else (NAV_MIN, NAV_MAX, NAV_STEP_KHZ)
        khz = int(self.digits.ljust(6, "0"))
        if len(self.digits) == 5 and khz % step and (khz + 5) % step == 0:
            khz += 5
        return khz / 1000.0 if khz % step == 0 and round(lo * 1000) <= khz <= round(hi * 1000) else None

    def accept(self) -> bool:
        """Enter: tune and close. False leaves the entry open, marked `bad`."""
        if self.which == "xpdr":
            self.bad = len(self.digits) != 4
            if not self.bad:
                self.radios.xpdr.code = int(self.digits)
        else:
            mhz = self.mhz()
            self.bad = mhz is None
            if not self.bad:
                getattr(self.radios, self.which).standby_mhz = mhz
        if self.bad:
            return False
        self.close()
        return True

    @property
    def text(self) -> str:
        """What the top bar shows, e.g. ``COM1 STBY 121.7__``."""
        if self.which == "xpdr":
            entry = f"XPDR {self.digits:_<4}"
        else:
            d = f"{self.digits:_<6}"
            entry = f"{self.which.upper()} STBY {d[:3]}.{d[3:]}"
        return entry + (" ?" if self.bad else "")


_VOL_STEP = 0.05


@dataclass
class AudioPanel:
    """Which COM the pilot talks on, which radios they hear, and how loud. Radios
    are named "com1" / "com2" / "nav1" / "nav2". `xplane_drive` passes the COM part
    on to the program that makes their sound; `ident_audio` plays the NAV idents."""
    mic: str = "com1"
    com1_on: bool = True
    com2_on: bool = True            # so that an ATIS/ASOS tuned on COM2 is heard at once
    com1_vol: float = 1.0           # 0..1
    com2_vol: float = 1.0
    nav1_on: bool = False           # as in flight: selected to identify a station, then off again
    nav2_on: bool = False
    nav1_vol: float = 0.5
    nav2_vol: float = 0.5
    powered: bool = True            # without power the pilot's headset is wired to COM1, and only that is heard
    nav1_id: bool = True            # the GNS VLOC volume knob's push: ident tone let through or not

    def select_mic(self, which: str) -> None:
        """Transmit on ``which``; as on a real panel that also selects its audio."""
        if which in ("com1", "com2"):
            self.mic = which
            setattr(self, which + "_on", True)

    def toggle(self, which: str) -> None:
        """Listen button. The radio transmitted on cannot be switched off."""
        if which != self.mic:
            setattr(self, which + "_on", not getattr(self, which + "_on"))

    def turn_volume(self, which: str, clicks: int) -> None:
        v = getattr(self, which + "_vol") + clicks * _VOL_STEP
        setattr(self, which + "_vol", round(min(1.0, max(0.0, v)), 2))

    def hears(self, which: str) -> bool:
        if not self.powered:
            return which == "com1" and self.com1_vol > 0.0
        return getattr(self, which + "_on") and getattr(self, which + "_vol") > 0.0

    def ident_level(self, which: str) -> float:
        """Loudness 0..1 of a NAV receiver's Morse ident in the pilot's headset."""
        if not self.hears(which) or not getattr(self, which + "_id", True):
            return 0.0
        return getattr(self, which + "_vol")

    def label(self, which: str) -> str:
        """Short state for a display: "MIC 100%", "80%" or "OFF"."""
        if not getattr(self, which + "_on"):
            return "OFF"
        return ("MIC " if self.mic == which else "") + f"{getattr(self, which + '_vol') * 100:.0f}%"


@dataclass
class RadioStack:
    com1: ComRadio = field(default_factory=lambda: ComRadio(118.000, 119.100))
    com2: ComRadio = field(default_factory=lambda: ComRadio(121.900, 121.700))
    nav1: NavReceiver = field(default_factory=lambda: NavReceiver(110.00, 111.60))
    nav2: NavReceiver = field(default_factory=lambda: NavReceiver(108.00, 113.20))
    xpdr: Transponder = field(default_factory=Transponder)
    audio: AudioPanel = field(default_factory=AudioPanel)

    def __post_init__(self) -> None:
        self.keys = KeyTuner(self)              # the keyboard's way to dial these radios

    def resolve(self, db, ac_pos: Point, ac_alt_ft: float = 1500.0, *,
                nav1_prefer_ident: str = "", nav2_prefer_ident: str = "",
                track_deg: float | None = None) -> None:
        self.nav1.resolve(db, ac_pos, ac_alt_ft, prefer_ident=nav1_prefer_ident, track_deg=track_deg)
        self.nav2.resolve(db, ac_pos, ac_alt_ft, prefer_ident=nav2_prefer_ident, track_deg=track_deg)


# --------------------------------------------------------------------------- #
# localizer <-> runway pairing + reception geometry
# --------------------------------------------------------------------------- #
def _is_localizer(n) -> bool:
    return getattr(n, "is_localizer", (getattr(n, "nav_class", "") or "")[:1] == "I")


def _silent_ends(db, locs, ac_pos: Point, track_deg: float | None, locked) -> list:
    """Of localizers that share a frequency for opposite landing directions at one airport, those that
    are off the air (F93). The end on the air is the one the aircraft is inbound to: on its front-course
    side, and flying toward the runway. When neither is, as when climbing out after a missed approach, the
    receiver holds the one it has until out of its beam, or else takes the one whose front-course side it is on."""
    def _front(n) -> bool:
        return abs(angle_diff(initial_bearing(n.pos, ac_pos), _course_true(db, n))) > 90.0

    def _inbound(n) -> bool:
        return _front(n) and (track_deg is None or abs(angle_diff(track_deg, _course_true(db, n))) < 90.0)

    silent = []
    locs = [n for n in locs if getattr(n, "loc_bearing_deg", None) is not None
            and great_circle_nm(n.pos, ac_pos) <= _LOC_RANGE_NM + _SAME_AIRPORT_NM]
    for i, a in enumerate(locs):
        for b in locs[i + 1:]:
            if (great_circle_nm(a.pos, b.pos) >= _SAME_AIRPORT_NM
                    or abs(angle_diff(a.loc_bearing_deg, b.loc_bearing_deg)) < _OPPOSED_DEG):
                continue
            for test in (_inbound, lambda n: n is locked, _front):
                if test(a) != test(b):
                    silent.append(b if test(a) else a)
                    break
    return silent


def _course_true(db, loc) -> float:
    """A localizer's published course (magnetic) as a true bearing."""
    apt = db.airport(getattr(loc, "airport_ident", "") or "")
    return norm360(loc.loc_bearing_deg + (apt.magvar_deg if apt is not None else 0.0))


def _receivable(db, n, ac_pos: Point, ac_alt_ft: float, *, hysteresis: bool = False) -> bool:
    """Can this navaid be received from here?  Localizer -> inside the beam;
    VOR/DME -> inside its service volume + line of sight (a locked station gets
    a ``hysteresis`` margin so it fades out rather than blinking)."""
    if _is_localizer(n):
        return _localizer_receivable(db, n, ac_pos)
    rng = _navaid_range_nm(n, ac_alt_ft)
    if hysteresis:
        rng *= _SSV_HYSTERESIS
    return great_circle_nm(n.pos, ac_pos) <= rng


def _localizer_receivable(db, loc, ac_pos: Point) -> bool:
    """True when the aircraft is inside a localizer's beam: within
    :data:`_LOC_RANGE_NM` of the antenna and within :data:`_LOC_CONE_DEG` of the
    runway centreline (front *or* back course)."""
    d = great_circle_nm(loc.pos, ac_pos)
    if d > _LOC_RANGE_NM:
        return False
    # centreline bearing (from the antenna, looking back down the approach)
    brg = getattr(loc, "loc_bearing_deg", None)
    if brg is not None:
        apt = db.airport(getattr(loc, "airport_ident", "") or "")
        on_course = norm360(brg + (apt.magvar_deg if apt is not None else 0.0))
    else:
        rwy, _apt = _pair_runway(db, loc.pos)
        if rwy is None:
            return d <= 8.0                   # no geometry - only very close in
        on_course = initial_bearing(loc.pos, rwy.threshold)
    to_ac = initial_bearing(loc.pos, ac_pos)
    off = abs(angle_diff(to_ac, on_course))
    return min(off, 180.0 - off) <= _LOC_CONE_DEG


def _pair_runway(db, loc_pos: Point, *, max_nm: float = 3.0, align_tol_deg: float = 6.0):
    """Find the runway a localizer antenna belongs to.

    The antenna sits just off the *stop* end, on the extended centreline, so the
    landing runway's magnetic bearing points from its threshold toward the
    antenna. Returns ``(Runway, Airport)`` or ``(None, None)``.
    """
    best = (None, None)
    best_d = 1e9
    for apt in db.nearest_airports(loc_pos, 4, max_nm=max_nm + 2.0):
        for rwy in apt.runways.values():
            d = great_circle_nm(rwy.threshold, loc_pos)
            if d > max_nm or d < 0.15:
                continue
            brg = initial_bearing(rwy.threshold, loc_pos)
            if abs(angle_diff(brg, rwy.bearing_deg)) <= align_tol_deg and d < best_d:
                best, best_d = (rwy, apt), d
    return best


# --------------------------------------------------------------------------- #
# VLOC Morse ident (FINDINGS D8 remainder, F81) - pure timing. `ident_audio.py`
# plays it and render.py lights a small dot beside the ident text in sync.
# --------------------------------------------------------------------------- #
MORSE_CODE: dict[str, str] = {
    "A": ".-", "B": "-...", "C": "-.-.", "D": "-..", "E": ".", "F": "..-.",
    "G": "--.", "H": "....", "I": "..", "J": ".---", "K": "-.-", "L": ".-..",
    "M": "--", "N": "-.", "O": "---", "P": ".--.", "Q": "--.-", "R": ".-.",
    "S": "...", "T": "-", "U": "..-", "V": "...-", "W": ".--", "X": "-..-",
    "Y": "-.--", "Z": "--..",
    "0": "-----", "1": ".----", "2": "..---", "3": "...--", "4": "....-",
    "5": ".....", "6": "-....", "7": "--...", "8": "---..", "9": "----.",
}
# U.S. National Aviation Standard for the VOR/DME/TACAN System (FAA AC 00-31A) par. 30-32, 59:
# a 1020 Hz tone; dots of 0.100-0.125 s and dashes of three dots ("approximately 7 words per
# minute"); the whole ident in 5 s or less; each 30 s split into four (or five) equal periods with
# the ident at the start of each, except that a co-located DME sends its own ident in one of them,
# during which the VOR is silent. F81 (was a 0.171 s dot, F40).
IDENT_TONE_HZ = 1020.0
IDENT_DOT_S = 0.125
_IDENT_DOT_MIN_S = 0.100
_IDENT_MAX_S = 5.0
MORSE_REPEAT_PERIOD_S = 7.5
IDENT_PERIODS = 4
_MORSE_MIN_GAP_S = 1.5       # a very long ident still gets a pause before it repeats


def morse_pattern(ident: str) -> str:
    """Space-separated dot/dash pattern, e.g. ``morse_pattern("ILS")`` ->
    ``".. .-.. ..."``. Unrecognised characters are dropped."""
    return " ".join(MORSE_CODE[c] for c in ident.strip().upper() if c in MORSE_CODE)


def _morse_timeline(pattern: str) -> list[tuple[bool, int]]:
    """Expand a dot/dash pattern into ``(keyed, unit_count)`` segments: a dot
    is 1 unit, a dash 3; a 1-unit gap separates symbols within a character, a
    3-unit gap separates characters (ARRL/ITU standard timing)."""
    segs: list[tuple[bool, int]] = []
    chars = pattern.split(" ") if pattern else []
    for ci, ch in enumerate(chars):
        for si, sym in enumerate(ch):
            segs.append((True, 1 if sym == "." else 3))
            if si < len(ch) - 1:
                segs.append((False, 1))
        if ci < len(chars) - 1:
            segs.append((False, 3))
    return segs


def ident_segments(ident: str) -> list[tuple[bool, float]]:
    """One sending of ``ident`` as ``(keyed, seconds)``. Dots shorten toward 0.100 s
    when that is what it takes to finish within the 5 s limit."""
    segs = _morse_timeline(morse_pattern(ident))
    units = sum(u for _, u in segs)
    dot = max(_IDENT_DOT_MIN_S, min(IDENT_DOT_S, _IDENT_MAX_S / units)) if units else IDENT_DOT_S
    return [(keyed, u * dot) for keyed, u in segs]


def station_clock(ident: str, t: float) -> float:
    """``t`` on the station's own keyer, so that two stations do not send in step."""
    return t + sum(ord(c) * 37 ** i for i, c in enumerate(ident)) % 300 / 10.0


def ident_slot(ident: str, t: float, has_dme: bool = False) -> tuple[int, float] | None:
    """Which sending of the ident is on at ``t``: ``(number, seconds into its period)``.
    None for no ident, and in the period that belongs to the station's DME."""
    segs = ident_segments(ident)
    if not segs:
        return None
    period = max(MORSE_REPEAT_PERIOD_S, sum(s for _, s in segs) + _MORSE_MIN_GAP_S)
    number, into = divmod(t, period)
    if has_dme and int(number) % IDENT_PERIODS == IDENT_PERIODS - 1:
        return None
    return int(number), into


def morse_is_keyed(ident: str, t: float, has_dme: bool = False) -> bool:
    """True if the ident tone is "on" at time ``t`` seconds. Pure function of
    ``t``, so the animation needs no per-receiver timer state."""
    slot = ident_slot(ident, t, has_dme)
    if slot is None:
        return False
    acc = 0.0
    for keyed, seconds in ident_segments(ident):
        acc += seconds
        if slot[1] < acc:
            return keyed
    return False
