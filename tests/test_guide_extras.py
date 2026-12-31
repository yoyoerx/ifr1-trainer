"""Airspace alarms, user waypoints, stored plans and crossfill on the GNS units (guide_extras.py). Section numbers are those
of the GNS 430 Pilot's Guide, 190-00140-00 Rev. P."""
from __future__ import annotations

import pytest

from navdata.cifp import parse_cifp
from navdata.model import Airspace
from navmath import Point, great_circle_nm
from gns530 import Gns530
from test_gns430 import db, fly, g, key, screen, to  # noqa: F401

# FAA CIFP cycle 2613, as published
MOA = """\
SUSAURK1MBOARDMAN  A00101L    G N45525900W119310400                              04000M17999MBOARDMAN MOA                  717671703
SUSAURK1MBOARDMAN  A00102C                                                                         FAA SEATTLE ARTCC       717681703
SUSAURK1MBOARDMAN  A00200L    G N45514700W119310400                                                                        717691703
SUSAURK1MBOARDMAN  A00300L    G N45515700W119302800                                                                        717701703
SUSAURK1MBOARDMAN  A00400L    G N45520400W119222300                                                                        717711703
SUSAURK1MBOARDMAN  A01000L    G N45360900W119454400                                                                        717771703
""".splitlines()
A680 = "SUSAURK1A680       A00100L    CE                   N48105900W1223805000030       GND  A03000MA-680                         717661703"


def _box(ident, cls, lo, hi, lat=40.5, **kw):
    ring = (Point(lat, -74.2), Point(lat, -73.8), Point(lat + .2, -73.8), Point(lat + .2, -74.2))
    return Airspace(ident=ident, name=ident, cls=cls, floor_ft=lo, ceiling_ft=hi, rings=(ring,), **kw)


def test_special_use_airspace_comes_from_the_cifp():
    moa, alert = parse_cifp([*MOA, A680]).airspaces
    assert (moa.name, moa.cls, moa.title, moa.agency) == ("BOARDMAN MOA", "MOA", "MOA", "FAA SEATTLE ARTCC")
    assert (moa.floor_ft, moa.ceiling_ft, len(moa.rings[0])) == (4000, 17999, 5)
    assert (alert.title, alert.floor_ft, alert.ceiling_ft) == ("ALERT AREA", 0, 3000)
    centre = Point(48 + 10 / 60 + 59 / 3600, -(122 + 38 / 60 + 5 / 3600))
    assert all(great_circle_nm(centre, p) == pytest.approx(3.0, abs=.01) for p in alert.rings[0])
    assert alert.distance_nm(centre) == 0.0


# -- airspace alarms (sec. 10.4) ---------------------------------------------
@pytest.mark.parametrize("cls, given", [("D", True), ("MOA", False), ("RESTRICTED", False), ("PROHIBITED", True)])
def test_which_airspace_gives_a_message_as_delivered(g, cls, given):
    g.db.airspaces[:] = [_box("X", cls, 0, 5000)]
    g.ack_messages()
    g.update(Point(40.6, -74.0), 0.0, 100.0)
    assert ("Inside Airspace" in g.ack_messages()) is given


def test_an_alarm_is_turned_on_from_the_setup_page(g):
    g.db.airspaces[:] = [_box("X", "MOA", 0, 5000)]
    to(g, "Setup 1")
    key(g, "KNOB")
    key(g, "ENT")
    assert g.aux_open == "Airspace Alarms"
    key(g, outer=4)
    key(g, inner=1)                                              # the window opens on what is set
    assert g.aux_list == 0
    key(g, inner=1)
    key(g, "ENT")
    assert g.alarm_on["other"] and g.aux_list is None
    g.ack_messages()
    g.update(Point(40.6, -74.0), 0.0, 100.0)
    assert "Inside Airspace" in g.ack_messages()


def test_the_altitude_buffer(g):
    g.db.airspaces[:] = [_box("X", "D", 0, 2500)]
    for alt, given in ((2900.0, False), (2690.0, True)):
        g._airspace_alert_key, g.own_alt_ft = None, alt
        g.ack_messages()
        g.update(Point(40.6, -74.0), 0.0, 100.0)
        assert ("Inside Airspace" in g.ack_messages()) is given
    to(g, "Setup 1")
    key(g, "KNOB")
    key(g, "ENT")
    key(g, outer=9)
    key(g, inner=1)                                              # 0200, on the hundreds
    key(g, inner=3)
    key(g, "ENT")
    assert g.alarm_buffer_ft == 500


def test_no_alerts_near_the_destination_with_an_approach_loaded(g):
    g.db.airspaces[:] = [_box("X", "D", 0, 2500)]
    g.load_procedure("KEND", "I05", "ALFA")
    g.ack_messages()
    g.update(Point(40.6, -74.0), 0.0, 100.0)                     # 24 nm from KEND
    assert not any("irspace" in m for m in g.ack_messages())


def test_the_530_has_the_alarms_under_its_cdi_scale(db):
    g = Gns530(db)
    g.load_flight_plan(["ALFA", "BRAVO", "KEND"])
    fly(g)
    to(g, "Setup")
    key(g, "KNOB")
    key(g, "ENT")
    key(g, inner=1)
    assert g.cdi_alarm_max_nm == 5.0 and g.aux_list is None
    key(g, outer=1)
    key(g, inner=1)
    key(g, inner=-1)
    key(g, "ENT")
    assert g.alarm_on["class_b"] is False


def test_the_map_has_special_use_airspace_and_the_wind(g, screen):
    to(g, "Map")
    g.map_range_nm = 50.0
    g.map_values["land"] = False
    plain = screen(g)
    g.db.airspaces[:] = [_box("X", "RESTRICTED", 0, 5000, 40.2)]
    with_area = screen(g)
    g.map_values["restricted"] = 0.0
    assert screen(g).get_buffer().raw == plain.get_buffer().raw != with_area.get_buffer().raw
    g.wind = (270.0, 20.0)
    assert screen(g).get_buffer().raw == plain.get_buffer().raw  # off as delivered
    g.map_values["wind"] = True
    assert screen(g).get_buffer().raw != plain.get_buffer().raw
