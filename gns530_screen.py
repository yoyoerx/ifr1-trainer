"""gns530_screen.py - the GNS 530's own 320 x 234 pixel screen.

Laid out pixel for pixel as in the screen pictures of the GNS 530 Pilot's Guide (190-00181-00 Rev H): the COM, VLOC and
VLOC Ident windows and the annunciators at the left, the page, and the bottom line. What the 530 shares with the 430
(letters, windows, menus, symbols, the map) comes from `gns430_screen.Screen430`; only the layouts are here. Fonts by use:
``B`` page text, ``C`` big values, ``A`` annunciators, ``S`` labels, ``E`` map text (`gns530_font`).
"""

from __future__ import annotations

import math
import time

import pygame

from gns430_screen import (_AIRSPACE_STATUS, _CALL, _PROC_ROWS, _UNITS, BLACK, BLUE, CYAN, GREEN, MAGENTA, WHITE, YELLOW,
                           Screen430, approach_name, dis, hms)
from gns530_font import FONTS
from gpsnav import airport_frequencies
from guide_pages import range_text
from navmath import destination, great_circle_nm, initial_bearing, norm360

W, H = 320, 234
# after the big 14 px figures the lower part of a unit stands one pixel lower
_BIG_UNITS = {k: tuple((dx, dy + (i > 0) + (i > 1), rows) for i, (dx, dy, rows) in enumerate(v)) for k, v in _UNITS.items()}
_PLANE_Y, _ARC = 161, 137                       # Default NAV page: the airplane, and from it to the compass arc
_WORDS = {"ORIEN": "ORIENT-", "TATN": "ATION", "AVTN": "AVIATN", "MEDUM": "MEDIUM", "RSTRC": "RESTRC-", "VECTR": "VECTOR"}       # wider than the 430's


class Screen530(Screen430):
    SIZE = (W, H)
    fonts = FONTS
    PANE, MID, FOOT = 64, 192, 221
    TOP = 1
    ROW_H = {"A": 12, "B": 14, "C": 16, "S": 9}
    LIST = (10, 20, 25, 16, 11)
    OVERZOOM = 20.0                     # the guide shows it at 15 nm, not at 20
    RANGE_CENTRED = True
    KEEPS_GROUP = True
    INSET = 3
    TAB = "\t"
    TERRAIN = ((192, 110, 108), (192, 216, 203), (110, 196), (71, 208))
    LETTERS = "A"

    # -- small things that differ --------------------------------------------------
    def value(self, text: str, unit: str, x: int, y: int, color=GREEN, align: str = "r", font: str = "C") -> None:
        if align == "c":
            x += (self.width(font, text) + (7 if unit else 0)) // 2 - (5 if unit else 0)
        self.text(font, text, x - 2, y, color, "r")
        for dx, dy, rows in (_BIG_UNITS if font == "C" else _UNITS)[unit] if unit else ():
            self.s.blit(self._bitmap(rows, color), (x + dx, y + dy))

    def _freq(self, mhz: float, digits: int, y: int, color, x: int | None = None) -> None:
        a, b = f"{mhz:.{digits}f}".split(".")
        x = x or (32 if digits == 3 else 36)
        self.text("C", a, x - 2, y, color, "r")
        pygame.draw.rect(self.s, color, (x, y + 12, 2, 2))
        self.text("B", b, x + 3, y + 2, color)

    def _line(self, x0: int, y0: int, x1: int, y1: int, color=CYAN) -> None:
        pygame.draw.line(self.s, color, (x0, y0), (x1, y1))

    # -- the frame of every page -----------------------------------------------------
    def _radios(self, sc, second: bool) -> None:
        s, r = self.s, sc.radios
        for y0, y1 in ((0, 52), (55, 107), (110, 169)):              # raised: a dark and a light line at two sides
            pygame.draw.rect(s, BLACK, (0, y0, 63, y1 - y0 + 2))
            self.box(0, y0, 61, y1 - 1, BLUE)
            self._line(63, y0, 63, y1)
            self._line(0, y1 + 1, 63, y1 + 1, WHITE)
        self.label("COM", 4, 3)
        self.label("VLOC", 4, 58)
        if r is None:
            return
        com, nav = (r.com2, r.nav2) if second else (r.com1, r.nav1)
        vloc = getattr(sc.photo, "cv", "") == "VLOC" if sc.photo is not None else \
            sc.selector_mode == ("NAV2" if second else "NAV1")
        pygame.draw.rect(s, CYAN, (1, 88 if vloc else 33, 60, 16))
        self._freq(com.active_mhz, 3, 15, WHITE)
        self._freq(com.standby_mhz, 3, 34, CYAN if vloc else BLUE)
        self._freq(nav.active_mhz, 2, 70, WHITE)
        self._freq(nav.standby_mhz, 2, 89, BLUE if vloc else CYAN)
        self._vloc_ident(sc, nav)

    def _vloc_ident(self, sc, nav) -> None:
        """The VLOC Ident window (sec. 9.1): a VOR with its radial and distance, or a localizer's airport and runway."""
        self._line(4, 147, 58, 147)
        if nav.station_ident and nav.is_localizer:
            self.label("LOC", 2, 116)
            self.text("B", nav.station_ident, 59, 114, WHITE, "r")
            apt, rwy = self._localizer(sc, nav)
            self.text("B", apt, 33, 131, WHITE, "c")
            self.text("B", rwy, 31, 152, WHITE, "c")
            return
        on = bool(nav.station_ident and nav.station_pos is not None)
        self.label("VOR", 2, 116)
        self.text("B", nav.station_ident if on else "___", 59, 114, WHITE, "r")
        self.text("E", "RAD", 4, 133, CYAN)
        rad = f"{round(norm360(initial_bearing(nav.station_pos, sc.own.pos) - nav.station_magvar)) % 360 or 360:03d}" if on else "___"
        self.text("B", rad, 52, 131, WHITE, "r")
        self.s.blit(self._bitmap(".##./#..#/#..#/.##.", WHITE), (55, 131))
        self.text("E", "DIS", 4, 154, CYAN)
        self.value(dis(great_circle_nm(nav.station_pos, sc.own.pos)) if on and nav.has_dme else "__._", "nm", 55, 152, WHITE, font="B")

    def _localizer(self, sc, nav) -> tuple[str, str]:
        """The airport and runway of the tuned localizer."""
        key = (nav.station_ident, nav.active_mhz)
        if getattr(self, "_loc_key", None) != key:
            self._loc_key, self._loc_text = key, ("", "")
            for apt in sc.db.nearest_airports(nav.station_pos, 4, max_nm=5.0) if sc.db is not None else ():
                for rwy in apt.runways.values():
                    if rwy.ils_ident == nav.station_ident:
                        self._loc_text = apt.ident, f"{'ILS' if rwy.ils_category else 'LOC'} {rwy.number}"
        return self._loc_text

    def _annunciators(self, sc) -> None:
        pygame.draw.rect(self.s, BLACK, (0, 171, 64, 50))
        for y in (172, 187, 202):
            self.box(0, y, 63, y + 15)
        self._line(0, 171, 63, 171, WHITE)
        if sc.gns.terrain is not None:
            text, how = sc.gns.terrain.status()
            if text:
                on = how != "caution" or self.blink
                fill = WHITE if how == "white" else YELLOW
                pygame.draw.rect(self.s, fill if on else BLACK, (2, 174, 60, 12))
                self.text("A", text, 32, 175, BLACK if on else YELLOW, "c")
        nav = sc.nav
        scale = getattr(nav, "cdi_scale_nm", None)
        mode = "" if scale is None else ("ENR" if scale > 1.0 else ("TERM" if scale > .95 else "APR"))
        if mode == "APR":
            if not getattr(sc.gns, "_approach_active", False):
                mode = "TERM"
            elif sc.gns.approach_is_localizer:             # "GPS approach mode is not activated for precision approaches"
                mode = "0.30"                              # (sec. 6.9): only the scale is shown
        if sc.gns.variant.waas and nav.service:            # the 530W's level of service (500W guide): LPV, L/VNAV, LNAV ...
            mode = nav.service
        if mode == "0.30":
            self.value("0.30", "NM", 44, 190, font="A")
            return
        self.text("A", mode, 32, 190, GREEN, "c")

    def _bottom(self, sc, group: str, n: int, i: int) -> None:
        s, nav = self.s, sc.nav
        pygame.draw.rect(s, BLACK, (0, 221, W, 13))
        self._line(0, 221, W, 221)
        gps = getattr(nav, "cdi_source", "GPS") == "GPS"
        if gps and sc.gns.no_fix:
            pygame.draw.rect(s, YELLOW, (4, 222, 48, 12))
            self.text("A", "INTEG", 28, 223, BLACK, "c")
        else:
            self.text("A", "GPS" if gps else "VLOC", 17 if gps else 13, 223, GREEN if gps else WHITE)
        anns = getattr(nav, "annunciators", ()) or ()
        self.text("A", "SUSP" if "SUSP" in anns else ("OBS" if "OBS" in anns else "INTEG" if sc.gns.no_fix and not gps else ""), 66, 223, GREEN)
        if sc.messages and (sc.show_messages or self.blink):
            self.text("A", "MSG", 119, 223, YELLOW)
        self._line(166, 221, 166, 233)
        alert = self._alert(sc)
        pygame.draw.rect(s, WHITE if alert else BLUE, (167, 222, 153, 12))
        if alert:
            self.text("A", alert, 172, 223, BLACK)
            return
        x = self.text("A", group, 172, 223, WHITE) + 4
        x = max(x, 211 if group == "NRST" else 207)
        for k in range(n):
            pygame.draw.rect(s, WHITE if k == i else CYAN, (x + 6 * k, 223, 5 if k == i else 4, 10), 0 if k == i else 1)

    # -- windows ------------------------------------------------------------------------
    def _windows(self, sc) -> None:
        g = sc.gns
        popup = g.terrain is not None and g.terrain.popup and g.terrain.alert is not None
        if not popup and g._leg_confirm is not None:
            wps, row = g.fpl.waypoints, g._leg_confirm["row"]
            self.window(97, 66, 288, 149, "ACTIVATE LEG")
            self.box(105, 90, 280, 126)
            self.text("B", "Fly Leg", self.MID, 93, GREEN, "c")
            if row and 1 <= row < len(wps):
                self.text("C", wps[row - 1].ident, 109, 109)
                self._leg_symbol(g, wps[row], 183, 109)
                self.text("C", wps[row].ident, 209, 109)
            self._option("Activate?", 276, 131, True)
        elif not popup and g._leg_confirm is None and g._remove_confirm is None and g._restart_confirm is None \
                and g._fpl_menu is None and g.closest_point is not None:
            c = g.closest_point
            self.window(105, 40, 279, 158, "CLOSEST POINT OF FPL")
            self.label("FROM", 119, 70)
            self.box(115, 80, 187, 99)
            self.text("B", c["ident"], 151, 84, GREEN, "c")
            self.label("BRG", 119, 109)
            self.box(115, 119, 187, 138)
            self.value(self.mag(sc, c["brg"]), "dm", 151, 123, align="c", font="B")
            self.label("DIS", 201, 109)
            self.box(197, 119, 269, 138)
            self.value(f"{c['dis']:.2f}", "nm", 233, 123, align="c", font="B")
        else:
            super()._windows(sc)

    def question(self, title: str, lines, no: bool, *, y0: int = 0) -> None:
        super().question(title, lines, no, y0=75 - 7 * (len(lines) - 1))

    # -- NAV group ------------------------------------------------------------------------
    def _default_nav(self, sc) -> None:
        """The look-ahead map: the airplane at the bottom, the track at the top (Figure 3-4)."""
        g, s, own = sc.gns, self.s, sc.own
        area = pygame.Rect(64, 0, 256, 170)
        rng, up = g.default_nav_range(), own.track_deg
        pos, up = self._hold("Default NAV", getattr(sc, "ident_t", 0.0) or 0.0, own.pos, up, rng, False)
        ahead = destination(pos, up, (_PLANE_Y - area.centery) * rng / _ARC)
        self.chart(sc, area, ahead, up, area.h * rng / _ARC, level=g.map_declutter, own=True, setting=rng, plain=True,
                   taken=((67, 154, 38, 17), (64, 0, 64, 31), (256, 0, 64, 31), (148, 0, 70, 24)))
        pygame.draw.rect(s, BLACK, (64, 170, 256, 51))
        pygame.draw.rect(s, BLACK, (64, 0, 256, 24))
        pygame.draw.rect(s, BLACK, (64, 24, 59, 7))
        pygame.draw.rect(s, BLACK, (256, 24, 64, 7))
        self._arc(sc, up)
        self._range(rng, 85, 155, f"-{'ABC'[g.map_declutter - 1]}" if g.map_declutter else "", land=g.map_values["land"])
        # the track, in a bracket on top of the arc
        self.label("TRK", 148, 3)
        self.value(*self.data(sc, "TRK"), 207, 0)
        for a, b in (((172, 11), (172, 15)), ((172, 15), (189, 15)), ((189, 15), (193, 19)), ((197, 15), (193, 19)),
                     ((197, 15), (213, 15)), ((213, 11), (213, 15)), ((193, 19), (193, 24))):
            self._line(*a, *b)
        fe = g.field_edit
        for i, name in enumerate(g.nav_fields):
            cx, y = (95, 292)[i % 2], (3, 189)[i // 2]
            self._field_label(name, cx, y, fe is not None and fe["page"] != "Map" and fe["sel"] == i, "c")
            self.value(*self.data(sc, name), cx, y + 11, align="c")
        self._leg_line(sc)
        self._cdi(sc)

    def _leg_line(self, sc) -> None:
        g, nav = sc.gns, sc.nav
        if not nav.valid:
            return
        to = g.dto.target if g.dto is not None else g.fpl.to_wp
        frm = g.fpl.from_wp if g.dto is None else None
        if frm is not None and g._hold_state is None:
            self.text("C", nav.from_ident, 162, 172, GREEN, "r")
            self.label(self._tag(frm), 165, 179, MAGENTA)
        self._leg_symbol(g, to, 184, 173)
        x = self.text("C", nav.to_ident, 220, 172)
        self.label(self._tag(to), max(x + 4, 266), 179, MAGENTA)

    def _arc(self, sc, up: float) -> None:
        """The compass arc, 60 degrees to each side, with the course pointer on it."""
        s, cx, cy = self.s, self.MID, _PLANE_Y
        at = lambda deg, r: (cx + r * math.sin(math.radians(deg)), cy - r * math.cos(math.radians(deg)))      # noqa: E731
        top = norm360(up - sc.magvar)
        lines = [([at(a, _ARC) for a in range(-60, 61, 3)])]
        lines += [[at(a, _ARC + 1), at(a, _ARC + 8)] for a in (-45, 45)]
        names = []
        for h in range(0, 360, 10):
            rel = (h - top + 180.0) % 360.0 - 180.0
            if abs(rel) <= 60:
                lines.append([at(rel, _ARC), at(rel, _ARC - (8 if h % 30 == 0 else 5))])
                if h % 30 == 0 and abs(rel) < 58:
                    names.append((h, at(rel, _ARC - 16)))
        for color, width in ((BLACK, 3), (CYAN, 1)):
            for pts in lines:
                pygame.draw.lines(s, color, False, pts, width)
        for h, (x, y) in names:
            name = {0: "N", 90: "E", 180: "S", 270: "W"}.get(h)
            self.text("A" if name else "S", name or f"{h // 10}", round(x), round(y) - (5 if name else 3), CYAN, "c")
        nav = sc.nav
        rel = ((nav.dtk if nav.dtk is not None else 0.0) - up + 180.0) % 360.0 - 180.0
        if nav.valid and nav.dtk is not None and abs(rel) <= 60:
            r = math.radians(rel)
            tip = at(rel, _ARC)
            turn = lambda x, y: (tip[0] + x * math.cos(r) - y * math.sin(r), tip[1] + x * math.sin(r) + y * math.cos(r))  # noqa: E731
            pygame.draw.polygon(s, GREEN, [turn(*p) for p in ((-1, 0), (1, 0), (5, 14), (3, 15), (1, 9), (-1, 9), (-3, 15), (-5, 14))])

    def _cdi(self, sc) -> None:
        s, nav = self.s, sc.nav
        self.box(126, 192, 261, 211)
        for k in (-2, -1, 1, 2):
            pygame.draw.rect(s, CYAN, (192 + 27 * k, 200, 4, 4))
        scale = nav.cdi_scale_nm
        if not nav.valid or nav.xtk_nm is None or not scale:
            return
        d = -nav.xtk_nm / scale
        if abs(d) <= 1.0:
            pygame.draw.rect(s, GREEN, (round(192 + 54 * d), 193, 4, 18), 1)
        else:                                            # off scale: an arrow toward the course, and how far it is
            right = d > 0
            for i in range(6):
                x = (258 - i) if right else 129 + i
                self._line(x, 201 - i, x, 201 + i, GREEN)
            self.text("S", dis(abs(nav.xtk_nm)), 249 if right else 138, 198, GREEN, "r" if right else "l")
        frm = nav.to_from == "FROM"
        for i in range(8):
            y = (207 - i) if frm else 196 + i
            self._line(193 - i, y, 194 + i, y, GREEN)

    def _map_page(self, sc) -> None:
        g, s = sc.gns, self.s
        full, setup = not g.map_data_on, g.map_setup
        rect = pygame.Rect(64, 0, 109 if setup is not None else 256 if full else 193, 221)
        pan, rng = g.map_pan, sc.map_range_nm
        centre, up = (pan["centre"], pan["up"]) if pan else (sc.own.pos, g.map_up_deg())
        centre, up = self._hold("Map", getattr(sc, "ident_t", 0.0) or 0.0, centre, up, rng, pan is not None)
        proj = self.chart(sc, rect, centre, up, rng, level=g.map_declutter, own=True, taken=((66, 204, 42, 17),))
        if pan:
            self._pointer(sc, g, pan, proj, rect)
        if g.map_values["wind"] and g.wind is not None:
            self._wind_arrow(rect.right - 16, 38 if pan else 16, up, *g.wind)
        self._range(rng, 85, 206, f"-{g.map_declutter}" if g.map_declutter else "", land=g.map_values["land"])
        if setup is not None:
            self._map_setup(sc)
            return
        if full:
            return
        pygame.draw.rect(s, BLUE, (257, 0, 63, 221))
        self._line(257, 0, 257, 220)
        fe = g.field_edit
        for i, name in enumerate(g.map_fields):
            y = 42 * i
            self._field_label(name, 262, y + 11, fe is not None and fe["page"] == "Map" and fe["sel"] == i, "l")
            self.box(258, y + 21, 319, y + 42)
            if name == "WPT" and sc.nav.valid:
                self.label(self._tag(g.dto.target if g.dto is not None else g.fpl.to_wp), 296, y + 11, MAGENTA)
            self.value(*self.data(sc, name), 289, y + 25, align="c")

    def _map_setup(self, sc) -> None:
        g, s, w = sc.gns, self.s, sc.gns.map_setup
        pygame.draw.rect(s, BLUE, (173, 0, 147, 221))
        self._line(173, 0, 173, 220)
        self.label("MAP SETUP", 243, 1, WHITE, "c")
        self.label("GROUP", 178, 27)
        self.box(230, 21, 309, 40)
        self.field("B", w["group"], 234, 25, on=w["sel"] == 0, width=self.width("B", w["group"]) + 3)
        rows = g.variant.map_setup[w["group"]]
        if any(r[2] == "range" for r in rows):
            self.label("RANGE", 252, 47, CYAN, "c")
        if any(r[4] is not None for r in rows):
            self.label("TEXT", 292, 47, CYAN, "c")
        self.box(230, 57, 309, 218)
        for i, (key, (top, low), kind, _, text, _) in enumerate(rows, 1):
            y = 41 + 20 * i
            self.label(_WORDS.get(top, top), 178, y)
            self.label(_WORDS.get(low, low), 225, y + 8, CYAN, "r")
            v = g.map_values[key]
            hot = w["sel"] == i and w["col"] == 0
            if kind == "range":
                t = range_text(v)
                number, unit = (t[:-2], t[-2:]) if v else (t, "")
                color = BLACK if hot and self.blink else GREEN
                if hot and self.blink:
                    pygame.draw.rect(s, GREEN, (232, y, 41, 14))
                self.text("B", number, 264 if unit else 234, y + 1, color, "r" if unit else "l")
                if unit:
                    self.unit(unit, 266, y + 1, color)
            else:
                t = v if kind == "orientation" else "On" if v else "Off"
                self.field("B", t, 234, y + 1, on=hot, width=self.width("B", t) + 3)
            if text is not None:
                t = g.map_text[key]
                self.field("B", t, 277, y + 1, on=w["sel"] == i and w["col"] == 1, width=self.width("B", t) + 2)
        if w["list"] is not None:
            title, options, _ = g.map_setup_options()
            self.menu(title, options, w["list"], x1=300, y0=30 if w["sel"] == 0 else 50, rows=9)

    def _navcom(self, sc) -> None:
        g = sc.gns
        apt = g.navcom_airport()
        self.label(g.navcom_role().upper(), 85, 7, WHITE)
        self.box(151, 0, 290, 19)
        on = g.cursor.cursor_on
        if apt is not None:
            self.field("B", apt.ident, 155, 4, on=on and g.navcom_sel < 0)
            self._airport_icon(apt, 210, 10)
            self.text("B", getattr(apt, "use", "") or "Public", 233, 4)
        self._freq_list(g.navcom_frequencies(), g.navcom_sel if on else -1)

    def _freq_list(self, rows, sel: int, note: str = "") -> None:
        self.box(75, 26, 306, 207)
        top = max(0, min(sel - 6, len(rows) - 8)) if sel >= 0 else 0
        for i, fr in enumerate(rows[top:top + 8]):
            y = 33 + 22 * i
            self.text("B", _CALL.get(fr.label, fr.label), 80, y)
            if fr.note:
                self.text("E", "R", 228, y - 2)
                self.text("E", "X", 232, y + 5)
            hot = top + i == sel and self.blink
            if hot:
                pygame.draw.rect(self.s, GREEN, (238, y - 2, 63, 16))
            self._freq(fr.mhz, 3 if fr.radio == "COM" else 2, y - 1, BLACK if hot else GREEN, 270)
        self.scrollbar(309, 30, 207, top, 8, len(rows))

    def _satellites(self, sc) -> None:
        """The trainer has no GPS receiver: a slowly turning made-up constellation, with a good fix unless the signals are lost."""
        s, own = self.s, sc.own
        self.box(72, 1, 187, 96)
        pygame.draw.circle(s, GREEN, (130, 48), 43, 1)
        pygame.draw.circle(s, GREEN, (130, 48), 21, 1)
        s.blit(self._bitmap("..#../.###./#####/..#../..#../..#..", CYAN), (77, 6))
        self.label("N", 77, 20)
        self.box(72, 101, 316, 149)
        for y in (113, 125, 137):
            self._line(72, y, 316, y)
        t = sc.t / 240.0
        for i, prn in enumerate((3, 6, 9, 10, 15, 18, 21, 25, 26, 30)):
            a, r = math.radians(i * 137.5 + t * (1 if prn % 2 else -1) * 5), 5 + (i * 21) % 38
            x, y = round(130 + r * math.sin(a)), round(48 - r * math.cos(a))
            pygame.draw.rect(s, CYAN, (x - 7, y - 4, 14, 9))
            self.label(f"{prn:02d}", x, y - 3, BLACK, "c")
            h = 0 if sc.gns.no_fix else 44 - r // 2 + prn % 4
            pygame.draw.rect(s, CYAN, (78 + 20 * i, 149 - h, 13, h))
            self.label(f"{prn:02d}", 85 + 20 * i, 153, WHITE, "c")
        self.label("STATUS", 197, 5)
        self.box(193, 15, 316, 96)
        self.text("B", ("Acquiring Sat" if sc.gns.acquiring else "Searching Sky") if sc.gns.no_fix else "3D Navigation", 198, 26)
        self.label("EPE", 218, 54)
        lost = sc.gns.no_fix
        self.value("__" if lost else "49", "ft", 279, 51, font="B")
        self._line(215, 66, 284, 66)
        self.label("DOP", 218, 75)
        self.text("B", "_._" if lost else "1.1", 277, 72, GREEN, "r")
        for t_, x in (("POSITION", 72), ("TIME", 181), ("ALT", 261)):
            self.label(t_, x, 167)
        self.box(68, 177, 318, 212)
        self._line(175, 177, 175, 212)
        self._line(257, 177, 257, 212)
        self._lat_lon(own.pos, 81, 182, 14)
        self.value(time.strftime("%H:%M:%S", time.gmtime()), "utc", 250, 188)
        self.value(f"{own.altitude_ft:.0f}", "ft", 306, 188)

    def _lat_lon(self, p, x: int, y: int, step: int = 14) -> None:
        super()._lat_lon(p, x, y, step)

    def _vnav(self, sc) -> None:
        g, p = sc.gns, sc.gns.vnav
        on, f = g.cursor.cursor_on, g.vnav_field
        st = g.vnav_status(getattr(sc.own, "altitude_ft", None), getattr(sc.own, "gs_kt", None))
        self.title("VERTICAL NAVIGATION", -1)
        self.label("TARGET ALTITUDE", 86, 21)
        self.box(82, 31, 300, 52)
        self._cursor_value(f"{p.target_alt_ft:.0f}", "ft", 135, 35, on and f == 1, "C")
        self.text("C", "MSL", 195, 35)
        self.label("TARGET POSITION", 86, 62)
        self.box(82, 72, 300, 93)
        self.value("0.0", "nm", 135, 76)
        self.text("C", "Before", 158, 76)
        self.field("C", p.target_ident or "_____", 230, 76, on=on and f == 0)
        self.label("VS PROFILE", 86, 103)
        self.box(82, 113, 172, 134)
        self._cursor_value(f"{p.vs_fpm:.0f}", "fm", 145, 117, on and f == 2, "C")
        self.label("VSR", 214, 103)
        self.box(210, 113, 300, 134)
        self.value(f"{st.required_vs_fpm:.0f}" if st.valid and st.required_vs_fpm is not None else "____", "fm", 271, 117)
        self.label("STATUS", 86, 148)
        self.box(82, 158, 300, 179)
        d = st.distance_to_tod_nm
        if p.armed and st.valid and d is not None:
            t = st.time_to_tod_min
            if d > 0 and t is not None and t < 6000:
                sec = int(t * 60)
                self.text("C", "Begin Descent in" if p.vs_fpm < 0 else "Begin Climb in", 86, 162)
                self.text("C", f"{sec // 3600:02d}:{sec // 60 % 60:02d}:{sec % 60:02d}", 292, 162, GREEN, "r")
            elif d <= 0:
                self.text("C", "Descend to Target" if p.vs_fpm < 0 else "Climb to Target", 86, 162)

    # -- FPL group ----------------------------------------------------------------------------
    @staticmethod
    def plan_rows(wps) -> list[tuple[str, int]]:
        """As on the 430, with a line of its own for each hold."""
        out = []
        for kind, i in Screen430.plan_rows(wps):
            out.append((kind, i))
            if kind == "wp" and wps[i].hold and wps[i].hold_inbound_true is not None:
                out.append(("hold", i))
        return out

    def _flight_plan(self, sc) -> None:
        g, s = sc.gns, self.s
        wps, ed, active = self._plan_head(g, (84, 12, 108, 31), (113, 12, 301, 31), 88, 117, 16)
        for t, x in (("WAYPOINT", 80), ("DTK", 167), ("DIS", 222), ("CUM", 281)):
            self.label(t, x, 38)
        self.box(69, 48, 314, 215)
        act = active if sc.nav.valid else -1
        rows = self.plan_rows(wps)
        cur = ed["row"] if ed is not None and g.cursor.cursor_on else None
        rows += [("wp", len(wps))] if cur is not None or len(rows) < 6 else []
        want = cur if cur is not None else max(act, 0)
        at = next((k for k, r in enumerate(rows) if r == ("wp", want)), 0)
        top = max(0, min(at - 1 if cur is None else at - 3, len(rows) - 6))
        cum = [0.0]
        for a, b in zip(wps, wps[1:]):
            cum.append(cum[-1] + g._leg_nm(a, b))
        where = {}
        for k in range(6):
            y = 54 + 28 * k
            kind, i = rows[top + k] if top + k < len(rows) else ("wp", len(wps) + 1)
            if kind == "hdr":
                w = wps[i]
                word = {"approach": "Approach", "star": "Arrival", "sid": "Departure"}[w.proc_kind]
                name = approach_name(w.proc_ident)[0] if w.proc_kind == "approach" else w.proc_ident
                flown = act >= i and wps[act].proc_kind == w.proc_kind
                if not flown:                             # reverse video until the procedure is being flown
                    pygame.draw.rect(s, CYAN, (79, y + 1, 164, 14))
                self.text("B", f"{word} {name}", 80, y + 2, CYAN if flown else BLACK)
                continue
            if kind == "hold":
                w = wps[i]
                self.text("C", "hold", 80, y)
                self.value(self.mag(sc, w.hold_inbound_true), "dm", 192, y)
                if w.hold_leg_nm:
                    self.value(dis(w.hold_leg_nm), "nm", 247, y)
                else:
                    self.text("C", hms(w.hold_leg_min or 1.0), 245, y, GREEN, "r")
                continue
            hot = cur == i
            if hot and (ed.get("buf") is not None or i >= len(wps)):
                self.ident_entry(ed.get("buf") or g._entry_class.seeded(""), 81, y, font="C")
            if i >= len(wps):
                if not hot:
                    self.text("C", "_____", 80, y)
                for unit, x, t in (("dm", 192, "___"), ("nm", 247, "___"), ("nm", 306, "___")):
                    self.value(t, unit, x, y)
                continue
            where[i] = y
            w = wps[i]
            if not (hot and ed.get("buf") is not None):
                self.field("C", w.ident, 80, y, on=hot, width=self.width("C", w.ident) + 3)
            self.label(self._tag(w), 133, y + 7, MAGENTA)
            if i:
                live = i == act
                self.value(self.mag(sc, sc.nav.dtk if live else initial_bearing(wps[i - 1].pos, w.pos)), "dm", 192, y)
                leg = sc.nav.dist_nm if live else g._leg_nm(wps[i - 1], w)
                self.value(dis(leg), "nm", 247, y)
                ahead = cum[i] if act < 0 or i < act else (sc.nav.dist_nm or 0.0) + cum[i] - cum[act]
                self.value(dis(ahead), "nm", 306, y)
        if act in where:
            y = where[act] + 7
            if g.dto is None and act - 1 in where:
                y0 = where[act - 1] + 7
                pygame.draw.lines(s, MAGENTA, False, [(77, y0), (72, y0), (72, y), (75, y)], 3)
            else:
                pygame.draw.line(s, MAGENTA, (71, y), (75, y), 3)
            for i in range(5):
                self._line(74 + i, y - 4 + i, 74 + i, y + 4 - i, MAGENTA)
        self.scrollbar(316, 54, 215, top, 6, len(rows))

    def _catalog(self, sc) -> None:
        g = sc.gns
        cat = g.fpl_catalog
        used = sum(p is not None for p in cat)
        self.title("FLIGHT PLAN CATALOG")
        for t, x, n in (("USED", 83, used), ("EMPTY", 194, len(cat) - used)):
            self.label(t, x, 19)
            bx = 114 if t == "USED" else 232
            self.box(bx, 13, bx + 61, 32)
            self.text("B", str(n), bx + 31, 17, GREEN, "c")
        self.label("FPL", 75, 38)
        self.label("COMMENT", 111, 38)
        self.box(71, 48, 314, 215)
        on = g.cursor.cursor_on
        top = max(0, min(g.cat_sel - 3, len(cat) - 6)) if on else 0
        for k, i in enumerate(range(top, min(len(cat), top + 6))):
            y = 56 + 28 * k
            text = (cat[i].comment or "").replace("/", " / ") if cat[i] is not None else "_____ / _____"
            hot = on and i == g.cat_sel and self.blink
            if hot:
                pygame.draw.rect(self.s, GREEN, (76, y - 1, 234, 14))
            self.text("B", str(i + 1), 92, y, BLACK if hot else GREEN, "r")
            self.text("B", self.fit(text, 200), 102, y, BLACK if hot else GREEN)
        self.scrollbar(316, 54, 215, top, 6, len(cat))

    # -- Direct-to ---------------------------------------------------------------------------------
    def _direct_to(self, sc, d) -> None:
        g, s = sc.gns, self.s
        X, Y = 77, 5                                       # the window's corner
        self._page(sc, g.cursor.page_name)
        self.window(X, Y, X + 229, Y + 207)
        ent = g.dto_entry(d)
        self.label("SELECT", X + 54, Y + 10, WHITE)
        self.icon("dto", X + 101, Y + 9, WHITE)
        self.label("WAYPOINT", X + 124, Y + 10, WHITE)
        for y in (21, 105, 140):
            self._rule(X + 2 + 4 * (y > 21), X + 228 - 6 * (y > 21), Y + y)
        self.label("IDENT, FACILITY & CITY", X + 16, Y + 28)
        self.box(X + 12, Y + 38, X + 219, Y + 98)
        if d.typed is not None:
            self.text("B", ent.ident if ent is not None else "_____", X + 17, Y + 43)
        else:
            self.ident_entry(d, X + 17, Y + 43, on=d.field == "ident" and not d.confirming)
        name, place = self._names(sc.db, ent)
        for x, y, t in ((126, 43, self._region(ent)), (17, 62, name), (17, 81, place)):
            if (d.field, y) in (("name", 62), ("city", 81)):
                self._dto_text(d, self.fit(t, 198), X + x, Y + y)
            elif t:
                self.text("B", self.fit(t, 198 if x == 17 else 90), X + x, Y + y)
            elif ent is None:
                self.text("B", "_" * (8 if x == 126 else 22), X + x, Y + y)
        if ent is not None:
            self._entry_icon(ent, X + 88, Y + 49)
        for tag, x, bx, bw, field, names in (("FPL", 14, 38, 67, "fpl", g.dto_plan_idents),
                                             ("NRST", 121, 152, 67, "nrst", g.dto_nearest_idents)):
            self.label(tag, X + x, Y + 121)
            self.box(X + bx, Y + 114, X + bx + bw, Y + 133)
            idents = names()
            if idents:
                on = d.field == field
                t = idents[d.row % len(idents)] if on else idents[0]
                if on:
                    self.field("B", t, X + bx + 4, Y + 118, on=True)
                else:
                    self.text("B", t, X + bx + 4, Y + 118, grey=True)
        self.label("POSITION", X + 15, Y + 150)
        self.box(X + 11, Y + 160, X + 123, Y + 195)
        if ent is not None:
            self._lat_lon(ent.pos, X + 26, Y + 165)
        else:
            self.text("B", "_ __°__.__'", X + 26, Y + 165)
            self.text("B", "____°__.__'", X + 26, Y + 179)
        self.label("CRS", X + 156, Y + 150)
        self.box(X + 152, Y + 160, X + 219, Y + 179)
        self._cursor_value(self.mag(sc, g.dto_course_true(d)) if ent is not None else "___", "dm", X + 195, Y + 164,
                           d.field == "crs")
        if ent is not None:
            self._option("Activate?", X + 217, Y + 186, d.confirming and self.blink)
        if d.field in ("fpl", "nrst"):
            names = g.dto_plan_idents() if d.field == "fpl" else g.dto_nearest_idents()
            if names:
                self.menu("FPL" if d.field == "fpl" else "NEAREST", names, d.row % len(names),
                          x1=X + (123 if d.field == "fpl" else 226), y0=Y + 124, rows=4)

    # -- PROC ------------------------------------------------------------------------------------------
    def _procedures(self, sc, dlg) -> None:
        self.title("PROCEDURES")
        self.box(76, 13, 309, 124)
        for i, text in enumerate(("Activate Vectors-To-Final?", *_PROC_ROWS[1:])):
            y = 19 + 22 * i
            on = i == dlg.sel and i not in dlg.disabled
            if on:
                pygame.draw.rect(self.s, GREEN, (80, y - 1, 225, 14))
            self.text("B", text, 82, y, BLACK if on else GREEN, grey=i in dlg.disabled)
        self.label("LOADED PROCEDURES", self.MID, 139, CYAN, "c")
        self.box(76, 149, 309, 210)
        g = sc.gns
        for i, (tag, kind) in enumerate((("APR", "approach"), ("ARVL", "star"), ("DEP", "sid"))):
            self.label(tag, 80, 157 + 20 * i)
            ident = next((w.proc_ident for w in g.fpl.waypoints if w.proc_kind == kind), "")
            t = "____ -"
            if ident:
                apt = g._proc_airport_for(kind) if kind == "sid" else g._proc_airport or g._proc_airport_for(kind)
                t = f"{apt} - {approach_name(ident)[0] if kind == 'approach' else ident}"
            self.text("B", t, 116, 154 + 20 * i)

    def _proc_page(self, sc, ident: str, kind: str, dlg) -> None:
        g, db = sc.gns, sc.db
        apt = db.airport(ident) if db is not None else None
        on = dlg is None and g.cursor.cursor_on
        self._apt_header("APT", apt, g.wpt_entry if on else None)
        appr = kind == "approach"
        rect = pygame.Rect(69, 22, 178 if appr else 183, 196)
        name, trans = self._proc_choice(sc, ident, kind, dlg, apt)
        legs = self._proc_legs(g, ident, name, trans)
        if legs:
            self._fit_chart(sc, rect, [w.pos for w in legs], legs)
        else:
            pygame.draw.rect(self.s, BLACK, rect)
        pygame.draw.rect(self.s, CYAN, rect, 1)
        step = dlg.step if dlg is not None else ""
        text, gps = approach_name(name) if appr else (name, False)
        level, path_id = g.published_service(ident, name) if appr and legs else ("", "")
        if path_id:                                        # 530W: the WAAS approach ID and the service level (500W guide p. 129)
            self.box(rect.x, rect.y, rect.x + 34, rect.y + 13)
            self.text("A", path_id, rect.x + 17, rect.y + 2, WHITE, "c")
        if level:
            self.box(rect.right - 62, rect.bottom - 14, rect.right - 1, rect.bottom - 1)
            self.text("A", level, rect.right - 31, rect.bottom - 12, GREEN, "c")
        if appr:
            self.label("APPROACH", 253, 31)
            self.box(249, 41, 319, 74)
            hot = step == "PROC"
            if hot:
                pygame.draw.rect(self.s, GREEN, (251, 43, 67, 30))
            c = BLACK if hot else GREEN
            first, _, rest = text.partition(" ")
            two = self.width("B", text) > (56 if gps else 63)
            self.text("B", first if two else text, 253, 45, c)
            if two:
                self.text("B", rest, 253, 59, c)
            if gps and text:
                self.unit("gps", 255 + self.width("B", rest if two else text), 59 if two else 45, c)
            self.label("TRANS", 253, 90)
            self.box(249, 100, 319, 119)
            self.field("B", self.fit(trans, 64), 253, 104, on=step == "TRANS", width=65)
        else:
            rwy, tr = self._split_transition(sc, ident, name, trans)
            rows = (("ARRIVAL", name), ("TRANS", tr), ("RUNWAY", rwy)) if kind == "star" else \
                (("DEP", name), ("RUNWAY", rwy), ("TRANS", tr))
            for i, (tag, t) in enumerate(rows):
                self.label(tag, 259, 31 + 45 * i)
                self.box(255, 41 + 45 * i, 317, 60 + 45 * i)
                hot = (i == 0 and step == "PROC") or (bool(t) and i > 0 and step == "TRANS")
                self.field("B", self.fit(t, 56), 259, 45 + 45 * i, on=hot, width=56)
        if dlg is None:
            return
        sel = dlg.sel if step == "LOADACT" else -1
        self._option("Load?", 296, 165, sel == 0)
        if appr:
            self.label("OR", 278, 187)
            self._option("Activate?", 309, 201, sel == 1)
        if step == "PROC":
            opts = [approach_name(o) if appr else (o, False) for o in dlg.options]
            self.menu({"approach": "APPROACH", "star": "ARRIVAL", "sid": "DEP"}[kind], [o for o, _ in opts], dlg.sel, x1=256,
                      y0=49, rows=8, tags={i: 13 for i, o in enumerate(opts) if o[1]})
        elif step == "TRANS":
            iaf = {i: 14 for i, o in enumerate(dlg.options) if appr and o != "VECTORS"}
            self.menu("TRANS", dlg.options, dlg.sel, x1=256, y0=108, rows=5, tags=iaf)
        elif step == "CAUTION":
            self.question("NOT APPROVED FOR GPS", ["GPS guidance is for", "monitoring only.", "Load approach?"], dlg.sel == 1)

    @staticmethod
    def _split_transition(sc, apt: str, name: str, trans: str) -> tuple[str, str]:
        """The CIFP names a runway transition like any other: shown in the RUNWAY box, the rest in TRANS."""
        return (trans, "") if trans.startswith("RW") and trans[2:4].isdigit() else ("", trans)

    def _fit_chart(self, sc, rect, points, legs, ranges=None) -> None:
        super()._fit_chart(sc, rect, points, legs, at=(rect.x + 20, rect.bottom - 16))

    # -- WPT group ----------------------------------------------------------------------------------------
    def _apt_header(self, tag: str, ent, buf, *, kind: str | None = None) -> None:
        self.label(tag, 71, 7, WHITE)
        self.box(97, 0, 246, 19)
        if buf is not None:
            self.ident_entry(buf, 101, 4)
        elif ent is not None:
            self.text("B", ent.ident, 101, 4)
        if ent is not None:
            self._entry_icon(ent, 165, 10)
            self.text("B", (getattr(ent, "use", "") or "Public") if kind is None else kind, 190, 4)

    def _done(self, g) -> None:
        if g._wpt_return is not None:
            self._option("Done?", 309, 4, not g.cursor.cursor_on)

    def _place(self, sc, ent, city: str) -> None:
        """The top box of an airport's, NDB's or VOR's page."""
        self.label("FACILITY, CITY & REGION", 77, 30)
        self.box(73, 40, 315, 95)
        for i, t in enumerate((ent.name.upper(), city, self._region(ent)) if ent is not None else ()):
            self.text("B", self.fit(t, 230), 77, 44 + 18 * i)

    def _position_box(self, ent, x1: int = 185) -> None:
        self.label("POSITION", 77, 109)
        self.box(73, 119, x1, 152)
        if ent is not None:
            self._lat_lon(ent.pos, 87, 123)
        else:
            self.text("B", "_ __°__.__'", 87, 123)
            self.text("B", "____°__.__'", 87, 137)

    def _airport(self, sc) -> None:
        g = sc.gns
        apt = g.lookup(g.wpt_entry.ident(), "Airport")
        self._apt_header("APT", apt, self._wpt_ident(g))
        self._done(g)
        self._place(sc, apt, (apt.city or "") if apt is not None else "")
        self._position_box(apt, 315)
        for t, x, y in (("ELEV", 189, 109), ("FUEL", 254, 109), ("APPROACH", 77, 168), ("RADAR", 189, 168), ("AIRSPACE", 254, 168)):
            self.label(t, x, y)
        self.box(73, 178, 315, 197)
        for x in (185, 250):
            self._line(x, 119, x, 152)
            self._line(x, 178, x, 197)
        if apt is None:
            return
        if apt.elev_ft is not None:
            self.value(str(apt.elev_ft), "ft", 218, 131, align="c", font="B")
        for i, kind in enumerate(apt.fuel[:2]):
            self.text("B", kind, 283, 123 + 14 * i if len(apt.fuel) > 1 else 131, GREEN, "c")
        cls = next((a.cls for a in sc.db.airspaces if len(a.cls) == 1 and a.rings and a.near(apt.pos, 1.0) and a.distance_nm(apt.pos) <= 0
                    and not a.floor_ft), "") if sc.db is not None else ""
        for t, x in ((g.best_approach(apt.ident), 129), ("Yes" if apt.comms.get("APP") else "No", 218), (cls, 283)):
            self.text("B", t, x, 182, GREEN, "c")

    def _runway(self, sc) -> None:
        g = sc.gns
        apt = g.lookup(g.wpt_entry.ident(), "Airport Runway")
        self._apt_header("APT", apt, self._wpt_ident(g))
        self._done(g)
        self.box(69, 25, 231, 217)
        self.label("RUNWAY", 238, 27)
        self.box(234, 37, 317, 60)
        self.label("INFO", 239, 66)
        for y0, y1 in ((76, 120), (125, 167), (172, 216)):
            self.box(234, y0, 317, y1)
        ends = g.wpt_runways()
        if apt is None or not ends:
            return
        rwy = ends[min(g.wpt_sel, len(ends) - 1)]
        pairs = self._runway_pairs(ends)
        other = next((b if a is rwy else a for a, b in pairs if rwy in (a, b)), None)
        name = "-".join(r.number for r in (rwy, other) if r is not None)
        self.field("B", name, 276 - self.width("B", name) // 2, 43, on=g.cursor.cursor_on and g.wpt_field == 1)
        if rwy.length_ft:
            self.value(str(rwy.length_ft), "ft", 239 + self.width("B", str(rwy.length_ft)) + 2, 84, font="B")
        if rwy.width_ft:
            self.value(f"x {rwy.width_ft}", "ft", 308, 101, font="B")
        surface, lights = apt.runway_info(rwy.ident)
        first, _, rest = surface.title().partition(" ")
        self.text("B", self.fit(first, 76), 238, 131)
        self.text("B", self.fit(rest or ("Surface" if first else ""), 66), 247, 148)
        self.text("B", self.fit(lights.title() or "", 76), 238, 179)
        self._airport_diagram(sc, apt, pairs, pygame.Rect(70, 26, 161, 191), (89, 202))

    def _waypoint(self, sc) -> None:
        """Intersection, NDB, VOR and User Waypoint pages."""
        g = sc.gns
        page = g.cursor.page_name
        if page == "User Waypoint":
            self._user_waypoint(sc)
            return
        ent = g.lookup(g.wpt_entry.ident(), page)
        self._apt_header({"Intersection": "INT"}.get(page, page), ent,
                         self._wpt_ident(g), kind="")
        self._done(g)
        if page in ("NDB", "VOR"):
            city = sc.db.navaid_city.get((ent.ident, ent.name.upper()), "") if ent is not None and sc.db is not None else ""
            self._place(sc, ent, city)
            self._position_box(ent, 315)
            self.label("FREQ", 189, 109)
            self.label("WX BRDCST", 254, 109)
            for x in (185, 250):
                self._line(x, 119, x, 152)
            if ent is None:
                return
            if page == "VOR":
                self.text("B", {"H": "Hi Alt.", "L": "Lo Alt.", "T": "Terminal"}.get(ent.nav_class[2:3], ""), 190, 4)
            freq = f"{ent.freq_mhz:.2f}" if page == "VOR" else f"{ent.freq_khz:.1f}"
            self.field("B", freq, 218 - self.width("B", freq) // 2, 130, on=page == "VOR" and g.cursor.cursor_on and g.wpt_field == 1)
            self.label("VAR", 246, 83)
            v = ent.magvar_deg
            self.text("B", f"{'E' if v >= 0 else 'W'}{abs(v):03.0f}°", 311, 80, GREEN, "r")
            return
        near = sc.db.nearest_navaids(ent.pos, 1, max_nm=200.0, ndb=False)[:1] if ent is not None else []
        ref, rad, far = "_____", "___", "___"
        if near:
            n = near[0]
            ref, far = n.ident, dis(great_circle_nm(n.pos, ent.pos))
            rad = f"{norm360(initial_bearing(n.pos, ent.pos) - n.magvar_deg):03.0f}"
        self.label("REGION", 81, 30)
        self.box(77, 40, 189, 59)
        self.text("B", self._region(ent), 81, 44)
        self.label("POSITION", 81, 70)
        self.box(77, 80, 189, 115)
        if ent is not None:
            self._lat_lon(ent.pos, 91, 85)
        self.label("NEAREST VOR", 209, 30)
        self.box(205, 40, 309, 59)
        self.text("B", ref, 209, 44)
        if near:
            self.icon(self._vor_icon(near[0]), 253, 46, CYAN)
        self.box(205, 59, 309, 116)
        self._line(257, 59, 257, 116)
        self.label("RAD", 209, 64)
        self.label("DIS", 261, 64)
        self.value(rad, "dm", 242, 76, font="B")
        self.value(far, "nm", 298, 76, font="B")

    # -- NRST group -------------------------------------------------------------------------------------------
    def _nearest_list(self, sc, kind: str, hits, on: bool) -> None:
        g = sc.gns
        fr = kind in ("VOR", "NDB")
        bx, dx = (183, 239) if fr else (221, 298)
        self.label(kind.upper() if kind != "User" else "WPT", 88, 21)
        self.label("BRG", bx - 21, 21)
        self.label("DIS", dx - 21, 21)
        self.label("FREQ" if fr else "", 270, 21)
        self.box(76, 31, 309, 210)
        top = max(0, min(g.nrst_sel - 6, len(hits) - 8)) if on else 0
        for k, e in enumerate(hits[top:top + 8]):
            y, sel = 38 + 22 * k, on and top + k == g.nrst_sel
            self.field("B", e.ident, 80, y, on=sel and g.nrst_col == 0)
            self._entry_icon(e, 139, y + 6)
            self._bearing(sc, e.pos, bx, dx, y)
            if fr:
                f = f"{e.freq_mhz:.2f}" if kind == "VOR" else f"{e.freq_khz:.1f}"
                self.field("B", f, 302 - self.width("B", f), y, on=sel and g.nrst_col == 1)
        self.scrollbar(312, 36, 210, top, 8, len(hits))

    def _nearest_airports(self, sc, hits, on: bool) -> None:
        g = sc.gns
        for t, x in (("APT", 88), ("BRG", 164), ("DIS", 224), ("APR", 284)):
            self.label(t, x, 21)
        self.box(76, 31, 309, 210)
        top = max(0, min(g.nrst_sel - 3, len(hits) - 4)) if on else 0
        for k, a in enumerate(hits[top:top + 4]):
            y, sel = 39 + 45 * k, on and top + k == g.nrst_sel
            if k:
                self._line(80, y - 9, 306, y - 9)
            self.field("B", a.ident, 80, y, on=sel and g.nrst_col == 0)
            self._airport_icon(a, 135, y + 6)
            self._bearing(sc, a.pos, 185, 245, y)
            self.text("B", g.best_approach(a.ident), 303, y, GREEN, "r")
            fr = g.nearest_frequency("Nearest APT", a)
            if fr is not None:
                self.text("B", {"TOWER": "twr", "CTAF": "ctaf", "UNICOM": "uni"}[fr.label], 118, y + 16, GREEN, "r")
                self.field("B", f"{fr.mhz:.3f}", 129, y + 16, on=sel and g.nrst_col == 1)
            self.text("B", "rwy", 213, y + 16)
            if a.longest_runway_ft:
                self.value(str(a.longest_runway_ft), "ft", 295, y + 16, font="B")
        self.scrollbar(312, 36, 210, top, 4, len(hits))

    def _facility(self, sc, kind: str, hits, on: bool) -> None:
        g = sc.gns
        self.label(kind, 80, 21)
        self.box(76, 31, 309, 68)
        self.label("FREQ", 80, 82)
        fss = kind == "FSS"
        self.box(76, 92, 155, 166)
        if fss:
            self._line(76, 147, 155, 147)
            self.label("VOR", 80, 154)
        for t, y in (("BRG", 92), ("DIS", 120)):
            self.label(t, 224, y + 7)
            self.box(248, y, 309, y + 19)
        if not hits:
            return
        i = min(g.nrst_facility, len(hits) - 1)
        f = hits[i]
        self.field("B", str(i + 1), 80, 35, on=on)
        name = getattr(f, "voice_call", "") or getattr(f, "artcc", "")
        self.text("B", self.fit(name.upper(), 205), 97, 35)
        if f.ident and f.ident != name:
            self.text("B", self.fit(f.ident.upper(), 205), 97, 51)
        rows, n = g.facility_frequencies(f), 3 if fss else 4
        top = max(0, min(g.nrst_freq_sel - n + 1, len(rows) - n))
        for k in range(n):
            if top + k < len(rows):
                self.field("B", f"{rows[top + k].mhz:.3f}", 81, 96 + 18 * k, on=on and top + k == g.nrst_freq_sel)
            else:
                self.text("B", "___.___", 81, 96 + 18 * k)
        if fss:
            self.text("B", "___", 110, 151)
        self.value(self.mag(sc, initial_bearing(sc.own.pos, f.pos)), "dm", 293, 96, font="B")
        self.value(dis(great_circle_nm(sc.own.pos, f.pos)), "nm", 293, 124, font="B")

    def _nearest_airspace(self, sc, hits, on: bool) -> None:
        g, own = sc.gns, sc.own
        self.box(76, 31, 309, 210)
        top = max(0, min(g.nrst_sel - 3, len(hits) - 4)) if on else 0
        for k in range(4):
            y = 39 + 45 * k
            if k:
                self._line(80, y - 9, 305, y - 9)
            if top + k >= len(hits):
                self.text("B", "_" * 20, 80, y)
                self.text("B", "_" * 20, 98, y + 16)
                continue
            aw = hits[top + k]
            name = self.fit((aw.name or aw.ident).upper(), 215)
            self.field("B", name, 80, y, on=on and top + k == g.nrst_sel, width=226)
            cat = aw.alert_category(own.pos, own.track_deg, own.gs_kt or 0.0)
            self.text("B", {"near": "Within 2nm of airspace"}.get(cat) or _AIRSPACE_STATUS.get(
                cat, f"{aw.distance_nm(own.pos):.1f}nm"), 98, y + 16)
            if cat in ("ahead", "near_ahead"):
                t = aw.time_to_entry_s(own.pos, own.track_deg, own.gs_kt or 0.0)
                if t is not None:
                    self.text("B", hms(t / 60.0), 296, y + 16, GREEN, "r")
        self.scrollbar(312, 36, 210, top, 4, len(hits))

    def _airspace(self, sc, info) -> None:
        g, aw, own = sc.gns, info.airspace, sc.own
        agency = g.airspace_controlling(aw)
        if info.freqs_open:
            self.title("FREQUENCIES")
            freqs = agency[1] if agency else ()
            self.label("CONTROLLING AGENCY", 80, 21)
            self.box(76, 31, 309, 50)
            self.text("B", self.fit(agency[0].upper() if agency else "", 226), 80, 35)
            self.box(76, 60, 309, 210)
            top = max(0, info.freq_sel - 6)
            for k, mhz in enumerate(freqs[top:top + 6]):
                self.field("B", f"{mhz:.3f}", 82, 68 + 20 * k, on=top + k == info.freq_sel)
            self._option("Done?", 303, 192, info.freq_sel == len(freqs))
            return
        self.title(aw.title)
        self._option("Done?", 309, 4, info.sel == 1)
        for t, x, y in (("NAME", 80, 25), ("CONTROLLING AGENCY", 80, 70), ("STATUS", 80, 115), ("VERT LIMITS", 203, 115)):
            self.label(t, x, y)
        self.box(76, 35, 309, 54)
        self.text("B", self.fit((aw.name or aw.ident).upper(), 226), 80, 39)
        self.box(76, 80, 309, 99)
        self.text("B", self.fit(agency[0].upper() if agency else "", 226), 80, 84)
        self.box(76, 125, 187, 162)
        cat = aw.alert_category(own.pos, own.track_deg, own.gs_kt or 0.0)
        self.text("B", {"inside": "Inside"}.get(cat, _AIRSPACE_STATUS.get(cat, f"{aw.distance_nm(own.pos):.1f}nm")), 131, 129,
                  GREEN, "c")
        t = aw.time_to_entry_s(own.pos, own.track_deg, own.gs_kt or 0.0) if cat in ("ahead", "near_ahead") else None
        if t is not None:
            self.text("B", hms(t / 60.0), 131, 147, GREEN, "c")
        self.box(199, 125, 310, 162)
        self._line(203, 144, 307, 144)
        for ft, y in ((aw.ceiling_ft, 129), (aw.floor_ft, 147)):
            if ft == 0:
                self.text("B", "Surface", 255, y, GREEN, "c")
            elif ft is not None:
                self.value(str(ft), "ft", 249, y, font="B")
                self.text("B", "agl" if aw.ceiling_agl and y == 129 or aw.floor_agl and y == 147 else "msl", 262, y)
        self._option("View Frequencies?", 248, 200, info.sel == 0)

    def _option(self, text: str, x: int, y: int, on: bool) -> None:
        if on:
            w = self.width("B", text)
            pygame.draw.rect(self.s, WHITE, (x - w - 1, y - 1, w + 3, 14))
        self.text("B", text, x, y, BLUE if on else WHITE, "r")

    # -- AUX group, messages --------------------------------------------------------------------------------------
    def _aux_list(self, g, page: str) -> None:
        self.title(page.upper(), 1)
        self.box(80, 16, 308, 209)
        for k, (name, there) in enumerate(g.aux_items(page)):
            y = 26 + 26 * k
            hot = g.cursor.cursor_on and k == g.aux_sel and self.blink
            if hot:
                pygame.draw.rect(self.s, GREEN, (88, y - 1, 212, 14))
            self.text("B", name, 90, y, BLACK if hot else GREEN, grey=not there and not hot)

    def _trip(self, sc) -> None:
        g = sc.gns
        wps, gs = g.fpl.waypoints, sc.own.gs_kt or 0.0
        self.title("TRIP PLANNING")
        for t, x, y in (("FPL", 80, 18), ("LEG", 125, 18), ("DEP TIME", 81, 75), ("DEP DATE", 167, 75), ("GS", 272, 75),
                        ("DTK", 97, 94), ("DIS", 183, 94), ("ETE", 269, 94), ("ESA", 97, 151), ("ETA", 269, 151)):
            self.label(t, x, y)
        self.box(76, 28, 309, 71)
        self.box(76, 104, 309, 147)
        self.text("B", "00", 80, 32)
        now = time.time()
        self.value(time.strftime("%H:%M", time.gmtime(now)), "utc", 122, 56, font="B")
        self.text("B", time.strftime("%d-%b-%y", time.gmtime(now)).upper(), 154, 56)
        self.value(f"{gs:.0f}", "kt", 290, 56, font="B")
        if len(wps) < 2:
            self.text("B", "No flight plan", 125, 32)
            return
        self.text("B", "Cum", 125, 32)
        self.text("B", wps[0].ident, 170, 32)
        self.text("B", "-", 220, 32)
        self.text("B", wps[-1].ident, 242, 32)
        total = sum(g._leg_nm(a, b) for a, b in zip(wps, wps[1:]))
        ete = total / gs * 60 if gs > 5 else None
        self.value(self.mag(sc, initial_bearing(wps[0].pos, wps[-1].pos)), "dm", 118, 108, font="B")
        self.value(dis(total), "nm", 204, 108, font="B")
        self.text("B", f"{int(ete) // 60:02d}:{int(ete) % 60:02d}" if ete is not None else "__:__", 297, 108, GREEN, "r")
        self.value("____", "ft", 122, 132, font="B")
        eta = time.strftime("%H:%M", time.gmtime(now + ete * 60)) if ete is not None else "__:__"
        self.value(eta, "utc", 299, 132, font="B")

    def _timers(self, sc) -> None:
        self.title("FLIGHT TIMERS")
        t = int(sc.t)
        run = f"{t // 3600:02d}:{t // 60 % 60:02d}:{t % 60:02d}"
        now = time.strftime("%H:%M", time.gmtime(time.time() - sc.t))
        for i, (n, v, how) in enumerate((("GENERIC", run, "Up"), ("DEPARTURE", now, "Power-on"), ("TOTAL TRIP", run, "Power-on"))):
            y = 28 + 58 * i
            self.label(n, 80, y)
            self.label("CRITERIA" if i else "DIRECTION", 165 if i else 162, y)
            self.box(76, y + 10, 309, y + 29)
            if i == 1:
                self.value(v, "utc", 119, y + 14, font="B")
            else:
                self.text("B", v, 80, y + 14)
            self.text("B", how, 192, y + 14, GREEN, "c")

    def _database(self, sc) -> None:
        db = sc.db
        self.title("DATABASE VERSIONS")
        self.box(76, 14, 309, 139)
        self._line(80, 72, 306, 72)
        self.text("B", "FAA Navigation Database", 80, 18)
        day = lambda d: d.strftime("%d-%b-%y").upper() if d else "__-___-__"      # noqa: E731
        self.label("CYCLE", 87, 41)
        self.text("B", getattr(db, "cycle", "") or "____", 128, 36)
        self.label("EFF", 87, 59)
        self.text("B", day(db and db.effective), 111, 54)
        self.label("EXP", 198, 59)
        self.text("B", day(db and db.expires), 223, 54)
        self.text("B", "US Land Database", 80, 77)
        self.label("SOURCE", 87, 100)
        self.text("B", "USGS, Natural Earth" if self.land else "Not found", 131, 95)

    def _terrain_versions(self, sc) -> None:
        t = sc.gns.terrain
        self.title("TERRAIN DATABASE VERSIONS")
        self.box(76, 14, 309, 195)
        self._line(80, 72, 306, 72)
        self.text("B", "US Terrain Database", 80, 18)
        self.label("SOURCE", 87, 41)
        self.text("B", "Not found" if t.failed else "USGS 100 m grid", 131, 36)
        self.text("B", "US Obstacle Database", 80, 77)
        self.label("SOURCE", 87, 100)
        self.text("B", "FAA DOF" if t.obstacles else "Not loaded", 131, 95)
        if t.obstacles.effective:
            self.label("EFF", 87, 118)
            self.text("B", t.obstacles.effective.upper(), 111, 113)

    def _cdi_alarms(self, sc) -> None:
        g = sc.gns
        self.title("CDI / ALARMS")
        for t, x, y in (("SELECTED CDI", 80, 13), ("SYSTEM CDI", 203, 13), ("ILS CDI CAPTURE", 80, 50), ("ARRIVAL ALARM", 203, 50),
                        ("AIRSPACE ALARMS", 80, 88)):
            self.label(t, x, y)
        for x in (76, 199):
            for y in (23, 60):
                self.box(x, y, x + 111, y + 19)
        v = g.cdi_alarm_max_nm
        hot = self.blink and g.aux_row == 0
        t = "Auto" if v is None else f"{v:.2f}"
        x = 131 - self.width("B", t) // 2
        if hot:
            pygame.draw.rect(self.s, GREEN, (x - 2, 26, self.width("B", t) + (13 if v is not None else 4), 14))
        self.text("B", t, x, 27, BLACK if hot else GREEN)
        if v is not None:
            self.unit("nm", x + self.width("B", t) + 2, 27, BLACK if hot else GREEN)
        self.value(dis(sc.nav.cdi_scale_nm), "nm", 274, 27, font="B")
        self.text("B", "Auto", 131, 64, GREEN, "c")
        self.text("B", "Off", 205, 64)
        self.box(76, 98, 309, 218)
        self._alarm_lines(g, 82, 102, 299, 19, 2)

    def _sbas(self, sc) -> None:
        g = sc.gns
        self.title("SBAS SELECTION", 1)
        self.box(80, 16, 308, 209)
        self.text("B", "WAAS", 90, 26)
        self.field("B", "On" if g.waas_on else "Off", 270, 26, on=g.aux_list is None, width=26)
        if g.aux_list is not None:
            self.menu("ENABLED", ["Off", "On"], g.aux_list, x1=272, y0=28, rows=2)

    def _units(self, sc) -> None:
        self.title("UNITS / POSITION")
        self.box(141, 13, 308, 131)
        v = sc.magvar
        rows = (("HEADING", "Auto"), ("DIS, SPD", "Nautical (nm, kt)"), ("ALT, VS", "Feet (ft, fpm)"),
                ("PRESSURE", "Inches (hg)"), ("TEMP", "Celsius (C)"), ("FUEL", "Gallons (gl)"))
        for i, (n, t) in enumerate(rows):
            self.label(n, 82, 22 + 19 * i)
            self.text("B", t, 147, 19 + 19 * i)
        self.text("B", f"{'E' if v >= 0 else 'W'}{abs(v):03.0f}°", 299, 19, GREEN, "r")
        for t, y, what in (("POSITION FORMAT", 140, "hddd°mm.mmm'"), ("MAP DATUM", 181, "WGS 84")):
            self.label(t, 82, y)
            self.box(78, y + 10, 308, y + 31)
            self.text("B", what, 84, y + 15)

    def _messages(self, sc) -> None:
        """A window over the page (Figure 1-15)."""
        self._page(sc, sc.gns.cursor.page_name)
        self.window(84, 16, 301, 201)
        self.label("MESSAGES", self.MID, 26, WHITE, "c")
        self.box(94, 36, 291, 175)
        a, k, b = "Press ", "MSG", " to continue"
        x = self.text("B", a, 120, 181, CYAN) + 5
        x1 = self.text("B", k, x + 3, 181, CYAN)
        pygame.draw.rect(self.s, CYAN, (x, 178, x1 - x + 3, 18), 1)
        self.text("B", b, x1 + 3, 181, CYAN)
        y = 41
        for m in (sc.messages or ["No messages"]):
            line = ""
            for word in m.split() + [""]:
                if word and self.width("B", f"{line} {word}") <= 188:
                    line = f"{line} {word}".strip()
                    continue
                if y > 160:
                    return
                self.text("B", line, 98, y)
                y, line = y + 15, f"  {word}"
            y += 9

    # -- TERRAIN --------------------------------------------------------------------------------------------------
    def _terrain_corner(self, t) -> None:
        s = self.s
        self._backed("TERRAIN", 67, 1, CYAN)
        self._backed("TRK", 229, 1, CYAN)
        pygame.draw.rect(s, BLACK, (262, 0, 58, 25))
        self.text("S", "MSL", 287, 1, CYAN)
        s.blit(self._bitmap(self._GPS_G[0], CYAN), (307, 1))
        s.blit(self._bitmap(self._GPS_G[1], CYAN), (315, 1))
        thousands, rest = divmod(max(0, round(t.alt_ft / 20.0) * 20), 1000)
        x = 288 if thousands else 0
        if thousands:
            self.text("C", str(thousands), x, 9, GREEN, "r")
        self.text("A", f"{rest:03d}" if thousands else str(rest), 311, 10, GREEN, "r")
        self.unit("ft", 313, 11, GREEN)

    def _terrain_popup(self, alert) -> None:
        """The alert window (Figure 12-3); a caution flashes."""
        self.window(76, 56, 311, 164)
        self.label("TERRAIN ALERT", self.MID, 65, WHITE, "c")
        on = self.blink or not alert.caution
        self.box(84, 76, 303, 100, YELLOW if on else BLACK)
        self.text("C", alert.text, self.MID, 81, BLACK if on else YELLOW, "c")
        for y, key, what in ((110, "ENT", "TERRAIN PAGE"), (124, "CLR", "PREVIOUS PAGE")):
            self.label("PRESS", 114, y)
            pygame.draw.rect(self.s, CYAN, (150, y - 2, 24, 11), 1)
            self.label(key, 153, y)
            self.label(f"- {what}", 178, y)
        self.label("TERRAIN PAGE MENU PROVIDES", self.MID, 139, CYAN, "c")
        self.label("A MEANS TO INHIBIT TERRAIN", self.MID, 149, CYAN, "c")


__all__ = ["Screen530", "W", "H"]
