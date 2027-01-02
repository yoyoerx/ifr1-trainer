"""sim_model.py - a minimal kinematic ownship.

Used when no X-Plane feed is present. It flies a commanded heading / altitude /
speed, or (``follow_leg``) intercepts and tracks the GPS active leg. Point-mass,
coordinated turns, first-order lags - enough to exercise ``gns530`` /
``instruments`` and to hand ``render`` something that moves.

All headings/courses are TRUE degrees; wind is meteorological (direction it
blows FROM). No vertical dynamics beyond a capped VS toward a target altitude.
"""

from __future__ import annotations

import math
from dataclasses import dataclass

import performance
from autopilot import nav_intercept_deg
from navmath import Point, angle_diff, destination, norm360, wind_triangle
from windsaloft import WindsAloftProfile, isa_temp_c

__all__ = ["Ownship", "SimModel", "tas_from_ias", "ias_from_tas", "density_ratio"]

_STD_RATE_DEG_S = 3.0
_MAX_BANK_DEG = 30.0
_ROLL_DPS_S = 1.0         # how fast the turn rate builds and dies: 3 s to standard rate, about 5 deg of bank a second
_ROLL_OUT_GAIN = 1.0      # deg/s of turn per deg to go, over the last degree
_ROLL_STEP_S = 0.1
_PITCH_FPM_S = 200.0      # how fast the climb builds and dies: 2.5 s to 500 fpm, about 0.1 g and 1 deg of pitch a second
_LEVEL_OFF_GAIN = 6.0     # fpm per ft to go
# engine out, a Cherokee 180: 80 mph indicated is the handbook's best glide; the ratio is an estimate for its short wing
GLIDE_IAS_KT = 69.5
_GLIDE_RATIO = 9.0
_GLIDE_BLEND_KT = 10.0    # the nose goes down over the last of the speed bled off on the way to the glide
_KT_FPS = 6076.115 / 3600.0
_G_FPS2 = 32.174
_ACCEL_KT_S = 2.0
_SPEED_GAIN = 0.3         # kt/s per kt to go, with a power model: the throttle comes off as the speed is reached
_THROTTLE_KT_S2 = 1.0     # and how fast it is moved
_CLIMB_PER_KT = 60.0      # fpm of climb given up per kt of speed left above the best climb speed
_CLIMB_LOSS_FPM = 5000.0  # climb given up with the speed that carburetor ice takes: an estimate, half of the power for a fifth of the speed
_MAX_VS_FPM = 1000.0
_MAX_INTERCEPT_DEG = 45.0
_INTERCEPT_GAIN_DEG_PER_NM = 12.0


def _clamp(v: float, lo: float, hi: float) -> float:
    return lo if v < lo else hi if v > hi else v


def density_ratio(altitude_ft: float, oat_c: float | None = None) -> float:
    """Air-density ratio sigma = rho / rho_sl at a pressure altitude.

    With ``oat_c`` omitted this is the plain ISA-troposphere approximation
    (valid to ~36 000 ft, floored so the airspeed conversions stay finite
    higher up) - the trainer's stand-in for a real air-data computer, there
    is no throttle / power model. When ``oat_c`` is given (e.g. from a
    :class:`windsaloft.WindsAloftProfile`), sigma is scaled by the ratio of
    ISA-standard to actual absolute temperature at that altitude - the same
    first-order correction a flight computer's true-altitude/TAS window
    applies for a non-standard day.
    """
    sigma = (1.0 - 6.8755856e-6 * max(altitude_ft, 0.0)) ** 4.2558797
    if oat_c is not None:
        t_isa_k = isa_temp_c(altitude_ft) + 273.15
        t_act_k = max(oat_c + 273.15, 1.0)
        sigma *= t_isa_k / t_act_k
    return max(sigma, 0.10)


def tas_from_ias(ias_kt: float, altitude_ft: float, oat_c: float | None = None) -> float:
    """True airspeed for an indicated airspeed at altitude (TAS = IAS / sqrt(sigma)).

    Compressibility and instrument error are ignored - fine for a light-GA
    procedures trainer (~+2%/1000 ft near sea level, more with height)."""
    return ias_kt / math.sqrt(density_ratio(altitude_ft, oat_c))


def ias_from_tas(tas_kt: float, altitude_ft: float, oat_c: float | None = None) -> float:
    """Inverse of :func:`tas_from_ias` - the indicated airspeed the ASI shows."""
    return tas_kt * math.sqrt(density_ratio(altitude_ft, oat_c))


def ground_vector(tas_kt: float, heading_deg: float, wind_from_deg: float, wind_kt: float) -> tuple[float, float]:
    """(track, groundspeed) made good on a heading in a wind."""
    hx = tas_kt * math.sin(math.radians(heading_deg))
    hy = tas_kt * math.cos(math.radians(heading_deg))
    blow = math.radians(wind_from_deg + 180.0)
    gx, gy = hx + wind_kt * math.sin(blow), hy + wind_kt * math.cos(blow)
    gs = math.hypot(gx, gy)
    return (norm360(math.degrees(math.atan2(gx, gy))) if gs > 1e-9 else heading_deg), gs


@dataclass(frozen=True, slots=True)
class Ownship:
    pos: Point
    heading_deg: float           # true
    track_deg: float             # true (heading + drift)
    gs_kt: float
    tas_kt: float
    altitude_ft: float
    vs_fpm: float = 0.0
    bank_deg: float = 0.0         # + = right wing down
    pitch_deg: float = 0.0        # + = nose up (derived from VS + TAS)
    turn_rate_dps: float = 0.0    # + = turning right
    slip_skid: float = 0.0        # inclinometer ball, -1..+1 (0 = coordinated)
    ias_kt: float = 0.0           # indicated airspeed (what the ASI shows)


def _roll_out_rate(to_go_deg: float) -> float:
    """The fastest turn (deg/s) that can still stop ``to_go_deg`` ahead: easing out over the last degree."""
    knee = _ROLL_DPS_S / _ROLL_OUT_GAIN ** 2
    if to_go_deg <= knee:
        return to_go_deg * _ROLL_OUT_GAIN
    return math.sqrt(2.0 * _ROLL_DPS_S * (to_go_deg - knee / 2.0))


class SimModel:
    def __init__(
        self,
        *,
        pos: Point,
        heading_deg: float,
        altitude_ft: float = 3000.0,
        tas_kt: float = 120.0,
        wind_from_deg: float = 0.0,
        wind_kt: float = 0.0,
        winds_aloft: WindsAloftProfile | None = None,
    ):
        self.pos = pos
        self.heading = norm360(heading_deg)
        self.altitude = float(altitude_ft)
        self.tas = float(tas_kt)
        self.wind_from = norm360(wind_from_deg)
        self.wind_kt = float(wind_kt)
        # a multi-altitude forecast (--winds-aloft / a fetched winds-aloft forecast) takes
        # over from the uniform wind_from/wind_kt above once set - see
        # windsaloft.WindsAloftProfile and _wind_solve/_step_speed below.
        self.winds_aloft = winds_aloft

        self.target_heading: float | None = None
        self.target_altitude: float | None = None
        self.target_tas: float | None = None
        self.target_ias: float | None = None     # if set, target_tas tracks it vs altitude
        self.target_vs: float | None = None      # fpm; overrides target_altitude while set
        self.target_turn_rate: float | None = None   # deg/s, + right; overrides target_heading while set
        self.bank = 0.0
        self._turn_rate = 0.0
        self.turn_rate_limit = _STD_RATE_DEG_S    # deg/s; the autopilot lowers it per mode (POH sec.4.1)

        self._track, self._gs = self._wind_solve(self.heading)

    # -- commands ---------------------------------------------------
    def set_wind(self, from_deg: float, kt: float) -> None:
        """Set the uniform wind. Cleared to this alone if a winds-aloft profile
        was active - matches the "one knob wins" convention elsewhere (e.g.
        target_tas vs target_ias)."""
        self.wind_from, self.wind_kt = norm360(from_deg), float(kt)
        self.winds_aloft = None

    def set_winds_aloft(self, profile: WindsAloftProfile | None) -> None:
        self.winds_aloft = profile

    def current_wind(self) -> tuple[float, float]:
        """(from_deg, kt) actually acting on the aircraft right now - the
        winds-aloft profile at the current altitude if one is loaded, else the
        uniform wind. What a wind readout should show."""
        return self._wind_here()

    def _wind_here(self) -> tuple[float, float]:
        """(from_deg, kt) at the current altitude - profile if set, else uniform."""
        if self.winds_aloft is not None:
            return self.winds_aloft.wind_at(self.altitude)
        return self.wind_from, self.wind_kt

    def _oat_here(self) -> float | None:
        return self.winds_aloft.temp_at(self.altitude) if self.winds_aloft is not None else None

    @property
    def oat_c(self) -> float:
        """Outside air temperature: the forecast's, or the standard atmosphere's."""
        t = self._oat_here()
        return 15.0 - 1.98 * self.altitude / 1000.0 if t is None else t

    def command(self, *, heading: float | None = None, altitude: float | None = None,
                tas: float | None = None, ias: float | None = None,
                vs: float | None = None, clear_vs: bool = False,
                turn_rate: float | None = None, turn: float | None = None) -> None:
        """``turn_rate`` limits how fast a heading is turned to; ``turn`` (deg/s, + right, 0 =
        wings level) turns with no heading in mind, until a heading is commanded."""
        if turn is not None:
            self.target_turn_rate = float(turn)
        if turn_rate is not None:
            self.turn_rate_limit = max(0.1, float(turn_rate))
        if heading is not None:
            self.target_heading = norm360(heading)
            self.target_turn_rate = None
        if altitude is not None:
            self.target_altitude = float(altitude)
        if tas is not None:                      # explicit TAS wins over the IAS hold
            self.target_tas = float(tas)
            self.target_ias = None
        if ias is not None:                      # hold an indicated airspeed instead
            self.target_ias = max(0.0, float(ias))
        if vs is not None:
            self.target_vs = float(vs)
        if clear_vs:
            self.target_vs = None

    def place(self, pos: Point, heading_deg: float, altitude_ft: float, ias_kt: float) -> None:
        """Put the airplane somewhere else, in steady level flight there."""
        self.pos, self.heading, self.altitude = pos, norm360(heading_deg), float(altitude_ft)
        self._turn_rate = self._vs_fpm = self._accel = self.bank = 0.0
        self.command(heading=heading_deg, altitude=altitude_ft, ias=ias_kt, clear_vs=True)
        self.tas = self.target_tas = tas_from_ias(self.target_ias, self.altitude, self._oat_here())
        self._track, self._gs = self._wind_solve(self.heading)

    def tas_at(self, ias_kt: float, altitude_ft: float) -> float:
        return tas_from_ias(ias_kt, altitude_ft, self.winds_aloft.temp_at(altitude_ft) if self.winds_aloft is not None else None)

    def wind_at(self, altitude_ft: float) -> tuple[float, float]:
        return self.winds_aloft.wind_at(altitude_ft) if self.winds_aloft is not None else (self.wind_from, self.wind_kt)

    def set_turning(self, dps: float) -> None:
        """Start from a turn already under way (taking over from X-Plane)."""
        self._turn_rate = _clamp(float(dps), -2 * _STD_RATE_DEG_S, 2 * _STD_RATE_DEG_S)

    def set_climbing(self, fpm: float) -> None:
        """The same for a climb or descent already under way."""
        self._vs_fpm = _clamp(float(fpm), -3000.0, 3000.0)

    @property
    def level_altitude(self) -> float:
        """The altitude it levels at if the level-off starts now."""
        return self.altitude + self._vs_fpm * abs(self._vs_fpm) / (120.0 * _PITCH_FPM_S)

    @property
    def level_heading(self) -> float:
        """The heading it comes out on if the roll-out starts now."""
        return norm360(self.heading + self._turn_rate * abs(self._turn_rate) / (2.0 * _ROLL_DPS_S))

    def follow_leg(self, nav) -> None:
        """Aim to intercept and hold the GPS active leg described by ``nav``
        (a ``gns530.NavState``). No-op if there is no valid lateral guidance."""
        if nav is None or not getattr(nav, "valid", False) or nav.dtk is None:
            return
        # same S-TEC intercept the coupled autopilot flies (POH sec.3.1.2): a 45 deg cut
        # back toward the course, rolling onto it before the CDI centres
        intercept = nav_intercept_deg(nav.xtk_nm or 0.0,
                                      getattr(nav, "cdi_scale_nm", None), self._gs)
        wind_from, wind_kt = self._wind_here()
        wind_hdg, _, _ = wind_triangle(self.tas, nav.dtk, wind_from, wind_kt)
        self.target_heading = norm360(wind_hdg + intercept)
        self.target_turn_rate = None

    # -- integration ---------------------------------------------
    engine_out = False
    power = 1.0               # what is left of the airspeed flown for, with the engine not giving all of its power
    has_power_model = False       # the n7153w panel's Cherokee (`performance`); other panels hold any speed in any climb
    _accel = 0.0                  # kt/s

    def stop_engine(self) -> None:
        """Slow to the best glide speed in level flight, then glide; commanded altitudes and speeds wait."""
        if self.target_tas is None and self.target_ias is None:
            self.target_tas = self.tas                 # what to go back to
        self.engine_out = True

    def start_engine(self) -> None:
        """Level off from here and pick up the speed flown before."""
        self.engine_out = False
        self.command(altitude=self.level_altitude, clear_vs=True)

    def step(self, dt_s: float) -> Ownship:
        self._step_heading(dt_s)
        self._step_speed(dt_s)
        self._step_altitude(dt_s)
        self._track, self._gs = self._wind_solve(self.heading)
        if self._gs > 0.0:
            self.pos = destination(self.pos, self._track, self._gs * dt_s / 3600.0)
        return self.state

    @property
    def state(self) -> Ownship:
        tas = max(self.tas, 1.0)
        ias = ias_from_tas(self.tas, self.altitude, self._oat_here())
        pitch = math.degrees(math.atan2(self._vs_fpm / 60.0, tas * 6076.115 / 3600.0))
        if self.has_power_model:
            pitch += performance.pitch_from_speed(ias)
        return Ownship(
            pos=self.pos,
            heading_deg=self.heading,
            track_deg=self._track,
            gs_kt=self._gs,
            tas_kt=self.tas,
            altitude_ft=self.altitude,
            vs_fpm=self._vs_fpm,
            bank_deg=self.bank,
            pitch_deg=pitch,
            turn_rate_dps=self._turn_rate,
            slip_skid=0.0,          # the model always flies coordinated
            ias_kt=ias,
        )

    # -- internals ----------------------------------------------
    def _step_heading(self, dt: float) -> None:
        """Roll into the turn, hold the rate, and start rolling out early enough to
        stop on the target heading (or on the commanded rate, for a turn by rate)."""
        n = max(1, math.ceil(dt / _ROLL_STEP_S - 1e-9))
        h = dt / n
        for _ in range(n if dt > 0 else 0):            # short steps, so a long dt cannot overshoot
            err = None
            if self.target_turn_rate is not None:
                want = self.target_turn_rate
            elif self.target_heading is None:
                want = 0.0
            else:
                err = angle_diff(self.target_heading, self.heading)      # + = target is CW
                want = math.copysign(min(self.turn_rate_limit, _roll_out_rate(abs(err))), err)
            rate = self._turn_rate + _clamp(want - self._turn_rate, -_ROLL_DPS_S * h, _ROLL_DPS_S * h)
            self.heading = norm360(self.heading + (self._turn_rate + rate) / 2.0 * h)
            self._turn_rate = rate
            if err is not None and abs(err) < 0.02 and abs(rate) < 0.05:
                self.heading, self._turn_rate = self.target_heading, 0.0
        # the bank that turns at this rate at this speed, without slipping
        self.bank = _clamp(math.degrees(math.atan(math.radians(self._turn_rate) * self.tas * _KT_FPS / _G_FPS2)),
                           -_MAX_BANK_DEG, _MAX_BANK_DEG)

    def _step_speed(self, dt: float) -> None:
        # a held IAS set-point drives TAS as a function of the current altitude,
        # so a constant-IAS climb reads an increasing TAS / GS
        if self.target_ias is not None:
            self.target_tas = tas_from_ias(self.target_ias, self.altitude, self._oat_here())
        target = tas_from_ias(GLIDE_IAS_KT, self.altitude, self._oat_here()) if self.engine_out else self.target_tas
        if target is None:
            return
        if not self.engine_out:
            target *= self.power
        if self.has_power_model and not self.engine_out:
            self._step_power(target, dt)
            return
        d = _clamp(target - self.tas, -_ACCEL_KT_S * dt, _ACCEL_KT_S * dt)
        self._accel = d / dt if dt > 0 else 0.0
        self.tas = max(0.0, self.tas + d)

    def _step_power(self, target: float, dt: float) -> None:
        """Toward the target speed with the thrust there is: a climb steeper than full throttle can hold costs speed, a
        descent steeper than idle can hold adds it."""
        n = max(1, math.ceil(dt / _ROLL_STEP_S - 1e-9))
        h = dt / n
        for _ in range(n if dt > 0 else 0):
            lo, hi = performance.accel_limits(self.tas, self._sigma, self._vs_fpm, self.bank)
            want = _clamp((target - self.tas) * _SPEED_GAIN, -_ACCEL_KT_S, _ACCEL_KT_S)
            want = self._accel + _clamp(want - self._accel, -_THROTTLE_KT_S2 * h, _THROTTLE_KT_S2 * h)
            self._accel = _clamp(want, lo, max(lo, hi))
            self.tas = max(0.0, self.tas + self._accel * h)

    @property
    def _sigma(self) -> float:
        return density_ratio(self.altitude, self._oat_here())

    @property
    def rpm(self) -> float:
        """The tachometer, with the power model and the engine running."""
        return performance.rpm(self.tas, self._sigma, self._vs_fpm, self._accel, self.bank)

    @property
    def engine_power(self) -> float:
        """The share of full rated power in use, 0 to 1, with the power model and the engine running."""
        return performance.power(self.rpm, self.tas, self._sigma)

    def _climb_limit(self) -> float:
        """The pilot lowers the nose rather than climb slower than the best climb speed (or the speed asked for, if less)."""
        floor = tas_from_ias(performance.VY_IAS_KT, self.altitude, self._oat_here())
        if self.target_tas is not None:
            floor = min(floor, self.target_tas)
        return performance.climb_at_full_throttle(self.tas, self._sigma, self.bank) + _CLIMB_PER_KT * (self.tas - floor) \
            - _CLIMB_LOSS_FPM * (1.0 - self.power)

    def _step_altitude(self, dt: float) -> None:
        """Pitch into the climb or descent, hold it, and ease out of it onto the altitude."""
        n = max(1, math.ceil(dt / _ROLL_STEP_S - 1e-9))
        h = dt / n
        for _ in range(n if dt > 0 else 0):
            err = None
            if self.engine_out:
                fast = self.tas - tas_from_ias(GLIDE_IAS_KT, self.altitude, self._oat_here())
                want = -self.tas * _KT_FPS * 60.0 / _GLIDE_RATIO * (1.0 - _clamp(fast / _GLIDE_BLEND_KT, 0.0, 1.0))
            elif self.target_vs is not None:            # vertical-speed hold (autopilot VS / GS mode) wins
                want = _clamp(self.target_vs, -3000.0, 3000.0)
            elif self.target_altitude is None:
                want = 0.0
            else:
                err = self.target_altitude - self.altitude
                # eases out over the last 170 ft or so, and never faster than the pitch can take out
                want = math.copysign(min(_MAX_VS_FPM, abs(err) * _LEVEL_OFF_GAIN,
                                         math.sqrt(120.0 * _PITCH_FPM_S * abs(err))), err)
            if self.has_power_model and not self.engine_out and want > 0.0:
                want = min(want, max(0.0, self._climb_limit()))
            vs = self._vs_fpm + _clamp(want - self._vs_fpm, -_PITCH_FPM_S * h, _PITCH_FPM_S * h)
            self.altitude += (self._vs_fpm + vs) / 2.0 * h / 60.0
            self._vs_fpm = vs
            if err is not None and abs(self.target_altitude - self.altitude) < 0.5 and abs(vs) < 20.0:
                self.altitude, self._vs_fpm = self.target_altitude, 0.0

    def _wind_solve(self, heading: float) -> tuple[float, float]:
        """Ground track & speed for an air vector flown at ``heading``, using
        the winds-aloft profile at the current altitude if one is set."""
        return ground_vector(self.tas, heading, *self._wind_here())

    _vs_fpm = 0.0
