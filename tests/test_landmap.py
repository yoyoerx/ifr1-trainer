"""The land under the GNS 430's map (landmap.py): the packed file and what is read back from it."""
from __future__ import annotations

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

import landmap as lm  # noqa: E402


@pytest.fixture
def small(tmp_path):
    """One lake with an island, and a road that runs on into the next tile."""
    u = lm.UNITS
    key = (0, *lm.tile_of(39.5, -77.5, 0))
    lake = [(0, 0), (u // 2, 0), (u // 2, u // 2), (0, u // 2)]
    lm.write(tmp_path / "land.bin", {
        key: lm.pack_tile([(lm.LAKE, "BLUE LAKE", lake), (lm.LAKE_ISLAND, "", [(100, 100), (200, 100), (200, 200)]),
                           (lm.FREEWAY, "I-70", [(0, u // 2), (u, u // 2)])]),
        (0, key[1] + 1, key[2]): lm.pack_tile([(lm.FREEWAY, "I-70", [(0, u // 2), (u, u)])])})
    return lm.LandMap(tmp_path / "land.bin")


def test_shapes_come_back_in_degrees_and_painting_order(small):
    found = small.shapes(-78.0, 39.0, -76.0, 40.0, 20.0)
    assert [s.kind for s in found] == [lm.LAKE, lm.LAKE_ISLAND, lm.FREEWAY, lm.FREEWAY]
    assert found[0].name == "BLUE LAKE"
    assert found[0].box == pytest.approx((-78.0, 39.0, -77.5, 39.5), abs=1e-4)
    assert found[2].lons[-1] == pytest.approx(found[3].lons[0])           # the road joins up over the edge


def test_only_what_touches_the_box_is_returned(small):
    assert [s.kind for s in small.shapes(-76.9, 39.4, -76.5, 39.8, 20.0)] == [lm.FREEWAY]
    assert small.shapes(10.0, 50.0, 11.0, 51.0, 20.0) == []


def test_a_missing_or_wrong_file_is_an_empty_map(tmp_path):
    assert not lm.LandMap(tmp_path / "none.bin")
    (tmp_path / "bad.bin").write_bytes(b"something else")
    bad = lm.LandMap(tmp_path / "bad.bin")
    assert not bad and bad.shapes(-78, 39, -77, 40, 10.0) == []


def test_the_shipped_file_knows_maryland():
    land = lm.LandMap()
    names = {(s.kind, s.name) for s in land.shapes(-77.6, 39.2, -77.2, 39.6, 20.0)}
    assert (lm.FREEWAY, "I-70") in names and (lm.CITY_M, "FREDERICK") in names
    assert any(k == lm.RIVER for k, _ in names)


def test_every_level_of_the_shipped_file_covers_the_country():
    land = lm.LandMap()
    for rng in (20.0, 150.0, 1000.0):
        kinds = {s.kind for s in land.shapes(-125.0, 30.0, -115.0, 49.0, rng)}
        assert {lm.OCEAN, lm.LAKE, lm.STATE, lm.FREEWAY} <= kinds
