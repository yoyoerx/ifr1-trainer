"""gns530.py - the Garmin GNS 530 view over the shared :class:`gpsnav.GpsNav`.

The avionics state machine lives in ``gpsnav.py`` and is identical between the
GNS 530 and the GNS 430 (see ``gns430.py``). This module is a thin wrapper that
binds :data:`gpsnav.VARIANT_530` (screen size, visible-row count, bezel art) to
the core, and re-exports the shared types so existing ``from gns530 import ...``
call sites keep working.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import date

from guide_pages import with_terrain
from gpsnav import (
    DirectTo,
    FlightPlan,
    GpsNav,
    NavState,
    PageCursor,
    PlanWaypoint,
    VARIANT_530,
    VARIANT_530W,
    Variant,
    PAGE_GROUPS,
)

__all__ = [
    "PlanWaypoint",
    "FlightPlan",
    "DirectTo",
    "NavState",
    "PageCursor",
    "Variant",
    "Gns530",
    "Gns530W",
    "PAGE_GROUPS",
]


class Gns530(GpsNav):
    """GpsNav bound to the GNS 530 faceplate / screen layout."""

    VARIANT = VARIANT_530

    def __init__(self, db, *, today: date | None = None, terrain=None):
        """``terrain``: a `terrain.TerrainUnit`, for a unit with the TERRAIN option installed."""
        v = self.VARIANT
        super().__init__(db, today=today, variant=v if terrain is None else replace(v, pages=with_terrain(v.pages)))
        self.terrain = terrain


class Gns530W(Gns530):
    """The WAAS/SBAS GNS 530W: the same faceplate and state machine, with LPV / L/VNAV vertical
    guidance, angular final-approach scaling and level-of-service annunciations (`Variant.waas`)."""

    VARIANT = VARIANT_530W
