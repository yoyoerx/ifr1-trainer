"""Make ``assets/basemap/land.bin`` (`landmap.py`) from public-domain map data. Only needed to remake that file:

    pip install shapely
    python -m datasrc.landmap_build DOWNLOAD_DIR

The first run downloads about 400 MB into DOWNLOAD_DIR. The United States comes from the USGS 1:1,000,000-scale National
Atlas layers, Canada and Mexico from Natural Earth 1:10m.
"""
from __future__ import annotations

import io
import math
import struct
import sys
import tarfile
import urllib.request
import zipfile
from collections import defaultdict
from pathlib import Path

import landmap as lm
from .shp import read_dbf

_USGS = "https://prd-tnm.s3.amazonaws.com/StagedProducts/Small-scale/data/"
_NE = "https://naturalearth.s3.amazonaws.com/"
SOURCES = {
    "wtrbdyp010g": _USGS + "Hydrography/wtrbdyp010g.shp_nt00886.tar.gz",
    "streaml010g": _USGS + "Hydrography/streaml010g.shp_nt00885.tar.gz",
    "roadtrl010g": _USGS + "Transportation/roadtrl010g.shp_nt00920.tar.gz",
    "railrdl010g": _USGS + "Transportation/railrdl010g.shp_nt00917.tar.gz",
    "nationp010g": _USGS + "Boundaries/nationp010g.shp_nt00936.tar.gz",
    "polbndl_usa": _USGS + "Boundaries/polbndl_usa.shp_nt00903.tar.gz",
    "citiesx010g": _USGS + "Boundaries/citiesx010g_shp_nt00962.tar.gz",
    "ne_10m_admin_0_countries": _NE + "10m_cultural/ne_10m_admin_0_countries.zip",
    "ne_10m_admin_0_boundary_lines_land": _NE + "10m_cultural/ne_10m_admin_0_boundary_lines_land.zip",
    "ne_10m_admin_1_states_provinces_lines": _NE + "10m_cultural/ne_10m_admin_1_states_provinces_lines.zip",
    "ne_10m_roads_north_america": _NE + "10m_cultural/ne_10m_roads_north_america.zip",
    "ne_10m_railroads_north_america": _NE + "10m_cultural/ne_10m_railroads_north_america.zip",
    "ne_10m_populated_places": _NE + "10m_cultural/ne_10m_populated_places.zip",
    "ne_10m_lakes": _NE + "10m_physical/ne_10m_lakes.zip",
    "ne_10m_lakes_north_america": _NE + "10m_physical/ne_10m_lakes_north_america.zip",
    "ne_10m_rivers_lake_centerlines": _NE + "10m_physical/ne_10m_rivers_lake_centerlines.zip",
}
AREA = (-180.0, 15.0, -50.0, 72.0)                    # the land covered: west, south, east, north
_TOL = (0.0006, 0.006, 0.05)                          # simplified to this many degrees, per level
_MIN_LAKE = (0.15, 6.0, 250.0)                        # square miles
_MIN_ORDER = (4, 6, 7)                                # Strahler stream order
_KINDS = (                                            # what each level keeps, besides lakes and rivers
    frozenset(range(15)),
    frozenset(range(15)) - {lm.LOCAL_ROAD, lm.LOCAL_HWY, lm.CITY_S},
    frozenset(range(15)) - {lm.LOCAL_ROAD, lm.LOCAL_HWY, lm.NATIONAL_HWY, lm.RAILROAD, lm.CITY_S, lm.CITY_M},
)
_SQ_MI_PER_SQ_DEG = 69.0 * 69.0


def fetch(name: str, folder: Path) -> tuple[bytes, bytes]:
    """The .shp and .dbf of a source, downloaded once."""
    shp, dbf = folder / f"{name}.shp", folder / f"{name}.dbf"
    if not (shp.exists() and dbf.exists()):
        folder.mkdir(parents=True, exist_ok=True)
        print("downloading", name)
        with urllib.request.urlopen(SOURCES[name], timeout=600) as r:
            blob = r.read()
        if SOURCES[name].endswith(".zip"):
            with zipfile.ZipFile(io.BytesIO(blob)) as z:
                files = {n.rsplit(".", 1)[-1]: z.read(n) for n in z.namelist() if n.endswith((".shp", ".dbf"))}
        else:
            with tarfile.open(fileobj=io.BytesIO(blob)) as t:
                files = {m.name.rsplit(".", 1)[-1]: t.extractfile(m).read() for m in t if m.name.endswith((".shp", ".dbf"))}
        shp.write_bytes(files["shp"])
        dbf.write_bytes(files["dbf"])
    return shp.read_bytes(), dbf.read_bytes()


def parts(data: bytes) -> list[list[list[tuple[float, float]]]]:
    """Per record, its parts (points, lines or rings) as (lon, lat) lists."""
    pos, out = 100, []
    while pos < len(data):
        size = struct.unpack_from(">i", data, pos + 4)[0] * 2
        c = data[pos + 8:pos + 8 + size]
        pos += 8 + size
        kind = struct.unpack_from("<i", c)[0]
        if kind in (1, 11, 21):
            out.append([[struct.unpack_from("<2d", c, 4)]])
        elif kind in (3, 5, 13, 15, 23, 25):
            n, m = struct.unpack_from("<2i", c, 36)
            starts = [*struct.unpack_from(f"<{n}i", c, 44), m]
            v = struct.unpack_from(f"<{2 * m}d", c, 44 + 4 * n)
            pts = list(zip(v[::2], v[1::2]))
            out.append([pts[starts[i]:starts[i + 1]] for i in range(n)])
        else:
            out.append([])
    return out


def _clean(text: str) -> str:
    text = text.replace("\x00", "").strip()
    return "" if text in ("UNK", "-999") else text


class Collector:
    def __init__(self):
        from shapely.geometry import box
        self.window = box(*AREA)
        self.lines: dict[tuple, list] = defaultdict(list)      # (kind, name, rank) -> [linestring]
        self.areas: list[tuple] = []                           # (kind, name, sq mi, polygon)
        self.cities: list[tuple] = []                          # (kind, name, lon, lat)

    def source(self, name: str, folder: Path):
        shp, dbf = fetch(name, folder)
        print("reading", name)
        return zip(parts(shp), read_dbf(dbf))

    def line(self, kind: int, name: str, rank: int, pieces) -> None:
        for p in pieces:
            if len(p) > 1 and any(AREA[0] <= x <= AREA[2] and AREA[1] <= y <= AREA[3] for x, y in p):
                self.lines[kind, name, rank].append(p)

    @staticmethod
    def polygon(rings):
        """Outer rings run clockwise in a shapefile, holes the other way."""
        from shapely import make_valid
        from shapely.geometry import Polygon
        from shapely.ops import unary_union
        outer = [Polygon(r) for r in rings if len(r) > 3 and _signed(r) < 0]
        holes = [Polygon(r) for r in rings if len(r) > 3 and _signed(r) > 0]
        shape = unary_union([make_valid(p) for p in outer])
        return shape.difference(unary_union([make_valid(p) for p in holes])) if holes else shape

    def area(self, kind: int, name: str, rings) -> None:
        shape = self.polygon(rings)
        if not shape.is_empty and shape.intersects(self.window):
            size = shape.area * _SQ_MI_PER_SQ_DEG * math.cos(math.radians(shape.centroid.y))
            self.areas.append((kind, name, size, shape))


def _signed(ring) -> float:
    return sum(a[0] * b[1] - b[0] * a[1] for a, b in zip(ring, ring[1:])) / 2


def _city(population: float) -> int:
    """The unit's classes: large over 200,000 people, medium over 50,000 (Pilot's Guide sec. 3.4)."""
    return lm.CITY_L if population > 200_000 else lm.CITY_M if population > 50_000 else lm.CITY_S


def collect(folder: Path) -> tuple[Collector, object]:
    from shapely.ops import unary_union
    c = Collector()
    for rings, r in c.source("wtrbdyp010g", folder):
        if r["Feature"] in ("Lake", "Reservoir", "Stream", "Canal") and float(r["Area_sq_mi"]) >= _MIN_LAKE[0]:
            c.area(lm.LAKE, _clean(r["Name"]).upper(), rings)
    for pieces, r in c.source("streaml010g", folder):
        order = int(r["Strahler"])
        if r["Feature"] in ("Stream", "Artificial Path", "Stream Intermittent") and order >= _MIN_ORDER[0]:
            c.line(lm.RIVER, _clean(r["Name"]).upper(), order, pieces)
    for pieces, r in c.source("roadtrl010g", folder):
        if r["PRE_TYPE"] == "Interstate":
            c.line(lm.FREEWAY, f"I-{r['NAME']}", 0, pieces)
        elif r["PRE_TYPE"] == "US Route":
            c.line(lm.NATIONAL_HWY, f"US-{r['NAME']}", 0, pieces)
        elif r["PRE_TYPE"] in ("State Route", "VI Route"):
            c.line(lm.LOCAL_HWY, f"{r['STATE']}-{r['NAME']}", 0, pieces)
        else:
            c.line(lm.LOCAL_ROAD, _clean(r["PRIME_NAME"]).upper(), 0, pieces)
    for pieces, _ in c.source("railrdl010g", folder):
        c.line(lm.RAILROAD, "", 0, pieces)
    for pieces, r in c.source("polbndl_usa", folder):
        if r["use"] == "26":
            c.line(lm.STATE, "", 0, pieces)
    for point, r in c.source("citiesx010g", folder):
        if point and r["FEATURE"] != "Census":
            c.cities.append((_city(float(r["POP_2010"])), r["NAME"].upper(), *point[0][0]))

    # Canada and Mexico
    land = [c.polygon(rings) for rings, r in c.source("nationp010g", folder)]
    for rings, r in c.source("ne_10m_admin_0_countries", folder):
        if r["ADM0_A3"] not in ("USA", "PRI", "VIR"):
            shape = c.polygon(rings)
            if shape.intersects(c.window):
                land.append(shape.intersection(c.window))
    usa = unary_union([s.buffer(0.02).simplify(0.02) for s in land[:6]])
    from shapely.geometry import LineString, Point
    from shapely.prepared import prep
    inside = prep(usa)

    def abroad(pieces):
        return [p for p in pieces if len(p) > 1 and not inside.contains(LineString(p))]

    for pieces, r in c.source("ne_10m_admin_0_boundary_lines_land", folder):
        c.line(lm.BORDER, "", 0, pieces)
    for pieces, r in c.source("ne_10m_admin_1_states_provinces_lines", folder):
        if r["ADM0_A3"] in ("CAN", "MEX") and r["FEATURECLA"].startswith("Admin-1 boundary"):
            c.line(lm.STATE, "", 0, pieces)
    for pieces, r in c.source("ne_10m_roads_north_america", folder):
        if r["country"] in ("Canada", "Mexico"):
            kind = lm.FREEWAY if r["type"] in ("Freeway", "Tollway") else \
                lm.NATIONAL_HWY if r["type"] == "Primary" else lm.LOCAL_HWY
            if r["type"] != "Ferry":
                c.line(kind, _clean(r["number"]), 0, pieces)
    for pieces, _ in c.source("ne_10m_railroads_north_america", folder):
        c.line(lm.RAILROAD, "", 0, abroad(pieces))
    for pieces, r in c.source("ne_10m_rivers_lake_centerlines", folder):
        c.line(lm.RIVER, _clean(r["name"]).upper(), 7, abroad(pieces))
    for name in ("ne_10m_lakes", "ne_10m_lakes_north_america"):
        for rings, r in c.source(name, folder):
            if rings and not inside.contains(Point(rings[0][0])):
                c.area(lm.LAKE, _clean(r["name"]).upper(), rings)
    for point, r in c.source("ne_10m_populated_places", folder):
        x, y = point[0][0]
        if AREA[0] <= x <= AREA[2] and AREA[1] <= y <= AREA[3] and not inside.contains(Point(x, y)):
            c.cities.append((_city(float(r["POP_MAX"])), _clean(r["NAMEASCII"]).upper(), x, y))
    return c, land


def _polygons(shape) -> list:
    if shape.geom_type == "Polygon":
        return [shape] if not shape.is_empty else []
    return [p for g in getattr(shape, "geoms", ()) for p in _polygons(g)]


def _linestrings(shape) -> list:
    if shape.geom_type == "LineString":
        return [shape] if not shape.is_empty else []
    return [p for g in getattr(shape, "geoms", ()) for p in _linestrings(g)]


def tiles_of(c: Collector, land) -> dict[tuple[int, int, int], bytes]:
    from shapely import STRtree, clip_by_rect, make_valid
    from shapely.geometry import MultiLineString, box
    from shapely.ops import linemerge, unary_union

    print("joining lines")
    merged = [(k, n, rank, linemerge(MultiLineString(ps)) if len(ps) > 1 else MultiLineString(ps))
              for (k, n, rank), ps in c.lines.items()]
    out: dict[tuple[int, int, int], bytes] = {}
    for level, (size, _) in enumerate(lm.LEVELS):
        tol, k = _TOL[level], lm.UNITS / size
        print("level", level)
        shapes = []                                                        # (kind, name, geometry)
        for kind, name, rank, g in merged:
            if kind in _KINDS[level] and (kind != lm.RIVER or rank >= _MIN_ORDER[level]):
                shapes += [(kind, name, p.simplify(tol)) for p in _linestrings(g)
                           if level == 0 or p.length > 4 * tol]
        for kind, name, sq_mi, g in c.areas:
            if sq_mi >= _MIN_LAKE[level]:
                shapes.append((kind, name, make_valid(g.simplify(tol))))
        ground = [q for s in land for p in _polygons(s) if level == 0 or p.area > (2 * tol) ** 2
                  for q in _polygons(make_valid(p.simplify(tol)))]
        near_ground, near = STRtree(ground), STRtree([s[2] for s in shapes])
        towns = defaultdict(list)
        for kind, name, x, y in c.cities:
            if kind in _KINDS[level]:
                towns[lm.tile_of(y, x, level)].append((kind, name, x, y))
        (c0, r0), (c1, r1) = lm.tile_of(AREA[1], AREA[0], level), lm.tile_of(AREA[3] - 1e-6, AREA[2] - 1e-6, level)
        for col in range(c0, c1 + 1):
            for row in range(r0, r1 + 1):
                w, s = col * size - 180.0, row * size - 90.0
                cell = box(w, s, w + size, s + size)

                def grid(coords):
                    pts = []
                    for x, y in coords:
                        p = (max(0, min(lm.UNITS, round((x - w) * k))), max(0, min(lm.UNITS, round((y - s) * k))))
                        if not pts or pts[-1] != p:
                            pts.append(p)
                    return pts

                rows = []

                def areas(shape, kind, name):
                    for p in _polygons(shape):
                        ring = grid(p.exterior.coords)
                        if len(ring) > 3:
                            rows.append((kind, name, ring[:-1]))
                            rows.extend((kind + 1, "", h[:-1]) for h in (grid(i.coords) for i in p.interiors) if len(h) > 3)

                dry = [clip_by_rect(ground[i], w, s, w + size, s + size) for i in near_ground.query(cell)]
                areas(cell.difference(unary_union([make_valid(d) for d in dry])), lm.OCEAN, "")
                for i in near.query(cell):
                    kind, name, g = shapes[i]
                    piece = clip_by_rect(g, w, s, w + size, s + size)
                    if kind in lm.AREAS:
                        areas(piece, kind, name)
                    else:
                        rows += [(kind, name, p) for p in (grid(q.coords) for q in _linestrings(piece)) if len(p) > 1]
                rows += [(kind, name, grid([(x, y)])) for kind, name, x, y in towns[col, row]]
                if rows:
                    rows.sort(key=lambda q: q[0])
                    out[level, col, row] = lm.pack_tile(rows)
    return out


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    collected, land = collect(Path(argv[0]))
    tiles = tiles_of(collected, land)
    lm.write(lm.PATH, tiles)
    for level in range(len(lm.LEVELS)):
        sizes = [len(b) for k, b in tiles.items() if k[0] == level]
        print(f"level {level}: {len(sizes)} tiles, {sum(sizes) / 1e6:.1f} MB, largest {max(sizes) / 1e3:.0f} kB")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
