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
    Failure("vacuum", "Vacuum pump failure", "Instruments", "ATTITUDE AND HEADING BOTH WRONG", (
        "Vacuum below 4.5 in: the two vacuum gyros are running down",
        "Disbelieve the attitude indicator and the heading indicator",
        "Bank: turn coordinator. Pitch: altimeter, airspeed, VSI",
        "Heading: magnetic compass, with timed standard-rate turns",
        "Tell ATC, ask for no-gyro vectors or better weather"), 120.0),
    Failure("attitude", "Attitude indicator failure", "Instruments", "ATTITUDE INDICATOR ALONE WRONG", (
        "Wings level? Ask the turn coordinator and the compass",
        "Vacuum gauge normal and heading good: it is this gyro alone",
        "Disbelieve it, and cover it up if you can",
        "Bank: turn coordinator and heading indicator",
        "Pitch: altimeter, airspeed, VSI. Small, slow corrections",
        "Tell ATC, ask for better weather or a simple approach"), 90.0),
    Failure("heading", "Heading indicator failure", "Instruments", "HEADING INDICATOR ALONE WRONG", (
        "Compare it with the magnetic compass, wings level",
        "Vacuum gauge normal and horizon good: it is this gyro alone",
        "Heading: magnetic compass, it leads and lags in turns",
        "Turn by time: 3 degrees a second at standard rate",
        "GPS track is as good as a heading, and better in wind",
        "Tell ATC, ask for no-gyro vectors"), 120.0),
    Failure("turn", "Turn coordinator failure", "Instruments", "TURN COORDINATOR DEAD IN A TURN", (
        "It is electric: are the amps and the other gauges normal?",
        "Bank: attitude indicator, and the heading has to agree",
        "Now a vacuum failure would leave no gyro at all:",
        "  get out of the clouds while it is easy",
        "Tell ATC, land as soon as practical"), 120.0),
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
    Failure("magneto", "Magneto failure", "Engine", "ENGINE ROUGH, CARB HEAT NO HELP", (
        "CARB HEAT first: if that cures it, it was ice",
        "MAGNETOS to L, then to R: one of them runs smooth",
        "Stay on the smooth one, expect a small rpm drop",
        "Enrich the mixture if it is leaned",
        "Land as soon as practical; back to BOTH only if both are rough"), 120.0),
    Failure("engine", "Engine failure for good", "Engine", "ENGINE STOPPED", (
        "Hold 80 mph and turn to the nearest field: NRST on the GNS",
        "Try: other tank, BOOST PUMP, CARB HEAT, MAGNETOS L and R",
        "No start: squawk 7700, call on the frequency in use or 121.5",
        "Before landing: fuel, mixture and magnetos off, MASTER off",
        "Belts tight, door unlatched, land into the wind"), 30.0),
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
    Failure("airframe_ice", "Airframe ice", "Engine", "ICE ON THE WING, SPEED FALLING", (
        "PITOT HEAT on",
        "Leave this altitude: 1,500 ft up or down, tell ATC why",
        "  down into warmer air, or up out of the cloud",
        "No steep turns; keep the speed up, no slow flight",
        "Ice still there: approach and land fast, without flaps"), 90.0),
    Failure("autopilot", "Autopilot runaway", "Navigation", "AIRPLANE TURNS OR PITCHES ALONE", (
        "Disconnect the autopilot at once",
        "Still pulling: take its power away, switch or breaker",
        "Back to heading and altitude by hand, trim",
        "Leave it off for the rest of the flight, tell ATC"), 15.0),
    Failure("com", "Radio failure (lost communications)", "Navigation", "ATC DOES NOT ANSWER", (
        "Check frequency, volume, audio panel; try the last frequency",
        "Try the other COM: select its MIC",
        "No radio works: squawk 7600",
        "Visual conditions: stay visual and land",
        "Route: as assigned, or vectored to, or expected, or filed",
        "Altitude: highest of assigned, minimum IFR and expected",
        "Leave the clearance limit at the time to expect an approach"), 90.0),
    Failure("gns", "GPS/NAV/COM unit failure", "Navigation", "GNS SCREEN DARK", (
        "Amps normal? If not, it is the alternator",
        "Breaker popped: RESET BREAKERS, once",
        "GNS switch off, count to five, on again",
        "Still dark: COM2 for ATC, the other NAV if there is one",
        "Nothing to navigate with: ask for vectors")),
    Failure("transponder", "Transponder failure", "Navigation", "TRANSPONDER DARK", (
        "Breaker popped: RESET BREAKERS, once",
        "TRANSPONDER switch on?",
        "Still dark: tell ATC, give position reports when asked",
        "Class B and C need a new clearance without one"), 90.0),
    Failure("raim", "GPS integrity lost on final", "Navigation", "INTEG INSIDE THE FINAL FIX", (
        "Do not descend any further: go missed",
        "Climb at once, straight on to the missed approach point",
        "  before you turn",
        "CDI key to VLOC if a VOR or localizer serves the missed",
        "Tell ATC; ask for another kind of approach"), 20.0),
    Failure("smoke", "Electrical smoke", "Electrical", "SMELL OF BURNING", (
        "MASTER off: radios, lights and electric gauges go dark",
        "Vents open, cabin heat off",
        "Then turn every radio and the lights off",
        "Smell gone: MASTER on, then only what you need,",
        "  one at a time, a minute apart",
        "It comes back: that was the one, leave it off",
        "Land as soon as possible"), 45.0),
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

# (id, label, key) in the SWITCHES window; `Systems.switches` leaves out what the airplane lacks
SWITCHES = (("master", "MASTER", "1"), ("lights", "LIGHTS", "2"), ("pitot_heat", "PITOT HEAT", "3"), ("com2", "COM2", "4"),
            ("boost_pump", "BOOST PUMP", "5"), ("carb_heat", "CARB HEAT", "6"), ("alt_static", "ALTERNATE STATIC", "7"),
            ("vsi_glass", "BREAK VSI GLASS", "7"), ("breakers", "RESET BREAKERS", "8"), ("gns", "GNS", "9"),
            ("xpdr", "TRANSPONDER", "0"), ("audio", "AUDIO PANEL", "-"), ("mags", "MAGNETOS", "="), ("gns2", "GNS 2", "["),
            ("ap", "AUTOPILOT", "]"), ("avionics1", "AVIONICS LEFT", "["), ("avionics2", "AVIONICS CENTER", "]"))
# which avionics switch feeds what, in an airplane that has two (N7153W)
_AVIONICS = {"gns": "avionics1", "audio": "avionics1", "com2": "avionics2", "xpdr": "avionics2"}
# an airplane without an alternate static source, such as N7153W: the VSI's glass is the way in for the cabin air
_GLASS_FIRST, _GLASS_LAST = "No alternate static source: BREAK VSI GLASS", "With its glass broken the VSI is no use, disbelieve it"
# what a failed unit's own failure is called, and the one that may take its breaker out
_UNIT_FAILURE = {"gns": "gns", "xpdr": "transponder"}
_MAGS = ("BOTH", "L", "R")

# electrical: amps at 14 volts, and the lowest voltage each thing still works at (the Garmin radios need 11 V)
_AMPS = {"instruments": 2.0, "audio": 0.5, "gns": 3.5, "gns2": 3.5, "ap": 1.5, "com2": 0.6, "xpdr": 1.5, "lights": 9.0, "pitot_heat": 9.0, "boost_pump": 2.0}
_MIN_VOLTS = {"gns": 11.0, "gns2": 11.0, "audio": 10.5, "xpdr": 10.9, "ap": 10.8, "com2": 10.5, "turn": 10.2, "gauges": 10.0}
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
_HI_SPIN_DPS = 25.0
_AI_SPIN_UP_S, _AI_SPIN_DPS = 6.0, 110.0
# pitot-static
_P0, _RHO0, _KT_FPS = 2116.2, 0.0023769, 1.68781
_CABIN_STATIC_FT, _CABIN_STATIC_KT = 50.0, 3.0
# engine
_ICE_S, _MELT_S = 600.0, 60.0         # carburetor ice: to a stopped engine, and with full heat to none
_STARVE_S, _REFILL_S = 6.0, 5.0
_AIR_ICE_S, _SHED_ICE_S = 900.0, 600.0        # airframe ice: to its worst, and out of the icing to none
_ICE_LAYER_FT = 1500.0
_PITOT_ICES = 0.15                            # with this much on the wing an unheated pitot tube is next
_HANG_S = 5.0                                 # a hung unit comes back after this long without power
_SMELL_S = 15.0                               # for a smell to go, or to come back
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

    def __init__(self, allowed=(), count: int = 1, window=(5.0, 45.0), alert: str = "late", rng=None, alt_static: bool = True,
                 gns2: bool = False, ap: bool = False, avionics: bool = False):
        self.rng = rng or random.Random()
        self.alert_mode = alert
        self.has_alt_static = alt_static
        # a second GNS is COM2 and NAV2 as well
        self._lacks = {"vsi_glass" if alt_static else "alt_static", "com2" if gns2 else "gns2", *(() if ap else ("ap",)),
                       *(() if avionics else ("avionics1", "avionics2"))}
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
                       "carb_heat": False, "alt_static": False, "vsi_glass": False,
                       "gns": True, "gns2": True, "xpdr": True, "audio": True, "ap": True,
                       "avionics1": True, "avionics2": True}
        self.mags = "BOTH"
        self.breakers_out: set[str] = set()       # "gen" (60 A output), "amp" (5 A field), "gns", "xpdr"; the panel's buttons reset them
        self.window_open = False
        self.page: int | None = None              # the checklist that is open, an index into FAILURES
        # electrical
        self.charge = 1.0
        self._off_s = dict.fromkeys(_UNIT_FAILURE, 0.0)     # how long each unit has been without power
        self._hung: set[str] = set()
        self._culprit = ""                        # what smells of burning
        self.smell = 0.0
        self._alt_dead = self._relay_open = False
        self._master_off_s = 0.0
        self._short_s: float | None = None        # until a shorted circuit pops its breaker again
        # gyros
        self.vacuum_in = _VACUUM_IN
        self.gyro = 1.0                           # rotor speed of the attitude and heading gyros
        self._vac_offset = 0.0                    # degrees the heading gyro has drifted without vacuum
        self._tumble = (self.rng.choice((-1, 1)), self.rng.choice((-1, 1)))
        self._ai_s = 0.0                          # since the attitude indicator alone failed
        self._ai_turned = 0.0                     # degrees it has spun
        self._ai_held: tuple[float, float] | None = None    # bank and pitch it showed when it failed
        self._hi_held: float | None = None        # the heading a dead heading indicator stays on
        self._hi_offset = 0.0
        # pitot-static
        self._pitot = 0.0                         # blocked, 0..1
        self._ram_held: float | None = None       # total pressure shut in with the drain blocked too
        self._static_held: float | None = None    # pressure altitude shut in
        # engine
        self.ice = 0.0
        self.air_ice = 0.0
        self._ice_ft = 0.0                        # the altitude it was met at
        self._alt_ft = 0.0
        self._climb_from = 0.0
        # what the cockpit is doing, told by the World
        self.ap_flying = self.past_faf = False
        self.mic, self.squawk, self.on_guard = "com1", 1200, False
        self.engine_ok = True
        self._dry_s = self._wet_s = 0.0
        self.oil_psi, self.oil_hot = OIL_PSI, 0.0
        self._oil_stop_s = 60.0 * self.rng.uniform(12.0, 20.0)

    # -- asking ----------------------------------------------------------
    def active(self, fid: str) -> bool:
        return fid in self.began

    @property
    def alternator_on(self) -> bool:
        return self.switch["master"] and not (self.breakers_out & {"gen", "amp"} or self._alt_dead or self._relay_open)

    @property
    def load_amps(self) -> float:
        return sum(a for k, a in _AMPS.items() if k not in self._lacks and self._switched_on(k) and not self._cut(k))

    def _switched_on(self, what: str) -> bool:
        return self.switch.get(what, True) and self.switch[_AVIONICS.get(what, "master")]

    def _cut(self, what: str) -> bool:
        """Its breaker is out, so it takes no current."""
        return what in self.breakers_out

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
        """Whether it works: volts, its switch, its breaker, and the thing itself. Without a second GNS, "gns2" is NAV2."""
        if self.volts < _MIN_VOLTS[what] or not self._switched_on(what) or self._cut(what) or what in self._hung:
            return False
        if what == "com2" and "com2" in self._lacks:
            return self.powered("gns2")
        if what == "turn":
            return not self.active("turn")
        return self.variant.get(_UNIT_FAILURE.get(what, "")) != "dead"

    @property
    def power_factor(self) -> float:
        """What is left of the airspeed: ice and heat in the carburetor, a magneto and ice on the wing each take some."""
        return (1.0 - 0.22 * self.ice - (0.03 if self.switch["carb_heat"] else 0.0)) * (1.0 - 0.28 * self.air_ice) * self._mags_do[0]

    @property
    def _mags_do(self) -> tuple[float, float, float]:
        """(share of the airspeed left, rpm change, roughness) from the magnetos."""
        bad = self.variant.get("magneto", "")
        if not bad or not self.active("magneto"):
            return (1.0, 0.0, 0.0) if self.mags == "BOTH" else (0.98, -75.0, 0.0)
        return (0.95, -130.0, 0.8) if self.mags == "BOTH" else (0.80, -550.0, 1.0) if self.mags == bad else (0.98, -75.0, 0.0)

    @property
    def rough(self) -> bool:
        return self.engine_ok and (self.ice > 0.35 or self._mags_do[2] > 0.0)

    @property
    def symptoms(self) -> tuple[str, ...]:
        """What a pilot hears, smells or sees outside, for the top bar: no instrument of the trainer shows it."""
        out = []
        if self.smell > 0.3:
            out.append("SMOKE IN THE CABIN" if self.smell > 2.0 else "SMELL OF BURNING")
        if self.rough:
            out.append("ENGINE ROUGH")
        if self.air_ice > 0.05:
            out.append("ICE ON THE WING")
        if self.radio_dead(self.mic):
            out.append("ATC DOES NOT ANSWER")
        return tuple(out)

    def radio_dead(self, com: str) -> bool:
        """This COM neither sends nor receives, though it may look normal."""
        return self.variant.get("com") in ("both", com)

    @property
    def dg_offset(self) -> float:
        """What the heading indicator shows, less the heading."""
        return (self._vac_offset + self._hi_offset + 180.0) % 360.0 - 180.0

    def rpm_change(self, t: float) -> float:
        rough = max(0.0, self.ice - 0.3) * (1.5 if self.switch["carb_heat"] else 1.0) + self._mags_do[2]
        return self._mags_do[1] - 250.0 * self.ice - (75.0 if self.switch["carb_heat"] else 0.0) + 90.0 * rough * math.sin(t * 9.0) * math.sin(t * 2.3)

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
        if fid == "magneto":
            return self.mags not in ("BOTH", self.variant[fid])
        if fid == "airframe_ice":
            return self.switch["pitot_heat"] and not self._in_ice
        if fid == "autopilot":
            return not self.ap_flying
        if fid == "com":
            return self.squawk == 7600 if self.variant[fid] == "both" else self.mic != "com1" or self.squawk == 7600
        if fid == "engine":
            return fid in self.read and (self.squawk == 7700 or self.on_guard)
        if fid == "raim":
            return self._alt_ft - self._climb_from >= 200.0
        if fid == "smoke":
            return not self.switch["master"] or not self._switched_on(self._culprit)
        if fid in ("gns", "transponder"):
            return self.powered("gns" if fid == "gns" else "xpdr") or fid in self.read
        return fid in self.read

    @property
    def banner(self) -> str:
        """For the top bar: a failure the trainer has named and the pilot has not yet dealt with."""
        todo = [i for i in self.began if i in self.named and i not in self.acted]
        return f"FAILED: {_BY_ID[todo[0]].label.upper()} ( / )" if todo else ""

    @property
    def _in_ice(self) -> bool:
        return self.active("airframe_ice") and abs(self._alt_ft - self._ice_ft) < _ICE_LAYER_FT

    @property
    def switches(self) -> tuple[tuple[str, str, str], ...]:
        """`SWITCHES`, as this airplane has them."""
        return tuple(x for x in SWITCHES if x[0] not in self._lacks)

    def steps(self, page: int) -> tuple[str, ...]:
        """A checklist's lines, for this airplane."""
        f = FAILURES[page]
        return (_GLASS_FIRST, *f.steps[1:], _GLASS_LAST) if f.id == "static" and not self.has_alt_static else f.steps

    # -- the pilot's hands ------------------------------------------------
    def press(self, name: str) -> None:
        if name == "breakers":
            self.breakers_out.clear()
        elif name == "mags":
            self.mags = _MAGS[(_MAGS.index(self.mags) + 1) % len(_MAGS)]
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
    def step(self, dt: float, ias_kt: float = 100.0, pressure_alt_ft: float = 0.0,
             heading_deg: float = 0.0) -> None:
        self._alt_ft = pressure_alt_ft
        if ias_kt >= 40.0:                        # parked or taxiing behind X-Plane does not count
            self.air_s += dt
        for fid in [i for i, at in self.due.items() if self.air_s >= at]:
            if self._waits(fid):
                continue
            del self.due[fid]
            self.begin(fid, ias_kt, pressure_alt_ft)
        self._step_electrical(dt)
        self._step_gyros(dt, heading_deg)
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

    def _waits(self, fid: str) -> bool:
        """Prevented, for as long as the heat is on; or there is nothing yet for it to go wrong with."""
        if fid in ("pitot", "carb_ice"):
            return self.switch["pitot_heat" if fid == "pitot" else "carb_heat"]
        return fid == "autopilot" and not self.ap_flying or fid == "raim" and not self.past_faf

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
        elif fid == "heading":
            self.variant[fid] = self.rng.choice(("dead", "spinning"))
        elif fid == "magneto":
            self.variant[fid] = self.rng.choice(("L", "R"))
        elif fid == "autopilot":
            self.variant[fid] = self.rng.choice(("roll left", "roll right", "pitch up", "pitch down"))
        elif fid == "com":
            self.variant[fid] = self.rng.choice(("com1", "both"))
        elif fid in ("gns", "transponder"):
            unit = "gns" if fid == "gns" else "xpdr"
            how = self.variant[fid] = self.rng.choice(("breaker", "hung", "dead"))
            if how == "breaker":
                self.breakers_out.add(unit)
            elif how == "hung":
                self._hung.add(unit)
        elif fid == "smoke":
            on = [k for k in ("gns", "com2", "xpdr", "audio", "lights") if self._switched_on(k) and k not in self._lacks]
            self._culprit = self.variant[fid] = self.rng.choice(on or ["gns"])
        elif fid == "airframe_ice":
            self._ice_ft = pressure_alt_ft
        elif fid == "raim":
            self._climb_from = pressure_alt_ft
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
        for unit in _UNIT_FAILURE:
            live = self.volts >= _MIN_VOLTS[unit] and self._switched_on(unit) and not self._cut(unit)
            self._off_s[unit] = 0.0 if live else self._off_s[unit] + dt
            if self._off_s[unit] >= _HANG_S:
                self._hung.discard(unit)
        if self.active("smoke"):
            burning = self.volts > 0.0 and self._switched_on(self._culprit)
            self.smell = min(4.0, self.smell + dt / _SMELL_S) if burning else max(0.0, min(1.0, self.smell) - dt / _SMELL_S)
        if self.alternator_on:
            self.charge = min(1.0, self.charge + (_CHARGE_AMPS + 15.0 * (1.0 - self.charge)) * dt / 3600.0 / _BATTERY_AH)
        elif self.volts > 0.0:
            self.charge = max(0.0, self.charge - self.load_amps * dt / 3600.0 / _BATTERY_AH)

    def _step_gyros(self, dt: float, heading_deg: float) -> None:
        if self.active("attitude"):
            self._ai_s += dt
            if self.variant["attitude"] == "spinning":      # never at an even speed
                rate = min(1.0, self._ai_s / _AI_SPIN_UP_S) * _AI_SPIN_DPS * (1.0 + 0.5 * math.sin(0.7 * self._ai_s))
                self._ai_turned = (self._ai_turned + self._tumble[0] * rate * dt) % 360.0
        if self.active("heading"):
            if self._hi_held is None:
                self._hi_held = heading_deg
            if self.variant["heading"] == "dead":
                self._hi_offset = self._hi_held - heading_deg
            else:
                self._hi_offset += self._tumble[1] * _HI_SPIN_DPS * dt
        if self.active("vacuum"):
            self._step_vacuum(dt)

    def _step_vacuum(self, dt: float) -> None:
        self.vacuum_in = _toward(self.vacuum_in, 0.0, _VACUUM_IN * dt / 20.0)
        if self.vacuum_in < 4.0:
            self.gyro *= math.exp(-dt / _GYRO_RUNDOWN_S)
        self._vac_offset = (self._vac_offset + self._tumble[0] * (1.0 - self.gyro) * _DG_DRIFT_DPS * dt + 180.0) % 360.0 - 180.0

    def _step_pitot(self, dt: float, ias_kt: float, pressure_alt_ft: float) -> None:
        icing = self._in_ice and self.air_ice >= _PITOT_ICES
        if not self.active("pitot") and not icing and self._pitot <= 0.0:
            return
        if self.switch["pitot_heat"] and self.volts >= _MIN_VOLTS["gauges"]:
            self._pitot = _toward(self._pitot, 0.0, dt / 45.0)
        elif self._pitot > 0.0 or icing:          # once melted it stays clear, unless there is more ice about
            self._pitot = _toward(self._pitot, 1.0, dt / 15.0)

    def _step_engine(self, dt: float) -> None:
        if self.ice > 0.0:
            self.ice = _toward(self.ice, *((0.0, dt / _MELT_S) if self.switch["carb_heat"] else (1.0, dt / _ICE_S)))
        self.air_ice = _toward(self.air_ice, *((1.0, dt / _AIR_ICE_S) if self._in_ice else (0.0, dt / _SHED_ICE_S)))
        dry = self.active("fuel_pump") and not self._boost
        self._dry_s = self._dry_s + dt if dry else 0.0
        if self.active("oil"):
            self.oil_psi = _toward(self.oil_psi, 0.0, OIL_PSI * dt / 150.0)
            if self.variant["oil"] == "leak":
                self.oil_hot = _toward(self.oil_hot, 1.0, dt / 420.0)
        seized = self.variant.get("oil") == "leak" and self.air_s - self.began["oil"] >= self._oil_stop_s
        stop = seized or self.active("engine") or self.ice >= 1.0 or self._dry_s >= _STARVE_S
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
            if self._ram_held is None:                # the drain is open, or it is the wing's ice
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
        if self.dg_offset:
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
        normal = ("master", "avionics1", "avionics2", "lights", "com2", "gns", "gns2", "xpdr", "audio", "ap")
        on = [k for k, v in self.switch.items() if v and k not in normal] + ([f"magneto {self.mags}"] if self.mags != "BOTH" else [])
        off = [k for k in normal if not self.switch[k]]
        return ", ".join([f"{k} on" for k in on] + [f"{k} off" for k in off] + [f"{k} breaker out" for k in sorted(self.breakers_out)]) or "normal"

    def debrief(self) -> list[str]:
        out = []
        for fid, at in self.began.items():
            how = f" ({self.variant[fid]})" if fid in self.variant else ""
            did = f"right action after {_mmss(self.acted[fid] - at)}" if fid in self.acted else "not dealt with"
            out.append(f"{_BY_ID[fid].label}{how} at {_mmss(at)} of flight: {did}")
        out += [f"{_BY_ID[i].label}: did not come up, {_WAITED_FOR.get(i, 'the flight was too short')}" for i, at in self.due.items()
                if self.air_s >= at]
        return out


_WAITED_FOR = {"autopilot": "the autopilot was not flying", "raim": "no GPS approach got past its final fix",
               "pitot": "pitot heat was on", "carb_ice": "carburetor heat was on"}


def _mmss(s: float) -> str:
    return f"{int(s) // 60}:{int(s) % 60:02d}"
