"""The per-flight text record (flightlog.py)."""
from types import SimpleNamespace as NS

import flightlog
from autopilot import Autopilot
from gpsnav import NavState
from navmath import Point
from radios import AudioPanel
from sim_model import SimModel


class Clock:
    t = 0.0

    def __call__(self):
        return self.t


def _world():
    w = NS(ap=Autopilot(), gps_follow=False, manual_heading=305.0, magvar=-11.0, feed_live=False,
           radios=NS(audio=AudioPanel(), nav1=NS(active_mhz=111.9, station_ident="IHGR", obs_deg=0.0)),
           baro_inhg=30.17, pressure_inhg=30.16, ias_target=110.0, _ias_managed=False, paused=False, ground_status="", gns=NS(messages=[]))
    nav = NavState(valid=True, mode="LEG", cdi_source="GPS", from_ident="EMI", to_ident="HAIGS", dtk=301.0, xtk_nm=-1.5)
    own = SimModel(pos=Point(39.5, -77.1), heading_deg=305.0, altitude_ft=3000.0, tas_kt=110.0).state
    return w, NS(nav=nav, own=own)


def test_records_changes_once_and_knobs_when_they_settle(tmp_path):
    clock, (w, fr) = Clock(), _world()
    log = flightlog.FlightLog(tmp_path / "flights", clock=clock)

    def text():
        return log.path.read_text(encoding="utf-8")

    log.sample(w, fr)
    assert "flying: heading 316" in text() and "leg: LEG EMI>HAIGS DTK 312" in text()
    assert "1.50 nm left of course" in text()
    n = len(text())
    clock.t = 5.0
    log.sample(w, fr)
    assert len(text()) == n                       # nothing changed, position not due yet
    w.ap.press_nav()
    w.gns.messages.append("Set course to 312°")
    log.sample(w, fr)
    log.sample(w, fr)
    assert text().count("flying: autopilot; autopilot: NAV") == 1
    assert text().count("message: Set course to 312") == 1
    for i, deg in enumerate((10.0, 20.0, 30.0)):  # turning the knob
        clock.t, w.radios.nav1.obs_deg = 6.0 + i * 0.2, deg
        log.sample(w, fr)
    assert text().count("course knob") == 1       # only the first line, from the start
    clock.t = 8.0
    log.sample(w, fr)
    assert "course knob: 030" in text() and "course knob: 020" not in text()
    n = text().count("  at ")
    clock.t = 40.0
    log.sample(w, fr)
    assert text().count("  at ") == n + 1
    log.close()


def test_a_folder_that_cannot_be_written_switches_the_log_off(tmp_path, capsys):
    (tmp_path / "flights").write_text("a file is in the way")
    log = flightlog.FlightLog(tmp_path / "flights")
    log.sample(*_world())
    assert "Flight log off" in capsys.readouterr().out


def test_keeps_only_the_newest_files(tmp_path):
    for i in range(40):
        (tmp_path / f"flight-20260101-0000{i:02d}.log").touch()
    flightlog.FlightLog(tmp_path).close()
    assert len(list(tmp_path.glob("flight-*.log"))) == flightlog.KEEP


def test_each_approach_grade_is_written_once(tmp_path):
    from scoring import ApproachResult
    clock, (w, fr) = Clock(), _world()
    w.score = NS(results=[])
    log = flightlog.FlightLog(tmp_path / "flights", clock=clock)
    log.sample(w, fr)
    w.score.results.append(ApproachResult("KFDK ILS 23", "landed", 91))
    for _ in range(3):
        log.sample(w, fr)
    log.grades(w)
    log.close()
    text = log.path.read_text(encoding="utf-8")
    assert text.count("approach KFDK ILS 23: 91 of 100, within instrument rating tolerances, landed") == 1
