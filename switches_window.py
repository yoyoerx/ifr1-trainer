"""switches_window.py - the window with the airplane's switches, its system gauges and the checklists.

Opened with ``/`` on every panel. The state is in `failures.Systems`; this only draws it and finds what a click hit.
"""
from __future__ import annotations

import pygame

from failures import BOOST_PSI, FAILURES, OIL_PSI

W, H = 900, 292
_BG, _EDGE, _TEXT, _DIM = (18, 20, 23), (104, 110, 116), (236, 236, 228), (150, 156, 162)
_AMBER, _GREEN, _ROW = (255, 176, 40), (120, 220, 130), (38, 42, 47)
_LEFT_W, _COL_W, _ROWS = 372, 182, 8       # the switches, in two columns
_LIST_ROWS = 11                             # of the checklists, in two columns too


def _gauges(s, sc) -> list[tuple[str, str, bool]]:
    """(name, reading, out of limits), for the panels that have no such gauges."""
    psi = s.fuel_psi(4.0) if sc.photo is None else s.fuel_psi(sc.photo.fuel.press_psi)
    return [("AMPS", f"{s.amps:.0f}", s.amps <= 0.0), ("VACUUM", f"{s.vacuum_in:.1f} in", s.vacuum_in < 4.5),
            ("FUEL", f"{psi:.1f} psi", psi < min(0.5, BOOST_PSI)), ("OIL", f"{s.oil_psi:.0f} psi", s.oil_psi < OIL_PSI / 2),
            ("OIL TEMP", "HIGH" if s.oil_hot > .5 else "normal", s.oil_hot > .5)]


def _state(s, name: str) -> tuple[str, tuple[int, int, int]]:
    """A switch's position and its color."""
    if name == "breakers":
        return ("POPPED", _AMBER) if s.breakers_out else ("in", _DIM)
    if name == "vsi_glass":
        return ("BROKEN", _AMBER) if s.switch[name] else ("intact", _DIM)
    if name == "mags":
        return s.mags, _DIM if s.mags == "BOTH" else _GREEN
    return ("ON", _GREEN) if s.switch[name] else ("OFF", _DIM)


def place(size: tuple[int, int]) -> pygame.Rect:
    """Low in the middle, clear of the flight instruments of most panels."""
    r = pygame.Rect(0, 0, W, H)
    r.midbottom = (size[0] // 2, size[1] - 8)
    return r


def draw(surf: pygame.Surface, sc, fonts) -> dict[str, pygame.Rect]:
    """Draw it and return what can be clicked. ``fonts``: (heading, text)."""
    s, hits = sc.systems, {}
    head, body = fonts
    box = place(surf.get_size())

    def put(text, x, y, color=_TEXT, font=body, right=False):
        img = font.render(text, True, color)
        surf.blit(img, (x - img.get_width() if right else x, y))

    pygame.draw.rect(surf, _BG, box, border_radius=8)
    pygame.draw.rect(surf, _EDGE, box, 1, border_radius=8)
    x, y = box.x + 10, box.y + 8
    put("SWITCHES", x, y, _DIM, head)
    y += 22
    top = y
    for n, (name, label, key) in enumerate(s.switches):
        r = pygame.Rect(x + n // _ROWS * (_COL_W + 8), top + n % _ROWS * 21, _COL_W, 19)
        pygame.draw.rect(surf, _ROW, r, border_radius=3)
        put(key, r.x + 5, r.y + 2, _DIM)
        put(label, r.x + 20, r.y + 2)
        word, color = _state(s, name)
        put(word, r.right - 6, r.y + 2, color, right=True)
        hits[f"sw:{name}"] = r
    y = top + _ROWS * 21 + 2
    for i, (name, value, bad) in enumerate(_gauges(s, sc)):
        gx, gy = x + (i % 3) * 124, y + (i // 3) * 17
        put(name, gx, gy, _DIM)
        put(value, gx + 116, gy, _AMBER if bad else _TEXT, right=True)

    x = box.x + _LEFT_W + 26
    pygame.draw.line(surf, _EDGE, (x - 8, box.y + 8), (x - 8, box.bottom - 8))
    put("CHECKLISTS", x, box.y + 8, _DIM, head)
    for name, label, rx in (("prev", "UP", box.right - 104), ("next", "DOWN", box.right - 64)):
        r = pygame.Rect(rx, box.y + 6, 36 if name == "prev" else 52, 19)
        pygame.draw.rect(surf, _ROW, r, border_radius=3)
        put(label, r.x + 7, r.y + 2)
        hits[f"page:{name}"] = r
    y = box.y + 34
    if s.page is None:                            # what the pilot sees, to choose from
        for i, f in enumerate(FAILURES):
            w = (box.right - x - 16) // 2
            r = pygame.Rect(x + i // _LIST_ROWS * (w + 6), y + i % _LIST_ROWS * 21, w, 19)
            pygame.draw.rect(surf, _ROW, r, border_radius=3)
            put(f.sign, r.x + 5, r.y + 2)
            hits[f"list:{i}"] = r
    else:
        f = FAILURES[s.page]
        put(f.sign, x, y, _AMBER, head)
        y += 26
        for step in s.steps(s.page):
            put(step, x, y)
            y += 20
        put(f"{f.label}  ({s.page + 1} of {len(FAILURES)})", x, box.bottom - 24, _DIM)
        r = pygame.Rect(box.right - 64, box.bottom - 27, 52, 19)
        pygame.draw.rect(surf, _ROW, r, border_radius=3)
        put("LIST", r.x + 9, r.y + 2)
        hits["page:list"] = r
    hits["window"] = box
    return hits


def click(pos, s, hits) -> bool:
    """One left click; True if it was in the window."""
    for name, r in hits.items():
        if r.collidepoint(pos):
            kind, _, what = name.partition(":")
            if kind == "sw":
                s.press(what)
            elif kind == "list":
                s.open_page(int(what))
            elif kind == "page":
                s.open_page(None) if what == "list" else s.turn_page(1 if what == "next" else -1)
            return True
    return False
