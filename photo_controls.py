"""Mouse control of the N7153W photo panel (``--layout n7153w``).

``CONTROLS`` says where each button and knob is, in the photo's master frame
(``photo_panel.MASTER_W`` x ``MASTER_H``). ``PhotoControls`` turns clicks, holds
and wheel notches there into the same calls the keyboard and the IFR-1 make, and
draws the hover outline, the tooltip and the lit parts that belong to controls
(audio-panel lamps, the three timers).

The GNS bezel actions live in ``main.py``; it passes them in as
``bezel``, so this module never imports it.
"""
from __future__ import annotations

import json
import math
import random
import time
from pathlib import Path

import pygame

import autopilot
import photo_panel
from fuel import Fuel
from ifr1 import LONG_PRESS_S, Event, Mode

TIP_S = 4.0              # a tooltip goes away this long after the mouse last did something
CV_TIMEOUT_S = 30.0      # the 430's tuning cursor returns to COM after this long
ENTRY_TIMEOUT_S = 45.0   # an unfinished squawk code is dropped
LAMP_TEST_S = 2.0
_BARO = (28.00, 31.00)
_TAS_F = (0.90, 1.45)    # how far the true-airspeed ring turns, as TAS / IAS
_BAR_DEG = 5.0           # and the miniature airplane, degrees of pitch either way
TACH_HOUR_RPM = 2400.0   # the tachometer's hours run at clock speed at this rpm, slower below it
HOURS_SAVE_S = 30.0      # and both meters are written to disk this often, in case the trainer is killed
DG_DRIFT = (6.0, 12.0)   # deg/h the heading indicator wanders, drawn once per flight; 12 is 3 deg in 15 minutes
_AMBER = (255, 138, 40)


def _row(names, xs, y, w, h):
    return {n: ("r", x, y, w, h) for n, x in zip(names, xs)}


# name -> ("r", x, y, w, h) or ("c", x, y, radius). The first match wins, so the
# cap of a double knob comes before its ring.
CONTROLS = {
    # GMA 340 audio panel
    **_row(("aud:com1", "aud:com2"), (1874, 1927), 205, 43, 39),
    **_row(("mic:com1", "mic:com2"), (1874, 1927), 251, 43, 65),
    **_row(("aud:nav1", "aud:nav2"), (2054, 2107), 206, 43, 38),
    "aud:test": ("r", 2295, 214, 44, 26), "aud:pwr": ("c", 1757, 279, 30),
    # GNS 430
    "gns:comvol": ("c", 1775, 386, 20), "gns:navvol": ("c", 1774, 452, 20),
    "gns:comswap": ("r", 1831, 386, 26, 42), "gns:navswap": ("r", 1831, 453, 26, 42),
    "gns:cv:in": ("c", 1765, 567, 25), "gns:cv:out": ("c", 1771, 558, 47),
    "gns:crsr:in": ("c", 2322, 577, 27), "gns:crsr:out": ("c", 2311, 567, 47),
    "gns:rng-": ("r", 2245, 373, 45, 27), "gns:rng+": ("r", 2293, 373, 45, 27),
    "gns:DCT": ("r", 2241, 412, 44, 26), "gns:MNU": ("r", 2297, 412, 44, 26),
    "gns:CLR": ("r", 2241, 452, 44, 27), "gns:ENT": ("r", 2297, 452, 44, 27),
    **_row(("gns:CDI", "gns:OBS", "gns:MSG", "gns:FPL", "gns:PROC"), (1881, 1952, 2023, 2096, 2167), 582, 46, 26),
    # SL 40 (COM2)
    "sl:vol": ("c", 1768, 722, 20), "sl:swap": ("r", 1817, 706, 60, 30),
    **_row(("sl:ec", "sl:mon", "sl:rcl", "sl:mem"), (1894, 1936, 1977, 2019), 706, 34, 30),
    "sl:in": ("c", 2322, 735, 18), "sl:out": ("c", 2315, 718, 34),
    # GTX 330
    "x:ident": ("r", 1740, 788, 43, 32), "x:vfr": ("r", 1740, 828, 43, 33),
    "x:ON": ("r", 1808, 780, 42, 23), "x:ALT": ("c", 1830, 825, 18),
    "x:SBY": ("c", 1801, 842, 16), "x:OFF": ("c", 1858, 840, 17),
    "x:func": ("r", 2243, 790, 41, 33), "x:crsr": ("r", 2298, 790, 40, 33),
    "x:start": ("r", 2243, 832, 41, 33), "x:clr": ("r", 2298, 832, 40, 33),
    **_row([f"x:{d}" for d in range(10)], (1740, 1796, 1852, 1907, 1963, 2033, 2088, 2146, 2242, 2298), 881, 40, 34),
    # the three timers on the radio stack
    **{f"t{i}:{b}": ("c", x, y, 23) for i, (y, xs) in enumerate(
        ((1133, (1768, 1822, 1878)), (1131, (1985, 2040, 2095)), (1125, (2204, 2260, 2316))))
       for b, x in zip(("min", "sec", "go"), xs)},
    # flight instruments: the knob, or the dial itself for the trainer's own set-points
    "baro": ("c", 362, 925, 38), "obs": ("c", 1329, 1044, 34), "dg": ("c", 1313, 569, 30),
    "tas": ("c", 568, 547, 36), "bar": ("c", 931, 560, 38),
    "vs": ("c", 177, 979, 133),
    # the turn coordinator: between its level and 2-minute marks, its letters, and its airplane
    "turn:half-l": ("c", 389, 1189, 21), "turn:half-r": ("c", 625, 1189, 21),
    "turn:l": ("c", 409, 1237, 36), "turn:r": ("c", 607, 1237, 36), "turn:level": ("c", 507, 1165, 52),
    # have the simulator side taxi, take off or land (only there when linked to one)
    "next": ("r", *photo_panel.BUTTON),
    "ias": ("c", 507, 427, 140), "alt": ("c", 503, 792, 133), "hdg": ("c", 1436, 440, 141),
    **{f"cb:{k}": ("c", x, y, 34) for k, (x, y) in photo_panel.BREAKERS.items()},
    **{f"sw:{k}": ("r", x - 30, y - 62, 60, 128) for k, ((x, y), _, _) in photo_panel.TOGGLES.items()},
    "fuel:l": ("r", 2529, 668, 146, 72), "fuel:r": ("r", 2858, 668, 153, 72),
}
LCDS = ((1753, 982, 138, 108), (1965, 979, 138, 106), (2184, 974, 140, 106))
_LCD, _LCD_OFF, _LCD_ON = (163, 165, 163), (152, 154, 152), (26, 29, 27)      # glass, unlit and lit segments
_LAMP_AT = {"com1": (1885, 213), "com2": (1938, 213), "com3": (1990, 213), "nav1": (2065, 214), "nav2": (2118, 214),
            "dme": (2172, 214), "adf": (2225, 214), "mic1": (1885, 259), "mic2": (1938, 259), "mic3": (1990, 259),
            "com12": (2065, 259)}
_TURN_DPS = {"l": -3.0, "half-l": -1.5, "level": 0.0, "half-r": 1.5, "r": 3.0}      # 3 deg/s is standard rate
_XPDR_FUNCS = ("PRESSURE ALT", "FLIGHT TIME", "COUNT UP")
_POWER = {"gns:comvol": "gns", "sl:vol": "com2", "aud:pwr": "audio"}      # these knobs are the units' power switches too
_VOLUME = {"gns:comvol": "com1", "sl:vol": "com2", "gns:navvol": "nav1"}
# controls that do something else when held (or right-clicked)
_HOLD = {"gns:CLR", "gns:comswap", *(f"t{i}:{b}" for i in range(3) for b in ("min", "sec", "go"))}
# STOP/START times things, so it acts at once; keeping it down a full second then resets
_AT_ONCE_HOLD_S = {f"t{i}:go": 1.0 for i in range(3)}
_GNS_NAME = {"DCT": "Direct-To", "MNU": "MENU", "CLR": "CLR", "ENT": "ENT", "CDI": "CDI (GPS / VLOC)",
             "OBS": "OBS / SUSP", "MSG": "MSG", "FPL": "FPL", "PROC": "PROC"}


def hms(sec: float) -> str:
    s = max(0, int(sec))
    return f"{s // 60:02d}:{s % 60:02d}" if s < 6000 else f"{s // 3600}:{s % 3600 // 60:02d}:{s % 60:02d}"


class Timer:
    """A MIN / SEC / STOP-START timer: counts down from a set time, or up from
    zero when none is set. Times are session seconds, so time warp applies."""

    def __init__(self):
        self.set_s = 0
        self.base = 0.0
        self.since: float | None = None

    def elapsed(self, t: float) -> float:
        return self.base + (t - self.since if self.since is not None else 0.0)

    def add(self, sec: int) -> None:
        if self.since is None:
            self.base, self.set_s = 0.0, max(0, self.set_s + sec) % 6000

    def go(self, t: float) -> None:
        if self.since is None:
            self.since = t
        else:
            self.base = 0.0 if self.ringing(t) else self.elapsed(t)
            self.since = None

    def clear(self) -> None:
        self.__init__()

    def ringing(self, t: float) -> bool:
        return bool(self.set_s and self.since is not None and self.elapsed(t) >= self.set_s)

    def shown(self, t: float) -> float:
        # round a countdown up, so a fresh 5:00 reads 5:00 for its first second
        return max(0, math.ceil(self.set_s - self.elapsed(t) - 1e-6)) if self.set_s else self.elapsed(t)


class PhotoControls:
    def __init__(self, w, ui: dict, *, bezel, turn_obs, ias_step: float = 5.0, clock=time.monotonic,
                 fuel_gph: float = 0.0, hours_file=None):
        self.w, self.ui = w, ui
        self._bezel, self._turn_obs, self._ias_step = bezel, turn_obs, ias_step
        self._clock = clock
        self.hover = ""
        self.pos = (0, 0)
        self._active = self._held_since = -1e9
        self._down = ""                       # the control under a held left button
        self._cv, self._cv_at = "COM", -1e9
        self.entry, self._entry_at, self._vfr_from = "", -1e9, None
        self._mem: list[float] = []
        self._mem_i = 0
        self._ec_from = None
        self.func = 0
        self.xtimer = Timer()
        self.timers = [Timer() for _ in range(3)]
        self._test_until = -1e9
        self.tas_factor = photo_panel.true_airspeed_factor(6000, 0)      # as the ring was left in the photo
        self.bar_deg = 0.0
        self.tach_hours, self.hobbs_hours = photo_panel.TACH_HOURS, photo_panel.HOBBS_HOURS
        self.dg_error = 0.0                   # heading indicator minus magnetic heading; it starts out set
        self.dg_drift = random.choice((-1, 1)) * random.uniform(*DG_DRIFT)
        self.breakers_out = w.systems.breakers_out         # "gen", "amp": those that have popped
        self.fuel = Fuel(fuel_gph)             # full, on the left tank
        self._hours_t = w.t
        self._hours_file = Path(hours_file) if hours_file else None
        self._hours_saved_at, self._hours_warned = self._clock(), False
        self._load_hours()
        self._k = 1.0
        self._zoom = None

    # -- finding things ---------------------------------------------------
    def set_scale(self, k: float, zoom=None) -> None:
        """Window px per master px, and the enlarged GNS screen's rect if shown."""
        self._k, self._zoom = k, zoom

    def hit(self, pos) -> str:
        if self._zoom is not None and self._zoom.collidepoint(pos):
            return "screen"
        x, y = pos[0] / self._k, pos[1] / self._k
        for name, (kind, a, b, *size) in CONTROLS.items():
            if name == "next" and not self.linked:
                continue
            if kind == "c" and math.hypot(x - a, y - b) <= size[0]:
                return name
            if kind == "r" and a <= x < a + size[0] and b <= y < b + size[1]:
                return name
        a, b, c, d = photo_panel.SCREENS["gns"]
        return "screen" if a <= x < a + c and b <= y < b + d else ""

    @property
    def linked(self) -> bool:
        return getattr(self.w, "xp_drive", None) is not None

    @property
    def cv(self) -> str:
        if self._cv == "VLOC" and self._clock() - self._cv_at > CV_TIMEOUT_S:
            self._cv = "COM"
        return self._cv

    @property
    def _audio(self):
        return getattr(self.w.radios, "audio", None)

    # -- events -----------------------------------------------------------
    def handle(self, e) -> bool:
        """One pygame event; True if it was for the panel."""
        now = self._clock()
        if e.type == pygame.MOUSEMOTION:
            self.pos, self.hover, self._active = e.pos, self.hit(e.pos), now
            return True
        if e.type == pygame.MOUSEWHEEL:
            pos = pygame.mouse.get_pos() if not getattr(e, "pos", None) else e.pos
            self.pos, self.hover, self._active = pos, self.hit(pos), now
            if e.y and self.hover:
                fast = bool(pygame.key.get_mods() & pygame.KMOD_SHIFT)
                self.wheel(self.hover, int(e.y), fast)
            return True
        if e.type == pygame.MOUSEBUTTONDOWN and e.button in (1, 3):
            name = self.hit(e.pos)
            self.pos, self.hover, self._active = e.pos, name, now
            if e.button == 3:
                if name in _HOLD:
                    self.hold(name)
            elif name in _HOLD:                # wait to see whether it is held
                self._down, self._held_since = name, now
                if name in _AT_ONCE_HOLD_S:
                    self.click(name, e.pos)
            elif name:
                self._down, self._held_since = name, None
                self.click(name, e.pos)
            return True
        if e.type == pygame.MOUSEBUTTONUP and e.button == 1:
            name, self._down = self._down, ""
            if name and self._held_since is not None and name not in _AT_ONCE_HOLD_S:
                self.click(name, e.pos)
            return True
        return False

    def tick(self) -> None:
        """Once a frame: run the hour meters, fire a hold, drop an unfinished squawk code."""
        self._run_hours()
        now = self._clock()
        if self._down and self._held_since is not None and \
                now - self._held_since >= _AT_ONCE_HOLD_S.get(self._down, LONG_PRESS_S):
            self.hold(self._down)
            self._held_since = None
            self._active = now
        if self.entry and now - self._entry_at > ENTRY_TIMEOUT_S:
            self.entry = ""

    # -- hour meters and gyro drift ---------------------------------------
    def _run_hours(self) -> None:
        """These run on session time (so faster under time warp) while the
        engine would be: not once the flight has ended on the ground."""
        t, was = self.w.t, self._hours_t
        self._hours_t = t
        if getattr(self.w, "paused", False) or t <= was:
            return
        st = self.w.sim.state
        h = (t - was) / 3600.0
        self.hobbs_hours += h
        self._turn_dg(self.dg_drift * h)
        if self.ui.get("layout", "n7153w") == "n7153w" and self.w.systems.engine_ok:    # no fuel to manage on a panel without these gauges
            sim = self.w.sim
            own = sim.has_power_model and not self.w.feed_live and not sim.engine_out
            self.fuel.burn(h, st.ias_kt, st.vs_fpm, sim.engine_power if own else None)
        stopped = not (self.fuel.running and self.w.systems.engine_ok) and not self.w.feed_live       # X-Plane runs its own engine
        if stopped != self.w.sim.engine_out:
            if self.w.feed_live:
                self.w.sim.engine_out = False
            else:
                self.w.set_engine(not stopped)
        self.tach_hours += h * self.rpm() / TACH_HOUR_RPM
        if self._clock() - self._hours_saved_at >= HOURS_SAVE_S:
            self.save_hours()

    def rpm(self) -> float:
        sim = self.w.sim
        st = sim.state                         # a feed keeps this in step too
        if sim.engine_out:
            return photo_panel.rpm_estimate(st.ias_kt, st.vs_fpm, windmilling=True)
        own = sim.has_power_model and not self.w.feed_live
        return max(0.0, (sim.rpm if own else photo_panel.rpm_estimate(st.ias_kt, st.vs_fpm)) + self.w.systems.rpm_change(self.w.t))

    @property
    def engine_strip(self) -> tuple[float, float, float]:
        """Oil pressure, amps and oil temperature, each 0..1 on its scale; the temperature gauge is electric."""
        s = self.w.systems
        return s.oil_psi / 100, min(1.05, s.amps / 40), .45 + .55 * s.oil_hot if s.powered("gauges") else 0.0

    def _turn_dg(self, deg: float) -> None:
        self.dg_error = (self.dg_error + deg + 180.0) % 360.0 - 180.0

    def _load_hours(self) -> None:
        try:
            d = json.loads(self._hours_file.read_text(encoding="utf-8")) if self._hours_file else {}
            tach, hobbs = float(d.get("tach", self.tach_hours)), float(d.get("hobbs", self.hobbs_hours))
            if 0 <= tach < 1e6 and 0 <= hobbs < 1e6:
                self.tach_hours, self.hobbs_hours = tach, hobbs
        except (OSError, ValueError, TypeError, AttributeError):
            pass                               # no file yet, or not ours: start from the photo's

    def save_hours(self) -> None:
        self._hours_saved_at = self._clock()
        if self._hours_file is None:
            return
        tmp = self._hours_file.with_suffix(".tmp")         # swapped in whole, so a crash cannot leave half a file
        try:
            self._hours_file.parent.mkdir(parents=True, exist_ok=True)
            tmp.write_text(json.dumps({"tach": round(self.tach_hours, 4),
                                       "hobbs": round(self.hobbs_hours, 4)}), encoding="utf-8")
            tmp.replace(self._hours_file)
        except OSError as exc:
            if not self._hours_warned:
                print(f"note: could not save the hour meters ({exc})")
            self._hours_warned = True

    # -- actions ----------------------------------------------------------
    def _gns(self, *, outer=0, inner=0, press="") -> None:
        g = self.w.gns
        g.handle_event(Event(mode=Mode.FMS1, outer=outer, inner=inner, pressed=(press,) if press else ()))

    def click(self, name: str, pos=None) -> None:
        w, r = self.w, self.w.radios
        unit, _, key = name.partition(":")
        if name == "screen":
            self.ui["gns_zoom"] = not self.ui.get("gns_zoom", False)
        elif name == "gns:comswap":
            r.com1.swap()
        elif name == "gns:navswap":
            r.nav1.swap()
        elif name == "gns:cv:in":
            self._cv, self._cv_at = ("VLOC" if self.cv == "COM" else "COM"), self._clock()
        elif name == "gns:navvol":             # PUSH ID
            if self._audio is not None:
                self._audio.nav1_id = not self._audio.nav1_id
        elif name == "gns:crsr:in":
            self._gns(press="KNOB")
        elif name in ("gns:rng-", "gns:rng+"):
            self.ui["map_range"] = w.gns.turn_range(self.ui["map_range"], 1 if name[-1] == "+" else -1)
        elif unit == "gns" and key in ("DCT", "MNU", "CLR", "ENT"):
            self._gns(press=key)
        elif unit == "gns" and key in ("CDI", "OBS", "MSG", "FPL", "PROC"):
            self._bezel(w, key)
        elif name == "aud:pwr":
            w.systems.press("audio")
        elif unit == "aud" and key == "test":
            self._test_until = self._clock() + LAMP_TEST_S
        elif unit in ("aud", "mic"):
            if self._audio is not None:
                (self._audio.toggle if unit == "aud" else self._audio.select_mic)(key)
        elif unit == "sl" and key in ("swap", "ec", "mon", "rcl", "mem"):
            self._sl40(key)
        elif unit == "x":
            self._xpdr(key)
        elif unit in ("t0", "t1", "t2"):
            tm = self.timers[int(unit[1])]
            tm.go(w.t) if key == "go" else tm.add(60 if key == "min" else 1)
        elif name == "next":
            w.press_sim_action()
        elif unit == "turn":
            w.turn_by_hand(_TURN_DPS[key])
        elif unit == "cb":                     # push to reset
            self.breakers_out.discard(key)
        elif unit == "sw":
            w.systems.press(key)
        elif unit == "fuel":
            self.fuel.select(key)
        elif pos is not None:                  # a knob or dial without a push: left half down, right half up
            x = CONTROLS[name][1]
            self.wheel(name, 1 if pos[0] / self._k >= x else -1, False)

    def hold(self, name: str) -> None:
        if name == "gns:CLR":
            self.w.gns.hold_clr()
        elif name == "gns:comswap":
            self.w.radios.com1.set_emergency()
        elif name[0] == "t":
            self.timers[int(name[1])].clear()

    def wheel(self, name: str, n: int, fast: bool) -> None:
        """``n`` notches; ``fast`` (Shift) is the big knob, or ten steps at once."""
        w, r = self.w, self.w.radios
        big = 10 if fast else 1
        if name in ("gns:cv:in", "gns:cv:out"):
            radio = r.com1 if self.cv == "COM" else r.nav1
            self._cv_at = self._clock()
            radio.tune(**{"mhz" if fast or name.endswith("out") else "khz": n})
        elif name in ("sl:in", "sl:out"):
            r.com2.tune(**{"mhz" if fast or name.endswith("out") else "khz": n})
            self._ec_from = None
        elif name in ("gns:crsr:in", "gns:crsr:out", "screen"):
            self._gns(**{"outer" if fast or name.endswith("out") else "inner": n})
        elif name in ("gns:rng-", "gns:rng+"):
            for _ in range(abs(n)):
                self.click("gns:rng+" if n < 0 else "gns:rng-")
        elif name in _POWER and self._turn_power(name, n):
            pass
        elif name in _VOLUME:
            if self._audio is not None:
                self._audio.turn_volume(_VOLUME[name], n * (2 if fast else 1))
        elif name[0] == "t" and name[-3:] in ("min", "sec"):
            self.timers[int(name[1])].add(n * (60 if name.endswith("min") else 1) * big)
        elif name[:5] == "fuel:":
            self.fuel.add(name[5:], n * (5 if fast else 1))
        elif name == "baro":
            w.baro_inhg = round(max(_BARO[0], min(_BARO[1], w.baro_inhg + n * .01 * big)), 2)
        elif name == "tas":                    # up turns the ring toward higher or hotter
            self.tas_factor = max(_TAS_F[0], min(_TAS_F[1], self.tas_factor * math.exp(.003 * n * big)))
        elif name == "bar":
            self.bar_deg = max(-_BAR_DEG, min(_BAR_DEG, self.bar_deg + .25 * n * big))
        elif name == "obs":
            self._turn_obs(w, n * big)
        elif name == "dg":
            self._turn_dg(n * big)
        elif name == "hdg":
            if w.ap.roll_engaged or w.gps_follow:          # following the plan: set the bug for later
                w.ap.turn_heading_bug(n * big)
            else:
                w.steer_by(n * big)
        elif name == "alt":
            step = n * (500 if fast else 100)
            if w.ap.roll_engaged:
                w.ap.set_preselect(max(0.0, w.ap.alt_preselect + step))
            else:
                base = w.sim.target_altitude + w.altimeter_error_ft        # as the altimeter reads it
                w.sim.command(altitude=max(0.0, round(base / 100) * 100 + step) - w.altimeter_error_ft, clear_vs=True)
        elif name == "vs":
            if not w.ap.roll_engaged:          # by hand, like the heading and altitude dials
                now = w.sim.target_vs
                w.vs_by_hand(round((w.sim.state.vs_fpm if now is None else now) / 100) * 100 + 100 * n * (5 if fast else 1))
            else:
                if w.ap.vertical is not autopilot.Vert.VS:
                    w.ap.press_vs()            # from the rate being flown, as its VS button does
                w.ap.turn_vs_knob(n * (5 if fast else 1))
        elif name == "ias":
            w.set_ias_target(w.ias_target + n * (2 * self._ias_step if fast else self._ias_step))

    def _turn_power(self, name: str, n: int) -> bool:
        """Past zero volume the knob clicks off, and back up it clicks on. False: it only turns the volume."""
        on = self.w.systems.switch
        unit, vol = _POWER[name], getattr(self._audio, _VOLUME.get(name, "") + "_vol", 0.0)
        if name not in _VOLUME:
            on[unit] = n > 0
            return True
        if n < 0 and vol <= 0.0:
            on[unit] = False
        elif n > 0 and not on[unit]:
            on[unit] = True
        return not on[unit]

    def _sl40(self, key: str) -> None:
        com = self.w.radios.com2
        if key == "swap":
            com.swap()
            self._ec_from = None
        elif key == "ec":                      # 121.5 to standby; again puts the old one back
            if self._ec_from is not None and com.standby_mhz == 121.5:
                com.standby_mhz, self._ec_from = self._ec_from, None
            elif com.standby_mhz != 121.5:
                com.standby_mhz, self._ec_from = 121.5, com.standby_mhz
        elif key == "mon":
            if self._audio is not None:
                self._audio.toggle("com2")
        elif key == "mem":
            if com.standby_mhz not in self._mem:
                self._mem = [*self._mem, com.standby_mhz][-8:]
        elif self._mem:                        # RCL: the next saved frequency
            self._mem_i = (self._mem_i + 1) % len(self._mem)
            com.standby_mhz, self._ec_from = self._mem[self._mem_i], None

    def _xpdr(self, key: str) -> None:
        x = self.w.radios.xpdr
        if key in ("ON", "ALT", "SBY", "OFF"):
            x.set_mode(key)
            self.entry = ""
        elif x.mode == "OFF":
            return
        elif key.isdigit():
            if key < "8":
                self.entry += key
                self._entry_at = self._clock()
                if len(self.entry) == 4:
                    x.code, self.entry, self._vfr_from = int(self.entry), "", None
        elif key == "ident":
            x.ident()
            self.w.ident_timer = 18.0
        elif key == "vfr":                     # again puts the assigned code back
            self.entry = ""
            if x.code != 1200:
                self._vfr_from, x.code = x.code, 1200
            elif self._vfr_from is not None:
                x.code, self._vfr_from = self._vfr_from, None
        elif key == "crsr":
            self.entry = ""
        elif key == "clr":
            if self.entry:
                self.entry = self.entry[:-1]
            elif self.func == 2:
                self.xtimer.clear()
        elif key == "func":
            self.func = (self.func + 1) % len(_XPDR_FUNCS)
        elif key == "start":
            self.func = 2
            self.xtimer.go(self.w.t)

    # -- words ------------------------------------------------------------
    def describe(self, name: str) -> tuple[str, str]:
        """(what it is and its value, how to use it) for the tooltip."""
        w, r = self.w, self.w.radios
        unit, _, key = name.partition(":")
        a = self._audio
        if name == "screen":
            return f"{w.gns.variant.name} screen", ("click: smaller" if self.ui.get("gns_zoom") else "click: enlarge") + \
                "   wheel: small knob   Shift+wheel: large knob"
        if name.startswith("gns:cv"):
            rad = r.com1 if self.cv == "COM" else r.nav1
            digits = 3 if self.cv == "COM" else 2
            other = "VLOC" if self.cv == "COM" else "COM"
            return f"{self.cv} standby {rad.standby_mhz:.{digits}f}", \
                (f"wheel: kHz   Shift+wheel: MHz   push: tune {other}" if name.endswith("in") else "wheel: MHz")
        if name == "gns:comswap":
            return f"Swap COM1 {r.com1.active_mhz:.3f} / {r.com1.standby_mhz:.3f}", "hold: 121.500"
        if name == "gns:navswap":
            return f"Swap VLOC {r.nav1.active_mhz:.2f} / {r.nav1.standby_mhz:.2f}", ""
        if name == "gns:navvol":
            tone = "on" if a is not None and a.nav1_id else "off"
            return f"VLOC volume {getattr(a, 'nav1_vol', 0) * 100:.0f}%, ident tone {tone}", \
                "wheel: volume   push: ident tone on/off"
        if name in ("gns:comvol", "sl:vol"):
            com = _VOLUME[name]
            vol = f" {getattr(a, com + '_vol') * 100:.0f}%" if a is not None else ""
            if not w.systems.switch[_POWER[name]]:
                return f"{'GNS' if com == 'com1' else 'COM2'} is switched off", "wheel up: on"
            return f"{com.upper()} volume{vol}", "wheel: volume, and off below zero"
        if name == "aud:pwr":
            return f"Audio panel power: {'on' if w.systems.switch['audio'] else 'off'}", "click: on/off   off: you hear COM1 only"
        if name == "gns:crsr:in":
            return "GPS small knob", "wheel: turn   Shift+wheel: large knob   push: cursor"
        if name == "gns:crsr:out":
            return "GPS large knob", "wheel: turn"
        if name[:7] == "gns:rng":
            return f"Map range {self.ui['map_range']:.3g} nm", "zoom out" if name[-1] == "+" else "zoom in"
        if unit == "gns":
            return _GNS_NAME[key], "hold: Default NAV" if key == "CLR" else ""
        if name == "aud:test":
            return "Lamp test", ""
        if unit == "aud":
            on = a is not None and a.hears(key)
            hint = ""
            if key in ("nav1", "nav2"):
                rx = getattr(r, key)
                hint = f"{rx.active_mhz:.2f}   " + ("Morse ident" if rx.station_ident else "no station received")
            return f"Listen to {key.upper()}: {'on' if on else 'off'}", hint
        if unit == "mic":
            on = a is not None and a.mic == key
            return f"Transmit on {key.upper()}{': selected' if on else ''}", ""
        if name in ("sl:in", "sl:out"):
            return f"COM2 standby {r.com2.standby_mhz:.3f}", \
                "wheel: kHz   Shift+wheel: MHz" if name == "sl:in" else "wheel: MHz"
        if unit == "sl":
            return {"swap": (f"Swap COM2 {r.com2.active_mhz:.3f} / {r.com2.standby_mhz:.3f}", ""),
                    "ec": ("Emergency 121.500 to standby", "again: put the old one back"),
                    "mon": (f"Listen to COM2: {'on' if a is not None and a.hears('com2') else 'off'}", ""),
                    "rcl": ("Recall a saved frequency" if self._mem else "No saved frequencies", ""),
                    "mem": (f"Save standby {r.com2.standby_mhz:.3f}", "")}[key]
        if unit == "x":
            return {"ident": ("IDENT", ""), "vfr": ("Squawk 1200", "again: put the assigned code back"),
                    "SBY": ("Transponder standby", ""), "OFF": ("Transponder off", ""), "ON": ("Transponder on", ""),
                    "ALT": ("Transponder with altitude", ""), "clr": ("CLR", "erase a digit, or reset the timer"),
                    "crsr": ("CRSR", "cancel the code being typed"),
                    "func": (f"FUNC: {_XPDR_FUNCS[self.func].lower()}", ""),
                    "start": ("Start / stop the count-up timer", "")}.get(key, (f"Squawk {self.entry}{key}", ""))
        if unit in ("t0", "t1", "t2"):
            n = f"Timer {int(unit[1]) + 1}: "
            if key == "go":
                return n + ("stop" if self.timers[int(unit[1])].since is not None else "start"), \
                    "counts down from a set time, or up from zero   hold: reset"
            return n + ("minutes" if key == "min" else "seconds"), "click or wheel: set   hold: reset"
        if name == "next":
            what, wait = w.xp_drive.next_action
            if not what:
                return "Taxi / takeoff / land", "nothing to do now"
            hint = {"TAXI": "click when ATC has cleared you", "TAKEOFF": "click when ATC has cleared you",
                    "LAND": "click: it flies the approach and lands"}[what]
            return {"TAXI": "Taxi", "TAKEOFF": "Take off", "LAND": "Land"}[what], wait or hint
        if unit == "cb":
            what = {"gen": "Generator breaker, 60 amps (output)", "amp": "Amp breaker, 5 amps (field)",
                    "xpdr": "Transponder breaker, 5 amps", "gns": "GPS/COM breaker, 5 amps"}[key]
            return (what + ": popped", "click: push it back in") if key in self.breakers_out else (what, "in")
        if unit == "sw":
            what = {"avionics1": "Left avionics switch (GNS, audio panel)", "avionics2": "Center avionics switch (COM2, transponder)",
                    "pitot_heat": "Pitot heat"}[key]
            return f"{what}: {'on' if w.systems.switch[key] else 'off'}", "click: on/off"
        if unit == "fuel":
            side = "Left" if key == "l" else "Right"
            used = f"in use, {self.fuel.gph:.1f} gal/hr" if key == self.fuel.tank else "not in use"
            return f"{side} tank {self.fuel.gal[key]:.1f} gal, {used}", \
                ("" if key == self.fuel.tank else "click: switch to this tank   ") + "wheel: add or drain 1 gal   Shift: 5"
        turn = "wheel or click left/right"
        if name == "baro":
            return f"Altimeter setting {w.baro_inhg:.2f}", f"{turn}   Shift: x10"
        if name == "tas":
            pa, oat = w.pressure_alt_ft, w.sim.oat_c       # the two numbers that line up in the top window
            mark = photo_panel.tas_ring_temp(self.tas_factor, pa)
            return f"Pressure altitude {round(pa, -1):,.0f} ft, outside air {oat:.0f} C", \
                ("set: read true airspeed under the needle" if abs(mark - oat) < 1.5 else
                 f"turn until {pa / 1000:.1f} on the ring is at {oat:.0f} C (now at {mark:.0f} C)   Shift: x10")
        if name == "bar":
            return f"Miniature airplane {self.bar_deg:+.1f} deg", f"{turn}   Shift: x10"
        if name == "obs":
            return f"Course {r.nav1.obs_deg:03.0f}", f"{turn}   Shift: x10"
        if name == "dg":
            shown = round(w.sim.state.heading_deg - w.magvar + self.dg_error + w.systems.dg_offset) % 360 or 360
            return f"Heading indicator {shown:03d}", \
                f"{turn}: set it to the compass, wings level   Shift: x10"
        if name == "hdg" and (w.ap.roll_engaged or w.gps_follow):
            return f"Autopilot heading {w.ap.heading_bug:03.0f}", f"{turn}   Shift: x10"
        if name == "hdg":
            return f"Steer heading {(w.manual_heading - w.magvar) % 360:03.0f}", f"{turn}   Shift: x10"
        if name == "alt":
            if w.ap.roll_engaged:
                return f"Autopilot altitude {w.ap.alt_preselect:.0f} ft", f"{turn}   Shift: 500 ft"
            return f"Fly to {w.sim.target_altitude + w.altimeter_error_ft:.0f} ft", f"{turn}   Shift: 500 ft"
        if name == "vs":
            hint = f"{turn}   Shift: 500 fpm"
            if not w.ap.roll_engaged:
                v = w.sim.target_vs
                return "Vertical speed by hand" + (f" {v:+.0f} fpm" if v else ""), hint
            if w.ap.vertical is not autopilot.Vert.VS:
                return "Autopilot vertical speed: not engaged", f"{turn}: engage VS"
            return f"Autopilot vertical speed {w.ap.vs_target:+.0f} fpm", hint
        if unit == "turn":
            off = "disconnects the autopilot" if w.ap.roll_engaged else "stops following the plan" if w.gps_follow else ""
            if key == "level":
                return "Wings level", off
            way = "left" if key[-1] == "l" else "right"
            return (f"Half standard rate turn {way} (4 minutes)" if key.startswith("half") else f"2-minute turn {way}"), off or "click the airplane to level the wings"
        if name == "ias":
            return f"Airspeed target {w.ias_target:.0f} kt", f"{turn}   Shift: x2"
        return name, ""

    # -- drawing ----------------------------------------------------------
    @property
    def fuel_status(self) -> str:
        """For the top bar, as the enlarged GNS covers the gauges."""
        return f"FUEL {'LEFT' if self.fuel.tank == 'l' else 'RIGHT'} {self.fuel.gal[self.fuel.tank]:.0f} GAL"

    def xpdr_text(self) -> str | None:
        return self.entry.ljust(4, "-") if self.entry else None

    def xpdr_function(self, alt_ft: float) -> tuple[str, str]:
        t = self.w.t
        return _XPDR_FUNCS[self.func], (f"FL{max(0, round(alt_ft / 100)):03d}", hms(t),
                                        hms(self.xtimer.elapsed(t)))[self.func]

    def draw_lit(self, dst, pp) -> None:
        """Audio-panel lamps and timer displays."""
        test, a, lit = self._clock() < self._test_until, self._audio, self.w.systems.powered("audio")
        for name, (x, y) in _LAMP_AT.items():
            on = test and lit
            if a is not None and lit and not on:
                on = a.hears(name) if name in ("com1", "com2", "nav1", "nav2") else name in ("mic1", "mic2") and a.mic == "com" + name[3]
            if on:
                q = pp.rect((x, y, 20, 5))
                q.h = max(2, q.h)
                pygame.draw.rect(dst, (150, 255, 120), q, border_radius=1)
        t = self.w.t
        for tm, box in zip(self.timers, LCDS):
            q = pp.rect(box)
            pygame.draw.rect(dst, _LCD, q, border_radius=max(1, round(4 * pp.k)))
            edge = max(1, round(5 * pp.k))                 # the bezel's shadow on the glass
            for n in range(edge):
                c = tuple(round(v * (.62 + .38 * n / edge)) for v in _LCD)
                pygame.draw.line(dst, c, (q.x + 1, q.y + n), (q.right - 2, q.y + n))
            s = hms(tm.shown(t))
            on = _LCD_OFF if tm.ringing(t) and self._clock() % .6 < .3 else _LCD_ON       # flashes when time is up
            px = q.h * (.34 if len(s) < 6 else .25)
            for txt, c in (("".join("8" if ch.isdigit() else ch for ch in s), _LCD_OFF), (s, on)):
                pp.text(dst, txt, q.centerx, q.centery, px, c, font="DSEG7Classic-Bold.ttf")

    def draw_next(self, dst, pp) -> None:
        if self.linked:
            what, wait = self.w.xp_drive.next_action
            pp.draw_button(dst, what, lit=bool(what) and not wait, down=self._down == "next")

    def draw_hover(self, dst, pp) -> None:
        name = self.hover
        if not name or self._clock() - self._active > TIP_S:
            return
        if name != "screen":
            kind, x, y, *size = CONTROLS[name]
            if self._down == name and name != "next":
                self._shade(dst, kind, pp, x, y, size)
            if kind == "c":
                pygame.draw.circle(dst, _AMBER, (x * pp.k, y * pp.k), size[0] * pp.k, 2)
            else:
                pygame.draw.rect(dst, _AMBER, pp.rect((x, y, *size)).inflate(4, 4), 2, border_radius=5)
        head, hint = self.describe(name)
        f1, f2 = pp.font(15), pp.font(12, "B612-Regular.ttf")
        rows = [f1.render(head, True, (240, 240, 232))] + ([f2.render(hint, True, (176, 182, 188))] if hint else [])
        box = pygame.Rect(0, 0, max(i.get_width() for i in rows) + 16, sum(i.get_height() for i in rows) + 10)
        if name[:5] == "fuel:":                                # under the gauges, so they stay in view
            x, y, gw, gh = CONTROLS[name][1:]
            box.midtop = ((x + gw / 2) * pp.k, (y + gh + 14) * pp.k)
        elif self.pos[0] > 1690 * pp.k and name != "screen":   # beside the radios, not over their displays
            box.midleft = (2392 * pp.k, self.pos[1])
            if self._zoom is not None:
                box.right = 1690 * pp.k
        else:
            box.topleft = (self.pos[0] + 16, self.pos[1] + 20)
            if box.bottom > dst.get_height():
                box.bottom = self.pos[1] - 10
        box.clamp_ip(dst.get_rect())
        pygame.draw.rect(dst, (18, 20, 23), box, border_radius=5)
        pygame.draw.rect(dst, (92, 98, 104), box, 1, border_radius=5)
        y = box.y + 5
        for img in rows:
            dst.blit(img, (box.x + 8, y))
            y += img.get_height()

    @staticmethod
    def _shade(dst, kind, pp, x, y, size) -> None:
        q = pp.rect((x, y, *size)) if kind == "r" else pp.rect((x - size[0], y - size[0], 2 * size[0], 2 * size[0]))
        s = pygame.Surface(q.size, pygame.SRCALPHA)
        if kind == "r":
            pygame.draw.rect(s, (0, 0, 0, 90), s.get_rect(), border_radius=4)
        else:
            pygame.draw.ellipse(s, (0, 0, 0, 90), s.get_rect())
        dst.blit(s, q)
