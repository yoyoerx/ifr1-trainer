"""Tests for batc/ - the BeyondATC flight planner. No network, no real nav cache."""

import datetime as dt
import json
import os
import socket
import struct
import sys
import threading
import time
from types import SimpleNamespace
from urllib.parse import parse_qsl, urlsplit

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import main  # noqa: E402
import config as config_mod  # noqa: E402
from batc import launch, mora, ofp, route, server  # noqa: E402
from batc.route import PlanError  # noqa: E402
from batc.server import App  # noqa: E402
from batc.weather import (ManualWinds, StationWinds, Weather, WindPoint, ceiling_ft, to_cli,  # noqa: E402
                          visibility_m, wind_points)
from datasrc import wx  # noqa: E402
from navdata.model import (Airport, Airway, AirwayPoint, NavDatabase, Procedure, ProcedureLeg, Runway,  # noqa: E402
                           VhfNavaid, Waypoint)
from navmath import Point, great_circle_nm  # noqa: E402
from windsaloft import WindsAloftProfile, parse_cli  # noqa: E402

AC = {"id": "T", "type": "PA28", "name": "Cherokee", "reg": "N7-153W", "tas": 119, "burn": 69, "climb": 600, "descent": 500,
      "equip": "SFG/C", "wake": "L", "oew": 1301, "mtow": 2400, "tanks": 300, "seats": 4}


def _apt(ident, lat, lon, elev, rwys):
    a = Airport(ident, Point(lat, lon), "K6", ident + " FIELD", elev_ft=elev, magvar_deg=-11.0, transition_alt_ft=18000)
    for name, brg, length in rwys:
        a.runways["RW" + name] = Runway("RW" + name, Point(lat, lon), brg, length)
    return a


def _leg(seq, fix, kind="TF"):
    return ProcedureLeg(seq, kind, fix, "K6" if fix else "")


@pytest.fixture
def db():
    d = NavDatabase(cycle="2613", expires=dt.date(2099, 1, 1))
    d.add_airport(_apt("KAAA", 39.0, -77.0, 100, [("10", 100.0, 8000), ("28", 280.0, 8000), ("33L", 330.0, 9000), ("04", 40.0, 2000)]))
    d.add_airport(_apt("KBBB", 40.0, -78.0, 700, [("09", 90.0, 5000), ("27", 270.0, 5000)]))
    for ident, lat, lon in (("FIXAA", 39.2, -77.2), ("FIXBB", 39.5, -77.5), ("FIXCC", 39.8, -77.8), ("FARRR", 61.0, -150.0)):
        d.add_waypoint(Waypoint(ident, Point(lat, lon), "K6"))
    d.add_waypoint(Waypoint("FIXAA", Point(30.0, -100.0), "K4"))
    d.add_vhf(VhfNavaid("EMI", Point(39.5, -77.0), 117.9, "K6", "WESTMINSTER"))
    d.add_vhf(VhfNavaid("IXX", Point(39.1, -77.1), 109.9, "K6", nav_class="I"))
    # FIXCC ends the published segment (no outbound distance); FARRR is another airway with the same name
    d.add_airway(Airway("V1", (AirwayPoint(10, "FIXAA", "K6", distance_nm=22.0, min_alt_ft=3000),
                               AirwayPoint(20, "FIXBB", "K6", distance_nm=22.0, min_alt_ft=7000),
                               AirwayPoint(30, "FIXCC", "K6"), AirwayPoint(40, "FARRR", "K6"))))
    d.add_procedure(Procedure("KAAA", "DEPPY1", "sid", "5", {
        "RW33B": (_leg(10, "", "VA"), _leg(20, "FIXAA", "DF")), "": (_leg(10, "FIXAA", "IF"),), "FIXBB": (_leg(10, "FIXAA", "IF"), _leg(20, "FIXBB"))}))
    d.add_procedure(Procedure("KBBB", "ARRVV2", "star", "5", {"FIXBB": (_leg(10, "FIXBB", "IF"), _leg(20, "FIXCC")), "": (_leg(10, "FIXCC", "IF"),)}))
    return d


def _form(**kw):
    return {"orig": "KAAA", "dest": "KBBB", "altitude": "6000", "aircraft": AC, "wind_spd": "0"} | kw


CALM = ManualWinds(0, 0)


def _idents(p):
    return [x.ident for x in p.points]


# -- route -------------------------------------------------------------------
def test_airway_expands_both_ways_and_keeps_only_its_exit_fix_in_the_text(db):
    p = route.build(db, _form(route="FIXAA V1 FIXCC", altitude="8000"), CALM)
    assert _idents(p) == ["KAAA", "FIXAA", "FIXBB", "FIXCC", "KBBB"]
    assert p.route == "DCT FIXAA V1 FIXCC DCT"
    back = route.build(db, _form(orig="KBBB", dest="KAAA", route="FIXCC V1 FIXAA", altitude="9000"), CALM)
    assert _idents(back) == ["KBBB", "FIXCC", "FIXBB", "FIXAA", "KAAA"]


def test_airway_mea_warning(db):
    p = route.build(db, _form(route="FIXAA V1 FIXCC", altitude="6000"), CALM)
    assert any("7,000 ft" in w for w in p.warnings)


def test_airway_does_not_cross_a_gap_between_published_segments(db):
    with pytest.raises(PlanError, match="does not connect"):
        route.build(db, _form(route="FIXBB V1 FARRR"), CALM)


def test_duplicate_ident_resolves_to_the_near_one_and_localizers_are_not_fixes(db):
    p = route.build(db, _form(route="FIXAA"), CALM)
    assert p.points[1].pos.lat == pytest.approx(39.2)
    with pytest.raises(PlanError, match="IXX"):
        route.build(db, _form(route="IXX"), CALM)


def test_sid_and_star_from_route_text(db):
    p = route.build(db, _form(route="DEPPY1 FIXBB ARRVV2", orig_rwy="33L"), CALM)
    assert (p.sid, p.sid_trans, p.star, p.star_trans) == ("DEPPY1", "FIXBB", "ARRVV2", "FIXBB")
    assert _idents(p) == ["KAAA", "FIXAA", "FIXBB", "FIXCC", "KBBB"]
    assert p.route == "DEPPY1 FIXBB ARRVV2"


def test_sid_warns_about_a_runway_it_does_not_serve(db):
    p = route.build(db, _form(sid="DEPPY1", orig_rwy="10"), CALM)
    assert any("does not list runway 10" in w for w in p.warnings)


@pytest.mark.parametrize("form, text", [
    ({"dest": "EGLL"}, "US only"), ({"route": "NOPEX"}, "NOPEX"), ({"orig_rwy": "18"}, "no runway 18"),
    ({"altitude": "500 ft"}, "must be a number"), ({"altitude": ""}, "cruise altitude"), ({"sid": "NOPE1"}, "no SID"),
    ({"sid": "DEPPY1", "sid_trans": "NOPEX"}, "no transition"), ({"dest": "KAAA"}, "no length")])
def test_errors_say_what_to_fix(db, form, text):
    with pytest.raises(PlanError, match=text):
        route.build(db, _form(**form), CALM)


def test_runway_pick_uses_true_wind_against_magnetic_runways(db):
    apt = db.airport("KAAA")
    assert route.pick_runway(apt, None, None) == "33L"
    assert route.pick_runway(apt, 89.0, 15.0) == "10"          # RW10 magnetic is 089 true here
    assert route.pick_runway(apt, 29.0, 15.0) != "04"          # too short to be offered


def test_profile_climbs_cruises_and_descends(db):
    p = route.build(db, _form(route="FIXBB"), CALM)
    names = [x.point.ident for x in p.legs]
    assert names.index("TOC") < names.index("TOD") and names[-1] == "KBBB"
    assert p.legs[names.index("TOC")].alt_ft == 6000 and p.legs[-1].alt_ft == 700
    assert p.distance_nm == pytest.approx(sum(x.dist_nm for x in p.legs))


def test_short_route_never_reaches_cruise(db):
    p = route.build(db, _form(altitude="30000"), CALM)
    assert max(x.alt_ft for x in p.legs) < 30000 and any("too short" in w for w in p.warnings)


def test_headwind_slows_the_flight(db):
    calm = route.build(db, _form(), CALM)
    head = route.build(db, _form(), ManualWinds(322, 30))      # KAAA -> KBBB tracks about 322 true
    assert head.time_s > calm.time_s * 1.2


# -- weather -------------------------------------------------------------------
@pytest.mark.parametrize("raw, vis, ceil", [
    ("KBOS 291254Z 09005KT 1/2SM FG OVC002 A2990", 800, 200), ("KBOS 291254Z 27010KT 1 1/2SM BR SCT008 BKN012", 2400, 1200),
    ("KBOS 291254Z 27010KT 10SM CLR 06/03", 9999, None), ("KBOS 291254Z 00000KT M1/4SM FG VV001", 400, 100),
    ("KBOS 291254Z 27010KT 10SM FEW020 RMK OVC001", 9999, None), ("", None, None)])
def test_visibility_and_ceiling_from_raw_metar(raw, vis, ceil):
    assert (visibility_m(raw), ceiling_ft(raw)) == (vis, ceil)


def test_station_winds_use_the_nearest_station_and_flag_gaps():
    near, far = WindsAloftProfile.uniform(270, 20, 5.0), WindsAloftProfile.uniform(90, 50)
    w = StationWinds([("AAA", Point(39, -77), near), ("BBB", Point(45, -70), far)])
    assert w.at(Point(39.5, -77.5), 5000) == (270.0, 20.0, 5.0) and w.used == {"AAA"} and not w.gaps
    assert w.at(Point(20, -150), 5000) == (0.0, 0.0, None) and w.gaps


def test_to_cli_round_trips_through_the_trainers_parser():
    p = parse_cli("3000:280/20 9000:300/35/-15")
    assert parse_cli(to_cli(p)) == p


def _model_json(url):
    """Open-Meteo-shaped reply: 270/30 kt, -5 C at every level and hour."""
    q = dict(parse_qsl(urlsplit(url).query))
    t0 = int(time.time()) // 3600 * 3600 - 3600
    n = int(q["forecast_hours"]) + 1
    value = {"wind_speed": 30.0, "wind_direction": 270.0, "temperature": -5.0}
    hourly = {"time": [t0 + 3600 * i for i in range(n)]}
    for col in q["hourly"].split(","):
        var, hpa = col.rsplit("_", 1)
        v = value[var] if var in value else wx.pressure_altitude_ft(float(hpa[:-3])) / 3.28084
        hourly[col] = [v] * n
    return json.dumps({"elevation": 50.0, "hourly": hourly})


def _fake_get(calls):
    def get(url, timeout=0):
        calls.append(url)
        if "metar" in url:
            return json.dumps([{"icaoId": "KAAA", "rawOb": "KAAA 291254Z 28015KT 3SM BR OVC010", "obsTime": 1798550000,
                                "wdir": 280, "wspd": 15, "fltCat": "MVFR"}])
        if "taf" in url:
            raise wx.DataUnavailable("cannot reach host")
        return _model_json(url)
    return get


NOW = dt.datetime.now(dt.timezone.utc)


def test_wind_points_cover_the_route_at_the_time_it_is_flown(db):
    db.add_airport(_apt("KFAR", 40.0, -90.0, 700, [("09", 90.0, 5000)]))
    p = route.build(db, _form(dest="KFAR"), CALM)                # one 600 NM direct leg: no fixes in between
    pts = wind_points(p, NOW)
    assert (pts[0].key, pts[-1].key) == ("39N077W", "40N090W")
    gaps = [great_circle_nm(a.pos, b.pos) for a, b in zip(pts, pts[1:])]
    assert max(gaps) < 200 and len(pts) >= 6
    assert pts[0].when == NOW and [x.when for x in pts] == sorted(x.when for x in pts)
    assert abs((pts[-1].when - NOW).total_seconds() - p.time_s) < 3600


def test_winds_use_the_forecast_hour_the_flight_passes(tmp_path):
    def hour(h, kt):
        return {"valid": (NOW + dt.timedelta(hours=h)).isoformat(), "levels": [[6000, 270.0, kt, -5.0]]}
    wx._cache(tmp_path, "windtemp", "40N077W", {"hours": [hour(0, 10.0), hour(6, 40.0)]})
    pos = Point(40, -77)

    def at(h):
        return Weather(tmp_path).winds([WindPoint("40N077W", pos, NOW + dt.timedelta(hours=h))])
    assert at(0).at(pos, 6000)[1] == 10.0 and at(6).at(pos, 6000)[1] == 40.0
    assert at(30).stations == []                                  # beyond the forecast: no data rather than a wrong hour


def test_weather_refresh_caches_reports_and_survives_failures(tmp_path, monkeypatch):
    calls = []
    monkeypatch.setattr(wx, "_http_get_text", _fake_get(calls))
    w = Weather(tmp_path)
    pts = [WindPoint("39N077W", Point(39, -77), NOW)]
    w.refresh(["KAAA"], pts)
    assert w.metar("KAAA").wind_kt == 15 and w.surface_wind("KAAA") == (280.0, 15.0)
    assert w.taf("KAAA") is None and any(x.startswith("TAFs") for x in w.problems)
    assert w.winds(pts).at(Point(39, -77), 9000) == (270.0, 30.0, -5.0)
    n = len(calls)
    w.refresh(["KAAA"], pts)                                     # fresh or just tried: nothing to fetch
    assert len(calls) == n


def test_stale_reports_are_not_used(tmp_path):
    d = tmp_path / "wx" / "metar"
    d.mkdir(parents=True)
    old = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(hours=5)).isoformat()
    (d / "KAAA_latest.json").write_text(json.dumps({"stations": [{"station": "KAAA", "raw": "KAAA OLD"}], "fetched_at": old}))
    assert Weather(tmp_path).metar("KAAA") is None


# -- MORA -------------------------------------------------------------------------
def test_mora_grid_from_a_real_cifp_record():
    grid = mora.parse_mora(["S   AS       N39W090          032032027032030032031029039053071057048040027022015"
                            "UNKUNKUNKUNKUNKUNKUNKUNKUNKUNKUNKUNKUNK   001002610"])
    assert mora.mora_at(grid, Point(39.5, -76.9)) == 4000
    assert mora.mora_at(grid, Point(39.5, -79.5)) == 7100
    assert mora.mora_at(grid, Point(39.5, -70.0)) is None        # "UNK"


# -- SimBrief-shaped output ---------------------------------------------------------
class NoWx:
    metar = taf = staticmethod(lambda ident: None)
    surface_wind = staticmethod(lambda ident: (None, None))


def _ofp(db, winds=CALM, grid=None, **kw):
    return ofp.build(route.build(db, _form(**kw), winds), db, NoWx, winds, grid or {}, now=1798550000)


def test_ofp_has_simbriefs_keys_and_only_string_values(db):
    o = _ofp(db, route="FIXBB", altn="KAAA")
    skeleton = json.loads(ofp._SKELETON.read_text(encoding="utf-8"))
    assert set(o) == set(skeleton) and set(o["navlog"]["fix"][0]) == set(skeleton["navlog"]["fix"][0])

    def walk(v):
        if isinstance(v, dict):
            for x in v.values():
                walk(x)
        elif isinstance(v, list):
            for x in v:
                walk(x)
        else:
            assert isinstance(v, str)
    walk(o)
    assert o["params"]["airac"] == "2613" and o["fetch"]["status"] == "Success"


def test_ga_and_airline_callsigns(db):
    ga = _ofp(db)
    assert ga["atc"]["callsign"] == "N7153W" and ga["general"]["icao_airline"] == {}
    air = _ofp(db, airline="swa", flight="1234")
    assert air["atc"]["callsign"] == "SWA1234" and air["general"]["icao_airline"] == "SWA"
    with pytest.raises(PlanError, match="flight number"):
        _ofp(db, airline="SWA")


def test_missing_weather_stays_empty_instead_of_reading_as_good_weather(db):
    o = _ofp(db)
    assert o["origin"]["metar"] == {} and o["origin"]["metar_visibility"] == {} and o["origin"]["metar_ceiling"] == {}


def test_navlog_carries_real_winds_temperature_and_mora(db):
    w = StationWinds([("EMI", Point(39.5, -77.0), WindsAloftProfile.uniform(270, 30, -10.0))])
    o = _ofp(db, winds=w, grid={(39, -78): 4000}, route="FIXBB")
    fix = next(f for f in o["navlog"]["fix"] if f["ident"] == "FIXBB")
    assert (fix["wind_dir"], fix["wind_spd"], fix["oat"], fix["mora"]) == ("270", "30", "-10", "4000")
    assert fix["wind_data"]["level"][2] == {"altitude": "10000", "wind_dir": "270", "wind_spd": "30", "oat": "-10"}


def test_departure_time():
    now = int(dt.datetime(2026, 12, 29, 15, 0, tzinfo=dt.timezone.utc).timestamp())
    assert ofp.departure_epoch({}, now) == now + 1800
    assert ofp.departure_epoch({"dep_time": "16:30"}, now) == now + 5400
    assert ofp.departure_epoch({"dep_time": "0100"}, now) == now + 10 * 3600     # already past today
    with pytest.raises(PlanError):
        ofp.departure_epoch({"dep_time": "25:00"}, now)


def test_fms_leaves_procedure_fixes_to_xplane(db):
    p = route.build(db, _form(route="DEPPY1 FIXBB V1 FIXCC", orig_rwy="33L"), CALM)
    text = ofp.fms_text(p, "2613").splitlines()
    assert text[:7] == ["I", "1100 Version", "CYCLE 2613", "ADEP KAAA", "DEPRWY RW33L", "SID DEPPY1", "SIDTRANS FIXBB"]
    assert "NUMENR 3" in text and any(x.startswith("11 FIXCC V1 6000") for x in text)


# -- server API --------------------------------------------------------------------------
def test_send_writes_the_plan_the_link_serves(db, tmp_path, monkeypatch):
    monkeypatch.setattr(wx, "_http_get_text", _fake_get([]))
    app = App(tmp_path, db=db, grid={})
    v = app.post("/api/send", _form(wind_spd="", route="FIXBB"))
    assert v["winds"].startswith("NOAA forecast at ") and v["legs"][-1]["wind"] == [270, 30] and v["rwy"][0] == "28"
    sent = json.loads((tmp_path / "batc" / "active-plan.json").read_text(encoding="utf-8"))
    assert sent["atc"]["callsign"] == "N7153W" and sent["origin"]["metar_visibility"] == "4800"
    assert app.status()["active"]["orig"] == "KAAA" and app.status()["link"] is False


def test_saved_flights_and_aircraft(db, tmp_path):
    app = App(tmp_path, db=db, grid={})
    app.post("/api/flights/save", {"name": "Home", "form": _form()})
    assert [x["name"] for x in app.get("/api/flights", {})] == ["Home"]
    assert app.post("/api/flights/delete", {"name": "Home"}) == []
    app.post("/api/aircraft/save", AC)
    assert app.get("/api/aircraft", {})[-1]["id"] == "T"
    # saved before the planner had the fields: the type's figures; the user's own win
    assert (app.get("/api/aircraft", {})[-1]["vy"], app.get("/api/aircraft", {})[-1]["vref"]) == (74, 66)
    assert app.post("/api/aircraft/save", AC | {"vy": 79, "vref": 70})[-1]["vy"] == 79
    assert app.get("/api/aircraft", {})[-1]["vref"] == 70


def test_saved_flights_go_to_the_trainers_gns(db, tmp_path):
    from gns430 import Gns430
    from planner_plans import FILE_NAME, PlannerPlans

    def sent():
        return [x["name"] for x in json.loads((tmp_path / "batc" / FILE_NAME).read_text())["plans"]]

    app = App(tmp_path, db=db, grid={})
    app.post("/api/flights/save", {"name": "Home", "form": _form(route="FIXAA V1 FIXCC")})
    g = Gns430(db)
    PlannerPlans(tmp_path / "batc" / FILE_NAME, [g]).poll()
    assert g.fpl_catalog[0].comment == "HOME"
    assert [(w.ident, w.kind) for w in g.fpl_catalog[0].waypoints] == [
        ("KAAA", "apt"), ("FIXAA", "wpt"), ("FIXBB", "wpt"), ("FIXCC", "wpt"), ("KBBB", "apt")]

    rows = app.post("/api/flights/save", {"name": "Typo", "form": _form(route="NOPE")})
    assert "NOPE" in rows[1]["note"] and sent() == ["Home"]
    assert not app.post("/api/flights/gns", {"name": "Home", "on": False})[0]["gns"] and sent() == []
    assert not app.post("/api/flights/save", {"name": "Home", "form": _form()})[0]["gns"]      # the mark outlives a new save
    app.post("/api/flights/gns", {"name": "Home", "on": True})
    for i in range(18):
        rows = app.post("/api/flights/save", {"name": f"X{i:02}", "form": _form()})
    assert [x["name"] for x in rows if not x["gns"]] == ["X17"]
    with pytest.raises(PlanError, match="19"):
        app.post("/api/flights/gns", {"name": "X17", "on": True})
    app.post("/api/flights/delete", {"name": "Typo"})
    assert app.post("/api/flights/gns", {"name": "X17", "on": True})[-1]["gns"] and len(sent()) == 19


def test_flights_saved_by_an_older_planner_fill_the_gns(db, tmp_path):
    (tmp_path / "batc").mkdir()
    (tmp_path / "batc" / "flights.json").write_text(json.dumps([{"name": f"F{i:02}", "form": _form()} for i in range(21)]))
    app = App(tmp_path, db=db, grid={})
    assert [x["gns"] for x in app.get("/api/flights", {})] == [True] * 19 + [False] * 2


def test_xplane_button_links_the_trainer_to_a_running_sim(db, tmp_path, monkeypatch):
    app, started = App(tmp_path, db=db, grid={}), []

    class Trainer:
        def __init__(self, cmd, **kw):
            started.append(cmd)

        def poll(self):
            return 0

        def wait(self, timeout):
            raise server.subprocess.TimeoutExpired("main.py", timeout)

    monkeypatch.setattr(server.subprocess, "Popen", Trainer)
    monkeypatch.setattr(server, "xplane_answers", lambda **kw: False)
    with pytest.raises(PlanError, match="X-Plane is not answering"):
        app.post("/api/trainer-xplane", _form())
    assert started == []
    app.post("/api/trainer", _form())                    # the plain button never needs X-Plane
    assert "--xplane-drive" not in started[0]
    monkeypatch.setattr(server, "xplane_answers", lambda **kw: True)
    app.post("/api/trainer-xplane", _form())
    cfg = main.parse_args(started[1][2:])
    assert cfg.xplane_feed and cfg.xplane_drive and cfg.ap_course == "manual"
    assert (cfg.plan[0], cfg.plan[-1]) == ("KAAA", "KBBB")
    assert cfg.layout == "gps"                           # no dashboard of its own


def test_aircraft_dashboard_reaches_the_trainer(db, tmp_path, monkeypatch):
    app, started = App(tmp_path, db=db, grid={}), []

    class Trainer:
        def __init__(self, cmd, **kw):
            started.append(cmd)

        def poll(self):
            return 0

        def wait(self, timeout):
            raise server.subprocess.TimeoutExpired("main.py", timeout)

    monkeypatch.setattr(server.subprocess, "Popen", Trainer)

    def layout(**ac):
        app.post("/api/trainer", _form(aircraft=AC | ac))
        cfg = main.parse_args(started[-1][2:])
        return cfg.layout, cfg.unit
    assert layout(panel="n7153w") == ("n7153w", "430")
    assert layout(reg="N7153W") == ("n7153w", "430")            # the aircraft it was made for
    assert main.parse_args(started[-1][2:]).fuel_burn == 11.5   # 69 lb/hr
    assert layout(reg="N7153W", panel="")[0] == "gps"           # turned off by the pilot
    assert layout(panel="; rm")[0] == "gps"
    app.post("/api/aircraft/save", AC | {"reg": "N7153W"})
    assert app.get("/api/aircraft", {})[-1]["panel"] == "n7153w"


@pytest.fixture
def trainer(db, tmp_path, monkeypatch):
    """``fly(form, xplane=False, **options)`` -> the trainer's own reading of the command it was started with."""
    app, started = App(tmp_path, db=db, grid={}), []

    class Trainer:
        def __init__(self, cmd, **kw):
            started.append(cmd)

        def poll(self):
            return 0

        def wait(self, timeout):
            raise server.subprocess.TimeoutExpired("main.py", timeout)

    monkeypatch.setattr(server.subprocess, "Popen", Trainer)
    monkeypatch.setattr(server, "xplane_answers", lambda **kw: True)
    monkeypatch.setattr(config_mod, "find_config", lambda explicit=None: None)

    def fly(form=None, *, xplane=False, **options):
        app.post("/api/launch/save", options)
        out = app.post("/api/trainer-xplane" if xplane else "/api/trainer", form or _form())
        assert out["command"].startswith("python main.py --plan ")
        return main.parse_args(started[-1][2:])
    fly.app, fly.started = app, started
    return fly


def test_launch_options_reach_the_trainer(trainer):
    plain = trainer()
    assert (plain.layout, plain.unit, plain.altitude, plain.flight_log, plain.dual) == ("gps", "530", 6000, True, False)
    assert not {"--terrain", "--layout", "--flight-log", "--no-flight-log"} & set(trainer.started[-1])
    cfg = trainer(layout="steam", unit="530w", dual=True, terrain=True, no_device=True, manual=True, ap_test=True,
                  ap_course="auto", altitude="3,500", time_warp="5", wx_auto_refresh=True, flight_log=False,
                  gdl90=True, gdl90_discover=True, gdl90_host="192.168.1.20")
    assert (cfg.layout, cfg.unit, cfg.altitude, cfg.time_warp, cfg.ap_course) == ("steam", "530w", 3500, 5, "auto")
    assert cfg.dual and cfg.terrain and cfg.no_device and cfg.ap_test and cfg.wx_auto_refresh and cfg.gdl90 and cfg.gdl90_discover
    assert not cfg.gps_follow and not cfg.flight_log and cfg.gdl90_host == "192.168.1.20"
    assert trainer.app.get("/api/launch", {})["values"]["terrain"]                 # remembered


def test_every_launch_option_is_one_the_trainer_has():
    keys = {o.key for o in launch.OPTIONS} - {"xplane", *(o.key for o in launch.OPTIONS if o.group == launch.FAILURE_GROUP)}
    assert keys <= set(config_mod.DEFAULTS)


def test_launch_panel_overrules_the_aircrafts_own(trainer):
    photo = _form(aircraft=AC | {"panel": "n7153w"})
    cfg = trainer(photo)
    assert (cfg.layout, cfg.unit, cfg.fuel_burn) == ("n7153w", "430", 11.5)
    cfg = trainer(photo, layout="stack")
    assert (cfg.layout, cfg.unit, cfg.fuel_burn) == ("stack", "530", 0)
    assert trainer(layout="dual").dual                                            # the panel needs the second unit
    with pytest.raises(PlanError, match="one GPS unit"):
        trainer(photo, dual=True)


def test_launch_rejects_what_the_trainer_cannot_use(trainer):
    for bad in ({"altitude": "low"}, {"altitude": "99999"}, {"gdl90_host": "--config"}, {"xplane_host": "a b"}):
        with pytest.raises(PlanError):
            trainer(**bad)
    assert trainer(layout="; rm", time_warp="7").layout == "gps"


def test_unticked_boxes_turn_off_what_the_settings_file_turns_on(trainer, tmp_path, monkeypatch):
    path = tmp_path / "octavi.json"
    path.write_text(json.dumps({"terrain": True, "no_device": True, "flight_log": False, "xplane_feed": True,
                                "gdl90_host": "10.0.0.5"}))
    monkeypatch.setattr(config_mod, "find_config", lambda explicit=None: path)
    shown = trainer.app.get("/api/launch", {})["values"]
    assert shown["terrain"] and shown["no_device"] and not shown["flight_log"] and shown["gdl90_host"] == "10.0.0.5"
    cfg = trainer()                                                               # nothing chosen: the file's settings
    assert cfg.terrain and cfg.no_device and not cfg.flight_log
    assert not cfg.xplane_feed                                                    # the plain button never links
    cfg = trainer(terrain=False, no_device=False, flight_log=True, gdl90_host="")
    assert not cfg.terrain and not cfg.no_device and cfg.flight_log and cfg.gdl90_host == "255.255.255.255"


@pytest.mark.parametrize("mode, feed, drive", [("takeover", True, True), ("drive", False, True), ("follow", True, False)])
def test_how_the_xplane_button_starts(trainer, mode, feed, drive):
    cfg = trainer(xplane=True) if mode == "takeover" else None
    if cfg is None:
        trainer.app.post("/api/launch/save", {"xplane": mode})
        trainer.app.post("/api/trainer-xplane", _form())
        cfg = main.parse_args(trainer.started[-1][2:])
    assert (cfg.xplane_feed, cfg.xplane_drive) == (feed, drive)


def test_failure_boxes_come_from_the_trainers_list(monkeypatch):
    monkeypatch.setattr(config_mod, "find_config", lambda explicit=None: None)
    for key, value in {"failures": "", "failure_count": 1, "failure_window": "5-45", "failure_alert": "late"}.items():
        monkeypatch.setitem(config_mod.DEFAULTS, key, value)
    monkeypatch.setitem(sys.modules, "failures", None)                            # a trainer without failures
    assert "failures" not in launch.describe({})["values"] and "failure_count" not in launch.describe({})["values"]
    assert launch.arguments({"failures": ["vacuum"]}) == []
    row = SimpleNamespace
    monkeypatch.setitem(sys.modules, "failures", SimpleNamespace(FAILURES=(
        row(id="alternator", label="Alternator", group="Electrical"), row(id="vacuum", label="Vacuum pump", group="Instruments"))))
    shown = launch.describe({"failures": ["vacuum", "gone"]})
    assert shown["values"]["failures"] == ["vacuum"]
    assert launch.arguments({}) == launch.arguments({"failure_count": "2"}) == []
    assert launch.arguments({"failures": ["vacuum", "alternator"], "failure_count": "2", "failure_window": "1-9", "failure_alert": "now"}) \
        == ["--failures", "alternator,vacuum", "--failure-count", "2", "--failure-window", "1-9", "--failure-alert", "now"]
    for bad in ({"failure_window": "soon"}, {"failure_window": "9-1"}, {"failure_count": "0"}):
        with pytest.raises(PlanError):
            launch.clean(bad)


def test_the_trainer_accepts_the_failures_ticked(trainer):
    assert trainer().failures == ()
    shown = trainer.app.get("/api/launch", {})["options"]
    ids = [c[0] for c in next(o for o in shown if o["key"] == "failures")["choices"]]
    cfg = trainer(failures=ids, failure_count="3", failure_window="0", failure_alert="never")
    assert (cfg.failures, cfg.failure_count, cfg.failure_window, cfg.failure_alert) == (tuple(ids), 3, (0.0, 0.0), "never")


def test_the_picked_approach_is_loaded(trainer, db):
    db.add_procedure(Procedure("KBBB", "I27", "approach", "I", {
        "FIXCC": (_leg(10, "FIXCC", "IF"),), "": (_leg(20, "FIXBB", "IF"),)}))
    assert trainer.app.get("/api/airport", {"id": "KBBB"})["approaches"] == [{"ident": "I27", "name": "ILS 27", "trans": ["FIXCC"]}]
    assert trainer(_form(appr="I27", appr_trans="FIXCC")).approach == ["KBBB", "I27", "FIXCC"]
    assert trainer(_form()).approach == []
    for wrong in ({"appr": "I09"}, {"appr": "I27", "appr_trans": "NOPE"}):
        with pytest.raises(PlanError, match="Pick it again"):
            trainer(_form(**wrong))


def test_xplane_answers_needs_a_position():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sim:
        sim.bind(("127.0.0.1", 0))
        sim.settimeout(5)
        port = sim.getsockname()[1]
        assert not server.xplane_answers(0.2, xplane_port=port)

        def reply():
            while True:
                _data, addr = sim.recvfrom(2048)
                try:
                    sim.sendto(b"RREF," + b"".join(struct.pack("<if", i, v) for i, v in
                                                   ((0, 39.0), (1, -77.0), (2, 100.0))), addr)
                except OSError:
                    return
                if addr != old:
                    return
        old = sim.recvfrom(2048)[1]                      # left over from the silent try
        t = threading.Thread(target=reply, daemon=True)
        t.start()
        assert server.xplane_answers(3.0, xplane_port=port)
        t.join(5)
