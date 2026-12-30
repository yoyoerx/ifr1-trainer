"""The wet compass's turning and acceleration errors (instruments.WetCompass)."""
import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pytest

import instruments as instr
from navmath import angle_diff

DT, DIP = 1 / 30, 66.0


def settled(hdg, tas=110.0, dip=DIP):
    c = instr.WetCompass()
    for _ in range(30):
        c.update(hdg, tas, dip, DT)
    return c


def turn(start, end, *, dip=DIP, dt=DT, tas=110.0):
    """A standard-rate turn; returns (compass, {heading: reading})."""
    c, h, seen = settled(start, tas, dip), start, {}
    step = 3.0 * dt if end > start else -3.0 * dt
    for _ in range(round((end - start) / step)):
        h += step
        seen[round(h, 3)] = c.update(h % 360, tas, dip, dt)
    return c, seen


def speed_change(hdg, kt_s, seconds=6):
    c, v = settled(hdg), 110.0
    for _ in range(round(seconds / DT)):
        v += kt_s * DT
        shown = c.update(hdg, v, DIP, DT)
    return c, v, angle_diff(shown, hdg)            # + = reads clockwise of the heading


def test_reads_the_heading_in_steady_flight():
    for h in range(0, 360, 30):
        assert settled(h).update(h, 110, DIP, DT) == pytest.approx(h, abs=0.01)


@pytest.mark.parametrize("way", [1, -1])
def test_a_turn_from_north_starts_out_backward_and_lags(way):
    _, seen = turn(0, 90 * way)
    early = angle_diff(seen[9.0 * way], 0)
    assert early * way < -5                         # first it swings the wrong way
    assert (angle_diff(seen[30.0 * way], 30 * way)) * way < -15      # then it is behind


@pytest.mark.parametrize("start", [90, 270])
def test_rolling_out_undershoot_north_overshoot_south(start):
    way = 1 if start == 270 else -1
    _, seen = turn(start, start + 90 * way)
    north = angle_diff(list(seen.values())[-1], 0) * way
    _, seen = turn(start, start - 90 * way)
    south = angle_diff(list(seen.values())[-1], 180) * -way
    assert -45 < north < -20                        # still short of north at north
    assert 20 < south < 45                          # already past south at south


def test_it_settles_on_the_heading_after_the_turn():
    c, _ = turn(270, 360)
    for _ in range(round(10 / DT)):
        shown = c.update(0.0, 110, DIP, DT)
    assert abs(angle_diff(shown, 0)) < 1


@pytest.mark.parametrize("hdg, toward_north", [(90, -1), (270, 1)])
def test_accelerate_north_decelerate_south(hdg, toward_north):
    assert speed_change(hdg, 2.0)[2] * toward_north > 8
    assert speed_change(hdg, -2.0)[2] * toward_north < -8


def test_no_acceleration_error_on_north_or_south():
    for h in (0, 180):
        assert abs(speed_change(h, 2.0)[2]) < 0.5


def test_errors_come_from_dip():
    _, seen = turn(0, 30, dip=0.0)
    assert all(abs(angle_diff(v, h)) < 4 for h, v in seen.items())          # next to none at the magnetic equator
    _, seen = turn(0, 30, dip=-DIP)
    assert angle_diff(seen[9.0], 9) > 5                                     # and reversed in the south


def test_a_steep_bank_is_limited_by_the_bowl():
    assert instr.compass_pull(0, 20, DIP) == pytest.approx(instr.compass_pull(0, 60, DIP))


def test_frame_length_and_repositioning_do_not_disturb_it():
    a, b = (turn(0, 60, dt=dt)[1][60.0] for dt in (1 / 30, 1 / 10))
    assert abs(angle_diff(a, b)) < 3
    c = settled(0)
    assert c.update(200, 110, DIP, DT) == pytest.approx(200)


def test_the_trainer_passes_it_to_the_panel(monkeypatch):
    import main as main_mod
    import navdata
    from test_render import db as db_fixture
    db = (getattr(db_fixture, "__wrapped__", None) or db_fixture._get_wrapped_function())()
    monkeypatch.setattr(navdata, "load", lambda *a, **k: db)
    w = main_mod.World(main_mod.parse_args(["--no-device", "--manual", "--plan", "ALFA BRAVO CHAR"]))
    assert 50 < w.mag_dip < 75
    w.sim.heading = w.manual_heading = w.magvar % 360                       # magnetic north
    for _ in range(60):
        fr = w.tick(DT)
    assert abs(angle_diff(fr.sixpack.compass_deg, fr.sixpack.heading_deg)) < 1
    w.manual_heading = (w.manual_heading + 90) % 360
    for _ in range(90):
        fr = w.tick(DT)
    assert angle_diff(fr.sixpack.compass_deg, fr.sixpack.heading_deg) < -10
