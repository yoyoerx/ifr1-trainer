"""Grid MORA from the CIFP (section A.S): the FAA's minimum off-route altitude per degree square."""

from __future__ import annotations

import math
from pathlib import Path

from navdata.cifp import iter_lines
from navmath import Point


def parse_mora(source) -> dict[tuple[int, int], int]:
    """``(south edge, west edge) -> feet``. Each record carries 30 squares going east."""
    grid: dict[tuple[int, int], int] = {}
    for ln in iter_lines(source):
        if ln[:1] != "S" or ln[4:6] != "AS":
            continue
        try:
            lat = int(ln[14:16]) * (-1 if ln[13] == "S" else 1)
            lon = int(ln[17:20]) * (-1 if ln[16] == "W" else 1)
        except ValueError:
            continue
        for i in range(30):
            v = ln[30 + 3 * i:33 + 3 * i]
            if v.isdigit():
                grid[lat, lon + i] = int(v) * 100
    return grid


def mora_at(grid: dict, pos: Point) -> int | None:
    return grid.get((math.floor(pos.lat), math.floor(pos.lon)))


def load(db_cycle: str, root: Path) -> dict[tuple[int, int], int]:
    p = root / "faa" / db_cycle / "FAACIFP18"
    return parse_mora(p) if p.exists() else {}
