"""The GNS 430's front: case, keys, knobs and data-card slots, drawn to the proportions of Figure 1-1 of its Pilot's
Guide (190-00140-00 Rev. P sec. 1.2). ``draw(size)`` returns the whole front with a black screen; the picture
itself is `gns430_screen.Screen430`'s, placed at ``SCREEN``. Only for show: the IFR-1, keyboard or mouse work the unit.
"""
from __future__ import annotations

import math
from pathlib import Path
from types import SimpleNamespace

import pygame

W, H = 610, 268                                      # the figure's own units
ASPECT = W / H
_GLASS = (143, 19, 352, 195)                         # the sunken window round the screen
_LCD = (151, 32, 336, 179)                           # 240 x 128 pixels
SCREEN = (_LCD[0] / W, _LCD[1] / H, (_LCD[0] + _LCD[2]) / W, (_LCD[1] + _LCD[3]) / H)
KEYS = {"CDI": (163, 222, 34, 17), "OBS": (233, 222, 34, 17), "MSG": (302, 222, 34, 17), "FPL": (371, 222, 34, 17),
        "PROC": (440, 222, 34, 17), "DCT": (501, 59, 38, 20), "MENU": (550, 59, 38, 20), "CLR": (501, 96, 38, 20),
        "ENT": (550, 96, 38, 20), "RNG": (500, 23, 87, 20), "C": (115, 45, 19, 35), "V": (115, 109, 19, 35)}
_SS = 3                                              # drawn this much larger, then smoothed down

_CASE, _EDGE, _LEGEND = (33, 34, 36), (70, 72, 75), (226, 228, 226)
_KEY, _KEY_LIT, _KEY_EDGE = (52, 53, 56), (82, 84, 88), (14, 14, 15)


def pen(size: tuple[int, int], wide: float, high: float, font_dir: Path) -> SimpleNamespace:
    """A surface ``_SS`` times ``size`` and what draws on it, in a figure's own ``wide`` x ``high`` units. For both fronts."""
    w, h = size[0] * _SS, size[1] * _SS
    k = w / wide
    s = pygame.Surface((w, h), pygame.SRCALPHA)
    fonts: dict[int, pygame.font.Font] = {}

    def px(v: float) -> int:
        return round(v * k)

    def rect(x, y, rw, rh):
        return pygame.Rect(px(x), round(y * h / high), px(rw), round(rh * h / high))

    def text(t: str, x: float, y: float, height: float, color=_LEGEND, *, left: bool = False) -> None:
        n = max(6, px(height))
        if n not in fonts:
            fonts[n] = pygame.font.Font(str(font_dir / "B612-Bold.ttf"), n)
        img = fonts[n].render(t, True, color)
        cx, cy = px(x), round(y * h / high)
        s.blit(img, img.get_rect(midleft=(cx, cy)) if left else img.get_rect(center=(cx, cy)))

    def key(box) -> None:
        r, rad = rect(*box), px(4)
        pygame.draw.rect(s, _KEY_EDGE, r.inflate(px(3), px(3)), border_radius=rad + px(1))
        pygame.draw.rect(s, _KEY_LIT, r, border_radius=rad)
        pygame.draw.rect(s, _KEY, r.move(0, px(1)).inflate(-px(1), -px(1)), border_radius=rad)

    def arrow(x, y, d, n=4.0, *, side: bool = False) -> None:
        pts = ((x + d * n, y), (x - d * n * .4, y - n), (x - d * n * .4, y + n)) if side else \
            ((x, y + d * n), (x - n, y - d * n * .6), (x + n, y - d * n * .6))
        pygame.draw.polygon(s, _LEGEND, [(px(a), round(b * h / high)) for a, b in pts])

    def knob(x, y, r, teeth, shade) -> None:
        c = (px(x), round(y * h / high))
        pygame.draw.circle(s, (12, 12, 13), (c[0], c[1] + px(1.5)), px(r + 1.5))
        pts = []
        for i in range(teeth * 2):
            a, q = math.pi * i / teeth, (r if i % 2 else r - 1.6) * k
            pts.append((c[0] + q * math.cos(a), c[1] + q * math.sin(a)))
        pygame.draw.polygon(s, shade, pts)
        pygame.draw.circle(s, tuple(min(255, v + 22) for v in shade), c, px(r - 3), max(1, px(.7)))

    return SimpleNamespace(s=s, w=w, h=h, px=px, rect=rect, text=text, key=key, arrow=arrow, knob=knob)


def draw(size: tuple[int, int], font_dir: Path, name: str = "GNS 430") -> pygame.Surface:
    p = pen(size, W, H, font_dir)
    s, w, h, px, rect, text, key, arrow, knob = p.s, p.w, p.h, p.px, p.rect, p.text, p.key, p.arrow, p.knob

    pygame.draw.rect(s, _EDGE, (0, 0, w, h), border_radius=px(9))
    pygame.draw.rect(s, _CASE, rect(2, 2, W - 4, H - 4), border_radius=px(8))
    pygame.draw.rect(s, (22, 23, 24), rect(143, 219, 352, 35), border_radius=px(17))
    pygame.draw.rect(s, (12, 12, 13), rect(*_GLASS))
    pygame.draw.rect(s, _EDGE, rect(*_GLASS), max(1, px(1)))
    pygame.draw.rect(s, (0, 0, 0), rect(*_LCD))
    for x in (12, 75):                                # the two data cards
        pygame.draw.rect(s, (16, 16, 17), rect(x, 34, 19, 114))
        pygame.draw.rect(s, _EDGE, rect(x, 34, 19, 114), max(1, px(.8)))
        pygame.draw.line(s, _EDGE, rect(x, 80, 1, 1).topleft, rect(x + 19, 80, 1, 1).topleft, max(1, px(.8)))
    pygame.draw.circle(s, (8, 8, 9), (px(124), round(23 * h / H)), px(6))      # light sensor
    text("GARMIN", 38, 15, 11)
    text(name, 571, 13, 9)

    for y, name, words in ((40, "C", ("VOL / SQ", 65)), (105, "V", ("VOL / ID", 129))):
        knob(55, y, 14, 18, (46, 47, 50))
        text(name, 55, y, 13)
        text(words[0], 55, words[1], 7)
    for name in ("C", "V"):
        x, y, kw, kh = KEYS[name]
        key((x, y, kw, kh))
        text(name, x + kw / 2, y + 8, 10)
        arrow(x + kw / 2, y + 17, -1, 3)
        arrow(x + kw / 2, y + 28, 1, 3)
    text("COM", 83, 156, 10)
    text("VLOC", 114, 164, 10)
    pygame.draw.line(s, _LEGEND, rect(89, 168, 1, 1).topleft, rect(104, 153, 1, 1).topleft, max(1, px(1)))

    for name in ("CDI", "OBS", "MSG", "FPL", "PROC", "MENU", "CLR", "ENT"):
        key(KEYS[name])
        x, y, kw, kh = KEYS[name]
        text(name, x + kw / 2, y + kh / 2, 10)
    key(KEYS["DCT"])
    x, y, kw, kh = KEYS["DCT"]
    text("D", x + kw / 2 - 2, y + kh / 2, 13)
    pygame.draw.line(s, _LEGEND, rect(x + 8, y + 10, 1, 1).topleft, rect(x + 27, y + 10, 1, 1).topleft, max(1, px(1.6)))
    arrow(x + 29, y + 10, 1, 3.5, side=True)
    key(KEYS["RNG"])
    x, y, kw, kh = KEYS["RNG"]
    text("RNG", x + kw / 2, y + kh / 2, 11)
    arrow(x + 10, y + 10, 1, 5)
    arrow(x + kw - 10, y + 10, -1, 5)
    pygame.draw.line(s, _LEGEND, rect(519, 122, 1, 1).topleft, rect(519, 131, 1, 1).topleft, max(1, px(1)))
    arrow(519, 121, -1, 2.6)
    text("DEFAULT", 503, 136, 7, left=True)
    text("NAV", 503, 144, 7, left=True)
    text("GPS", 588, 163, 10)

    for x, words in ((55, ("PUSH", "C/V")), (556, ("PUSH", "CRSR"))):
        knob(x, 212, 44, 48, (40, 41, 44))
        knob(x, 212, 27, 36, (56, 57, 61))
        text(words[0], x, 206, 10)
        text(words[1], x, 219, 10)
    return pygame.transform.smoothscale(s, size)


__all__ = ["ASPECT", "SCREEN", "KEYS", "draw", "pen"]
