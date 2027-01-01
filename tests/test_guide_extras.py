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


# -- stored plans (sec. 5.1) -----------------------------------------------------
def _open_stored(g, slot=0):
    to(g, "Flight Plan Catalog")
    key(g, "KNOB")
    key(g, outer=slot)
    key(g, "ENT")


def test_a_stored_plan_is_edited_on_its_own_page(g):
    g.catalog_store(1)                                           # ALFA BRAVO KEND
    _open_stored(g, 1)
    key(g, outer=2)                                              # on KEND: the new one goes in front of it
    key(g, "ENT")
    g.stored["buf"].set_ident("DELT")
    key(g, "ENT")
    names = lambda: [w.ident for w in g.fpl_catalog[1].waypoints]            # noqa: E731
    assert names() == ["ALFA", "BRAVO", "DELT", "KEND"]
    assert [w.ident for w in g.fpl.waypoints] == ["ALFA", "BRAVO", "KEND"]
    key(g, "CLR")
    key(g, "ENT")                                                # REMOVE WAYPOINT, Yes?
    assert names() == ["ALFA", "BRAVO", "DELT"] and g.fpl_catalog[1].comment == "ALFA/DELT"
    key(g, "KNOB")
    assert g.stored is None and g.cursor.page_name == "Flight Plan Catalog" and g.cat_sel == 1


def test_a_stored_plan_gets_a_comment(g):
    g.catalog_store(0)
    _open_stored(g)
    key(g, outer=-1)
    key(g, inner=1)
    chars, at = g.stored["text"]
    assert ("".join(chars).rstrip(), at) == ("BLFA/KEND", 0)
    chars[:] = "TRAINING FLIGHT "
    key(g, "ENT")
    assert g.fpl_catalog[0].comment == "TRAINING FLIGHT"
    key(g, outer=4)
    key(g, "ENT")
    g.stored["buf"].set_ident("DELT")
    key(g, "ENT")
    assert g.fpl_catalog[0].comment == "TRAINING FLIGHT"         # the pilot's words stay


def test_create_new_flight_plan(g):
    g.catalog_store(0)
    to(g, "Flight Plan Catalog")
    key(g, "KNOB")
    key(g, "MNU")
    g._fpl_menu.sel = g._fpl_menu.options.index("Create New Flight Plan?")
    key(g, "ENT")
    assert g.stored["slot"] == 1
    for ident in ("CHAR", "ALFA"):
        key(g, "ENT")
        g.stored["buf"].set_ident(ident)
        key(g, "ENT")
    key(g, "KNOB")
    assert g.fpl_catalog[1].comment == "CHAR/ALFA"


# -- crossfill (sec. 10.2) -----------------------------------------------------------
@pytest.fixture
def pair(g, db):
    o = Gns530(db)
    g.partner, o.partner = o, g
    fly(g)
    o.update(g._pos, 0.0, 100.0)
    return g, o


def test_crossfill_needs_a_second_unit(g):
    to(g, "Flight Planning")
    assert dict(g.aux_items("Flight Planning"))["Crossfill"] is False
    g._guide_menu("Flight Plan")
    assert g._fpl_menu.options.index("Crossfill?") in g._fpl_menu.disabled


def test_crossfill_of_the_active_plan_from_its_page_menu(pair):
    g, o = pair
    g.load_procedure("KEND", "I05", "ALFA")
    to(g, "Flight Plan")
    key(g, "MNU")
    g._fpl_menu.sel = g._fpl_menu.options.index("Crossfill?")
    key(g, "ENT")
    assert g.aux_open == "Crossfill" and not o.fpl.waypoints
    key(g, outer=9)
    key(g, "ENT")
    assert o.fpl.waypoints == g.fpl.waypoints and o._approach_active and g.xfill["done"]
    key(g, "CLR")
    assert g.cursor.page_name == "Flight Plan"


def test_crossfill_of_one_stored_plan_and_of_user_waypoints(pair):
    g, o = pair
    g.user_put("FARM", Point(40.2, -74.1))
    g.user_put("LAKE", Point(40.3, -74.1))
    g.load_flight_plan(["ALFA", "FARM"])
    g.catalog_store(3)
    g.open_crossfill("plan", slot=3)
    assert g.xfill_rows() == ["method", "transfer", "detail", "side", "act"]
    assert g.xfill_send()
    assert o.fpl_catalog[3].comment == "ALFA/FARM" and list(o.user_wpts) == ["FARM"]     # it takes its waypoint along
    g.open_crossfill("users")
    assert g.xfill_send() and list(o.user_wpts) == ["FARM", "LAKE"]
    g.user_delete("LAKE")
    g.open_crossfill("user", ident="LAKE")
    g.xfill["to"] = False                                        # From: the other unit sends
    assert g.xfill_send() and "LAKE" in g.user_wpts


def test_automatic_crossfill_sends_changes_one_way(pair):
    g, o = pair
    g.open_crossfill()
    key(g, inner=-1)
    key(g, inner=-1)
    key(g, "ENT")
    assert g.xfill_auto
    tick = lambda: (g.update(g._pos, 0.0, 100.0), o.update(o._pos, 0.0, 100.0))         # noqa: E731
    tick()
    assert not o.fpl.waypoints                                   # nothing has changed yet
    g.load_flight_plan(["ALFA", "CHAR"])
    tick()
    assert [w.ident for w in o.fpl.waypoints] == ["ALFA", "CHAR"]
    assert g.direct_to("DELT")
    tick()
    assert o.dto.target.ident == "DELT"
    o.load_flight_plan(["BRAVO", "CHAR"])                        # the manual unit keeps its own changes
    tick()
    assert [w.ident for w in g.fpl.waypoints] == ["ALFA", "CHAR"] and [w.ident for w in o.fpl.waypoints] == ["BRAVO", "CHAR"]


def test_automatic_on_both_units_does_not_echo(pair):
    g, o = pair
    g.xfill_auto = o.xfill_auto = True
    g._xfill_seen, o._xfill_seen = g._xfill_key(), o._xfill_key()
    for unit, plan in ((g, ["ALFA", "CHAR"]), (o, ["DELT", "BRAVO"])):
        unit.load_flight_plan(plan)
        for _ in range(3):
            g.update(g._pos, 0.0, 100.0)
            o.update(o._pos, 0.0, 100.0)
        assert [w.ident for w in g.fpl.waypoints] == [w.ident for w in o.fpl.waypoints] == plan


# -- Direct-to by facility name and city (sec. 4.1) --------------------------------------
def _spell_text(g, text):
    d = g._dto_dialog
    for i, c in enumerate(text):
        if i:
            key(g, outer=1)
        for _ in range(60):
            if d.typed is not None and d.typed[0][d.typed[1]] == c:
                break
            key(g, inner=1)


@pytest.fixture
def towns(g):
    from navdata.model import Airport, VhfNavaid
    for ident, name, city, lat in (("KAAA", "HILL COUNTY", "SPRING MD", 40.1), ("KBBB", "HILLTOP", "SPRING VA", 40.2)):
        g.db.add_airport(Airport(ident, Point(lat, -75.0), name=name, city=city))
    g.db.add_vhf(VhfNavaid("ILS", Point(40.0, -75.0), 110.3, name="HILL ILS", loc_bearing_deg=90.0))
    return g


def test_direct_to_by_facility_name(towns):
    g = towns
    key(g, "DCT")
    g._dto_dialog.field = "name"
    _spell_text(g, "HILLT")
    assert g.dto_entry().ident == "KBBB"
    key(g, "ENT")
    assert g._dto_dialog.confirming
    key(g, "ENT")
    assert g.dto.target.ident == "KBBB"


def test_direct_to_by_city_scrolls_through_the_duplicates(towns):
    g = towns
    key(g, "DCT")
    g._dto_dialog.field = "city"
    _spell_text(g, "S")
    seen = [g.dto_entry().ident]
    key(g, inner=1)
    seen.append(g.dto_entry().ident)
    key(g, inner=-1)
    seen.append(g.dto_entry().ident)
    assert seen == ["KAAA", "KBBB", "KAAA"]
    key(g, inner=2)
    assert g.dto_entry() is None                                 # nothing begins with T
    key(g, "ENT")
    assert g._dto_dialog is not None and not g._dto_dialog.confirming


def test_the_large_knob_goes_from_the_identifier_to_the_name_and_the_city(g):
    key(g, "DCT")
    seen = [g._dto_dialog.field]
    for _ in range(12):
        key(g, outer=1)
        if g._dto_dialog.field not in seen:
            seen.append(g._dto_dialog.field)
    assert seen == ["ident", "name", "city", "fpl", "nrst", "crs", "act"]


def test_these_pages_draw_on_both_units(pair, screen):
    from gns530_screen import Screen530
    from render import Scene
    from radios import RadioStack
    g, o = pair
    o.load_flight_plan(["ALFA", "BRAVO", "KEND"])
    s530 = Screen530()

    def draw(u):
        if u is g:
            return screen(g).get_buffer().raw
        nav, panel, own = fly(u)
        return s530.draw(Scene(own=own, nav=nav, panel=panel, gns=u, db=u.db, magvar=-13.0, radios=RadioStack(), t=600.0,
                               map_range_nm=20.0)).get_buffer().raw
    for u in pair:
        u.catalog_store(0)
        seen = {draw(u)}
        _open_stored(u)
        seen.add(draw(u))
        key(u, "CLR")
        seen.add(draw(u))
        key(u, "CLR")
        key(u, outer=-1)
        seen.add(draw(u))
        key(u, inner=1)
        seen.add(draw(u))
        key(u, "CLR")
        key(u, "KNOB")
        for kind in ("active", "plan", "user"):
            u.open_crossfill(kind)
            for row in range(len(u.xfill_rows())):
                u.xfill["row"] = row
                seen.add(draw(u))
                key(u, inner=1)
                draw(u)
                key(u, "CLR")
                u.aux_open = "Crossfill"
        u.aux_open = ""
        key(u, "DCT")
        for f in ("name", "city"):
            u._dto_dialog.field, u._dto_dialog.typed = f, None
            seen.add(draw(u))
            key(u, inner=5)
            seen.add(draw(u))
        assert len(seen) >= 18


# -- the Scheduler (sec. 10.2) ------------------------------------------------------
def _open_scheduler(g):
    to(g, "Flight Planning")
    key(g, "KNOB")
    g.aux_sel = [n for n, _ in g.aux_items("Flight Planning")].index("Scheduler")
    key(g, "ENT")
    assert g.aux_open == "Scheduler"


def _write(g, text):
    from scheduler import _TEXT_CHARS
    for i, c in enumerate(text):
        key(g, outer=1 if i else 0, inner=_TEXT_CHARS.index(c))


def test_a_periodic_message_is_entered_and_comes_every_time(g):
    _open_scheduler(g)
    _write(g, "SWITCH TANKS")
    key(g, "ENT")
    key(g, inner=1)                                              # the TYPE window, on One Time
    key(g, outer=1)
    key(g, "ENT")
    assert g.sched_field == "time"
    key(g, outer=0, inner=0)
    key(g, inner=1)
    key(g, inner=-1)
    key(g, outer=3, inner=3)                                     # 000:30
    key(g, "ENT")
    r = g.reminders[0]
    assert (r.text, r.type, r.time_s, r.remaining_s) == ("SWITCH TANKS", "Periodic", 1800, 1800)
    assert (g.sched_row, g.sched_field) == (1, "text")
    for _ in range(2):
        g.messages[:] = ["Inside Airspace"]
        for _ in range(1799):
            g.update_scheduler(1.0)
        assert g.messages == ["Inside Airspace"]
        g.update_scheduler(1.0)
        assert g.messages == ["SWITCH TANKS", "Inside Airspace"]


def test_one_time_and_event_messages_come_once(g):
    from datetime import datetime
    g.add_reminder("CALL FSS", "One Time", 60)
    g.reminders[1].text, g.reminders[1].type, g.reminders[1].when = "TRANSPONDER", "Event", "2027-02-28T17:55:00"
    now = [datetime(2027, 2, 28, 17, 54)]
    g.utc_now = lambda: now[0]
    g.messages.clear()
    g.update_scheduler(59.0)
    assert g.messages == []
    now[0] = datetime(2027, 2, 28, 17, 55)
    g.update_scheduler(1.0)
    assert sorted(g.messages) == ["CALL FSS", "TRANSPONDER"]
    g.messages.clear()
    g.update_scheduler(1000.0)
    assert g.messages == []


def test_clr_then_ent_deletes_a_message(g):
    g.add_reminder("SWITCH TANKS", "Periodic", 1800)
    _open_scheduler(g)
    key(g, "CLR")
    key(g, "CLR")                                                # changed my mind
    assert g.reminders[0].text == "SWITCH TANKS"
    key(g, "CLR")
    key(g, "ENT")
    assert g.reminders[0].text == "" and g.reminders[0].time_s is None
    key(g, "CLR")
    assert g.aux_open == ""


def test_an_event_date_that_does_not_exist_is_not_taken(g):
    from datetime import datetime
    g.utc_now = lambda: datetime(2027, 2, 28, 12, 0)
    g.reminders[0].text, g.reminders[0].type = "X", "Event"
    _open_scheduler(g)
    key(g, outer=2)
    key(g, inner=2)                                              # 30 February
    key(g, "ENT")
    assert g.sched_edit is not None and g.reminders[0].when is None
    key(g, outer=1, inner=1)
    key(g, "ENT")
    assert g.reminders[0].when.startswith("2027-03-30") and g.sched_field == "clock"


@pytest.mark.parametrize("which", ["430", "530"])
def test_the_scheduler_draws_in_every_state(db, which):
    from gns430 import Gns430
    from gns430_screen import Screen430
    from gns530 import Gns530
    from gns530_screen import Screen530
    from render import Scene
    from test_gns430 import fly
    import pygame
    pygame.init()
    pygame.display.set_mode((64, 64))
    g, s = (Gns430(db), Screen430()) if which == "430" else (Gns530(db), Screen530())
    g.load_flight_plan(["ALFA", "BRAVO"])
    nav, panel, own = fly(g)
    pics = set()

    def draw():
        s.draw(Scene(own=own, nav=nav, panel=panel, gns=g, db=db, magvar=-13.0, t=600.0))
        pics.add(pygame.image.tobytes(s.s, "RGB"))

    for i in range(9):
        g.add_reminder(f"MESSAGE {i}", "Periodic", 3600 * i + 60)
    g.reminders[1].type = "Event"
    _open_scheduler(g)
    draw()
    for _ in range(9 * 3 + 1):
        for ev in (dict(outer=1), dict(inner=1)):
            key(g, **ev)
            draw()
        key(g, "CLR") if g.aux_list is not None or g.sched_edit is not None else None
    assert g.sched_row == 8 and len(pics) > 40


# -- settings that stay --------------------------------------------------------------
def test_the_settings_stay_after_a_restart(db, tmp_path):
    from gns430 import Gns430
    from gns530 import Gns530
    from unit_memory import UnitMemory
    path = tmp_path / "m.json"
    a = Gns430(db)
    mem = UnitMemory(path, [a])
    a.map_text["water"] = "None"                                 # the names of lakes and rivers
    a.map_values.update(rail=0.0, orientation="North up")
    a.map_range_nm, a.alarm_on["restricted"], a.alarm_buffer_ft = 50.0, True, 500
    a.nav_fields[1] = "XTK"
    a.add_reminder("SWITCH TANKS", "Periodic", 1800)
    a.sched_seeded = True
    a.update_scheduler(600.0)
    mem.save()

    b = Gns430(db)
    UnitMemory(path, [b])
    assert b.map_text == a.map_text and b.map_values == a.map_values and b.nav_fields == a.nav_fields
    assert (b.map_range_nm, b.alarm_on, b.alarm_buffer_ft) == (50.0, a.alarm_on, 500)
    assert b.reminders[0].remaining_s == 1200 and b.sched_seeded

    c = Gns530(db)                                               # another unit in the same place has its own settings ...
    other = UnitMemory(path, [c])
    assert c.map_text["water"] != "None" and not c.reminders[0].text
    c.map_values["rail"] = 5.0
    other.save()
    d = Gns430(db)                                               # ... and leaves those of the 430 alone
    UnitMemory(path, [d])
    assert d.map_text == a.map_text and d.map_values["rail"] == 0.0


def test_stored_settings_that_do_not_fit_are_left_out(db):
    import unit_settings
    from gns430 import Gns430
    g, new = Gns430(db), Gns430(db)
    unit_settings.restore(g, {"map_values": {"water": 7.77, "land": "x", "orientation": "Down", "gone": 1}, "map_text": {"water": "Huge"},
                              "nav_fields": ["DIS"], "map_fields": ["ABC"] * 4, "map_range_nm": 3.21, "cdi_scale_nm": 9})
    assert unit_settings.store(g) == unit_settings.store(new)
