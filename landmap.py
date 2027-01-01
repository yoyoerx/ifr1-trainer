"""The land under the GNS 430's Map page (its Pilot's Guide calls it the basemap): water, borders, roads, railroads and towns.

One file, ``assets/basemap/land.bin``, made by ``datasrc/landmap_build.py`` from public-domain USGS and Natural Earth
data and shipped with the trainer, since none of it goes out of date the way nav data does. The land is cut into square
tiles in three levels of detail; a tile is read when it is first asked for. Situational awareness only, as on the unit.
"""
from __future__ import annotations

import struct
import sys
import zlib
from array import array
from collections import OrderedDict
from dataclasses import dataclass
from pathlib import Path

PATH = Path(__file__).resolve().parent / "assets" / "basemap" / "land.bin"
MAGIC = b"LAND1\n"
UNITS = 30000                       # steps across a tile
#        tile size (deg), widest map range (nm) this level is for
LEVELS = ((1.0, 50.0), (4.0, 200.0), (16.0, 2000.0))

# what a shape is; the order is also the order in which they are painted
(OCEAN, ISLAND, LAKE, LAKE_ISLAND, RIVER, STATE, BORDER, LOCAL_ROAD, LOCAL_HWY, NATIONAL_HWY, RAILROAD, FREEWAY,
 CITY_S, CITY_M, CITY_L) = range(15)
AREAS = frozenset((OCEAN, ISLAND, LAKE, LAKE_ISLAND))
CITIES = frozenset((CITY_S, CITY_M, CITY_L))


@dataclass(slots=True)
class Shape:
    kind: int
    name: str
    lons: array                     # degrees, float
    lats: array
    box: tuple[float, float, float, float]          # west, south, east, north


def tile_of(lat: float, lon: float, level: int) -> tuple[int, int]:
    size = LEVELS[level][0]
    return int((lon + 180.0) // size), int((lat + 90.0) // size)


def pack_tile(shapes: list[tuple[int, str, list[tuple[int, int]]]]) -> bytes:
    """Encode shapes given as (kind, name, [(x, y) in tile units]); used by the builder and the tests."""
    names = sorted({n for _, n, _ in shapes})
    text = "\n".join(names).encode()
    out = [struct.pack("<HH", len(shapes), len(text)), text]
    out += [struct.pack("<BHH", k, names.index(n), len(p)) for k, n, p in shapes]
    pts = array("h", (v for _, _, p in shapes for xy in p for v in xy))
    if sys.byteorder == "big":
        pts.byteswap()
    return zlib.compress(b"".join(out) + pts.tobytes(), 9)


def unpack_tile(blob: bytes, key: tuple[int, int, int]) -> list[Shape]:
    level, col, row = key
    raw = zlib.decompress(blob)
    n, text_len = struct.unpack_from("<HH", raw)
    names = raw[4:4 + text_len].decode().split("\n")
    heads = list(struct.iter_unpack("<BHH", raw[4 + text_len:4 + text_len + 5 * n]))
    pts = array("h")
    pts.frombytes(raw[4 + text_len + 5 * n:])
    if sys.byteorder == "big":
        pts.byteswap()
    size = LEVELS[level][0]
    west, south, k = col * size - 180.0, row * size - 90.0, size / UNITS
    out, at = [], 0
    for kind, name, count in heads:
        lons = array("d", [west + k * v for v in pts[at:at + 2 * count:2]])
        lats = array("d", [south + k * v for v in pts[at + 1:at + 2 * count:2]])
        at += 2 * count
        out.append(Shape(kind, names[name], lons, lats, (min(lons), min(lats), max(lons), max(lats))))
    return out


def write(path: Path, tiles: dict[tuple[int, int, int], bytes]) -> None:
    index, at = [], 0
    for (level, col, row), blob in sorted(tiles.items()):
        index.append(struct.pack("<BHHII", level, col, row, at, len(blob)))
        at += len(blob)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(MAGIC + struct.pack("<I", len(index)) + b"".join(index) + b"".join(b for _, b in sorted(tiles.items())))


class LandMap:
    """Reads tiles on demand and keeps the last few."""

    def __init__(self, path: Path = PATH, keep: int = 48):
        self.path, self.keep = Path(path), keep
        self._index: dict[tuple[int, int, int], tuple[int, int]] = {}
        self._tiles: OrderedDict[tuple[int, int, int], list[Shape]] = OrderedDict()
        try:
            with open(self.path, "rb") as f:
                if f.read(len(MAGIC)) != MAGIC:
                    return
                n = struct.unpack("<I", f.read(4))[0]
                rows = f.read(13 * n)
                base = f.tell()
        except (OSError, struct.error):
            return                                          # no land map: the page shows only aviation data
        for level, col, row, at, size in struct.iter_unpack("<BHHII", rows):
            self._index[level, col, row] = (base + at, size)

    def __bool__(self) -> bool:
        return bool(self._index)

    @staticmethod
    def level_for(range_nm: float) -> int:
        return next((i for i, (_, widest) in enumerate(LEVELS) if range_nm <= widest), len(LEVELS) - 1)

    def tile(self, key: tuple[int, int, int]) -> list[Shape]:
        if key in self._tiles:
            self._tiles.move_to_end(key)
            return self._tiles[key]
        shapes: list[Shape] = []
        if key in self._index:
            at, size = self._index[key]
            try:
                with open(self.path, "rb") as f:
                    f.seek(at)
                    shapes = unpack_tile(f.read(size), key)
            except (OSError, zlib.error, struct.error):
                shapes = []
        self._tiles[key] = shapes
        while len(self._tiles) > self.keep:
            self._tiles.popitem(last=False)
        return shapes

    def shapes(self, west: float, south: float, east: float, north: float, range_nm: float) -> list[Shape]:
        """Everything that may touch the box, in painting order. ``range_nm`` picks the level of detail."""
        level = self.level_for(range_nm)
        (c0, r0), (c1, r1) = tile_of(max(south, -90.0), west, level), tile_of(min(north, 89.999), east, level)
        cols = round(360.0 / LEVELS[level][0])
        found = []
        for c in range(c0, min(c1, c0 + cols - 1) + 1):
            for r in range(r0, r1 + 1):
                for s in self.tile((level, c % cols, r)):
                    b = s.box
                    if c != c % cols or (b[0] <= east and b[2] >= west and b[1] <= north and b[3] >= south):
                        found.append(s)
        found.sort(key=lambda s: s.kind)
        return found


__all__ = ["LandMap", "Shape", "LEVELS", "AREAS", "CITIES", "OCEAN", "ISLAND", "LAKE", "LAKE_ISLAND", "RIVER", "STATE",
           "BORDER", "LOCAL_ROAD", "LOCAL_HWY", "NATIONAL_HWY", "RAILROAD", "FREEWAY", "CITY_S", "CITY_M", "CITY_L",
           "pack_tile", "unpack_tile", "write", "tile_of"]
