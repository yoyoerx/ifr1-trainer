"""photo_panel.py - the photorealistic N7153W (Piper Cherokee) panel.

``--layout n7153w``. A straightened photo of the real panel is the background;
every moving part (needles, cards, radio displays) is drawn over it in the
place it has in the photo. All geometry is in *master* pixels, the 3168x1344
frame the photo was straightened into, and scaled once to the window.

Art is looked up in ``data/panels/n7153w/`` first (gitignored, local), then
``assets/panels/n7153w/``:

    panel.png / panel.jpg       the whole panel, 3168x1344 or any size of the same shape
    dial-<name>.png             optional sharper faces without needles, 350x350 master px
                                (airspeed, altimeter, tachometer, egt, clock)
    dial-hobbs.png              optional hour meter with an empty counter window, 300x300
    button-<word>.png           optional TAXI / TAKEOFF / LAND button: blank, taxi, takeoff, land (196x90 master px)
    digits.png                  optional digits for the hour meters' drums (see DIGIT_SHEET)

Nothing is required: without art the panel is drawn plain, with the same
instruments in the same places.

The fuel gauges follow ``fuel.py``. The engine gauges are set dressing. The trainer has no engine model, so
the tachometer follows airspeed and climb, and the rest sit at normal readings.
"""

from __future__ import annotations

import math
import time
from pathlib import Path

import pygame

from fuel import TANK_GAL
from navmath import norm360

MASTER_W, MASTER_H = 3168, 1344
_ROOT = Path(__file__).resolve().parent
ART_DIRS = (_ROOT / "data" / "panels" / "n7153w", _ROOT / "assets" / "panels" / "n7153w")

# name: (centre x, centre y, visible face radius), measured off the straightened photo
DIALS = {
    "airspeed": (507, 427, 130), "attitude": (962, 427, 133), "heading": (1436, 440, 141),
    "altimeter": (503, 792, 133), "clock": (1001, 877, 89), "nav": (1455, 899, 141),
    "vsi": (177, 979, 133), "turn": (507, 1169, 137),
    "egt": (2595, 418, 102), "tachometer": (2948, 418, 141),
}
# where each optional dial close-up was cut from the master frame: (left, top), 350 px square
FACE_ORIGIN = {"airspeed": (315, 255), "altimeter": (322, 622), "tachometer": (2779, 240),
               "egt": (2420, 235), "clock": (870, 755)}
FACE_SIZE = {"clock": 260}
# where the needle turns on each close-up. The photo looks at the dials from the
# right, so this is not quite the middle of the opening.
PIVOTS = {"airspeed": (507, 422), "altimeter": (526, 785), "tachometer": (2931, 427),
          "egt": (2592, 463), "clock": (1011, 865)}
SCREENS = {"gns": (1876, 375, 345, 194), "com2": (1754, 645, 277, 30), "xpdr": (1890, 782, 338, 80)}
MARKERS = {"inner": (1728, 213, 27, 27), "outer": (1755, 213, 28, 27), "middle": (1783, 213, 27, 27)}
COMPASS = (88, 517, 134, 100)
# The edge-meter strips: (rect, gauges). A gauge is (legend, middle as a fraction of the strip,
# half-width of its scale in px, dots 0..1, numbers under some of them, pointer 0..1, coloured bands),
# from the uncovered part of the original photo.
_FUEL = (0, .25, .5, .75, 1), {0: "E", .5: "1/2", 1: "25"}
STRIPS = {
    "fuel": ((2529, 668, 482, 72), (("FUEL - GAL", .125, 36, *_FUEL, .70, ()),
                                    ("FUEL PRESS", .494, 40, (0, .32, .64, 1), {0: "0", .32: "5", .64: "10", 1: "15"}, .27,
                                     ((-.09, -.03, "r"), (0, .40, "g"), (.41, .48, "r"))),
                                    ("FUEL - GAL", .859, 36, *_FUEL, .62, ()))),
    "oil": ((2529, 847, 482, 66), (("OIL PRESS", .125, 38, (0, .5, 1), {0: "0", .5: "50", 1: "100"}, .72,
                                    ((.27, .5, "y"), (.5, .88, "g"), (.88, .95, "r"))),
                                   ("GEN AMPS", .494, 27, (0, .5, 1), {0: "0", .5: "20", 1: "40"}, .3, ()),
                                   ("OIL TEMP", .859, 38, (0, .5, 1), {0: "60", .5: "200", 1: "260"}, .45,
                                    ((0, .08, "y"), (.08, .9, "g"), (.9, .97, "r"))))),
}
_STRIP_DIVIDERS = (.303, .683)
# knobs that stick out over a dial: repainted from the photo after the dial
KNOBS = ((569, 550, 31), (931, 560, 38))
# circuit breakers (centre): the alternator's output (60 amps) and field (5), and the transponder's and the GNS's (5 each)
BREAKERS = {"gen": (759, 1174), "amp": (843, 1174), "xpdr": (2111, 1270), "gns": (2187, 1274)}
_BREAKER_CAP = (0, 9, 17)              # its push button: offset from the centre, radius
# the toggle switches under the timers: collar centre, the lever's pivot height, its outline in the photo, where all three are off (down)
TOGGLES = {
    "avionics1": ((1818, 1267), 1270, ((1803, 1262), (1828, 1262), (1826, 1300), (1821, 1323), (1813, 1332), (1801, 1332), (1794, 1323), (1797, 1295))),
    "avionics2": ((1890, 1267), 1267, ((1877, 1261), (1898, 1261), (1901, 1300), (1902, 1315), (1894, 1322), (1884, 1322), (1878, 1314), (1879, 1300))),
    "pitot_heat": ((1963, 1268), 1272, ((1955, 1267), (1971, 1267), (1975, 1300), (1977, 1315), (1970, 1326), (1960, 1326), (1954, 1318), (1954, 1300))),
}
_COLLAR_R = 32
BUTTON = (2886, 1218, 196, 90)         # the simulator-action button, only drawn when linked to one
ZOOM = (2376, 600, 780, 732)          # the enlarged GNS screen, over the engine gauges

PAINT = (226, 226, 212)
FACE = (17, 18, 19)
GREEN, YELLOW, RED = (30, 128, 60), (222, 176, 24), (196, 36, 30)
TACH_ARCS = ((800, 2050, GREEN), (2050, 2350, YELLOW), (2350, 2700, GREEN))   # N7153W's, plus a red line at 2700
TACH_RIM = (2946, 417)                                     # middle of the face in the close-up; the hub is off to one side
TACH_HOURS, HOBBS_HOURS = 2706.22, 876.1                  # what the photo shows
LIME, ORANGE = (214, 232, 40), (236, 92, 24)
_SS = 2                               # moving parts are drawn at 2x and smoothed down

# airspeed dial, mph -> degrees clockwise from the top, read off the photo
_ASI = ((0, 0), (40, 20.7), (50, 34.8), (60, 52.4), (70, 69.5), (80, 88.6), (90, 109.4), (100, 130.9), (110, 158.6),
        (120, 184.4), (130, 209.7), (140, 234.4), (150, 259.8), (160, 288.3), (170, 314.5), (180, 337.9))
# the tachometer close-up's own marks, seen at that angle (rpm -> degrees)
_TACH_ART = ((0, 226.4), (500, 260.3), (1000, 299.6), (1500, 340.3), (2000, 19.9 + 360), (2500, 58.0 + 360),
             (3000, 97.5 + 360), (3500, 138.6 + 360))
# the true-airspeed ring: its two windows on the airspeed dial, as (degrees, inner radius,
# outer radius) about the needle's hub in master px, traced from the close-up
TAS_WINDOW = ((163, 104, 134), (180, 104.5, 134), (197, 104, 132), (209, 103.5, 130), (225, 101, 127), (245.5, 97.5, 122.5))
ALT_WINDOW = ((-17.5, 106, 122), (0, 107, 128), (20, 107, 122))
_TEMP_DEG = -0.52                     # the printed -30..30 C scale under the top window, dial degrees per degree C
# the hour meters' number drums, master px: (centre x, centre y, width, height)
TACH_DRUMS = ((2873, 462.2, 22, 24), (2897.7, 462.3, 24, 24), (2922.7, 462.5, 23.5, 24), (2947.2, 462.8, 23, 24),
              (2971.4, 463.2, 21.5, 24), (2994.3, 463.6, 22, 24))
HOBBS_TILE = (2448, 1044, 300)        # optional dial-hobbs.png, its counter window empty: (left, top, size)
HOBBS_WINDOW = (2566, 1203.3, 77, 16.6, 3.1)         # centre, width, height, degrees it leans clockwise
HOBBS_DRUMS = tuple((8.1 + 15.2 * i, 8.3, 13.8, 14.4) for i in range(5))         # inside the window
# digits.png: a 1920x1080 sheet (any size) of boxes with 0 to 9 across, each box evenly lit. The rows are
# Hobbs hours, Hobbs tenths, tach hours, tach last two drums. A box repeats every 192x270, is 172x250 and starts
# at 10, 10; its digit is 152 high.
DIGIT_SHEET = (1920, 1080)
HOBBS_ROWS, TACH_ROWS = (0, 1), (3, 2)               # (black drums, light drums)
_VSI = ((0, 0), (500, 55), (1000, 105), (1500, 146), (2000, 172))
# altimeter close-up, the same way (digit on the dial -> degrees)
_ALT_ART = tuple((d, d * 36 + e) for d, e in enumerate((-2, -.5, 0, 2, -1, -2.6, -2, -1, 0, -.5, -2)))
KT_TO_MPH = 1.15078


def panel_size(desktop: tuple[int, int] | None) -> tuple[int, int]:
    """The largest window of the panel's shape that fits the desktop."""
    dw, dh = desktop if desktop and min(desktop) >= 600 else (1720, 1000)
    w = min(dw - 40, int((dh - 90) * MASTER_W / MASTER_H), MASTER_W)
    return w, round(w * MASTER_H / MASTER_W)


def _interp(table, x: float) -> float:
    x = max(table[0][0], min(table[-1][0], x))
    for (x0, y0), (x1, y1) in zip(table, table[1:]):
        if x <= x1:
            return y0 + (y1 - y0) * (x - x0) / (x1 - x0)
    return table[-1][1]


def asi_angle(ias_kt: float) -> float:
    return _interp(_ASI, ias_kt * KT_TO_MPH)


def tach_angle(rpm: float) -> float:
    return 215.6 + max(0.0, min(3500.0, rpm)) * 288.4 / 3500.0


def vsi_angle(fpm: float) -> float:
    return 270.0 + math.copysign(_interp(_VSI, abs(fpm)), fpm)


def alt_angles(ft: float) -> tuple[float, float, float]:
    """(hundreds, thousands, ten-thousands) hand angles."""
    return ft % 1000 * 0.36, ft % 10000 * 0.036, ft % 100000 * 0.0036


def rpm_estimate(ias_kt: float, vs_fpm: float, *, windmilling: bool = False) -> float:
    """A believable tachometer reading where `performance` does not apply: an X-Plane feed, or a faster airplane."""
    if windmilling:                            # the airflow turns the propeller
        return ias_kt * 12.5
    if ias_kt < 5:
        return 800.0
    return max(1000.0, min(2650.0, 2430 + (ias_kt - 105) * 11 + max(-600.0, min(600.0, vs_fpm)) * 0.5))


def true_airspeed_factor(pressure_alt_ft: float, oat_c: float) -> float:
    """TAS / IAS for a pressure altitude and outside air temperature."""
    delta = (1.0 - 6.8756e-6 * pressure_alt_ft) ** 5.2559
    return math.sqrt((oat_c + 273.15) / 288.15 / delta)


def tas_ring_temp(factor: float, pressure_alt_ft: float) -> float:
    """The temperature (C) an altitude mark sits over with the ring set to ``factor``."""
    return factor ** 2 * 288.15 * (1.0 - 6.8756e-6 * pressure_alt_ft) ** 5.2559 - 273.15


def drum_positions(units: float, n: int, *, rolling: bool) -> list[float]:
    """Where each of ``n`` number drums stands, left to right, for a count of
    ``units`` of the last one: 3.5 is halfway from 3 to 4. The last drum turns
    steadily (``rolling``) or steps; each other one turns with the last tenth
    of the drum to its right, as the pin between them makes it."""
    last = units % 10 if rolling else math.floor(units) % 10 + max(0.0, units % 1 - .95) * 20
    out = [last]
    for i in range(1, n):
        out.append(math.floor(units / 10 ** i) % 10 + max(0.0, out[-1] - 9.0))
    return out[::-1]


# 5 x 7 dot-matrix characters, a row per number, for the SL 40
_DOTS = {
    "0": (14, 17, 19, 21, 25, 17, 14), "1": (4, 12, 4, 4, 4, 4, 14), "2": (14, 17, 1, 2, 4, 8, 31),
    "3": (31, 2, 4, 2, 1, 17, 14), "4": (2, 6, 10, 18, 31, 2, 2), "5": (31, 16, 30, 1, 1, 17, 14),
    "6": (6, 8, 16, 30, 17, 17, 14), "7": (31, 1, 2, 4, 8, 8, 8), "8": (14, 17, 17, 14, 17, 17, 14),
    "9": (14, 17, 17, 15, 1, 2, 12), ".": (0, 0, 0, 0, 0, 12, 12), "s": (0, 0, 14, 16, 14, 1, 30),
}


_SL40_CELL = .0523           # a character's share of the window's width


def sl40_line(active_mhz: float, standby_mhz: float) -> str:
    """What the SL 40 shows: the active frequency, "s" and the standby, two decimals each."""
    a, b = (f"{round(m * 1000) // 10 / 100:.2f}" for m in (active_mhz, standby_mhz))
    return f"{a} s{b}"


def _find_art(stem: str, dirs) -> pygame.Surface | None:
    for d in dirs:
        for ext in (".png", ".jpg", ".jpeg", ".webp"):
            p = Path(d) / (stem + ext)
            if p.is_file():
                try:
                    img = pygame.image.load(str(p))
                    if img.get_bitsize() in (24, 32):
                        return img
                    flat = pygame.Surface(img.get_size(), pygame.SRCALPHA)     # smoothscale needs true colour
                    flat.blit(img, (0, 0))
                    return flat
                except pygame.error as exc:
                    print(f"note: could not read {p} ({exc})")
    return None


class PhotoPanel:
    """Everything needed to draw the panel at one window size."""

    def __init__(self, size: tuple[int, int], font_dir: Path, art_dirs=None):
        pygame.font.init()
        art_dirs = ART_DIRS if art_dirs is None else art_dirs
        self.w, self.h = size
        self.k = self.w / MASTER_W                     # master px -> window px
        self._font_dir = font_dir
        self._fonts: dict = {}
        self._masks: dict = {}
        self._cards: dict = {}
        art = _find_art("panel", art_dirs)
        self.has_art = art is not None
        self.bg = pygame.Surface(size)
        if art is not None:
            self.bg.blit(pygame.transform.smoothscale(art, size), (0, 0))
            self._levers_up = {n: self._lever_up(art, *t) for n, t in TOGGLES.items()}
        else:
            self._levers_up = {}
            self._plain_background()
        self._hobbs = self._tach_face = None           # the same for the hour meters
        self._digits = _find_art("digits", art_dirs)
        self._digit_cache: dict = {}
        self._button_art = {n: _find_art(f"button-{n}", art_dirs) for n in ("blank", "taxi", "takeoff", "land")}
        self._buttons: dict = {}
        tile = _find_art("dial-hobbs", art_dirs)
        if tile is not None:
            q = self.rect((*HOBBS_TILE[:2], HOBBS_TILE[2], HOBBS_TILE[2]))
            self.bg.blit(pygame.transform.smoothscale(tile, q.size), q)
        else:                                          # cover the photo's own digits
            self.bg.fill((25, 26, 27), self.rect((2523, 1194, 82, 19)))
        self._asi_ring = None                          # (ring setting, airspeed face drawn with it)
        self._pivots: dict = {}                        # dial -> needle centre on a close-up, 2x px
        self._statics = {n: self._static(n, art_dirs) for n in DIALS}
        if "airspeed" in self._pivots:                 # the photo's own altitude ring, showing past the dial's edge
            at = (PIVOTS["airspeed"][0] * self.k, PIVOTS["airspeed"][1] * self.k)
            for i in range(10):                        # carries the window on into the bezel's shadow
                rim = [(a, 122 + i * 1.2, 124 + i * 1.2) for a in range(-19, 21)]
                pygame.draw.polygon(self.bg, tuple(round(c - 9 * i) for c in (118, 119, 117)), self._window(at, rim, self.k))
        self._attitude_ball = self._ball()
        self._paint_strips()
        self._knobs = [self._cut_knob(*kn) for kn in KNOBS] if self.has_art else []

    # -- helpers ----------------------------------------------------------
    def rect(self, r) -> pygame.Rect:
        x, y, w, h = r
        return pygame.Rect(round(x * self.k), round(y * self.k), round(w * self.k), round(h * self.k))

    def font(self, px: float, name: str = "B612-Bold.ttf"):
        key = (name, max(5, round(px)))
        if key not in self._fonts:
            path = self._font_dir / name
            self._fonts[key] = (pygame.font.Font(str(path), key[1]) if path.is_file()
                                else pygame.font.SysFont("arial", key[1], bold=True))
        return self._fonts[key]

    def text(self, surf, s, x, y, px, color=PAINT, *, rot=0.0, font="B612-Bold.ttf"):
        img = self.font(px, font).render(str(s), True, color)
        if rot:
            img = pygame.transform.rotozoom(img, rot, 1.0)
        surf.blit(img, img.get_rect(center=(x, y)))

    def _r(self, name) -> int:
        """Dial radius in supersampled pixels."""
        return max(8, round(DIALS[name][2] * self.k * _SS))

    @staticmethod
    def _pt(c, r, deg, at=None):
        a = math.radians(deg)
        x, y = at or (c, c)
        return x + r * math.sin(a), y - r * math.cos(a)

    def _tick(self, s, c, r0, r1, deg, w, color=PAINT, at=None):
        a = math.radians(deg)
        nx, ny = math.cos(a) * w / 2, math.sin(a) * w / 2
        (x0, y0), (x1, y1) = self._pt(c, r0, deg, at), self._pt(c, r1, deg, at)
        pygame.draw.polygon(s, color, [(x0 - nx, y0 - ny), (x0 + nx, y0 + ny), (x1 + nx, y1 + ny), (x1 - nx, y1 - ny)])

    def _arc(self, s, c, r0, r1, d0, d1, color, at=None):
        n = max(2, int(abs(d1 - d0) / 2))
        ds = [d0 + (d1 - d0) * i / n for i in range(n + 1)]
        pygame.draw.polygon(s, color, [self._pt(c, r1, d, at) for d in ds] + [self._pt(c, r0, d, at) for d in reversed(ds)])

    def _hand(self, s, c, deg, length, w, color=PAINT, back=0.2, tip=0.12, at=None):
        """A tapered hand with a soft shadow, turning about ``at`` (default: the middle)."""
        def shape(ox, oy):
            a = math.radians(deg)
            ux, uy, vx, vy = math.sin(a), -math.cos(a), math.cos(a), math.sin(a)
            x0, y0 = at or (c, c)
            return [(x0 + ox + ux * f + vx * g, y0 + oy + uy * f + vy * g) for f, g in
                    ((-length * back, -w * .35), (length * (1 - tip), -w / 2), (length, 0),
                     (length * (1 - tip), w / 2), (-length * back, w * .35))]
        off = max(1, w * 0.5)
        sh = pygame.Surface(s.get_size(), pygame.SRCALPHA)
        pygame.draw.polygon(sh, (0, 0, 0, 110), shape(off, off * 1.4))
        s.blit(sh, (0, 0))
        pygame.draw.polygon(s, color, shape(0, 0))

    def _mask(self, r):
        if r not in self._masks:
            m = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
            pygame.draw.circle(m, (255, 255, 255, 255), (r, r), r)
            self._masks[r] = m
        return self._masks[r]

    def _glass(self, r):
        """Bezel shadow round the rim and a faint sky reflection."""
        key = ("glass", r)
        if key not in self._cards:
            g = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
            n = max(4, r // 7)
            for i in range(n):
                pygame.draw.circle(g, (0, 0, 0, int(165 * (1 - i / n) ** 2)), (r, r), r - i, 2)
            hi = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
            for i in range(14):
                q = pygame.Rect(0, 0, int(r * (1.5 - i * .06)), int(r * (.75 - i * .035)))
                q.center = (int(r * .86), int(r * .46))
                e = pygame.Surface(q.size, pygame.SRCALPHA)
                pygame.draw.ellipse(e, (190, 210, 235, 2), e.get_rect())
                hi.blit(e, q)
            g.blit(hi, (0, 0))
            g.blit(self._mask(r), (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
            self._cards[key] = g
        return self._cards[key]

    def _put(self, dst, name, s, *, glass=True):
        """Finish a supersampled dial: glass, round mask, scale down, place."""
        r = s.get_width() // 2
        if glass:
            s.blit(self._glass(r), (0, 0))
        s.blit(self._mask(r), (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        x, y, mr = DIALS[name]
        d = max(4, round(2 * mr * self.k))
        dst.blit(pygame.transform.smoothscale(s, (d, d)), (round((x - mr) * self.k), round((y - mr) * self.k)))

    # -- background -------------------------------------------------------
    def _plain_background(self):
        k = self.k
        self.bg.fill((44, 50, 56))
        pygame.draw.rect(self.bg, (24, 26, 28), (0, 0, self.w, round(70 * k)))
        pygame.draw.rect(self.bg, (20, 22, 24), self.rect((0, 1096, 1690, 248)))
        pygame.draw.rect(self.bg, (14, 15, 16), self.rect((1690, 160, 680, 1184)))
        for name, (x, y, r) in DIALS.items():
            pygame.draw.circle(self.bg, (10, 11, 12), (round(x * k), round(y * k)), round((r + 22) * k))
            pygame.draw.circle(self.bg, (70, 76, 82), (round(x * k), round(y * k)), round((r + 22) * k), 1)
        for label, r in (("GMA 340", (1720, 192, 636, 138)), ("GNS 430", (1720, 344, 636, 270)),
                         ("SL 40", (1720, 624, 636, 130)), ("GTX 330", (1720, 760, 636, 166))):
            q = self.rect(r)
            pygame.draw.rect(self.bg, (30, 32, 34), q, border_radius=4)
            pygame.draw.rect(self.bg, (72, 76, 80), q, 1, border_radius=4)
            self.text(self.bg, label, q.right - 40 * k, q.y + 14 * k, 15 * k)
        for r in (COMPASS, *(s[0] for s in STRIPS.values())):
            pygame.draw.rect(self.bg, (8, 9, 10), self.rect(r).inflate(8, 8), border_radius=6)
        plate = self.rect((1090, 192, 144, 56))
        pygame.draw.rect(self.bg, (14, 14, 14), plate)
        self.text(self.bg, "N7153W", *plate.center, 34 * k)

    def _cut_knob(self, x, y, r):
        k, q = self.k, max(3, round(r * self.k))
        cut = pygame.Surface((2 * q, 2 * q), pygame.SRCALPHA)
        cut.blit(self.bg, (0, 0), pygame.Rect(round(x * k) - q, round(y * k) - q, 2 * q, 2 * q))
        cut.blit(self._mask(q), (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        return cut, (round(x * k) - q, round(y * k) - q)

    def _paint_strips(self):
        """Both edge-meter strips, painted into the background."""
        for name in STRIPS:
            img, r = self._strip(name)
            self.bg.blit(img, r)

    def _strip(self, name, values=()):
        """One strip at window size, and where it goes. ``values``: its pointers, 0..1, if not as in the photo."""
        col = {"g": (38, 140, 110), "r": RED, "y": YELLOW}
        (x, y, w, h), gauges = STRIPS[name]
        K = self.k * _SS
        s = pygame.Surface((round(w * K), round(h * K)))
        s.fill((20, 22, 23))
        W = s.get_width()
        for f in _STRIP_DIVIDERS:
            pygame.draw.line(s, (52, 54, 56), (W * f, 0), (W * f, s.get_height()), max(1, round(2 * K)))
        for i, (legend, mid, half, dots, numbers, val, bands) in enumerate(gauges):
            val = values[i] if values else val
            cx = W * mid
            at = lambda f: cx + (2 * f - 1) * half * K
            for a, b, c in bands:
                top, tall = (26, 15) if c == "r" else (29, 9)
                pygame.draw.rect(s, col[c], (at(a), top * K, at(b) - at(a), tall * K))
            for f in dots:
                pygame.draw.circle(s, PAINT, (at(f), 34 * K), 3.6 * K)
            for f, t in numbers.items():
                self.text(s, t, at(f), 14 * K, 15 * K)
            self.text(s, legend, cx, 54 * K, 15 * K)
            # the pointer turns about a point under the middle of the scale, hidden below the window
            cy, top = (h + 20) * K, 27 * K
            tx = cx + (at(val) - cx) * (cy - top) / (cy - 34 * K)      # so it crosses the dots at ``val``
            pygame.draw.polygon(s, (240, 240, 232), [(tx - 1.4 * K, top), (tx + 1.4 * K, top),
                                                     (cx + 3.5 * K, cy), (cx - 3.5 * K, cy)])
        r = self.rect((x, y, w, h))
        return pygame.transform.smoothscale(s, r.size), r

    _fuel = None                    # (pointer positions, the picture, where)

    def draw_fuel(self, dst, left_gal, right_gal, psi):
        """Left tank, fuel pressure, right tank."""
        at = tuple(round(v, 3) for v in (left_gal / TANK_GAL, psi / 15, right_gal / TANK_GAL))
        if self._fuel is None or self._fuel[0] != at:
            self._fuel = at, *self._strip("fuel", at)
        dst.blit(*self._fuel[1:])

    _engine = None

    def draw_engine(self, dst, oil_psi, amps, oil_temp):
        """Oil pressure, generator amps and oil temperature, 0..1 on their scales."""
        at = tuple(round(v, 2) for v in (oil_psi, amps, oil_temp))
        if self._engine is None or self._engine[0] != at:
            self._engine = at, *self._strip("oil", at)
        dst.blit(*self._engine[1:])

    # -- faces that never move --------------------------------------------
    def _static(self, name, art_dirs) -> pygame.Surface:
        r = self._r(name)
        s = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
        art = _find_art(f"dial-{name}", art_dirs) if name in FACE_ORIGIN else None
        if art is not None:
            K = self.k * _SS
            n = round(FACE_SIZE.get(name, 350) * K)
            x, y, mr = DIALS[name]
            ox, oy = FACE_ORIGIN[name]
            s.blit(pygame.transform.smoothscale(art, (n, n)), (round((ox - x + mr) * K), round((oy - y + mr) * K)))
            px, py = PIVOTS[name]
            self._pivots[name] = ((px - x + mr) * K, (py - y + mr) * K)
            if name == "tachometer":                       # its coloured arcs were lost with the glare
                at, a = self._pivots[name], lambda v: _interp(_TACH_ART, v)
                mid = ((TACH_RIM[0] - x + mr) * K, (TACH_RIM[1] - y + mr) * K)
                def on_rim(v, rad):                        # where the needle at v crosses a ring round the face
                    ux, uy = math.sin(math.radians(a(v))), -math.cos(math.radians(a(v)))
                    dx, dy = at[0] - mid[0], at[1] - mid[1]
                    b = ux * dx + uy * dy
                    t = -b + math.sqrt(b * b - dx * dx - dy * dy + (rad * K) ** 2)
                    return at[0] + ux * t, at[1] + uy * t
                for v0, v1, c in TACH_ARCS:
                    vs = range(v0, v1 + 1, 25)
                    pygame.draw.polygon(s, c, [on_rim(v, 129) for v in vs] + [on_rim(v, 123) for v in reversed(vs)])
                self._tick(s, r, 122 * K, 147 * K, a(2700), 5 * K, RED, at=at)          # red line
            return s
        s.fill((*FACE, 255))
        getattr(self, f"_face_{name}", lambda *_: None)(s, r)
        return s

    def _face_airspeed(self, s, r):
        ang = lambda mph: _interp(_ASI, mph)
        self._arc(s, r, r * .93, r * .96, ang(57), ang(115), PAINT)
        self._arc(s, r, r * .85, r * .92, ang(66), ang(140), GREEN)
        self._arc(s, r, r * .87, r * .94, ang(140), ang(171), YELLOW)
        self._tick(s, r, r * .78, r * .97, ang(171), r * .03, RED)
        for v in range(40, 181, 5):
            big = v % 20 == 0
            self._tick(s, r, r * (.80 if v % 10 == 0 else .86), r * .95, ang(v), r * (.026 if big else .016))
            if big:
                self.text(s, v, *self._pt(r, r * .66, ang(v)), r * .155)
        for kt in range(40, 151, 10):
            a = ang(kt * KT_TO_MPH)
            self._tick(s, r, r * .46, r * .53, a, r * .016)
            if kt % 20 == 0:
                self.text(s, kt, *self._pt(r, r * .37, a), r * .10)
        self.text(s, "AIRSPEED", r, r * .80, r * .10)
        self.text(s, "KNOTS", r, r * 1.17, r * .085)
        self.text(s, "M.P.H.", r * 1.42, r * 1.60, r * .075)

    def _face_altimeter(self, s, r):
        for i in range(50):
            big = i % 5 == 0
            self._tick(s, r, r * (.80 if big else .86), r * .95, i * 7.2, r * (.03 if big else .016))
        for d in range(10):
            self.text(s, d, *self._pt(r, r * .66, d * 36), r * .20)
        self.text(s, "ALT", r * 1.27, r * .80, r * .13)
        self.text(s, "100 FEET", r, r * .56, r * .065)
        self.text(s, "CALIBRATED TO 20,000 FT", r * .70, r * .88, r * .042)

    def _face_vsi(self, s, r):
        for i in range(-20, 21):
            v = i * 100
            self._tick(s, r, r * (.78 if v % 500 == 0 else .86), r * .95, vsi_angle(v), r * (.03 if v % 500 == 0 else .016))
        for v in (500, 1000, 1500):
            for sgn in (1, -1):
                self.text(s, v // 100, *self._pt(r, r * .64, vsi_angle(sgn * v)), r * .17)
        self.text(s, "0", r * .38, r, r * .18)
        self.text(s, "20", r * 1.66, r, r * .17)
        self.text(s, "UP", r * .62, r * .72, r * .09)
        self.text(s, "DN", r * .62, r * 1.28, r * .09)
        self.text(s, "VERTICAL SPEED", r * 1.12, r * .80, r * .072)
        self.text(s, "100 FT PER MIN", r * 1.12, r * 1.22, r * .066)

    def _face_turn(self, s, r):
        for deg in (90, 270, 110, 250):
            self._tick(s, r, r * .80, r * .95, deg, r * .05)
        self.text(s, "TURN COORDINATOR", r, r * 1.24, r * .095)
        self.text(s, "L", r * .28, r * 1.50, r * .12)
        self.text(s, "R", r * 1.72, r * 1.50, r * .12)
        self.text(s, "2 MIN.", r, r * 1.68, r * .10)
        self.text(s, "NO PITCH INFORMATION", r, r * 1.82, r * .055)

    def _face_heading(self, s, r):
        self._cards["heading"] = self._compass_card(r, r * .72, lambda d: str(d // 10), .155)

    def _face_nav(self, s, r):
        self._cards["nav"] = self._compass_card(
            r, r * .84, lambda d: {0: "N", 90: "E", 180: "S", 270: "W"}.get(d, str(d // 10)), .155, inner=True)

    def _compass_card(self, r, text_r, label, size, inner=False):
        s = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
        for d in range(0, 360, 5):
            big = d % 10 == 0
            if inner:
                self._tick(s, r, r * (.62 if big else .66), r * .71, d, r * (.022 if big else .014))
            else:
                self._tick(s, r, r * (.84 if big else .88), r * .96, d, r * (.03 if big else .018))
        for d in range(0, 360, 30):
            self.text(s, label(d), *self._pt(r, text_r, d), r * size, rot=-d)
        return s

    def _face_tachometer(self, s, r):
        for v0, v1, c in TACH_ARCS:
            self._arc(s, r, r * .86, r * .93, tach_angle(v0), tach_angle(v1), c)
        for v in range(0, 3501, 100):
            big = v % 500 == 0
            self._tick(s, r, r * (.80 if big else .87), r * .95, tach_angle(v), r * (.035 if big else .018))
            if big:
                self.text(s, v // 100, *self._pt(r, r * .64, tach_angle(v)), r * .18)
        self._tick(s, r, r * .78, r * .95, tach_angle(2700), r * .03, RED)      # red line
        self.text(s, "TACHOMETER", r, r * .72, r * .10)
        self.text(s, "R.P.M.", r, r * 1.62, r * .07)
        self.text(s, "HUNDREDS", r, r * 1.73, r * .07)

    def _face_egt(self, s, r):
        cy = r * 1.48
        for i in range(41):
            a = -48 + i * 96 / 40
            big = i % 5 == 0
            x0, y0 = self._off(r, cy, r * (1.02 if big else 1.07), a)
            x1, y1 = self._off(r, cy, r * 1.15, a)
            pygame.draw.line(s, PAINT, (x0, y0), (x1, y1), max(1, round(r * (.022 if big else .012))))
        for i, v in enumerate(("8", "10", "12", "14", "16")):
            self.text(s, v, *self._off(r, cy, r * 1.25, -48 + i * 24), r * .13)
        self.text(s, "EXHAUST TEMP", r, r * .86, r * .115)
        self.text(s, "X100", r, r * 1.02, r * .09)

    @staticmethod
    def _off(c, cy, rad, deg):
        a = math.radians(deg)
        return c + rad * math.sin(a), cy - rad * math.cos(a)

    def _face_clock(self, s, r):
        for i in range(60):
            big = i % 5 == 0
            self._tick(s, r, r * (.78 if big else .87), r * .95, i * 6, r * (.045 if big else .02))
        for h in (12, 3, 6, 9):
            self.text(s, h, *self._pt(r, r * .58, h * 30), r * .24)

    # -- attitude ball ----------------------------------------------------
    def _ball(self):
        """Sky, ground and pitch ladder, tall enough for +/-30 deg of pitch."""
        r = self._r("attitude")
        w, h = round(r * 2.9), round(r * 5.2)
        s = pygame.Surface((w, h), pygame.SRCALPHA)
        mid = h // 2
        for y in range(h):
            if y < mid:
                f = min(1.0, (mid - y) / (r * 1.4))
                c = (round(120 - 78 * f), round(182 - 62 * f), round(226 - 36 * f))
            else:
                f = min(1.0, (y - mid) / (r * 1.4))
                c = (round(150 - 48 * f), round(84 - 30 * f), round(42 - 16 * f))
            pygame.draw.line(s, c, (0, y), (w, y))
        lw = max(2, round(r * .022))
        pygame.draw.line(s, (244, 244, 240), (0, mid), (w, mid), lw)
        for p in (5, 10, 15, 20):
            for sgn in (1, -1):
                y = mid - sgn * p * r * self.PITCH
                half = r * (.30 if p % 10 == 0 else .15)
                pygame.draw.line(s, (240, 240, 236), (w / 2 - half, y), (w / 2 + half, y), lw)
                if p % 10 == 0:
                    for q in (-1, 1):
                        self.text(s, p, w / 2 + q * (half + r * .11), y, r * .10)
        return s

    PITCH = .032                       # dial radii per degree of pitch

    def draw_attitude(self, dst, pitch, bank, bar_deg=0.0):
        """``bar_deg``: how far the knob has raised the miniature airplane, in degrees of pitch."""
        r = self._r("attitude")
        by = r - bar_deg * self.PITCH * r
        pitch = max(-28.0, min(28.0, pitch))
        ball = self._attitude_ball
        # cut the part around the current pitch, then roll it about the dial centre
        n = ball.get_width()
        view = pygame.Surface((n, n), pygame.SRCALPHA)
        view.blit(ball, (0, round(n / 2 - ball.get_height() / 2 + pitch * r * self.PITCH)))
        rolled = pygame.transform.rotozoom(view, bank, 1.0)
        s = pygame.Surface((2 * r, 2 * r), pygame.SRCALPHA)
        s.blit(rolled, rolled.get_rect(center=(r, r)))
        for m in (-60, -30, -20, -10, 0, 10, 20, 30, 60):       # roll marks turn with the ball
            self._tick(s, r, r * (.80 if m % 30 == 0 else .85), r * .94, m - bank, r * (.03 if m % 30 == 0 else .018))
        pygame.draw.polygon(s, LIME, [(r, r * .24), (r * .93, r * .40), (r * 1.07, r * .40)], max(2, round(r * .02)))
        hw = max(3, round(r * .045))
        for q in (-1, 1):
            pygame.draw.lines(s, LIME, False, [(r + q * r * .56, by), (r + q * r * .20, by),
                                               (r + q * r * .16, by + r * .08)], hw)
        pygame.draw.circle(s, LIME, (r, by), max(3, round(r * .035)))
        # the mask plate across the bottom, where the caging knob sits
        pygame.draw.rect(s, (22, 23, 25), (0, round(r * 1.68), 2 * r, r))
        self._put(dst, "attitude", s)

    # -- moving dials -----------------------------------------------------
    def _base(self, name):
        return self._statics[name].copy(), self._r(name)

    def _hub(self, s, r, size=.07, at=None):
        x, y = at or (r, r)
        pygame.draw.circle(s, (34, 35, 37), (x, y), max(2, r * size))
        pygame.draw.circle(s, (74, 76, 78), (x - r * size * .25, y - r * size * .25), max(1, r * size * .4))

    def _window(self, at, win, K=None):
        K = K or self.k * _SS
        return [self._pt(0, ro * K, a, at) for a, _ri, ro in win] + [self._pt(0, ri * K, a, at) for a, ri, _ro in reversed(win)]

    def _tas_ring(self, factor):
        """The airspeed face with the true-airspeed ring turned to ``factor``."""
        key = round(factor, 4)
        if self._asi_ring and self._asi_ring[0] == key:
            return self._asi_ring[1]
        s, r = self._base("airspeed")
        at, K, ink = self._pivots.get("airspeed") or (r, r), self.k * _SS, (34, 35, 38)
        # Each mark goes where the needle stands when that is the true airspeed, so the
        # needle reads right anywhere in the window (the real ring is only close).
        ring = pygame.Surface(s.get_size(), pygame.SRCALPHA)
        n = 33
        edge = [(163 + 82.5 * i / n, *(_interp([(w[0], w[j]) for w in TAS_WINDOW], 163 + 82.5 * i / n) for j in (1, 2)))
                for i in range(n + 1)]
        for i, (p, q) in enumerate(zip(edge, edge[1:])):       # in the sun at the bottom, sky-lit at the side
            f = i / (n - 1)
            c = tuple(round(u + (v - u) * f) for u, v in zip((216, 211, 194), (186, 194, 206)))
            pygame.draw.polygon(ring, c, self._window(at, (p, q)))
        for v in range(90, 221, 5):
            a = asi_angle(v / factor / KT_TO_MPH)
            if not 155 < a < 252:
                continue
            ri = _interp([(w[0], w[1]) for w in TAS_WINDOW], a) * K
            self._tick(ring, r, ri - K, ri + (8 if v % 10 == 0 else 6) * K, a, 2.2 * K, ink, at=at)
            if v % 10 == 0:
                self.text(ring, v, *self._pt(r, ri + 15 * K, a, at), 11.5 * K, ink, rot=180 - a, font="B612-Regular.ttf")
        if self._pivots.get("airspeed"):                   # a smudge beside the window in the close-up
            pygame.draw.polygon(s, (25, 27, 32), self._window(at, ((-26, 99.5, 109), (-17.5, 99.5, 109))))
        pygame.draw.polygon(ring, (178, 180, 176), self._window(at, ALT_WINDOW))
        for ft in range(-2000, 24001, 1000):
            a = tas_ring_temp(factor, ft) * _TEMP_DEG
            if not -25 < a < 27:
                continue
            ri = _interp([(w[0], w[1]) for w in ALT_WINDOW], a) * K
            self._tick(ring, r, ri - K, ri + 5 * K, a, 1.8 * K, ink, at=at)
            if ft % 2000 == 0:
                self.text(ring, ft // 1000, *self._pt(r, ri + 11.5 * K, a, at), 9.5 * K, ink, rot=-a, font="B612-Regular.ttf")
        mask = pygame.Surface(s.get_size(), pygame.SRCALPHA)
        for win in (TAS_WINDOW, ALT_WINDOW):
            pygame.draw.polygon(mask, (255, 255, 255, 255), self._window(at, win))
        ring.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        s.blit(ring, (0, 0))
        self._asi_ring = (key, s)
        return s

    def draw_airspeed(self, dst, ias_kt, tas_factor=1.0):
        s, r = self._tas_ring(tas_factor).copy(), self._r("airspeed")
        at = self._pivots.get("airspeed")
        self._hand(s, r, asi_angle(max(0.0, ias_kt)), r * .84, r * .06, at=at)
        self._hub(s, r, at=at)
        self._put(dst, "airspeed", s)

    def draw_altimeter(self, dst, alt_ft, baro):
        s, r = self._base("altimeter")
        at = self._pivots.get("altimeter")
        q = pygame.Rect(0, 0, r * .32, r * .14)            # the Kollsman window
        q.center = (r * (1.76 if at else 1.50), r * (.935 if at else 1))
        pygame.draw.rect(s, (225, 225, 214), q)
        self.text(s, f"{baro:.2f}", *q.center, r * .10, (16, 16, 16))
        if at and alt_ft >= 10000:                         # the low-altitude flag, gone above 10,000 ft
            pygame.draw.rect(s, s.get_at((round(r * 1.05), round(r * 1.12))),
                             (r * .87, r * 1.17, r * .58, r * .35), border_radius=round(r * .08))
        elif not at and alt_ft < 10000:
            for i in range(5):
                x = r * (.80 + i * .08)
                pygame.draw.line(s, PAINT, (x, r * 1.22), (x + r * .09, r * 1.40), max(2, round(r * .032)))
        h, th, tt = alt_angles(max(0.0, alt_ft))
        if at:
            h, th, tt = (_interp(_ALT_ART, a / 36) for a in (h, th, tt))
        self._tick(s, r, r * .16, r * .78, tt, r * .02, at=at)
        self._hand(s, r, th, r * .46, r * .13, tip=.35, at=at)
        self._hand(s, r, h, r * (.78 if at else .84), r * .065, at=at)
        self._hub(s, r, at=at)
        self._put(dst, "altimeter", s)

    def draw_vsi(self, dst, fpm):
        s, r = self._base("vsi")
        self._hand(s, r, vsi_angle(max(-2000.0, min(2000.0, fpm))), r * .80, r * .07)
        self._hub(s, r)
        self._put(dst, "vsi", s)

    def draw_turn(self, dst, rate_dps, slip):
        s, r = self._base("turn")
        a = max(-1.5, min(1.5, rate_dps / 3.0)) * 20.0       # wingtip meets the mark at 3 deg/s
        self._tick(s, r, -r * .74, r * .74, 90 + a, r * .06)
        self._tick(s, r, -r * .05, r * .26, a, r * .05)
        x, y = self._pt(r, r * .18, a)
        ux, uy = math.cos(math.radians(a)) * r * .2, math.sin(math.radians(a)) * r * .2
        pygame.draw.line(s, PAINT, (x - ux, y - uy), (x + ux, y + uy), max(2, round(r * .03)))
        pygame.draw.circle(s, PAINT, (r, r), r * .09)
        tube = pygame.Rect(0, 0, r * 1.16, r * .22)
        tube.center = (r, r * 1.47)
        pygame.draw.rect(s, (188, 186, 160), tube, border_radius=round(r * .11))
        slip = max(-1.0, min(1.0, slip))
        for q in (-1, 1):
            pygame.draw.line(s, (20, 20, 20), (r + q * r * .13, tube.top), (r + q * r * .13, tube.bottom), max(1, round(r * .02)))
        pygame.draw.circle(s, (18, 18, 20), (r + slip * r * .45, tube.centery), r * .10)
        self._put(dst, "turn", s)

    def draw_heading(self, dst, hdg):
        s, r = self._base("heading")
        card = pygame.transform.rotozoom(self._cards["heading"], hdg, 1.0)
        s.blit(card, card.get_rect(center=(r, r)))
        out = ((0, -.94), (0, -.62), (.07, -.44), (.09, -.18), (.42, .12), (.42, .22), (.10, .10), (.07, .36),
               (.20, .50), (.20, .58), (0, .52))
        pts = [(r + x * r, r + y * r) for x, y in out]
        w = max(2, round(r * .022))
        pygame.draw.lines(s, PAINT, False, pts, w)
        pygame.draw.lines(s, PAINT, False, [(2 * r - x, y) for x, y in pts], w)
        self._put(dst, "heading", s)

    def draw_nav(self, dst, nh):
        s, r = self._base("nav")
        loc = getattr(nh, "is_localizer", False)
        crs = getattr(nh, "obs_deg" if loc else "course_deg", 0.0)      # the card is the OBS knob
        card = pygame.transform.rotozoom(self._cards["nav"], crs, 1.0)
        s.blit(card, card.get_rect(center=(r, r)))
        pygame.draw.circle(s, (27, 28, 29), (r, r), r * .58)
        pygame.draw.polygon(s, LIME, [(r, r * .29), (r * .94, r * .40), (r * 1.06, r * .40)])
        pygame.draw.polygon(s, LIME, [(r, r * 1.71), (r * .95, r * 1.62), (r * 1.05, r * 1.62)])
        for i in range(-5, 6):
            if i:
                d = i * r * .10
                pygame.draw.line(s, PAINT, (r + d, r * .97), (r + d, r * 1.03), max(1, round(r * .012)))
                pygame.draw.line(s, PAINT, (r * .97, r + d), (r * 1.03, r + d), max(1, round(r * .012)))
        pygame.draw.circle(s, PAINT, (r, r), r * .07, max(1, round(r * .014)))
        lim = lambda v: max(-1.0, min(1.0, v))
        valid, gs = getattr(nh, "valid", False), getattr(nh, "gs_valid", False)
        w = max(3, round(r * .03))
        gy = r - lim(getattr(nh, "gs_deflection", 0.0)) * r * .5 if gs else r
        pygame.draw.line(s, PAINT, (r * .46, gy), (r * 1.54, gy), w)
        x = r + (lim(getattr(nh, "deflection", 0.0)) * r * .5 if valid else 0)
        pygame.draw.line(s, PAINT, (x, r * .46), (x, r * 1.54), w)
        tf = getattr(nh, "to_from", "OFF")
        if valid and not loc and tf in ("TO", "FROM"):
            up = -1 if tf == "TO" else 1
            cx, cy = r * 1.30, r + up * r * .24
            pygame.draw.polygon(s, PAINT, [(cx, cy + up * r * .09), (cx - r * .08, cy - up * r * .05), (cx + r * .08, cy - up * r * .05)])
        if not valid:
            self._flag(s, "NAV", r, r * 1.44, r * .30, r * .14, r)
        if not gs:
            self._flag(s, "GS", r * 1.42, r, r * .20, r * .14, r)
        self._put(dst, "nav", s)

    def _flag(self, s, label, x, y, w, h, r):
        q = pygame.Rect(0, 0, w, h)
        q.center = (x, y)
        pygame.draw.rect(s, ORANGE, q)
        self.text(s, label, x, y, r * .11, (30, 12, 6))

    def _digit(self, row: int, d: int, W: int, H: int, size: float) -> pygame.Surface:
        """One digit off the sheet on a W x H piece of its drum, the digit ``size`` of H high."""
        key = (row, d, W, H, size)
        if key not in self._digit_cache:
            sw, sh = self._digits.get_size()
            fx, fy = sw / DIGIT_SHEET[0], sh / DIGIT_SHEET[1]
            k = H * size / 152                             # sheet px -> here
            bw, bh = min(156, W / k), min(234, H / k)      # inside the box, clear of its soft edge
            box = pygame.Rect(round((d * 192 + 96 - bw / 2) * fx), round((row * 270 + 135 - bh / 2) * fy),
                              round(bw * fx), round(bh * fy))
            out = pygame.Surface((W, H))
            out.fill(self._digits.get_at(box.topleft)[:3])
            img = pygame.transform.smoothscale(self._digits.subsurface(box), (max(1, round(bw * k)), max(1, round(bh * k))))
            out.blit(img, img.get_rect(center=(W // 2, H // 2)))
            self._digit_cache[key] = out
        return self._digit_cache[key]

    def _drums(self, dst, cells, positions, black_ones, rows, shift=(0, 0), K=None, ink=(226, 226, 214), size=.80,
               font="B612-Regular.ttf"):
        """Number drums; those in ``black_ones`` are black with light digits, the others the reverse."""
        K = K or self.k
        for i, ((x, y, w, h), pos) in enumerate(zip(cells, positions)):
            black = i in black_ones
            c = pygame.Surface((max(3, round(w * K)), max(4, round(h * K))))
            W, H = c.get_size()
            if self._digits is not None:
                for d in (0, 1):
                    c.blit(self._digit(rows[0 if black else 1], (int(pos) + d) % 10, W, H, .76), (0, round(H * (d - pos % 1))))
                shade = pygame.Surface((W, H))
                for j in range(H):
                    f = .62 + .38 * math.sin(math.pi * (j + .5) / H)
                    pygame.draw.line(shade, tuple(round(v * f) for v in (244, 242, 230)), (0, j), (W, j))
                c.blit(shade, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
                dst.blit(c, c.get_rect(center=((x - shift[0]) * K, (y - shift[1]) * K)))
                continue
            for j in range(H):                             # round, so lit across the middle
                f = .62 + .38 * math.sin(math.pi * (j + .5) / H)
                pygame.draw.line(c, tuple(round(v * f) for v in ((40, 42, 45) if black else (206, 204, 188))), (0, j), (W, j))
            for d in (0, 1):
                self.text(c, (int(pos) + d) % 10, W / 2, H * (.5 + d - pos % 1), H * size, ink if black else (28, 28, 27),
                          font=font)
            dst.blit(c, c.get_rect(center=((x - shift[0]) * K, (y - shift[1]) * K)))

    def draw_hobbs(self, dst, hours):
        """Four black drums for the hours and a white one for the tenths."""
        x, y, w, h, lean = HOBBS_WINDOW
        pos = tuple(round(p, 1) for p in drum_positions(hours * 10, 5, rolling=False))
        if self._hobbs is None or self._hobbs[0] != pos:
            K = self.k * 4
            s = pygame.Surface((round(w * K), round(h * K)), pygame.SRCALPHA)
            self._drums(s, HOBBS_DRUMS, pos, range(4), HOBBS_ROWS, K=K, ink=(244, 244, 236), size=.98, font="B612-Bold.ttf")
            s = pygame.transform.rotozoom(s, -lean, 1)
            self._hobbs = (pos, pygame.transform.smoothscale(s, (round(s.get_width() / 4), round(s.get_height() / 4))))
        img = self._hobbs[1]
        dst.blit(img, img.get_rect(center=(round(x * self.k), round(y * self.k))))

    def draw_tachometer(self, dst, rpm, hours=TACH_HOURS):
        pos = tuple(round(p, 1) for p in drum_positions(hours * 100, 6, rolling=True))
        if self._tach_face is None or self._tach_face[0] != pos:
            s, r = self._base("tachometer")
            x, y, mr = DIALS["tachometer"]
            self._drums(s, TACH_DRUMS, pos, (4, 5), TACH_ROWS, (x - mr, y - mr), self.k * _SS)
            self._tach_face = (pos, s)
        s, r = self._tach_face[1].copy(), self._r("tachometer")
        at = self._pivots.get("tachometer")
        self._hand(s, r, _interp(_TACH_ART, rpm) if at else tach_angle(rpm), r * .82, r * .065, at=at)
        self._hub(s, r, at=at)
        self._put(dst, "tachometer", s)

    def draw_egt(self, dst):
        s, r = self._base("egt")
        at = self._pivots.get("egt")
        if at:                                             # comes out from behind the cover plate
            K = self.k * _SS
            self._tick(s, r, 42 * K, 119 * K, 12.5, 7 * K, RED, at=at)
        else:
            at = (r, r * 1.48)
            self._hand(s, r, 12, r * 1.08, r * .06, RED, back=0, at=at)
            pygame.draw.circle(s, (30, 31, 33), (r, at[1] + r * .28), r * .62)
            self._hub(s, r, .08, at)
        self._put(dst, "egt", s)

    def draw_clock(self, dst, now=None):
        s, r = self._base("clock")
        at = self._pivots.get("clock")
        t = now or time.localtime()
        self._hand(s, r, (t.tm_hour % 12 + t.tm_min / 60) * 30, r * .42, r * .12, at=at)
        self._hand(s, r, (t.tm_min + t.tm_sec / 60) * 6, r * .66, r * .08, at=at)
        self._hand(s, r, t.tm_sec * 6, r * .70, r * .035, RED, at=at)
        self._hub(s, r, .13, at)
        self._put(dst, "clock", s)

    def draw_compass(self, dst, hdg):
        """The wet compass: numbers increase to the left, as on the real one."""
        q = self.rect(COMPASS)
        s = pygame.Surface((q.w * _SS, q.h * _SS))
        s.fill((9, 10, 11))
        W, H = s.get_size()
        for d in range(0, 360, 5):
            off = (hdg - d + 180) % 360 - 180
            if abs(off) > 48:
                continue
            x = W / 2 + math.sin(math.radians(off)) * W * .70
            pygame.draw.line(s, PAINT, (x, H * .50), (x, H * (.62 if d % 10 == 0 else .57)), max(1, round(W * .010)))
            if d % 30 == 0:
                lab = {0: "N", 90: "E", 180: "S", 270: "W"}.get(d, str(d // 10))
                self.text(s, lab, x, H * .33, H * .26)
        pygame.draw.line(s, PAINT, (W / 2, 0), (W / 2, H), max(2, round(W * .012)))
        key = ("compass", W)
        if key not in self._masks:                         # the window has rounded corners
            m = pygame.Surface((W, H), pygame.SRCALPHA)
            pygame.draw.rect(m, (255, 255, 255, 255), (0, 0, W, H), border_radius=round(H * .16))
            self._masks[key] = m
        out = self._masks[key].copy()
        out.blit(s, (0, 0), special_flags=pygame.BLEND_RGB_MULT)
        dst.blit(pygame.transform.smoothscale(out, q.size), q)

    # -- radios -----------------------------------------------------------
    _com2 = None                    # (what it shows, the picture)

    def _sl40(self, line: str, size) -> pygame.Surface:
        """The SL 40's display, each character 5 x 7 LED dots, against the right edge of its window (the user's placing)."""
        W, H = size[0] * 4, size[1] * 4
        s = pygame.Surface((W, H))
        s.fill((16, 7, 5))
        cell, dot = W * _SL40_CELL, H * .64 / 7
        pitch = min(dot, cell / 6)
        left = W - cell * len(line)
        for i, ch in enumerate(line):
            x0, y0 = left + cell * i + (cell - 5 * pitch) / 2, (H - 7 * dot) / 2
            for r, bits in enumerate(_DOTS.get(ch, ())):
                for c in range(5):
                    if bits >> (4 - c) & 1:
                        pygame.draw.ellipse(s, (255, 138, 40), (x0 + c * pitch, y0 + r * dot, math.ceil(pitch * .96), math.ceil(dot * .96)))
        return pygame.transform.smoothscale(s, size)

    def draw_radios(self, dst, radios, markers, t, *, code=None, function=None, com2_on=True):
        """``code``: a squawk being typed. ``function``: (label, value) for the GTX 330's right side."""
        q = self.rect(SCREENS["com2"])
        line = sl40_line(radios.com2.active_mhz, radios.com2.standby_mhz) if radios is not None and com2_on else ""
        if self._com2 is None or self._com2[0] != (line, q.size):
            self._com2 = (line, q.size), self._sl40(line, q.size)
        dst.blit(self._com2[1], q)
        g = self.rect(SCREENS["xpdr"])
        pygame.draw.rect(dst, (20, 16, 8), g)
        if radios is not None:
            seg = "DSEG7Classic-Bold.ttf"
            x = radios.xpdr
            if x.mode != "OFF":
                self.text(dst, x.mode, g.x + g.w * .16, g.y + g.h * .35, g.h * .28, (240, 190, 90))
                self.text(dst, code or x.squawk, g.x + g.w * (.48 if function else .60), g.centery,
                          g.h * (.52 if function else .62), (250, 196, 90), font=seg)
                if function:
                    self.text(dst, function[0], g.x + g.w * .84, g.y + g.h * .27, g.h * .17, (240, 190, 90))
                    self.text(dst, function[1], g.x + g.w * .84, g.y + g.h * .64, g.h * .32, (240, 190, 90))
                if getattr(x, "identing", False):
                    self.text(dst, "IDENT", g.x + g.w * .16, g.y + g.h * .72, g.h * .24, (240, 190, 90))
        blink = {"outer": 1.0, "middle": 0.6, "inner": 0.3}
        lamp = {"outer": ((60, 110, 255), "O"), "middle": ((255, 170, 30), "M"), "inner": ((255, 255, 255), "A")}
        for name, period in blink.items():
            if getattr(markers, name, False) and t % period < period / 2:
                m, (c, lab) = self.rect(MARKERS[name]), lamp[name]
                pygame.draw.rect(dst, c, m)
                self.text(dst, lab, *m.center, m.h * .9, (10, 10, 12))

    # -- toggle switches --------------------------------------------------
    def _lever_up(self, art, centre, pivot, lever):
        """A toggle switched on, which the photo does not show: the lever wiped off and put back pointing up. -> (image, where)"""
        (cx, cy), q = centre, 70
        left, top = cx - q, cy - q
        old = pygame.Surface((2 * q, 2 * q))
        old.blit(art, (0, 0), (left * art.get_width() // MASTER_W, top * art.get_height() // MASTER_H, 2 * q, 2 * q))
        big = pygame.Surface((8 * q, 8 * q), pygame.SRCALPHA)
        pygame.draw.polygon(big, (255, 255, 255), [(4 * (x - left), 4 * (y - top)) for x, y in lever])
        mask = pygame.transform.smoothscale(big, (2 * q, 2 * q))
        new = old.copy()
        for y in range(2 * q):
            on = [x for x in range(2 * q) if mask.get_at((x, y))[3] > 8]
            if not on or y < q:
                continue
            a, b = max(0, on[0] - 5), min(2 * q - 1, on[-1] + 5)
            for x in range(a, b + 1):
                if math.hypot(x - q, y - q) <= _COLLAR_R:             # the collar is the same above as below
                    new.set_at((x, y), old.get_at((x, 2 * q - y)))
                else:                                                  # the panel: from one side across to the other
                    f = (x - a) / (b - a)
                    new.set_at((x, y), [round(v * (1 - f) + w * f) for v, w in zip(old.get_at((a, y)), old.get_at((b, y)))])
        cut = pygame.Surface((2 * q, 2 * q), pygame.SRCALPHA)
        cut.blit(old, (0, 0))
        cut.blit(mask, (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
        new.blit(pygame.transform.flip(cut, False, True), (0, 2 * (pivot - cy)))
        at = self.rect((left, top, 2 * q, 2 * q))
        return pygame.transform.smoothscale(new, at.size), at

    def draw_toggles(self, dst, switch) -> None:
        for name, (img, at) in self._levers_up.items():
            if switch[name]:
                dst.blit(img.subsurface(self._toggle_box(img)), at.move(self._toggle_box(img).topleft))

    @staticmethod
    def _toggle_box(img) -> pygame.Rect:
        """The middle of the picture, clear of the neighbours."""
        w, h = img.get_size()
        return pygame.Rect(round(w * .24), 0, round(w * .5), h)

    # -- circuit breakers -------------------------------------------------
    def draw_breakers(self, dst, out) -> None:
        """Those in ``out`` have popped: the button stands out of its collar, showing a white band."""
        k = self.k
        for name in out:
            dx, dy, r = _BREAKER_CAP
            x, y, q = (BREAKERS[name][0] + dx) * k, (BREAKERS[name][1] + dy) * k, max(3, round(r * k))
            tx, ty = x - 11 * k, y + 13 * k            # toward the eye, as the fuses next to it stand out
            big, c = pygame.Surface((32 * q, 32 * q), pygame.SRCALPHA), 16 * q          # drawn at 4x and smoothed
            pygame.draw.circle(big, (0, 0, 0, 120), (c + 4 * (tx - x - 7 * k), c + 4 * (ty - y + 6 * k)), 4.6 * q)
            for i in range(33):
                pygame.draw.circle(big, (232, 230, 222) if i > 2 else (60, 58, 54), (c + (tx - x) * i / 8, c + (ty - y) * i / 8), 3.9 * q)
            dst.blit(pygame.transform.smoothscale(big, (8 * q, 8 * q)), (x - 4 * q, y - 4 * q))
            cap = pygame.Surface((2 * q, 2 * q), pygame.SRCALPHA)
            cap.blit(self.bg, (0, 0), pygame.Rect(round(x) - q, round(y) - q, 2 * q, 2 * q))
            cap.blit(self._mask(q), (0, 0), special_flags=pygame.BLEND_RGBA_MULT)
            dst.blit(cap, (round(tx) - q, round(ty) - q))

    # -- the simulator-action button ---------------------------------------
    def _button(self, label: str) -> pygame.Surface:
        """The button with ``label`` lit ("" for none), at window size."""
        if label not in self._buttons:
            size, art = self.rect(BUTTON).size, self._button_art.get(label.lower() or "blank")
            if art is None:                            # drawn: a black bezel round a charcoal cap
                w, h = size[0] * 4, size[1] * 4
                art = pygame.Surface((w, h), pygame.SRCALPHA)
                for inset, c, rad in ((0, (12, 12, 13), .16), (.03, (52, 54, 57), .14), (.05, (10, 10, 11), .13),
                                      (.09, (47, 48, 50), .10), (.115, (33, 34, 36), .09)):
                    m = round(h * inset * 1.2)
                    pygame.draw.rect(art, c, (m, m, w - 2 * m, h - 2 * m), border_radius=round(h * rad))
                if label:
                    self.text(art, label, w / 2, h / 2, h * .36, (250, 226, 176))
            self._buttons[label] = pygame.transform.smoothscale(art, size)
        return self._buttons[label]

    def draw_button(self, dst, label: str, *, lit: bool, down: bool = False) -> None:
        q = self.rect(BUTTON)
        off = max(1, round(5 * self.k))
        for i in range(3):                             # its shadow: the sun is up and to the left
            sh = pygame.Surface(q.size, pygame.SRCALPHA)
            pygame.draw.rect(sh, (0, 0, 0, 45), sh.get_rect(), border_radius=max(2, q.h // 7))
            dst.blit(sh, q.move(off * (i + 1) // 2, off * (i + 1) // 2))
        dst.blit(self._button(""), q)
        if label:
            face = self._button(label)
            face.set_alpha(255 if lit else 90)
            dst.blit(face, q)
        if down:
            sh = pygame.Surface(q.size, pygame.SRCALPHA)
            pygame.draw.rect(sh, (0, 0, 0, 80), sh.get_rect(), border_radius=max(2, q.h // 7))
            dst.blit(sh, q)

    # -- the whole panel --------------------------------------------------
    def draw(self, dst, *, sixpack, nav_head, radios, markers, baro_inhg, t, controls=None):
        dst.blit(self.bg, (0, 0))
        g = lambda k: getattr(sixpack, k, 0.0)
        ias, vs = g("airspeed_kt"), g("vsi_fpm")
        c = controls
        self.draw_airspeed(dst, ias, *(() if c is None else (c.tas_factor,)))
        self.draw_attitude(dst, g("pitch_deg"), g("bank_deg"), c.bar_deg if c else 0.0)
        self.draw_heading(dst, norm360(g("heading_deg") + (c.dg_error if c else 0.0)))
        self.draw_altimeter(dst, g("altitude_ft"), baro_inhg)
        self.draw_vsi(dst, vs)
        self.draw_turn(dst, g("turn_rate_dps"), g("slip_skid"))
        self.draw_nav(dst, nav_head)
        self.draw_clock(dst)
        wet = getattr(sixpack, "compass_deg", None)
        self.draw_compass(dst, g("heading_deg") if wet is None else wet)
        self.draw_tachometer(dst, c.rpm() if c else rpm_estimate(ias, vs), c.tach_hours if c else TACH_HOURS)
        self.draw_hobbs(dst, c.hobbs_hours if c else HOBBS_HOURS)
        self.draw_egt(dst)
        if c is not None:
            s = c.w.systems
            on = s.powered("gauges")                       # the tanks' gauges are electric
            self.draw_fuel(dst, *(c.fuel.gal[t] if on else 0.0 for t in "lr"), s.fuel_psi(c.fuel.press_psi))
            self.draw_engine(dst, *c.engine_strip)
        for cut, pos in self._knobs:
            dst.blit(cut, pos)
        if controls is None:
            self.draw_radios(dst, radios, markers, t)
        else:
            self.draw_radios(dst, radios, markers, t, com2_on=controls.w.systems.powered("com2"), code=controls.xpdr_text(),
                             function=controls.xpdr_function(g("pressure_alt_ft")))
            self.draw_breakers(dst, controls.breakers_out)
            self.draw_toggles(dst, controls.w.systems.switch)
            controls.draw_lit(dst, self)
            controls.draw_next(dst, self)
