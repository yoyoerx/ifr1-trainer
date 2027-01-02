"""restart_window.py - the window that offers to fly the approach again (``\\``), and the line that says what was chosen.

The choices are in `main.World.restart_choices`; this only draws them and finds what a click hit.
"""
from __future__ import annotations

import pygame

W, ROW = 560, 24
_BG, _EDGE, _TEXT, _DIM, _ROW = (18, 20, 23), (104, 110, 116), (236, 236, 228), (150, 156, 162), (38, 42, 47)
_AMBER = (255, 176, 40)


def draw(surf: pygame.Surface, title: str, choices, why_not: str, fonts) -> dict:
    """``choices``: the text of each, numbered from 1. Without any, ``why_not`` says why. Returns what can be clicked."""
    head, body = fonts
    lines = list(choices) or [""]
    box = pygame.Rect(0, 0, W, 62 + ROW * len(lines))
    box.center = (surf.get_width() // 2, surf.get_height() // 2 + 124)
    box.bottom = min(box.bottom, surf.get_height() - 8)
    pygame.draw.rect(surf, _BG, box, border_radius=8)
    pygame.draw.rect(surf, _EDGE, box, 1, border_radius=8)
    surf.blit(head.render(title, True, _TEXT), (box.x + 12, box.y + 9))
    hits, y = {}, box.y + 32
    if not choices:
        surf.blit(body.render(why_not, True, _AMBER), (box.x + 12, y + 3))
    for n, text in enumerate(choices):
        r = pygame.Rect(box.x + 10, y, W - 20, ROW - 3)
        pygame.draw.rect(surf, _ROW, r, border_radius=3)
        surf.blit(body.render(str(n + 1), True, _DIM), (r.x + 6, y + 3))
        surf.blit(body.render(text, True, _TEXT), (r.x + 24, y + 3))
        hits[n] = r
        y += ROW
    foot = "Press the number, or click. Esc closes." if choices else "Esc closes."
    surf.blit(body.render(foot, True, _DIM), (box.x + 12, box.bottom - 22))
    hits["window"] = box
    return hits


def draw_note(surf: pygame.Surface, text: str, fonts) -> None:
    img = fonts[0].render(text, True, _AMBER)
    r = img.get_rect(midtop=(surf.get_width() // 2, 36)).inflate(24, 12)
    pygame.draw.rect(surf, _BG, r, border_radius=6)
    pygame.draw.rect(surf, _EDGE, r, 1, border_radius=6)
    surf.blit(img, img.get_rect(center=r.center))
