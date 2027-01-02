"""failures.py - what can fail in flight, how it shows, and what to do about it.

Standard library only: the planner reads `FAILURES` for its tick boxes (``.id``, ``.label``, ``.group``) and the trainer's
``--failures "id,id"`` takes the same ids. `Systems` holds the switches, the battery and the gyros, starts the allowed
failures at random times, and works out what the instruments then show. No I/O and no clock: `Systems.step` is given ``dt``,
so time warp speeds a failure up with the rest of the flight.

The symptoms and remedies are from the owner's handbook of the PA-28-180 and the later Cherokee 180 handbooks, and for
the instruments from the FAA's teaching on them; docs/failures.md says which, and lists what is not simulated.
How fast things fail, and the electrical loads, are the trainer's own estimates.
"""
from __future__ import annotations

import math
import random
from dataclasses import dataclass, replace

__all__ = ["FAILURES", "IDS", "ALERT_MODES", "Failure", "Systems", "parse_ids", "parse_window"]


@dataclass(frozen=True)
class Failure:
    id: str
    label: str                        # the planner's tick box
    group: str
    sign: str                         # the checklist's title: what the pilot sees, not what has failed
    steps: tuple[str, ...]
    alert_s: float = 60.0             # with --failure-alert late: how long the pilot has to notice and act


FAILURES = (
    Failure("alternator", "Alternator failure", "Electrical", "AMMETER READS ZERO", (
        "Zero amps: the battery alone carries the load",
        "Turn off what you can spare: LIGHTS, PITOT HEAT, COM2",
        "GENERATOR and AMP breakers: reset once if popped",
        "Neither popped: MASTER off 30 s, then on (radios go dark)",
        "Still zero: keep the load down, land as soon as practical",
        "Tell ATC before the radios fade. If they do: squawk 7600 first")),
    Failure("vacuum", "Vacuum pump failure", "Instruments", "ATTITUDE AND HEADING DISAGREE WITH THE REST", (
        "Vacuum below 4.5 in: the two vacuum gyros are running down",
        "Disbelieve the attitude indicator and the heading indicator",
        "Bank: turn coordinator. Pitch: altimeter, airspeed, VSI",
        "Heading: magnetic compass, with timed standard-rate turns",
        "Tell ATC, ask for no-gyro vectors or better weather"), 120.0),
    Failure("attitude", "Attitude indicator failure", "Instruments", "ONLY THE ATTITUDE INDICATOR DISAGREES", (
        "Wings level? Ask the turn coordinator and the compass",
        "Vacuum gauge normal and heading good: it is this gyro alone",
        "Disbelieve it, and cover it up if you can",
        "Bank: turn coordinator and heading indicator",
        "Pitch: altimeter, airspeed, VSI. Small, slow corrections",
        "Tell ATC, ask for better weather or a simple approach"), 90.0),
    Failure("pitot", "Blocked pitot tube (ice)", "Instruments", "AIRSPEED MAKES NO SENSE", (
        "PITOT HEAT on; it takes about a minute",
        "Hold a known power and attitude, do not chase the needle",
        "Falls to zero: the tube is blocked and its drain is open",
        "Rises in a climb, falls in a descent: both are blocked",
        "Altimeter and VSI still work")),
    Failure("static", "Blocked static port", "Instruments", "ALTIMETER STUCK, VSI AT ZERO", (
        "ALTERNATE STATIC open",
        "Until then airspeed reads low above the altitude where it",
        "  blocked, and high below it: a trap in a descent",
        "With cabin air, altitude and airspeed read a little high"), 90.0),
    Failure("carb_ice", "Carburetor ice", "Engine", "RPM DROPS, THEN ROUGHNESS", (
        "CARB HEAT full on; partial heat can be worse than none",
        "Expect rpm to drop a bit more and the roughness to rise",
        "Leave it on until rpm recovers, then off and compare",
        "No change after a minute: heat off, check mixture, boost",
        "  pump, other tank, magnetos"), 240.0),
    Failure("fuel_pump", "Engine-driven fuel pump failure", "Engine", "FUEL PRESSURE READS ZERO", (
        "BOOST PUMP on, and leave it on",
        "Fuel selector on a tank with fuel",
        "Engine stopped: hold 80 mph, it restarts within seconds",
        "Land as soon as practical and have it checked"), 20.0),
    Failure("oil", "Oil pressure loss", "Engine", "OIL PRESSURE LOW", (
        "Look at the oil temperature",
        "Rising: the oil is going, the engine will stop. Go to the",
        "  nearest airport and stay high",
        "Normal: perhaps only the gauge. Land as soon as possible",
        "  all the same",
        "Leave the power alone, be ready for a forced landing")),
    Failure("gps", "GPS signal loss", "Navigation", "INTEG: NO GPS POSITION", (
        "GPS guidance is gone: needle flagged, no map position",
        "CDI key to VLOC, tune and identify a VOR or localizer",
        "Do not start or continue a GPS approach",
        "Inside the final approach fix: go missed",
        "Tell ATC; ask for vectors")),
    Failure("nav1", "NAV1 receiver failure", "Navigation", "NAV FLAG ON A GOOD FREQUENCY", (
        "Check the frequency, the ident and the distance",
        "CDI key to GPS and navigate with that, or use NAV2",
        "On a localizer: go missed, ask for a GPS approach",
        "Tell ATC")),
    Failure("glideslope", "Glideslope failure", "Navigation", "GS FLAG ON THE ILS", (
        "Do not follow the glideslope needle",
        "Localizer still good: fly the localizer approach, with its",
        "  own minimums and step-down altitudes, and time it",
        "Not briefed for that: go missed",
        "Tell ATC")),
)
IDS = tuple(f.id for f in FAILURES)
_BY_ID = {f.id: f for f in FAILURES}
ALERT_MODES = ("now", "late", "never")

# (id, label) in the order of their number keys in the SWITCHES window
SWITCHES = (("master", "MASTER"), ("lights", "LIGHTS"), ("pitot_heat", "PITOT HEAT"), ("com2", "COM2"), ("boost_pump", "BOOST PUMP"),
            ("carb_heat", "CARB HEAT"), ("alt_static", "ALTERNATE STATIC"), ("breakers", "RESET BREAKERS"))

# an airplane without an alternate static source, such as N7153W: the VSI's glass is the way in for the cabin air
_GLASS_SWITCH = ("vsi_glass", "BREAK VSI GLASS")
_GLASS_FIRST, _GLASS_LAST = "No alternate static source: BREAK VSI GLASS", "With its glass broken the VSI is no use, disbelieve it"

# electrical: amps at 14 volts, and the lowest voltage each thing still works at (the Garmin radios need 11 V)
_AMPS = {"instruments": 2.0, "audio": 0.5, "gns": 3.5, "com2": 0.6, "xpdr": 1.5, "lights": 9.0, "pitot_heat": 9.0, "boost_pump": 2.0}
_MIN_VOLTS = {"gns": 11.0, "xpdr": 10.9, "ap": 10.8, "com2": 10.5, "turn": 10.2, "gauges": 10.0}
_BATTERY_AH = 20.0                    # about 40 minutes with everything on (FAA-H-8083-15B p. 11-5)
_CHARGE_AMPS = 2.0                    # into a full battery, in flight
_RELAY_RESET_S = 30.0                 # the overvoltage relay lets go after this long with the master off
_READ_S = 2.0                         # paging past a checklist is not reading it
_SHED_AMPS = 9.0                      # a load this small counts as shed
# gyros
_VACUUM_IN = 5.0
_GYRO_RUNDOWN_S = 240.0
_DG_DRIFT_DPS = 0.8
_AI_SAG_S = 90.0                      # a seized attitude gyro: stuck at first, then it sinks to one side
_AI_SPIN_UP_S, _AI_SPIN_DPS = 6.0, 110.0
# pitot-static
_P0, _RHO0, _KT_FPS = 2116.2, 0.0023769, 1.68781
_CABIN_STATIC_FT, _CABIN_STATIC_KT = 50.0, 3.0
# engine
_ICE_S, _MELT_S = 600.0, 60.0         # carburetor ice: to a stopped engine, and with full heat to none
_STARVE_S, _REFILL_S = 6.0, 5.0
OIL_PSI, BOOST_PSI = 72.0, 3.5


def parse_ids(text) -> tuple[str, ...]:
    """``"alternator, vacuum"`` (or a list from a settings file) as ids. Unknown ones are reported and left out."""
    parts = text.replace(",", " ").split() if isinstance(text, str) else [str(x) for x in (text or ())]
    out = []
    for p in (x.strip().lower().replace("-", "_") for x in parts):
        if p not in _BY_ID:
            print(f"note: no failure called {p!r}; there are: {', '.join(IDS)}")
        elif p not in out:
            out.append(p)
    return tuple(out)


def parse_window(text) -> tuple[float, float]:
    """``"5-45"`` as minutes of flight; one number is that exact minute."""
    try:
        parts = [float(x) for x in str(text).split("-")]
        lo, hi = (parts * 2)[:2] if len(parts) == 1 else parts
    except ValueError:
        raise ValueError(f"failure_window must look like 5-45, not {text!r}") from None
    if not 0.0 <= lo <= hi or not math.isfinite(hi):
        raise ValueError(f"failure_window must go up from 0 or more, not {text!r}")
    return lo, hi


def _static_psf(pressure_alt_ft: float) -> float:
    return _P0 * max(1e-3, 1.0 - 6.8756e-6 * pressure_alt_ft) ** 5.2559


def _ram_psf(ias_kt: float) -> float:
    return 0.5 * _RHO0 * (ias_kt * _KT_FPS) ** 2


def _ias_kt(ram_psf: float) -> float:
    return math.sqrt(max(0.0, ram_psf) * 2.0 / _RHO0) / _KT_FPS


def _toward(x: float, target: float, step: float) -> float:
    return min(target, x + step) if x < target else max(target, x - step)


class Systems:
    """The airplane's switches and what has failed. With nothing failed and nothing switched it changes nothing."""

    def __init__(self, allowed=(), count: int = 1, window=(5.0, 45.0), alert: str = "late", rng=None, alt_static: bool = True):
        self.rng = rng or random.Random()
        self.alert_mode = alert
        self.has_alt_static = alt_static
        picked = self.rng.sample(list(allowed), min(max(0, int(count)), len(allowed)))
        # id -> second of flight it starts at
        self.due = {i: 60.0 * self.rng.uniform(*window) for i in picked}
        self.air_s = 0.0
        self.began: dict[str, float] = {}         # id -> air_s
        self.acted: dict[str, float] = {}         # id -> air_s of the right action
        self.named: set[str] = set()              # the trainer has told the pilot
        self.read: set[str] = set()               # its checklist has been open for a moment since it failed
        self._page_s = 0.0
        self.variant: dict[str, str] = {}
        self.switch = {"master": True, "lights": True, "pitot_heat": False, "com2": True, "boost_pump": False,
                       "carb_heat": False, "alt_static": False, "vsi_glass": False}
        self.breakers_out: set[str] = set()       # "gen" (60 A output), "amp" (5 A field); the panel's buttons reset them
        self.window_open = False
        self.page: int | None = None              # the checklist that is open, an index into FAILURES
        # electrical
        self.charge = 1.0
        self.xpdr_on = True
        self._alt_dead = self._relay_open = False
        self._master_off_s = 0.0
        self._short_s: float | None = None        # until a shorted circuit pops its breaker again
        # gyros
        self.vacuum_in = _VACUUM_IN
        self.gyro = 1.0                           # rotor speed of the attitude and heading gyros
        self.dg_offset = 0.0
        self._tumble = (self.rng.choice((-1, 1)), self.rng.choice((-1, 1)))
        self._ai_s = 0.0                          # since the attitude indicator alone failed
        self._ai_turned = 0.0                     # degrees it has spun
        self._ai_held: tuple[float, float] | None = None    # bank and pitch it showed when it failed
        # pitot-static
        self._pitot = 0.0                         # blocked, 0..1
        self._ram_held: float | None = None       # total pressure shut in with the drain blocked too
        self._static_held: float | None = None    # pressure altitude shut in
        # engine
        self.ice = 0.0
        self.engine_ok = True
        self._dry_s = self._wet_s = 0.0
        self.oil_psi, self.oil_hot = OIL_PSI, 0.0
        self._oil_stop_s = 60.0 * self.rng.uniform(12.0, 20.0)

    # -- asking ----------------------------------------------------------
    def active(self, fid: str) -> bool:
        return fid in self.began

    @property
    def alternator_on(self) -> bool:
        return self.switch["master"] and not (self.breakers_out or self._alt_dead or self._relay_open)

    @property
    def load_amps(self) -> float:
        on = {"lights": self.switch["lights"], "pitot_heat": self.switch["pitot_heat"], "boost_pump": self.switch["boost_pump"],
              "com2": self.switch["com2"], "xpdr": self.xpdr_on}
        return sum(a for k, a in _AMPS.items() if on.get(k, True))

    @property
    def amps(self) -> float:
        """The ammeter. It shows the alternator's load, not the battery's: zero means no output."""
        return self.load_amps + _CHARGE_AMPS + 15.0 * (1.0 - self.charge) if self.alternator_on else 0.0

    @property
    def volts(self) -> float:
        if not self.switch["master"]:
            return 0.0
        if self.alternator_on:
            return 14.0
        return 10.0 + 2.5 * self.charge if self.charge > 0.0 else 0.0

    def powered(self, what: str) -> bool:
        return self.volts >= _MIN_VOLTS[what] and self.switch.get(what, True)

    @property
    def power_factor(self) -> float:
        """What is left of the airspeed with the power carburetor ice and carburetor heat take."""
        return 1.0 - 0.22 * self.ice - (0.03 if self.switch["carb_heat"] else 0.0)

    def rpm_change(self, t: float) -> float:
        rough = max(0.0, self.ice - 0.3) * (1.5 if self.switch["carb_heat"] else 1.0)
        return -250.0 * self.ice - (75.0 if self.switch["carb_heat"] else 0.0) + 90.0 * rough * math.sin(t * 9.0) * math.sin(t * 2.3)

    def fuel_psi(self, pump_psi: float) -> float:
        """``pump_psi``: with both pumps good, 0 with an empty tank."""
        if pump_psi <= 0.0 or not self.active("fuel_pump"):
            return pump_psi
        return BOOST_PSI if self._boost else 0.0

    @property
    def _boost(self) -> bool:
        return self.switch["boost_pump"] and self.volts >= _MIN_VOLTS["gauges"]

    def handled(self, fid: str) -> bool:
        """The remedy is in place, as far as the airplane has a switch for it."""
        if fid == "alternator":
            return self.alternator_on or (self.load_amps <= _SHED_AMPS and fid in self.read)
        if fid == "pitot":
            return self._pitot <= 0.0 or self.switch["pitot_heat"]
        if fid == "carb_ice":
            return self.ice <= 0.0 or self.switch["carb_heat"]
        if fid == "static":
            return self.switch["alt_static"] or self.switch["vsi_glass"]
        if fid == "fuel_pump":
            return self.switch["boost_pump"]
        return fid in self.read

    @property
    def banner(self) -> str:
        """For the top bar: a failure the trainer has named and the pilot has not yet dealt with."""
        todo = [i for i in self.began if i in self.named and i not in self.acted]
        return f"FAILED: {_BY_ID[todo[0]].label.upper()} ( / )" if todo else ""

    @property
    def switches(self) -> tuple[tuple[str, str], ...]:
        """`SWITCHES`, as this airplane has them."""
        return SWITCHES if self.has_alt_static else tuple(_GLASS_SWITCH if x[0] == "alt_static" else x for x in SWITCHES)

    def steps(self, page: int) -> tuple[str, ...]:
        """A checklist's lines, for this airplane."""
        f = FAILURES[page]
        return (_GLASS_FIRST, *f.steps[1:], _GLASS_LAST) if f.id == "static" and not self.has_alt_static else f.steps

    # -- the pilot's hands ------------------------------------------------
    def press(self, name: str) -> None:
        if name == "breakers":
            self.breakers_out.clear()
        elif name == "vsi_glass":                 # no way back
            self.switch[name] = True
        elif name in self.switch:
            self.switch[name] = not self.switch[name]

    def open_window(self) -> None:
        self.window_open = not self.window_open
        todo = [i for i in self.began if i in self.named and i not in self.acted]
        if self.window_open:
            self.open_page(IDS.index(todo[0]) if todo else None)

    def open_page(self, page: int | None) -> None:
        """A checklist, or None for the list of them."""
        self.page, self._page_s = page, 0.0

    def turn_page(self, step: int) -> None:
        self.open_page((0 if step > 0 else len(FAILURES) - 1) if self.page is None else (self.page + step) % len(FAILURES))

    # -- time ---------------------------------------------------------------
    def step(self, dt: float, ias_kt: float = 100.0, pressure_alt_ft: float = 0.0, xpdr_on: bool = True) -> None:
        self.xpdr_on = xpdr_on
        if ias_kt >= 40.0:                        # parked or taxiing behind X-Plane does not count
            self.air_s += dt
        for fid in [i for i, at in self.due.items() if self.air_s >= at]:
            if (fid == "pitot" and self.switch["pitot_heat"]) or (fid == "carb_ice" and self.switch["carb_heat"]):
                continue                          # prevented, for as long as the heat is on
            del self.due[fid]
            self.begin(fid, ias_kt, pressure_alt_ft)
        self._step_electrical(dt)
        self._step_gyros(dt)
        self._step_pitot(dt, ias_kt, pressure_alt_ft)
        self._step_engine(dt)
        if self.window_open and self.page is not None:
            self._page_s += dt
            if self._page_s >= _READ_S and self.active(IDS[self.page]):
                self.read.add(IDS[self.page])
        for fid, at in self.began.items():
            if fid not in self.acted and self.handled(fid):
                self.acted[fid] = self.air_s
            late = _BY_ID[fid].alert_s if self.alert_mode == "late" else 0.0
            if self.alert_mode != "never" and self.air_s - at >= late:
                self.named.add(fid)

    def begin(self, fid: str, ias_kt: float = 100.0, pressure_alt_ft: float = 0.0) -> None:
        """Fail it now. Which way it fails is drawn here, so that the checklist has to be worked through."""
        self.began[fid] = self.air_s
        if fid == "alternator":
            how = self.variant[fid] = self.rng.choice(("field", "output", "relay", "short", "dead"))
            if how in ("field", "output", "short"):
                self.breakers_out.add("amp" if how == "field" else "gen")
            self._relay_open, self._alt_dead = how == "relay", how == "dead"
        elif fid == "attitude":
            self.variant[fid] = self.rng.choice(("dead", "spinning"))
        elif fid == "pitot":
            self.variant[fid] = self.rng.choice(("drain open", "drain blocked"))
            self._pitot = 0.01
            if self.variant[fid] == "drain blocked":
                self._ram_held = _static_psf(pressure_alt_ft) + _ram_psf(ias_kt)
        elif fid == "static":
            self._static_held = pressure_alt_ft
        elif fid == "oil":
            self.variant[fid] = self.rng.choice(("leak", "leak", "gauge"))
        elif fid == "carb_ice":
            self.ice = max(self.ice, 0.02)

    def _step_electrical(self, dt: float) -> None:
        if self.switch["master"]:
            self._master_off_s = 0.0
        else:
            self._master_off_s += dt
            if self._master_off_s >= _RELAY_RESET_S:
                self._relay_open = False
        if self.variant.get("alternator") == "short" and "gen" not in self.breakers_out:
            if self._short_s is None:
                self._short_s = self.rng.uniform(15.0, 40.0)
            self._short_s -= dt
            if self._short_s <= 0.0:
                self.breakers_out.add("gen")
                self._short_s = None
        if self.alternator_on:
            self.charge = min(1.0, self.charge + (_CHARGE_AMPS + 15.0 * (1.0 - self.charge)) * dt / 3600.0 / _BATTERY_AH)
        elif self.volts > 0.0:
            self.charge = max(0.0, self.charge - self.load_amps * dt / 3600.0 / _BATTERY_AH)

    def _step_gyros(self, dt: float) -> None:
        if self.active("attitude"):
            self._ai_s += dt
            if self.variant["attitude"] == "spinning":      # never at an even speed
                rate = min(1.0, self._ai_s / _AI_SPIN_UP_S) * _AI_SPIN_DPS * (1.0 + 0.5 * math.sin(0.7 * self._ai_s))
                self._ai_turned = (self._ai_turned + self._tumble[0] * rate * dt) % 360.0
        if not self.active("vacuum"):
            return
        self.vacuum_in = _toward(self.vacuum_in, 0.0, _VACUUM_IN * dt / 20.0)
        if self.vacuum_in < 4.0:
            self.gyro *= math.exp(-dt / _GYRO_RUNDOWN_S)
        self.dg_offset = (self.dg_offset + self._tumble[0] * (1.0 - self.gyro) * _DG_DRIFT_DPS * dt + 180.0) % 360.0 - 180.0

    def _step_pitot(self, dt: float, ias_kt: float, pressure_alt_ft: float) -> None:
        if not self.active("pitot"):
            return
        if self.switch["pitot_heat"] and self.volts >= _MIN_VOLTS["gauges"]:
            self._pitot = _toward(self._pitot, 0.0, dt / 45.0)
        elif self._pitot > 0.0:                   # once melted it stays clear
            self._pitot = _toward(self._pitot, 1.0, dt / 15.0)

    def _step_engine(self, dt: float) -> None:
        if self.ice > 0.0:
            self.ice = _toward(self.ice, *((0.0, dt / _MELT_S) if self.switch["carb_heat"] else (1.0, dt / _ICE_S)))
        dry = self.active("fuel_pump") and not self._boost
        self._dry_s = self._dry_s + dt if dry else 0.0
        if self.active("oil"):
            self.oil_psi = _toward(self.oil_psi, 0.0, OIL_PSI * dt / 150.0)
            if self.variant["oil"] == "leak":
                self.oil_hot = _toward(self.oil_hot, 1.0, dt / 420.0)
        seized = self.variant.get("oil") == "leak" and self.air_s - self.began["oil"] >= self._oil_stop_s
        stop = seized or self.ice >= 1.0 or self._dry_s >= _STARVE_S
        # once stopped it needs what it lacked for a few seconds
        self._wet_s = 0.0 if stop or dry or self.ice > 0.7 else self._wet_s + dt
        self.engine_ok = not stop and (self.engine_ok or self._wet_s >= _REFILL_S)

    # -- what the instruments show ------------------------------------------
    def indicate(self, sp):
        """An `instruments.SixPack` as the failed systems show it. The wet compass and the ball need nothing."""
        new: dict[str, float] = {}
        static_ft, ias = sp.pressure_alt_ft, sp.airspeed_kt
        glass = self.switch["vsi_glass"]
        if self.switch["alt_static"] or (glass and self._static_held is not None):
            static_ft += _CABIN_STATIC_FT
            ias += _CABIN_STATIC_KT if ias > 30.0 else 0.0
        elif self._static_held is not None:
            static_ft = self._static_held
            new["vsi_fpm"] = 0.0
            ias = _ias_kt(_static_psf(sp.pressure_alt_ft) + _ram_psf(ias) - _static_psf(static_ft))
        if glass:                                 # its case fills at once and its capsule through the leak: the wrong way round
            new["vsi_fpm"] = -sp.vsi_fpm if self._static_held is not None else 0.0
        if self._pitot > 0.0:
            if self._ram_held is None:
                ias *= 1.0 - self._pitot
            else:
                ias += (_ias_kt(self._ram_held - _static_psf(static_ft)) - ias) * self._pitot
        if static_ft != sp.pressure_alt_ft:
            new["altitude_ft"] = sp.altitude_ft + static_ft - sp.pressure_alt_ft
            new["pressure_alt_ft"] = static_ft
        if ias != sp.airspeed_kt:
            new["airspeed_kt"] = ias
        if self.gyro < 1.0:
            lean = (1.0 - self.gyro) ** 2
            new["bank_deg"] = sp.bank_deg * self.gyro + self._tumble[0] * 60.0 * lean
            new["pitch_deg"] = sp.pitch_deg * self.gyro + self._tumble[1] * 20.0 * lean
            new["heading_deg"] = (sp.heading_deg + self.dg_offset) % 360.0
        if self.active("attitude"):
            bank, pitch = new.get("bank_deg", sp.bank_deg), new.get("pitch_deg", sp.pitch_deg)
            if self._ai_held is None:
                self._ai_held = bank, pitch
            new["bank_deg"], new["pitch_deg"] = self._ai_shows(*self._ai_held)
        if not self.powered("turn"):
            new["turn_rate_dps"] = 0.0
        return replace(sp, **new) if new else sp

    def _ai_shows(self, bank: float, pitch: float) -> tuple[float, float]:
        """Bank and pitch on a failed attitude indicator, which no longer knows the airplane's. Arguments: what it last showed."""
        if self.variant["attitude"] == "spinning":
            k = min(1.0, self._ai_s / _AI_SPIN_UP_S)
            return (bank + self._ai_turned + 180.0) % 360.0 - 180.0, pitch * (1.0 - k) + 18.0 * k * math.sin(1.1 * self._ai_s)
        k = min(1.0, self._ai_s / _AI_SAG_S) ** 2
        return bank + (self._tumble[0] * 50.0 - bank) * k, pitch + (self._tumble[1] * 12.0 - pitch) * k

    # -- afterwards -----------------------------------------------------------
    @property
    def log_text(self) -> str:
        """For the flight log."""
        return ", ".join(i + (f" ({self.variant[i]})" if i in self.variant else "") + (" handled" if i in self.acted else "")
                         for i in self.began) or "none"

    @property
    def switches_text(self) -> str:
        on = [k for k, v in self.switch.items() if v and k not in ("master", "lights", "com2")]
        off = [k for k in ("master", "lights", "com2") if not self.switch[k]]
        return ", ".join([f"{k} on" for k in on] + [f"{k} off" for k in off] + [f"{k} breaker out" for k in sorted(self.breakers_out)]) or "normal"

    def debrief(self) -> list[str]:
        out = []
        for fid, at in self.began.items():
            how = f" ({self.variant[fid]})" if fid in self.variant else ""
            did = f"right action after {_mmss(self.acted[fid] - at)}" if fid in self.acted else "not dealt with"
            out.append(f"{_BY_ID[fid].label}{how} at {_mmss(at)} of flight: {did}")
        return out


def _mmss(s: float) -> str:
    return f"{int(s) // 60}:{int(s) % 60:02d}"
