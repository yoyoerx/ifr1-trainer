"""startup_screen.py - drawing for `startup`, `fuel_planning` and `checklists`.

Mixed into `gns430_screen.Screen430` and so into the 530's screen: what differs is the tables of places. Drawn after the
figures of the two Pilot's Guides (sec. 1.3, 10.2 and 10.3). The unit type page is in the trainer's own plain letters and says
that this is a simulation; the maker's mark is not drawn.
"""

from __future__ import annotations

from datetime import date

import pygame

from checklists import CHECK_CELLS, ITEMS_MAX, LISTS_MAX
from fuel_planning import FUEL_TYPES
from gns430_map import BLACK, BLUE, CYAN, GREEN, MAGENTA, WHITE, YELLOW
from startup import SELFTEST_PLACES

RED = (226, 40, 32)
_ARROW = "...#..../...##.../######../#######./######../...##.../...#...."
_TICK = "..........#/.........##/........##./#......##../##....##.../.##..##..../..####...../...##......"
_TOWER = "#..#..#/.#.#.#./..#.#../...#.../..#.#../..#.#../.#...#./.#...#./#.....#"
_DISC = "..###../.#####./#######/#######/#######/.#####./..###.."
_PEAKS = (".......#..../......###.../.....#####../..#..#####../.###.######./#####.#####.", "............/............/............/............/............/..#........../.###..####../#####.######")
_LAND = "##.###.##/#.......#/.#.###.#./#..#.#..#/#..###..#/.#.#.#.#./..#...#../...###..."

# box 1, box 2, the two text rows in each, the middle of the columns' labels, where their units begin, the right of a time, the
# four rows of labels, the mode line, and the first row's places: plan, leg, from, arrow, to
_FUEL_430 = dict(boxes=((60, 20, 233, 51), (60, 75, 233, 106)), rows=((24, 39), (79, 94)), mid=(86, 146, 216), unit=(104, 159, 218),
                 time=227, labels=(55, 66, 110), mode=(64, 11), leg=92, at=(63, 92, 128, 175, 189), name=132)
_FUEL_530 = dict(boxes=((76, 28, 309, 71), (76, 104, 309, 147)), rows=((32, 56), (108, 132)), mid=(106, 192, 273), unit=(108, 201, 291),
                 time=297, labels=(76, 94, 151), mode=(79, 18), leg=124, at=(80, 124, 168, 223, 241), name=168)
# USED and EMPTY: label, box; the list's box, first row, pitch, rows, text, right end of the cursor; the open list: name box, tick boxes
_CHECK_430 = dict(used=((75, 18), (106, 12, 133, 27)), empty=((154, 18), (193, 12, 221, 27)), box=(61, 33, 232, 113), y=39, pitch=20,
                  rows=4, x=72, end=222, name=(61, 12, 233, 27), mark=69, item=87, bar=235)
_CHECK_530 = dict(used=((82, 19), (114, 13, 175, 32)), empty=((193, 19), (232, 13, 293, 32)), box=(76, 37, 309, 210), y=45, pitch=29,
                  rows=6, x=88, end=298, name=(76, 13, 309, 32), mark=85, item=106, bar=312)


class StartupPages:
    """Mixed into `gns430_screen.Screen430`."""

    @property
    def _big(self) -> bool:
        return self.SIZE[0] > 240

    def _entered(self, g, name: str, text: str, unit: str, x: int, y: int, hot: bool, left: int = 0) -> None:
        """A number the pilot can enter, its unit at ``x``, or further right if the digits would begin before ``left``."""
        if hot and g.fuel_edit is not None:
            x = max(x, left + (self.width("B", "0") + 1) * len(g.fuel_edit[0]) + 2)
            self._digits(*g.fuel_edit, x - 2, y, tenths=name == "ff")
            self.unit(unit, x, y, GREEN)
            return
        self._cursor_value(text, unit, x, y, hot)

    # -- fuel planning (sec. 10.2) --------------------------------------------------------
    def _fuel_planning(self, sc) -> None:
        g, p, gl = sc.gns, _FUEL_530 if self._big else _FUEL_430, "GL" if self._big else "gl"
        self.title("FUEL PLANNING")
        for b in p["boxes"]:
            self.box(*b)
        hot = "" if g.fuel_change is not None else g.fuel_places()[g.fuel_sel]
        (mx, my), (y1, y2), (y3, y4) = p["mode"], *p["rows"]
        plan_x, leg_x, from_x, arrow_x, to_x = p["at"]
        a, b, _ = g.fuel_trip()
        if g.fuel_by_plan:
            self.label("FPL", mx, my)
            self.label("LEG", p["leg"], my)
            self.field("B", f"{g.fuel_plan:02d}", plan_x, y1, on=hot == "plan")
            self.field("B", f"{g.fuel_leg:02d}" if g.fuel_leg else "Cum", leg_x, y1, on=hot == "leg")
        else:
            self.label("POINT TO POINT", mx, my)
        for name, text, x in (("from", a, from_x), ("to", b, to_x)):
            if hot == name and g.fuel_ident is not None:
                self.ident_entry(g.fuel_ident, x, y1)
            else:
                self.field("B", text or "_____", x, y1, on=hot == name)
        self.s.blit(self._bitmap(_ARROW, GREEN), (arrow_x, y1 + 2))
        for name, text, unit, x in (("fob", f"{g.fuel_fob:.0f}", gl, p["unit"][0]), ("ff", f"{g.fuel_ff:.1f}", gl, p["unit"][1]),
                                    ("gs", f"{g.fuel_speed():.0f}", "kt", p["unit"][2])):
            self._entered(g, name, text, unit, x, y2, hot == name, p["boxes"][0][0] + 4)
        for t, x in zip(("FOB", "FLOW", "GS"), p["mid"]):
            self.label(t, x, p["labels"][0], CYAN, "c")
        found = g.fuel_results()
        for i, name in enumerate(g.fuel_fields):
            x, y = p["mid"][i % 3], y4 if i > 2 else y3
            at = g.fuel_change == i
            ly = p["labels"][2 if i > 2 else 1]
            if at:
                pygame.draw.rect(self.s, CYAN, (x - 25, ly - 1, 50, 9))
            self.label(name, x, ly, BLUE if at else CYAN, "c")
            v, ux = found[name], p["unit"][i % 3]
            if name in ("LRES", "ENDUR"):
                m = int(v * 60.0 + 1e-6)
                t = f"{m // 60:02d}:{m % 60:02d}" if m < 6000 else "__:__"
                self.text("B", t, p["time"] if i % 3 == 2 else ux + 7, y, GREEN, "r")
            elif name == "EFF":
                self.text("B", f"{v:.1f}", ux, y, GREEN, "r")
            elif name == "RNG":
                self.value("____" if v >= 9999.5 else f"{v:.2f}" if v < 9.995 else f"{v:.1f}" if v < 99.95 else f"{v:.0f}", "nm", ux, y, font="B")
            else:
                self.value(f"{v:.1f}" if v < 999.95 else f"{v:.0f}", gl, ux, y, font="B")
        if g.aux_list is not None:
            self.menu("SELECT FIELD TYPE", [f"{n}{self.TAB}- {t}" for n, t in FUEL_TYPES], g.aux_list)

    # -- checklists (sec. 10.3) ---------------------------------------------------------------
    def _check_text(self, g, text: str, x: int, y: int, end: int, hot: bool) -> None:
        """One line of 16 characters; with the cursor on it, in a block to ``end``."""
        if hot and g.check_edit is not None:
            self._spelled(g.check_edit[0], g.check_edit[1], x, y)
        else:
            self.field("B", text or "_" * CHECK_CELLS, x, y, on=hot, width=end - x + 2)

    def _checklists(self, sc) -> None:
        g, p = sc.gns, _CHECK_530 if self._big else _CHECK_430
        if g.check_open is not None:
            self._checklist(g, p)
            return
        self.title("CHECKLISTS")
        order, rows = g.check_order(), p["rows"]
        for name, ((lx, ly), b), n in (("USED", p["used"], len(order)), ("EMPTY", p["empty"], LISTS_MAX - len(order))):
            self.label(name, lx, ly)
            self.box(*b)
            self.text("B", str(n), (b[0] + b[2]) // 2, b[1] + 4, GREEN, "c")
        self.box(*p["box"])
        top = max(0, min(g.check_sel - rows + 1, LISTS_MAX - rows))
        for k in range(rows):
            i = top + k
            self._check_text(g, g.checklists[order[i]][0] if i < len(order) else "", p["x"], p["y"] + p["pitch"] * k, p["end"], i == g.check_sel)
        self.scrollbar(p["bar"], p["box"][1] + 4, p["box"][3] - 1, top, rows, LISTS_MAX)

    def _checklist(self, g, p) -> None:
        self.title("CHECKLIST")
        name, items = g.checklists[g.check_open]
        self.box(*p["name"])
        self.text("B", name, p["x"], p["name"][1] + 4)
        self.box(*p["box"])
        rows, edit = p["rows"], g.check_edit
        shown = [(i, t) for i, t in enumerate(items)]
        if edit is not None and edit[2] == "insert" and g.check_row < len(items):
            shown.insert(g.check_row, (None, ""))            # the new step stands before the one that follows it
        elif len(items) < ITEMS_MAX:
            shown.append((None, ""))
        top = max(0, min(g.check_row - rows + 2 if g.check_row < len(shown) - 1 else g.check_row - rows + 1, len(shown) - rows))
        for k, (i, t) in enumerate(shown[top:top + rows]):
            y = p["y"] + p["pitch"] * k
            pygame.draw.rect(self.s, CYAN, (p["mark"], y, 10, 10), 1)
            if i in g.check_done:
                self.s.blit(self._bitmap(_TICK, MAGENTA), (p["mark"] + 1, y - 2))
            self._check_text(g, t, p["item"], y, p["end"], top + k == g.check_row)
        self.scrollbar(p["bar"], p["box"][1] + 4, p["box"][3] - 1, top, rows, len(shown))

    # -- switching on (sec. 1.3) ------------------------------------------------------------------
    def _startup(self, sc) -> None:
        g, s, (w, h) = sc.gns, self.s, self.SIZE
        if g.start_page == "selftest":
            (self._self_test_530 if self._big else self._self_test_430)(sc)
            return
        s.fill(BLACK)
        if g.start_page == "type":
            self.text("C", g.variant.name, w // 2, h * 2 // 5, WHITE, "c")
            self.text("B", "Training simulation", w // 2, h * 7 // 10, WHITE, "c")
            self.text("B", "Not for navigation", w // 2, h * 7 // 10 + 14, WHITE, "c")
        elif g.start_page == "software":
            self.text("B", "Software Version", w // 2, h * 2 // 5, WHITE, "c")
            self.text("B", "IFR-1 Trainer", w // 2, h * 2 // 5 + 16, WHITE, "c")
        elif g.start_page == "database":
            self._database_page(sc)

    def _database_page(self, sc) -> None:
        """A line for each database there is; yellow = out of date."""
        g, big = sc.gns, self._big
        x, icon, y, pitch, more = (43, 19, 30, 22, " Database") if big else (33, 10, 10, 18, "")
        t, db = g.terrain, sc.db
        lines = []
        if self.land:
            lines.append((((_LAND, CYAN),), f"Basemap Land{more}", False))
        if t is not None and not t.failed:
            lines.append((((_PEAKS[0], RED), (_PEAKS[1], YELLOW)), f"Terrain{more}", False))
        if t is not None and t.obstacles:
            lines.append((((_TOWER, YELLOW),), f"Obstacle{more} {t.obstacles.effective.upper()}".rstrip(), False))
        if db is not None and db.expires:
            old = (g.today or date.today()) >= db.expires
            lines.append((((_DISC, MAGENTA),), f"Aviation{more} Expires {db.expires.strftime('%d-%b-%Y').upper()}", old))
        else:
            lines.append((((_DISC, MAGENTA),), f"Aviation{more}", False))
        for i, (marks, text, old) in enumerate(lines):
            for rows, color in marks:
                self.s.blit(self._bitmap(rows, color), (icon, y + pitch * i + 1))
            self.text("B", text, x, y + pitch * i, YELLOW if old else WHITE)
        if big:
            for i, text in enumerate(("All map and terrain data", "provided is only to be used", "as a general reference to", "your surroundings and as an",
                                      "aid to situational awareness.")):
                self.text("B", text, 160, 150 + 16 * i, WHITE, "c")
        self._ok(True, BLACK)

    def _ok(self, on: bool, ink=BLUE) -> None:
        x, y = (274, 203) if self._big else (204, 113)
        if on:
            pygame.draw.rect(self.s, WHITE, (x, y, 37 if self._big else 32, 14 if self._big else 13))
        self.text("B", "OK?", x + (18 if self._big else 15), y + 1, ink if on else WHITE, "c")

    def _self_test_lines(self, sc) -> dict[str, tuple[str, str]]:
        rx = None if sc.radios is None else sc.radios.nav2 if sc.second_unit else sc.radios.nav1
        obs = f"{round(rx.obs_deg) % 360 or 360:03d}" if rx is not None else "___"
        return {"LCDI": ("Half Left", ""), "LFLG": ("Out of View", ""), "VCDI": ("Half Up", ""), "VFLG": ("Out of View", ""),
                "TO/FRM": ("To", ""), "ANNUN": ("On", ""), "RMI": ("135", "d"), "OBS": (obs, "dm"), "DTK": ("150", "dm")}

    def _shown(self, line: tuple[str, str], x: int, y: int) -> None:
        end = self.text("B", line[0], x, y)
        if line[1]:
            self.unit(line[1], end + 1, y, GREEN)

    def _self_test_430(self, sc) -> None:
        g, lines = sc.gns, self._self_test_lines(sc)
        at = SELFTEST_PLACES[g.start_sel]
        self.text("S", "INSTRUMENT PANEL SELF-TEST", 120, 0, WHITE, "c")
        self.box(36, 14, 140, 65)
        for i, n in enumerate(("LCDI", "LFLG", "VCDI", "VFLG")):
            self.label(n, 5, 19 + 12 * i)
            self._shown(lines[n], 39, 16 + 12 * i)
        for n, x, y, x1 in (("TO/FRM", 5, 73, 47), ("RMI", 52, 73, 94), ("OBS", 99, 73, 141), ("ANNUN", 5, 103, 47), ("DTK", 52, 103, 94)):
            self.label(n, x + 2, y)
            self.box(x, y + 8, x1, y + 23)
            self._shown(lines[n], x + 4, y + 10)
        self.box(181, 14, 234, 62)
        for i, (n, name, text) in enumerate((("CAP", "cap", f"{g.fuel_cap:.0f}"), ("FOB", "fob", f"{g.fuel_fob:.0f}"), ("FF", "ff", f"{g.fuel_ff:.1f}"))):
            self.label(n, 157, 19 + 16 * i)
            self._entered(g, name, text, "gl", 226, 17 + 15 * i, at == name)
        self._option("Set Full Fuel?", 235, 83, at == "full" and self.blink)
        self._option("Go To Chklist?", 235, 98, at == "lists" and self.blink)
        self._ok(at == "ok" and self.blink)

    def _self_test_530(self, sc) -> None:
        g, lines = sc.gns, self._self_test_lines(sc)
        at = SELFTEST_PLACES[g.start_sel]
        self.text("S", "INSTRUMENT PANEL SELF-TEST", 160, 1, WHITE, "c")
        self.box(59, 21, 159, 208)
        for i, (n, line) in enumerate(lines.items()):
            self.label(n, 10, 32 + 20 * i)
            self._shown(line, 66, 29 + 20 * i)
        pygame.draw.line(self.s, BLACK, (181, 30), (181, 203))
        pygame.draw.line(self.s, CYAN, (182, 30), (182, 203))
        for i, (n, name, text) in enumerate((("FUEL CAPACITY", "cap", f"{g.fuel_cap:.0f}"), ("FUEL ON-BOARD", "fob", f"{g.fuel_fob:.0f}"),
                                             ("FUEL FLOW", "ff", f"{g.fuel_ff:.1f}"))):
            self.label(n, 204, 18 + 38 * i)
            self.box(200, 28 + 38 * i, 300, 47 + 38 * i)
            self._entered(g, name, text, "GL", 256, 32 + 38 * i, at == name)
        for text, name, y in (("Set Full Fuel?", "full", 131), ("Go To Checklists?", "lists", 162)):
            self._option(text, 200 + self.width("B", text), y, at == name and self.blink)
            pygame.draw.line(self.s, BLACK, (200, y + 20), (300, y + 20))
            pygame.draw.line(self.s, CYAN, (200, y + 21), (300, y + 21))
        self._ok(at == "ok" and self.blink)


__all__ = ["StartupPages"]
