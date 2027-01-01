"""gns430_map.py - what the GNS 430's (and 530's) map shows of the land, its Map Setup window and its TERRAIN page.

A part of `gns430_screen.Screen430`, which owns the surface and the fonts. The land comes from `landmap.py`, the ground and
the obstacles from `terrain.py`. As on the rest of the screen, sizes and colors follow the Pilot's Guide pictures (190-00140-00
Rev P, sec. 3.4, 3.5 and 11).
"""

from __future__ import annotations

import math

import pygame

import landmap as lm
import terrain as tr
from guide_pages import NO_LAND_NM, range_text
from navmath import great_circle_nm, initial_bearing, norm360

BLACK, WHITE = (2, 4, 10), (246, 248, 252)
BLUE, CYAN, GREEN = (24, 52, 176), (96, 222, 244), (76, 230, 66)
MAGENTA, YELLOW, RED = (238, 74, 226), (255, 240, 46), (240, 28, 28)
LAKE = (60, 96, 220)

# which Map Setup row each kind of land belongs to
_ROW = {lm.OCEAN: "water", lm.ISLAND: "water", lm.LAKE: "water", lm.LAKE_ISLAND: "water", lm.RIVER: "water",
        lm.STATE: "states", lm.BORDER: "states", lm.LOCAL_ROAD: "local_road", lm.LOCAL_HWY: "local_hwy",
        lm.NATIONAL_HWY: "national", lm.RAILROAD: "rail", lm.FREEWAY: "freeway", lm.CITY_S: "city_s", lm.CITY_M: "city_m",
        lm.CITY_L: "city_l"}
_DOUBLE_NM = 20.0                   # freeways are two lines up to this range
_SHIELD_NM = {lm.FREEWAY: 150.0, lm.NATIONAL_HWY: 15.0}
_SMALL_AREA_PX = 7                  # a lake must be this big to be named
_HOLD_S = 1.0                       # the map moves once a second

_NAME_FONT = {"Small": "E", "Med": "S"}

_LAMP = "ooooooooo/o#oo#oo#o/oo#o#o#oo/.ooooooo./oo#ooo#oo/o#oo#oo#o/"             # the light on top
_OBSTACLE = {                       # (1000 ft or more, lighted): "#" is the color, "o" the black edge
    (False, False): "...ooo.../...o#o.../..oo#oo../..o###o../.oo#o#oo./.o##o##o./oo#ooo#oo/o##ooo##o/o#oo#oo#o/ooooooooo",
    (False, True): _LAMP + "oooo#oooo/..o###o../.oo#o#oo./.o##o##o./oo#ooo#oo/o##ooo##o/o#oo#oo#o/ooooooooo",
    (True, False): "....ooo..../....o#o..../....o#o..../....o#o..../....o#o..../....o#o..../....o#o..../...oo#oo.../"
                   "...o###o.../..oo###oo../.oo#####oo./oo##ooo##oo/o##oo#oo##o/ooooooooooo",
    (True, True): "....ooo..../.oooo#oooo./.o#oo#oo#o./.oo#ooo#oo./..ooooooo../.oo#o#o#oo./.o#oo#oo#o./.oooo#oooo./"
                  "....o#o..../....o#o..../....o#o..../...oo#oo.../...o###o.../..oo###oo../.oo#####oo./oo##ooo##oo/"
                  "o##oo#oo##o/ooooooooooo",
}
_IMPACT = "ooo.....ooo/o#oo...oo#o/oo#oo.oo#oo/.oo#ooo#oo./..oo#o#oo../...oo#oo.../..oo#o#oo../.oo#ooo#oo./oo#oo.oo#oo/" \
          "o#oo...oo#o/ooo.....ooo"
_OWN = "....#..../...###.../#########/#########/....#..../....#..../...###.../...###..."


class MapPages:
    """Mixed into `gns430_screen.Screen430`."""

    def _map_init(self) -> None:
        self.land = lm.LandMap()
        self._layer: pygame.Surface | None = None
        self._layer_key: tuple | None = None
        self._layer_names: list = []
        self._layer_shapes: list = []        # (name, projected points, filled) for the pointer
        self._held: tuple | None = None
        self._ground: tuple | None = None

    # -- once-a-second map movement ------------------------------------------------
    def _hold(self, page: str, now: float, centre, up: float, rng: float, moving: bool) -> tuple:
        """The middle and the top of the map as last updated: like the unit, it steps along once a second."""
        h = self._held
        if h is None or moving or h[0] != (page, rng) or not 0.0 <= now - h[1] < _HOLD_S \
                or great_circle_nm(h[2], centre) > rng * 0.05:
            self._held = h = ((page, rng), now, centre, up)
        return h[2], h[3]

    # -- the land --------------------------------------------------------------------
    @staticmethod
    def _projector(rect, centre, up: float, rng: float):
        """(lon list, lat list) -> pixels. Flat-earth close in; the true distance and bearing on the wide ranges."""
        k = rect.h / max(rng, 1e-6)
        cx, cy = rect.center
        lat0, lon0 = centre.lat, centre.lon
        su, cu = math.sin(math.radians(up)), math.cos(math.radians(up))
        if rng <= 200.0:
            ky = 60.0 * k
            kx = ky * math.cos(math.radians(lat0))
            ax, bx, ay, by = kx * cu, -ky * su, -kx * su, -ky * cu

            def flat(lons, lats):
                return [(cx + (x - lon0) * ax + (y - lat0) * bx, cy + (x - lon0) * ay + (y - lat0) * by)
                        for x, y in zip(lons, lats)]
            return flat
        s0, c0, radius = math.sin(math.radians(lat0)), math.cos(math.radians(lat0)), 3440.065 * k
        rad, sin, cos, atan2, sqrt = math.pi / 180.0, math.sin, math.cos, math.atan2, math.sqrt

        def far(lons, lats):
            out = []
            for x, y in zip(lons, lats):
                d, y = (x - lon0) * rad, y * rad
                sy, cy_, cd = sin(y), cos(y), cos(d)
                e, n = cy_ * sin(d), c0 * sy - s0 * cy_ * cd
                h = sqrt(e * e + n * n)
                f = radius * atan2(h, s0 * sy + c0 * cy_ * cd) / h if h > 1e-9 else 0.0
                e, n = e * f, n * f
                out.append((cx + e * cu - n * su, cy - e * su - n * cu))
            return out
        return far

    def _land_layer(self, g, rect, centre, up: float, rng: float, level: int, scale: float, plain: bool = False) -> None:
        """Draw the land under the rest of the map. It is kept as a picture until the map moves."""
        key = (tuple(rect), centre, round(up, 1), rng, scale, level, plain, tuple(g.map_values.values()), tuple(g.map_text.values()))
        if key != self._layer_key:
            self._layer_key = key
            self._layer = self._draw_land(g, rect, centre, up, rng, level, scale, plain)
        self.s.blit(self._layer, rect)

    def _draw_land(self, g, rect, centre, up: float, rng: float, level: int, scale: float, plain: bool = False) -> pygame.Surface:
        pic = pygame.Surface(rect.size)
        pic.fill(BLACK)
        self._layer_names, self._layer_shapes = names, shapes = [], []
        if not self.land or not g.map_values["land"] or rng < NO_LAND_NM * 0.999:
            return pic
        area = pygame.Rect(0, 0, *rect.size)
        proj = self._projector(area, centre, up, scale)
        reach = 0.5 * math.hypot(rect.w, rect.h) / rect.h * scale / 60.0            # degrees to the farthest corner
        wide = reach / max(0.1, math.cos(math.radians(min(80.0, abs(centre.lat) + reach))))
        shown = {k for k, row in _ROW.items() if g.map_shows(row, rng, level)}
        if g.map_values["water"] and g.map_shows("water", 0.0, level):    # the wide ranges keep the sea and the great lakes
            shown |= lm.AREAS
        if plain:                                         # the 530's Default NAV page: coasts, water and borders only
            shown &= lm.AREAS | {lm.RIVER, lm.STATE, lm.BORDER}
        towns = []
        double = rng <= _DOUBLE_NM * 1.001
        freeways = []
        for sh in self.land.shapes(centre.lon - wide, centre.lat - reach, centre.lon + wide, centre.lat + reach, rng):
            kind = sh.kind
            if kind not in shown:
                continue
            pts = proj(sh.lons, sh.lats)
            if kind in lm.CITIES:
                if area.collidepoint(pts[0]):
                    towns.append((kind, sh.name, pts[0]))
                continue
            xs, ys = [p[0] for p in pts], [p[1] for p in pts]
            x0, x1, y0, y1 = min(xs), max(xs), min(ys), max(ys)
            if x1 < 0 or y1 < 0 or x0 > area.w or y0 > area.h:
                continue
            if kind in lm.AREAS:
                color = LAKE if kind in (lm.OCEAN, lm.LAKE) else BLACK
                if x1 - x0 < 1 and y1 - y0 < 1:
                    pic.set_at((int(x0), int(y0)), color)
                    continue
                if len(pts) > 2:
                    pygame.draw.polygon(pic, color, pts)
                if kind == lm.LAKE and sh.name and not plain:
                    shapes.append((sh.name, pts, True))
                    if sh.name.endswith("RIVER"):         # the unit names lakes only; a river, under the pointer
                        continue
                    if min(x1 - x0, y1 - y0) >= _SMALL_AREA_PX or max(x1 - x0, y1 - y0) >= 3 * _SMALL_AREA_PX:
                        names.append(("water", sh.name, *self._middle(pts, area)))
                continue
            if sh.name:
                shapes.append((sh.name, pts, False))
            if kind == lm.RIVER:
                pygame.draw.lines(pic, LAKE, False, pts)
            elif kind == lm.STATE:
                self._dashes(pic, pts, WHITE, 3, 2)
            elif kind == lm.BORDER:
                self._dashes(pic, pts, WHITE, 5, 2)
            elif kind == lm.RAILROAD:
                pygame.draw.lines(pic, CYAN, False, pts)
                self._ties(pic, pts)
            elif kind == lm.FREEWAY and double:
                freeways.append(pts)
            else:
                pygame.draw.lines(pic, CYAN, False, pts)
            if rng <= _SHIELD_NM.get(kind, 0.0) and sh.name:
                at = self._on_line(pts, area)
                if at is not None:
                    names.append((kind, sh.name, *at))
        for pts in freeways:                              # two lines with black between, joined where roads meet
            pygame.draw.lines(pic, CYAN, False, pts, 3)
        for pts in freeways:
            pygame.draw.lines(pic, BLACK, False, pts, 1)
        for kind, name, (x, y) in towns:
            pygame.draw.rect(pic, CYAN, (round(x) - 1, round(y) - 1, 3, 3))
            pic.set_at((round(x), round(y)), LAKE)
            names.append((_ROW[kind], name, x, y))
            shapes.append((name, [(x, y)], False))
        return pic

    @staticmethod
    def _middle(pts, area) -> tuple[float, float]:
        inside = [p for p in pts if area.collidepoint(p)] or pts
        return sum(p[0] for p in inside) / len(inside), sum(p[1] for p in inside) / len(inside)

    @staticmethod
    def _on_line(pts, area):
        """The middle of the stretch of a road that is on the map, or None when that is short."""
        inside = [p for p in pts if area.collidepoint(p)]
        if len(inside) < 2 or math.dist(inside[0], inside[-1]) < 14:
            for a, b in zip(pts, pts[1:]):                # a straight road may have no corner on the map
                part = area.clipline(a, b)
                if part and math.dist(*part) >= 14:
                    return (part[0][0] + part[1][0]) / 2, (part[0][1] + part[1][1]) / 2
            return None
        return inside[len(inside) // 2]

    @staticmethod
    def _dashes(pic, pts, color, on: int, off: int) -> None:
        """A dashed line; the dashes run on over the corners."""
        area = pic.get_rect().inflate(8, 8)
        run, size = 0.0, on + off
        for a, b in zip(pts, pts[1:]):
            seg = math.dist(a, b)
            if not seg:
                continue
            part = area.clipline(a, b)
            if part:
                t = math.dist(a, part[0])
                end = t + math.dist(*part)
                ux, uy = (b[0] - a[0]) / seg, (b[1] - a[1]) / seg
                while t < end:
                    at = (run + t) % size
                    if at < on:
                        n = min(on - at, end - t)
                        pygame.draw.line(pic, color, (a[0] + ux * t, a[1] + uy * t),
                                         (a[0] + ux * max(t, t + n - 1), a[1] + uy * max(t, t + n - 1)))
                        t += n + off
                    else:
                        t += size - at
            run += seg

    @staticmethod
    def _ties(pic, pts, every: float = 34.0) -> None:
        """The small crosses along a railroad."""
        area, run = pic.get_rect(), every / 2
        for a, b in zip(pts, pts[1:]):
            seg = math.dist(a, b)
            while run < seg:
                x, y = round(a[0] + (b[0] - a[0]) * run / seg), round(a[1] + (b[1] - a[1]) * run / seg)
                if area.collidepoint(x, y):
                    pygame.draw.line(pic, CYAN, (x - 1, y - 1), (x + 1, y + 1))
                    pygame.draw.line(pic, CYAN, (x - 1, y + 1), (x + 1, y - 1))
                run += every
            run -= seg

    def _land_names(self, g, rect, taken: list) -> None:
        """Road shields and names, where the aviation data leaves room. The largest come first."""
        order = {"city_l": 0, lm.FREEWAY: 1, lm.NATIONAL_HWY: 2, "city_m": 3, "water": 4, "city_s": 5}
        used: dict = {}
        for kind, name, x, y in sorted(self._layer_names, key=lambda n: order[n[0]]):
            x, y = round(x) + rect.x, round(y) + rect.y
            if any(math.dist((x, y), p) < 60 for p in used.get(name, ())):
                continue
            if kind in (lm.FREEWAY, lm.NATIONAL_HWY):
                number = "".join(c for c in name.split("-", 1)[-1] if c.isdigit())[:3]
                if not number:
                    continue
                w = self.width("E", number) + 4
                r = pygame.Rect(x - w // 2, y - 6, w + 1, 13)
                if r.collidelist(taken) < 0 and rect.contains(r):
                    taken.append(r)
                    self._shield(r, number, kind == lm.FREEWAY)
                    used.setdefault(name, []).append((x, y))
                continue
            size = g.map_text[kind]
            if size != "None" and self._name(name, x, y, LAKE, taken, rect, font=_NAME_FONT[size], over=kind == "water"):
                used.setdefault(name, []).append((x, y))

    def _shield(self, r, number: str, interstate: bool) -> None:
        """An interstate's shield (white crown) or a US highway's (white edge), with its number."""
        s, w = self.s, r.w
        if interstate:
            pygame.draw.rect(s, CYAN, (r.x, r.y + 3, w, 8))
            pygame.draw.line(s, CYAN, (r.x + 1, r.y + 11), (r.right - 2, r.y + 11))
            pygame.draw.line(s, CYAN, (r.centerx - w // 4, r.y + 12), (r.centerx + w // 4, r.y + 12))
            pygame.draw.rect(s, WHITE, (r.x + 1, r.y + 2, w - 2, 2))
            for cx in (r.x + 2, r.centerx, r.right - 3):
                pygame.draw.line(s, WHITE, (cx - 1, r.y + 1), (cx + 1, r.y + 1))
                s.set_at((cx, r.y), CYAN)
            self.text("E", number, r.x + 2, r.y + 4, BLACK)
            return
        pygame.draw.rect(s, WHITE, (r.x, r.y + 1, w, 10))
        pygame.draw.rect(s, WHITE, (r.x + 2, r.y + 11, w - 4, 1))
        pygame.draw.rect(s, CYAN, (r.x + 1, r.y + 2, w - 2, 9))
        for cx in (r.x + 2, r.centerx, r.right - 3):
            s.set_at((cx, r.y + 1), CYAN)
            s.set_at((cx, r.y), WHITE)
        self.text("E", number, r.x + 2, r.y + 3, BLACK)

    def _land_under(self, at, rect) -> str:
        """The name of the town, lake, river or road the map pointer is on."""
        x, y = at[0] - rect.x, at[1] - rect.y
        for name, pts, filled in reversed(self._layer_shapes):
            if len(pts) == 1:
                if math.dist(pts[0], (x, y)) <= 4:
                    return name
            elif filled:
                hit = False
                for (ax, ay), (bx, by) in zip(pts, pts[1:] + pts[:1]):
                    if (ay > y) != (by > y) and x < (bx - ax) * (y - ay) / (by - ay) + ax:
                        hit = not hit
                if hit:
                    return name
            else:
                box = pygame.Rect(round(x) - 2, round(y) - 2, 5, 5)
                if any(box.clipline(a, b) for a, b in zip(pts, pts[1:])):
                    return name
        return ""

    def _north_arrow(self, x: int, y: int, up: float) -> None:
        a = math.radians(-up)
        turn = lambda p: (round(x + p[0] * math.cos(a) - p[1] * math.sin(a)),       # noqa: E731
                          round(y + p[0] * math.sin(a) + p[1] * math.cos(a)))
        pygame.draw.polygon(self.s, WHITE, [turn(p) for p in ((0, -12), (7, 8), (0, 4), (-7, 8))], 1)
        self.text("E", "N", x, y - 3, WHITE, "c")

    def _wind_arrow(self, x: int, y: int, up: float, wind_from: float, kt: float) -> None:
        """The wind vector: an arrow the way the wind blows, with its speed. (The guide has no picture of it.)"""
        a = math.radians(wind_from + 180.0 - up)
        turn = lambda p: (round(x + p[0] * math.cos(a) - p[1] * math.sin(a)),       # noqa: E731
                          round(y + p[0] * math.sin(a) + p[1] * math.cos(a)))
        pygame.draw.line(self.s, WHITE, turn((0, 9)), turn((0, -8)), 2)
        pygame.draw.lines(self.s, WHITE, False, [turn(p) for p in ((-5, -3), (0, -9), (5, -3))], 2)
        self.text("E", f"{kt:.0f}", x, y + 12, WHITE, "c")

    # -- Setup Map? ------------------------------------------------------------------
    def _map_setup(self, sc) -> None:
        """The right part of the Map page while the map is being set up (Figures 3-17 to 3-19)."""
        g, s, w = sc.gns, self.s, sc.gns.map_setup
        pygame.draw.rect(s, BLUE, (138, 0, 102, 119))
        pygame.draw.line(s, CYAN, (137, 0), (137, 118))
        self.label("MAP SETUP", 188, 0, WHITE, "c")
        self.label("GROUP", 173, 15, CYAN, "r")
        self.box(176, 10, 238, 25)
        self.field("B", w["group"], 180, 13, on=w["sel"] == 0, width=self.width("B", w["group"]) + 4)
        rows = g.variant.map_setup[w["group"]]
        if any(r[2] == "range" for r in rows):
            self.label("RNG", 193, 29, CYAN, "c")
        if any(r[4] is not None for r in rows):
            self.label("TEXT", 224, 29, CYAN, "c")
        self.box(176, 38, 238, 117)
        for i, (key, (top, low), kind, _, text, _) in enumerate(rows, 1):
            y = 18 + 21 * i
            self.label(top, 141, y)
            self.label(low, 172, y + 8, CYAN, "r")
            v = g.map_values[key]
            hot = w["sel"] == i and w["col"] == 0
            if kind == "range":
                self._setup_range(v, y + 3, hot)
            else:
                t = v if kind == "orientation" else "On" if v else "Off"
                self.field("B", t, 180, y + 3, on=hot, width=self.width("B", t) + 4)
            if text is not None:
                t = {"Small": "Sml"}.get(g.map_text[key], g.map_text[key])
                self.field("B", t, 213, y + 3, on=w["sel"] == i and w["col"] == 1, width=self.width("B", t) + 3)
        if w["list"] is not None:
            title, options, _ = g.map_setup_options()
            y0 = 17 if w["sel"] == 0 else 45 if len(options) <= 3 else 17
            self.menu(title, options, w["list"], x1=183, y0=y0, rows=5)

    def _setup_range(self, nm: float, y: int, hot: bool) -> None:
        text = range_text(nm)
        number, unit = (text[:-2], text[-2:]) if nm else (text, "")
        if hot and self.blink:
            pygame.draw.rect(self.s, GREEN, (178, y - 1, 31, 12))
        color = BLACK if hot and self.blink else GREEN
        thin = nm >= 1000                                 # four figures only fit in the small type
        x = self.text("E" if thin else "B", number, 201 if unit else 180, y + 2 * thin, color, "r" if unit else "l")
        if unit:
            self.unit(unit, x, y - 1, color)

    # -- TERRAIN (sec. 3.5 and 11) -----------------------------------------------------
    def _terrain_page(self, sc) -> None:
        g, s, t, own = sc.gns, self.s, sc.gns.terrain, sc.own
        rect = pygame.Rect(self.PANE, 0, self.SIZE[0] - self.PANE, self.FOOT)
        pygame.draw.rect(s, BLACK, rect)
        now = getattr(sc, "ident_t", 0.0) or 0.0
        pos, up = self._hold("TERRAIN", now, own.pos, getattr(own, "track_deg", 0.0), t.range_nm, False)
        cx, cy, radius = self.TERRAIN[0 if t.wide else 1]
        k = radius / t.range_nm
        s.set_clip(rect)
        if t.available:
            self._draw_ground(t, rect, pos, up, k, cx, cy)

        def proj(p):
            d = great_circle_nm(pos, p) * k
            a = math.radians(initial_bearing(pos, p) - up) if d else 0.0
            return round(cx + d * math.sin(a)), round(cy - d * math.cos(a))
        if t.available:
            if t.range_nm <= tr.OBSTACLE_RANGE_NM * 1.001:
                for o in sorted(t.obstacles.near(pos, rect.w / k), key=lambda o: o.msl_ft):
                    x, y = proj(o.pos)
                    level = tr.severity(o.msl_ft, t.alt_ft)
                    if level and rect.collidepoint(x, y):
                        art = _OBSTACLE[o.agl_ft >= 1000.0, o.lighted]
                        self._edged(art, x - art.index("/") // 2, y - art.count("/"), RED if level == 2 else YELLOW)
        if t.aviation:
            self._terrain_plan(sc, proj, rect, t)
        self._compass(sc, cx, cy, radius, up, t.wide)
        for p in t.alert.points if t.alert is not None and t.available else ():
            x, y = proj(p)
            self._edged(_IMPACT, x - 5, y - 5, RED)
        self._edged("ooooooooooo/" + "/".join(f"o{r}o" for r in _OWN.replace(".", "o").split("/")) + "/ooooooooooo", cx - 5, cy - 5,
                    CYAN, clear=True)
        s.set_clip(None)
        self._terrain_corner(t)
        x, y = self.TERRAIN[2 if t.wide else 3]
        text = range_text(t.range_nm)[:-2]
        pygame.draw.rect(s, BLACK, (x - 1, y - 1, self.width("S", text) + 9, 10))
        color = CYAN if t.wide else WHITE
        self.unit("NM", self.text("S", text, x, y, color), y, color)
        if t.failed or not t.available:
            words = ("TERRAIN", "HAS FAILED") if t.failed else ("TERRAIN", "NOT AVAILABLE")
            for i, line in enumerate(words):
                self.text("C", line, self.MID, self.FOOT // 2 - 17 + 16 * i, YELLOW, "c")

    _GPS_G = ("..#....../.#..###../#..#...#./#..#...../#..#.###./#..#...#./.#..###../..#......", "#./.#/.#/.#/.#/.#/#.")

    def _terrain_corner(self, t) -> None:
        self._backed("TERRAIN", 56, 1, CYAN)
        self._backed("TRK", 157, 1, CYAN)
        w = self.width("B", f"{round(t.alt_ft / 20.0) * 20:d}") + 11
        pygame.draw.rect(self.s, BLACK, (240 - max(w, 40), 0, max(w, 40), 22))
        self.text("S", "MSL", 206, 1, CYAN)
        self.s.blit(self._bitmap(self._GPS_G[0], CYAN), (229, 1))
        self.s.blit(self._bitmap(self._GPS_G[1], CYAN), (237, 1))
        self.value(f"{round(t.alt_ft / 20.0) * 20:d}", "ft", 233, 10, font="B")

    def _draw_ground(self, t, rect, pos, up: float, k: float, cx: int, cy: int) -> None:
        """The colored cells: a picture with one pixel a cell, scaled and turned under the page."""
        reach = math.hypot(max(cx - rect.x, rect.right - cx), max(cy - rect.y, rect.bottom - cy)) / k        # nm
        key = (pos, round(up, 1), k, cy, round(t.alt_ft / 20.0))
        if self._ground is None or self._ground[0] != key:
            n = tr.CELLS
            dlat = reach / 60.0
            coslat = max(0.1, math.cos(math.radians(pos.lat)))
            half_r, half_c = math.ceil(dlat * n) + 1, math.ceil(dlat / coslat * n) + 1
            r0, c0 = math.floor(pos.lat * n) - half_r, math.floor(pos.lon * n) - half_c
            size = (2 * half_c + 1, 2 * half_r + 1)
            cells = pygame.Surface(size, 0, 8)
            cells.set_palette([BLACK, YELLOW, RED] + [BLACK] * 253)
            table = tr.color_table(t.alt_ft)
            for lat in range(r0 // n, (r0 + size[1] - 1) // n + 1):
                for lon in range(c0 // n, (c0 + size[0] - 1) // n + 1):
                    tile = self._colored(t, lat, lon, table, key[-1])
                    if tile is not None:
                        cells.blit(tile, (lon * n - c0, size[1] - 1 - ((lat + 1) * n - 1 - r0)))
            # scale to pixels with the aircraft in the exact middle, then turn
            px, py = 60.0 / n * coslat * k, 60.0 / n * k
            fx, fy = pos.lon * n - c0, size[1] - (pos.lat * n - r0)                     # the aircraft in cells, from the top left
            r = math.ceil(reach * k) + 2
            view = pygame.Surface((2 * r, 2 * r))
            view.fill(BLACK)
            x0, y0 = max(0, math.floor(fx - r / px)), max(0, math.floor(fy - r / py))
            x1, y1 = min(size[0], math.ceil(fx + r / px)), min(size[1], math.ceil(fy + r / py))
            part = cells.subsurface((x0, y0, x1 - x0, y1 - y0)).convert(view)
            big = pygame.transform.scale(part, (max(1, round((x1 - x0) * px)), max(1, round((y1 - y0) * py))))
            view.blit(big, (round(r + (x0 - fx) * px), round(r + (y0 - fy) * py)))
            self._ground = (key, pygame.transform.rotate(view, up) if up else view)
        pic = self._ground[1]
        self.s.blit(pic, (cx - pic.get_width() // 2, cy - pic.get_height() // 2))

    _tiles: dict = {}

    def _colored(self, t, lat: int, lon: int, table: list, alt_step: int):
        key = (lat, lon)
        got = self._tiles.get(key)
        if got is None or got[0] != alt_step:
            cells = t.grid.tile(lat, lon)
            pic = None
            if cells is not None:
                n = tr.CELLS
                last = len(table)
                raw = bytes([table[v] if v < last else 0 for v in cells])
                pic = pygame.image.frombuffer(b"".join(raw[i * n:(i + 1) * n] for i in range(n - 1, -1, -1)), (n, n), "P")
                pic.set_palette([BLACK, YELLOW, RED] + [BLACK] * 253)
            if len(self._tiles) > 60:
                self._tiles.clear()
            self._tiles[key] = got = (alt_step, pic)
        return got[1]

    def _edged(self, art: str, x: int, y: int, color, *, clear: bool = False) -> None:
        """Art with a black edge: "o" is black, "#" the color. ``clear``: only the pixels next to the color are edged."""
        if clear:
            rows = art.split("/")
            solid = {(i, j) for j, r in enumerate(rows) for i, c in enumerate(r) if c == "#"}
            art = "/".join("".join("#" if (i, j) in solid else "o" if any(
                (i + a, j + b) in solid for a in (-1, 0, 1) for b in (-1, 0, 1)) else "." for i in range(len(r)))
                for j, r in enumerate(rows))
        self.s.blit(self._bitmap(art.replace("#", ".").replace("o", "#"), BLACK), (x, y))
        self.s.blit(self._bitmap(art, color), (x, y))

    def _backed(self, text: str, x: int, y: int, color, align: str = "l") -> None:
        w = self.width("S", text)
        x0 = x - (w // 2 if align == "c" else 0)
        pygame.draw.rect(self.s, BLACK, (x0 - 1, y - 1, w + 2, 9))
        self.text("S", text, x0, y, color)

    def _compass(self, sc, cx: int, cy: int, radius: int, up: float, wide: bool) -> None:
        """The range ring with a tick each 10 degrees and the headings, magnetic, inside it."""
        s = self.s
        at = lambda deg, r: (cx + r * math.sin(math.radians(deg)), cy - r * math.cos(math.radians(deg)))      # noqa: E731
        span = 180 if wide else 60
        ring = [at(a, radius) for a in range(-span, span + 1, 3)]
        if not wide:
            ring = [(cx, cy), *ring, (cx, cy)]
        top = norm360(up - sc.magvar)
        ticks = []
        for h in range(0, 360, 10):
            rel = (h - top + 180.0) % 360.0 - 180.0
            if abs(rel) <= span:
                ticks.append((h, rel, at(rel, radius), at(rel, radius - (5 if h % 30 == 0 else 3))))
        for color, width in ((BLACK, 3), (CYAN, 1)):
            pygame.draw.lines(s, color, False, ring, width)
            for _, _, a, b in ticks:
                pygame.draw.line(s, color, a, b, width)
        for h, rel, _, _ in ticks:
            if h % 30 == 0:
                x, y = at(rel, radius - 11)
                if self.PANE + 5 < x < self.SIZE[0] - 6:
                    name = {0: "N", 90: "E", 180: "S", 270: "W"}.get(h)
                    if name:
                        w = self.width(self.LETTERS, name)
                        pygame.draw.rect(s, BLACK, (round(x) - w // 2 - 1, round(y) - 6, w + 2, 12))
                        self.text(self.LETTERS, name, round(x), round(y) - 5, CYAN, "c")
                    else:
                        self._backed(str(h // 10), round(x), round(y) - 3, CYAN, "c")

    def _terrain_plan(self, sc, proj, rect, t) -> None:
        """The aviation data on the TERRAIN page: the plan's legs, airports and navaids."""
        g, s = sc.gns, self.s
        wps = g.fpl.waypoints
        active = g.fpl.active if g.dto is None else -1
        for i in range(1, len(wps)):
            hot = i == active and getattr(sc.nav, "valid", False)
            pygame.draw.line(s, MAGENTA if hot else WHITE, proj(wps[i - 1].pos), proj(wps[i].pos), 2)
        if g.dto is not None:
            pygame.draw.line(s, MAGENTA, proj(g.dto.origin), proj(g.dto.target.pos), 2)
        taken: list = []
        for ent, kind in reversed(self._nearby(sc, sc.own.pos, t.range_nm * (2.0 if t.wide else 1.6), fields=False)):
            x, y = proj(ent.pos)
            if not rect.collidepoint(x, y):
                continue
            if kind in ("ndb", "vor"):
                self.icon("ndb" if kind == "ndb" else self._vor_icon(ent), x - 4, y - 4, MAGENTA if kind == "ndb" else CYAN)
            else:
                self._airport_icon(ent, x, y)
            self._name(ent.ident, x, y, WHITE, taken, rect, backed=True)

    def _terrain_popup(self, alert) -> None:
        """The alert window (Figures 11-3 and 11-4); a caution flashes."""
        self.window(58, 17, 236, 97)
        self.label("TERRAIN ALERT", 147, 25, WHITE, "c")
        on = self.blink or not alert.caution
        self.box(67, 36, 227, 59, YELLOW if on else BLACK)
        self.text("C", alert.text, 147, 41, BLACK if on else YELLOW, "c")
        for y, key, what in ((66, "ENT", "TERR PAGE"), (80, "CLR", "PREV PAGE")):
            self.label("PRESS", 79, y + 2)
            pygame.draw.rect(self.s, CYAN, (117, y, 24, 11), 1)
            self.label(key, 119, y + 2)
            self.label(f"- {what}", 146, y + 2)

    def _terrain_versions(self, sc) -> None:
        t = sc.gns.terrain
        self.title("TERRAIN DATABASE VERSIONS")
        self.box(59, 11, 237, 114)
        rows = (("US Terrain Database", "USGS 100 M GRID" if not t.failed else "NOT FOUND", ""),
                ("US Obstacle Database", "FAA DOF" if t.obstacles else "NOT LOADED", t.obstacles.effective))
        for i, (name, source, eff) in enumerate(rows):
            y = 15 + 35 * i
            self.text("B", name, 61, y)
            self.label("SOURCE", 62, y + 14)
            self.label(source, 108, y + 14, GREEN)
            if eff:
                self.label("EFF", 62, y + 24)
                self.label(eff, 88, y + 24, GREEN)
            if i == 0:
                pygame.draw.line(self.s, CYAN, (62, y + 31), (234, y + 31))
