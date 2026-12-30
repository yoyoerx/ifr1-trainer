"""guide_pages.py - the page set, menus and cursor work of a 400-series unit.

The parts of the avionics state machine that only a unit with ``Variant.native``
set needs: its screen (``gns430_screen.py``) has a place for every window of the
GNS 430 Pilot's Guide (190-00140-00 Rev P; section numbers below are that
guide's). `GpsNav` inherits :class:`GuidePages`, so this is the same state
machine and works on the same state. No I/O, stdlib only.
"""

from __future__ import annotations

import math
from bisect import bisect_left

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

_FT = 1.0 / 6076.115
# "23 different range settings from 500 feet to 2000 nautical miles" (sec. 3.4), top to bottom of the map
MAP_RANGES_NM: tuple[float, ...] = (
    500 * _FT, 1000 * _FT, 1500 * _FT, 2000 * _FT, 0.5, 1.0, 1.5, 2.0, 3.5, 5.0, 10.0, 15.0, 20.0, 35.0,
    50.0, 100.0, 150.0, 200.0, 350.0, 500.0, 1000.0, 1500.0, 2000.0)

# the Select Field Type window (Figure 3-6 and sec. 14.3)
FIELD_TYPES: tuple[tuple[str, str], ...] = (
    ("BRG", "Bearing"), ("CTS", "Course To Steer"), ("DIS", "Distance"), ("DTK", "Desired Track"),
    ("ESA", "Enrte Safe Alt"), ("ETA", "Est Time Arvl"), ("ETE", "Est Time Enrte"), ("GS", "Ground Speed"),
    ("MSA", "Min Safe Alt"), ("TKE", "Track Angle Err"), ("TRK", "Track"), ("VSR", "Vert Spd Reqd"),
    ("WPT", "Waypoint"), ("XTK", "Crosstrack Err"))
NAV_FIELDS = ("DIS", "DTK", "BRG", "GS", "TRK", "ETE")
MAP_FIELDS = ("WPT", "DTK", "DIS", "GS")
ORIENTATIONS = ("DTK up", "North up", "Track up")

# AUX pages are lists of further pages (sec. 10); False = the trainer has no data for it, shown greyed out
AUX_ITEMS: dict[str, tuple[tuple[str, bool], ...]] = {
    "Flight Planning": (("Fuel Planning", False), ("Trip Planning", True),
                        ("Density Alt / TAS / Winds", False), ("Crossfill", False), ("Scheduler", False)),
    "Utility": (("Checklists", False), ("Flight Timers", True), ("Trip Statistics", False),
                ("RAIM Prediction", False), ("Sunrise / Sunset", False), ("Software Versions", False),
                ("Database Versions", True)),
    "Setup 1": (("Airspace Alarms", False), ("CDI / Alarms", True), ("Units / Mag Var", True),
                ("Position Format", False), ("Date / Time", False)),
    "Setup 2": (("Display", False), ("Nearest Airport Criteria", False), ("COM Configuration", False)),
}
WPT_PROC_KIND = {"Airport Approach": "approach", "Airport Arrival": "star", "Airport Departure": "sid"}

_IDENT_CELLS = 5                    # the identifier field of the waypoint windows
_PAN_STEP = 1.0 / 24.0              # one knob click, as a part of the map range
_PAN_LIMIT = 0.40                   # the pointer moves this far from the middle, then the map moves with it
_PAN_SNAP = 0.035                   # the pointer picks an object this close


class GuidePages:
    """Mixed into `gpsnav.GpsNav`."""

    def _guide_init(self) -> None:
        self.nav_fields = list(NAV_FIELDS)
        self.map_fields = list(MAP_FIELDS)
        self.field_edit: dict | None = None      # Change Fields?: {"page", "sel", "type": None | row of FIELD_TYPES}
        self.map_range_nm = 20.0                 # set by the caller, which owns the RNG key
        self.map_declutter = 0                   # 0..3, the CLR key on the Map page
        self.map_data_on = True
        self.map_orientation = "Track up"
        self.map_pan: dict | None = None         # {"at": pointer, "centre": middle of the map, "up": true deg}
        self.map_measure = False                 # Measure Dist?: distances are from the first pointer position
        self.aux_sel = 0
        self.aux_open = ""                       # the AUX list item now open
        self.closest_point: dict | None = None   # Closest Point of FPL? window: {"ident", "brg", "dis"}
        self._idents: dict[str, list[str]] = {}

    # -- Spell'N'Find: complete an identifier from the database (sec. 4.1) ----
    def _ident_list(self, kind: str | None) -> list[str]:
        if kind not in self._idents:
            db = self.db
            pools = {"airport": (db.airports,), "ndb": (db.ndb,), "vhf": (db.vhf,), "waypoint": (db.waypoints,)}
            self._idents[kind] = sorted({i for p in pools.get(kind, (db.airports, db.ndb, db.vhf, db.waypoints))
                                         for i in p})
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
        return dlg.target if dlg.target is not None else self.lookup(dlg.ident())

    def dto_course_true(self, dlg=None) -> float | None:
        dlg = dlg or self._dto_dialog
        ent = self.dto_entry(dlg)
        if dlg.course is not None:
            return dlg.course
        return initial_bearing(self._pos, ent.pos) if ent is not None and self._pos is not None else None

    def _guide_dto_event(self, pressed: tuple, outer: int, inner: int) -> None:
        dlg = self._dto_dialog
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
                dlg.target = None
                dlg.course = None
                self._spell(dlg, inner)
            elif dlg.field in ("fpl", "nrst"):
                names = self.dto_plan_idents() if dlg.field == "fpl" else self.dto_nearest_idents()
                dlg.row = max(0, min(len(names) - 1, dlg.row + inner)) if names else 0
            elif dlg.field == "crs" and self.dto_course_true(dlg) is not None:
                dlg.course = norm360(self.dto_course_true(dlg) + inner)

    def _dto_move(self, dlg, step: int) -> None:
        """Large knob: through the identifier's characters, then FPL, NRST, CRS and Activate?."""
        if dlg.field == "ident" and 0 <= dlg.cursor + step <= min(_IDENT_CELLS - 1, len(dlg.ident())):
            dlg.cursor += step
            return
        order = ("ident", "fpl", "nrst", "crs", "act")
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
            self._open_menu(["Crossfill?", "Change Fields?", "Restore Defaults?"], [0])
        elif page == "Map":
            self._open_menu(["Setup Map?", "Measure Dist?", f"Data Fields {'Off' if self.map_data_on else 'On'}?",
                             "Change Fields?", "Restore Defaults?"], [] if self.map_data_on else [3])
        elif page == "VNAV":
            self._open_menu(["Restore Defaults?"])
        elif page == "Flight Plan":
            row = self._fpl_cursor_row()
            opts = ["Activate Leg?", "Crossfill?", "Copy Flight Plan?", "Invert Flight Plan?", "Delete Flight Plan?",
                    "Select Approach?", "Select Arrival?", "Select Departure?"]
            grey = [1]
            if row is None or row < 1:
                grey.append(0)
            if not self.fpl.waypoints:
                grey += [2, 3, 4]
            apt = self._proc_target_airport()
            for i, kind in ((5, "approach"), (6, "star"), (7, "sid")):
                if not self.db.procs(self._proc_airport_for(kind) or apt, kind):
                    grey.append(i)
            kinds = {w.proc_kind for w in self.fpl.waypoints}
            opts += [t for k, t in (("approach", "Remove Approach?"), ("star", "Remove Arrival?"),
                                    ("sid", "Remove Departure?")) if k in kinds]
            opts.append("Closest Point of FPL?")
            if len(self.fpl.waypoints) < 2:
                grey.append(len(opts) - 1)
            self._open_menu(opts, grey, leg_row=row)
        elif page == "Flight Plan Catalog":
            grey = [2, 3] + ([] if self.fpl_catalog[self.cat_sel] is not None else [0, 1, 4, 5])
            self._open_menu(["Activate Flight Plan?", "Invert & Activate FPL?", "Create New Flight Plan?",
                             "Crossfill?", "Copy Flight Plan?", "Delete Flight Plan?", "Delete All Flight Plans?",
                             "Sort List by Comment?"], grey)
        elif page in WPT_PROC_KIND:
            self._open_menu(["Load into Active FPL?"])

    def _guide_menu_apply(self, menu) -> None:
        choice, page = menu.current, self.cursor.page_name
        if menu.sel in menu.disabled or not choice:
            return
        kinds = {"Approach?": "approach", "Arrival?": "star", "Departure?": "sid"}
        if menu.title == "ORIENTATION":
            self.map_orientation = choice
        elif choice == "Cancel Direct-To NAV?":
            self.cancel_direct_to()
            self._dto_dialog = None
        elif choice == "Change Fields?":
            self.field_edit = {"page": page, "sel": 0, "type": None}
        elif choice == "Restore Defaults?":
            if page == "Map":
                self.map_fields, self.map_data_on, self.map_orientation = list(MAP_FIELDS), True, "Track up"
            elif page == "VNAV":
                self._clear_vnav()
            else:
                self.nav_fields = list(NAV_FIELDS)
        elif choice == "Setup Map?":
            self._open_menu(list(ORIENTATIONS), title="ORIENTATION")
            self._fpl_menu.sel = ORIENTATIONS.index(self.map_orientation)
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

    # -- map: pointer, declutter (sec. 3.4) --------------------------------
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
                *(w for w in self.fpl.waypoints if great_circle_nm(w.pos, at) <= reach)]
        return min(near, key=lambda e: great_circle_nm(e.pos, at), default=None)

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
        if "MNU" in pressed:
            self._guide_menu(page)
            return True
        if page == "Map":
            return self._map_event(pressed, outer, inner)
        if page in AUX_ITEMS:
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
            dlg.target = None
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
        else:
            self._move_pointer(outer, inner)
        return True

    def _open_entry(self, ent) -> None:
        """ENT on something on the map: its WPT page; CLR comes back."""
        page = {"Airport": "Nearest APT", "VhfNavaid": "Nearest VOR", "NdbNavaid": "Nearest NDB"}.get(
            type(ent).__name__, "Nearest INT")
        if page == "Nearest INT" and self.db.airport(ent.ident) is not None:
            page = "Nearest APT"
        self._stop_pan()
        self._open_wpt_page(page, ent)

    def _aux_event(self, page: str, pressed: tuple, outer: int, inner: int) -> bool:
        items = AUX_ITEMS[page]
        if self.aux_open:
            if set(pressed) & {"CLR", "ENT", "KNOB"}:
                self.aux_open = ""
            elif inner and self.aux_open == "CDI / Alarms":
                self._cycle_cdi_alarm(inner)
            return "DCT" not in pressed
        if not self.cursor.cursor_on:
            return "CLR" in pressed
        if "ENT" in pressed:
            name, there = items[min(self.aux_sel, len(items) - 1)]
            if there:
                self.aux_open = name
            return True
        if "CLR" in pressed:
            self.cursor.toggle_cursor()
            return True
        self.aux_sel = max(0, min(len(items) - 1, self.aux_sel + outer))
        return bool(outer or inner)

    def _guide_page_changed(self) -> None:
        """After the knobs turned to another page: nothing of the old one stays open."""
        self.aux_sel, self.aux_open = 0, ""
        if self.map_pan is not None:
            self._stop_pan()
        if self.cursor.group_name == "WPT" and not self.wpt_entry.ident():
            wps = self.fpl.waypoints
            near = self.nearest_for_page("Nearest APT")[:1]
            ident = wps[-1].ident if wps and self.db.airport(wps[-1].ident) else (near[0].ident if near else "")
            self.wpt_entry = self._entry_class.seeded(ident)

    def page_key(self, key: str) -> None:
        """FPL, PROC or VNAV: a page key closes whatever window is up; pressed on its own page, it goes back."""
        was_proc = self._proc_dialog is not None
        self._close_windows()
        if key == "FPL":
            self.cursor.flight_plan_key()
        elif key == "VNAV":
            self.cursor.go_to_vnav()
        elif key == "PROC" and not was_proc:
            self.begin_proc_select()
        self._guide_page_changed()

    def hold_clr(self) -> None:
        """CLR held down: the Default NAV page, from anywhere."""
        if self.variant.native:
            self._close_windows()
            self._guide_page_changed()
        self.cursor.go_to_default_nav()

    @property
    def knobs_edit(self) -> bool:
        """The knobs are in a window or moving the cursor, not turning pages (the keyboard's arrows then turn them)."""
        return self.window_open or self.field_edit is not None or self.map_pan is not None or self.cursor.cursor_on

    def _close_windows(self) -> None:
        self._proc_dialog = self._leg_confirm = self._remove_confirm = self._restart_confirm = None
        self._dto_menu = self._dto_dialog = self._airspace_info = self._fpl_menu = self.closest_point = None
        self.field_edit = self._fpl_edit = None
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


__all__ = ["PAGES_400", "KNOB_GROUPS_400", "MAP_RANGES_NM", "FIELD_TYPES", "NAV_FIELDS", "MAP_FIELDS", "ORIENTATIONS",
           "AUX_ITEMS", "WPT_PROC_KIND", "GuidePages", "direct_origin", "public_use"]
