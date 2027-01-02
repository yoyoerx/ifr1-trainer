"""main.py - wire the trainer together and run the loop.

    python main.py --plan "KBOS PVD KJFK" --wind 300/25
    python main.py --no-device            # keyboard-fly (no IFR-1 needed)
    python main.py --layout steam         # start on the steam-gauge panel
    python main.py --xplane-feed          # take live ownship position from a running X-Plane
    python main.py --winds-aloft "3000:280/20/-05 9000:300/35/-15 18000:310/55/-30"
    python main.py --wx-station KBOS      # fly a fetched/cached winds-aloft forecast
                                           # (fetch first: python -m datasrc.wx winds-aloft KBOS)
    python main.py --time-warp 5          # start at 5x sim speed (keys 1-4 change it live)
    python main.py --gdl90 --gdl90-discover   # broadcast GDL90, then auto-switch to a
                                           # discovered ForeFlight tablet's unicast address
    python main.py --dual                 # a 530 on FMS1 + a 430 on FMS2, stacked on screen
    python main.py --unit 430 --dual      # a 430 on FMS1 + a 530 on FMS2

Loop (~30 Hz): drain IFR-1 events -> route by mode (FMS -> GPS, COM/NAV -> radio
tuning, XPDR -> squawk, AP row -> autopilot) -> guidance (autopilot | GPS follow
| manual heading) -> sim.step -> instruments -> render.

IFR-1 mode-selector routing (`route_event`):
  FMS1/FMS2  outer=page group (no wrap), inner=page, KNOB=CRSR, DCT/ENT/CLR/MNU;
             DCT opens the Select Direct-To page (knob types the ident); AP row
             becomes bezel keys: AP=CDI HDG=OBS NAV=MSG APR=FPL ALT=VNAV VS=PROC
             With --dual, FMS1 and FMS2 drive two independent GNS units (their
             own flight plan/cursor/nav state - both start on the same plan,
             then diverge); without it, both positions fly the one unit.
             (MSG's on-screen box/annunciator only ever reflects FMS1's queue;
             FMS2's MSG key still acks its own queue, it just has no box yet.)
  COM1/COM2/NAV1/NAV2/XPDR  the KNOB press toggles a latched "shift" (a UI hint
             shows what it does; it clears when the mode selector moves):
    COM1  normal knob=MHz/kHz + SWAP flip;  shift: knob=heading bug
    COM2  normal knob=MHz/kHz + SWAP flip;  shift: knob=altimeter setting
    NAV1/2 normal knob=MHz/kHz + SWAP flip; shift: knob turns the OBS/CRS card
          (NAV1's CRS knob is also the "external OBS selector" the Pilot's
           Guide refers to - with CDI source GPS and OBS mode on, it sets
           the GPS's own OBS course too, not just NAV1's VOR/ILS course)
    XPDR  normal inner=digit value, outer=digit select (underlined);
          SWAP=IDENT pulse;  shift: knob=transponder mode
  AP         outer=ALT select (100 ft), inner=VS (100 fpm); AP-row buttons=modes

Keyboard (works alongside or instead of the IFR-1; "Shift+x" = hold Shift):

  Flight controls
    arrows        manual heading -/+ 5      target altitude -/+ 500 ft
    , .           target IAS -/+ 5 kt
  GNS 530 pages
    PgUp PgDn     page within the group (small knob)
    Shift+PgUp/PgDn  page GROUP: NAV -> WPT -> AUX -> NRST (large knob) - the
                  only keyboard route to WPT/AUX (incl. Weather, Charts)/NRST
    TAB           CRSR (cursor on/off)     D  Direct-To entry page
    R             PROC (approach/SID/STAR selector)
    [ ]           map range out / in       Home  Default NAV page
    S             suspend            V  CDI source (GPS/VLOC)
    B             OBS on/off         - =  OBS course -/+ 1 (Shift x10)
    M             messages
    U             (--dual only) swap which unit the GNS-page keys above
                  drive - FMS1 or FMS2; an annunciator shows "KBD FMS2"
  Switches and checklists
    /             open or close the window; in it 1-8 work the switches and
                  up/down turn the checklists
    \\             fly the loaded approach again: 1-3 choose where from
  Radios / autopilot
    o O           NAV1 OBS -/+              k p   NAV2 OBS -/+
                  (also sets the GPS's OBS course when CDI source=GPS and
                   OBS mode is on - see the NAV1 shift note above)
    Q             dial a radio: digits, ENTER puts it in standby; Q again or
                   left/right: COM1 COM2 NAV1 NAV2 XPDR (see _tuner_key)
    E             hear COM2 on/off (Shift+E: COM1)
    T             transmit on COM1/COM2
    I J           COM1 / COM2 volume up (with Shift: down)
    F7 F8         hear the NAV1 / NAV2 Morse ident on/off
    F9 F10        NAV1 / NAV2 ident volume up (with Shift: down)
    H             NAV1 CDI<->HSI            F11   COM1 emergency 121.5
    A             AP master
    F1 F2 F3 F4 F5 F6   HDG NAV APR REV ALT VS
    g             GPSS toggle                9 0   AP VS knob -/+
  View / session
    L             layout (gps -> steam -> stack -> gps, or -> dual too with --dual)
    Z             (--layout n7153w) enlarge the GNS 430 screen, or click it
    1 2 3 4       time warp 1x/5x/10x/20x (see TIME_WARP_LEVELS)
    ESC           quit
"""

from __future__ import annotations

import math
import argparse
import os
import sys
import threading
import time
from dataclasses import replace

from navmath import Point, along_track_nm, angle_diff, cross_track_nm, destination, great_circle_nm, initial_bearing, norm360, \
    point_on_runway, runway_distance_nm, wind_triangle

import navdata
import config as config_mod
import gns530 as gns530_mod
import gns430 as gns430_mod
import instruments as instr
import performance
import sim_model as simmod
import windsaloft
from breakout import Lookout, Sky, parse_range
from autopilot import STD_RATE_DPS as _STD_RATE_DPS, Autopilot, Vert
from radios import RadioStack
from terrain import GroundGrid, Obstacles, TerrainGrid, TerrainUnit
import failures
import radios as radios_mod
import restart as restart_mod


TIME_WARP_LEVELS = (1, 5, 10, 20)   # keyboard 1/2/3/4; see _on_key and run()'s sub-tick loop
_GROUND_CHECK_NM = 8.0           # an airport this close gives the ground level where the terrain data has none
_RUNWAY_FLAT_NM, _RUNWAY_BLEND_NM = 0.25, 1.0     # see World._ground_ft
_RESTART_NOTE_S = 20.0           # how long the line with the new heading and altitude stays
_XP_TAKEOVER_MIN_KT = 50.0       # F12: below this X-Plane is still on the ground


# --------------------------------------------------------------------------- #
# config
# --------------------------------------------------------------------------- #
class Config:
    def __init__(self, c: dict):
        self.plan = str(c["plan"]).split() if c["plan"] else []
        self.approach = str(c.get("approach", "")).split()  # [ICAO, IDENT, TRANSITION?]
        self.no_device = bool(c["no_device"])
        self.xplane_feed = bool(c["xplane_feed"])
        self.xplane_drive = bool(c.get("xplane_drive", False))
        self.xplane_host = str(c["xplane_host"])
        self.gdl90_discover = bool(c.get("gdl90_discover", False))
        self.gdl90 = bool(c["gdl90"]) or self.gdl90_discover  # discovery implies sending
        self.gdl90_host = str(c["gdl90_host"])
        self.gdl90_port = int(c["gdl90_port"])
        self.wind_from, self.wind_kt = _parse_wind(c["wind"])
        self.winds_aloft = _parse_winds_aloft(c.get("winds_aloft", ""))
        self.wx_region = str(c.get("wx_region", ""))
        self.wx_station = str(c.get("wx_station", ""))
        self.wx_auto_refresh = bool(c.get("wx_auto_refresh", False))
        self.wx_metar_minutes = float(c.get("wx_metar_minutes", 20.0))
        self.wx_taf_minutes = float(c.get("wx_taf_minutes", 60.0))
        self.wx_winds_aloft_minutes = float(c.get("wx_winds_aloft_minutes", 60.0))
        self.ceiling = parse_range(c.get("ceiling", ""), "ceiling")
        self.visibility = parse_range(c.get("visibility", ""), "visibility")
        self.tas = float(c["tas"])
        self.altitude = float(c["altitude"])
        self.fuel_burn = float(c.get("fuel_burn", 0.0))
        self.gps_follow = not bool(c["manual"])
        self.ap_course = str(c.get("ap_course", "manual")).lower()   # manual | auto
        if self.ap_course not in ("manual", "auto"):
            raise ValueError(f"ap_course must be 'manual' or 'auto', not {self.ap_course!r}")
        self.layout = str(c["layout"])
        self.unit = str(c["unit"])
        self.dual = bool(c.get("dual", False))
        self.gns_startup = bool(c.get("gns_startup", False))
        self.terrain = bool(c.get("terrain", False))
        self.ap_test = bool(c.get("ap_test", False))
        self.failures = failures.parse_ids(c.get("failures", ""))
        self.failure_count = int(c.get("failure_count", 1))
        self.failure_window = failures.parse_window(c.get("failure_window", "5-45"))
        self.failure_alert = str(c.get("failure_alert", "late")).lower()
        if self.failure_alert not in failures.ALERT_MODES:
            raise ValueError(f"failure_alert must be one of {', '.join(failures.ALERT_MODES)}, not {self.failure_alert!r}")
        self.headless = bool(c["headless"])
        self.flight_log = bool(c.get("flight_log", True))
        self.time_warp = int(c.get("time_warp", 1)) if int(c.get("time_warp", 1)) in TIME_WARP_LEVELS else 1


def _parse_wind(s):
    if not s:
        return 0.0, 0.0
    try:
        a, b = s.replace("@", "/").split("/")
        return float(a) % 360.0, float(b)
    except ValueError:
        return 0.0, 0.0


def _parse_winds_aloft(s):
    """--winds-aloft "ALT:DIR/SPD[/TEMPC] ..." -> a WindsAloftProfile, or None.
    A malformed value is reported and ignored (falls back to --wind) rather
    than aborting the run."""
    if not s:
        return None
    try:
        return windsaloft.parse_cli(s)
    except ValueError as exc:
        print(f"note: ignoring --winds-aloft ({exc})")
        return None


def parse_args(argv=None) -> Config:
    S = argparse.SUPPRESS
    p = argparse.ArgumentParser(description="Octavi IFR-1 GNS 530 / 430 trainer")
    p.add_argument("--config", default=None, help="path to octavi.toml / octavi.json")
    p.add_argument("--plan", default=S, help='fix idents, e.g. "KBOS BOS PVD"')
    p.add_argument("--approach", default=S,
                   help='load a CIFP approach: "ICAO IDENT [TRANSITION]", e.g. "KASE RNV-F"')
    p.add_argument("--wind", default=S, help="DIR/SPD, e.g. 300/25")
    p.add_argument("--winds-aloft", dest="winds_aloft", default=S,
                   help='multi-altitude wind (+ optional temp) profile, overrides --wind: '
                        '"ALT:DIR/SPD[/TEMPC] ..." e.g. '
                        '"3000:280/20/-05 9000:300/35/-15 18000:310/55/-30"')
    p.add_argument("--wx-region", dest="wx_region", default=S,
                   help="obsolete and ignored: the NWS retired its regional winds-aloft "
                        "(FB) tables on 2026-11-03; use --wx-station alone")
    p.add_argument("--wx-station", dest="wx_station", default=S,
                   help="airport/navaid whose cached winds-aloft forecast to fly with "
                        "(python -m datasrc.wx winds-aloft IDENT), e.g. KBOS")
    p.add_argument("--wx-auto-refresh", dest="wx_auto_refresh", action="store_true", default=S,
                   help="keep re-fetching METAR/TAF (for the flight plan's airports) and, "
                        "with --wx-station, winds-aloft in the background while running "
                        "(opt-in: this is the one place the trainer talks to the network "
                        "on its own, on a timer - see --wx-*-minutes)")
    p.add_argument("--wx-metar-minutes", dest="wx_metar_minutes", type=float, default=S,
                   help="METAR refresh interval in minutes (default: 20)")
    p.add_argument("--wx-taf-minutes", dest="wx_taf_minutes", type=float, default=S,
                   help="TAF refresh interval in minutes (default: 60)")
    p.add_argument("--wx-winds-aloft-minutes", dest="wx_winds_aloft_minutes", type=float,
                   default=S, help="winds-aloft refresh interval in minutes (default: 60)")
    p.add_argument("--ceiling", default=S, metavar="FT",
                   help="ceiling above the landing airport instead of its METAR's, e.g. 300; a range such as 200-600 "
                        "picks one you are not told")
    p.add_argument("--visibility", default=S, metavar="SM",
                   help="visibility at the landing airport in statute miles, e.g. 1/2 or 0.5-2; default: its METAR")
    p.add_argument("--tas", default=S)
    p.add_argument("--altitude", default=S)
    p.add_argument("--fuel-burn", dest="fuel_burn", type=float, default=S, metavar="GPH",
                   help="fuel burn in cruise on the n7153w panel, gal/hr (default: 10, from the handbook)")
    p.add_argument("--layout", default=S, choices=("gps", "steam", "stack", "dual", "n7153w"),
                   help="panel to start on; n7153w is the photo panel of that Cherokee, with a "
                        "GNS 430 unless --unit says otherwise")
    p.add_argument("--unit", default=S, choices=("530", "430", "530w"),
                   help="GPS unit to model: GNS 530, GNS 430, or the WAAS GNS 530W (LPV / L/VNAV glidepath, "
                        "angular approach scaling, 2 nm en-route CDI) - the FMS1 unit in --dual")
    p.add_argument("--dual", action="store_true", default=S,
                   help="run a second GNS unit (the other of 530/430) as FMS2, e.g. a real "
                        "530/430 stack: --unit 530 --dual puts a 530 on FMS1, a 430 on FMS2. "
                        "Implies --layout dual unless --layout is also given.")
    p.add_argument("--ap-test", dest="ap_test", action="store_true", default=S,
                   help="the autopilot runs its power-up test (30 s) each time it is switched on, as the real one does")
    p.add_argument("--terrain", action="store_true", default=S,
                   help="the GPS units have the TERRAIN option: its page, colors and alerts (not every unit has it)")
    p.add_argument("--gns-startup", dest="gns_startup", action="store_true", default=S,
                   help="the GPS units begin with their startup pages, as just switched on, instead of already running")
    p.add_argument("--no-device", dest="no_device", action="store_true", default=S)
    p.add_argument("--manual", action="store_true", default=S,
                   help="start with GPS-follow off")
    p.add_argument("--ap-course", dest="ap_course", choices=("manual", "auto"), default=S,
                   help="what the HSI course pointer shows on a GPS leg or a localizer: 'manual' (default) "
                        "= the course you set with the NAV1 CRS knob (the 530 prompts 'Set course to "
                        "###'); 'auto' = it follows the GPS desired track or the beam. Display only: "
                        "the autopilot uses the knob only on a VOR")
    p.add_argument("--xplane-feed", dest="xplane_feed", action="store_true", default=S,
                   help="take live ownship position from X-Plane over UDP")
    p.add_argument("--xplane-drive", dest="xplane_drive", action="store_true", default=S,
                   help="fly X-Plane's aircraft from the trainer, so tools that watch X-Plane "
                        "(BeyondATC) follow this flight; with --xplane-feed, start by following "
                        "X-Plane and press F12 to take over")
    p.add_argument("--xplane-host", dest="xplane_host", default=S,
                   help="X-Plane host for the position feed (default 127.0.0.1)")
    p.add_argument("--gdl90", action="store_true", default=S,
                   help="broadcast ownship as GDL90 for a tablet EFB")
    p.add_argument("--gdl90-host", dest="gdl90_host", default=S,
                   help="GDL90 destination (default 255.255.255.255 broadcast)")
    p.add_argument("--gdl90-port", dest="gdl90_port", type=int, default=S)
    p.add_argument("--gdl90-discover", dest="gdl90_discover", action="store_true", default=S,
                   help="listen for ForeFlight's own UDP broadcast (port 63093) and switch "
                        "from --gdl90-host to a direct unicast once a tablet answers; "
                        "implies --gdl90")
    p.add_argument("--no-flight-log", dest="flight_log", action="store_false", default=S,
                   help="do not record this flight in data/logs/flights")
    p.add_argument("--failures", default=S, metavar="ID,ID",
                   help="what may fail in flight: " + ", ".join(failures.IDS) + " (default: nothing)")
    p.add_argument("--failure-count", dest="failure_count", type=int, default=S, metavar="N",
                   help="how many of --failures happen, picked at random (default: 1)")
    p.add_argument("--failure-window", dest="failure_window", default=S, metavar="MIN-MAX",
                   help="minutes of flight between which each one starts, at random (default: 5-45)")
    p.add_argument("--failure-alert", dest="failure_alert", choices=failures.ALERT_MODES, default=S,
                   help="when the trainer names the failure: at once, late (default: once you have had time to notice), or never")
    p.add_argument("--headless", action="store_true", default=S,
                   help="run a few frames then exit")
    p.add_argument("--time-warp", dest="time_warp", type=int, choices=TIME_WARP_LEVELS,
                   default=S, help="starting simulation speed multiplier "
                        "(1/5/10/20, keys 1-4 change it while running; default 1)")
    # The opposites, for turning off what the settings file turns on. The planner uses them (batc/launch.py).
    for key in ("wx_auto_refresh", "dual", "ap_test", "terrain", "gns_startup", "manual", "xplane_feed", "xplane_drive",
                "gdl90", "gdl90_discover"):
        p.add_argument("--no-" + key.replace("_", "-"), dest=key, action="store_false", default=S, help=S)
    p.add_argument("--device", dest="no_device", action="store_false", default=S, help=S)
    p.add_argument("--flight-log", dest="flight_log", action="store_true", default=S, help=S)
    args = p.parse_args(argv)
    file_cfg = config_mod.load_config(getattr(args, "config", None))
    cli = {k: v for k, v in vars(args).items() if k != "config"}
    merged = config_mod.merge(cli, file_cfg)
    if merged.get("dual") and "layout" not in cli and "layout" not in file_cfg:
        merged["layout"] = "dual"          # --dual's own default, unless --layout overrides it
    if merged.get("layout") == "n7153w" and "unit" not in cli and "unit" not in file_cfg:
        merged["unit"] = "430"             # what the aircraft has
    if merged.get("layout") == "n7153w" and "tas" not in cli and "tas" not in file_cfg:
        merged["tas"] = 119.0              # a Cherokee 180 in cruise, as in the planner
    return Config(merged)


# --------------------------------------------------------------------------- #
# world
# --------------------------------------------------------------------------- #
def _initial_position(db, gns):
    wps = gns.fpl.waypoints
    if len(wps) >= 2:
        brg = initial_bearing(wps[0].pos, wps[1].pos)
        # 2.0 nm out along the departure bearing - but never past the first
        # waypoint itself. A short first leg (e.g. an airport with a VOR of
        # the same name sitting under a mile away, like KBOS -> BOS) would
        # otherwise place ownship beyond the leg's own endpoint, so the GPS
        # sequences past it before the sim has even taken its first step.
        leg_nm = great_circle_nm(wps[0].pos, wps[1].pos)
        off_nm = min(2.0, leg_nm * 0.5)
        return destination(wps[0].pos, brg, off_nm), brg
    if wps:
        return wps[0].pos, 0.0
    apt = db.airport("KBOS") or next(iter(db.airports.values()), None)
    return (apt.pos if apt else Point(42.36, -71.01)), 0.0


def _load_cached_winds_aloft(station: str):
    """--wx-station: read the profile for the forecast hour nearest now out of
    a winds-aloft fetch already cached by `python -m datasrc.wx winds-aloft
    STATION` (or by --wx-auto-refresh's background poller; data is never
    pulled from the network inside the trainer loop - see ARCHITECTURE.md's
    "Data fetch is a separate CLI" principle). ``None`` (falls back to
    --wind) if nothing usable is cached, with a note explaining why."""
    try:
        from datasrc.wx import default_data_root, load_winds_aloft_profile
        profile = load_winds_aloft_profile(default_data_root(), station)
    except Exception as exc:                  # noqa: BLE001 - best-effort convenience
        print(f"note: could not read cached winds aloft for {station} ({exc})")
        return None
    if profile is None:
        print(f"note: no cached winds-aloft data for {station} "
              f"- run: python -m datasrc.wx winds-aloft {station}")
        return None
    print(f"winds aloft: {station} forecast from cache "
          f"({len(profile.levels)} level{'s' if len(profile.levels) != 1 else ''})")
    return profile


def _cached_metars(db, root=None) -> list[tuple]:
    """``(airport, METAR fields)`` of every METAR cached in the last few hours.
    Whatever downloaded them (the planner, `datasrc.wx`, --wx-auto-refresh), this only reads."""
    from datasrc import wx
    root = root or wx.default_data_root()
    out = []
    for path in (wx.wx_dir(root) / "metar").glob("*_latest.json"):
        try:
            payload = wx.load_latest(root, "metar", path.name.removesuffix("_latest.json"))
            age = wx.staleness_minutes(payload)
            m = payload["stations"][0]
            apt = db.airport(m["station"])
            if apt is not None and age is not None and age <= _METAR_MAX_AGE_MIN:
                out.append((apt, m))
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            continue                               # half-written or odd file: do without it
    return out


def _cached_pressures(db, root=None) -> list[tuple[Point, float]]:
    """``(airport position, altimeter setting)`` from the cached METARs."""
    return [(apt.pos, round(m["altim_inhg"], 2)) for apt, m in _cached_metars(db, root) if m.get("altim_inhg")]


def _cached_skies(db, root=None) -> list[Sky]:
    """Ceiling and visibility from the cached METARs that give them."""
    from datasrc import wx
    out = []
    for apt, m in _cached_metars(db, root):
        raw = str(m.get("raw") or "")
        ceiling, vis = wx.ceiling_ft(raw), wx.visibility_sm(raw)
        if ceiling is not None or vis is not None:
            out.append(Sky(apt.ident, apt.pos, float(apt.elev_ft or 0.0), ceiling, vis))
    return out


def _wx_station_point(db, ident: str):
    """``(IDENT, lat, lon)`` for a --wx-station ident from the loaded nav
    data (airport first, then navaid/fix), or ``None`` if it isn't there."""
    ident = ident.strip().upper()
    hit = db.airport(ident) or next(iter(db.find(ident)), None)
    return None if hit is None else (ident, hit.pos.lat, hit.pos.lon)


def _local_magvar(db, pos):
    """Ownship magnetic variation, east-positive. WMM model first; if the
    coefficient file is missing, fall back to the nearest navaid's declination."""
    try:
        import wmm
        d = wmm.declination(pos.lat, pos.lon)
        if d is not None:
            return d
    except Exception:                         # noqa: BLE001 - WMM is best-effort
        pass
    navs = db.nearest_navaids(pos, 1, ndb=False)
    return getattr(navs[0], "magvar_deg", 0.0) if navs else 0.0


def _local_dip(pos) -> float:
    """Magnetic dip at ownship, for the wet compass. 66 deg, about the middle
    of the lower 48, if the WMM file is missing."""
    try:
        import wmm
        d = wmm.inclination(pos.lat, pos.lon)
        return 66.0 if d is None else d
    except Exception:                         # noqa: BLE001 - WMM is best-effort
        return 66.0


class Frame:
    """One tick's output - everything render needs."""

    __slots__ = ("own", "nav", "panel", "nav1", "nav2", "sixpack", "panel2")

    def __init__(self, own, nav, panel, nav1, nav2, sixpack, panel2=None):
        self.own, self.nav, self.panel = own, nav, panel
        self.nav1, self.nav2, self.sixpack = nav1, nav2, sixpack
        self.panel2 = panel2          # FMS2's own CDI panel (--dual), else None


def _load_obstacles() -> Obstacles:
    """The newest cached FAA obstacle file, for --terrain."""
    from datasrc.airac import cycle_from_ident
    from datasrc.faa import cache_dir, cached_cycles, default_data_root
    root = default_data_root()
    for ident in reversed(cached_cycles(root)):
        path = cache_dir(root, cycle_from_ident(ident)) / "obstacles.csv"
        if path.exists():
            return Obstacles.load(path)
    print("note: no obstacles cached, so the TERRAIN page shows the ground only "
          "(run: python -m datasrc.faa update --kinds cifp,nasr,obstacles)")
    return Obstacles()


class World:
    systems = failures.Systems()         # the switches, and what has failed (failures.py); each World makes its own
    touchdown = ""                       # after LANDED: where and how, for the screen and the flight log

    def __init__(self, cfg: Config):
        self.db = navdata.load()
        from datetime import date
        unit = getattr(cfg, "unit", "530")
        unit_cls = (gns430_mod.Gns430 if unit == "430"
                    else gns530_mod.Gns530W if unit == "530w" else gns530_mod.Gns530)
        obstacles = _load_obstacles() if cfg.terrain else None

        def make(cls):
            if obstacles is None:
                return cls(self.db, today=date.today())
            return cls(self.db, today=date.today(), terrain=TerrainUnit(obstacles=obstacles))
        self.gns = make(unit_cls)
        if cfg.plan:
            missing = self.gns.load_flight_plan(cfg.plan)
            if missing:
                print(f"note: could not resolve {missing}")
        # --dual: a second, independent GNS unit (the other of 530/430) driven
        # by the IFR-1's FMS2 mode selector position - a real dual stack, e.g.
        # a 530 on FMS1 and a 430 on FMS2. It starts on the same flight plan
        # as FMS1 (as a freshly-crossfilled pair would in the real aircraft);
        # from there the two fly and page independently. It gets its own
        # `.update()` call each tick (see `tick()`) so its sequencing/CDI stay
        # live even though only FMS1 drives the autopilot/instrument panel.
        self.gns2 = None
        if getattr(cfg, "dual", False):
            unit2_cls = gns530_mod.Gns530 if unit_cls is gns430_mod.Gns430 else gns430_mod.Gns430
            self.gns2 = make(unit2_cls)
            if cfg.plan:
                self.gns2.load_flight_plan(cfg.plan)
            if self.gns.variant.waas == self.gns2.variant.waas:
                # crossfill: "the databases of the 400/500 series and the 400W/500W are incompatible" (500W guide p. 32)
                self.gns.partner, self.gns2.partner = self.gns2, self.gns
        self._appr_tuned = False
        self._vloc_reminded = False
        self._last_approach_freq = None
        if getattr(cfg, "approach", None):
            apt, ident, *rest = cfg.approach + ["", ""]
            n = self.gns.load_procedure(apt.upper(), ident.upper(),
                                        rest[0].upper() or None)
            print(f"approach {apt} {ident}: {n} legs loaded"
                  if n else f"approach {apt} {ident}: not found")
        start, hdg = _initial_position(self.db, self.gns)
        self.ground = GroundGrid()
        floor = self._ground_ft(start)[0] or 0.0
        if cfg.altitude <= floor:
            cfg.altitude = 500.0 * math.ceil((floor + 1500.0) / 500.0)
            print(f"note: the ground is at {floor:.0f} ft here, so the flight starts at {cfg.altitude:.0f} ft")
        winds_aloft = cfg.winds_aloft
        # only re-apply a fresher winds-aloft profile automatically (see
        # wx_auto below) when it came from the station cache in the first
        # place - an explicit --winds-aloft profile is the pilot's own
        # numbers and is never silently overwritten.
        if getattr(cfg, "wx_region", ""):
            print("note: --wx-region is obsolete and ignored (the NWS retired its regional "
                  "winds-aloft tables on 2026-11-03); --wx-station alone picks the forecast")
        self._wx_from_cache = winds_aloft is None and bool(cfg.wx_station)
        self._wx_station = cfg.wx_station.upper()
        if self._wx_from_cache:
            winds_aloft = _load_cached_winds_aloft(self._wx_station)
        self.sim = simmod.SimModel(pos=start, heading_deg=hdg, altitude_ft=cfg.altitude,
                                   tas_kt=cfg.tas, wind_from_deg=cfg.wind_from,
                                   wind_kt=cfg.wind_kt, winds_aloft=winds_aloft)
        self.sim.command(altitude=cfg.altitude, tas=cfg.tas)
        self.sim.has_power_model = cfg.layout == "n7153w" and cfg.tas <= performance.MAX_TAS_KT
        # pseudo speed manager: an IAS set-point the pilot trims with the AP-mode
        # shifted inner knob (there is no throttle model). Not commanded until it
        # is first touched, so --tas still means "hold this TAS".
        self.ias_target = round(simmod.ias_from_tas(cfg.tas, cfg.altitude))
        self._ias_managed = False
        self.start_ias = float(self.ias_target)
        self.systems = failures.Systems(cfg.failures, cfg.failure_count, cfg.failure_window, cfg.failure_alert,
                                        alt_static=cfg.layout != "n7153w", ap=cfg.layout != "n7153w",   # N7153W has neither
                                        gns2=self.gns2 is not None, avionics=cfg.layout == "n7153w")
        self.lookout = Lookout(cfg.ceiling, cfg.visibility)
        if getattr(cfg, "gns_startup", False):
            for unit in filter(None, (self.gns, getattr(self, "gns2", None))):
                unit.begin_startup()
        self.radios = RadioStack()
        if self.gns.approach_freq:            # GNS loads the ILS/VOR freq to standby
            self.radios.nav1.standby_mhz = self.gns.approach_freq
            print(f"VLOC standby -> {self.gns.approach_freq:07.3f} "
                  f"({self.gns.approach_ref or 'approach'})")
        self.ap = Autopilot(power_up_test=getattr(cfg, "ap_test", False))
        self.ap.alt_preselect = cfg.altitude
        self.ap.heading_bug = round(hdg)
        self.magvar = _local_magvar(self.db, start)
        self.mag_dip = _local_dip(start)
        self.compass = instr.WetCompass()
        self.gps_follow = cfg.gps_follow
        # Display only (F80): "manual" = the HSI pointer is what the pilot set and the 530 says "Set
        # course to ###" (Pilot's Guide p.175); "auto" slaves the pointer to the DTK / beam.
        self.ap_course = cfg.ap_course
        for rx in (self.radios.nav1, self.radios.nav2):
            rx.manual_course = self.ap_course == "manual"
        self.manual_heading = self.sim.heading
        self.hand_turn: float | None = None   # deg/s of a turn flown by hand; 0 while rolling out of it
        self.show_msg = False                 # Message page visible (MSG key / M)
        self.baro_inhg = instr.STD_INHG       # altimeter setting (COM2 shift knob)
        import scoring
        self.score = scoring.ScoreTracker()   # grades each approach flown
        self.shift_latched = False            # knob-latched modifier for the current mode
        self._last_mode = None                # mode selector position (latch resets on change)
        self.ident_timer = 0.0               # seconds left on the transponder IDENT pulse
        self.t = 0.0                          # elapsed session seconds (VLOC ident blink)
        self.paused = False                   # frozen after ground contact (see _check_ground_contact)
        self.ground_status = ""               # "" | "LANDED" | "CRASHED"

        self.feed = None
        self.feed_live = False
        if cfg.xplane_feed:
            try:
                import xplane_feed
                self.feed = xplane_feed.XPlaneFeed(host=cfg.xplane_host).open()
                print(f"X-Plane feed: listening for {cfg.xplane_host}:49000")
            except Exception as exc:               # noqa: BLE001 - feed is optional
                print(f"X-Plane feed not started ({exc}); using the built-in model.")

        self.xp_drive = None
        if getattr(cfg, "xplane_drive", False):
            try:
                import xplane_drive
                self.xp_drive = xplane_drive.XPlaneDriver(
                    host=cfg.xplane_host, sim_first=self.feed is not None).open()
                if self.feed is None:
                    self.xp_drive.engage()
                    print(f"X-Plane drive: flying the aircraft in X-Plane at {cfg.xplane_host}:49000")
                else:
                    print("X-Plane drive: following X-Plane - press F12 in flight to take over")
            except Exception as exc:               # noqa: BLE001 - X-Plane is optional
                print(f"X-Plane drive not started ({exc}).")

        self.wx_updater = None
        if cfg.wx_auto_refresh:
            try:
                import wx_auto
                point = _wx_station_point(self.db, self._wx_station) if self._wx_station else None
                if self._wx_station and point is None:
                    print(f"note: {self._wx_station} not in the nav data - "
                          "winds aloft will not auto-refresh")
                self.wx_updater = wx_auto.WxAutoUpdater(
                    stations=self.gns.wx_station_idents,
                    winds_station=(lambda: point) if point else None,
                    on_winds_aloft=self._reload_cached_winds_aloft if self._wx_from_cache else None,
                    metar_s=cfg.wx_metar_minutes * 60.0,
                    taf_s=cfg.wx_taf_minutes * 60.0,
                    winds_s=cfg.wx_winds_aloft_minutes * 60.0,
                ).start()
                print(f"weather auto-refresh: METAR/{cfg.wx_metar_minutes:.0f}min "
                      f"TAF/{cfg.wx_taf_minutes:.0f}min" +
                      (f" winds-aloft/{cfg.wx_winds_aloft_minutes:.0f}min ({point[0]})"
                       if point else ""))
            except Exception as exc:               # noqa: BLE001 - auto-refresh is optional
                print(f"weather auto-refresh not started ({exc}).")

    def _reload_cached_winds_aloft(self) -> None:
        """`wx_auto`'s on-winds-aloft callback: after a background refetch,
        pull the newer profile out of the cache and hand it to the sim -
        only wired up when the active profile itself came from the
        --wx-station cache (never overrides an explicit
        --winds-aloft). Runs on the updater's background thread; assigning
        `SimModel.winds_aloft` is a single attribute set, safe enough under
        the GIL for a hobby trainer with no other writer of that field."""
        profile = _load_cached_winds_aloft(self._wx_station)
        if profile is not None and not self.winds_by_hand:
            self.sim.set_winds_aloft(profile)

    @property
    def driving_xplane(self) -> bool:
        """True while the trainer's flight model is moving X-Plane's aircraft."""
        return self.xp_drive is not None and self.xp_drive.engaged

    def toggle_xplane_drive(self) -> None:
        """F12: hand the aircraft between X-Plane's physics and the trainer."""
        if self.xp_drive is None:
            print("X-Plane drive is off (start with --xplane-drive)")
            return
        if self.xp_drive.engaged:
            if self.feed is None:
                print("X-Plane drive: add --xplane-feed to hand the aircraft back in flight")
                return
            self.xp_drive.release()
            self.paused, self.ground_status = False, ""
            print("X-Plane drive: X-Plane has the aircraft")
            return
        st = self.feed.state if self.feed is not None else None
        if st is None:
            print("X-Plane drive: no position from X-Plane yet")
            return
        if st.gs_kt < _XP_TAKEOVER_MIN_KT:
            print("X-Plane drive: the trainer cannot taxi - take off in X-Plane first")
            return
        self._sync_sim_from(st)
        # level off from what X-Plane was flying; an engaged autopilot re-commands next tick
        self.sim.command(altitude=self.sim.level_altitude, tas=self.sim.tas, clear_vs=True)
        self._ias_managed = False
        land = self.ground.elevation_ft(st.pos) if self.ground else None
        self._above_ground = land is None or st.altitude_ft > land     # X-Plane's ground can be a little lower than the data
        self.xp_drive.engage()
        print("X-Plane drive: the trainer has the aircraft")

    def press_sim_action(self) -> None:
        """The n7153w panel's button: have the simulator side taxi, take off or land."""
        if self.xp_drive is None:
            return
        if self.driving_xplane and self.feed is None:      # could not follow what it then does
            print("X-Plane drive: add --xplane-feed to hand the aircraft back in flight")
            return
        if self.xp_drive.press_action() and self.driving_xplane:
            self.toggle_xplane_drive()

    def _sync_sim_from(self, st) -> None:
        """Keep the fallback model parked on the live position so a feed dropout
        does not teleport the aircraft."""
        self.sim.pos = st.pos
        self.sim.heading = st.heading_deg
        self.sim.altitude = st.altitude_ft
        self.sim.tas = max(st.tas_kt, 1.0)
        self.manual_heading = st.heading_deg
        self.hand_turn = None
        self.sim.set_turning(st.turn_rate_dps)
        self.sim.set_climbing(st.vs_fpm)
        # track the live speed so the set-point does not jump on a feed dropout
        self.ias_target = round(simmod.ias_from_tas(self.sim.tas, self.sim.altitude))
        if self._ias_managed:                  # keep the sim's IAS hold in step
            self.sim.command(ias=self.ias_target)

    def set_ias_target(self, ias_kt: float) -> None:
        """Trim the pseudo speed manager (AP-mode shifted inner knob, or the
        ,/. keys). Engages an IAS hold on the sim so a climb reads rising TAS/GS."""
        self.ias_target = _clamp(round(ias_kt), _IAS_MIN, _IAS_MAX)
        self._ias_managed = True
        self.sim.command(ias=self.ias_target)

    def turn_by_hand(self, dps: float) -> None:
        """Roll into a turn at ``dps`` (deg/s, + right; 3 is standard rate) that goes on until the
        wings are levelled (0). It is the pilot flying, so the autopilot lets go and the flight plan is
        not followed; the climb, descent or altitude being flown stays."""
        if self.feed_live:                     # X-Plane is flying the aircraft
            return
        if self.ap.roll_engaged:
            self.ap.disconnect()
        self.gps_follow = False
        self.hand_turn, self.manual_heading = float(dps), self.sim.heading

    def steer_by(self, deg: float) -> None:
        """Move the heading flown by hand; ends a turn begun with `turn_by_hand`."""
        if self.hand_turn is not None:
            self.hand_turn, self.manual_heading = None, self.sim.level_heading
        self.manual_heading = (self.manual_heading + deg) % 360

    def vs_by_hand(self, fpm: float) -> None:
        """Climb or descend at a set rate with the autopilot off; 0 levels off here."""
        fpm = _clamp(fpm, -_HAND_VS_MAX, _HAND_VS_MAX)
        if fpm:
            self.sim.command(vs=fpm)
        else:
            self.sim.command(altitude=self.sim.level_altitude, clear_vs=True)

    def set_engine(self, running: bool) -> None:
        """Fuel gone, or back. The pilot holds the glide and levels off, so the autopilot keeps only the steering."""
        if self.ap.roll_engaged:
            self.ap.vertical, self.ap.armed_vert = Vert.OFF, None
        (self.sim.start_engine if running else self.sim.stop_engine)()

    # -- air pressure and the altimeter ------------------------------
    pressure_inhg = instr.STD_INHG            # actual sea-level pressure here
    _pressure_known = False                   # a METAR has been found
    _pressures: tuple | list = ()             # _cached_pressures, re-read every minute
    _pressures_t = -1e9

    @property
    def altimeter_error_ft(self) -> float:
        """Indicated minus true altitude: 0 with the altimeter set to the local pressure."""
        return instr.altimeter_error_ft(self.baro_inhg, self.pressure_inhg)

    @property
    def pressure_alt_ft(self) -> float:
        """What the altimeter would read at 29.92, whatever it is set to."""
        return self.sim.altitude + instr.altimeter_error_ft(instr.STD_INHG, self.pressure_inhg)

    def _update_pressure(self, pos, dt: float) -> None:
        """Follow the nearest METAR's altimeter setting; 29.92 when there is none."""
        if self.t - self._pressures_t >= _METAR_REREAD_S:
            self._pressures_t = self.t
            self._pressures = _cached_pressures(self.db)
        near = min(((great_circle_nm(pos, p), v) for p, v in self._pressures), default=None)
        if near is None or near[0] > _METAR_MAX_NM:
            return
        if not self._pressure_known:
            # the flight begins with the altimeter set, unless the pilot has already turned it
            if abs(self.baro_inhg - self.pressure_inhg) < 0.005:
                self.baro_inhg = near[1]
            self.pressure_inhg, self._pressure_known = near[1], True
            return
        step = _PRESSURE_SLEW * dt             # gradual, so a new station is not a jump in altitude
        self.pressure_inhg += _clamp(near[1] - self.pressure_inhg, -step, step)

    # -- what is in sight out of the window --------------------------
    lookout = None                            # breakout.Lookout
    _skies: tuple | list = ()                 # _cached_skies, re-read every minute
    _skies_t = -1e9

    def _look_out(self, st) -> None:
        if self.lookout is None:
            return
        airport, runway = self.gns.landing_target()
        if airport is not None and self.t - self._skies_t >= _METAR_REREAD_S:
            self._skies_t = self.t
            self._skies = _cached_skies(self.db)
        self.lookout.update(st.pos, st.altitude_ft, st.heading_deg, airport, runway, self._skies)

    def _tell_units(self, st, wind) -> None:
        """What the units get from other equipment: the altitude, for the airspace alarms, and the wind, for the map."""
        for unit in (self.gns, self.gns2):
            if unit is not None:
                unit.own_alt_ft, unit.wind = st.altitude_ft, wind

    def _update_terrain(self, st, dt: float) -> None:
        for unit in (self.gns, self.gns2):
            if unit is not None and unit.terrain is not None:
                unit.update_terrain(st.altitude_ft, getattr(st, "vs_fpm", 0.0) or 0.0, dt)

    def tick(self, dt: float) -> Frame:
        self.t += dt
        self.ap.tick(dt)
        if self.ident_timer > 0.0:
            self.ident_timer = max(0.0, self.ident_timer - dt)
            self.radios.xpdr.identing = self.ident_timer > 0.0

        ext = None
        if self.feed is not None:
            self.feed.poll()
            ext = None if self.driving_xplane else self.feed.state
        self.feed_live = ext is not None
        self._update_pressure((ext or self.sim.state).pos, dt)
        self._step_systems(ext or self.sim.state, dt)
        self._look_out(ext or self.sim.state)

        if ext is not None:
            st = ext
            self._sync_sim_from(st)
            mv = self.feed.magvar_deg
            if mv is not None:
                self.magvar = mv
            self.radios.resolve(self.db, st.pos, st.altitude_ft, track_deg=st.track_deg,
                                nav1_prefer_ident=self.gns.approach_ref,
                                nav2_prefer_ident=self.gns2.approach_ref if self.gns2 else "")
            self._tell_units(st, None)
            nav = self.gns.update(st.pos, st.track_deg, st.gs_kt, dt)
            self._auto_vloc(nav)
            self._apply_tunes()
            if self.gns2 is not None:          # FMS2: stays live, doesn't drive AP/instruments
                self.gns2.update(st.pos, st.track_deg, st.gs_kt, dt)
            self._update_terrain(st, dt)
            n1 = instr.nav_head(self.radios.nav1, st.pos, st.altitude_ft, st.gs_kt, self.magvar)
            n2 = instr.nav_head(self.radios.nav2, st.pos, st.altitude_ft, st.gs_kt, self.magvar)
            own_i = instr.Ownship(st.pos, st.track_deg, st.heading_deg, st.gs_kt,
                                  st.altitude_ft, self.magvar)
            panel = self._panel(own_i, nav)
            sp = self._six_pack(st, dt)
            self._score(_guidance(nav), st, panel, n1, dt)
            return Frame(st, nav, panel, n1, n2, sp, self._panel2(own_i))

        st = self.sim.state
        self.radios.resolve(self.db, st.pos, st.altitude_ft, track_deg=st.track_deg,
                            nav1_prefer_ident=self.gns.approach_ref,
                            nav2_prefer_ident=self.gns2.approach_ref if self.gns2 else "")
        self._tell_units(st, self.sim.current_wind())
        nav = self.gns.update(st.pos, st.track_deg, st.gs_kt, dt)
        self.gns.check_course_select(self._gps_pointer(), self.magvar)
        self._auto_vloc(nav)
        self._apply_tunes()
        if self.gns2 is not None:              # FMS2: stays live, doesn't drive AP/instruments
            self.gns2.update(st.pos, st.track_deg, st.gs_kt, dt)
        self._update_terrain(st, dt)
        n1 = instr.nav_head(self.radios.nav1, st.pos, st.altitude_ft, st.gs_kt, self.magvar)
        n2 = instr.nav_head(self.radios.nav2, st.pos, st.altitude_ft, st.gs_kt, self.magvar)

        # a WAAS unit's LPV / L/VNAV glidepath is what NAV APR couples to while the CDI is on GPS
        gp = self.gns.glidepath(st.altitude_ft) if hasattr(self.gns, "glidepath") else None
        gp_live = bool(gp is not None and gp.valid and self.gns.navigating and getattr(nav, "cdi_source", "GPS") == "GPS")
        gp_dev = gp.vdev if gp is not None else 0.0
        if self.ap.roll_engaged or self.gps_follow:
            self.hand_turn = None
        if self.ap.roll_engaged:                 # RDY (no roll mode yet) leaves the pilot flying
            # it works in altimeter feet: the selected and the held altitude are what the altimeter reads
            cmd = self.ap.update(
                _guidance(nav), replace(st, altitude_ft=st.altitude_ft + self.altimeter_error_ft), self.magvar, dt=dt,
                vloc_course_deg=self.radios.nav1.course_deg,   # the beam on a localizer, the OBS card on a VOR
                vloc_deflection=n1.deflection, vloc_valid=n1.valid,
                gs_deflection=gp_dev if gp_live else n1.gs_deflection,
                # the ILS's glideslope only with the CDI on VLOC: on GPS the tuned ILS drives no needle
                gs_valid=gp_live or (n1.gs_valid and getattr(nav, "cdi_source", "GPS") == "VLOC"),
                gs_angle_deg=gp.gpa_deg if gp_live else 3.0,
                vloc_is_loc=bool(getattr(self.radios.nav1, "is_localizer", False)),
            )
            self._apply(self._run_away(cmd))
        elif self.gps_follow:
            self.sim.command(turn_rate=_STD_RATE_DPS)
            self.sim.follow_leg(_guidance(nav))
        elif self.hand_turn is not None:
            self.manual_heading = self.sim.heading           # hold whatever it comes level on
            self.sim.command(turn=self.hand_turn)
            if not self.hand_turn and not self.sim.state.turn_rate_dps:
                self.hand_turn = None
        else:
            self.sim.command(heading=self.manual_heading, turn_rate=_STD_RATE_DPS)

        if not self.paused:
            self.sim.step(dt)
            self._check_ground_contact()
        st = self.sim.state
        own_i = instr.Ownship(st.pos, st.track_deg, st.heading_deg, st.gs_kt,
                              st.altitude_ft, self.magvar)
        panel = self._panel(own_i, nav)
        sp = self._six_pack(st, dt)
        self._score(_guidance(nav), st, panel, n1, dt)
        return Frame(st, nav, panel, n1, n2, sp, self._panel2(own_i))

    _xpdr_mode = "ALT"                        # what the transponder comes back on in
    _xpdr_was = None                          # its mode when last seen here
    _ran_away = False                         # a failed autopilot has had hold of the airplane

    def _step_systems(self, st, dt: float) -> None:
        """Run the airplane's systems, and take away what they no longer feed."""
        s, r = self.systems, self.radios
        g = self.gns
        s.ap_flying, s.mic, s.squawk = self.ap.roll_engaged, r.audio.mic, r.xpdr.code
        s.past_faf = g.cdi_source == "GPS" and _past_faf(g)
        s.on_guard = abs(getattr(r, r.audio.mic).active_mhz - 121.5) < 0.001
        self._watch_xpdr_keys()
        if not self.paused:
            s.step(dt, st.ias_kt, self.pressure_alt_ft, st.heading_deg)
        gns_on, gns2_on = s.powered("gns"), s.powered("gns2")
        r.nav1.set_dead(not (gns_on and g.awake) or s.active("nav1"), s.active("glideslope"))
        r.nav2.set_dead(not (gns2_on and (self.gns2 is None or self.gns2.awake)))
        r.audio.powered = s.powered("audio")
        raim = s.active("raim")
        for unit, on in ((g, gns_on), (self.gns2, gns2_on)):
            if unit is not None:
                unit.set_power(on)
                unit.set_no_fix(s.active("gps") or raim, on, "RAIM position warning" if raim else "Poor GPS coverage")
        if s.radio_dead("com1") and gns_on and not self._com_told:
            self._com_told = True
            g.messages.append("COM has failed")
        r.xpdr.set_mode(self._xpdr_mode if s.powered("xpdr") else "OFF")
        self._xpdr_was = r.xpdr.mode
        if self.ap.engaged and not s.powered("ap"):
            self.ap.disconnect()
            self.ap.engaged = False
        if self._ran_away and not self.ap.roll_engaged:       # the pilot has it back, and levels off
            self._ran_away = False
            self.manual_heading = self.sim.level_heading
            self.sim.command(altitude=self.sim.level_altitude, clear_vs=True)
        self.sim.power = s.power_factor

    score_lines: tuple[str, ...] = ()         # the grade of the approach that ended the flight, for the LANDED screen
    _graded = 0                               # how many of score.results have been announced
    _final: tuple = ((), None)                # the loaded approach, and the flight plan it was worked out from

    def _score(self, nav, st, panel, n1, dt: float) -> None:
        """Feed the approach grader, and print the grade as soon as an approach ends."""
        if self.paused and not self.ground_status:
            return
        import scoring
        g, rx = self.gns, self.radios.nav1
        plan = (getattr(g, "_proc_airport", ""), *g.fpl.waypoints)
        if plan != self._final[0]:
            from gns430_screen import approach_name
            self._final = plan, scoring.loaded_final(g, lambda ident: approach_name(ident)[0])
        final, to = self._final[1], g._active_index() if g.fpl.has_active_leg else -1
        vloc = nav.cdi_source == "VLOC"
        if final is not None:
            flown = to <= final.map_index and to >= 0 and g.fpl.waypoints[to].proc_kind == "approach"
            tuned = vloc and rx.is_localizer and rx.station_ident == g.approach_ref
            if not (flown or tuned):
                final = None
        if final is None and vloc:
            final = scoring.ils_final(rx)
        cdi = panel.cdi
        if vloc:
            glide = n1.gs_deflection if n1.gs_valid and n1.is_localizer else None
        else:
            glide = cdi.vdev if cdi.vdev_valid else None
        if self.feed_live:
            steering = "by X-Plane"
        elif self.ap.roll_engaged:
            steering = "by autopilot"
        else:
            steering = "by GPS follow" if self.gps_follow else "by hand"
        self.score.sample(scoring.Sample(
            dt, st.pos, st.altitude_ft, st.track_deg, st.gs_kt, st.ias_kt, st.vs_fpm, to_index=to,
            vectors=bool(g.dto is not None and g.dto.vtf), final=final, source=nav.cdi_source,
            course=cdi.deflection if cdi.valid else None, glide=glide, steering=steering, ground=self.ground_status))
        if not self.ground_status:
            self.score_lines = ()
        for result in self.score.results[self._graded:]:
            print(result.headline())
            if self.ground_status:
                self.score_lines = (result.headline(), *result.details())
        self._graded = len(self.score.results)

    _com_told = False

    def _watch_xpdr_keys(self) -> None:
        """The transponder's own OFF, SBY, ON and ALT keys are its power switch too, and X-Plane can turn it."""
        x, s = self.radios.xpdr, self.systems
        if self._xpdr_was is not None and x.mode == self._xpdr_was:
            return
        if x.mode == "OFF":
            s.switch["xpdr"] = False
        else:
            s.switch["xpdr"], self._xpdr_mode = True, x.mode

    def _run_away(self, cmd):
        """What a failed autopilot commands in place of ``cmd``."""
        how = self.systems.variant.get("autopilot", "")
        if not how:
            return cmd
        self._ran_away = True
        axis, _, way = how.partition(" ")
        if axis == "roll":
            return replace(cmd, heading=norm360(self.sim.heading + (-90.0 if way == "left" else 90.0)), turn_rate_dps=_STD_RATE_DPS)
        up = 1 if way == "up" else -1
        self.ap.trim = -up                        # it asks for trim against what it is doing itself
        return replace(cmd, altitude=None, vs=_RUNAWAY_FPM * up, clear_vs=False)

    vsi = None                                # instruments.VerticalSpeed, from the first tick

    def _six_pack(self, st, dt: float):
        self.vsi = self.vsi or instr.VerticalSpeed()
        sp = instr.six_pack(st, self.magvar, self.baro_inhg, self.pressure_inhg)
        return self.systems.indicate(
            replace(sp, compass_deg=self.compass.update(sp.heading_deg, st.tas_kt, self.mag_dip, dt),
                    vsi_fpm=self.vsi.update(sp.vsi_fpm, st.altitude_ft, dt)))

    # -- flying the approach again (F153) ----------------------------
    attempt = 1                               # goes up with each restart
    restart_text = ""                         # where the last one started, for the flight log
    restart_open = False                      # the `\` window
    restart_places: tuple = ()                # what it offers
    start_ias: float | None = None            # the speed the flight began at
    _restart_note, _restart_note_t = "", -1e9
    _tops = None                              # terrain.TerrainGrid, the highest ground

    def restart_blocked(self) -> str:
        """Why the airplane cannot be moved now, or ""."""
        if self.xp_drive is not None or self.feed_live:
            # X-Plane has the airplane, and ATC software following it would see it jump
            return "Not while linked to X-Plane: go around and ask ATC for vectors."
        iaf, faf = restart_mod.approach_fixes(self.gns.fpl.waypoints)
        return "" if iaf is not None or faf is not None else "No approach is loaded: pick one with PROC (R) first."

    def _find_restart(self, kind: str) -> tuple[object, int] | None:
        """The place for one of `restart.KINDS`, and the waypoint to go to; None if the approach has no such start."""
        g, wps = self.gns, self.gns.fpl.waypoints
        iaf, faf = restart_mod.approach_fixes(wps)
        i = iaf if kind == "iaf" else faf
        if i is None or (kind != "iaf" and i < 1):
            return None
        # the airport of the last procedure loaded, unless that was another airport's departure
        proc = airport = None
        for airport in (g._proc_airport, *(w.ident for w in reversed(wps[:i]) if w.kind == "apt")):
            proc = self.db.procedure(airport, wps[i].proc_ident)
            if proc is not None and any(leg.fix_ident == wps[i].ident for legs in proc.transitions.values() for leg in legs):
                break
        apt = self.db.airport(airport)
        field = float(apt.elev_ft or 0.0) if apt is not None else 0.0
        self._tops = self._tops or TerrainGrid()
        if kind == "iaf":
            place = restart_mod.before_iaf(wps, i, proc, self._tops.elevation_ft, field)
        else:
            place = restart_mod.on_vectors(kind, wps[i], g.final_course(i), proc, self._tops.elevation_ft, field,
                                           _local_magvar(self.db, wps[i].pos), self._restart_track)
        return None if place is None else (place, i)

    def _restart_ias(self) -> float:
        return _clamp(round(self.start_ias or self.ias_target), _IAS_MIN, _IAS_MAX)

    def _restart_track(self, heading: float, altitude_ft: float) -> float:
        """The track a heading will make at that altitude, in its wind and at the speed a restart begins with."""
        return simmod.ground_vector(self.sim.tas_at(self._restart_ias(), altitude_ft), heading, *self.sim.wind_at(altitude_ft))[0]

    def open_restart(self) -> None:
        self.restart_open = not self.restart_open
        found = [] if not self.restart_open or self.restart_blocked() else [self._find_restart(k) for k in restart_mod.KINDS]
        self.restart_places = tuple(f[0] for f in found if f is not None)

    def restart_choices(self) -> tuple[str, ...]:
        def text(p) -> str:
            if p.kind == "iaf":
                return f"{restart_mod.IAF_NM:.0f} nm before {p.fix}, {p.altitude_ft:,.0f} ft"
            return f"Vectors to final from the {p.kind}: heading {p.heading_mag:03.0f}, {p.altitude_ft:,.0f} ft"
        return tuple(text(p) for p in self.restart_places)

    def restart(self, kind: str) -> bool:
        """Put the airplane back to fly the loaded approach again, in the air or after LANDED / CRASHED. Fuel, failures,
        weather, radios and altimeter setting stay as they are."""
        found = None if self.restart_blocked() else self._find_restart(kind)
        self.restart_open = False
        if found is None:
            return False
        place, index = found
        getattr(self.score, "new_attempt", lambda: None)()
        self.attempt += 1
        self.magvar, self.mag_dip = _local_magvar(self.db, place.pos), _local_dip(place.pos)
        near = min(((great_circle_nm(place.pos, p), v) for p, v in self._pressures), default=None)
        if near is not None and near[0] <= _METAR_MAX_NM:
            self.pressure_inhg, self._pressure_known = near[1], True
        alt = place.altitude_ft - self.altimeter_error_ft         # so that the altimeter reads it
        if kind == "iaf":
            heading, _, _ = wind_triangle(self.sim.tas_at(self._restart_ias(), alt), place.track, *self.sim.wind_at(alt))
        else:
            heading = norm360(place.heading_mag + self.magvar)
        self.ias_target, self._ias_managed = self._restart_ias(), True
        self.sim.place(place.pos, heading, alt, self.ias_target)
        self.paused, self.ground_status, self.touchdown, self._above_ground = False, "", "", True
        self.manual_heading, self.hand_turn = heading, None
        if kind != "iaf":
            self.gps_follow = False                               # a vector is a heading, until the pilot joins the course
        self.ap.restart(round(heading - self.magvar) % 360, place.altitude_ft)
        self._appr_tuned = self._vloc_reminded = False
        self.gns.restart_approach(index, place.pos, vtf=kind != "iaf")
        if self.gns2 is not None:
            i2 = restart_mod.approach_fixes(self.gns2.fpl.waypoints)[0 if kind == "iaf" else 1]
            if i2 is not None and (kind == "iaf" or i2 >= 1):
                self.gns2.restart_approach(i2, place.pos, vtf=kind != "iaf")
        if kind == "iaf":
            self._restart_note = f"{restart_mod.IAF_NM:.0f} NM BEFORE {place.fix}, {place.altitude_ft:,.0f} FT"
        else:
            self._restart_note = f"VECTORS TO FINAL: FLY HEADING {place.heading_mag:03.0f}, MAINTAIN {place.altitude_ft:,.0f} UNTIL ESTABLISHED"
        self._restart_note_t = self.t
        self.restart_text = f"{self.attempt - 1}: {self._restart_note}"
        print(f"Restart {self.restart_text}")
        return True

    @property
    def restart_note(self) -> str:
        return self._restart_note if self.t - self._restart_note_t < _RESTART_NOTE_S else ""

    winds_by_hand = False                     # changed in SETTINGS: a new forecast no longer replaces them
    ground = None                             # terrain.GroundGrid, the ground to hit
    _above_ground = True                      # False from a start or a takeover below the data's ground until clear of it

    def _ground_ft(self, pos) -> tuple[float | None, object, bool]:
        """The ground below ``pos``, the airport whose runways are close, and whether ``pos`` is on one of them. The terrain
        data is good to about 50 ft at a runway (F91), so near one the field elevation counts, and it takes over within
        `_RUNWAY_BLEND_NM`."""
        land = self.ground.elevation_ft(pos) if self.ground else None
        best, field, on = _GROUND_CHECK_NM, None, False
        airports = [a for a in self.db.nearest_airports(pos, 4, max_nm=_GROUND_CHECK_NM) if a.elev_ft is not None]
        for apt in airports:
            for rwy in apt.runways.values():
                if rwy.length_ft:
                    true = rwy.bearing_deg + apt.magvar_deg
                    d = runway_distance_nm(rwy.threshold, true, rwy.length_ft, pos)
                    if d < best:
                        best, field = d, apt
                    on = on or (d < 0.1 and point_on_runway(rwy.threshold, true, rwy.length_ft, rwy.width_ft or 100.0, pos))
        if land is None:
            field = field or (airports[0] if airports else None)
            return (None if field is None else float(field.elev_ft)), field, on
        if field is None or best >= _RUNWAY_BLEND_NM:
            return land, None, on
        share = _clamp((best - _RUNWAY_FLAT_NM) / (_RUNWAY_BLEND_NM - _RUNWAY_FLAT_NM), 0.0, 1.0)
        return field.elev_ft + (land - field.elev_ft) * share, field, on

    def _check_ground_contact(self) -> None:
        """Freeze the sim the instant altitude reaches the ground: LANDED on a runway, CRASHED anywhere else. Only for the
        built-in flight model: an X-Plane feed knows its own terrain."""
        st = self.sim.state
        land = self.ground.elevation_ft(st.pos) if self.ground else None
        if land is not None and st.altitude_ft > land + 3000.0:
            self._above_ground = True
            return                               # high up: nothing more to work out
        ground, apt, on_runway = self._ground_ft(st.pos)
        if ground is None:
            return
        if st.altitude_ft > ground:
            self._above_ground = True
            return
        if not self._above_ground and not on_runway:
            return
        self.sim.altitude = ground               # don't show altitude below the ground that stopped it
        if on_runway and self.driving_xplane and self.feed is not None:
            # the trainer has no ground handling: X-Plane rolls out and taxis
            self.xp_drive.release()
            print(f"Touchdown at {apt.ident}: X-Plane has the aircraft")
            return
        self.ground_status = "LANDED" if on_runway else "CRASHED"
        self.touchdown = self._touchdown(apt, st) if on_runway else ""
        self.paused = True
        print(f"{self.ground_status}{f' at {apt.ident}' if apt else ''} ({st.pos.lat:.4f}, {st.pos.lon:.4f}, "
              f"{ground:.0f} ft) - simulation paused")
        if self.touchdown:
            print(self.touchdown)

    @staticmethod
    def _touchdown(apt, st) -> str:
        """Where and how it touched down: the runway, the distance past its threshold and from its centerline, the
        rate of descent and the groundspeed."""
        best = None
        for rwy in apt.runways.values():
            if not rwy.length_ft:
                continue
            true = rwy.bearing_deg + apt.magvar_deg
            if point_on_runway(rwy.threshold, true, rwy.length_ft, rwy.width_ft or 100.0, st.pos):
                off = abs(angle_diff(true, st.track_deg))               # the end it came in over, not the other one
                if best is None or off < best[0]:
                    best = off, rwy, true
        if best is None:
            return ""
        _, rwy, true = best
        far = destination(rwy.threshold, true, rwy.length_ft / 6076.115)
        along = along_track_nm(rwy.threshold, far, st.pos) * 6076.115
        side = cross_track_nm(rwy.threshold, far, st.pos) * 6076.115
        where = f"{abs(along):.0f} ft {'past' if along >= 0 else 'short of'} the threshold"
        line = "on the centerline" if abs(side) < 5 else f"{abs(side):.0f} ft {'right' if side > 0 else 'left'} of centerline"
        return (f"{apt.ident} runway {rwy.ident.removeprefix('RW')}, {where}, {line}, "
                f"{max(0.0, -st.vs_fpm):.0f} ft/min down, {st.gs_kt:.0f} kt")

    def _apply_tunes(self) -> None:
        """A frequency picked on a GNS page (NRST / WPT / NAV/COM: ENT on a highlighted frequency) goes to the STANDBY
        field of that unit's COM or VLOC window - FMS1 to COM1/NAV1, FMS2 to COM2/NAV2 (Pilot's Guide p.23)."""
        for gns, com, nav in ((self.gns, self.radios.com1, self.radios.nav1),
                              (self.gns2, self.radios.com2, self.radios.nav2)):
            for radio, mhz, label in (gns.pop_tune_requests() if gns is not None else []):
                rx = com if radio == "COM" else nav
                lo, hi = (radios_mod.COM_MIN, radios_mod.COM_MAX) if radio == "COM" else (radios_mod.NAV_MIN, radios_mod.NAV_MAX)
                if lo <= mhz <= hi:
                    rx.standby_mhz = mhz
                    print(f"{radio} standby -> {mhz:07.3f} ({label})")

    def _auto_vloc(self, nav) -> None:
        """Approach VLOC handling. On the real 530W, activating the staged VLOC
        frequency (the flip-flop / SWAP key) is ALWAYS a pilot action - so that
        only happens here when nobody is at the controls to press it (GPS-follow
        with the autopilot off). Otherwise the pilot is reminded once, near the
        FAF, if the box is still sitting on standby. The CDI GPS->VLOC auto-switch
        near the FAF once the correct frequency is actually being received is
        genuine WAAS-era 530W behaviour and always applies."""
        g = self.gns
        if not g._approach_active or not g.approach_freq:
            return
        if g.approach_freq != self._last_approach_freq:   # a new approach staged
            self._last_approach_freq = g.approach_freq
            self._appr_tuned = False
            self._vloc_reminded = False
        wps = g.fpl.waypoints
        faf_i = next((i for i, w in enumerate(wps) if w.is_faf), None)
        if faf_i is None:
            return
        to_faf_nm = None
        if g.fpl.active <= faf_i and nav is not None and getattr(nav, "valid", False):
            # rough distance-to-FAF along the plan
            to_faf_nm = getattr(nav, "dist_nm", None)
            for j in range(g.fpl.active, faf_i):
                to_faf_nm = (to_faf_nm or 0.0) + great_circle_nm(wps[j].pos, wps[j + 1].pos)
        past_faf = g.fpl.active > faf_i
        near = past_faf or (to_faf_nm is not None and to_faf_nm < 15.0)

        n1 = self.radios.nav1
        on_freq = (n1.tuned and abs(n1.active_mhz - g.approach_freq) < 0.005)
        staged = abs(n1.standby_mhz - g.approach_freq) < 0.005
        unattended = self.gps_follow and not self.ap.engaged   # nobody to press SWAP
        if near and not on_freq and staged:
            if unattended and not self._appr_tuned:
                n1.swap()                                # activate the staged freq
                self._appr_tuned = True
                on_freq = (n1.tuned and abs(n1.active_mhz - g.approach_freq) < 0.005)
                print(f"VLOC active  -> {g.approach_freq:07.3f}")
            elif not unattended and not self._vloc_reminded:
                self._vloc_reminded = True
                g.messages.append(f"TUNE VLOC {g.approach_freq:07.3f} ({g.approach_ref})")

        close = past_faf or (to_faf_nm is not None and to_faf_nm < 2.0)
        # 500W Pilot's Guide p.117-118: "When the ILS approach is activated
        # (and the correct ILS frequency is active in the VLOC window), the
        # GNS 530W automatically switches [GPS to VLOC]" - this is ILS-only.
        # A VOR/NDB-referenced approach has no such feature: the localizer's
        # course is fixed (OBS is moot), but a VOR radial's isn't - the pilot
        # must always set CRS1 themselves and press CDI to switch manually.
        if (close and on_freq and not g._auto_vloc_done and g.cdi_source == "GPS"
                and getattr(g, "approach_is_localizer", False)):
            g.toggle_cdi_source()
            g._auto_vloc_done = True
            g.messages.append(f"CDI -> VLOC ({n1.station_ident or g.approach_ref})")

    def _panel(self, own_i, nav):
        """Build the instrument panel. When the CDI source is VLOC the NAV
        receivers feed compute_panel so the CDI/HSI shows the NAV1 course; in
        GPS mode they are left out and GPS guidance drives the needle."""
        vloc = getattr(nav, "cdi_source", "GPS") == "VLOC"
        panel = instr.compute_panel(
            own_i, nav, phase=_phase_for(nav),
            nav1=_tuned_nav(self.radios.nav1) if vloc else None,
            nav2=_tuned_nav(self.radios.nav2) if vloc else None,
            gps_course_deg=self._gps_pointer(),
            gps_glidepath=self.gns.glidepath(own_i.altitude_ft) if hasattr(self.gns, "glidepath") else None,
        )
        off = self.systems.dg_offset               # the HSI's gyro
        return replace(panel, hsi_heading_deg=norm360(panel.hsi_heading_deg + off)) if off else panel

    def _gps_pointer(self) -> float | None:
        """The HSI course pointer (magnetic) a GPS-sourced CDI shows, or None when it
        is slaved to the DTK (`--ap-course auto`). It is the same NAV1 CRS card the pilot turns for
        a VOR - one pointer, whichever source is selected."""
        return self.radios.nav1.obs_deg if getattr(self, "ap_course", "auto") == "manual" else None

    def _panel2(self, own_i):
        """FMS2's instrument panel (``--dual`` only): FMS2 drives NAV2 the way
        FMS1 drives NAV1 - its own CDI source picks GPS guidance or the NAV2
        receiver, so the NAV2 head and FMS2's CDI strip follow FMS2's CDI key
        rather than FMS1's."""
        g2 = self.gns2
        if g2 is None:
            return None
        nav2 = g2.nav
        vloc = getattr(nav2, "cdi_source", "GPS") == "VLOC"
        return instr.compute_panel(
            own_i, nav2, phase=_phase_for(nav2),
            nav1=_tuned_nav(self.radios.nav2) if vloc else None,
        )

    def _apply(self, cmd) -> None:
        kw = {}
        if cmd.heading is not None:
            kw["heading"] = cmd.heading
        if cmd.altitude is not None:
            kw["altitude"] = cmd.altitude - self.altimeter_error_ft
        if cmd.vs is not None:
            kw["vs"] = cmd.vs
        elif cmd.clear_vs:
            kw["clear_vs"] = True
        # the roll-axis turn-rate limit is per mode (S-TEC POH sec.4.1); a mode with no
        # limit of its own (wings level, HDG-less) turns at the standard rate
        kw["turn_rate"] = cmd.turn_rate_dps if cmd.turn_rate_dps is not None else _STD_RATE_DPS
        self.sim.command(**kw)


def _guidance(nav):
    """What may be flown and scored: not the test values that a unit sends while it starts."""
    return type(nav)(cdi_source=nav.cdi_source) if getattr(nav, "mode", "") == "TEST" else nav


def _tuned_nav(rx):
    """Adapt a radios.NavReceiver to the instruments.TunedNav that compute_panel
    wants, so the CDI key's GPS<->VLOC toggle actually shows the NAV1 course."""
    if rx is None or not getattr(rx, "tuned", False):
        return None
    return instr.TunedNav(
        ident=getattr(rx, "station_ident", ""),
        pos=rx.station_pos,
        station_magvar_deg=getattr(rx, "station_magvar", 0.0),
        course_deg=rx.course_deg,
        card_deg=getattr(rx, "card_deg", None),
        is_localizer=getattr(rx, "is_localizer", False),
        has_dme=getattr(rx, "has_dme", False),
    )


def _phase_for(nav) -> "instr.Phase":
    dist = getattr(nav, "dist_nm", None)
    if dist is not None and dist < 3.0:
        return instr.Phase.APPROACH
    if dist is not None and dist < 30.0:
        return instr.Phase.TERMINAL
    return instr.Phase.ENROUTE


# -- backward-compatible one-shot tick (used by older tests) ---------------
def build_world(cfg: Config):
    w = World(cfg)
    return w.db, w.gns, w.sim, w.sim.state.pos


def step_once(gns, sim, dt: float, *, autopilot: bool, magvar: float):
    st = sim.state
    nav = gns.update(st.pos, st.track_deg, st.gs_kt)
    if autopilot:
        sim.follow_leg(nav)
    sim.step(dt)
    st = sim.state
    own_i = instr.Ownship(st.pos, st.track_deg, st.heading_deg, st.gs_kt, st.altitude_ft, magvar)
    panel = instr.compute_panel(own_i, nav, phase=_phase_for(nav))
    return nav, panel, st


# --------------------------------------------------------------------------- #
# IFR-1 event routing
# --------------------------------------------------------------------------- #
_AP_BTN = {
    "AP": "press_ap", "HDG": "press_hdg", "NAV": "press_nav",
    "APR": "press_apr", "ALT": "press_alt", "VS": "press_vs",
}
# In FMS1 / FMS2 the AP-row keys become GNS 530 bezel keys.
_FMS_BEZEL = {"AP": "CDI", "HDG": "OBS", "NAV": "MSG",
              "APR": "FPL", "ALT": "VNAV", "VS": "PROC"}
_BARO_MIN, _BARO_MAX = 28.00, 31.00
_METAR_MAX_AGE_MIN = 180.0      # an older METAR says nothing about the pressure now
_METAR_MAX_NM = 100.0
_PLANNER_POLL_S = 2.0         # how often to look for flights saved in the planner
_MEMORY_SAVE_S = 20.0          # how often changed settings, user waypoints and stored plans go to disk
_METAR_REREAD_S = 60.0
_PRESSURE_SLEW = 0.0005         # inHg per second: 30 ft/min on the altimeter
# Modes where a latched "shift" (toggled by the knob press) changes what the
# knobs do, and the label of that shifted function.
_SHIFT_FN = {"COM1": "HDG BUG", "COM2": "BARO", "NAV1": "CRS1",
             "NAV2": "CRS2", "XPDR": "XPDR MODE", "AP": "IAS"}
_IAS_MIN, _IAS_MAX = 40.0, 350.0
_RUNAWAY_FPM = 700.0       # a failed autopilot's pitch trim
_HAND_VS_MAX = 1600.0      # fpm, as the autopilot's limit
_IAS_STEP_KT = 5.0


def _clamp(v, lo, hi):
    return lo if v < lo else hi if v > hi else v


def _window_size(layout: str, desktop: tuple[int, int] | None) -> tuple[int, int]:
    from render import STACK_W, STACK_H, WIN_W, WIN_H
    if layout == "n7153w":
        from photo_panel import panel_size
        return panel_size(desktop)
    return (STACK_W, STACK_H) if layout == "stack" else (WIN_W, WIN_H)


def _next_layout(current: str, *, dual: bool, photo: bool = False) -> str:
    """`L` key: cycle gps -> steam -> stack -> gps, or gps -> steam -> stack
    -> dual -> gps when a second FMS unit (`--dual`) is present. An
    unrecognised starting value (e.g. `--layout dual` without `--dual`, so
    `dual` isn't offered here) resets to the front of the cycle rather than
    raising. ``photo`` adds the N7153W panel, only for a session started on it."""
    cycle = ("gps", "steam", "stack", "dual") if dual else ("gps", "steam", "stack")
    if photo:
        cycle += ("n7153w",)
    if current not in cycle:
        return cycle[0]
    return cycle[(cycle.index(current) + 1) % len(cycle)]


def _gps_obs_follows_nav1(w: World) -> bool:
    return bool(w.gns.obs_active) and w.gns.cdi_source == "GPS"


def _seed_nav1_from_gps_obs(w: World) -> None:
    """Before a NAV1 CRS knob turn in GPS OBS mode, start from the course the
    GPS is actually flying (and the GPS-slaved round head's card shows), not
    from wherever the NAV1 knob was last left. OBS mode seeds its course from
    the DTK (`GpsNav.toggle_obs`) and the keyboard -/= nudge it directly, so
    without this the first click jumped the card from that course to the
    stale knob value +/-1 instead of stepping it by one degree."""
    if _gps_obs_follows_nav1(w):
        w.radios.nav1.set_obs(norm360(w.gns.obs_course - w.magvar))


def _sync_gps_obs_from_nav1(w: World) -> None:
    """NAV1's CRS knob is the GNS's external OBS selector: while GPS-source
    OBS mode is active, the GPS OBS course follows it. The knob/card is
    MAGNETIC (`NavReceiver.obs_deg`) but `GpsNav.obs_course` is TRUE, so the
    knob value is converted with ownship's variation first - handing the
    magnetic number straight over put the GPS course (and so the round
    head's card, the GNS's "OBS ###" readout and the CDI) off from what the
    pilot dialed by the local variation (13 deg in the northeast)."""
    if _gps_obs_follows_nav1(w):
        w.gns.set_obs(norm360(w.radios.nav1.obs_deg + w.magvar))


def _fms_bezel(w: World, key: str, gns=None) -> None:
    g = gns if gns is not None else w.gns
    if key == "CDI":
        g.toggle_cdi_source()
    elif key == "OBS":
        # on the real 530 this is one physical key (OBS/SUSP): while suspended
        # (at a MAP/manual leg, or mid-hold) it releases the suspend; only
        # otherwise does it toggle OBS. `toggle_obs`'s set_obs(on=True) path
        # itself clears `suspended`, so without this branch the same press
        # both un-suspends AND drops the GPS into OBS mode.
        if g.suspended or g._hold_state is not None:
            g.toggle_suspend()
        else:
            g.toggle_obs()
    elif key == "MSG":
        # in --dual the message box/annunciator only ever reflects FMS1's
        # queue (see run()'s Scene build) - MSG on FMS2 still acks its own
        # queue so it stops re-arriving, it just has no on-screen box of its
        # own yet.
        if g is w.gns:
            w.show_msg = not w.show_msg
            if not w.show_msg:
                g.ack_messages()
        else:
            g.ack_messages()
    else:
        g.page_key(key)                    # FPL, PROC, VNAV


def route_event(ev, w: World) -> None:
    from ifr1 import Mode

    pressed = set(getattr(ev, "pressed", ()))
    outer = getattr(ev, "outer", 0)
    inner = getattr(ev, "inner", 0)
    m = getattr(ev, "mode", None)
    long_press = set(getattr(ev, "long_press", ()))

    # FMS2 drives the second unit in --dual (`w.gns2`); everywhere else - no
    # --dual, or FMS1 - it's `w.gns`, so a single-unit setup behaves exactly
    # as before (FMS1 and FMS2 both just fly the one box).
    fms_gns = w.gns2 if (m == Mode.FMS2 and w.gns2 is not None) else w.gns

    # long-press events (F8/F9): CLR-hold -> Default NAV in FMS mode, COM
    # SWAP-hold -> the 121.500 emergency channel. Real long presses now drive
    # these directly; the keyboard `Home` / `F11` shortcuts remain as a
    # no-hardware fallback.
    if "CLR" in long_press and m in (Mode.FMS1, Mode.FMS2):
        fms_gns.hold_clr()
    if "SWAP" in long_press and m in (Mode.COM1, Mode.COM2):
        (w.radios.com1 if m == Mode.COM1 else w.radios.com2).set_emergency()

    # the latched "shift" clears whenever the mode selector moves
    if m != w._last_mode:
        w._last_mode = m
        w.shift_latched = False
    if "KNOB" in pressed and (getattr(m, "name", "") in _SHIFT_FN):
        w.shift_latched = not w.shift_latched
    shift = w.shift_latched

    if m in (Mode.FMS1, Mode.FMS2):
        for b in pressed & set(_FMS_BEZEL):        # AP row -> bezel keys
            _fms_bezel(w, _FMS_BEZEL[b], fms_gns)
        fms_gns.handle_event(ev)
        return

    # every non-FMS mode: AP-row buttons drive the autopilot
    for b in pressed & set(_AP_BTN):
        getattr(w.ap, _AP_BTN[b])()

    if m in (Mode.COM1, Mode.COM2):
        radio = w.radios.com1 if m == Mode.COM1 else w.radios.com2
        if "SWAP" in pressed:
            radio.swap()
        if shift and m == Mode.COM1:              # shift latched -> heading bug
            if outer:
                w.ap.turn_heading_bug(outer * 10)
            if inner:
                w.ap.turn_heading_bug(inner)
        elif shift:                               # COM2 shift latched -> altimeter setting
            if outer:
                w.baro_inhg = _clamp(w.baro_inhg + outer * 0.10, _BARO_MIN, _BARO_MAX)
            if inner:
                w.baro_inhg = _clamp(w.baro_inhg + inner * 0.01, _BARO_MIN, _BARO_MAX)
        else:
            if outer:
                radio.tune(mhz=outer)
            if inner:
                radio.tune(khz=inner)
    elif m in (Mode.NAV1, Mode.NAV2):
        radio = w.radios.nav1 if m == Mode.NAV1 else w.radios.nav2
        if "SWAP" in pressed:
            radio.swap()
        if shift:                                 # shift latched -> CRS (OBS card)
            turned = m == Mode.NAV1 and bool(outer or inner)
            if turned:
                _seed_nav1_from_gps_obs(w)
            if outer:
                radio.turn_obs(outer * 10)
            if inner:
                radio.turn_obs(inner)
            # Pilot's Guide: "When OBS mode is selected, the pilot may set
            # the desired course... using the Select OBS Course pop-up
            # window, OR AN EXTERNAL OBS SELECTOR ON THE HSI OR CDI" - this
            # knob (NAV1's CRS selector) is that external selector, so it
            # also drives the GPS's own OBS course whenever GPS-source OBS
            # is active (NAV2's knob only ever sets its own VOR/ILS course).
            # Only on an actual turn: a bare KNOB/SWAP press used to copy the
            # stale knob value over the GPS OBS course too.
            if turned:
                _sync_gps_obs_from_nav1(w)
        else:
            if outer:
                radio.tune(mhz=outer)
            if inner:
                radio.tune(khz=inner)
    elif m == Mode.XPDR:
        if "SWAP" in pressed:                     # flip-flop key -> IDENT pulse
            w.radios.xpdr.ident()
            w.ident_timer = 18.0
        if shift:                                 # shift latched -> transponder mode
            if inner:
                w.radios.xpdr.cycle_mode(1 if inner > 0 else -1)
            if outer:
                w.radios.xpdr.cycle_mode(1 if outer > 0 else -1)
        else:
            if inner:
                w.radios.xpdr.edit_digit(w.radios.xpdr.cursor, inner)
            if outer:
                w.radios.xpdr.move_cursor(outer)
    elif m == Mode.AP:
        if outer:
            w.ap.set_preselect(max(0.0, w.ap.alt_preselect + outer * 100))   # ALT select
        if inner:
            if shift:                            # shift latched -> IAS set-point
                w.set_ias_target(w.ias_target + inner * _IAS_STEP_KT)
            else:
                w.ap.turn_vs_knob(inner)         # the modifier knob: ALT 20 ft / VS 100 fpm per detent


# --------------------------------------------------------------------------- #
# the loop
# --------------------------------------------------------------------------- #
def run(cfg: Config) -> int:
    if cfg.headless:
        os.environ["SDL_VIDEODRIVER"] = "dummy"

    import pygame
    from render import Renderer, Scene

    w = World(cfg)

    gdl90 = None
    if cfg.gdl90 and not cfg.headless:
        try:
            import gdl90_out
            gdl90 = gdl90_out.GDL90Sender(host=cfg.gdl90_host, port=cfg.gdl90_port).open()
            print(f"GDL90: broadcasting ownship to {cfg.gdl90_host}:{cfg.gdl90_port}")
        except Exception as exc:               # noqa: BLE001 - EFB output is optional
            print(f"GDL90 not started ({exc}).")

    ff_listener = None
    ff_broadcast_addr = gdl90.addr if gdl90 is not None else None   # to fall back to
    ff_target_ip = None                       # currently-unicast-targeted device, or None
    if cfg.gdl90_discover and gdl90 is not None and not cfg.headless:
        try:
            import foreflight_discovery
            ff_listener = foreflight_discovery.ForeFlightListener().open()
            print(f"ForeFlight discovery: listening on UDP "
                  f"{foreflight_discovery.DISCOVERY_PORT}")
        except Exception as exc:               # noqa: BLE001 - discovery is optional
            print(f"ForeFlight discovery not started ({exc}).")

    device = None
    if not cfg.no_device and not cfg.headless:
        try:
            from ifr1 import IFR1
            device = IFR1().open()
        except Exception as exc:               # noqa: BLE001 - device is optional
            print(f"IFR-1 not opened ({exc}); keyboard control only.")

    pygame.init()
    desktops = pygame.display.get_desktop_sizes()        # before set_mode: the real screen
    desktop = desktops[0] if desktops and not cfg.headless else None
    screen = pygame.display.set_mode(_window_size(cfg.layout, desktop))
    pygame.display.set_caption("Octavi IFR-1 trainer")
    renderer = Renderer(screen)
    clock = pygame.time.Clock()

    ui = {"layout": cfg.layout, "map_range": 20.0, "nav1_hsi": False, "running": True,
          "time_warp": cfg.time_warp, "stack_tab": "WX", "plate_filter": "ALL",
          "gns_zoom": False, "photo_panel": cfg.layout == "n7153w"}
    photo = _photo_controls(w, ui, keep_hours=ui["photo_panel"] and not cfg.headless, fuel_gph=cfg.fuel_burn)
    ident_audio = ap_audio = None
    if not cfg.headless:
        try:
            from ident_audio import AlertAudio, IdentAudio
            ident_audio = IdentAudio.open()
            ap_audio = AlertAudio(pygame.mixer)
        except Exception as exc:               # noqa: BLE001 - sound is optional
            print(f"no sound for the NAV idents and the autopilot alert ({exc})")
    t0 = time.monotonic()
    frames = 0
    nearby: list = []
    last_pos = None
    last_leds = -1
    last_driving = None
    last_layout = ui["layout"]

    memory, memory_at = None, 0.0
    planner, planner_at = None, 0.0
    if not cfg.headless:
        import unit_memory
        from datasrc.wx import default_data_root
        memory = unit_memory.UnitMemory(default_data_root() / unit_memory.FILE_NAME, (w.gns, w.gns2), getattr(w.db, "cycle", "") or "")
        ui["map_range"] = w.gns.map_range_nm
        import planner_plans
        planner = planner_plans.PlannerPlans(default_data_root() / "batc" / planner_plans.FILE_NAME, (w.gns, w.gns2))
        planner.poll()
    if cfg.layout == "n7153w" and not w.gns.sched_seeded:        # N7153W's own unit has this message in its Scheduler
        w.gns.sched_seeded = w.gns.add_reminder("SWITCH TANKS", "Periodic", 30 * 60)

    flight_log = None
    if cfg.flight_log and not cfg.headless:
        import flightlog
        from datasrc.wx import default_data_root
        flight_log = flightlog.FlightLog(default_data_root() / "logs" / "flights")

    while ui["running"]:
        dt = min(clock.tick(30) / 1000.0, 0.1)

        for unit in (w.gns, w.gns2):
            if unit is not None:
                unit.map_range_nm = ui["map_range"]      # what a turn of the knob moves the map pointer by
        for e in pygame.event.get():
            if e.type == pygame.QUIT:
                ui["running"] = False
            elif (pick := renderer.restart_click(e)) is not None:
                _choose_restart(w, ui, pick)
            elif renderer.switches_click(e, w.systems):
                continue
            elif e.type == pygame.KEYDOWN:
                _on_key(e, w, ui)
            elif e.type == pygame.MOUSEBUTTONDOWN and ui["layout"] == "stack":
                _on_stack_click(e, w, ui, renderer)
            elif e.type == pygame.MOUSEWHEEL and ui["layout"] == "stack":
                _on_stack_wheel(pygame.mouse.get_pos(), e.y, w, renderer)
            elif ui["layout"] == "n7153w":
                photo.handle(e)

        photo.tick()
        ui["map_range"] = w.gns.auto_range() or ui["map_range"]

        # `stack` and `n7153w` need meaningfully more screen than the other
        # three comfortably share (1000x640) - resize only on an
        # actual layout change, not every frame, so a manual window resize by
        # the user isn't fought every tick.
        if ui["layout"] != last_layout:
            screen = pygame.display.set_mode(_window_size(ui["layout"], desktop))
            renderer.surf = screen
            last_layout = ui["layout"]

        if device is not None:
            for ev in device.poll():
                route_event(ev, w)

        # Time warp: run N physics/nav ticks per rendered frame, each with the
        # ORIGINAL (real-time) dt, rather than one tick with an inflated dt.
        # That keeps every dt-sensitive threshold (altitude/GS capture bands,
        # waypoint sequencing, turn anticipation) exactly as fine-grained as at
        # 1x - only the render/LED/nearby-airport refresh below runs once per
        # real frame, using the last sub-tick's Frame. A live X-Plane feed sets
        # its own pace regardless (it's the real world's clock, not ours), so
        # warp has no effect while one is connected.
        # X-Plane and its ATC run in real time too, so no warp while driving it.
        warp = 1 if w.driving_xplane else max(1, int(ui.get("time_warp", 1)))
        fr = None
        for _ in range(warp):
            fr = w.tick(dt)

        now = time.monotonic() - t0            # real time: warp must not speed up the Morse
        if ident_audio is not None:
            ident_audio.update(now, w.radios)
        if ap_audio is not None:
            ap_audio.update("" if w.paused else w.ap.alert)

        if flight_log is not None:
            flight_log.sample(w, fr)
        if planner is not None and now - planner_at >= _PLANNER_POLL_S:
            planner_at = now
            planner.poll()
        if memory is not None and w.t - memory_at >= _MEMORY_SAVE_S:
            memory_at = w.t
            memory.save()

        if ff_listener is not None:
            ff_listener.poll()
            ff_target_ip = _apply_ff_discovery(gdl90, ff_listener, ff_target_ip, ff_broadcast_addr)

        if gdl90 is not None:
            gdl90.send(fr.own)

        if w.xp_drive is not None:
            w.xp_drive.send(fr.own, stopped=w.paused)
            w.xp_drive.sync_radios(w)
            if w.driving_xplane != last_driving:
                last_driving = w.driving_xplane
                pygame.display.set_caption("Octavi IFR-1 trainer - " + (
                    "flying X-Plane" if last_driving else "following X-Plane (F12 to take over)"))

        if device is not None:
            leds = w.ap.led_bitmask()
            if leds != last_leds:
                try:
                    device.set_leds(leds)
                except Exception:      # noqa: BLE001 - LED write is best-effort
                    pass
                last_leds = leds

        if last_pos is None or great_circle_nm(last_pos, fr.own.pos) > 3.0:
            nearby = _nearby(w.db, fr.own.pos, ui["map_range"])
            if not w.feed_live:                # feed supplies its own magvar
                w.magvar = _local_magvar(w.db, fr.own.pos)
            w.mag_dip = _local_dip(fr.own.pos)
            last_pos = fr.own.pos

        mname = w._last_mode.name if w._last_mode is not None else ""
        shift_hint = (f"SHIFT {_SHIFT_FN[mname]}"
                      if (w.shift_latched and mname in _SHIFT_FN) else "")
        # keyboard-only "which FMS unit" indicator (the IFR-1 shows this for
        # free via its physical FMS1/FMS2 selector position - see `mname`).
        if ui.get("kbd_fms2") and w.gns2 is not None and not shift_hint:
            shift_hint = "KBD FMS2"
        if w.radios.keys.open:
            shift_hint = w.radios.keys.text
        renderer.draw(Scene(
            own=fr.own, nav=fr.nav, panel=fr.panel, gns=w.gns, db=w.db, magvar=w.magvar,
            variant=w.gns.variant,
            map_range_nm=ui["map_range"], autopilot=w.ap.engaged or w.gps_follow,
            fps=clock.get_fps(), nearby=nearby,
            messages=w.gns.peek_messages(), show_messages=w.show_msg,
            baro_inhg=w.baro_inhg, shift_hint=shift_hint, selector_mode=mname,
            layout=ui["layout"], sixpack=fr.sixpack, nav1_head=fr.nav1, nav2_head=fr.nav2,
            nav1_hsi=ui["nav1_hsi"], ap=w.ap, radios=w.radios,
            ias_target=w.ias_target, ias_managed=w._ias_managed, t=w.t, ident_t=now,
            time_warp=warp, gns2=w.gns2,
            stack_tab=ui["stack_tab"], wind_from_deg=w.sim.current_wind()[0], wind_kt=w.sim.current_wind()[1],
            wind_aloft=w.sim.winds_aloft, wind_level=ui.get("wind_level"),
            plate_filter=ui["plate_filter"], panel2=fr.panel2,
            systems=w.systems, lookout=w.lookout, ground_status=w.ground_status, touchdown=w.touchdown,
            score_lines=w.score_lines, gns_zoom=ui["gns_zoom"], photo=photo,
            restart=w,
        ))
        pygame.display.flip()

        frames += 1
        if cfg.headless and frames >= 5:
            ui["running"] = False

    if ident_audio is not None:
        ident_audio.close()
    if ap_audio is not None:
        ap_audio.close()
    photo.save_hours()
    if device is not None:
        device.close()
    if memory is not None:
        memory.save()
    w.score.finish()
    if flight_log is not None:
        flight_log.grades(w)
        flight_log.close()
    if w.feed is not None:
        w.feed.close()
    if w.xp_drive is not None:
        w.xp_drive.close()                 # gives the aircraft back to X-Plane
    if gdl90 is not None:
        gdl90.close()
    if ff_listener is not None:
        ff_listener.close()
    if w.wx_updater is not None:
        w.wx_updater.stop()               # daemon thread; no need to block exit on join
    pygame.quit()

    for line in w.systems.debrief():
        print(line)
    results = w.score.finish()
    print(f"Approaches flown: {len(results)}" if results else "No approach flown to grade")
    for result in results:
        print("\n".join(result.lines()))
    return 0


def _apply_ff_discovery(gdl90, listener, target_ip: str | None,
                        broadcast_addr: tuple[str, int]) -> str | None:
    """Retarget ``gdl90`` (a `gdl90_out.GDL90Sender`) at whatever ForeFlight
    device ``listener`` currently considers ``primary`` - direct unicast once
    one answers, back to ``broadcast_addr`` once it goes stale (the tablet
    closed ForeFlight, walked out of range, etc.). Returns the IP now being
    targeted (``None`` if back on broadcast) for the caller to hold onto and
    pass back in next call. Pulled out of `run()`'s loop so it's a plain,
    directly testable function - no sockets, pygame, or the loop itself
    needed to exercise the retarget decision."""
    dev = listener.primary
    if dev is not None and dev.ip != target_ip:
        gdl90.addr = (dev.ip, dev.gdl90_port)
        print(f"ForeFlight discovered at {dev.ip}:{dev.gdl90_port} "
              f"({dev.app}) -> sending direct unicast")
        return dev.ip
    if dev is None and target_ip is not None:
        gdl90.addr = broadcast_addr               # the tablet went quiet - fall back
        print(f"ForeFlight discovery stale -> back to broadcast "
              f"{broadcast_addr[0]}:{broadcast_addr[1]}")
        return None
    return target_ip


def _chart_index(root, cycle, g):
    """The cycle's chart index for a plate worker thread. If this cycle's has
    not been downloaded, fetch it and return None: the pilot then sees the
    list and picks a plate."""
    from datasrc import dtpp
    records = dtpp.load_index(root, cycle)
    if records is None:
        g.messages.append("DOWNLOADING CHART LIST")
        dtpp.fetch_and_cache_metafile(root, cycle)
        g.messages.append("CHART LIST READY")
    return records


def _open_stack_plate(w: World, renderer, gns=None) -> None:
    """PLATE tab (``stack`` layout only): fetch (if not already cached) the
    selected chart and rasterize page 1 inline with `pypdfium2`. Runs off the
    main thread: a slow download must not stall the ~30 Hz loop. It writes into ``renderer._plate_cache``/``_plate_loading``/``_plate_error``,
    which `Renderer._draw_stack_plate` only ever reads."""
    g = gns if gns is not None else w.gns
    idents = g.wx_station_idents()
    if not idents:
        return
    ai = max(0, min(len(idents) - 1, g.chart_airport_sel))
    ident = idents[ai]
    chart_sel = g.chart_sel

    def worker() -> None:
        pdf_name = None
        try:
            from datasrc import dtpp
            from datasrc.airac import current_cycle
            root = dtpp.default_data_root()
            cycle = current_cycle()
            records = _chart_index(root, cycle, g)
            if records is None:
                return
            charts = dtpp.charts_for_airport(records, ident)
            if not charts:
                g.messages.append(f"NO CHARTS FOR {ident}")
                return
            chart = charts[max(0, min(len(charts) - 1, chart_sel))]
            pdf_name = chart.pdf_name
            renderer._plate_loading.add(pdf_name)
            path = dtpp.fetch_and_cache_chart(root, cycle, pdf_name)

            import pygame
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(str(path))
            try:
                page = pdf[0]
                bitmap = page.render(scale=150 / 72, rev_byteorder=True)
                try:
                    fmt = "RGBA" if bitmap.n_channels == 4 else "RGB"
                    # .copy() (not .convert(), which touches the display) -
                    # this runs off the main thread and only needs its own
                    # backing buffer, not a display-format conversion
                    surf = pygame.image.frombuffer(
                        bytes(bitmap.buffer), (bitmap.width, bitmap.height), fmt).copy()
                finally:
                    bitmap.close()
            finally:
                pdf.close()
            renderer._plate_cache[pdf_name] = surf
            renderer._plate_error.pop(pdf_name, None)
        except Exception as exc:                  # noqa: BLE001 - background, must not die
            if pdf_name:
                renderer._plate_error[pdf_name] = str(exc)
            g.messages.append(f"PLATE LOAD FAILED: {exc}")
        finally:
            if pdf_name:
                renderer._plate_loading.discard(pdf_name)

    threading.Thread(target=worker, daemon=True).start()


_WIND_DIR_STEP, _WIND_KT_STEP = 10.0, 5.0


def _stepped_wind(from_deg: float, kt: float, key: str) -> tuple[float, float]:
    """SETTINGS tab wind +/-: one step on a 10 deg / 5 kt grid. The start is
    snapped to the grid first - a winds-aloft profile interpolates to values
    like 297/23, and stepping those by exactly 10/5 kept the readout off the
    grid (307, 317, ...) for good."""
    if key in ("wind_dir:+", "wind_dir:-"):
        sgn = 1 if key.endswith("+") else -1
        snapped = round(from_deg / _WIND_DIR_STEP) * _WIND_DIR_STEP
        if snapped == from_deg or (snapped - from_deg) * sgn < 0:
            snapped += sgn * _WIND_DIR_STEP
        return norm360(snapped), kt
    if key in ("wind_kt:+", "wind_kt:-"):
        sgn = 1 if key.endswith("+") else -1
        snapped = round(kt / _WIND_KT_STEP) * _WIND_KT_STEP
        if snapped == kt or (snapped - kt) * sgn < 0:
            snapped += sgn * _WIND_KT_STEP
        return from_deg, max(0.0, snapped)
    return from_deg, kt


def _photo_controls(w: World, ui: dict, *, keep_hours: bool = False, fuel_gph: float = 0.0):
    """The N7153W panel's mouse, wired to the actions that live in this file."""
    import photo_panel
    from photo_controls import PhotoControls
    return PhotoControls(w, ui, bezel=_fms_bezel, turn_obs=_turn_nav1_obs,
                         ias_step=_IAS_STEP_KT, fuel_gph=fuel_gph, hours_file=photo_panel.ART_DIRS[0] / "hours.json" if keep_hours else None)


def _turn_nav1_obs(w: World, delta: float) -> None:
    _seed_nav1_from_gps_obs(w)
    w.radios.nav1.turn_obs(delta)
    _sync_gps_obs_from_nav1(w)


def _wind_levels(w: World) -> tuple[float, ...]:
    """The altitudes the winds-aloft editor offers: the profile's own, or a forecast's usual ones."""
    p = w.sim.winds_aloft
    return tuple(lv.alt_ft for lv in p.levels) if p is not None and len(p.levels) > 1 else windsaloft.FD_LEVELS_FT


def _edit_wind(w: World, level: float | None, key: str) -> None:
    """SETTINGS wind +/-: at one altitude, or (level None) the same wind at every altitude."""
    w.winds_by_hand = True
    if level is None:
        w.sim.set_wind(*_stepped_wind(*w.sim.current_wind(), key))
        return
    p = w.sim.winds_aloft
    if p is None or len(p.levels) < 2:                     # start from today's one wind at each level
        now = w.sim.current_wind()
        p = windsaloft.WindsAloftProfile(tuple(windsaloft.WindLevel(a, *now) for a in windsaloft.FD_LEVELS_FT))
    w.sim.set_winds_aloft(p.with_level(level, *_stepped_wind(*p.wind_at(level), key)))


def _turn_set_point(w: World, key: str, steps: int) -> None:
    """The `stack` panel's HDG, IAS and ALT set points, by button or wheel."""
    if key == "hdg":
        w.ap.turn_heading_bug(5 * steps)
    elif key == "ias":
        w.set_ias_target(w.ias_target + _IAS_STEP_KT * steps)
    elif key == "alt":
        w.ap.set_preselect(max(0.0, w.ap.alt_preselect + 100.0 * steps))


def _on_stack_wheel(pos, notches: int, w: World, renderer) -> None:
    """The mouse wheel over a set point turns it, one button step a notch; over the WX tab it scrolls the report."""
    for name, rect in renderer._stack_wheel.items():
        if rect.collidepoint(pos):
            if name == "wx":
                w.gns.wx_scroll = max(0, w.gns.wx_scroll - notches)      # the renderer holds it to the text's length
                return
            _turn_set_point(w, name, notches)
            return


def _on_stack_click(e, w: World, ui: dict, renderer) -> None:
    """MOUSEBUTTONDOWN routing for the `stack` layout - the only layout with
    any mouse surface. `Renderer._stack_layout` rebuilds `renderer._stack_hit`
    (rect name -> pygame.Rect) every frame; this just hit-tests the click
    against it and applies whichever control was hit."""
    if e.button != 1:
        return
    pos = e.pos
    for name, rect in renderer._stack_hit.items():
        if not rect.collidepoint(pos):
            continue
        if name.startswith("tab:"):
            ui["stack_tab"] = name.split(":", 1)[1]
        elif name.startswith("warp:"):
            ui["time_warp"] = int(name.split(":", 1)[1])
        elif name.startswith("wind_level:"):
            step = 1 if name.endswith("+") else -1
            levels = [None, *_wind_levels(w)]
            at = levels.index(ui.get("wind_level")) if ui.get("wind_level") in levels else 0
            ui["wind_level"] = levels[max(0, min(len(levels) - 1, at + step))]
        elif name.startswith("wind_"):
            _edit_wind(w, ui.get("wind_level"), name)
        elif name.startswith("bug:"):
            _, key, sign = name.split(":")
            _turn_set_point(w, key, 1 if sign == "+" else -1)
        elif name.startswith("wx:airport:"):
            i = int(name.rsplit(":", 1)[1])
            idents = w.gns.wx_station_idents()
            if 0 <= i < len(idents):
                w.gns.wx_sel = i
                w.gns.wx_scroll = 0             # new station - back to the top (matches
                                                 # gpsnav._page_edit's own outer-knob behavior)
        elif name.startswith("plate:airport:"):
            i = int(name.rsplit(":", 1)[1])
            idents = w.gns.wx_station_idents()
            if 0 <= i < len(idents):
                w.gns.chart_airport_sel = i
                w.gns.chart_sel = 0             # new airport - reset chart index (ditto)
        elif name.startswith("plate:chart:"):
            w.gns.chart_sel = int(name.rsplit(":", 1)[1])
        elif name.startswith("radio:"):
            _, which, action = name.split(":")
            if action == "listen":
                w.radios.audio.toggle(which)
                return
            rx_ = w.radios.com2 if which == "com2" else w.radios.nav2
            if action == "swap":
                rx_.swap()
            elif action == "mhz+":
                rx_.tune(mhz=1)
            elif action == "mhz-":
                rx_.tune(mhz=-1)
            elif action == "khz+":
                rx_.tune(khz=1)
            elif action == "khz-":
                rx_.tune(khz=-1)
        elif name.startswith("plate:filter:"):
            ui["plate_filter"] = name.split(":", 2)[2]
        elif name == "plate:load":
            # the WX/PLATE tabs are always driven by the primary unit
            # (Renderer._draw_stack_plate/_draw_aux_weather read Scene.gns,
            # which main.py's Scene() always sets to w.gns - not the
            # kbd_fms2-routed unit the GNS bezel keys use) - fetch from the
            # same unit so what loads matches what's shown
            _open_stack_plate(w, renderer, gns=w.gns)
        return


# Enroute declutter for the moving map's "nearby" fixes: each airport size
# class (Pilot's Guide p.36, `Airport.size_class`) only shows out to its own
# range, same idea as the real unit's per-category Map Setup RNG field -
# otherwise a route between two majors is wall-to-wall dinky private strips
# at any reasonable enroute map scale. None = always shown. The manual
# doesn't publish its factory-default RNG values (that's a pilot-configured
# setting on the real unit, not a fixed constant); these are the trainer's
# own reasonable choices, not a cited number.
_MAP_APT_RANGE_NM = {"Large": None, "Medium": 60.0, "Small": 15.0}


def _nearby(db, pos, rng):
    out = []
    for a in db.nearest_airports(pos, 20, max_nm=rng * 1.4):
        cap = _MAP_APT_RANGE_NM[a.size_class]
        if cap is not None and great_circle_nm(a.pos, pos) > cap:
            continue
        out.append((a.ident, a.pos, f"apt_{a.size_class.lower()}"))
        if len(out) >= 6:
            break
    for n in db.nearest_navaids(pos, 8, max_nm=rng * 1.4, ndb=True):
        if hasattr(n, "freq_khz"):                          # NdbNavaid has no freq_mhz/has_dme
            kind = "ndb"
        else:
            kind = "vordme" if getattr(n, "has_dme", False) else "vor"
        out.append((n.ident, n.pos, kind))
    return out


def _knob_key(k, g) -> bool:
    """The keyboard while the unit's knobs are in a window or on a cursor: arrows left/right turn the large knob, up/down
    the small one (in a list, up is up). False = not a key for the unit."""
    import pygame
    from ifr1 import Event, Mode

    lists = g._proc_dialog is not None or g._fpl_menu is not None or \
        (g.map_setup is not None and g.map_setup["list"] is not None)
    turns = {pygame.K_LEFT: (-1, 0), pygame.K_RIGHT: (1, 0),
             pygame.K_UP: (-1, 0) if lists else (0, 1), pygame.K_DOWN: (1, 0) if lists else (0, -1)}
    keys = {pygame.K_RETURN: "ENT", pygame.K_KP_ENTER: "ENT", pygame.K_BACKSPACE: "CLR"}
    if g.window_open or g._fpl_edit is not None or g.map_pan is not None or g.map_setup is not None:
        keys[pygame.K_ESCAPE] = "CLR"                       # with only a cursor on, ESC still quits
    if k in turns:
        g.handle_event(Event(mode=Mode.FMS1, outer=turns[k][0], inner=turns[k][1]))
    elif k in keys:
        g.handle_event(Event(mode=Mode.FMS1, pressed=(keys[k],)))
    else:
        return False
    return True


def _past_faf(g) -> bool:
    """On an approach, between its final approach fix and its missed approach point."""
    wps = g.fpl.waypoints
    faf = next((i for i, x in enumerate(wps) if x.is_faf), None)
    end = next((i for i, x in enumerate(wps) if x.is_map), None)
    return bool(g._approach_active and faf is not None and g.fpl.active > faf and (end is None or g.fpl.active <= end))


def _switches_key(k, systems) -> bool:
    """/ opens the switches and checklists; then the keys on them work the switches and up/down turn the pages."""
    import pygame
    if systems is None:
        return False
    if k in (pygame.K_SLASH, pygame.K_KP_DIVIDE) or (systems.window_open and k == pygame.K_ESCAPE):
        systems.open_window()
        return True
    if not systems.window_open:
        return False
    ch = str((k - pygame.K_KP1 + 1) % 10) if pygame.K_KP1 <= k <= pygame.K_KP0 else chr(k) if k < 128 else ""
    name = next((n for n, _, key in systems.switches if key == ch), "")
    if name:
        systems.press(name)
    elif k in (pygame.K_UP, pygame.K_DOWN):
        systems.turn_page(-1 if k == pygame.K_UP else 1)
    else:
        return False
    return True


def _choose_restart(w: World, ui: dict, n: int) -> None:
    """Choice ``n`` of the restart window, from 0; anything else only keeps the click from what lies below."""
    if 0 <= n < len(w.restart_places) and w.restart(w.restart_places[n].kind):
        ui["time_warp"] = 1


def _restart_key(k, w: World, ui: dict) -> bool:
    """\\ opens the restart window; then a digit chooses. False = not its key."""
    import pygame
    is_open = getattr(w, "restart_open", False)
    if k == pygame.K_BACKSLASH or (is_open and k == pygame.K_ESCAPE):
        w.open_restart()
        return True
    n = k - pygame.K_1 if pygame.K_1 <= k <= pygame.K_9 else k - pygame.K_KP1 if pygame.K_KP1 <= k <= pygame.K_KP9 else -1
    if not is_open or n < 0:
        return False
    _choose_restart(w, ui, n)
    return True


def _tuner_key(e, tuner) -> bool:
    """Q opens the frequency entry, which then takes the digits and the keys that finish it. False = not its key."""
    import pygame
    k = e.key
    if k == pygame.K_q:
        tuner.cycle(-1 if e.mod & pygame.KMOD_SHIFT else 1)
        return True
    if not tuner.open:
        return False
    if pygame.K_0 <= k <= pygame.K_9:
        tuner.type(str(k - pygame.K_0))
    elif pygame.K_KP1 <= k <= pygame.K_KP0:               # KP1..KP9, then KP0
        tuner.type(str((k - pygame.K_KP1 + 1) % 10))
    elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
        tuner.accept()
    elif k == pygame.K_BACKSPACE:
        tuner.backspace()
    elif k == pygame.K_ESCAPE:
        tuner.close()
    elif k in (pygame.K_LEFT, pygame.K_RIGHT):
        tuner.cycle(-1 if k == pygame.K_LEFT else 1)
    else:                                                 # the point between MHz and kHz is optional
        return k in (pygame.K_PERIOD, pygame.K_KP_PERIOD, pygame.K_COMMA)
    return True


def _on_key(e, w: World, ui: dict) -> None:
    import pygame
    from ifr1 import Event, Mode

    k = e.key
    shift = bool(e.mod & pygame.KMOD_SHIFT)

    # The keyboard has no physical FMS1/FMS2 selector, so in --dual `U`
    # toggles which unit every GNS-page key below drives (an annunciator
    # shows "FMS2" while it's the active one - see run()'s shift_hint).
    # `mode=Mode.FMS1` on the Event()s below is just which enum member
    # `handle_event` requires be "some FMS mode"; it does not mean unit 1
    # specifically - `g` is what actually selects the unit (see
    # gpsnav.GpsNav.handle_event, which only checks FMS-vs-not).
    if not w.radios.keys.open and _restart_key(k, w, ui):
        return
    if not w.radios.keys.open and _switches_key(k, getattr(w, "systems", None)):
        return
    if _tuner_key(e, w.radios.keys):
        return
    if k == pygame.K_u and w.gns2 is not None:
        ui["kbd_fms2"] = not ui.get("kbd_fms2", False)
        return
    g = w.gns2 if (ui.get("kbd_fms2") and w.gns2 is not None) else w.gns

    if g.knobs_edit and _knob_key(k, g):
        return

    if k == pygame.K_ESCAPE:
        ui["running"] = False
    elif k in (pygame.K_RETURN, pygame.K_KP_ENTER):
        # ENT on every other page (Nearest, WPT, NAV/COM, Charts, VNAV,
        # Catalog) and in the confirmation windows (F82)
        g.handle_event(Event(mode=Mode.FMS1, pressed=("ENT",)))
    elif k == pygame.K_LEFT:
        w.steer_by(-5)
    elif k == pygame.K_RIGHT:
        w.steer_by(5)
    elif k == pygame.K_UP:
        w.sim.command(altitude=w.sim.altitude + 500, clear_vs=True)
    elif k == pygame.K_DOWN:
        w.sim.command(altitude=w.sim.altitude - 500, clear_vs=True)
    elif k == pygame.K_COMMA:
        w.set_ias_target(w.ias_target - _IAS_STEP_KT)
    elif k == pygame.K_PERIOD:
        w.set_ias_target(w.ias_target + _IAS_STEP_KT)
    elif k == pygame.K_LEFTBRACKET:
        ui["map_range"] = g.turn_range(ui["map_range"], 1)
    elif k == pygame.K_RIGHTBRACKET:
        ui["map_range"] = g.turn_range(ui["map_range"], -1)
    elif k == pygame.K_n:
        w.gps_follow = not w.gps_follow
    elif k == pygame.K_l:
        ui["layout"] = _next_layout(ui["layout"], dual=w.gns2 is not None,
                                    photo=ui.get("photo_panel", False))
    elif k == pygame.K_z:
        ui["gns_zoom"] = not ui.get("gns_zoom", False)
    elif k == pygame.K_h:
        ui["nav1_hsi"] = not ui["nav1_hsi"]
    elif k == pygame.K_s:
        g.toggle_suspend()
    elif k == pygame.K_v:
        g.toggle_cdi_source()
    elif k == pygame.K_y:
        if hasattr(g, "cycle_sbas") and g.variant.waas:      # training control: 530W SBAS integrity
            print(f"SBAS integrity: {g.cycle_sbas()}")
    elif k == pygame.K_b:
        g.toggle_obs()
    elif k in (pygame.K_MINUS, pygame.K_EQUALS):
        step = (10 if shift else 1) * (1 if k == pygame.K_EQUALS else -1)
        g.nudge_obs(step)
    elif k == pygame.K_m:
        # the on-screen MSG box only ever reflects FMS1's queue (see run()'s
        # Scene build) - on FMS2 this just acks its queue, same as _fms_bezel.
        if g is w.gns:
            w.show_msg = not w.show_msg
            if not w.show_msg:
                g.ack_messages()
        else:
            g.ack_messages()
    elif k == pygame.K_HOME:
        g.hold_clr()
    elif k == pygame.K_c:
        # the CLR bezel key - closes whatever modal page/dialog is open
        # (backing "Activate?" out to editing, or the DCT/MNU page out
        # entirely), deletes the selected Flight Plan/Catalog row, or backs
        # out to Default NAV. Does NOT cancel an active Direct-To by itself
        # (F73) - `Home` above only jumps pages; this was the missing
        # keyboard route to a bare CLR press otherwise.
        g.handle_event(Event(mode=Mode.FMS1, pressed=("CLR",)))
    elif k == pygame.K_F11:
        w.radios.com1.set_emergency()
    elif k == pygame.K_f:                                         # flip-flop: standby <-> active
        (w.radios.com2 if shift else w.radios.com1).swap()
    elif k == pygame.K_w:
        (w.radios.nav2 if shift else w.radios.nav1).swap()
    elif k == pygame.K_e:
        w.radios.audio.toggle("com1" if shift else "com2")
    elif k == pygame.K_t:
        w.radios.audio.select_mic("com2" if w.radios.audio.mic == "com1" else "com1")
    elif k in (pygame.K_i, pygame.K_j):
        w.radios.audio.turn_volume("com1" if k == pygame.K_i else "com2", -1 if shift else 1)
    elif k in (pygame.K_F7, pygame.K_F8):
        w.radios.audio.toggle("nav1" if k == pygame.K_F7 else "nav2")
    elif k in (pygame.K_F9, pygame.K_F10):
        w.radios.audio.turn_volume("nav1" if k == pygame.K_F9 else "nav2", -1 if shift else 1)
    elif k == pygame.K_F12:
        w.toggle_xplane_drive()
    elif k == pygame.K_a:
        w.ap.press_ap()
    elif k == pygame.K_F1:
        w.ap.press_hdg()
    elif k == pygame.K_F2:
        w.ap.press_nav()
    elif k == pygame.K_F3:
        w.ap.press_apr()
    elif k == pygame.K_F4:
        w.ap.press_rev()
    elif k == pygame.K_F5:
        w.ap.press_alt()
    elif k == pygame.K_F6:
        w.ap.press_vs()
    elif k == pygame.K_g:
        w.ap.toggle_gpss()
    elif k == pygame.K_9:
        w.ap.turn_vs_knob(-1)
    elif k == pygame.K_0:
        w.ap.turn_vs_knob(1)
    elif k == pygame.K_o:
        _seed_nav1_from_gps_obs(w)
        w.radios.nav1.turn_obs(1 if shift else -1)
        _sync_gps_obs_from_nav1(w)                             # see the NAV1/CRS branch above
    elif k == pygame.K_k:
        w.radios.nav2.turn_obs(-1)
    elif k == pygame.K_p:
        w.radios.nav2.turn_obs(1)
    elif k == pygame.K_TAB:
        g.handle_event(Event(mode=Mode.FMS1, pressed=("KNOB",)))
    elif k == pygame.K_d:
        g.handle_event(Event(mode=Mode.FMS1, pressed=("DCT",)))   # opens the entry page
    elif k == pygame.K_r:
        _fms_bezel(w, "PROC", g)
    elif k == pygame.K_x:
        # MNU key - context-sensitive: the Flight Plan / Flight Plan Catalog
        # page menu (Invert/Copy/Sort/Delete), or - with the Select Direct-to
        # Waypoint Page open - the Direct-to Options menu ("Cancel Direct-To
        # NAV?"). Previously had no keyboard route at all.
        g.handle_event(Event(mode=Mode.FMS1, pressed=("MNU",)))
    elif k == pygame.K_PAGEUP:
        # plain = small (inner) knob: page within the group, e.g. Default NAV -> Map;
        # +Shift = large (outer) knob: page GROUP, e.g. NAV -> WPT -> AUX -> NRST -
        # the only keyboard route to the WPT/AUX/NRST pages (incl. AUX > Weather)
        # without the IFR-1's physical outer knob.
        g.handle_event(Event(mode=Mode.FMS1, outer=1 if shift else 0,
                             inner=0 if shift else 1))
    elif k == pygame.K_PAGEDOWN:
        g.handle_event(Event(mode=Mode.FMS1, outer=-1 if shift else 0,
                             inner=0 if shift else -1))
    elif pygame.K_1 <= k <= pygame.K_4:            # 1/2/3/4 -> TIME_WARP_LEVELS[0..3]
        ui["time_warp"] = TIME_WARP_LEVELS[k - pygame.K_1]


def cli() -> int:
    """Console-script entry point (`octavi-trainer`)."""
    return run(parse_args())


if __name__ == "__main__":
    sys.exit(cli())
