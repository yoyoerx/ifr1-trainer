"""Terrain and obstacles for the GNS 430's TERRAIN option: the elevation grid, the colors and the alerts (Pilot's Guide
sec. 3.5 and 11). Also the ground the aircraft can hit (`GroundGrid`), on every panel.

``assets/basemap/terrain.bin``, made by ``datasrc/terrain_build.py`` from the USGS 100 m elevation grids, holds the highest
ground in each 30 arc-second cell of the United States, and ``ground.bin`` the average ground, finer. The obstacles come from the FAA's Digital Obstacle File
(``python -m datasrc.faa update --kinds obstacles``). For training only: never use it to stay clear of anything.
"""
from __future__ import annotations

import csv
import lzma
import math
import struct
import zlib
from array import array
from bisect import bisect_left
from collections import OrderedDict, defaultdict
from dataclasses import dataclass
from itertools import accumulate
from pathlib import Path

from navmath import Point, destination, great_circle_nm

PATH = Path(__file__).resolve().parent / "assets" / "basemap" / "terrain.bin"
GROUND_PATH = PATH.with_name("ground.bin")
MAGIC = b"TERR1\n"
CELLS = 120                         # cells along each side of a one-degree tile
STEP_FT = 20                        # elevations are kept rounded up to this
BASE_FT = -400
NO_DATA = 0xFFFF

RED_FT, YELLOW_FT = 100.0, 1000.0   # terrain higher than this far below the aircraft (Table 11-1)
RANGES_NM = (1.0, 2.0, 5.0, 10.0, 25.0, 50.0, 100.0)
OBSTACLE_RANGE_NM = 10.0            # obstacle symbols show up to this range
# minimum clearance, level and descending (Table 11-4)
CLEARANCE_FT = {"ENR": (700.0, 500.0), "TERM": (350.0, 300.0), "APR": (150.0, 100.0), "DEP": (100.0, 100.0)}
_DESCENDING_FPM = -300.0
# the guide gives no look-ahead times; these are the usual ones for this class of system
ADVISORY_S, CAUTION_S = 60.0, 30.0
_PATH_HALF_WIDTH_NM = 0.15
_MIN_GS_KT = 30.0
_LANDING_GS_KT, _LANDING_FPM = 200.0, -1200.0       # faster, or steeper down, is no approach to a runway


def pack_tile(cells) -> bytes:
    """Encode CELLS x CELLS stored values, south row first; each is kept as its step from the one before."""
    d = [(b - a) & 0xFFFF for a, b in zip([0, *cells], cells)]
    return zlib.compress(bytes(v >> 8 for v in d) + bytes(v & 255 for v in d), 9)


def unpack_tile(blob: bytes) -> array:
    raw = zlib.decompress(blob)
    n = len(raw) // 2
    return array("H", [v & 0xFFFF for v in accumulate(h << 8 | lo for h, lo in zip(raw[:n], raw[n:]))])


def write(path: Path, tiles: dict[tuple[int, int], bytes], magic: bytes = MAGIC) -> None:
    index, at = [], 0
    for (lat, lon), blob in sorted(tiles.items()):
        index.append(struct.pack("<hhII", lat, lon, at, len(blob)))
        at += len(blob)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(magic + struct.pack("<I", len(index)) + b"".join(index) + b"".join(b for _, b in sorted(tiles.items())))


class TerrainGrid:
    magic = MAGIC
    unpack = staticmethod(unpack_tile)

    def __init__(self, path: Path = PATH, keep: int = 40):
        self.path, self.keep = Path(path), keep
        self._index: dict[tuple[int, int], tuple[int, int]] = {}
        self._tiles: OrderedDict[tuple[int, int], array | None] = OrderedDict()
        try:
            with open(self.path, "rb") as f:
                if f.read(len(self.magic)) != self.magic:
                    return
                rows = f.read(12 * struct.unpack("<I", f.read(4))[0])
                base = f.tell()
        except (OSError, struct.error):
            return
        for lat, lon, at, size in struct.iter_unpack("<hhII", rows):
            self._index[lat, lon] = (base + at, size)

    def __bool__(self) -> bool:
        return bool(self._index)

    def tile(self, lat: int, lon: int) -> array | None:
        """The one-degree tile whose south-west corner is (lat, lon), or None outside the coverage."""
        key = (lat, lon)
        if key in self._tiles:
            self._tiles.move_to_end(key)
            return self._tiles[key]
        cells = None
        if key in self._index:
            at, size = self._index[key]
            try:
                with open(self.path, "rb") as f:
                    f.seek(at)
                    cells = self.unpack(f.read(size))
            except (OSError, zlib.error, lzma.LZMAError):
                cells = None
        self._tiles[key] = cells
        while len(self._tiles) > self.keep:
            self._tiles.popitem(last=False)
        return cells

    def elevation_ft(self, pos) -> float | None:
        """The highest ground in the cell at ``pos``; None where there is no data."""
        lat, lon = pos.lat, pos.lon
        i, j = math.floor(lat), math.floor(lon)
        cells = self.tile(i, j)
        if cells is None:
            return None
        v = cells[min(CELLS - 1, int((lat - i) * CELLS)) * CELLS + min(CELLS - 1, int((lon - j) * CELLS))]
        return None if v == NO_DATA else BASE_FT + STEP_FT * v


# ground.bin: 15 arc-second cells in steps of 40 ft where the ground is rough, else 30 and 20
GROUND_STEP_FT = {240: 40, 120: 20}
_LZMA = {"format": lzma.FORMAT_RAW, "filters": [{"id": lzma.FILTER_LZMA2, "preset": 9}]}


def pack_ground(rows) -> bytes:
    """Encode a square list of rows of stored values, south first; each is kept as its step from its western neighbor."""
    d = [(b - a) & 0xFFFF for row in rows for a, b in zip([0, *row], row)]
    return lzma.compress(bytes(v >> 8 for v in d) + bytes(v & 255 for v in d), **_LZMA)


def unpack_ground(blob: bytes) -> array:
    raw = lzma.decompress(blob, **_LZMA)
    size = len(raw) // 2
    d = [h << 8 | lo for h, lo in zip(raw[:size], raw[size:])]
    n = math.isqrt(size)
    out = array("H")
    for i in range(0, size, n):
        out.extend(v & 0xFFFF for v in accumulate(d[i:i + n]))
    return out


class GroundGrid(TerrainGrid):
    """The average height of the ground, for what the aircraft can hit: `TerrainGrid` has only the highest point of a cell,
    which in the mountains is far above the valley next to it."""
    magic = b"GRND1\n"
    unpack = staticmethod(unpack_ground)

    def __init__(self, path: Path = GROUND_PATH, keep: int = 9):
        super().__init__(path, keep)

    def _cell_ft(self, lat: float, lon: float) -> float | None:
        i, j = math.floor(lat), math.floor(lon)
        cells = self.tile(i, j)
        if cells is None:
            return None
        n = math.isqrt(len(cells))
        v = cells[min(n - 1, int((lat - i) * n)) * n + min(n - 1, int((lon - j) * n))]
        return None if v == NO_DATA else BASE_FT + GROUND_STEP_FT[n] * v

    def elevation_ft(self, pos) -> float | None:
        """The ground at ``pos``, blended from the four cells around it; None where there is no data."""
        cells = self.tile(math.floor(pos.lat), math.floor(pos.lon))
        if cells is None:
            return None
        n = math.isqrt(len(cells))
        y, x = pos.lat * n - 0.5, pos.lon * n - 0.5
        r, c = math.floor(y), math.floor(x)
        total = 0.0
        for dr, wr in ((0, 1.0 - (y - r)), (1, y - r)):
            for dc, wc in ((0, 1.0 - (x - c)), (1, x - c)):
                e = self._cell_ft((r + dr + 0.5) / n, (c + dc + 0.5) / n)
                if e is None:                                  # at the edge of the data: this cell alone
                    return self._cell_ft(pos.lat, pos.lon)
                total += wr * wc * e
        return total


def color_table(alt_ft: float) -> list[int]:
    """Stored value -> 0 black, 1 yellow, 2 red for an aircraft at ``alt_ft``."""
    red, yellow = alt_ft - RED_FT, alt_ft - YELLOW_FT
    return [2 if e >= red else 1 if e >= yellow else 0 for e in range(BASE_FT, 25000, STEP_FT)]


def severity(top_ft: float, alt_ft: float) -> int:
    return 2 if top_ft >= alt_ft - RED_FT else 1 if top_ft >= alt_ft - YELLOW_FT else 0


# --------------------------------------------------------------------------- obstacles
@dataclass(slots=True, frozen=True)
class Obstacle:
    pos: Point
    agl_ft: float
    msl_ft: float
    lighted: bool


class Obstacles:
    """Obstacles of 200 ft and more, in half-degree bins."""
    _BIN = 2

    def __init__(self, items=(), effective: str = ""):
        self.effective = effective
        self._bins: dict[tuple[int, int], list[Obstacle]] = defaultdict(list)
        for o in items:
            self._bins[self._bin(o.pos.lat, o.pos.lon)].append(o)

    def _bin(self, lat: float, lon: float) -> tuple[int, int]:
        return math.floor(lat * self._BIN), math.floor(lon * self._BIN)

    def __bool__(self) -> bool:
        return bool(self._bins)

    def near(self, pos, radius_nm: float) -> list[Obstacle]:
        dlat = radius_nm / 60.0
        dlon = dlat / max(0.05, math.cos(math.radians(pos.lat)))
        (r0, c0), (r1, c1) = self._bin(pos.lat - dlat, pos.lon - dlon), self._bin(pos.lat + dlat, pos.lon + dlon)
        return [o for r in range(r0, r1 + 1) for c in range(c0, c1 + 1) for o in self._bins.get((r, c), ())
                if abs(o.pos.lat - pos.lat) <= dlat and abs(o.pos.lon - pos.lon) <= dlon]

    @classmethod
    def load(cls, path: Path) -> "Obstacles":
        """Read ``obstacles.csv`` as written by `datasrc.faa`: lat, lon, AGL, MSL, lighted."""
        try:
            with open(path, newline="", encoding="utf-8") as f:
                rows = csv.reader(f)
                head = next(rows, [])
                return cls((Obstacle(Point(float(a), float(b)), float(c), float(d), e == "1") for a, b, c, d, e in rows),
                           head[-1] if head else "")
        except (OSError, ValueError):
            return cls()


# --------------------------------------------------------------------------- alerts
@dataclass(slots=True, frozen=True)
class Alert:
    kind: str                       # "terrain", "obstacle" or "pda"
    caution: bool                   # else an advisory
    points: tuple = ()              # potential impact points

    @property
    def text(self) -> str:
        if self.kind == "pda":
            return "TOO LOW - TERRAIN"
        return f"{self.kind.upper()} {'AHEAD' if self.caution else 'ADVISORY'}"


# Figure 11-5: distance from the runway threshold (nm), height above the ground (ft)
_PDA = ((0.5, 0.0), (1.0, 130.0), (2.0, 230.0), (3.0, 290.0), (4.0, 325.0), (5.0, 350.0), (7.0, 370.0), (10.0, 387.0),
        (11.5, 400.0), (13.0, 450.0), (14.0, 530.0), (14.5, 600.0), (15.0, 700.0))


def pda_floor_ft(dist_nm: float) -> float:
    """How low above the ground is too low, this far from the runway threshold (premature descent alert)."""
    if not 0.5 < dist_nm <= 15.0:
        return 0.0
    i = max(1, bisect_left([d for d, _ in _PDA], dist_nm))
    (x0, y0), (x1, y1) = _PDA[i - 1], _PDA[i]
    return y0 + (y1 - y0) * (dist_nm - x0) / (x1 - x0)


def look_ahead(grid: TerrainGrid, obstacles: Obstacles, pos, track_deg: float, gs_kt: float, alt_ft: float, vs_fpm: float,
               phase: str = "ENR", *, threshold_nm: float | None = None) -> Alert | None:
    """The alert now in force, the worst one first. ``track_deg`` is true; ``threshold_nm`` is the distance to the runway
    of the destination, when one is known."""
    if gs_kt < _MIN_GS_KT:
        return None
    ground = grid.elevation_ft(pos)
    agl = alt_ft - ground if ground is not None else None
    if threshold_nm is not None and agl is not None and (
            (agl < 200.0 and threshold_nm < 0.5) or (agl < 125.0 and threshold_nm < 1.0)):
        return None                                                     # landing
    level, descending = CLEARANCE_FT.get(phase, CLEARANCE_FT["ENR"])
    need = descending if vs_fpm < _DESCENDING_FPM else level
    reach = gs_kt * ADVISORY_S / 3600.0
    landing = gs_kt <= _LANDING_GS_KT and vs_fpm >= _LANDING_FPM
    if threshold_nm is not None and threshold_nm < 5.0 and landing:
        reach = min(reach, max(0.0, threshold_nm - 1.0))                # the runway itself is no obstacle
    n = max(1, math.ceil(reach / 0.25))
    hits: dict[str, list] = {"terrain": [], "obstacle": []}
    path = []
    for i in range(1, n + 1):
        d = reach * i / n
        if d <= 0.0:
            break
        t = d / gs_kt * 3600.0
        path.append((d, t, alt_ft + vs_fpm * t / 60.0, destination(pos, track_deg, d)))
    for d, t, h, p in path:
        e = grid.elevation_ft(p)
        # The grid holds the highest point of cells half a mile across, not the ground under the path. The unit has a finer
        # airport terrain database; here, close to a runway, that margin stands in for the clearance.
        if e is not None and h - e < (0.0 if phase == "APR" else need):
            hits["terrain"].append((t, p))
    for o in obstacles.near(pos, reach + _PATH_HALF_WIDTH_NM) if obstacles and path else ():
        d, t, h, p = min(path, key=lambda q: great_circle_nm(q[3], o.pos))
        if great_circle_nm(p, o.pos) <= max(_PATH_HALF_WIDTH_NM, reach / n / 2) and h - o.msl_ft < need:
            hits["obstacle"].append((t, o.pos))
    found = [Alert(kind, min(h)[0] <= CAUTION_S, tuple(p for _, p in sorted(h)[:5])) for kind, h in hits.items() if h]
    if found:
        return max(found, key=lambda a: a.caution)
    if threshold_nm is not None and agl is not None and vs_fpm < 0 and agl < pda_floor_ft(threshold_nm):
        return Alert("pda", False)
    return None


class TerrainUnit:
    """What a GNS 430 with TERRAIN installed adds: the page's settings, and the alerting, once a second."""

    def __init__(self, grid: TerrainGrid | None = None, obstacles: Obstacles | None = None):
        self.grid = TerrainGrid() if grid is None else grid
        self.obstacles = Obstacles() if obstacles is None else obstacles
        self.inhibited = False
        self.wide = False                   # the 360 degree view, else 120 degrees ahead
        self.aviation = True                # airports, navaids and the plan on the page
        self.range_nm = 10.0
        self.alt_ft = 0.0
        self.alert: Alert | None = None
        self.popup = False                  # the alert's window is up
        self._acked: tuple | None = None
        self._available = False
        self._wait = 0.0

    @property
    def failed(self) -> bool:
        return not self.grid

    @property
    def available(self) -> bool:
        return self._available and not self.failed

    def status(self) -> tuple[str, str]:
        """The annunciator at the lower left (Tables 11-2 and 11-3): text, and fail / white / advisory / caution."""
        if self.failed:
            return "TER FAIL", "fail"
        if self.inhibited:
            return "TER INHB", "white"
        if not self._available:
            return "TER N/A", "white"
        if self.alert is not None:
            return "TERRAIN", "caution" if self.alert.caution else "advisory"
        return "", ""

    def lose_position(self) -> None:
        """No GPS position: TER N/A, and no alerts."""
        self._available, self.alert, self.popup = False, None, False

    def step_range(self, step: int) -> None:
        i = min(range(len(RANGES_NM)), key=lambda k: abs(RANGES_NM[k] - self.range_nm))
        self.range_nm = RANGES_NM[max(0, min(len(RANGES_NM) - 1, i + step))]

    def acknowledge(self) -> None:
        self.popup = False
        if self.alert is not None:
            self._acked = (self.alert.kind, self.alert.caution)

    def update(self, pos, track_deg: float, gs_kt: float, alt_ft: float, vs_fpm: float, phase: str,
               threshold_nm: float | None, dt: float | None, *, page_shown: bool = False) -> None:
        self.alt_ft = alt_ft
        self._wait -= dt if dt is not None else 1.0
        if self._wait <= 0.0:
            self._wait = 1.0
            self._available = self.grid.elevation_ft(pos) is not None
            new = None if self.inhibited or not self.available else look_ahead(
                self.grid, self.obstacles, pos, track_deg, gs_kt, alt_ft, vs_fpm, phase, threshold_nm=threshold_nm)
            if new is None:
                self._acked, self.popup = None, False
            elif self.alert is None or (new.kind, new.caution) != (self.alert.kind, self.alert.caution):
                # an alert that only gets better, or one already acknowledged, does not ask again
                seen = self._acked is not None and self._acked[0] == new.kind and self._acked[1] >= new.caution
                self.popup = not seen
            self.alert = new
        if page_shown:
            if self.popup:
                self.acknowledge()
            hit = self.alert.points if self.alert is not None and self.alert.kind != "pda" else ()
            if hit:                          # the page zooms in to the closest impact point (sec. 3.5)
                d = great_circle_nm(pos, hit[0])
                if self._zoomed != self.alert.kind:
                    self.range_nm = min(self.range_nm, next(r for r in RANGES_NM if r >= min(d, 100.0)))
                    self._zoomed = self.alert.kind
            else:
                self._zoomed = ""

    _zoomed = ""


__all__ = ["TerrainGrid", "GroundGrid", "Obstacles", "Obstacle", "Alert", "look_ahead", "color_table", "severity", "pda_floor_ft",
           "TerrainUnit", "RANGES_NM", "OBSTACLE_RANGE_NM", "CELLS", "NO_DATA", "pack_tile", "unpack_tile", "write"]
