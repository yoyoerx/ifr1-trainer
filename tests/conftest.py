"""Fixtures shared by the test files."""

import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import gns530  # noqa: E402
from gpsnav import Variant  # noqa: E402

# A unit without the screens and menus of a Pilot's Guide (`Variant.native` off): the state machine's own pages, which
# neither trainer unit shows any more, with the Weather and Charts pages.
PLAIN = Variant(name="PLAIN", short="530", screen_rows=12, screen_px=(320, 234), bezel_dir="garmin-gns-530",
                bezel_aspect=165.0 / 120.0, screen_frac=(0.163, 0.050, 0.838, 0.765))


@pytest.fixture
def plain_unit(monkeypatch):
    """Every Gns530 made in the test is a `PLAIN` one. Use it as a mark, so that it comes before the other fixtures."""
    monkeypatch.setattr(gns530.Gns530, "VARIANT", PLAIN)
