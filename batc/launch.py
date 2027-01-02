"""The trainer's options as the planner offers them, and the command line they make.

``OPTIONS`` is the one list: the page draws its tick boxes and lists from it
(``describe``), and ``arguments`` turns the choices into ``main.py`` flags. Only
what differs from the trainer's own settings file (``config.py``) is passed, so
the command stays short, and a box left empty also turns off what that file turns on.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, replace

import config
from breakout import parse_range

from .route import PlanError

PANELS = ("n7153w",)       # trainer dashboards made for one aircraft; "" is the standard one
XPLANE_MODES = (("takeover", "Follow X-Plane until I press F12"), ("drive", "Fly X-Plane's aircraft straight away"),
                ("follow", "Only follow X-Plane"))


_MILES = r"\d{1,2}(\.\d{1,2}|/[1-9]\d?)?"
FAILURE_GROUP = "Failures allowed in the next flight"


@dataclass(frozen=True, slots=True)
class Option:
    key: str                  # the trainer's own name for it (config.DEFAULTS), except "xplane"
    group: str
    label: str
    kind: str = "check"       # check | select | number | text | many (several tick boxes, one list)
    choices: tuple = ()       # (value, label[, group]) for select and many
    hint: str = ""
    off: str = ""             # check: the flag for "no", if it is not --no-<key>
    on: str = ""              # check: the flag for "yes", if it is not --<key>
    limits: tuple = ()        # number: lowest, highest
    pattern: str = r"[A-Za-z0-9][A-Za-z0-9.:-]*"      # text: what it must look like, and how to say so
    wanted: str = "type an IP address or a computer name"


def _failures() -> tuple:
    """The failures the trainer can simulate, from its own list; none if it has no such list."""
    try:
        from failures import FAILURES
    except ImportError:
        return ()
    return tuple((f.id, f.label, f.group) for f in FAILURES)


OPTIONS: tuple[Option, ...] = (
    Option("layout", "Panel and GPS", "Panel", "select",
           (("", "The aircraft's own"), ("gps", "GPS with map and HSI"), ("steam", "Six-pack"),
            ("stack", "Everything on one page (mouse)"), ("dual", "Two GPS units"), ("n7153w", "N7153W photo panel (mouse)"))),
    Option("unit", "Panel and GPS", "GPS unit", "select",
           (("", "Standard for the panel"), ("530", "GNS 530"), ("430", "GNS 430"), ("530w", "GNS 530W (WAAS, LPV)"))),
    Option("dual", "Panel and GPS", "Second GPS unit", hint="A 430 beside a 530, or a 530 beside a 430."),
    Option("terrain", "Panel and GPS", "TERRAIN page and alerts"),
    Option("gns_startup", "Panel and GPS", "GPS units start up first", hint="They begin with their startup pages, as just switched on."),
    Option("no_device", "Controls", "No IFR-1 (keyboard and mouse)", off="--device"),
    Option("manual", "Controls", "Steer by hand from the start", hint="Otherwise the aircraft follows the GPS until you take over."),
    Option("ap_test", "Controls", "Autopilot power-up test"),
    Option("ap_course", "Controls", "HSI course pointer", "select",
           (("manual", "As I set it"), ("auto", "Follows the course"))),
    Option("altitude", "Flight", "Starting altitude (ft)", "number", hint="Blank starts at the cruise altitude.", limits=(0, 60000)),
    Option("ceiling", "Flight", "Ceiling at the destination (ft)", "text", pattern=r"\d{1,5}(-\d{1,5})?", wanted="type feet, such as 300 or 200-600",
           hint="Blank is its METAR. A range such as 200-600 picks one you are not told."),
    Option("visibility", "Flight", "Visibility at the destination (miles)", "text", hint="Blank is its METAR. For example 1/2, or 0.5-2.",
           pattern=rf"{_MILES}(-{_MILES})?", wanted="type miles, such as 1/2 or 0.5-2"),
    Option("time_warp", "Flight", "Time warp", "select", (("1", "Normal"), ("5", "5 times"), ("10", "10 times"), ("20", "20 times"))),
    Option("wx_auto_refresh", "Flight", "Keep METARs and TAFs up to date"),
    Option("flight_log", "Flight", "Keep a flight log", on="--flight-log"),
    Option("gdl90", "Tablet and X-Plane", "Send position to a tablet"),
    Option("gdl90_discover", "Tablet and X-Plane", "Find ForeFlight by itself"),
    Option("gdl90_host", "Tablet and X-Plane", "Tablet address", "text", hint="Blank sends to every device on the network."),
    Option("xplane", "Tablet and X-Plane", "\"Fly in trainer + X-Plane\" starts by", "select", XPLANE_MODES),
    Option("xplane_host", "Tablet and X-Plane", "X-Plane's PC", "text", hint="Blank is this PC."),
    Option("failures", FAILURE_GROUP, "", "many"),
    Option("failure_count", FAILURE_GROUP, "How many of them happen", "number", hint="Blank is one.", limits=(1, 20)),
    Option("failure_window", FAILURE_GROUP, "When, minutes into the flight", "text", hint="Blank is 5-45. One number is that minute, 0 is at once.",
           pattern=r"\d{1,3}(-\d{1,3})?", wanted="type two numbers, such as 5-45, or one"),
    Option("failure_alert", FAILURE_GROUP, "Name it and open its checklist", "select",
           (("late", "Once I have had time to notice"), ("now", "At once"), ("never", "Never"))),
)


def options() -> list[Option]:
    """``OPTIONS``, with the failures filled in, or left out where the trainer has none."""
    found = _failures()
    return [replace(o, choices=found) if o.key == "failures" else o
            for o in OPTIONS if found or o.group != FAILURE_GROUP]


def _settings_file() -> dict:
    try:
        return config.load_config()
    except (OSError, ValueError, RuntimeError):       # the trainer reports a broken file itself
        return {}


def _base(o: Option, file_cfg: dict):
    """What the trainer does when the planner says nothing."""
    if o.kind == "many":
        v = file_cfg.get(o.key, ())
        return [x for x in (re.split(r"[,\s]+", v) if isinstance(v, str) else map(str, v)) if x]
    if o.key in ("xplane", "altitude"):               # the planner's own choices
        return "takeover" if o.key == "xplane" else ""
    if o.key in ("layout", "unit"):                   # "" leaves it to the aircraft, then to the trainer
        return ""
    v = file_cfg.get(o.key, config.DEFAULTS[o.key])
    if o.kind == "check":
        return bool(v)
    if o.kind in ("text", "number") and v == config.DEFAULTS[o.key]:
        return ""
    return str(v)


def clean(raw: dict | None, file_cfg: dict | None = None) -> dict:
    """Every option with a usable value: ``raw`` where it is given, the trainer's own setting elsewhere."""
    raw = raw if isinstance(raw, dict) else {}
    file_cfg = _settings_file() if file_cfg is None else file_cfg
    out = {}
    for o in options():
        v = raw.get(o.key)
        if v is None:
            out[o.key] = _base(o, file_cfg)
        elif o.kind == "check":
            out[o.key] = bool(v)
        elif o.kind == "many":
            out[o.key] = [c[0] for c in o.choices if isinstance(v, list) and c[0] in v]
        elif o.kind == "select":
            out[o.key] = str(v) if str(v) in [c[0] for c in o.choices] else _base(o, file_cfg)
        elif o.kind == "number":
            text = str(v).strip().replace(",", "")
            if text and not (text.isdecimal() and o.limits[0] <= int(text) <= o.limits[1]):
                raise PlanError(f"{o.label}: type a whole number from {o.limits[0]} to {o.limits[1]}, or leave it blank.")
            out[o.key] = text
        else:
            text = str(v).strip()
            if text and not re.fullmatch(o.pattern, text):
                raise PlanError(f"{o.label}: {o.wanted}, or leave it blank.")
            if o.key == "failure_window" and "-" in text and int(text.split("-")[0]) > int(text.split("-")[1]):
                raise PlanError(f"{o.label}: put the smaller number first.")
            if o.key in ("ceiling", "visibility"):
                try:
                    parse_range(text, o.label)
                except ValueError as exc:
                    raise PlanError(f"{exc}.") from None
            out[o.key] = text
    return out


def describe(chosen: dict | None) -> dict:
    """What the page needs to draw the section."""
    return {"values": clean(chosen),
            "options": [{"key": o.key, "group": o.group, "label": o.label, "kind": o.kind, "hint": o.hint,
                         "choices": o.choices} for o in options()]}


def panel_of(chosen: dict, aircraft_panel: str = "") -> str:
    """The panel to ask for: the one picked, or else the aircraft's; "" leaves it to the trainer."""
    return chosen["layout"] or aircraft_panel


def arguments(chosen: dict | None, *, aircraft_panel: str = "", xplane: bool = False) -> list[str]:
    """``main.py`` flags for these choices."""
    file_cfg = _settings_file()
    c = clean(chosen, file_cfg)
    panel = panel_of(c, aircraft_panel)
    c["dual"] = c["dual"] or panel == "dual"
    if panel in PANELS and c["dual"]:
        raise PlanError("The N7153W panel has one GPS unit. Untick \"Second GPS unit\", or pick another panel.")
    cmd = ["--layout", panel] if panel else []
    unit = c["unit"] or ("430" if panel in PANELS else "")       # what that aircraft has
    if unit:
        cmd += ["--unit", unit]
    by_key = {o.key: o for o in options()}
    for key, value in c.items():
        o = by_key[key]
        flag = "--" + key.replace("_", "-")
        if key.startswith("failure_") and not c["failures"]:
            continue                                          # nothing for them to apply to
        if key in ("layout", "unit", "altitude", "xplane") or value == _base(o, file_cfg):
            continue
        if o.kind == "check":
            cmd.append((o.on or flag) if value else (o.off or flag.replace("--", "--no-", 1)))
        elif o.kind == "many":
            cmd += [flag, ",".join(value)]
        else:
            cmd += [flag, value or str(config.DEFAULTS[key])]
    mode = c["xplane"] if xplane else ""
    for key, wanted in (("xplane_feed", mode in ("takeover", "follow")), ("xplane_drive", mode in ("takeover", "drive"))):
        flag = key.replace("_", "-")
        if wanted:
            cmd.append("--" + flag)
        elif file_cfg.get(key):
            cmd.append("--no-" + flag)
    return cmd
