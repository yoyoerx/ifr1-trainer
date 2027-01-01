"""The altimeter setting, the outside pressure and the autopilot's altitude (F88)."""
from types import SimpleNamespace as NS

import pytest

import main as main_mod
from autopilot import Vert
from datasrc import wx
from instruments import six_pack
from navdata.model import Airport
from navmath import Point
from test_render import _bare_world, db  # noqa: F401


@pytest.fixture
def world(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(main_mod, "_cached_pressures", lambda db: [])
    w = _bare_world(db)
    w.gps_follow, w.hand_turn, w.manual_heading = False, 0, 90.0
    w.sim = main_mod.simmod.SimModel(pos=Point(40.0, -74.0), heading_deg=90.0, altitude_ft=4000.0, tas_kt=110.0)
    return w


def fly(w, seconds):
    for _ in range(int(seconds * 5)):
        fr = w.tick(0.2)
    return fr


def test_the_autopilot_levels_off_with_the_selected_altitude_on_the_altimeter(world):
    w = world
    w.baro_inhg = 30.17
    w.ap.press_hdg()
    w.ap.set_preselect(2800)
    w.ap.press_vs()
    w.ap.set_vs_target(-800)
    fr = fly(w, 240)
    assert w.ap.vertical is Vert.ALT
    assert fr.sixpack.altitude_ft == pytest.approx(2800, abs=5)
    assert fr.own.altitude_ft == pytest.approx(2550, abs=5)


def test_turning_the_altimeter_knob_in_alt_hold_moves_the_aircraft(world):
    w = world
    w.ap.press_hdg()
    w.ap.press_alt()
    fly(w, 5)
    assert w.ap.alt_hold_ft == pytest.approx(4000)
    w.baro_inhg = 30.02
    fr = fly(w, 60)
    assert fr.sixpack.altitude_ft == pytest.approx(4000, abs=5) and fr.own.altitude_ft == pytest.approx(3900, abs=5)
    assert w._held_altitude() == pytest.approx(3900)


def test_the_right_setting_gives_the_true_altitude(world, monkeypatch):
    """The reported flight: 30.17 is the local pressure, so 2,800 on the altimeter is 2,800 ft for ATC."""
    w = world
    monkeypatch.setattr(main_mod, "_cached_pressures", lambda db: [(Point(40.1, -74.0), 30.17), (Point(41.0, -74.0), 29.5)])
    fr = w.tick(0.2)
    assert w.baro_inhg == 30.17 and fr.sixpack.altitude_ft == pytest.approx(fr.own.altitude_ft)
    assert fr.sixpack.pressure_alt_ft == pytest.approx(fr.own.altitude_ft - 250)
    w.ap.press_hdg()
    w.ap.press_alt()
    fr = fly(w, 5)
    assert fr.own.altitude_ft == pytest.approx(4000, abs=1)


def test_a_setting_the_pilot_dialled_is_kept_and_a_new_station_comes_in_gradually(world):
    w = world
    w.baro_inhg, w._pressures, w._pressures_t = 30.00, [(w.sim.pos, 30.17)], 1e9
    w._update_pressure(w.sim.pos, 0.2)
    assert w.baro_inhg == 30.00 and w.altimeter_error_ft == pytest.approx(-170)
    w._pressures = [(w.sim.pos, 30.10)]
    w._update_pressure(w.sim.pos, 60.0)
    assert w.pressure_inhg == pytest.approx(30.14)
    w._pressures = [(Point(10.0, -74.0), 28.5)]                # too far away: keep the last
    w._update_pressure(w.sim.pos, 60.0)
    assert w.pressure_inhg == pytest.approx(30.14)


def test_only_recent_readable_metars_count(db, tmp_path):  # noqa: F811
    for ident in ("KNEW", "KOLD", "KNIL"):
        db.add_airport(Airport(ident, Point(40.0, -74.0)))
    m = lambda s, v: {"stations": [{"station": s, "raw": "", "altim_inhg": v}]}
    wx._cache(tmp_path, "metar", "KNEW", m("KNEW", 30.161942))
    wx._cache(tmp_path, "metar", "KNIL", m("KNIL", None))
    wx._cache(tmp_path, "metar", "KFAR", m("KFAR", 29.0))      # not in the nav data
    d = wx.wx_dir(tmp_path) / "metar"
    (d / "KOLD_latest.json").write_text('{"stations": [{"station": "KOLD", "altim_inhg": 29.5}], "fetched_at": "2026-01-01T00:00:00+00:00"}')
    (d / "KBAD_latest.json").write_text("{")
    assert main_mod._cached_pressures(db, tmp_path) == [(Point(40.0, -74.0), 30.16)]
    assert main_mod._cached_pressures(db, tmp_path / "none") == []


def test_six_pack_altitudes():
    sp = six_pack(NS(altitude_ft=2800.0), 0.0, 30.17, 29.92)
    assert sp.altitude_ft == pytest.approx(3050) and sp.pressure_alt_ft == pytest.approx(2800)
