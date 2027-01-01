"""The GNS 530's front: case, keys, knobs and data-card slots, drawn to the proportions of Figure 1-1 of its Pilot's
Guide (190-00181-00 Rev. H). ``draw(size)`` returns the whole front with a black screen; the picture itself is
`gns530_screen.Screen530`'s, placed at ``SCREEN``. Only for show: the IFR-1, keyboard or mouse work the unit.
"""
from __future__ import annotations

from pathlib import Path

import pygame

from gns430_bezel import _CASE, _EDGE, _KEY, _LEGEND, pen

W, H = 1080, 782                                     # the figure's own units
ASPECT = W / H
_LCD = (188, 76, 722, 528)                           # 320 x 234 pixels
SCREEN = (_LCD[0] / W, _LCD[1] / H, (_LCD[0] + _LCD[2]) / W, (_LCD[1] + _LCD[3]) / H)
KEYS = {**{name: (216 + 115 * i, 649, 72, 36) for i, name in enumerate(("CDI", "OBS", "MSG", "FPL", "VNAV", "PROC"))},
        "RNG": (967, 77, 60, 158), "DCT": (960, 262, 74, 44), "MENU": (960, 331, 74, 44), "CLR": (960, 400, 74, 44),
        "ENT": (960, 469, 74, 44), "C": (120, 80, 42, 72), "V": (120, 252, 42, 72)}


def draw(size: tuple[int, int], font_dir: Path, name: str = "GNS 530") -> pygame.Surface:
    p = pen(size, W, H, font_dir)
    s, px, rect, text, key, arrow, knob = p.s, p.px, p.rect, p.text, p.key, p.arrow, p.knob

    def line(x0, y0, x1, y1) -> None:
        pygame.draw.line(s, _LEGEND, rect(x0, y0, 1, 1).topleft, rect(x1, y1, 1, 1).topleft, max(1, px(2)))

    pygame.draw.rect(s, _EDGE, (0, 0, p.w, p.h), border_radius=px(16))
    pygame.draw.rect(s, _CASE, rect(3, 3, W - 6, H - 6), border_radius=px(14))
    pygame.draw.rect(s, (12, 12, 13), rect(168, 54, 762, 576), border_radius=px(10))      # the window round the screen
    pygame.draw.rect(s, _EDGE, rect(168, 54, 762, 576), max(1, px(2)), border_radius=px(10))
    pygame.draw.rect(s, (0, 0, 0), rect(*_LCD))
    pygame.draw.rect(s, (22, 23, 24), rect(120, 634, 840, 58))                            # the strip of keys
    for y in (68, 240):                                                                    # the flip-flop keys stand out
        pygame.draw.rect(s, (44, 45, 48), rect(106, y, 62, 92), border_radius=px(12))
    for x in (260, 635):                                                                   # the two data cards
        pygame.draw.rect(s, (14, 14, 15), rect(x, 708, 190, 38))
        pygame.draw.rect(s, _EDGE, rect(x, 708, 190, 38), max(1, px(2)))
        pygame.draw.rect(s, _KEY, rect(x + 90, 711, 30, 32))
    pygame.draw.circle(s, (8, 8, 9), rect(541, 744, 1, 1).topleft, px(10))
    pygame.draw.circle(s, (8, 8, 9), rect(957, 52, 1, 1).topleft, px(13))                  # light sensor
    text("GARMIN", 62, 24, 20)
    text(name, 1011, 24, 17)

    for y, letter, push in ((184, "C", "SQ"), (357, "V", "ID")):
        knob(87, y, 26, 20, (46, 47, 50))
        text(letter, 87, y, 20)
        text("VOL", 36, y + 50, 17)
        text("PUSH", 72, y + 46, 12)
        text(push, 72, y + 60, 15)
        x, ky, kw, _ = KEYS[letter]
        key(KEYS[letter])
        text(letter, x + kw / 2, ky + 18, 20)
        line(x + kw / 2, ky + 38, x + kw / 2, ky + 56)
        arrow(x + kw / 2, ky + 36, -1, 5)
        arrow(x + kw / 2, ky + 58, 1, 5)
    text("COM", 52, 564, 20)
    text("VLOC", 108, 583, 20)
    line(74, 583, 86, 558)

    for label in ("CDI", "OBS", "MSG", "FPL", "VNAV", "PROC", "MENU", "CLR", "ENT"):
        key(KEYS[label])
        x, y, kw, kh = KEYS[label]
        text(label, x + kw / 2, y + kh / 2, 21)
    key(KEYS["DCT"])
    text("D", 994, 284, 26)
    line(976, 283, 1010, 283)
    arrow(1012, 284, 1, 8, side=True)
    key(KEYS["RNG"])
    text("RNG", 997, 153, 20)
    arrow(997, 101, -1, 11)
    arrow(997, 212, 1, 11)
    line(1040, 421, 1056, 421)
    line(1056, 421, 1056, 541)
    line(1042, 541, 1056, 541)
    text("DEFAULT", 1006, 534, 13)
    text("NAV", 1025, 550, 13)
    text("GPS", 971, 582, 20)

    for x, words in ((101, ("PUSH", "C/V")), (980, ("PUSH", "CRSR"))):
        knob(x, 676, 70, 48, (40, 41, 44))
        knob(x, 676, 46, 36, (56, 57, 61))
        text(words[0], x, 667, 18)
        text(words[1], x, 690, 18)
    return pygame.transform.smoothscale(s, size)


__all__ = ["ASPECT", "SCREEN", "KEYS", "draw"]
