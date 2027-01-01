"""Make ``assets/basemap/terrain.bin`` and ``ground.bin`` (`terrain.py`) from the USGS 100 m elevation grids. Only needed to
remake those files:

    pip install numpy shapely
    python -m datasrc.terrain_build DOWNLOAD_DIR

DOWNLOAD_DIR must hold the four unpacked .tif files named in SOURCES (from
https://prd-tnm.s3.amazonaws.com/StagedProducts/Small-scale/data/Elevation/, about 5 GB unpacked), and gets the Natural
Earth country outlines, which tell the sea from Canada and Mexico where the USGS grids are empty.
"""
from __future__ import annotations

import math
import struct
import sys
from multiprocessing import Pool
from pathlib import Path

import terrain
from .landmap_build import Collector, fetch, parts
from .shp import read_dbf

SOURCES = ("elev48i0100a.tif", "elevaki0100a.tif", "elevhii0100a.tif", "elevpri0100a.tif")
_VOID = 32767
_A, _F = 6378137.0, 1 / 298.257222101


def _header(f):
    """Size, tile size and offsets, origin and projection of an uncompressed, tiled, little-endian 16-bit GeoTIFF."""
    f.seek(4)
    f.seek(struct.unpack("<I", f.read(4))[0])
    n = struct.unpack("<H", f.read(2))[0]
    tags = {t: (kind, count, value) for t, kind, count, value in struct.iter_unpack("<HHII", f.read(12 * n))}

    def many(tag, code):
        f.seek(tags[tag][2])
        return struct.unpack(f"<{tags[tag][1]}{code}", f.read(tags[tag][1] * struct.calcsize(code)))
    if tags[259][2] != 1 or tags[258][2] != 16:
        raise ValueError("not an uncompressed 16-bit grid")
    return (tags[256][2], tags[257][2], tags[322][2], many(324, "I"), many(33922, "d")[3:5], many(33550, "d")[0],
            many(34736, "d"))


def _inverse_albers(np, x, y, prj):
    """Easting and northing in metres -> latitude, longitude (Snyder, USGS Professional Paper 1395, eq. 14-8 ff.)."""
    lat1, lat2, lat0, lon0 = (math.radians(v) for v in prj[:4])
    e2 = _F * (2 - _F)
    e = math.sqrt(e2)

    def q(p):
        s = math.sin(p)
        return (1 - e2) * (s / (1 - e2 * s * s) - math.log((1 - e * s) / (1 + e * s)) / (2 * e))

    def m(p):
        return math.cos(p) / math.sqrt(1 - e2 * math.sin(p) ** 2)
    n = (m(lat1) ** 2 - m(lat2) ** 2) / (q(lat2) - q(lat1))
    c = m(lat1) ** 2 + n * q(lat1)
    rho0 = _A * math.sqrt(c - n * q(lat0)) / n
    dy = rho0 - y
    qs = (c - (x * x + dy * dy) * (n / _A) ** 2) / n
    beta = np.arcsin(np.clip(qs / q(math.pi / 2), -1, 1))
    lat = (beta + (e2 / 3 + 31 * e2 ** 2 / 180 + 517 * e2 ** 3 / 5040) * np.sin(2 * beta)
           + (23 * e2 ** 2 / 360 + 251 * e2 ** 3 / 3780) * np.sin(4 * beta) + 761 * e2 ** 3 / 45360 * np.sin(6 * beta))
    return np.degrees(lat), np.degrees(lon0 + np.arctan2(x, dy) / n)


def highest(np, path: Path, tiles: dict) -> None:
    """Add a grid's highest metre value per cell to ``tiles``."""
    with open(path, "rb") as f:
        width, height, side, offsets, (x0, y0), step, prj = _header(f)
        across = math.ceil(width / side)
        half = side // 2
        cx = x0 + step * (np.arange(across * half) * 2 + 1)
        for band in range(math.ceil(height / side)):
            raw = []
            for i in range(across):
                f.seek(offsets[band * across + i])
                raw.append(np.frombuffer(f.read(side * side * 2), "<i2").reshape(side, side))
            z = np.hstack(raw)
            z = np.where(z == _VOID, -32768, z).reshape(half, 2, -1, 2).max(axis=(1, 3))         # 200 m squares
            rows, cols = np.nonzero(z > -32768)
            if not len(rows):
                continue
            y = y0 - step * ((band * side + rows * 2) + 1)
            lat, lon = _inverse_albers(np, cx[cols], y, prj)
            lon = np.where(lon < -180, lon + 360, lon)
            r, c = np.floor(lat * terrain.CELLS).astype(int), np.floor(lon * terrain.CELLS).astype(int)
            v = z[rows, cols]
            key = (r // terrain.CELLS + 90) * 1000 + c // terrain.CELLS + 180
            for k in np.unique(key):
                at = key == k
                tile = tiles.setdefault((int(k) // 1000 - 90, int(k) % 1000 - 180),
                                        np.full(terrain.CELLS ** 2, -32768, dtype=np.int32))
                np.maximum.at(tile, (r[at] % terrain.CELLS) * terrain.CELLS + c[at] % terrain.CELLS, v[at])


_FINE = 240                                                 # ground.bin: cells per degree before thinning
_ROUGH_FT, _ROUGH_ALASKA_FT = 25.0, 100.0                   # error of the coarser cells above which a tile keeps the fine ones


def _sums(job: tuple[Path, int, int]) -> dict:
    """Sum and number of the metre values in each fine cell, for some rows of tiles of one grid."""
    import numpy as np
    path, first, last = job
    n, out = _FINE, {}
    with open(path, "rb") as f:
        width, _, side, offsets, (x0, y0), step, prj = _header(f)
        across = math.ceil(width / side)
        cx = x0 + step * (np.arange(across * side) + 0.5)
        for band in range(first, last):
            raw = []
            for i in range(across):
                f.seek(offsets[band * across + i])
                raw.append(np.frombuffer(f.read(side * side * 2), "<i2").reshape(side, side))
            z = np.hstack(raw)
            rows, cols = np.nonzero((z != _VOID) & (z != -32768))
            if not len(rows):
                continue
            lat, lon = _inverse_albers(np, cx[cols], y0 - step * (band * side + rows + 0.5), prj)
            lon = np.where(lon < -180, lon + 360, lon)
            r, c = np.floor(lat * n).astype(np.int64), np.floor(lon * n).astype(np.int64)
            keys, which = np.unique((r // n + 90) * 1000 + c // n + 180, return_inverse=True)
            cell = which * n * n + (r % n) * n + c % n
            total = np.bincount(cell, z[rows, cols].astype(float), len(keys) * n * n).reshape(-1, n * n)
            count = np.bincount(cell, minlength=len(keys) * n * n).reshape(-1, n * n)
            for k, s, m in zip(keys, total, count):
                have = out.setdefault((int(k) // 1000 - 90, int(k) % 1000 - 180), [0.0, 0])
                have[0], have[1] = have[0] + s, have[1] + m
    return out


def _ground_tile(args) -> tuple:
    """One tile of ground.bin: the average of each cell, thinned to the coarser cells where that loses little."""
    import numpy as np
    key, total, count, foreign = args
    n = _FINE

    def stored(feet, void, step):
        v = np.round((feet - terrain.BASE_FT) / step).astype(int)
        return terrain.pack_ground(np.where(void, terrain.NO_DATA, v).tolist())
    total, count = total.reshape(n, n), count.reshape(n, n)
    fine = total / np.maximum(count, 1) / 0.3048
    half = [a.reshape(n // 2, 2, n // 2, 2).sum(axis=(1, 3)) for a in (total, count)]
    coarse = half[0] / np.maximum(half[1], 1) / 0.3048
    p = np.pad(coarse, 1, mode="edge")
    at = (np.arange(n) + 0.5) / 2 + 0.5
    i, w = np.floor(at).astype(int), at % 1.0
    up = p[i] * (1 - w[:, None]) + p[i + 1] * w[:, None]
    back = up[:, i] * (1 - w) + up[:, i + 1] * w
    error = math.sqrt(float(((back - fine) ** 2).mean()))
    if error > (_ROUGH_ALASKA_FT if key[0] >= 50 else _ROUGH_FT):
        return key, stored(fine, (count == 0) & foreign.repeat(2, 0).repeat(2, 1), terrain.GROUND_STEP_FT[n])
    return key, stored(coarse, (half[1] == 0) & foreign, terrain.GROUND_STEP_FT[n // 2])


def make_ground(folder: Path, grid: terrain.TerrainGrid) -> None:
    """Write ground.bin. ``grid`` is the finished terrain.bin, which knows where there is no data."""
    import numpy as np
    jobs, sums = [], {}
    for name in SOURCES:
        with open(folder / name, "rb") as f:
            _, height, side, *_ = _header(f)
        bands = math.ceil(height / side)
        jobs += [(folder / name, b, min(bands, b + 4)) for b in range(0, bands, 4)]

    def tiles():
        for key, (total, count) in sums.items():
            top = np.array(grid.tile(*key)).reshape(terrain.CELLS, terrain.CELLS)
            yield key, total, count, top == terrain.NO_DATA
    with Pool() as pool:
        for part in pool.imap_unordered(_sums, jobs):
            for key, (total, count) in part.items():
                have = sums.setdefault(key, [0.0, 0])
                have[0], have[1] = have[0] + total, have[1] + count
        out = dict(pool.imap_unordered(_ground_tile, tiles(), 8))
    terrain.write(terrain.GROUND_PATH, out, terrain.GroundGrid.magic)
    print(f"{len(out)} tiles, {terrain.GROUND_PATH.stat().st_size / 1e6:.1f} MB")


def main(argv: list[str]) -> int:
    if len(argv) != 1:
        print(__doc__)
        return 2
    import numpy as np
    from shapely import contains_xy, prepare
    from shapely.ops import unary_union
    folder = Path(argv[0])
    tiles: dict = {}
    for name in SOURCES:
        print("reading", name, flush=True)
        highest(np, folder / name, tiles)
    shp, dbf = fetch("ne_10m_admin_0_countries", folder)
    abroad = unary_union([Collector.polygon(rings) for rings, r in zip(parts(shp), read_dbf(dbf))
                          if r["ADM0_A3"] in ("CAN", "MEX")]).buffer(-0.02)
    prepare(abroad)
    out = {}
    mid = (np.arange(terrain.CELLS) + 0.5) / terrain.CELLS
    for (lat, lon), z in tiles.items():
        void = z == -32768
        xs, ys = np.tile(lon + mid, terrain.CELLS), np.repeat(lat + mid, terrain.CELLS)
        foreign = void & contains_xy(abroad, xs, ys)
        feet = np.where(void, 0, z / 0.3048)
        v = np.ceil((feet - terrain.BASE_FT) / terrain.STEP_FT).astype(int)
        out[lat, lon] = terrain.pack_tile(np.where(foreign, terrain.NO_DATA, v).tolist())
    terrain.write(terrain.PATH, out)
    print(f"{len(out)} tiles, {terrain.PATH.stat().st_size / 1e6:.1f} MB")
    make_ground(folder, terrain.TerrainGrid(keep=len(out)))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
