"""gns430_screen.py - the GNS 430's own 240 x 128 pixel screen.

Every page is laid out pixel for pixel as in the screen pictures of the GNS 430
Pilot's Guide (190-00140-00 Rev P): the COM / VLOC column at the left, the
annunciator boxes under it, the page, and the bottom line. ``Screen430.draw``
takes the same ``Scene`` the rest of ``render.py`` draws and returns a surface
of that size; the caller scales it. It only reads state: what the knobs and keys
do is ``gpsnav.py`` / ``guide_pages.py``.
"""

from __future__ import annotations

import math
import re
import time

import pygame

from gns430_font import FONTS
from gpsnav import airport_frequencies
from gns430_map import MapPages
from guide_extras_screen import ExtraPages
from startup_screen import StartupPages
from guide_pages import FIELD_TYPES, NO_LAND_NM, OVERZOOM_NM, WPT_PROC_KIND, public_use
from navmath import arc_points, great_circle_nm, initial_bearing, norm360, reciprocal

W, H = 240, 128
BLACK, WHITE = (2, 4, 10), (246, 248, 252)
BLUE, CYAN, GREEN = (24, 52, 176), (96, 222, 244), (76, 230, 66)
MAGENTA, YELLOW = (238, 74, 226), (255, 240, 46)
LAKE = (60, 96, 220)

# the little two-letter units after a number: (dx, dy, rows) parts, from the top of 12 px digits
_UNITS = {
    "nm": ((0, 1, "##./#.#/#.#/#.#"), (0, 8, "##.#./#.#.#/#.#.#/#.#.#")),
    "dm": ((0, 1, ".##./#..#/#..#/.##."), (1, 7, "#...#/##.##/#.#.#/#...#/#...#")),
    "d": ((0, 1, ".##./#..#/#..#/.##."),),
    "kt": ((0, 0, "#../#.#/##./#.#/#.#"), (2, 6, ".#./.#./###/.#./.#./..#")),
    "ft": ((0, 0, ".##/.#./###/.#./.#./.#."), (3, 6, ".#./.#./###/.#./.#./..#")),
    "fm": ((0, 0, "..#/.#./###/.#./.#."), (0, 6, "##.#./#.#.#/#.#.#/#.#.#")),
    "gl": ((1, -1, ".##/#.#/.##/..#/##."), (2, 5, "#../#../#../###")),
    "GL": ((0, -1, "###/#../#.#/###"), (4, 4, "#../#../#../#../###")),
    "utc": ((0, 1, "#.#/#.#/###"), (0, 5, "###/.#./.#."), (0, 9, "###/#../###")),
    "gps": ((0, 0, ".##/#../#.#/.##"), (4, 3, "##./#.#/##./#.."), (6, 6, ".##/.#./..#/.#.")),
    "NM": ((0, -1, "##./#.#/#.#/#.#"), (0, 4, "##.#./#.#.#/#.#.#/#.#.#")),          # after 7 px digits
    "FT": ((0, -1, ".##/.#./###/.#."), (3, 3, ".#./###/.#./.##")),
}
_ICONS = {
    "pointer": "########    /#######     /######      /#######     /########    /### #####   /##   #####  /#     #####"
               "/       #####/        ### /         #  ",
    "disc": "  #####  / ####### /#########/#########/#########/#########/#########/ ####### /  #####  ",
    "ring": "  #####  / ##   ## /##     ##/#       #/#       #/#       #/##     ##/ ##   ## /  #####  ",
    "arrow": "............####../#################./##################/#################./"
             "............####../............###.../............##..../............#.....",
    "dto": "...######...##..../...##...##..###.../...##...##..####../#################./##################/"
           "#################./...##...##..####../...##...##..###.../...######...##..../...#####....#.....",
    "hold": "......#######################..../.....#########################.../....##.....................###../"
            "....##......................##../...##........................##./...##........................##./"
            "...##........................##./....##......................##../....##.................##..###../"
            ".....###################..####.../.#######################..#######/........................##......",
    "arc": "......########..../...####......###../..###........####./.##.......#######/##.........#####./"
           "##..........###.../##..........##..../#...........#.....",
    "vor": "..#...#../.#######./###...###/.#.....#./..#...#../...#.#.../...###...",
    "vortac": "..#...#../.#######./###...###/.#..#..#./..#...#../...###.../...###...",
    "vordme": "#########/#.#...#.#/##.....##/#...#...#/##.....##/#.#...#.#/#########",
    "ndb": "...#.#.../.#.....#./...###.../#.#...#.#/..#.#.#../#.#...#.#/...###.../.#.....#./...#.#...",
    "int": "....#..../...###.../..#####../.#######./#########",
    "wpt": "#####/#####/#####/#####/#####",
}
_PLANE = ((0, -7), (0, 6)), ((-7, 0), (7, 0)), ((-3, 6), (3, 6))
_CALL = {"ATIS": "ATIS", "CLEARANCE": "Clearance", "GROUND": "Ground", "TOWER": "Tower", "CTAF": "CTAF",
         "UNICOM": "Unicom", "APPROACH": "Approach", "DEPARTURE": "Departure"}
_PROC_ROWS = ("Activate Vector-To-Final?", "Activate Approach?", "Select Approach?", "Select Arrival?",
              "Select Departure?")
_APPR = {"I": "ILS", "L": "LOC", "B": "BC", "X": "LDA", "U": "SDF", "R": "RNAV", "P": "GPS", "J": "GLS", "V": "VOR",
         "S": "VOR", "D": "VOR", "H": "RNP", "N": "NDB", "Q": "NDB", "T": "TCN"}
_GROUND_ONLY = frozenset("ILBXU")           # no "gps" mark: not to be flown on GPS guidance
_WPT_TAG = {"Intersection": "INT", "NDB": "NDB", "VOR": "VOR"}
_REGIONS = {"K1": "NW USA", "K2": "SW USA", "K3": "NC USA", "K4": "SC USA", "K5": "NE USA", "K6": "NE USA",
            "K7": "SE USA", "K": "USA", "PA": "ALASKA", "P": "PACIFIC", "C": "CANADA", "M": "MEXICO", "T": "CARIBBEAN"}
_AIRSPACE_STATUS = {"inside": "Inside of airspace", "near_ahead": "Ahead < 2nm", "near": "Within 2nm",
                    "ahead": "Ahead"}
TURN_ALERT_S = 10.0                   # the 530W counts the last seconds to a turn
_RUNWAY_NM = 5.0                      # airports are drawn as runways up to this map range


def approach_name(ident: str) -> tuple[str, bool]:
    """A CIFP approach ident as the unit words it, and whether it has the "gps" mark: ``I35`` -> ``ILS 35``."""
    m = re.match(r"^([A-Z])(\d\d[LRCB]?)-?([A-Z]?)$", ident)
    if m:
        return f"{_APPR.get(m[1], m[1])} {m[2]}{m[3]}", m[1] not in _GROUND_ONLY
    return ident, ident[:3] not in ("LOC", "LDA", "ILS")


def hms(minutes: float | None) -> str:
    """Time en route: min:sec below an hour, hours:min above."""
    if minutes is None or minutes >= 6000:
        return "__:__"
    s = max(0, int(minutes * 60))
    return f"{s // 60:02d}:{s % 60:02d}" if s < 3600 else f"{s // 3600:02d}:{s // 60 % 60:02d}"


def dis(nm: float | None) -> str:
    if nm is None:
        return "___"
    return f"{nm:.2f}" if nm < 10 and nm < 9.995 else (f"{nm:.1f}" if nm < 99.95 else f"{nm:.0f}")


def lat_lon(p) -> tuple[str, str]:
    def part(v, pos, neg, width):
        m = round(abs(v) * 6000)
        return f"{pos if v >= 0 else neg}{m // 6000:{width}d}°{m % 6000 / 100:05.2f}'"
    return part(p.lat, "N", "S", 3), part(p.lon, "E", "W", "03").replace(" ", "")


class Screen430(MapPages, ExtraPages, StartupPages):
    # what differs in a screen of another size (gns530_screen.py)
    SIZE = (W, H)
    fonts = FONTS                       # by use: S labels, E map text, B page text, C big values
    PANE, MID, FOOT = 55, 147, 119      # the page: its left edge, its middle, the line under it
    TOP = 0                             # the y of a title
    ROW_H = {"B": 12, "C": 14, "S": 9}  # a highlighted row of each font
    # windows: title y, its underline y, first row y, row pitch, most rows of a page menu
    LIST = (8, 17, 23, 14, 6)
    OVERZOOM = OVERZOOM_NM
    RANGE_CENTRED = False               # the map range is centred on its place, not begun there
    KEEPS_GROUP = False                 # the bottom line stays that of the page under a Direct-to or message window
    TAB = "  "                          # between the columns of a list; a tab is a fixed column
    INSET = 1                           # of the pointer's figures at the top of the map
    # the TERRAIN page: the airplane and the ring's radius, 360 and 120 degree view; the range's place in both
    TERRAIN = ((147, 60, 57), (147, 113, 106), (87, 95), (57, 109))
    LETTERS = "B"                       # the font of N, E, S and W on a compass

    def __init__(self):
        W, H = self.SIZE
        self.s = pygame.Surface((W, H))
        self._glyphs: dict = {}
        self._near: tuple | None = None
        self._map_init()
        self._dither = pygame.Surface((W, H), pygame.SRCALPHA)
        for y in range(H):
            for x in range(y % 2, W, 2):
                self._dither.set_at((x, y), (*BLACK, 255))

    # -- drawing primitives ------------------------------------------------
    def _bitmap(self, rows: str, color) -> pygame.Surface:
        key = (rows, color)
        img = self._glyphs.get(key)
        if img is None:
            lines = rows.split("/")
            img = pygame.Surface((max(map(len, lines)), len(lines)), pygame.SRCALPHA)
            for y, line in enumerate(lines):
                for x, c in enumerate(line):
                    if c == "#":
                        img.set_at((x, y), (*color, 255))
            self._glyphs[key] = img
        return img

    def width(self, font: str, text: str) -> int:
        _, space, glyphs = self.fonts[font]
        w = 0
        for c in text:
            if c == "\t":
                w = 51
                continue
            g = glyphs.get(c)
            w += space if g is None else g[0] + max(map(len, g[2].split("/"))) + g[1] + 1
        return max(0, w - 1)

    def text(self, font: str, text: str, x: int, y: int, color=GREEN, align: str = "l", grey: bool = False) -> int:
        """Draw ``text``; returns the x after it. ``align``: l, c or r of ``x``. ``grey``: a disabled option."""
        text = str(text)
        _, space, glyphs = self.fonts[font]
        if any(c not in glyphs and c not in " \t" for c in text):
            text = "".join(c if c in glyphs or c in " \t" else (c.upper() if c.upper() in glyphs else " ") for c in text)
        x = int(x) - {"l": 0, "c": self.width(font, text) // 2, "r": self.width(font, text) - 1}[align]
        x0 = x
        for c in text:
            g = glyphs.get(c)
            if g is None:
                x = x0 + 51 if c == "\t" else x + space
                continue
            img = self._bitmap(g[2], color)
            self.s.blit(img, (x + g[0], y))
            x += g[0] + img.get_width() + g[1] + 1
        if grey:
            r = pygame.Rect(x0, y, x - x0, self.fonts[font][0]).clip(self.s.get_rect())
            for yy in range(r.top, r.bottom):
                for xx in range(r.left + (yy + r.left) % 2, r.right, 2):
                    self.s.set_at((xx, yy), BLACK if font != "B" or color == GREEN else BLUE)
        return x

    def unit(self, name: str, x: int, y: int, color=GREEN) -> None:
        for dx, dy, rows in _UNITS[name]:
            self.s.blit(self._bitmap(rows, color), (x + dx, y + dy))

    def value(self, text: str, unit: str, x: int, y: int, color=GREEN, align: str = "r", font: str = "C") -> None:
        """A number with its stacked unit. ``x`` is where the unit starts ("r") or the middle of both ("c")."""
        if align == "c":
            x += (self.width(font, text) + (7 if unit else 0)) // 2 - (5 if unit else 0)
        self.text(font, text, x - 2, y, color, "r")
        if unit:
            self.unit(unit, x, y, color)

    def icon(self, name: str, x: int, y: int, color) -> None:
        self.s.blit(self._bitmap(_ICONS[name], color), (x, y))

    def box(self, x0: int, y0: int, x1: int, y1: int, fill=BLACK, edge=CYAN) -> None:
        r = (x0, y0, x1 - x0 + 1, y1 - y0 + 1)
        pygame.draw.rect(self.s, fill, r)
        pygame.draw.rect(self.s, edge, r, 1)

    def label(self, text: str, x: int, y: int, color=CYAN, align: str = "l") -> None:
        self.text("S", text, x, y, color, align)

    def title(self, text: str, y: int = 0) -> None:
        self.text("S", text, self.MID + 1, y + self.TOP, WHITE, "c")

    def field(self, font: str, text: str, x: int, y: int, *, on: bool = False, width: int = 0) -> None:
        """Green text, or with the cursor on it a flashing green block with black text."""
        if on and self.blink:
            w = width or self.width(font, text) + 3
            pygame.draw.rect(self.s, GREEN, (x - 2, y - 1, w + 1, self.ROW_H[font]))
            self.text(font, text, x, y, BLACK)
        else:
            self.text(font, text, x, y)

    def ident_entry(self, buf, x: int, y: int, *, font: str = "B", on: bool = True) -> None:
        """An identifier being entered, with the cursor on one character."""
        cells = 5
        if not buf.ident():
            if on and self.blink:
                pygame.draw.rect(self.s, GREEN, (x - 1, y - 1, cells * 8 + 1, 11))
            low = y + self.ROW_H["B"] - 1
            for i in range(cells):
                pygame.draw.line(self.s, GREEN, (x + i * 8, low), (x + i * 8 + 6, low))
            return
        for i, c in enumerate("".join(buf.chars).rstrip().ljust(min(cells, buf.cursor + 1))):
            hot = on and i == buf.cursor and self.blink
            w = self.width(font, c) if c != " " else 6
            if hot:
                pygame.draw.rect(self.s, GREEN, (x - 1, y - 1, w + 2, self.ROW_H[font]))
            if c != " ":
                self.text(font, c, x, y, BLACK if hot else GREEN)
            x += w + 1

    def scrollbar(self, x: int, y0: int, y1: int, first: int, shown: int, total: int) -> None:
        if total <= shown:
            return
        pygame.draw.rect(self.s, CYAN, (x, y0, 3, y1 - y0 - 4), 1)
        span = y1 - y0 - 4
        a = y0 + span * first // total
        pygame.draw.rect(self.s, CYAN, (x, a, 3, max(4, span * shown // total)))
        if first + shown < total:
            self.s.blit(self._bitmap("###/#.#/.#.", CYAN), (x, y1 - 3))
        if first:
            self.s.blit(self._bitmap(".#./#.#/###", CYAN), (x, y0 - 4))

    # -- windows -------------------------------------------------------------
    def window(self, x0: int, y0: int, x1: int, y1: int, title: str = "", *, dim: bool = True,
               left: bool = False) -> None:
        """The raised window over a page, which is dimmed behind it."""
        s = self.s
        if dim:
            clip = s.get_clip()
            s.set_clip((self.PANE, 0, self.SIZE[0] - self.PANE, self.FOOT))
            s.blit(self._dither, (0, 0))
            s.set_clip(clip)
        pygame.draw.rect(s, BLUE, (x0, y0, x1 - x0 + 1, y1 - y0 + 1))
        for i in range(1, 5):
            for x in range(x0 + i, x1 - i + 1):
                if (x + y0 + i) % 2:
                    s.set_at((x, y0 + i), CYAN)
                if (x + y1 - i) % 2:
                    s.set_at((x, y1 - i), BLACK)
            for y in range(y0 + i, y1 - i + 1):
                if (y + x0 + i) % 2:
                    s.set_at((x0 + i, y), CYAN)
                if (y + x1 - i) % 2:
                    s.set_at((x1 - i, y), BLACK)
        pygame.draw.rect(s, WHITE, (x0, y0, x1 - x0 + 1, y1 - y0 + 1), 1)
        if title:
            self.label(title, x0 + 9 if left else (x0 + x1) // 2, y0 + self.LIST[0], CYAN, "l" if left else "c")
            self._rule(x0, x1, y0 + self.LIST[1])

    def _rule(self, x0: int, x1: int, y: int) -> None:
        """The engraved line across a window."""
        pygame.draw.line(self.s, BLACK, (x0 + 8, y), (x1 - 8, y))
        pygame.draw.line(self.s, CYAN, (x0 + 8, y + 1), (x1 - 8, y + 1))

    def menu(self, title: str, options, sel: int, *, disabled=frozenset(), x1: int | None = None, y0: int | None = None,
             rows: int = 0, tags=None) -> None:
        """A list window: a page menu in the middle, or (``x1``, ``y0`` given) a field's own list."""
        options = list(options)
        tags = tags or {}
        _, _, first, pitch, most = self.LIST
        high, mid, low = self.ROW_H["B"], self.FOOT // 2, self.FOOT - 1
        shown = min(rows or most, len(options)) or 1
        more = len(options) > shown
        w = max([self.width("B", o) + tags.get(i, 0) for i, o in enumerate(options)] + [self.width("S", title)]) + 18
        w = max(w + (8 if more else 0), 56)
        h = first + pitch * shown + 7
        x0 = max(self.PANE + 1, self.MID - w // 2) if x1 is None else max(self.PANE + 1, x1 - w)
        y0 = max(1, min(mid + 1 - h // 2, low - h)) if y0 is None else max(1, min(y0, low - h))
        self.window(x0, y0, x0 + w, y0 + h, title, dim=x1 is None, left=x1 is not None)
        top = max(0, min(sel - shown + 1 if sel >= shown else 0, len(options) - shown))
        for i in range(top, min(len(options), top + shown)):
            y = y0 + first + pitch * (i - top)
            if i == sel and i not in disabled:
                pygame.draw.rect(self.s, WHITE, (x0 + 8, y - 1, w - 16 - (6 if more else 0), high))
                self.text("B", options[i], x0 + 9, y, BLUE)
            else:
                self.text("B", options[i], x0 + 9, y, CYAN if i in disabled else WHITE, grey=i in disabled)
            if tags.get(i) == 14:
                self.label("IA", x0 + 12 + self.width("B", options[i]), y + 3, MAGENTA)
            elif tags.get(i):
                self.unit("gps", x0 + 11 + self.width("B", options[i]), y, BLUE if i == sel else WHITE)
        if more:
            self.scrollbar(x0 + w - 10, y0 + first, y0 + h - 8, top, shown, len(options))

    def question(self, title: str, lines, no: bool, *, y0: int = 26) -> None:
        first, pitch, high, mid = self.LIST[2] - 1, self.LIST[3] - 1, self.ROW_H["B"], self.MID
        w = max([self.width("B", t) for t in lines] + [self.width("S", title), 70]) + 20
        x0, y = mid - w // 2, y0 + first + 1 + pitch * len(lines)
        self.window(x0, y0, x0 + w, y + 10 + high, title)
        for i, t in enumerate(lines):
            self.text("B", t, mid, y0 + first + pitch * i, WHITE, "c")
        self._rule(x0, x0 + w, y)
        yes_w, or_w, no_w = (self.width("B", t) for t in ("Yes?", " or ", "No?"))
        x = mid - (yes_w + or_w + no_w) // 2
        for t, tw, hot in (("Yes?", yes_w, not no), (" or ", or_w, False), ("No?", no_w, no)):
            if hot:
                pygame.draw.rect(self.s, WHITE, (x - 1, y + 4, tw + 2, high))
            self.text("B", t, x, y + 5, BLUE if hot else WHITE)
            x += tw

    # -- the frame of every page ----------------------------------------------
    def _freq(self, mhz: float, digits: int, y: int, color, x: int | None = None) -> None:
        a, b = f"{mhz:.{digits}f}".split(".")
        x = x or (26 if digits == 3 else 30)
        self.text("C", a, x - 2, y, color, "r")
        pygame.draw.rect(self.s, color, (x, y + 10, 2, 2))
        self.text("B", b, x + 3, y + 2, color)

    def _radios(self, sc, second: bool) -> None:
        s, r = self.s, sc.radios
        self.box(0, 0, 54, 41, BLUE)
        pygame.draw.line(s, CYAN, (0, 38), (54, 38))
        self.box(0, 43, 54, 84, BLUE)
        self.label("COM", 3, 2)
        self.label("VLOC", 3, 45)
        if r is None:
            return
        com, nav = (r.com2, r.nav2) if second else (r.com1, r.nav1)
        vloc = getattr(sc.photo, "cv", "") == "VLOC" if sc.photo is not None else \
            sc.selector_mode == ("NAV2" if second else "NAV1")
        pygame.draw.rect(s, BLUE if vloc else CYAN, (1, 25, 53, 14))
        if vloc:
            pygame.draw.rect(s, CYAN, (1, 68, 53, 14))
        self._freq(com.active_mhz, 3, 11, WHITE)
        self._freq(com.standby_mhz, 3, 26, CYAN if vloc else BLUE)
        self._freq(nav.active_mhz, 2, 54, WHITE)
        self._freq(nav.standby_mhz, 2, 69, BLUE if vloc else CYAN)

    def _annunciators(self, sc) -> None:
        for y0, y1 in ((87, 97), (97, 109), (109, 119)):
            self.box(0, y0, 54, y1)
        if sc.gns.terrain is not None:
            text, how = sc.gns.terrain.status()
            if text:
                on = how != "caution" or self.blink
                fill = {"fail": YELLOW, "white": WHITE}.get(how, YELLOW)
                pygame.draw.rect(self.s, fill if on else BLACK, (1, 88, 53, 9))
                self.label(text, 28, 89, BLACK if on else YELLOW, "c")
        nav = sc.nav
        scale = getattr(nav, "cdi_scale_nm", None)
        mode = "" if scale is None else ("ENR" if scale > 1.0 else ("TERM" if scale > .95 else "APR"))
        if mode == "APR" and not getattr(sc.gns, "_approach_active", False):
            mode = "TERM"
        if mode == "APR":
            pygame.draw.rect(self.s, GREEN, (2, 99, 51, 9))
        self.label(mode, 28, 100, BLACK if mode == "APR" else GREEN, "c")

    def _bottom(self, sc, group: str, n: int, i: int) -> None:
        s, nav = self.s, sc.nav
        pygame.draw.rect(s, BLACK, (0, 120, W, 8))
        pygame.draw.line(s, CYAN, (0, 119), (W, 119))
        gps = getattr(nav, "cdi_source", "GPS") == "GPS"
        if gps and sc.gns.no_fix:
            pygame.draw.rect(s, YELLOW, (1, 120, 34, 8))
            self.label("INTEG", 18, 121, BLACK, "c")
        else:
            self.label("GPS" if gps else "VLOC", 9 if gps else 5, 121, GREEN if gps else WHITE)
        anns = getattr(nav, "annunciators", ()) or ()
        self.label("SUSP" if "SUSP" in anns else ("OBS" if "OBS" in anns else "INTEG" if sc.gns.no_fix and not gps else ""), 55, 121, GREEN)
        if sc.messages and (sc.show_messages or self.blink):
            self.label("MSG", 110, 121, YELLOW)
        pygame.draw.line(s, CYAN, (142, 119), (142, 127))
        alert = self._alert(sc)
        if alert:
            pygame.draw.rect(s, WHITE, (143, 120, 97, 8))
            self.label(alert, 191, 121, BLACK, "c")
            return
        pygame.draw.rect(s, BLUE, (143, 120, 97, 8))
        self.label(group, 146, 121, WHITE)
        for k in range(n):
            x = 176 + 6 * k
            pygame.draw.rect(s, WHITE if k == i else CYAN, (x, 121, 4, 7), 0 if k == i else 1)

    def _alert(self, sc) -> str:
        """The waypoint alerts at the lower right (Figure 6-15)."""
        nav, hold = sc.nav, getattr(sc.gns, "_hold_state", None)
        if sc.gns.variant.waas:
            return self._alert_500w(sc, nav, hold)
        if hold and hold["lap"] == 1 and hold["phase"] == "OUTBOUND":
            return f"HOLD {hold['entry'].upper()}"
        nxt = getattr(nav, "next_dtk", None)
        if nxt is not None and (nav.wpt_alert or nav.turn_now):
            return f"{'TURN TO' if nav.turn_now else 'NEXT DTK'} {self.mag(sc, nxt)}°"
        return ""

    def _alert_500w(self, sc, nav, hold) -> str:
        """The 530W's words, with a count of the seconds (500W guide sec. 5 and appendix C): "Left to 209° in 9 sec",
        "Left to 209° now", "Next DTK 313° in 9 sec" with next to no turn, "Arriving at waypoint"."""
        if hold and hold["lap"] == 1 and hold["phase"] == "OUTBOUND":
            return f"Hold {hold['entry'].lower()}"
        s = nav.turn_in_s
        if s is None or s > TURN_ALERT_S:
            return ""
        if nav.turn_deg is None or nav.next_dtk is None:
            return "Arriving at waypoint"
        way = "Next DTK" if abs(nav.turn_deg) <= 5.0 else ("Right to" if nav.turn_deg > 0 else "Left to")
        when = "now" if s < 1.0 and way != "Next DTK" else f"in {max(1, round(s))} sec"
        return f"{way} {self.mag(sc, nav.next_dtk)}° {when}"

    @staticmethod
    def mag(sc, true: float | None) -> str:
        return "___" if true is None else f"{round(norm360(true - sc.magvar)) % 360 or 360:03d}"

    # -- the whole screen ------------------------------------------------------
    def draw(self, sc) -> pygame.Surface:
        g, s = sc.gns, self.s
        self.blink = (getattr(sc, "ident_t", 0.0) or 0.0) % 1.0 < 0.72
        s.set_clip(None)
        s.fill(BLUE)
        if not g.awake:
            self._startup(sc)
            return s
        self._radios(sc, sc.second_unit)
        self._annunciators(sc)
        cur = g.cursor
        group, page = cur.group_name, cur.page_name
        dlg, dto = g._proc_dialog, g._dto_dialog
        if dlg is not None and dlg.step == "MENU":
            self._bottom(sc, "PROC", 1, 0)
            self._procedures(sc, dlg)
        elif dlg is not None:
            names = cur.pages["WPT"]
            self._bottom(sc, "WPT", len(names), next(
                i for i, p in enumerate(names) if WPT_PROC_KIND.get(p) == dlg.kind))
            self._proc_page(sc, dlg.airport, dlg.kind, dlg)
        elif dto is not None:
            self._bottom(sc, *((group, len(cur.pages[group]), cur.page) if self.KEEPS_GROUP else ("DRCT", 1, 0)))
            self._direct_to(sc, dto)
        elif sc.show_messages:
            self._bottom(sc, *((group, len(cur.pages[group]), cur.page) if self.KEEPS_GROUP else ("MSG", 1, 0)))
            self._messages(sc)
        elif g._airspace_info is not None:
            self._bottom(sc, group, len(cur.pages[group]), cur.page)
            self._airspace(sc, g._airspace_info)
        else:
            self._bottom(sc, group, len(cur.pages[group]), cur.page)
            self._page(sc, page)
        self._windows(sc)
        return s

    def _page(self, sc, page: str) -> None:
        if page in WPT_PROC_KIND:
            self._proc_page(sc, sc.gns.wpt_entry.ident(), WPT_PROC_KIND[page], None)
        elif page in sc.gns.variant.aux_items:
            self._aux(sc, page)
        elif page.startswith("Nearest"):
            self._nearest(sc, page)
        else:
            {"Default NAV": self._default_nav, "Map": self._map_page, "NAV/COM": self._navcom,
             "TERRAIN": self._terrain_page, "Position": self._position, "Satellite Status": self._satellites, "VNAV": self._vnav,
             "Flight Plan": self._flight_plan, "Flight Plan Catalog": self._flight_plan if sc.gns.stored is not None else self._catalog,
             "Airport": self._airport, "Airport Runway": self._runway, "Airport Freq": self._airport_freq,
             }.get(page, self._waypoint)(sc)

    def _windows(self, sc) -> None:
        g = sc.gns
        if g.terrain is not None and g.terrain.popup and g.terrain.alert is not None:
            self._terrain_popup(g.terrain.alert)
            return
        if g._leg_confirm is not None:
            wps, row = g.fpl.waypoints, g._leg_confirm["row"]
            self.window(62, 17, 232, 101)
            self.label("ACTIVATE LEG", 147, 24, CYAN, "c")
            self.box(70, 34, 223, 78)
            self.text("B", "Fly Leg", 147, 38, GREEN, "c")
            if row and 1 <= row < len(wps):
                self.text("C", wps[row - 1].ident, 73, 57)
                self._leg_symbol(g, wps[row], 137, 57)
                self.text("C", wps[row].ident, 160, 57)
            pygame.draw.rect(self.s, WHITE, (151, 82, 72, 12))
            self.text("B", "ACTIVATE?", 187, 83, BLUE, "c")
        elif g._remove_confirm is not None:
            self._remove_window(g, g._remove_confirm)
        elif g._restart_confirm is not None:
            name = next((w.proc_ident for w in g.fpl.waypoints if w.proc_kind == "approach"), "")
            self.question("RESTART APPROACH", ["Restart", approach_name(name)[0] + "."],
                          bool(g._restart_confirm.get("no")))
        elif g._fpl_menu is not None:
            m = g._fpl_menu
            self.menu(m.title, m.options, m.sel, disabled=m.disabled)
        elif g.closest_point is not None:
            c = g.closest_point
            self.window(80, 10, 214, 107)
            self.label("CLOSEST POINT OF", 147, 20, CYAN, "c")
            self.label("FLIGHT PLAN", 147, 30, CYAN, "c")
            self.label("FROM", 91, 42)
            self.box(88, 51, 142, 67)
            self.text("B", c["ident"], 115, 53, GREEN, "c")
            self.label("BRG", 91, 72)
            self.box(88, 81, 142, 97)
            self.value(self.mag(sc, c["brg"]), "d", 115, 83, align="c", font="B")
            self.label("DIST", 154, 72)
            self.box(151, 81, 205, 97)
            self.value(f"{c['dis']:.2f}", "nm", 178, 83, align="c", font="B")
        elif g.field_edit is not None and g.field_edit["type"] is not None:
            self.menu("SELECT FIELD TYPE", [f"{a}{self.TAB}- {b}" for a, b in FIELD_TYPES], g.field_edit["type"])

    def _remove_window(self, g, rc: dict) -> None:
        if self._user_window(g, rc):
            return
        kind, wps, no = rc["kind"], g.fpl.waypoints, bool(rc.get("no"))
        if kind == "waypoint":
            wp = wps[rc["row"]] if 0 <= rc["row"] < len(wps) else None
            if wp is None or not wp.proc_kind:
                self.question("REMOVE WAYPOINT", [f"Remove {wp.ident if wp else ''}", "from flight plan."], no)
                return
            kind = wp.proc_kind
        if kind in ("plan", "stored"):
            self.question("DELETE FLIGHT PLAN", ["Delete the active" if kind == "plan" else "Delete this stored",
                                                 "flight plan."], no)
        elif kind == "catalog":
            self.question("DELETE FLIGHT PLANS", ["Delete all stored", "flight plans."], no)
        else:
            ident = next((w.proc_ident for w in wps if w.proc_kind == kind), "")
            word = {"approach": "APPROACH", "star": "ARRIVAL", "sid": "DEPARTURE"}[kind]
            name = approach_name(ident)[0] if kind == "approach" else ident
            self.question(f"REMOVE {word}", [f"Remove {name}", "from flight plan."], no)

    # -- NAV group ---------------------------------------------------------------
    def data(self, sc, name: str) -> tuple[str, str]:
        """One data field: its text and unit."""
        nav, own, g = sc.nav, sc.own, sc.gns
        ok = getattr(nav, "valid", False)
        gs = getattr(own, "gs_kt", 0.0) or 0.0
        ete = nav.dist_nm / gs * 60.0 if ok and nav.dist_nm is not None and gs > 5 else None
        if name == "WPT":
            return (nav.to_ident if ok else "_____"), ""
        if name in ("BRG", "DTK"):
            return self.mag(sc, (nav.brg if name == "BRG" else nav.dtk) if ok else None), "dm"
        if name == "TRK":
            return self.mag(sc, own.track_deg) if gs > 2 else "___", "dm"
        if name == "CTS":
            cts = norm360(nav.dtk - max(-45.0, min(45.0, (nav.xtk_nm or 0.0) * 30.0))) if ok and nav.dtk is not None \
                else None
            return self.mag(sc, cts), "dm"
        if name == "TKE":
            return (f"{abs(nav.tke):03.0f}" if ok and nav.tke is not None else "___"), "dm"
        if name == "DIS":
            return dis(nav.dist_nm if ok else None), "nm"
        if name == "XTK":
            return dis(abs(nav.xtk_nm) if ok and nav.xtk_nm is not None else None), "nm"
        if name == "GS":
            return (f"{gs:.0f}" if gs >= 10 else f"{gs:.1f}"), "kt"
        if name == "ETE":
            return hms(ete), ""
        if name == "ETA":
            return (time.strftime("%H:%M", time.gmtime(time.time() + ete * 60)) if ete is not None else "__:__"), "utc"
        if name == "VSR":
            st = g.vnav_status(getattr(own, "altitude_ft", None), gs)
            return (f"{st.required_vs_fpm:.0f}" if st.valid and st.required_vs_fpm is not None else "____"), "fm"
        return "_____", "ft"                       # ESA, MSA: not worked out by the trainer

    def _tag(self, wp) -> str:
        """The small letters after an approach waypoint."""
        if wp is None or getattr(wp, "proc_kind", "") != "approach":
            return ""
        return "IA" if wp.is_iaf else ("FA" if wp.is_faf else ("MA" if wp.is_map else (
            "MH" if wp.hold and not wp.hold_single_circuit else "")))

    def _leg_symbol(self, g, to, x: int, y: int) -> None:
        """What the active leg is: direct-to, hold, arc, or course to a waypoint."""
        if g._hold_state is not None:
            self.icon("hold", x - 5, y, MAGENTA)
        elif g.dto is not None and g.dto.vtf:              # "a reminder that the approach was activated with vectors-to-final"
            self.text("A", "VTF", x - 5, y + 1, MAGENTA)
        elif g.dto is not None:
            self.icon("dto", x, y + 1, MAGENTA)
        elif to is not None and getattr(to, "arc_centre", None) is not None:
            self.icon("arc", x, y + 2, MAGENTA)
        else:
            self.icon("arrow", x, y + 3, MAGENTA)

    def _cdi(self, sc) -> None:
        s = self.s
        self.box(58, 3, 237, 29)
        for k in range(-5, 6):
            if k:
                pygame.draw.rect(s, CYAN, (146 + 16 * k, 14, 4, 4))
        nav = sc.nav
        scale = nav.cdi_scale_nm
        if scale is not None:
            t = f"{scale:.1f}" if scale < 9.95 else f"{scale:.0f}"
            for x in (63, 216):                         # the figures stand apart, as on the unit
                self.label(t[0], x, 20)
                self.label(t[1], x + 7, 20)
                self.label(t[2:], x + 13, 20)
        if not nav.valid or nav.xtk_nm is None or not scale:
            return
        d = -nav.xtk_nm / scale
        if abs(d) <= 1.0:
            x = round(147.5 + 80 * d - 1.5)
            pygame.draw.rect(s, GREEN, (x, 4, 4, 25), 1)
        else:                                            # off scale: an arrow toward the course, and how far it is
            right = d > 0
            tip = 232 if right else 63
            for i in range(6):
                xx = tip - i if right else tip + i
                pygame.draw.line(s, GREEN, (xx, 11 - i), (xx, 11 + i))
            self.text("S", dis(abs(nav.xtk_nm)), 222 if right else 73, 7, GREEN, "r" if right else "l")
        frm = nav.to_from == "FROM"
        for i in range(8):
            y = (25 - i) if frm else 7 + i
            pygame.draw.line(s, GREEN, (146 - i, y), (149 + i, y))

    def _default_nav(self, sc) -> None:
        g, nav = sc.gns, sc.nav
        self._cdi(sc)
        self.box(58, 34, 237, 51)
        if nav.valid:
            to = g.dto.target if g.dto is not None else g.fpl.to_wp
            frm = g.fpl.from_wp if g.dto is None else None
            hold = g._hold_state is not None
            if frm is not None and not hold:
                self.text("C", nav.from_ident, 98, 37, GREEN, "c")
                self.label(self._tag(frm), 122, 42, MAGENTA)
            self._leg_symbol(g, to, 139, 37)
            self.text("C", nav.to_ident, 190, 37, GREEN, "c")
            self.label(self._tag(to), 214, 42, MAGENTA)
        self.box(58, 65, 237, 105)
        fe = g.field_edit
        for i, name in enumerate(g.nav_fields):
            cx, row = (87, 148, 209)[i % 3], i // 3
            self._field_label(name, cx, 108 if row else 56, fe is not None and fe["page"] != "Map" and fe["sel"] == i, "c")
            self.value(*self.data(sc, name), cx, 90 if row else 69, align="c")

    def _field_label(self, name: str, x: int, y: int, on: bool, align: str) -> None:
        if on and self.blink:
            w = self.width("S", name)
            pygame.draw.rect(self.s, WHITE, (x - (w // 2 if align == "c" else 0) - 1, y - 1, w + 2, 9))
        self.text("S", name, x, y, BLUE if on and self.blink else CYAN, align)

    def _navcom(self, sc) -> None:
        g = sc.gns
        apt = g.navcom_airport()
        self.label(g.navcom_role().upper(), 57, 5, WHITE)
        self.box(120, 0, 231, 14)
        on = g.cursor.cursor_on
        if apt is not None:
            self.field("B", apt.ident, 124, 2, on=on and g.navcom_sel < 0)
            self._airport_icon(apt, 174, 7)
            self.text("B", getattr(apt, "use", "") or "Public", 183, 2)
        self._freq_list(g.navcom_frequencies(), g.navcom_sel if on else -1)

    def _freq_list(self, rows, sel: int, note: str = "") -> None:
        self.box(58, 20, 232, 113)
        top = max(0, min(sel - 4, len(rows) - 5)) if sel >= 0 else 0
        for i, fr in enumerate(rows[top:top + 5]):
            y = 24 + 18 * i
            self.text("B", _CALL.get(fr.label, fr.label), 61, y)
            if fr.note:
                self.label(fr.note.lower(), 150, y + 3, GREEN)
            hot = top + i == sel and self.blink
            if hot:
                pygame.draw.rect(self.s, GREEN, (176, y - 1, 55, 14))
            self._freq(fr.mhz, 3 if fr.radio == "COM" else 2, y, BLACK if hot else GREEN, 201)
        self.scrollbar(235, 24, 113, top, 5, len(rows))

    def _position(self, sc) -> None:
        s, own = self.s, sc.own
        self.box(56, 0, 239, 28)
        trk = norm360(own.track_deg - sc.magvar)
        s.set_clip((57, 1, 182, 27))
        for d in range(-95, 100):
            v = round(trk) + d
            x = 148 + d - round((trk - round(trk)))
            if v % 5 == 0:
                pygame.draw.line(s, CYAN, (x, 21 if v % 10 == 0 else 23, ), (x, 26))
            if v % 90 == 0:
                img = pygame.transform.scale(self._bitmap(self.fonts["C"][2]["NESW"[v // 90 % 4]][2], GREEN), (12, 18))
                s.blit(img, (x - 6, 4))
            elif v % 30 == 0:
                self.text("S", f"{v % 360:03d}", x + 1, 8, GREEN, "c")
        s.set_clip(None)
        for i in range(6):
            pygame.draw.line(s, WHITE, (148 - i, 21 + i), (148 + i, 21 + i))
        for t, x in (("TRK", 91), ("GS", 146), ("ALT", 203)):
            self.label(t, x, 32, CYAN, "c")
        self.box(63, 40, 228, 57)
        for x in (118, 173):
            pygame.draw.line(s, CYAN, (x, 40), (x, 57))
        self.value(*self.data(sc, "TRK"), 91, 43, align="c", font="B")
        self.value(*self.data(sc, "GS"), 146, 43, align="c", font="B")
        self.value(f"{own.altitude_ft:.0f}", "ft", 201, 43, align="c", font="B")
        self.label("POSITION", 84, 61)
        self.label("TIME", 184, 61)
        self.box(63, 70, 231, 96)
        pygame.draw.line(s, CYAN, (162, 70), (162, 96))
        self._lat_lon(own.pos, 76, 73)
        self.value(time.strftime("%H:%M:%S", time.gmtime()), "utc", 226, 77, font="B")
        near = sc.gns.nearest_for_page("Nearest APT")[:1]
        self.label("APT", 58, 107)
        self.box(80, 101, 126, 117)
        self.label("FROM", 130, 107)
        self.box(159, 101, 237, 117)
        pygame.draw.line(s, CYAN, (197, 101), (197, 117))
        if near:
            self.text("B", near[0].ident, 84, 103)
            self.value(self.mag(sc, initial_bearing(near[0].pos, own.pos)), "dm", 189, 103, font="B")
            self.value(f"{great_circle_nm(near[0].pos, own.pos):.1f}", "nm", 231, 103, font="B")

    def _lat_lon(self, p, x: int, y: int, step: int = 12) -> None:
        """Latitude over longitude, figures lined up as on the unit."""
        for i, t in enumerate(lat_lon(p)):
            self.text("B", t[0], x, y + step * i)
            self.text("B", t[1:].strip(), x + (71 if step == 12 else 80), y + step * i, GREEN, "r")

    def _satellites(self, sc) -> None:
        """The trainer has no GPS receiver: a slowly turning made-up constellation, with a good fix unless the signals are lost."""
        s = self.s
        self.box(58, 0, 146, 74)
        pygame.draw.circle(s, GREEN, (102, 37), 34, 1)
        pygame.draw.circle(s, GREEN, (102, 37), 17, 1)
        self.label("N", 61, 12)
        s.blit(self._bitmap("..#../.###./#####/..#../..#..", CYAN), (61, 4))
        self.box(58, 77, 239, 117)
        t = sc.t / 240.0
        for i, prn in enumerate((3, 6, 9, 10, 15, 18, 21, 25, 26, 30)):
            a, r = math.radians(i * 137.5 + t * (1 if prn % 2 else -1) * 5), 4 + (i * 17) % 30
            x, y = round(102 + r * math.sin(a)), round(37 - r * math.cos(a))
            pygame.draw.rect(s, CYAN, (x - 7, y - 4, 14, 9))
            self.label(f"{prn:02d}", x, y - 3, BLACK, "c")
            h = 0 if sc.gns.no_fix else 26 - r // 3 + prn % 4
            bx = 62 + 18 * i
            pygame.draw.rect(s, CYAN, (bx, 107 - h, 12, h))
            self.label(f"{prn:02d}", bx + 7, 109, GREEN, "c")
        self.label("STATUS", 151, 2)
        self.box(149, 11, 239, 26)
        self.text("B", ("Acquiring Sat" if sc.gns.acquiring else "Searching Sky") if sc.gns.no_fix else "3D Navigation", 152, 14)
        for i, (n, v, u) in enumerate((("EPE", "0.02", "nm"), ("DOP", "1.1", ""), ("HUL", "0.07", "nm"))):
            v = "__._" if sc.gns.no_fix else v
            y = 30 + 15 * i
            self.label(n, 151, y + 4)
            self.box(180, y, 224, y + 15)
            self.value(v, u, 217, y + 2, font="B")

    def _vnav(self, sc) -> None:
        g, p = sc.gns, sc.gns.vnav
        on, f = g.cursor.cursor_on, g.vnav_field
        st = g.vnav_status(getattr(sc.own, "altitude_ft", None), getattr(sc.own, "gs_kt", None))
        self.title("VERTICAL NAVIGATION")
        self.label("TARGET ALTITUDE", 67, 16)
        self.box(64, 25, 227, 40)
        self._cursor_value(f"{p.target_alt_ft:.0f}", "ft", 99, 27, on and f == 1)
        self.text("B", "MSL", 180, 28)
        self.label("TARGET POSITION", 67, 50)
        self.box(64, 59, 227, 74)
        self.value("0.0", "nm", 95, 61, font="B")
        self.text("B", "Before", 118, 62)
        self.field("B", p.target_ident or "_____", 166, 62, on=on and f == 0)
        self.label("VS PROFILE", 61, 83)
        self.box(64, 92, 123, 107)
        self._cursor_value(f"{p.vs_fpm:.0f}", "fm", 104, 94, on and f == 2)
        self.label("VSR", 157, 83)
        self.box(155, 92, 214, 107)
        self.value(f"{st.required_vs_fpm:.0f}" if st.valid and st.required_vs_fpm is not None else "____", "fm", 195, 94, font="B")
        if p.armed:
            text = "Begin Descent" if p.vs_fpm < 0 else "Begin Climb"
            d = st.distance_to_tod_nm
            if st.valid and d is not None:
                self.text("B", f"{text} in {hms(st.time_to_tod_min)}" if d > 0 else "At VNAV profile", 64, 108, WHITE)

    def _cursor_value(self, text: str, unit: str, x: int, y: int, on: bool, font: str = "B") -> None:
        w = self.width(font, text)
        if on and self.blink:
            pygame.draw.rect(self.s, GREEN, (x - 3 - w, y - 1, w + 9, max(14, self.ROW_H[font])))
        self.value(text, unit, x, y, BLACK if on and self.blink else GREEN, font=font)

    # -- map ------------------------------------------------------------------------
    def _map_page(self, sc) -> None:
        g, s = sc.gns, self.s
        full, setup = not g.map_data_on, g.map_setup
        rect = pygame.Rect(55, 0, 82 if setup is not None else 185 if full else 129, 119)
        pan = g.map_pan
        rng = sc.map_range_nm
        centre, up = (pan["centre"], pan["up"]) if pan else (sc.own.pos, g.map_up_deg())
        centre, up = self._hold("Map", getattr(sc, "ident_t", 0.0) or 0.0, centre, up, rng, pan is not None)
        proj = self.chart(sc, rect, centre, up, rng, level=g.map_declutter, own=True)
        if g.map_orientation != "North up":
            self._north_arrow(rect.x + 13, 33 if pan else 14, up)
        if g.map_values["wind"] and g.wind is not None:
            self._wind_arrow(rect.right - 14, 33 if pan else 14, up, *g.wind)
        if pan:
            self._pointer(sc, g, pan, proj, rect)
        self._range(rng, 68, 104, f"-{g.map_declutter}" if g.map_declutter else "", land=g.map_values["land"])
        if setup is not None:
            self._map_setup(sc)
            return
        if full:
            return
        pygame.draw.rect(s, BLUE, (185, 0, 55, 119))
        pygame.draw.line(s, CYAN, (184, 0), (184, 118))
        fe = g.field_edit
        for i, name in enumerate(g.map_fields):
            y = 29 * i
            self._field_label(name, 189, y + 4, fe is not None and fe["page"] == "Map" and fe["sel"] == i, "l")
            self.box(186, y + 13, 239, y + 28)
            if name == "WPT" and sc.nav.valid:
                self.label(self._tag(g.dto.target if g.dto is not None else g.fpl.to_wp), 217, y + 4, MAGENTA)
            self.value(*self.data(sc, name), 213, y + 15, align="c")

    def _range(self, rng: float, x: int, y: int, suffix: str = "", *, land: bool = True) -> None:
        if land and self.land and rng < self.OVERZOOM * 0.999:
            self.text("E", "overzoom" if rng >= NO_LAND_NM * 0.999 else "no map", x - (18 if self.RANGE_CENTRED else 12), y + 8, WHITE)
        if rng < 0.4:
            text, unit = f"{rng * 6076.115:.0f}", "FT"
        else:
            text, unit = (f"{rng:.1f}" if rng < 9.9 else f"{rng:.0f}"), "NM"
        if self.RANGE_CENTRED:
            x -= self.width("S", text) // 2
        x = self.text("S", text, x, y, WHITE)
        self.unit(unit, x, y, WHITE)
        self.label(suffix, x + 8, y, WHITE)

    def _pointer(self, sc, g, pan: dict, proj, rect) -> None:
        s = self.s
        x, y = proj(pan["at"])
        ent = g.map_pointer_entry()
        aw = g.map_pointer_airspace() if ent is None and not g.map_measure else None
        s.set_clip(rect)
        for ring in aw.rings if aw is not None else ():  # the airspace that ENT would show, in a heavy line
            pygame.draw.lines(s, GREEN, True, [proj(p) for p in ring], 2)
        s.set_clip(None)
        name = ent.ident if ent is not None else self._land_under((x, y), rect) or "MAP CURSOR"
        if g.map_measure:                                # a dotted line from the first point (Figure 3-21)
            self._dashes(s, [proj(pan["from"]), (x, y)], YELLOW, 1, 2)
        self.icon("pointer", x, y, WHITE)                # the panning arrow, tip at the point
        if g.map_measure and pan["from"] == sc.own.pos:
            pygame.draw.rect(s, BLACK, (x, y + 11, 13, 14))
            self.text("E", "ENT", x, y + 11, WHITE)
            self.text("E", "REF", x, y + 18, WHITE)
        elif name != "MAP CURSOR":
            w = self.width("E", name)
            pygame.draw.rect(s, BLACK, (x - w - 5, y - 11, w + 5, 11))
            pygame.draw.rect(s, WHITE, (x - w - 5, y - 11, w + 5, 11), 1)
            self.text("E", name, x - w - 2, y - 9, WHITE)
        pygame.draw.rect(s, BLACK, (rect.x, 0, rect.w, 19))
        pygame.draw.line(s, CYAN, (rect.x, 19), (rect.right - 1, 19))
        ref = pan["from"] if g.map_measure else sc.own.pos
        lat, lon = lat_lon(pan["at"])
        self.text("E", name, rect.x + self.INSET, 1, GREEN)
        x = self.text("E", f"{self.mag(sc, initial_bearing(ref, pan['at']))}°  {dis(great_circle_nm(ref, pan['at']))}", rect.x + self.INSET, 10)
        self.unit("NM", x + 1, 10, GREEN)
        self.text("E", lat, rect.right - 3, 1, GREEN, "r")
        self.text("E", lon, rect.right - 3, 10, GREEN, "r")

    def _nearby(self, sc, centre, rng: float, *, fields: bool = True) -> list:
        """Airports and navaids around ``centre``; looked up again only once the map has moved on. ``fields`` False =
        without the small airports, for the TERRAIN page."""
        g, db = sc.gns, sc.db
        key = (db, rng, fields, g.user_rev, tuple(g.map_values.values()))
        if self._near is not None:
            k, c, found = self._near
            if k[0] is db and k[1:] == key[1:] and great_circle_nm(c, centre) < rng * 0.1:
                return found
        found: list = []
        if db is not None and rng <= 200 and g.map_values["aviation"]:
            reach = rng * 0.95
            for a in db.nearest_airports(centre, 60, max_nm=reach):
                if public_use(a) and g.map_shows(a.size_class, rng) and (fields or a.size_class != "Small"):
                    found.append((a, a.size_class))
            found = found[:18]
            ndb = g.map_shows("ndb", rng)
            if ndb or g.map_shows("vor", rng):
                navs = db.nearest_navaids(centre, 12, max_nm=reach, ndb=ndb)
                found += [(n, "ndb" if hasattr(n, "freq_khz") else "vor") for n in navs]
            if g.map_shows("int", rng) and rng <= 35:
                found += [(w, "int") for w in db.nearest_waypoints(centre, 15, max_nm=reach)]
            if g.map_shows("user", rng):
                found += [(w, "user") for w in g.nearest_user(centre, 30, reach)]
        self._near = (key, centre, found)
        return found

    def chart(self, sc, rect, centre, up: float, rng: float, *, level: int = 0, own: bool = False, legs=None,
              nearby: bool = True, setting: float = 0.0, plain: bool = False, taken=((66, 103, 40, 9),)):
        """The map in ``rect``: ``rng`` nm from top to bottom around ``centre``, true direction ``up`` at the top.
        ``legs`` (a list of plan waypoints) draws that procedure instead of the flight plan.
        ``setting``: the range setting that decides what is shown, when that is not ``rng``; ``plain``: without roads and towns. ``taken``: places that must
        stay free of names on the airplane's own map."""
        scale, rng = rng, setting or rng
        s, g = self.s, sc.gns
        rect = pygame.Rect(rect)
        s.set_clip(rect)
        self._land_layer(g, rect, centre, up, rng, level, scale, plain)
        k = rect.h / max(scale, 1e-6)
        cx, cy = rect.center

        def proj(p):
            d = min(great_circle_nm(centre, p) * k, 5000.0)
            a = math.radians(initial_bearing(centre, p) - up) if d else 0.0
            return round(cx + d * math.sin(a)), round(cy - d * math.cos(a))

        db = sc.db
        if nearby and db is not None and rng <= 200 and g.map_values["aviation"]:
            for aw in db.airspaces:
                if aw.rings and g.map_shows(aw.alarm, rng, level) and aw.near(centre, rng):
                    for ring in aw.rings:
                        self._outline([proj(p) for p in ring], aw.alarm in ("class_d", "moa", "other"))
        active = g.fpl.active if g.dto is None and legs is None else -1
        wps = g.fpl.waypoints if legs is None else legs
        for i in range(1, len(wps) if legs is not None or g.map_shows("fpl_line", rng) else 0):
            hot = i == active and getattr(sc.nav, "valid", False)
            a, b = wps[i - 1], wps[i]
            pts = [proj(p) for p in (arc_points(b.arc_centre, a.pos, b.pos, b.arc_turn) if b.arc_centre else (a.pos, b.pos))]
            if len(pts) > 1:
                pygame.draw.lines(s, MAGENTA if hot else WHITE, False, pts, 2)
        if g.dto is not None and legs is None:
            pygame.draw.line(s, MAGENTA, proj(g.dto.origin), proj(g.dto.target.pos), 2)
        taken: list = [pygame.Rect(t) for t in taken] if own else []
        to = (sc.nav.to_ident if getattr(sc.nav, "valid", False) else "") if legs is None else ""
        marks = [*wps] + ([g.dto.target] if g.dto is not None and legs is None else [])
        names = set()
        runways = rng <= _RUNWAY_NM * 1.001
        for w in marks if legs is not None or g.map_shows("fpl_wpt", rng) else ():
            x, y = proj(w.pos)
            if not rect.collidepoint(x, y) or w.ident in names:
                continue
            names.add(w.ident)
            ent = db.airport(w.ident) if db is not None else None
            if ent is not None:
                if runways:
                    self._runways(ent, proj, taken)
                self._airport_icon(ent, x, y, up)
            elif w.kind == "user":
                self.icon("wpt", x - 2, y - 2, CYAN)
            elif w.kind == "vor":
                self.icon("vortac", x - 4, y - 3, CYAN)
            else:
                self.icon("int", x - 4, y - 3, CYAN)
            size = "Med" if ent is not None and ent.size_class == "Large" else g.map_text["fpl_wpt"]
            self._name(w.ident, x, y, MAGENTA if w.ident == to else WHITE, taken, rect, force=True, size=size)
        for ent, kind in reversed(self._nearby(sc, centre, rng) if nearby else []):
            x, y = proj(ent.pos)
            if not g.map_shows(kind, rng, level) or ent.ident in names or not rect.collidepoint(x, y):
                continue
            if kind == "ndb":
                self.icon("ndb", x - 4, y - 4, MAGENTA)
            elif kind == "vor":
                self.icon(self._vor_icon(ent), x - 4, y - 3, CYAN)
            elif kind == "user":
                self.icon("wpt", x - 2, y - 2, CYAN)
            elif kind == "int":
                self.icon("int", x - 4, y - 3, CYAN)
            else:
                if runways:
                    self._runways(ent, proj, taken)
                self._airport_icon(ent, x, y, up)
            self._name(ent.ident, x, y, WHITE, taken, rect, size=g.map_text[kind])
        if nearby:
            self._land_names(g, rect, taken)
        if own and not g.no_fix:                   # "the present position symbol does not appear" (430 guide sec. 3.3)
            x, y = proj(sc.own.pos)
            a = math.radians(getattr(sc.own, "track_deg", 0.0) - up)
            turn = lambda p: (round(x + p[0] * math.cos(a) - p[1] * math.sin(a)),       # noqa: E731
                              round(y + p[0] * math.sin(a) + p[1] * math.cos(a)))
            for part in _PLANE:
                pygame.draw.line(s, WHITE, turn(part[0]), turn(part[1]), 3 if part is not _PLANE[2] else 2)
        s.set_clip(None)
        return proj

    def _outline(self, pts, dashed: bool) -> None:
        if len(pts) < 2:
            return
        if not dashed:
            pygame.draw.lines(self.s, GREEN, True, pts, 1)
            return
        run = 0.0
        for a, b in zip(pts, pts[1:] + pts[:1]):         # dashes run on over the corners of a finely cut circle
            seg = math.dist(a, b)
            if (run // 6) % 2 == 0 and seg:
                n = min(1.0, 6 / seg) if seg > 6 else 1.0
                pygame.draw.line(self.s, GREEN, a, (a[0] + (b[0] - a[0]) * n, a[1] + (b[1] - a[1]) * n))
            run += seg

    def _name(self, ident: str, x: int, y: int, color, taken: list, rect, *, force: bool = False, size: str = "Small",
              font: str = "", over: bool = False, backed: bool = False) -> bool:
        """An identifier or name beside its symbol, where there is room; ``over`` = on the spot itself. False = left out."""
        if size == "None":
            return False
        font = font or {"Small": "E", "Med": "S"}[size]
        w = self.width(font, ident)
        spots = [pygame.Rect(x - w // 2, y - 13, w, 8), pygame.Rect(x + 6, y - 3, w, 8),
                 pygame.Rect(x - w // 2, y + 6, w, 8), pygame.Rect(x - w - 6, y - 3, w, 8)]
        for r in [pygame.Rect(x - w // 2, y - 4, w, 8), *spots] if over else spots:
            if r.collidelist(taken) < 0 and rect.contains(r):
                break
        else:
            if not force:
                return False
            r = spots[0]
        taken.append(r)
        if backed:
            pygame.draw.rect(self.s, BLACK, r.inflate(2, 2))
        self.text(font, ident, r.x, r.y, color)
        return True

    def _runways(self, apt, proj, taken: list) -> None:
        """An airport close in: its runways, with their numbers in white boxes off the ends."""
        s = self.s
        pairs = self._runway_pairs(apt.runways.values())
        for a, b in pairs:
            if b is not None:
                pygame.draw.line(s, WHITE, proj(a.threshold), proj(b.threshold), 3)
        for a, b in pairs:
            for r, far in ((a, b), (b, a)):
                if r is None or far is None:
                    continue
                (x, y), (fx, fy) = proj(r.threshold), proj(far.threshold)
                n = math.hypot(x - fx, y - fy) or 1.0
                w = self.width("E", r.number)
                box = pygame.Rect(round(x + 10 * (x - fx) / n) - w // 2 - 1, round(y + 9 * (y - fy) / n) - 4, w + 3, 9)
                if n > 12 and box.collidelist(taken) < 0:
                    taken.append(box)
                    pygame.draw.rect(s, WHITE, box)
                    self.text("E", r.number, box.x + 2, box.y + 1, BLACK)

    @staticmethod
    def _vor_icon(n) -> str:
        cls = getattr(n, "nav_class", "") or ""
        return "vortac" if cls[1:2] in ("T", "M") else ("vordme" if getattr(n, "has_dme", False) else "vor")

    def _airport_icon(self, apt, x: int, y: int, up: float = 0.0) -> None:
        """A magenta disc with the longest runway across it; a ring when no hard runway is known."""
        s = self.s
        rwy = max(apt.runways.values(), key=lambda r: r.length_ft or 0, default=None)
        hard = not rwy or not apt.rwy_info or any(i[0] == "Hard" for i in apt.rwy_info.values())
        if not hard:
            self.icon("ring", x - 4, y - 4, MAGENTA)
            return
        self.icon("disc", x - 4, y - 4, MAGENTA)
        if rwy is not None:
            a = math.radians(rwy.bearing_deg + apt.magvar_deg - up)
            dx, dy = round(3 * math.sin(a)), round(3 * math.cos(a))
            pygame.draw.line(s, WHITE, (x - dx, y + dy), (x + dx, y - dy))

    # -- FPL group --------------------------------------------------------------------
    @staticmethod
    def plan_rows(wps) -> list[tuple[str, int]]:
        """The list on the Flight Plan page: ("wp", index), with a ("hdr", index) line before each procedure."""
        out, last = [], ""
        for i, w in enumerate(wps):
            if w.proc_kind and w.proc_kind != last:
                out.append(("hdr", i))
            last = w.proc_kind
            out.append(("wp", i))
        return out

    def _flight_plan(self, sc) -> None:
        g, s = sc.gns, self.s
        wps, ed, active = self._plan_head(g, (59, 10, 81, 25), (85, 10, 235, 25), 63, 88, 13)
        self.label("WAYPOINT", 62, 29)
        self.label("DTK", 150, 29)
        self.label("DIS", 202, 29)
        self.box(59, 38, 235, 113)
        rows = self.plan_rows(wps)
        cur = None
        if ed is not None and g.cursor.cursor_on:
            rows, cur = rows + [("wp", len(wps))], ed["row"]
        else:
            rows = rows if len(rows) >= 4 else rows + [("wp", len(wps))] if not rows else rows
        want = cur if cur is not None else (active if wps else 0)
        at = next((k for k, r in enumerate(rows) if r == ("wp", want)), 0)
        top = max(0, min(at - 1 if cur is None else at - 2, len(rows) - 4))
        where = {}
        for k, (kind, i) in enumerate(rows[top:top + 4]):
            y = 43 + 18 * k
            if kind == "hdr":
                w = wps[i]
                word = {"approach": "Approach", "star": "Arrival", "sid": "Departure"}[w.proc_kind]
                name = approach_name(w.proc_ident)[0] if w.proc_kind == "approach" else w.proc_ident
                pygame.draw.rect(s, CYAN, (69, y - 1, 164, 14))
                self.text("B", f"{word} {name}", 70, y + 1, BLACK)
                continue
            where[i] = y
            hot = cur == i
            if hot and (ed.get("buf") is not None or i >= len(wps)):
                self.ident_entry(ed.get("buf") or g._entry_class.seeded(""), 71, y, font="C")
                self.value("___", "dm", 171, y)
                self.value("___.", "nm", 226, y)
                continue
            if i >= len(wps):
                self.text("C", "_____", 70, y)
                continue
            w = wps[i]
            self.field("C", w.ident, 70, y, on=hot, width=44)
            self.label(self._tag(w), 117, y + 5, MAGENTA)
            if i:
                live = i == active and sc.nav.valid
                dtk = sc.nav.dtk if live else initial_bearing(wps[i - 1].pos, w.pos)
                self.value(self.mag(sc, dtk), "dm", 171, y)
                self.value(dis(sc.nav.dist_nm if live else g._leg_nm(wps[i - 1], w)), "nm", 226, y)
        act = active if sc.nav.valid else -1
        if act in where:
            y = where[act] + 6
            if g.dto is None and act - 1 in where:
                y0 = where[act - 1] + 5
                pygame.draw.lines(s, MAGENTA, False, [(67, y0 + 1), (62, y0 + 1), (62, y), (65, y)], 3)
            else:
                pygame.draw.line(s, MAGENTA, (61, y), (65, y), 3)
            for i in range(4):
                pygame.draw.line(s, MAGENTA, (64 + i, y - 3 + i), (64 + i, y + 3 - i))
        self.scrollbar(237, 46, 111, top, 4, len(rows))

    def _catalog(self, sc) -> None:
        g = sc.gns
        cat = g.fpl_catalog
        used = sum(p is not None for p in cat)
        self.title("FLIGHT PLAN CATALOG")
        self.label("USED", 75, 20)
        self.box(106, 13, 133, 28)
        self.text("B", str(used), 120, 15, GREEN, "c")
        self.label("EMPTY", 155, 20)
        self.box(193, 13, 220, 28)
        self.text("B", str(len(cat) - used), 207, 15, GREEN, "c")
        self.label("NUM", 61, 33)
        self.label("COMMENT", 87, 33)
        self.box(59, 41, 232, 113)
        on = g.cursor.cursor_on
        top = max(0, min(g.cat_sel - 2, len(cat) - 4)) if on else 0
        for k, i in enumerate(range(top, min(len(cat), top + 4))):
            y = 46 + 18 * k
            text = (cat[i].comment or "").replace("/", " / ") if cat[i] is not None else "_______________"
            if on and i == g.cat_sel and self.blink:
                pygame.draw.rect(self.s, GREEN, (64, y - 2, 166, 14))
            c = BLACK if on and i == g.cat_sel and self.blink else GREEN
            self.text("B", str(i + 1), 79, y, c, "r")
            self.text("B", text, 87, y, c)
        self.scrollbar(235, 45, 113, top, 4, len(cat))

    # -- Direct-to ----------------------------------------------------------------------
    def _direct_to(self, sc, d) -> None:
        g, s = sc.gns, self.s
        ent = g.dto_entry(d)
        self.label("SELECT", 85, 1, WHITE)
        self.icon("dto", 132, 0, WHITE)
        self.label("WAYPOINT", 155, 1, WHITE)
        self.box(58, 14, 236, 61)
        if d.typed is not None:
            self.text("B", ent.ident if ent is not None else "_____", 62, 18)
        else:
            self.ident_entry(d, 62, 18, on=d.field == "ident" and not d.confirming)
        name, place = self._names(sc.db, ent)
        for x, y, t in ((142, 18, self._region(ent)), (61, 33, name), (61, 48, place)):
            if (d.field, y) in (("name", 33), ("city", 48)):
                self._dto_text(d, self.fit(t, 172), x, y)
            elif t:
                self.text("B", self.fit(t, 172), x, y)
            elif ent is None:
                self.text("B", "_" * (10 if x == 142 else 19), x, y)
        if ent is not None:
            self._entry_icon(ent, 114, 23)
        for tag, x, field, names in (("FPL", 59, "fpl", g.dto_plan_idents), ("NRST", 152, "nrst", g.dto_nearest_idents)):
            bx = 82 if field == "fpl" else 182
            self.label(tag, x, 70)
            self.box(bx, 65, bx + (62 if field == "fpl" else 54), 81)
            idents = names()
            if idents:
                on = d.field == field
                t = idents[d.row % len(idents)] if on else idents[0]
                if on:
                    self.field("B", t, bx + 4, 68, on=True)
                else:
                    self.text("B", t, bx + 4, 68, grey=True)
        self.box(58, 86, 154, 114)
        if ent is not None:
            self._lat_lon(ent.pos, 70, 89)
        else:
            self.text("B", "_ __°__.__'", 70, 89)
            self.text("B", "____°__.__'", 70, 101)
        self.label("CRS", 160, 91)
        self.box(182, 86, 236, 102)
        crs = self.mag(sc, g.dto_course_true(d)) if ent is not None else "___"
        self._cursor_value(crs, "dm", 211, 88, d.field == "crs")
        if ent is not None:
            if d.confirming and self.blink:
                pygame.draw.rect(s, WHITE, (174, 104, 63, 12))
            self.text("B", "Activate?", 236, 105, BLUE if d.confirming and self.blink else WHITE, "r")
        if d.field in ("fpl", "nrst"):
            names = g.dto_plan_idents() if d.field == "fpl" else g.dto_nearest_idents()
            if names:
                self.menu(d.field.upper(), names, d.row % len(names), x1=150 if d.field == "fpl" else 238, y0=14, rows=5)

    def fit(self, text: str, width: int, font: str = "B") -> str:
        while text and self.width(font, text) > width:
            text = text[:-1]
        return text

    @staticmethod
    def _names(db, ent) -> tuple[str, str]:
        """Facility and city."""
        name = (getattr(ent, "name", "") or "").upper()
        city = getattr(ent, "city", "") or (db.navaid_city.get((getattr(ent, "ident", ""), name), "") if db else "")
        return name, city

    @staticmethod
    def _region(ent) -> str:
        region = getattr(ent, "region", "") or ""
        return _REGIONS.get(region) or _REGIONS.get(region[:1], "")

    def _entry_icon(self, ent, x: int, y: int) -> None:
        kind = type(ent).__name__
        if kind == "Airport":
            self._airport_icon(ent, x, y)
        elif kind == "VhfNavaid":
            self.icon(self._vor_icon(ent), x - 4, y - 3, CYAN)
        elif kind == "NdbNavaid":
            self.icon("ndb", x - 4, y - 4, MAGENTA)
        elif kind in ("PlanWaypoint", "UserWaypoint"):
            self.icon("wpt", x - 2, y - 2, CYAN)
        else:
            self.icon("int", x - 4, y - 2, CYAN)

    # -- PROC -------------------------------------------------------------------------------
    def _procedures(self, sc, dlg) -> None:
        self.title("PROCEDURES")
        self.box(58, 11, 236, 114)
        for i, text in enumerate(_PROC_ROWS):
            y = 19 + 19 * i
            if i == dlg.sel and i not in dlg.disabled:
                pygame.draw.rect(self.s, GREEN, (61, y - 1, 173, 12))
                self.text("B", text, 62, y, BLACK)
            else:
                self.text("B", text, 62, y, grey=i in dlg.disabled)

    def _proc_page(self, sc, ident: str, kind: str, dlg) -> None:
        """The Airport Approach / Arrival / Departure page; with ``dlg``, being filled in from its windows."""
        g, db = sc.gns, sc.db
        apt = db.airport(ident) if db is not None else None
        on = dlg is None and g.cursor.cursor_on
        self._apt_header("APT", apt, g.wpt_entry if on else None)
        rect = pygame.Rect(57, 18, 120, 99)
        name, trans = self._proc_choice(sc, ident, kind, dlg, apt)
        legs = self._proc_legs(g, ident, name, trans)
        if legs:
            self._fit_chart(sc, rect, [w.pos for w in legs], legs)
        else:
            pygame.draw.rect(self.s, BLACK, rect)
        pygame.draw.rect(self.s, CYAN, rect, 1)
        self.label({"approach": "APR", "star": "ARVL", "sid": "DEP"}[kind], 181, 20)
        self.box(178, 28, 239, 57)
        text, gps = approach_name(name) if kind == "approach" else (name, False)
        hot = dlg is not None and dlg.step == "PROC"
        if hot:
            pygame.draw.rect(self.s, GREEN, (180, 30, 58, 26))
        first, _, rest = text.partition(" ")
        two = self.width("B", text) > 50
        c = BLACK if hot else GREEN
        self.text("B", first if two else text, 181, 31, c)
        if two:
            self.text("B", rest, 181, 43, c)
        if gps and text:
            self.unit("gps", 183 + self.width("B", rest if two else text), 43 if two else 31, c)
        self.label("TRANS", 181, 63)
        self.box(178, 72, 239, 89)
        self.field("B", self.fit(trans, 57), 181, 75, on=dlg is not None and dlg.step == "TRANS", width=57)
        if dlg is None:
            return
        rows = ["Load?", "Activate?"] if kind == "approach" else ["Load?"]
        for i, t in enumerate(rows):
            y = 92 + 13 * i
            sel = dlg.step == "LOADACT" and dlg.sel == i
            w = self.width("B", t)
            if sel:
                pygame.draw.rect(self.s, WHITE, (208 - w // 2, y - 1, w + 3, 12))
            self.text("B", t, 209, y, BLUE if sel else WHITE, "c")
        if dlg.step == "PROC":
            opts = [approach_name(o) if kind == "approach" else (o, False) for o in dlg.options]
            self.menu({"approach": "APR", "star": "ARVL", "sid": "DEP"}[kind], [o for o, _ in opts], dlg.sel, x1=184, y0=36,
                      rows=4, tags={i: 13 for i, o in enumerate(opts) if o[1]})
        elif dlg.step == "TRANS":
            iaf = {i: 14 for i, o in enumerate(dlg.options) if kind == "approach" and o != "VECTORS"}
            self.menu("TRANS", dlg.options, dlg.sel, x1=184, y0=26, rows=4, tags=iaf)
        elif dlg.step == "CAUTION":
            self.question("NOT APPROVED FOR GPS", ["GPS guidance is for", "monitoring only.", "Load approach?"],
                          dlg.sel == 1, y0=16)

    @staticmethod
    def _proc_choice(sc, ident: str, kind: str, dlg, apt) -> tuple[str, str]:
        """The procedure and transition the page shows: those under the cursor of ``dlg``'s windows, else the first."""
        db = sc.db
        names = sorted(p.ident for p in db.procs(ident, kind)) if apt is not None else []
        name = (dlg.proc_ident if dlg is not None and dlg.step != "PROC" else (dlg.current if dlg else "")) or \
            (names[0] if names else "")
        trans = ""
        if dlg is not None and dlg.step == "TRANS":
            trans = dlg.current
        elif dlg is not None and dlg.step != "PROC":
            trans = dlg.transition or ""
        elif name:
            pr = db.procedure(ident, name)
            trans = "VECTORS" if kind == "approach" else next(iter(pr.transition_names()), "")
        return name, trans

    def _proc_legs(self, g, apt: str, name: str, trans: str) -> list:
        """The procedure as plan waypoints, for its picture (kept for the last one shown)."""
        key = (id(g.db), apt, name, trans)
        if getattr(self, "_legs_key", None) != key:
            self._legs_key, self._legs = key, g.procedure_preview(apt, name, trans) if name else []
        return self._legs

    def _fit_chart(self, sc, rect, points, legs, at=None) -> None:
        """A north-up map of ``points``, at the smallest range setting that shows them all."""
        lat, lon = [p.lat for p in points], [p.lon for p in points]
        centre = type(points[0])((min(lat) + max(lat)) / 2, (min(lon) + max(lon)) / 2)
        reach = 0.0
        for p in points:
            d, a = great_circle_nm(centre, p), math.radians(initial_bearing(centre, p))
            reach = max(reach, abs(d * math.cos(a)), abs(d * math.sin(a)) * rect.h / rect.w)
        rng = next((r for r in sc.gns.variant.map_ranges if r >= max(1.0, reach * 2.6)), 2000.0)
        self.chart(sc, rect, centre, 0.0, rng, legs=legs, nearby=False)
        self._range(rng, *(at or (rect.x + 14, rect.bottom - 14)))

    # -- WPT group ----------------------------------------------------------------------------
    def _apt_header(self, tag: str, ent, buf, *, kind: str | None = None) -> None:
        self.label(tag, 57, 4, WHITE)
        self.box(81, 0, 198, 14)
        if buf is not None:
            self.ident_entry(buf, 84, 2)
        elif ent is not None:
            self.text("B", ent.ident, 84, 2)
        if ent is not None:
            self._entry_icon(ent, 134, 7)
            self.text("B", (getattr(ent, "use", "") or "Public") if kind is None else kind, 143, 2)

    def _wpt_ident(self, g):
        """The identifier buffer while the cursor is in it, else None."""
        return g.wpt_entry if g.cursor.cursor_on and g.wpt_field == 0 else None

    def _done(self, g) -> None:
        if g._wpt_return is not None:
            self._option("Done?", 237, 2, not g.cursor.cursor_on)

    def _airport(self, sc) -> None:
        g, s = sc.gns, self.s
        apt = g.lookup(g.wpt_entry.ident(), "Airport")
        self._apt_header("APT", apt, self._wpt_ident(g))
        self._done(g)
        self.label("FACILITY & CITY NAME", 61, 19)
        self.box(57, 28, 238, 56)
        self.label("POSITION", 61, 61)
        self.label("ELEV", 153, 61)
        self.label("FUEL", 202, 61)
        self.box(57, 70, 238, 97)
        for x in (151, 199):
            pygame.draw.line(s, CYAN, (x, 70), (x, 97))
        self.label("APR", 57, 108)
        self.box(79, 103, 106, 118)
        self.label("RADAR", 111, 108)
        self.box(147, 103, 172, 118)
        self.label("ARSPC", 176, 108)
        self.box(212, 103, 238, 118)
        if apt is None:
            return
        self.text("B", self.fit(apt.name.upper(), 176), 61, 31)
        self.text("B", self.fit(apt.city or self._region(apt), 176), 61, 44)
        self._lat_lon(apt.pos, 67, 73)
        if apt.elev_ft is not None:
            self.value(str(apt.elev_ft), "ft", 176, 78, align="c", font="B")
        for i, kind in enumerate(apt.fuel):
            self.text("B", kind, 219, 72 + 12 * i if len(apt.fuel) > 1 else 78, GREEN, "c")
        self.text("B", g.best_approach(apt.ident), 93, 105, GREEN, "c")
        self.text("B", "Yes" if apt.comms.get("APP") else "No", 160, 106, GREEN, "c")
        cls = next((a.cls for a in sc.db.airspaces if len(a.cls) == 1 and a.rings and a.near(apt.pos, 1.0) and a.distance_nm(apt.pos) <= 0
                    and not a.floor_ft), "") if sc.db is not None else ""
        self.text("B", cls, 225, 105, GREEN, "c")

    def _runway(self, sc) -> None:
        g, s = sc.gns, self.s
        apt = g.lookup(g.wpt_entry.ident(), "Airport Runway")
        self._apt_header("APT", apt, self._wpt_ident(g))
        self._done(g)
        self.box(57, 18, 162, 114)
        self.label("RUNWAY", 168, 20)
        self.box(165, 28, 237, 45)
        self.label("INFO", 168, 50)
        self.box(165, 58, 237, 114)
        ends = g.wpt_runways()
        if apt is None or not ends:
            return
        rwy = ends[min(g.wpt_sel, len(ends) - 1)]
        pairs = self._runway_pairs(ends)
        other = next((b if a is rwy else a for a, b in pairs if rwy in (a, b)), None)
        name = "-".join(r.number for r in (rwy, other) if r is not None)
        self.field("B", name, 202 - self.width("B", name) // 2, 31, on=g.cursor.cursor_on and g.wpt_field == 1)
        if rwy.length_ft:
            self.value(str(rwy.length_ft), "ft", 211, 61, font="B")
        if rwy.width_ft:
            self.value(f"x {rwy.width_ft}", "ft", 227, 74, font="B")
        surface, lights = apt.runway_info(rwy.ident)
        self.text("B", {"Hard": "Hard Srfc"}.get(surface, self.fit(surface.title(), 68)), 169, 87)
        self.text("B", self.fit(lights.title() or "", 68), 169, 101)
        self._airport_diagram(sc, apt, pairs)

    @staticmethod
    def _runway_pairs(ends) -> list:
        out, left = [], list(ends)
        while left:
            a = left.pop(0)
            b = min((r for r in left if abs((r.bearing_deg - a.bearing_deg) % 360 - 180) < 8),
                    key=lambda r: abs(great_circle_nm(a.threshold, r.threshold) * 6076 - (a.length_ft or 5000)), default=None)
            if b is not None:
                left.remove(b)
            out.append((a, b))
        return out

    def _airport_diagram(self, sc, apt, pairs, rect=pygame.Rect(58, 19, 104, 95), at=(69, 103)) -> None:
        s = self.s
        pts = [r.threshold for p in pairs for r in p if r is not None]
        reach = max(great_circle_nm(apt.pos, p) for p in pts)
        rng = next((r for r in sc.gns.variant.map_ranges if r >= reach * 2.9), 5.0)
        proj = self.chart(sc, rect, apt.pos, 0.0, rng, nearby=False, legs=[])
        s.set_clip(rect)
        for a, b in pairs:
            if b is not None:
                pygame.draw.line(s, WHITE, proj(a.threshold), proj(b.threshold), 3)
        for p in pairs:
            for r in p:
                if r is not None:
                    x, y = proj(r.threshold)
                    brg = math.radians(reciprocal(r.bearing_deg + apt.magvar_deg))
                    x, y = round(x + 10 * math.sin(brg)), round(y - 8 * math.cos(brg))
                    w = self.width("E", r.number)
                    pygame.draw.rect(s, WHITE, (x - w // 2 - 1, y - 4, w + 3, 9))
                    self.text("E", r.number, x - w // 2 + 1, y - 3, BLACK)
        s.set_clip(None)
        self._range(rng, *at)

    def _airport_freq(self, sc) -> None:
        g = sc.gns
        apt = g.lookup(g.wpt_entry.ident(), "Airport Freq")
        self._apt_header("APT", apt, self._wpt_ident(g))
        self._done(g)
        rows = airport_frequencies(sc.db, apt) if apt is not None else []
        self._freq_list(rows, g.wpt_sel if g.cursor.cursor_on and g.wpt_field == 1 else -1)

    def _waypoint(self, sc) -> None:
        """Intersection, NDB, VOR and User Waypoint pages."""
        g = sc.gns
        page = g.cursor.page_name
        if page == "User Waypoint":
            self._user_waypoint(sc)
            return
        ent = g.lookup(g.wpt_entry.ident(), page)
        self._apt_header(_WPT_TAG.get(page, ""), ent, self._wpt_ident(g), kind="")
        self._done(g)
        s = self.s
        if page in ("NDB", "VOR"):
            self.label("FACILITY, CITY & REGION", 60, 19)
            self.box(57, 27, 238, 73)
            self.label("FREQ", 178, 77)
            self.box(173, 86, 238, 115)
            if ent is not None:
                self.text("B", self.fit(ent.name.upper(), 176), 61, 31)
                city = sc.db.navaid_city.get((ent.ident, ent.name.upper()), "") if sc.db is not None else ""
                lines = [t for t in (city, self._region(ent)) if t]
                for i, t in enumerate(lines):
                    self.text("B", self.fit(t, 176 if i == 0 else 110), 61, 45 + 14 * i)
                if page == "VOR":
                    reach = {"H": "Hi Alt.", "L": "Lo Alt.", "T": "Terminal"}.get(ent.nav_class[2:3], "")
                    self.text("B", reach, 145, 2)
                freq = f"{ent.freq_mhz:.2f}" if page == "VOR" else f"{ent.freq_khz:.1f}"
                self.field("B", freq, 206 - self.width("B", freq) // 2, 89,
                           on=page == "VOR" and g.cursor.cursor_on and g.wpt_field == 1)
                self.box(171, 58, 238, 73)
                self.label("VAR", 175, 62)
                v = ent.magvar_deg
                self.text("B", f"{'E' if v >= 0 else 'W'}{abs(v):03.0f}°", 236, 61, GREEN, "r")
        else:
            self.label("NEAREST VOR", 60, 26)
            self.label("RAD", 126, 26)
            self.label("DIS", 185, 26)
            self.box(57, 34, 227, 51)
            for x in (110, 167):
                pygame.draw.line(s, CYAN, (x, 34), (x, 51))
            near = sc.db.nearest_navaids(ent.pos, 1, max_nm=200.0, ndb=False)[:1] if ent is not None else []
            if near:
                n = near[0]
                self.text("B", n.ident, 62, 37)
                self.value(f"{norm360(initial_bearing(n.pos, ent.pos) - n.magvar_deg):03.0f}", "dm", 154, 37, font="B")
                self.value(dis(great_circle_nm(n.pos, ent.pos)), "nm", 218, 37, font="B")
            else:
                self.text("B", "_____", 62, 37)
                self.value("___", "dm", 154, 37, font="B")
                self.value("___", "nm", 218, 37, font="B")
        self.label("POSITION", 60, 77)
        self.box(57, 86, 157, 115)
        if ent is not None:
            self._lat_lon(ent.pos, 70, 89)
        else:
            self.text("B", "_ __°__.__'", 70, 89)
            self.text("B", "____°__.__'", 70, 101)

    # -- NRST group -----------------------------------------------------------------------------
    def _nearest(self, sc, page: str) -> None:
        g = sc.gns
        hits = g.nearest_for_page(page)
        on = g.cursor.cursor_on
        kind = page.split()[1]
        self.title(f"NEAREST {({'APT': 'AIRPORT', 'INT': 'INTERSECTION', 'User': 'USER WAYPOINT'}.get(kind, kind)).upper()}")
        if kind in ("ARTCC", "FSS"):
            self._facility(sc, kind, hits, on)
        elif kind == "Airspace":
            self._nearest_airspace(sc, hits, on)
        elif kind == "APT":
            self._nearest_airports(sc, hits, on)
        else:
            self._nearest_list(sc, kind, hits, on)

    def _nearest_list(self, sc, kind: str, hits, on: bool) -> None:
        g = sc.gns
        for t, x in ((kind.upper() if kind != "User" else "WPT", 63), ("BRG", 118), ("DIS", 154),
                     ("FREQ" if kind in ("VOR", "NDB") else "", 200)):
            self.label(t, x, 11)
        self.box(57, 19, 233, 115)
        top = max(0, min(g.nrst_sel - 4, len(hits) - 5)) if on else 0
        for k, e in enumerate(hits[top:top + 5]):
            y, sel = 26 + 18 * k, on and top + k == g.nrst_sel
            self.field("B", e.ident, 63, y, on=sel and g.nrst_col == 0)
            self._entry_icon(e, 98 if kind != "User" else 107, y + 6)
            self._bearing(sc, e.pos, 137, 175, y)
            f = f"{e.freq_mhz:.2f}" if kind == "VOR" else (f"{e.freq_khz:.1f}" if kind == "NDB" else "")
            if f:
                self.field("B", f, 230 - self.width("B", f), y, on=sel and g.nrst_col == 1)
        self.scrollbar(235, 26, 114, top, 5, len(hits))

    def _bearing(self, sc, p, bx: int, dx: int, y: int) -> None:
        self.value(self.mag(sc, initial_bearing(sc.own.pos, p)), "dm", bx, y, font="B")
        d = great_circle_nm(sc.own.pos, p)
        self.value(f"{d:.1f}" if d < 100 else f"{d:.0f}", "nm", dx, y, font="B")

    def _nearest_airports(self, sc, hits, on: bool) -> None:
        g = sc.gns
        for t, x in (("APT", 64), ("BRG", 121), ("DIS", 161), ("APR", 205)):
            self.label(t, x, 11)
        self.box(57, 19, 233, 115)
        top = max(0, min(g.nrst_sel - 2, len(hits) - 3)) if on else 0
        for k, a in enumerate(hits[top:top + 3]):
            y, sel = 25 + 31 * k, on and top + k == g.nrst_sel
            self.field("B", a.ident, 64, y, on=sel and g.nrst_col == 0)
            self._airport_icon(a, 105, y + 6)
            self._bearing(sc, a.pos, 142, 183, y)
            self.text("B", g.best_approach(a.ident), 227, y, GREEN, "r")
            fr = g.nearest_frequency("Nearest APT", a)
            if fr is not None:
                self.text("B", {"TOWER": "twr", "CTAF": "ctaf", "UNICOM": "uni"}[fr.label], 98, y + 15, GREEN, "r")
                self.field("B", f"{fr.mhz:.3f}", 103, y + 14, on=sel and g.nrst_col == 1)
            self.text("B", "rwy", 161, y + 15)
            if a.longest_runway_ft:
                self.value(str(a.longest_runway_ft), "ft", 224, y + 14, font="B")
        self.scrollbar(235, 26, 114, top, 3, len(hits))

    def _facility(self, sc, kind: str, hits, on: bool) -> None:
        g = sc.gns
        self.label(kind, 62, 12)
        self.box(59, 20, 235, 52)
        self.label("FREQ", 62, 59)
        self.box(59, 67, 133, 114)
        self.label("BRG", 153, 72)
        self.box(175, 67, 220, 82)
        self.label("DIS", 153, 94)
        self.box(175, 89, 220, 104)
        if not hits:
            return
        i = min(g.nrst_facility, len(hits) - 1)
        f = hits[i]
        self.field("B", str(i + 1), 63, 24, on=on)
        name = getattr(f, "voice_call", "") or getattr(f, "artcc", "")
        self.text("B", self.fit(name.upper(), 150), 78, 24)
        if f.ident and f.ident != name:
            self.text("B", self.fit(f.ident.upper(), 150), 78, 37)
        rows = g.facility_frequencies(f)
        top = max(0, min(g.nrst_freq_sel - 2, len(rows) - 3))
        for k, fr in enumerate(rows[top:top + 3]):
            self.field("B", f"{fr.mhz:.3f}", 64, 71 + 14 * k, on=on and top + k == g.nrst_freq_sel)
        self.value(self.mag(sc, initial_bearing(sc.own.pos, f.pos)), "dm", 211, 69, font="B")
        self.value(dis(great_circle_nm(sc.own.pos, f.pos)), "nm", 211, 91, font="B")

    def _nearest_airspace(self, sc, hits, on: bool) -> None:
        g, own = sc.gns, sc.own
        self.box(58, 10, 234, 113)
        top = max(0, min(g.nrst_sel - 2, len(hits) - 3)) if on else 0
        for k, aw in enumerate(hits[top:top + 3]):
            y = 16 + 32 * k
            if k:
                pygame.draw.line(self.s, CYAN, (65, y - 5), (227, y - 5))
            name = self.fit((aw.name or aw.ident).upper(), 160)
            self.field("B", name, 64, y, on=on and top + k == g.nrst_sel, width=166)
            cat = aw.alert_category(own.pos, own.track_deg, own.gs_kt or 0.0)
            self.text("B", _AIRSPACE_STATUS.get(cat, f"{aw.distance_nm(own.pos):.1f}nm"), 77, y + 14)
            if cat in ("ahead", "near_ahead"):
                t = aw.time_to_entry_s(own.pos, own.track_deg, own.gs_kt or 0.0)
                if t is not None:
                    self.text("B", hms(t / 60.0), 222, y + 13, GREEN, "r")
        self.scrollbar(236, 14, 112, top, 3, len(hits))

    def _airspace(self, sc, info) -> None:
        g, aw, own = sc.gns, info.airspace, sc.own
        agency = g.airspace_controlling(aw)
        if info.freqs_open:
            self.title("FREQUENCIES")
            freqs = agency[1] if agency else ()
            self.box(58, 11, 236, 114)
            self.text("B", self.fit(agency[0].upper() if agency else "", 170), 62, 15)
            top = max(0, info.freq_sel - 4)
            for k, mhz in enumerate(freqs[top:top + 5]):
                self.field("B", f"{mhz:.3f}", 63, 31 + 16 * k, on=top + k == info.freq_sel)
            self._option("Done?", 233, 101, info.freq_sel == len(freqs))
            return
        self.label(aw.title, 60, 9, WHITE)
        self._option("Done?", 236, 3, info.sel == 1)
        self.box(57, 16, 230, 31)
        self.text("B", self.fit((aw.name or aw.ident).upper(), 168), 60, 19)
        self.label("CONTROLLING AGENCY", 60, 35)
        self.box(57, 44, 230, 73)
        self.text("B", self.fit(agency[0].upper() if agency else "", 168), 60, 47)
        self._option("Frequencies?", 228, 60, info.sel == 0)
        self.label("STATUS", 60, 77)
        self.box(57, 86, 144, 115)
        cat = aw.alert_category(own.pos, own.track_deg, own.gs_kt or 0.0)
        self.text("B", {"inside": "Inside"}.get(cat, _AIRSPACE_STATUS.get(cat, f"{aw.distance_nm(own.pos):.1f}nm")), 60, 89)
        self.label("VERT LIMITS", 153, 77)
        self.box(150, 86, 237, 115)
        pygame.draw.line(self.s, CYAN, (154, 101), (233, 101))
        for ft, y in ((aw.ceiling_ft, 88), (aw.floor_ft, 102)):
            if ft == 0:
                self.text("B", "Surface", 194, y + 1, GREEN, "c")
            elif ft is not None:
                self.value(str(ft), "ft", 193, y, font="B")
                self.text("B", "agl" if aw.ceiling_agl and y == 88 or aw.floor_agl and y == 102 else "msl", 201, y + 1)

    def _option(self, text: str, x: int, y: int, on: bool) -> None:
        w = self.width("B", text)
        if on:
            pygame.draw.rect(self.s, WHITE, (x - w - 1, y - 1, w + 3, 12))
        self.text("B", text, x, y, BLUE if on else WHITE, "r")

    # -- AUX group, messages ------------------------------------------------------------------------
    def _aux(self, sc, page: str) -> None:
        g = sc.gns
        if g.aux_open:
            {"Trip Planning": self._trip, "Flight Timers": self._timers, "Database Versions": self._database,
             "Terrain Database Versions": self._terrain_versions, "CDI / Alarms": self._cdi_alarms, "Crossfill": self._crossfill, "Scheduler": self._scheduler, "Fuel Planning": self._fuel_planning, "Checklists": self._checklists, "Airspace Alarms": self._airspace_alarms, "Units / Mag Var": self._units,
             "Units / Position": self._units, "SBAS Selection": self._sbas}[g.aux_open](sc)
        else:
            self._aux_list(g, page)

    def _sbas(self, sc) -> None:
        """The WAAS units' page: `gns530_screen`."""

    def _aux_list(self, g, page: str) -> None:
        self.title(page.upper())
        self.box(60, 11, 232, 114)
        items, on = g.aux_items(page), g.cursor.cursor_on
        top = max(0, min(g.aux_sel - 4, len(items) - 5)) if on else 0
        for k, (name, there) in enumerate(items[top:top + 5]):
            y = 19 + 19 * k
            if on and top + k == g.aux_sel and self.blink:
                pygame.draw.rect(self.s, GREEN, (62, y - 1, 168, 12))
                self.text("B", name, 64, y, BLACK)
            else:
                self.text("B", name, 64, y, grey=not there)
        self.scrollbar(235, 18, 112, top, 5, len(items))

    def _trip(self, sc) -> None:
        g = sc.gns
        wps, gs = g.fpl.waypoints, sc.own.gs_kt or 0.0
        self.title("TRIP PLANNING")
        self.label("FLIGHT PLAN" if len(wps) > 1 else "NO FLIGHT PLAN", 63, 13)
        self.box(60, 21, 235, 51)
        if len(wps) < 2:
            return
        self.text("C", wps[0].ident, 96, 30, GREEN, "c")
        self.icon("arrow", 139, 33, MAGENTA)
        self.text("C", wps[-1].ident, 198, 30, GREEN, "c")
        legs = [g._leg_nm(a, b) for a, b in zip(wps, wps[1:])]
        i = g._active_index()
        left = (sc.nav.dist_nm + sum(legs[i:])) if sc.nav.valid and sc.nav.dist_nm is not None else None
        ete = left / gs * 60 if left is not None and gs > 5 else None
        self.box(60, 67, 235, 105)
        eta = time.strftime("%H:%M", time.gmtime(time.time() + ete * 60)) if ete is not None else "__:__"
        cells = (("TOTAL", dis(sum(legs)), "nm"), ("REMAIN", dis(left), "nm"), ("GS", f"{gs:.0f}", "kt"),
                 ("DTK", self.mag(sc, initial_bearing(wps[0].pos, wps[-1].pos)), "dm"), ("ETE", hms(ete), ""),
                 ("ETA", eta, "utc"))
        for k, (n, v, u) in enumerate(cells):
            x, row = (87, 148, 209)[k % 3], k // 3
            self.label(n, x, 108 if row else 58, CYAN, "c")
            self.value(v, u, x, 89 if row else 70, align="c")

    def _timers(self, sc) -> None:
        self.title("FLIGHT TIMERS")
        t = int(sc.t)
        for i, (n, v) in enumerate((("TIME", time.strftime("%H:%M:%S", time.gmtime())),
                                    ("TOTAL TRIP TIME", f"{t // 3600:02d}:{t // 60 % 60:02d}:{t % 60:02d}"))):
            self.label(n, 62, 15 + 35 * i)
            self.box(59, 24 + 35 * i, 229, 40 + 35 * i)
            self.text("B", v, 63, 26 + 35 * i)
        self.unit("utc", 126, 26, GREEN)

    def _database(self, sc) -> None:
        db = sc.db
        self.title("DATABASE VERSIONS")
        self.box(58, 11, 236, 114)
        self.text("B", "FAA Navigation Data", 61, 15)
        for i, (n, v) in enumerate((("CYCLE", getattr(db, "cycle", "") or "____"),
                                    ("EFF", db.effective.strftime("%d-%b-%y").upper() if db and db.effective else ""),
                                    ("EXP", db.expires.strftime("%d-%b-%y").upper() if db and db.expires else ""))):
            self.label(n, 62, 34 + 14 * i)
            self.label(v, 100, 34 + 14 * i, GREEN)

    def _cdi_alarms(self, sc) -> None:
        g = sc.gns
        self.title("CDI SCALE / ALARMS")
        self.label("SELECTED CDI", 62, 16)
        self.box(59, 25, 140, 41)
        v = g.cdi_alarm_max_nm
        t = "Auto" if v is None else f"{v:.2f}" if v < 1 else f"{v:.1f}"
        self.field("B", t, 64, 28, on=True, width=72)
        self.label("SYSTEM CDI", 150, 16)
        self.box(147, 25, 229, 41)
        self.value(dis(sc.nav.cdi_scale_nm), "nm", 195, 27, font="B")

    def _units(self, sc) -> None:
        self.title("UNITS / MAG VAR")
        self.box(119, 14, 234, 112)
        v = sc.magvar
        rows = (("HEADING", "Auto"), ("DIS, SPD", "Nautical (nm, kt)"), ("ALT, VS", "Feet (ft, fpm)"),
                ("PRESSURE", "Inches (hg)"), ("TEMP", "Celsius (C)"), ("FUEL", "Gallons (gl)"))
        for i, (n, t) in enumerate(rows):
            self.label(n, 61, 20 + 16 * i)
            self.text("B", t, 122, 18 + 16 * i)
        self.text("B", f"{'E' if v >= 0 else 'W'}{abs(v):03.0f}°", 222, 18, GREEN, "r")

    def _messages(self, sc) -> None:
        self.title("MESSAGES")
        self.box(59, 11, 234, 112)
        y = 14
        for m in (sc.messages or ["No messages"]):
            line = ""
            for word in m.split() + [""]:
                if word and self.width("B", f"{line} {word}") <= 164:
                    line = f"{line} {word}".strip()
                    continue
                if y > 100:
                    return
                self.text("B", line, 63, y)
                y, line = y + 12, f"  {word}"
            y += 8


__all__ = ["Screen430", "approach_name", "hms", "dis", "lat_lon", "W", "H"]
