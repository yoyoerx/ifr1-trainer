"""Tests for batc/foreflight.py - ForeFlight plans into the planner. No outside network."""

import base64
import datetime as dt
import http.client
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))
sys.path.insert(0, os.path.dirname(__file__))

from batc import foreflight, route  # noqa: E402
from batc.route import PlanError  # noqa: E402
from batc.server import App  # noqa: E402
from test_batc import AC, CALM, db  # noqa: E402,F401  (db is a fixture)

POS = {"KAAA": (39.0, -77.0), "KBBB": (40.0, -78.0), "FIXAA": (39.2, -77.2), "FIXBB": (39.5, -77.5), "FIXCC": (39.8, -77.8),
       "EMI": (39.5, -77.0), "MYBARN": (39.4, -77.3)}
NOW = dt.datetime(2026, 12, 29, 15, 0, tzinfo=dt.timezone.utc)


def _fpl(*idents, etd="20261229T18:30:00Z", alt="<altitude-ft>8000</altitude-ft>", pos=POS):
    table = "".join(f"<waypoint><identifier>{i}</identifier><type>INT</type><lat>{pos[i][0]}</lat><lon>{pos[i][1]}</lon></waypoint>"
                    for i in idents)
    pts = "".join(f"<route-point><waypoint-identifier>{i}</waypoint-identifier><waypoint-type>INT</waypoint-type></route-point>"
                  for i in idents)
    return ('<?xml version="1.0" encoding="utf-8"?>\n<flight-plan xmlns="http://www8.garmin.com/xmlschemas/FlightPlan/v1">'
            "<aircraft><aircraft-tailnumber>N7153W</aircraft-tailnumber></aircraft>"
            f"<flight-data><etd-zulu>{etd}</etd-zulu>{alt}</flight-data>"
            f"<waypoint-table>{table}</waypoint-table><route><route-name>X</route-name>{pts}</route></flight-plan>")


def _load(db, *idents, **kw):
    return foreflight.import_plan(db, _fpl(*idents, **kw).encode(), NOW)


def _flown(db, form):
    return [p.ident for p in route.build(db, form | {"aircraft": AC}, CALM).points]


def test_file_fills_the_form(db):
    p = _load(db, "KAAA", "EMI", "KBBB")
    f = p["form"]
    assert (f["orig"], f["dest"], f["route"], f["altitude"], f["dep_time"]) == ("KAAA", "KBBB", "EMI", "8000", "18:30")
    assert p["tail"] == "N7153W" and p["notes"] == [] and p["label"] == "KAAA to KBBB"


@pytest.mark.parametrize("encoding", ["utf-8", "utf-8-sig", "utf-16", "utf-16-le"])
def test_encodings_that_do_not_match_the_xml_header(db, encoding):
    assert foreflight.import_plan(db, _fpl("KAAA", "EMI", "KBBB").encode(encoding), NOW)["form"]["route"] == "EMI"


def test_airway_is_recognised_from_its_fixes(db):
    out = foreflight._airways(db, ["EMI", "FIXAA", "FIXBB", "FIXCC"], first=True)
    assert out == ["EMI", "FIXAA", "V1", "FIXCC"]
    assert foreflight._airways(db, ["FIXAA", "FIXBB"], first=True) == ["FIXAA", "FIXBB"]


def test_sid_and_star_are_recognised_and_the_path_is_unchanged(db):
    p = _load(db, "KAAA", "FIXAA", "FIXBB", "KBBB")
    assert (p["form"]["sid"], p["form"]["sid_trans"]) == ("DEPPY1", "FIXBB")
    assert any("DEPPY1" in n for n in p["notes"]) and _flown(db, p["form"]) == ["KAAA", "FIXAA", "FIXBB", "KBBB"]
    p = _load(db, "KAAA", "EMI", "FIXBB", "FIXCC", "KBBB")
    assert (p["form"]["star"], p["form"]["star_trans"]) == ("ARRVV2", "FIXBB")
    assert _flown(db, p["form"]) == ["KAAA", "EMI", "FIXBB", "FIXCC", "KBBB"]


def test_user_waypoints_are_left_out_and_named(db):
    p = _load(db, "KAAA", "MYBARN", "EMI", "KBBB")
    assert p["form"]["route"] == "EMI" and any("MYBARN" in n for n in p["notes"])


def test_same_name_somewhere_else_is_not_used(db):
    p = _load(db, "KAAA", "EMI", "KBBB", pos=POS | {"EMI": (45.0, -90.0)})
    assert p["form"]["route"] == "" and any("EMI" in n for n in p["notes"])


def test_missing_altitude_and_old_departure_time(db):
    p = _load(db, "KAAA", "EMI", "KBBB", alt="", etd="20261220T10:00:00Z")
    assert "altitude" not in p["form"] and p["form"]["dep_time"] == "" and any("altitude" in n for n in p["notes"])


def test_pasted_route_text(db):
    f = foreflight.import_plan(db, b"kaaa FIXAA V1 FIXCC kbbb")["form"]
    assert (f["orig"], f["route"], f["dest"]) == ("KAAA", "FIXAA V1 FIXCC", "KBBB")


@pytest.mark.parametrize("raw, text", [
    (b"", "no flight plan"), (b"KAAA", "start and end"), (b"FIXAA FIXBB", "start and end"), (b"<flight-plan><a>", "damaged"),
    (b"<gpx/>", "not a ForeFlight"), (b"<flight-plan/>", "no route"),
    (b'<!DOCTYPE x [<!ENTITY a "b">]><flight-plan/>', "not a ForeFlight")])
def test_bad_input_says_what_is_wrong(db, raw, text):
    with pytest.raises(PlanError, match=text):
        foreflight.import_plan(db, raw)


def test_plan_must_end_at_an_airport(db):
    with pytest.raises(PlanError, match="EMI"):
        _load(db, "KAAA", "EMI")


# -- server and receiver -------------------------------------------------------
def test_page_upload(db, tmp_path):
    app = App(tmp_path, db=db, grid={})
    body = {"file": base64.b64encode(_fpl("KAAA", "EMI", "KBBB").encode("utf-16")).decode()}
    assert app.post("/api/import", body)["form"]["route"] == "EMI"


def _send(port, method, body=None, headers=None):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=5)
    c.request(method, "/", body, headers or {})
    r = c.getresponse()
    return r.status, r.read().decode()


def test_receiver_is_off_by_default_and_only_holds_the_plan(db, tmp_path):
    app = App(tmp_path, db=db, grid={})
    assert app.status()["receive"] == "" and app.status()["incoming"] is None
    app.cfg["receive_port"] = 0                                  # any free port
    port = int(app.receive(True)["receive"].rstrip("/").rsplit(":", 1)[1])
    try:
        assert _send(port, "GET")[0] == 200
        assert _send(port, "POST", b"nonsense")[0] == 400
        assert _send(port, "POST", b"KAAA EMI KBBB", {"Origin": "http://evil.example"})[0] == 403
        assert app.status()["incoming"] is None
        code, text = _send(port, "POST", _fpl("KAAA", "EMI", "KBBB").encode())
        assert code == 200 and "KAAA to KBBB" in text
        assert app.status()["incoming"]["label"] == "KAAA to KBBB"
        assert app.get("/api/incoming", {})["form"]["route"] == "EMI"
        assert not (tmp_path / "batc" / "active-plan.json").exists()   # nothing reaches BeyondATC by itself
    finally:
        app.receive(False)
    assert app.status()["receive"] == ""
