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


# -- user waypoints (sec. 7.11, 8.6) -------------------------------------------
def _type(g, text):
    """Spell an identifier with the knobs, whatever the unit fills in after each letter."""
    from gpsnav import _IDENT_CHARS
    for i, c in enumerate(text):
        if i:
            key(g, outer=1)
        buf = g.user_page["edit"]
        now = buf.chars[buf.cursor] if buf is not None else " "
        key(g, inner=(_IDENT_CHARS.index(c) - _IDENT_CHARS.index(now)) % len(_IDENT_CHARS) or len(_IDENT_CHARS))
    buf = g.user_page["edit"]
    buf.chars[len(text):] = [" "] * (len(buf.chars) - len(text))


def test_a_user_waypoint_by_radial_and_distance(g):
    to(g, "User Waypoint")
    key(g, "KNOB")
    _type(g, "FARM")
    key(g, "ENT")
    pg = g.user_page
    assert (pg["name"], pg["field"], pg["pos"]) == ("FARM", "ref", g._pos)      # at the present position to begin with
    assert pg["ref"].ident == "OMN"                              # from the nearest VOR
    _type(g, "BRAVO")
    key(g, "ENT")
    assert (pg["ref"].ident, pg["field"]) == ("BRAVO", "rad")
    pg["edit"] = [[0, 9, 0, 0], 0]
    key(g, "ENT")
    pg["edit"] = [[0, 0, 1, 2, 5], 0]
    key(g, "ENT")
    assert pg["field"] == "act"
    key(g, "ENT")
    w = g.user_wpts["FARM"]
    bravo = g.db.find("BRAVO")[0].pos
    assert great_circle_nm(bravo, w.pos) == pytest.approx(12.5, abs=.05)
    assert g.user_radial(g.db.find("BRAVO")[0], w.pos)[0] == pytest.approx(90.0, abs=.1)     # magnetic
    assert g.lookup("FARM") is w and g.nearest_for_page("Nearest User") == [w]


def test_typing_a_position(g):
    g.user_put("FARM", Point(40.5, -74.25))
    g.user_select("FARM")
    to(g, "User Waypoint")
    key(g, "KNOB")
    g.user_page["field"] = "pos"
    key(g, inner=1)
    assert "".join(g.user_page["edit"][0]) == "N403000W0741500"
    key(g, outer=2)
    key(g, inner=1)                                              # N 41
    key(g, "ENT")
    key(g, "ENT")
    assert g.user_wpts["FARM"].pos.lat == pytest.approx(41.5)


def test_clr_on_the_reference_uses_the_present_position(g):
    g.user_put("FARM", Point(40.5, -74.25))
    g.user_select("FARM")
    to(g, "User Waypoint")
    key(g, "KNOB")
    g.user_page["field"] = "ref"
    key(g, "CLR")
    assert g.user_page["ref"].ident == "P.POS" and g.user_page["field"] == "rad"


def test_enter_on_an_open_spot_of_the_map_makes_a_waypoint(g):
    to(g, "Map")
    key(g, "KNOB")
    key(g, outer=6)
    at = g.map_pan["at"]
    key(g, "ENT")
    assert g.cursor.page_name == "User Waypoint" and g.user_page["name"] == "0001"
    key(g, "ENT")
    assert g.user_wpts["0001"].pos == at


def test_an_active_user_waypoint_cannot_be_changed_or_deleted(g):
    g.user_put("FARM", Point(40.5, -74.25))
    assert g.direct_to("FARM")
    g.ack_messages()
    assert not g.user_put("FARM", Point(41.0, -74.0)) and not g.user_delete("FARM")
    assert g.ack_messages() == ["Can't change an active waypoint", "Waypoint is active and can't be deleted"]
    g.cancel_direct_to()
    assert g.user_delete("FARM") and "FARM" not in g.user_wpts


def test_changing_a_waypoint_changes_the_plans_that_use_it(g):
    g.user_put("FARM", Point(41.4, -74.2))
    g.load_flight_plan(["ALFA", "BRAVO", "FARM"])
    assert g.user_put("FARM", Point(41.5, -74.3)) and g.user_rename("FARM", "FARM2")
    assert (g.fpl.waypoints[2].ident, g.fpl.waypoints[2].pos) == ("FARM2", Point(41.5, -74.3))


def test_the_user_waypoint_list_renames_and_deletes(g):
    g.user_put("AAA", Point(41.4, -74.2))
    g.user_put("BBB", Point(41.4, -74.2))
    to(g, "User Waypoint")
    key(g, "MNU")
    key(g, "ENT")
    key(g, inner=1)
    key(g, "ENT")
    key(g, "ENT")                                                # RENAME WAYPOINT, Yes?
    assert list(g.user_wpts) == ["BAA", "BBB"]
    key(g, outer=1)
    key(g, "CLR")
    key(g, "ENT")
    assert list(g.user_wpts) == ["BAA"]
    key(g, "ENT")                                                # review it, and "Done?" goes back to the list
    assert g.user_page["name"] == "BAA" and g.user_list is None
    key(g, "ENT")
    assert g.user_list is not None


def test_a_procedure_keeps_the_published_fix(g):
    g.user_put("BRAVO", Point(41.02, -74.0))
    g.load_procedure("KEND", "I05", "ALFA")
    faf = next(w for w in g.fpl.waypoints if w.is_faf)
    assert faf.pos == Point(40.5, -74.0)


def test_direct_to_from_a_waypoint_page_offers_that_waypoint(g):
    to(g, "Airport")
    g.wpt_entry.set_ident("KEND")
    key(g, "DCT")
    assert g._dto_dialog.ident() == "KEND"


@pytest.mark.parametrize("unit", ["430", "530"])
def test_user_waypoint_pages_draw(db, screen, unit):
    from gns430 import Gns430
    from gns530_screen import Screen530
    from render import Scene
    from radios import RadioStack
    g = (Gns430 if unit == "430" else Gns530)(db)
    g.load_flight_plan(["ALFA", "BRAVO", "KEND"])
    s530 = Screen530()

    def draw():
        if unit == "430":
            return screen(g).get_buffer().raw
        nav, panel, own = fly(g)
        return s530.draw(Scene(own=own, nav=nav, panel=panel, gns=g, db=db, magvar=-13.0, radios=RadioStack(), t=600.0,
                               map_range_nm=20.0)).copy().get_buffer().raw
    to(g, "User Waypoint")
    seen = [draw()]
    g.user_put("FARM", Point(40.2, -74.1))
    g.user_select("FARM")
    key(g, "KNOB")
    for f in ("name", "ref", "rad", "dis", "ref2", "pos", "act"):
        g.user_page.update(field=f, edit=None)
        seen.append(draw())
        key(g, inner=1)
        seen.append(draw())
    g.user_page["edit"] = None
    g.open_user_list()
    seen.append(draw())
    key(g, "CLR")
    seen.append(draw())
    assert len(set(seen)) == len(seen) - 1                       # the knob does nothing on "Modify?"


def test_the_unit_remembers_waypoints_and_plans(g, db, tmp_path):
    from gns430 import Gns430
    from unit_memory import UnitMemory
    path = tmp_path / "m.json"
    mem = UnitMemory(path, [g, None], "2613")
    mem.save()
    assert not path.exists()                                     # nothing changed
    g.user_put("FARM", Point(40.2, -74.1))
    g.load_flight_plan(["ALFA", "FARM", "KEND"])
    g.load_procedure("KEND", "I05", "ALFA")
    g.catalog_store_first_empty()
    mem.save()
    a, b = Gns430(db), Gns430(db)
    UnitMemory(path, [a], "2613")
    assert a.user_wpts == g.user_wpts and a.fpl_catalog[0].waypoints == g.fpl_catalog[0].waypoints
    UnitMemory(path, [b], "2701")                                # new data: the procedure is gone, the rest stays
    assert [w.ident for w in b.fpl_catalog[0].waypoints] == ["ALFA", "FARM", "KEND"]
    path.write_text("[1, 2")
    UnitMemory(path, [Gns430(db)], "2613")
