"""guide_pages.py - the page set, menus and cursor work of a 400 or 500 series unit.

The parts of the avionics state machine that belong to the pages: the 430's
screen (``gns430_screen.py``) has a place for every window of the GNS 430 Pilot's Guide (190-00140-00 Rev P; section numbers below are that
guide's), and so has the 530's (``gns530_screen.py``, 190-00181-00 Rev H, "530
guide" below). Where the two differ, the page sets and lists here are per unit
and `gpsnav.Variant` names the ones a unit has. `GpsNav` inherits :class:`GuidePages`, so this is the same state
machine and works on the same state. No I/O, stdlib only.
"""

from __future__ import annotations

import math
from bisect import bisect_left

from guide_extras import GuideExtras
from navdata.model import Point
from navmath import along_track_nm, destination, great_circle_nm, initial_bearing, norm360, reciprocal

# Page groups, sec. 3.1 and 7.1. FPL is the group of the FPL key: the large knob does not reach it.
PAGES_400: dict[str, list[str]] = {
    "NAV": ["Default NAV", "Map", "NAV/COM", "Position", "Satellite Status", "VNAV"],
    "WPT": ["Airport", "Airport Runway", "Airport Freq", "Airport Approach", "Airport Arrival",
            "Airport Departure", "Intersection", "NDB", "VOR", "User Waypoint"],
    "AUX": ["Flight Planning", "Utility", "Setup 1", "Setup 2"],
    "NRST": ["Nearest APT", "Nearest INT", "Nearest NDB", "Nearest VOR", "Nearest User",
             "Nearest ARTCC", "Nearest FSS", "Nearest Airspace"],
    "FPL": ["Flight Plan", "Flight Plan Catalog"],
}
KNOB_GROUPS_400 = 4

# The 530 (530 guide Table 3-1 and Figure 11-2): the satellite page also has the position, and the VNAV key has a group.
PAGES_500: dict[str, list[str]] = {
    "NAV": ["Default NAV", "Map", "NAV/COM", "Satellite Status"],
    "WPT": PAGES_400["WPT"],
    "AUX": ["Flight Planning", "Utility", "Setup"],
    "NRST": PAGES_400["NRST"],
    "FPL": PAGES_400["FPL"],
    "VNAV": ["VNAV"],
}
# The 530W has a second setup page (500W guide sec. 9)
PAGES_500W: dict[str, list[str]] = {**PAGES_500, "AUX": ["Flight Planning", "Utility", "Setup 1", "Setup 2"]}


def with_terrain(pages: dict[str, list[str]]) -> dict[str, list[str]]:
    """The page set of the same unit with TERRAIN installed: its page comes after the map (sec. 3.5 in both guides)."""
    nav = pages["NAV"]
    return {**pages, "NAV": [*nav[:2], "TERRAIN", *nav[2:]]}


_FT = 1.0 / 6076.115
# "23 different range settings from 500 feet to 2000 nautical miles" (sec. 3.4), top to bottom of the map
MAP_RANGES_NM: tuple[float, ...] = (
    500 * _FT, 1000 * _FT, 1500 * _FT, 2000 * _FT, 0.5, 1.0, 1.5, 2.0, 3.5, 5.0, 10.0, 15.0, 20.0, 35.0,
    50.0, 100.0, 150.0, 200.0, 350.0, 500.0, 1000.0, 1500.0, 2000.0)
# the 530's Default NAV page is a map too, 5 to 200 nm from the airplane to the compass arc (530 guide sec. 3.3)
NAV_RANGES_NM = tuple(r for r in MAP_RANGES_NM if 5.0 <= r <= 200.0)

# the Select Field Type window (Figure 3-6 and sec. 14.3)
FIELD_TYPES: tuple[tuple[str, str], ...] = (
    ("BRG", "Bearing"), ("CTS", "Course To Steer"), ("DIS", "Distance"), ("DTK", "Desired Track"),
    ("ESA", "Enrte Safe Alt"), ("ETA", "Est Time Arvl"), ("ETE", "Est Time Enrte"), ("GS", "Ground Speed"),
    ("MSA", "Min Safe Alt"), ("TKE", "Track Angle Err"), ("TRK", "Track"), ("VSR", "Vert Spd Reqd"),
    ("WPT", "Waypoint"), ("XTK", "Crosstrack Err"))
NAV_FIELDS = ("DIS", "DTK", "BRG", "GS", "TRK", "ETE")
MAP_FIELDS = ("WPT", "DTK", "DIS", "GS")
NAV_FIELDS_500 = ("DTK", "DIS", "GS", "ETE")            # the four corners; TRK is always at the top
MAP_FIELDS_500 = ("WPT", "DTK", "TRK", "DIS", "GS")
ORIENTATIONS = ("DTK up", "North up", "Track up")

# The Map Setup window (Table 3-4). A row is a setting: (key, its two-line label, "on"/"range"/..., first value, first text
# size or None when it has no name to show, how many presses of CLR leave it on the map). A range is the widest map range it
# shows at, 0 = Off. The guide gives no factory values: these follow its screen pictures. Not here, since the trainer
# has nothing behind them: Weather and Traffic.
MAP_SETUP: dict[str, tuple[tuple, ...]] = {
    "Map": (("orientation", ("ORIEN", "TATN"), "orientation", "Track up", None, 9),
            ("autozoom", ("AUTO", "ZOOM"), "on", False, None, 9),
            ("land", ("LAND", "DATA"), "on", True, None, 9),
            ("aviation", ("AVTN", "DATA"), "on", True, None, 9)),
    "Line": (("fpl_line", ("ACTV", "FPL"), "range", 2000.0, None, 9),
             ("lat_lon", ("LAT/", "LON"), "range", 0.0, None, 1)),
    "Waypoint": (("user", ("USER", "WPTS"), "range", 150.0, "Small", 3), ("fpl_wpt", ("FPL", "WPTS"), "range", 2000.0, "Small", 9),),
    "Airport": (("Large", ("LARGE", "APT"), "range", 200.0, "Med", 3), ("Medium", ("MEDUM", "APT"), "range", 50.0, "Small", 3),
                ("Small", ("SMALL", "APT"), "range", 20.0, "Small", 3)),
    "NAVAID": (("vor", ("VOR", ""), "range", 150.0, "Small", 3), ("ndb", ("NDB", ""), "range", 15.0, "Small", 1),
               ("int", ("INT", ""), "range", 0.0, "Small", 1)),
    "Control": (("class_b", ("CLASS", "B"), "range", 200.0, None, 2), ("class_c", ("CLASS", "C"), "range", 200.0, None, 2),
                ("class_d", ("TOWER", "ZONE"), "range", 100.0, None, 2)),
    "Airspace": (("restricted", ("RSTRC", "TED"), "range", 100.0, None, 2), ("moa", ("MOA", ""), "range", 100.0, None, 2),
                 ("other", ("OTHER", "SUA"), "range", 100.0, None, 2)),
    "City": (("city_l", ("LARGE", "CITY"), "range", 500.0, "Small", 1), ("city_m", ("MEDUM", "CITY"), "range", 10.0, "Small", 1),
             ("city_s", ("SMALL", "CITY"), "range", 5.0, "Small", 1)),
    "Road": (("freeway", ("FREE", "WAY"), "range", 200.0, None, 1), ("national", ("NATL", "HWY"), "range", 50.0, None, 1),
             ("local_hwy", ("LOCAL", "HWY"), "range", 15.0, None, 1),
             ("local_road", ("LOCAL", "ROAD"), "range", 10.0, None, 1)),
    "Other": (("states", ("STATE", "PROV"), "range", 2000.0, None, 2),
              ("water", ("RIVER", "LAKE"), "range", 200.0, "Small", 3),
              ("rail", ("RAIL", "ROAD"), "range", 10.0, None, 1),
              ("wind", ("WIND", "VECTR"), "on", False, None, 9)),
}
# the 530's taller window has the same settings in fewer groups (530 guide Figure 3-18)
MAP_SETUP_500: dict[str, tuple[tuple, ...]] = {
    "Map": MAP_SETUP["Map"],
    "Line/Road": MAP_SETUP["Line"] + MAP_SETUP["Road"],
    "Waypoint": MAP_SETUP["Waypoint"] + MAP_SETUP["Airport"] + MAP_SETUP["NAVAID"],
    "Airspace": MAP_SETUP["Control"] + MAP_SETUP["Airspace"],
    "City/Other": MAP_SETUP["City"] + MAP_SETUP["Other"],
}
_SETTINGS = {row[0]: row for rows in MAP_SETUP.values() for row in rows}
TEXT_SIZES = ("None", "Small", "Med")
OVERZOOM_NM = 10.0                  # "overzoom" below this range (the guide shows it at 5 and 3.5, not at 10) ...
NO_LAND_NM = 1.0                    # ... and "no map", without the land, below this one


def range_text(nm: float) -> str:
    if not nm:
        return "Off"
    return f"{nm * 6076.115:.0f}ft" if nm < 0.4 else f"{nm:g}nm"


# AUX pages are lists of further pages (sec. 10); False = the trainer has no data for it, shown greyed out
AUX_ITEMS: dict[str, tuple[tuple[str, bool], ...]] = {
    "Flight Planning": (("Fuel Planning", True), ("Trip Planning", True),
                        ("Density Alt / TAS / Winds", False), ("Crossfill", False), ("Scheduler", True)),
    "Utility": (("Checklists", True), ("Flight Timers", True), ("Trip Statistics", False),
                ("RAIM Prediction", False), ("Sunrise / Sunset", False), ("Software Versions", False),
                ("Database Versions", True)),
    "Setup 1": (("Airspace Alarms", True), ("CDI / Alarms", True), ("Units / Mag Var", True),
                ("Position Format", False), ("Date / Time", False)),
    "Setup 2": (("Display", False), ("Nearest Airport Criteria", False), ("COM Configuration", False)),
}
AUX_ITEMS_500: dict[str, tuple[tuple[str, bool], ...]] = {
    "Flight Planning": (("Fuel Planning", True), ("Trip Planning", True), ("Density Alt / TAS / Winds", False),
                        ("Scheduler", True), ("Crossfill", False)),
    "Utility": (("Checklists", True), ("Flight Timers", True), ("Trip Statistics", False),
                ("RAIM Prediction", False), ("Software Versions", False), ("Database Versions", True)),
    "Setup": (("CDI / Alarms", True), ("Units / Position", True), ("Date / Time", False), ("Display Backlight", False),
              ("Nearest Airport Criteria", False), ("Data Field Configuration", False), ("COM Configuration", False)),
}
AUX_ITEMS_500W: dict[str, tuple[tuple[str, bool], ...]] = {
    "Flight Planning": AUX_ITEMS_500["Flight Planning"], "Utility": AUX_ITEMS_500["Utility"],
    "Setup 1": AUX_ITEMS_500["Setup"], "Setup 2": (("SBAS Selection", True),),
}
_TERRAIN_VERSIONS = ("Terrain Database Versions", True)
WPT_PROC_KIND = {"Airport Approach": "approach", "Airport Arrival": "star", "Airport Departure": "sid"}

_IDENT_CELLS = 5                    # the identifier field of the waypoint windows
_PAN_STEP = 1.0 / 24.0              # one knob click, as a part of the map range
_PAN_LIMIT = 0.40                   # the pointer moves this far from the middle, then the map moves with it
_PAN_SNAP = 0.035                   # the pointer picks an object this close


class GuidePages(GuideExtras):
    """Mixed into `gpsnav.GpsNav`."""

    def _guide_init(self) -> None:
        self.nav_fields = list(self.variant.nav_fields)
        self.map_fields = list(self.variant.map_fields)
        self.nav_range_nm = 50.0                 # the 530's Default NAV map has a range and an auto zoom of its own
        self.nav_autozoom = False
        self._nav_zoom_hold: str | None = None
        self.field_edit: dict | None = None      # Change Fields?: {"page", "sel", "type": None | row of FIELD_TYPES}
        self.map_range_nm = 20.0                 # set by the caller, which owns the RNG key
        self.map_declutter = 0                   # 0..3, the CLR key on the Map page
        self.map_data_on = True
        self._map_defaults()
        self.map_setup: dict | None = None       # Setup Map?: {"group", "sel": 0 = GROUP, "col", "list": None | row}
        self._zoom_hold: str | None = None       # the RNG key was pressed: no auto zoom while this is the active waypoint
        self.map_pan: dict | None = None         # {"at": pointer, "centre": middle of the map, "up": true deg}
        self.map_measure = False                 # Measure Dist?: distances are from the first pointer position
        self.terrain = None                      # terrain.TerrainUnit on a unit that has TERRAIN
        self.aux_sel = 0
        self.aux_open = ""                       # the AUX list item now open
        self.closest_point: dict | None = None   # Closest Point of FPL? window: {"ident", "brg", "dis"}
        self._idents: dict[str, list[str]] = {}
        self._extras_init()

    def aux_items(self, page: str) -> tuple[tuple[str, bool], ...]:
        items = tuple((n, True) if n == "Crossfill" and self.partner is not None else (n, there)
                      for n, there in self.variant.aux_items[page])
        return items + ((_TERRAIN_VERSIONS,) if page == "Utility" and self.terrain is not None else ())

    def turn_range(self, rng: float, step: int) -> float:
        """RNG pressed: the new map range. The TERRAIN page has a range of its own."""
        if not self.awake:
            return rng
        if self.terrain is not None and self.cursor.page_name == "TERRAIN":
            self.terrain.step_range(step)
            return rng
        if self.variant.nav_ranges and self.cursor.page_name == "Default NAV":
            steps = self.variant.nav_ranges
            i = steps.index(self.default_nav_range()) + (1 if step > 0 else -1)
            self.nav_range_nm = steps[max(0, min(len(steps) - 1, i))]
            self._nav_zoom_hold = self._nav.to_ident if self._nav.valid else None
            return rng
        self._zoom_hold = self._nav.to_ident if self._nav.valid else None      # auto zoom waits for the next waypoint
        return self.variant.step_range(rng, step)

    def default_nav_range(self) -> float:
        """The range of the map on the 530's Default NAV page. Auto zoom shows the active waypoint, not under 5 nm."""
        nav, steps = self._nav, self.variant.nav_ranges
        if self.nav_autozoom and nav.valid and nav.dist_nm is not None and self._nav_zoom_hold != nav.to_ident:
            self._nav_zoom_hold = None
            self.nav_range_nm = next((r for r in steps if r >= nav.dist_nm), steps[-1])
        return self.nav_range_nm

    # -- TERRAIN (sec. 3.5 and 11): only on a unit that has it, see terrain.py ----
    def update_terrain(self, alt_ft: float, vs_fpm: float, dt: float | None = None) -> None:
        if self.terrain is None or self._pos is None:
            return
        if not self.navigating:                  # off, starting, or no position: no alerts from the last one
            self.terrain.lose_position()
            return
        near = self._terrain_runway()
        nav = self._nav
        scale = getattr(nav, "cdi_scale_nm", None)
        if self._approach_active and scale is not None and scale <= 0.95 or (near is not None and near < 5.0 and vs_fpm < 0):
            phase = "APR"
        elif near is not None and near < 5.0 and vs_fpm > 200.0:
            phase = "DEP"
        else:
            phase = "TERM" if (scale is not None and scale <= 1.0) or (near is not None and near < 5.0) else "ENR"
        self.terrain.update(self._pos, self._track, self._gs, alt_ft, vs_fpm, phase, near, dt,
                            page_shown=self.cursor.page_name == "TERRAIN")

    def _terrain_runway(self) -> float | None:
        """Distance to the nearest runway threshold of the destination, or of an airport close by."""
        found = [a for a in self.db.nearest_airports(self._pos, 8, max_nm=6.0) if a.runways and public_use(a)]
        last = self.dto.target if self.dto is not None and self.dto.fpl_index < 0 else \
            (self.fpl.waypoints[-1] if self.fpl.waypoints else None)
        if last is not None:
            dest = self.db.airport(last.ident) or self.db.airport(self._proc_airport or "")
            if dest is not None:
                found.append(dest)
        return min((great_circle_nm(self._pos, r.threshold) for a in found for r in a.runways.values()), default=None)

    def _terrain_popup_event(self, pressed: tuple) -> None:
        """The alert window: ENT goes to the TERRAIN page, CLR stays; either acknowledges (sec. 11.3)."""
        if "ENT" in pressed:
            self._close_windows()
            self._guide_page_changed()
            self.cursor.go_to("NAV", "TERRAIN")
        if set(pressed) & {"ENT", "CLR"}:
            self.terrain.acknowledge()

    def _terrain_event(self, pressed: tuple) -> bool:
        if "CLR" in pressed:
            self.terrain.aviation = not self.terrain.aviation
        return bool(set(pressed) & {"CLR", "ENT", "KNOB"})

    # -- Spell'N'Find: complete an identifier from the database (sec. 4.1) ----
    def _ident_list(self, kind: str | None) -> list[str]:
        if kind not in self._idents:
            db = self.db
            pools = {"airport": (db.airports,), "ndb": (db.ndb,), "vhf": (db.vhf,), "waypoint": (db.waypoints,)}
            self._idents[kind] = sorted({i for p in pools.get(kind, (db.airports, db.ndb, db.vhf, db.waypoints))
                                         for i in p} | (set(self.user_wpts) if kind is None else set()))
        return self._idents[kind]

    def complete_ident(self, prefix: str, kind: str | None = None) -> str:
        """The first identifier in the database that begins with ``prefix``, else ``prefix``."""
        names = self._ident_list(kind)
        i = bisect_left(names, prefix)
        return names[i] if prefix and i < len(names) and names[i].startswith(prefix) else prefix

    def _spell(self, buf, delta: int, kind: str | None = None) -> None:
        """Small knob on an identifier: step the character, then fill in the rest."""
        if not delta:
            return
        buf.scroll_char(delta)
        typed = "".join(buf.chars[:buf.cursor + 1]).rstrip()
        full = self.complete_ident(typed, kind)
        buf.chars[:] = list(full[:len(buf.chars)].ljust(len(buf.chars)))

    # -- Select Direct-to Waypoint page (sec. 4) --------------------------
    def dto_plan_idents(self) -> list[str]:
        """The FPL window: the plan's waypoints, from the next one on."""
        wps = self.fpl.waypoints
        order = wps[self.fpl.active:] + wps[:self.fpl.active] if self.fpl.has_active_leg else list(wps)
        return list(dict.fromkeys(w.ident for w in order if not w.synthetic))

    def dto_nearest_idents(self) -> list[str]:
        return [a.ident for a in self.nearest_for_page("Nearest APT")]

    def dto_entry(self, dlg=None):
        """What the Direct-to page now shows: a database entry, or the map pointer's own position."""
        dlg = dlg or self._dto_dialog
        if dlg.typed is not None:
            return dlg.typed[2]
        if dlg.entry is not None:
            return dlg.entry
        return dlg.target if dlg.target is not None else self.lookup(dlg.ident())

    def dto_course_true(self, dlg=None) -> float | None:
        dlg = dlg or self._dto_dialog
        ent = self.dto_entry(dlg)
        if dlg.course is not None:
            return dlg.course
        return initial_bearing(self._pos, ent.pos) if ent is not None and self._pos is not None else None

    def _guide_dto_event(self, pressed: tuple, outer: int, inner: int) -> None:
        dlg = self._dto_dialog
        if dlg.field in ("name", "city") and not dlg.confirming and self._dto_text_event(dlg, pressed, outer, inner):
            return
        for btn in pressed:
            if btn == "ENT":
                if dlg.field in ("fpl", "nrst"):
                    names = self.dto_plan_idents() if dlg.field == "fpl" else self.dto_nearest_idents()
                    if not names:
                        return
                    dlg.set_ident(names[dlg.row % len(names)])
                    dlg.confirming = True
                    dlg.field = "act"
                elif dlg.field == "crs":
                    dlg.confirming, dlg.field = True, "act"
                else:
                    self._confirm()
                    if self._dto_dialog is dlg:
                        dlg.field = "act" if dlg.confirming else "ident"
            elif btn == "DCT" and dlg.leg_row is not None and not dlg.confirming:
                self._leg_confirm, self._dto_dialog = {"row": dlg.leg_row}, None
            elif btn == "MNU":
                self._open_menu(["Cancel Direct-To NAV?"], [] if self.dto is not None else [0], dto=True)
            elif btn == "CLR" and dlg.field != "ident":
                dlg.confirming, dlg.field = False, "ident"
            elif btn in ("CLR", "DCT", "KNOB"):
                self._dto_dialog = None
        if self._dto_dialog is not dlg or self._fpl_menu is not None:
            return
        for _ in range(abs(outer)):
            self._dto_move(dlg, 1 if outer > 0 else -1)
        if inner:
            if dlg.field == "ident":
                dlg.target = dlg.entry = None
                dlg.course = None
                self._spell(dlg, inner)
            elif dlg.field in ("fpl", "nrst"):
                names = self.dto_plan_idents() if dlg.field == "fpl" else self.dto_nearest_idents()
                dlg.row = max(0, min(len(names) - 1, dlg.row + inner)) if names else 0
            elif dlg.field == "crs" and self.dto_course_true(dlg) is not None:
                dlg.course = norm360(self.dto_course_true(dlg) + inner)

    def _dto_move(self, dlg, step: int) -> None:
        """Large knob: through the identifier's characters, then facility name, city, FPL, NRST, CRS and Activate?."""
        if dlg.field == "ident" and 0 <= dlg.cursor + step <= min(_IDENT_CELLS - 1, len(dlg.ident())):
            dlg.cursor += step
            return
        order = ("ident", "name", "city", "fpl", "nrst", "crs", "act")
        i = max(0, min(len(order) - 1, order.index(dlg.field) + step))
        if order[i] in ("crs", "act") and self.dto_entry(dlg) is None:
            return
        dlg.field, dlg.row = order[i], 0
        dlg.confirming = dlg.field == "act"

    # -- page menus (the MENU key) -----------------------------------------
    def _open_menu(self, options: list[str], disabled=(), *, title: str = "PAGE MENU", dto: bool = False,
                   leg_row: int | None = None) -> None:
        menu = self._fpl_menu = self._menu_class(list(options), leg_row=leg_row)
        menu.disabled, menu.title, menu.dto = frozenset(disabled), title, dto
        menu.sel = next((i for i in range(len(options)) if i not in menu.disabled), 0)

    def _guide_menu(self, page: str) -> None:
        """MENU on a page. Options the trainer has nothing behind are listed, greyed out."""
        if page == "Default NAV":
            zoom = [f"{'Disable' if self.nav_autozoom else 'Enable'} Auto Zoom?"] if self.variant.nav_ranges else []
            self._open_menu(["Crossfill?", *zoom, "Change Fields?", "Restore Defaults?"], [] if self.partner is not None else [0])
            self._fpl_menu.sel = 1 + len(zoom)             # "already highlighted" (530 guide sec. 3.3)
        elif page == "Map":
            self._open_menu(["Setup Map?", "Measure Dist?", f"Data Fields {'Off' if self.map_data_on else 'On'}?",
                             "Change Fields?", "Restore Defaults?"], [] if self.map_data_on else [3])
        elif page == "TERRAIN":
            t = self.terrain
            self._open_menu([f"{'Enable' if t.inhibited else 'Inhibit'} Terrain?", f"View {120 if t.wide else 360}°?",
                             f"{'Hide' if t.aviation else 'Show'} Aviation Data?"])
        elif page == "VNAV":
            self._open_menu(["Restore Defaults?"])
        elif page == "Flight Plan":
            row = self._fpl_cursor_row()
            opts = ["Activate Leg?", "Crossfill?", "Copy Flight Plan?", "Invert Flight Plan?", "Delete Flight Plan?",
                    "Select Approach?", "Select Arrival?", "Select Departure?"]
            grey = [1] if self.partner is None else []
            if row is None or row < 1:
                grey.append(0)
            if not self.fpl.waypoints:
                grey += [2, 3, 4]
            apt = self._proc_target_airport()
            for i, kind in ((5, "approach"), (6, "star"), (7, "sid")):
                if not self.db.procs(self._proc_airport_for(kind) or apt, kind):
                    grey.append(i)
            kinds = {w.proc_kind for w in self.fpl.waypoints}
            for k, t in (("approach", "Remove Approach?"), ("star", "Remove Arrival?"), ("sid", "Remove Departure?")):
                if k in kinds or self.variant.full_menus:
                    grey += [] if k in kinds else [len(opts)]
                    opts.append(t)
            opts.append("Closest Point of FPL?")
            if len(self.fpl.waypoints) < 2:
                grey.append(len(opts) - 1)
            if self.variant.full_menus:                    # for the list's data fields, which the trainer keeps fixed
                grey += [len(opts), len(opts) + 1]
                opts += ["Change Fields?", "Restore Defaults?"]
            self._open_menu(opts, grey, leg_row=row)
        elif page == "Flight Plan Catalog":
            grey = ([] if self.partner is not None else [3]) + ([] if self.fpl_catalog[self.cat_sel] is not None else [0, 1, 4, 5])
            self._open_menu(["Activate Flight Plan?", "Invert & Activate FPL?", "Create New Flight Plan?",
                             "Crossfill?", "Copy Flight Plan?", "Delete Flight Plan?", "Delete All Flight Plans?",
                             "Sort List by Comment?"], grey)
        elif page == "User Waypoint":
            self._open_menu(["View User Waypoint List?", "Delete User Waypoint?", "Crossfill?"],
                            [i for i, no in ((1, self.user_page["name"] not in self.user_wpts), (2, self.partner is None)) if no])
        elif page in WPT_PROC_KIND:
            self._open_menu(["Load into Active FPL?"])
        elif self.aux_open == "Fuel Planning":
            self._fuel_menu()
        elif self.aux_open == "Checklists":
            self._check_menu()

    def _guide_menu_apply(self, menu) -> None:
        choice, page = menu.current, self.cursor.page_name
        if menu.sel in menu.disabled or not choice:
            return
        if self.aux_open and page in self.variant.aux_items:
            (self._fuel_menu_apply if self.aux_open == "Fuel Planning" else self._check_menu_apply)(choice)
            return
        if page == "Flight Plan Catalog":
            self.close_stored()
        if choice == "Crossfill?":
            self.open_crossfill({"Flight Plan Catalog": "plan", "User Waypoint": "user"}.get(page, "active"), slot=self.cat_sel,
                                ident=self.user_page["name"] if page == "User Waypoint" else "")
            return
        kinds = {"Approach?": "approach", "Arrival?": "star", "Departure?": "sid"}
        if choice == "Cancel Direct-To NAV?":
            self.cancel_direct_to()
            self._dto_dialog = None
        elif choice == "Change Fields?":
            self.field_edit = {"page": page, "sel": 0, "type": None}
        elif choice == "Restore Defaults?":
            if page == "Map":
                self.map_fields, self.map_data_on = list(self.variant.map_fields), True
                self._map_defaults()
            elif page == "VNAV":
                self._clear_vnav()
            else:
                self.nav_fields = list(self.variant.nav_fields)
                self.nav_range_nm, self.nav_autozoom = 50.0, False
        elif choice.endswith(" Auto Zoom?"):
            self.nav_autozoom, self._nav_zoom_hold = choice.startswith("Enable"), None
        elif choice.endswith(" Terrain?"):
            self.terrain.inhibited = choice.startswith("Inhibit")
            self.terrain.alert = None
        elif choice.endswith("°?"):
            self.terrain.wide = choice.startswith("View 360")
        elif choice.endswith(" Aviation Data?"):
            self.terrain.aviation = choice.startswith("Show")
        elif choice == "Setup Map?":
            self.map_setup = {"group": "Map", "sel": 0, "col": 0, "list": None}
        elif choice == "Review Airspace?":
            self._review_airspace(self.map_pointer_airspace())
        elif choice == "Create User Wpt?":
            self.create_user_at(self.map_pan["at"])
        elif choice == "View User Waypoint List?":
            self.open_user_list()
        elif choice == "Delete User Waypoint?":
            self._remove_confirm = {"kind": "user", "row": self.user_page["name"]}
        elif choice == "Delete All User Waypoints?":
            self._remove_confirm = {"kind": "user_all", "row": None}
        elif choice == "Measure Dist?":
            self._start_pan(measure=True)
        elif choice.startswith("Data Fields"):
            self.map_data_on = not self.map_data_on
        elif choice == "Activate Leg?":
            self._leg_confirm = {"row": menu.leg_row}
        elif choice == "Closest Point of FPL?":
            self.closest_point = self._closest_point_of_plan()
        elif choice.startswith("Select "):
            kind = kinds[choice.split()[1]]
            self.begin_proc_select()
            self._proc_choose_kind(kind)
        elif choice.startswith("Remove "):
            self._remove_confirm = {"kind": kinds[choice.split()[1]], "row": None}
        elif choice == "Load into Active FPL?":
            self._guide_open_proc(page)
        elif choice == "Delete Flight Plan?":
            self._remove_confirm = {"kind": "plan" if page == "Flight Plan" else "stored", "row": self.cat_sel}
        elif choice == "Delete All Flight Plans?":
            self._remove_confirm = {"kind": "catalog", "row": None}
        elif choice == "Copy Flight Plan?":
            stored = self.fpl if page == "Flight Plan" else self.fpl_catalog[self.cat_sel]
            self._copy_plan(stored)
        elif choice == "Invert Flight Plan?":
            self.invert_flight_plan()
        elif choice in ("Activate Flight Plan?", "Invert & Activate FPL?"):
            if self.catalog_load(self.cat_sel):
                if choice.startswith("Invert"):
                    self.invert_flight_plan()
                self.cursor.go_to_flight_plan()
        elif choice == "Create New Flight Plan?":
            self.create_plan()
        elif choice == "Sort List by Comment?":
            self.catalog_sort()

    def _closest_point_of_plan(self) -> dict | None:
        """Sec. 5.2: the reference waypoint, and the bearing and distance from it to where the plan passes closest."""
        wps = self.fpl.waypoints
        if self._pos is None or len(wps) < 2:
            return None
        i = self._closest_leg(self._pos)
        a, b = wps[i - 1].pos, wps[i].pos
        along = max(0.0, min(great_circle_nm(a, b), along_track_nm(a, b, self._pos)))
        return {"ident": wps[i - 1].ident, "brg": initial_bearing(a, b), "dis": along}

    # -- map: setup, auto zoom, pointer, declutter (sec. 3.4) --------------
    def _map_defaults(self) -> None:
        self.map_values = {key: row[3] for key, row in _SETTINGS.items()}
        self.map_text = {key: row[4] for key, row in _SETTINGS.items() if row[4] is not None}

    @property
    def map_orientation(self) -> str:
        return self.map_values["orientation"]

    @map_orientation.setter
    def map_orientation(self, value: str) -> None:
        self.map_values["orientation"] = value

    def map_shows(self, key: str, rng: float, level: int = 0) -> bool:
        """Whether the map shows this kind of thing at this range and declutter level."""
        return level < _SETTINGS[key][5] and rng <= self.map_values[key] * 1.001

    def map_setup_cells(self) -> list[tuple[int, int]]:
        """The places the large knob goes in the Map Setup window: (row, column); row 0 is GROUP, column 1 a text size."""
        rows = self.variant.map_setup[self.map_setup["group"]]
        return [(0, 0)] + [(i, c) for i, r in enumerate(rows, 1) for c in range(1 if r[4] is None else 2)]

    def map_setup_options(self) -> tuple[str, list[str], int]:
        """The list for the field under the cursor: title, options, the one now set."""
        w = self.map_setup
        if w["sel"] == 0:
            names = list(self.variant.map_setup)
            return "MAP SETUP", names, names.index(w["group"])
        key, _, kind = self.variant.map_setup[w["group"]][w["sel"] - 1][:3]
        now = self.map_values[key]
        if w["col"]:
            return "TEXT", list(TEXT_SIZES), TEXT_SIZES.index(self.map_text[key])
        if kind == "orientation":
            return "ORIENTATION", list(ORIENTATIONS), ORIENTATIONS.index(now)
        if kind == "on":
            return "ON / OFF", ["Off", "On"], int(now)
        steps = [0.0, *self.variant.map_ranges]
        return "RANGE", [range_text(r) for r in steps], steps.index(now)

    def _map_setup_event(self, pressed: tuple, outer: int, inner: int) -> None:
        w = self.map_setup
        if w["list"] is None:
            if set(pressed) & {"KNOB", "CLR", "MNU"}:
                self.map_setup = None
            elif outer:
                cells = self.map_setup_cells()
                i = max(0, min(len(cells) - 1, cells.index((w["sel"], w["col"])) + outer))
                w["sel"], w["col"] = cells[i]
            elif inner:
                w["list"] = self.map_setup_options()[2]
            return
        _, options, _ = self.map_setup_options()
        w["list"] = max(0, min(len(options) - 1, w["list"] + inner + outer))
        if "ENT" in pressed:
            i = w["list"]
            if w["sel"] == 0:
                w["group"] = options[i]
            else:
                key, _, kind = self.variant.map_setup[w["group"]][w["sel"] - 1][:3]
                if w["col"]:
                    self.map_text[key] = TEXT_SIZES[i]
                else:
                    self.map_values[key] = options[i] if kind == "orientation" else bool(i) if kind == "on" \
                        else (0.0, *self.variant.map_ranges)[i]
        if set(pressed) & {"ENT", "CLR", "KNOB"}:
            w["list"] = None

    def auto_range(self) -> float | None:
        """Auto Zoom: the range that just shows the active waypoint, never under 1 nm; None = leave the range alone."""
        nav = self._nav
        if not (self.map_values["autozoom"] and nav.valid and nav.dist_nm is not None) \
                or self.map_pan is not None or self._zoom_hold == nav.to_ident:
            return None
        self._zoom_hold = None
        return next((r for r in self.variant.map_ranges if r >= max(1.0, nav.dist_nm * 2.2)), self.variant.map_ranges[-1])

    def map_up_deg(self) -> float:
        """The true direction at the top of the Map page."""
        if self.map_orientation == "North up":
            return 0.0
        if self.map_orientation == "DTK up" and self._nav.dtk is not None:
            return self._nav.dtk
        return self._track

    def _start_pan(self, *, measure: bool = False) -> None:
        if self._pos is not None:
            self.map_pan = {"at": self._pos, "centre": self._pos, "up": self.map_up_deg(), "from": self._pos}
            self.map_measure = measure
            self.cursor.cursor_on = True

    def _stop_pan(self) -> None:
        self.map_pan, self.map_measure = None, False
        self.cursor.cursor_on = False

    def _move_pointer(self, right: int, up: int) -> None:
        pan, step = self.map_pan, self.map_range_nm * _PAN_STEP
        for n, ang in ((right, 90.0), (up, 0.0)):
            if n:
                pan["at"] = destination(pan["at"], norm360(pan["up"] + ang + (180.0 if n < 0 else 0.0)), abs(n) * step)
        # keep the pointer on the map: past the limit, the map moves with it
        d = great_circle_nm(pan["centre"], pan["at"])
        if d > 1e-9:
            rel = math.radians(initial_bearing(pan["centre"], pan["at"]) - pan["up"])
            lim = self.map_range_nm * _PAN_LIMIT
            for part, ang in ((d * math.sin(rel), 90.0), (d * math.cos(rel), 0.0)):
                over = max(0.0, abs(part) - lim)
                if over:
                    pan["centre"] = destination(
                        pan["centre"], norm360(pan["up"] + ang + (180.0 if part < 0 else 0.0)), over)

    def map_pointer_entry(self):
        """The airport, navaid or plan waypoint under the map pointer, or None."""
        if self.map_pan is None:
            return None
        at, reach = self.map_pan["at"], self.map_range_nm * _PAN_SNAP
        near = [*self.db.nearest_airports(at, 1, max_nm=max(reach, .01)),
                *self.db.nearest_navaids(at, 1, max_nm=max(reach, .01)),
                *self.nearest_user(at, 1, max(reach, .01)),
                *(w for w in self.fpl.waypoints if great_circle_nm(w.pos, at) <= reach)]
        return min(near, key=lambda e: great_circle_nm(e.pos, at), default=None)

    def map_pointer_airspace(self):
        """The smallest airspace the map pointer is in, or None: "place the target pointer on an open area within the
        boundaries of an airspace" (sec. 3.4)."""
        if self.map_pan is None or not self.map_values["aviation"]:
            return None
        at, rng = self.map_pan["at"], self.map_range_nm
        inside = [a for a in self.db.airspaces if a.rings and self.map_shows(a.alarm, rng, self.map_declutter)
                  and a.near(at, 0.0) and a.distance_nm(at) <= 0]
        return min(inside, key=lambda a: (a.bbox[1] - a.bbox[0]) * (a.bbox[3] - a.bbox[2]) if a.bbox else 0.0, default=None)

    # -- one event, when no window is up ------------------------------------
    def _guide_event(self, pressed: tuple, outer: int, inner: int) -> bool:
        """The page behavior that differs from the common one. True = the event is used up."""
        page = self.cursor.page_name
        if self.closest_point is not None:
            if set(pressed) & {"ENT", "CLR", "MNU", "KNOB"}:
                self.closest_point = None
            return True
        if self.field_edit is not None:
            self._field_event(pressed, outer, inner)
            return True
        if self.map_setup is not None:
            self._map_setup_event(pressed, outer, inner)
            return True
        if self.user_list is not None:
            self._user_list_event(pressed, outer, inner)
            return True
        if self.stored is not None and not set(pressed) & {"DCT", "SWAP"}:
            self._stored_event(pressed, outer, inner)
            return True
        if "MNU" in pressed:
            self._guide_menu(page)
            return True
        if page == "Map":
            return self._map_event(pressed, outer, inner)
        if page == "TERRAIN":
            return self._terrain_event(pressed)
        if page == "User Waypoint" and self._user_event(pressed, outer, inner):
            return True
        if page in self.variant.aux_items:
            return self._aux_event(page, pressed, outer, inner)
        if page in WPT_PROC_KIND and self.cursor.cursor_on:
            if "ENT" in pressed or (outer > 0 and self.wpt_entry.cursor >= len(self.wpt_entry.ident()) - 1):
                self._guide_open_proc(page)
                return True
        if page == "Position":
            return "ENT" in pressed or "CLR" in pressed
        if "CLR" in pressed and not self.cursor.cursor_on and self._wpt_return is None and page != "VNAV" \
                and page != "Flight Plan Catalog":
            return True                              # only a held CLR goes to the Default NAV page (sec. 3.1)
        return False

    def _field_event(self, pressed: tuple, outer: int, inner: int) -> None:
        fe = self.field_edit
        fields = self.map_fields if fe["page"] == "Map" else self.nav_fields
        names = [n for n, _ in FIELD_TYPES]
        if fe["type"] is None:
            if set(pressed) & {"KNOB", "CLR", "ENT"}:
                self.field_edit = None
            elif inner:
                fe["type"] = names.index(fields[fe["sel"]])
            else:
                fe["sel"] = max(0, min(len(fields) - 1, fe["sel"] + outer))
            return
        fe["type"] = max(0, min(len(names) - 1, fe["type"] + inner + outer))
        if "ENT" in pressed:
            fields[fe["sel"]] = names[fe["type"]]
        if set(pressed) & {"ENT", "CLR", "KNOB"}:
            fe["type"] = None

    def _map_event(self, pressed: tuple, outer: int, inner: int) -> bool:
        if "KNOB" in pressed:
            self._stop_pan() if self.map_pan is not None else self._start_pan()
            return True
        if self.map_pan is None:
            if "CLR" in pressed:
                self.map_declutter = (self.map_declutter + 1) % 4
                return True
            return "ENT" in pressed
        ent = self.map_pointer_entry()
        if "CLR" in pressed:
            self._stop_pan()
        elif "DCT" in pressed:
            self._begin_direct_to()
            dlg = self._dto_dialog
            dlg.target = dlg.entry = None
            if ent is not None:
                dlg.set_ident(ent.ident)
            else:                                    # an open spot on the map becomes the waypoint "+MAP" (sec. 4)
                dlg.set_ident("+MAP")
                dlg.target = self._plan_waypoint_class("+MAP", self.map_pan["at"])
            dlg.leg_row = None
        elif "ENT" in pressed:
            if self.map_measure:
                self.map_pan["from"] = self.map_pan["at"]
            elif ent is not None:
                self._open_entry(ent)
            elif self.map_pointer_airspace() is not None:
                self._open_menu(["Review Airspace?", "Create User Wpt?"])
            else:
                self.create_user_at(self.map_pan["at"])
        else:
            self._move_pointer(outer, inner)
        return True

    def _open_entry(self, ent) -> None:
        """ENT on something on the map: its WPT page; CLR comes back."""
        page = {"Airport": "Nearest APT", "VhfNavaid": "Nearest VOR", "NdbNavaid": "Nearest NDB",
                "UserWaypoint": "Nearest User"}.get(
            type(ent).__name__, "Nearest INT")
        if page == "Nearest INT" and self.db.airport(ent.ident) is not None:
            page = "Nearest APT"
        self._stop_pan()
        self._open_wpt_page(page, ent)

    def open_aux(self, name: str) -> None:
        """An item of the AUX list, from its beginning."""
        self.aux_open, self.aux_row, self.aux_list, self.aux_digits = name, 0, None, None
        self.xfill, self._xfill_return = self._blank_xfill(), None
        if name == "Scheduler":
            self.open_scheduler()
        elif name == "Fuel Planning":
            self._fuel_start()
        elif name == "Checklists":
            self._check_start()

    def _aux_event(self, page: str, pressed: tuple, outer: int, inner: int) -> bool:
        items = self.aux_items(page)
        if self.aux_open:
            if self.aux_open == "Airspace Alarms" or self.aux_open == "CDI / Alarms" and self.variant.alarms_with_cdi:
                self._alarms_event(pressed, outer, inner)
            elif self.aux_open == "Crossfill":
                self._xfill_event(pressed, outer, inner)
            elif self.aux_open == "Scheduler":
                self._sched_event(pressed, outer, inner)
            elif self.aux_open == "Fuel Planning":
                self._fuel_event(pressed, outer, inner)
            elif self.aux_open == "Checklists":
                self._checklists_event(pressed, outer, inner)
            elif self.aux_open == "SBAS Selection":
                self._sbas_event(pressed, outer, inner)
            elif set(pressed) & {"CLR", "ENT", "KNOB"}:
                self.aux_open = ""
            elif inner and self.aux_open == "CDI / Alarms":
                self._cycle_cdi_alarm(inner)
            return "DCT" not in pressed
        if not self.cursor.cursor_on:
            return "CLR" in pressed
        if "ENT" in pressed:
            name, there = items[min(self.aux_sel, len(items) - 1)]
            if there:
                self.open_aux(name)
            return True
        if "CLR" in pressed:
            self.cursor.toggle_cursor()
            return True
        self.aux_sel = max(0, min(len(items) - 1, self.aux_sel + outer))
        return bool(outer or inner)

    def _guide_page_changed(self) -> None:
        """After the knobs turned to another page: nothing of the old one stays open."""
        self.aux_sel, self.aux_open, self.map_setup, self.user_list = 0, "", None, None
        self.user_page["edit"] = None
        self.close_stored()
        if self.map_pan is not None:
            self._stop_pan()
        if self.cursor.group_name == "WPT" and not self.wpt_entry.ident():
            wps = self.fpl.waypoints
            near = self.nearest_for_page("Nearest APT")[:1]
            ident = wps[-1].ident if wps and self.db.airport(wps[-1].ident) else (near[0].ident if near else "")
            self.wpt_entry = self._entry_class.seeded(ident)

    def page_key(self, key: str) -> None:
        """FPL, PROC or VNAV: a page key closes whatever window is up; pressed on its own page, it goes back."""
        if not self.awake:
            return
        was_proc = self._proc_dialog is not None
        self._close_windows()
        if key == "FPL":
            self.cursor.flight_plan_key()
        elif key == "VNAV":
            self.cursor.vnav_key()
        elif key == "PROC" and not was_proc:
            self.begin_proc_select()
        self._guide_page_changed()

    def hold_clr(self) -> None:
        """CLR held down: the Default NAV page, from anywhere."""
        if not self.awake:
            return
        self._close_windows()
        self._guide_page_changed()
        self.cursor.go_to_default_nav()

    @property
    def knobs_edit(self) -> bool:
        """The knobs are in a window or moving the cursor, not turning pages (the keyboard's arrows then turn them)."""
        return self.window_open or self.field_edit is not None or self.map_setup is not None or self.map_pan is not None or self.cursor.cursor_on

    def _close_windows(self) -> None:
        self._proc_dialog = self._leg_confirm = self._remove_confirm = self._restart_confirm = None
        self._dto_dialog = self._airspace_info = self._fpl_menu = self.closest_point = None
        self.field_edit = self._fpl_edit = None
        self.close_stored()
        self.cursor.cursor_on = False

    # -- procedures (sec. 6.1) ----------------------------------------------
    def _proc_airport_for(self, kind: str) -> str:
        """Departures are for the departure airport, approaches and arrivals for the destination."""
        if kind != "sid":
            return self._proc_target_airport()
        for w in self.fpl.waypoints[:1]:
            if self.db.airport(w.ident) is not None:
                return w.ident
        near = self.nearest_for_page("Nearest APT")
        return near[0].ident if near else ""

    def _proc_choose_kind(self, kind: str, airport: str = "") -> None:
        """Go to the airport's approach (arrival, departure) page with the first window open."""
        dlg, apt = self._proc_dialog, airport or self._proc_airport_for(kind)
        names = sorted(p.ident for p in self.db.procs(apt, kind))
        if dlg is None or not names:
            return
        dlg.airport, dlg.kind, dlg.step, dlg.options, dlg.sel, dlg.disabled = apt, kind, "PROC", names, 0, frozenset()

    def _guide_open_proc(self, page: str) -> None:
        apt, kind = self.wpt_entry.ident(), WPT_PROC_KIND[page]
        if self.db.procs(apt, kind) and self.begin_proc_select():
            self._proc_choose_kind(kind, apt)

    def _yes_no(self, window: dict, outer: int, inner: int) -> None:
        """Knob in a "Yes? or No?" window."""
        if outer + inner:
            window["no"] = outer + inner > 0


def public_use(apt) -> bool:
    """False for a private strip: by its NASR use, or, without that, by a four-character FAA identifier with a digit
    (``MD56``, ``8MD5``). They would bury the public fields on the map and the nearest-airport list."""
    use = getattr(apt, "use", "")
    return use != "Private" if use else not (len(apt.ident) == 4 and any(c.isdigit() for c in apt.ident))


def direct_origin(target: Point, pos: Point, course: float) -> Point:
    """Where a direct-to with a pilot-selected course starts: on that course, as far from the target as now."""
    return destination(target, reciprocal(course), max(0.1, great_circle_nm(pos, target)))


__all__ = ["PAGES_400", "PAGES_500", "PAGES_500W", "AUX_ITEMS_500W", "with_terrain", "MAP_SETUP", "MAP_SETUP_500", "range_text", "KNOB_GROUPS_400", "MAP_RANGES_NM", "FIELD_TYPES", "NAV_FIELDS", "MAP_FIELDS", "ORIENTATIONS",
           "NAV_FIELDS_500", "MAP_FIELDS_500", "NAV_RANGES_NM", "AUX_ITEMS", "AUX_ITEMS_500", "WPT_PROC_KIND", "GuidePages", "direct_origin", "public_use"]
