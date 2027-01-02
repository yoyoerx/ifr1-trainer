"""The N7153W panel's instruments agree with each other: speed, climb, pitch and tachometer (FINDINGS F117, F118)."""
import pytest

import performance as perf
from instruments import VerticalSpeed
from navmath import Point
from sim_model import _GLIDE_RATIO, GLIDE_IAS_KT, SimModel, density_ratio, tas_from_ias


def cruise(ias=105.0):
    s = SimModel(pos=Point(40.0, -74.0), heading_deg=90.0, altitude_ft=4000.0, tas_kt=tas_from_ias(ias, 4000.0))
    s.has_power_model = True
    s.command(altitude=4000.0, ias=ias)
    fly(s, 20)
    return s


def fly(s, sec):
    for _ in range(round(sec * 10)):
        s.step(0.1)
    return s.state


MPH = 1 / 1.15078


@pytest.mark.parametrize("alt, mph, rpm", [                 # read off "True Airspeed and RPM vs Density Altitude", 2400 lb
    (0, 117.7, 2240), (0, 125.8, 2362), (0, 133.6, 2490), (3000, 127, 2395), (6000, 120.5, 2364), (6000, 130.9, 2484),
    (6000, 141.4, 2615), (7500, 126.8, 2457), (7500, 137, 2576)])
def test_cruise_rpm_is_the_handbook_charts(alt, mph, rpm):
    assert perf.rpm(mph * MPH, density_ratio(alt), 0.0) == pytest.approx(rpm, abs=45)


@pytest.mark.parametrize("alt, mph, pct", [(0, 117.7, 55), (0, 133.6, 75), (3000, 127.9, 65), (6000, 120.5, 55), (6000, 141.4, 75)])
def test_percent_power_is_the_handbook_charts(alt, mph, pct):
    s = density_ratio(alt)
    assert 100 * perf.power(perf.rpm(mph * MPH, s, 0.0), mph * MPH, s) == pytest.approx(pct, abs=3)


@pytest.mark.parametrize("alt, mph", [(0, 151.7), (4000, 150.0), (7800, 143.9), (10800, 135.0)])
def test_top_speed_is_the_handbook_charts(alt, mph):
    s = density_ratio(alt)
    top = max(v / 10 for v in range(900, 1500) if perf.climb_at_full_throttle(v / 10, s) > 0)
    assert top / MPH == pytest.approx(mph, abs=4)


@pytest.mark.parametrize("alt, fpm", [(0, 750), (4000, 592), (8000, 434), (12000, 276)])
def test_climb_is_the_handbook_charts(alt, fpm):
    assert perf.climb_at_full_throttle(tas_from_ias(74, alt), density_ratio(alt)) == pytest.approx(fpm, abs=70)


def test_full_throttle_standing_still_is_within_the_type_certificate():
    assert 2275 <= perf.full_throttle_rpm(0.0, 1.0) <= 2450


def test_the_drag_agrees_with_the_engine_out_glide():
    assert perf._LB / perf.drag_lb(GLIDE_IAS_KT, 1.0) == pytest.approx(_GLIDE_RATIO, abs=.5)


def test_speeding_up_level_raises_the_rpm_before_the_speed():
    s = cruise()
    rpm = s.rpm
    s.command(ias=112.0)
    st = fly(s, 2)
    assert s.rpm > rpm + 80 and st.ias_kt < 107 and st.altitude_ft == pytest.approx(4000)
    fly(s, 60)
    assert s.state.ias_kt == pytest.approx(112, abs=.5) and rpm + 50 < s.rpm


def test_slowing_down_level_takes_power_off_then_some_back_and_raises_the_nose():
    s = cruise()
    rpm, pitch = s.rpm, s.state.pitch_deg
    s.command(ias=80.0)
    fly(s, 5)
    low = s.rpm
    st = fly(s, 60)
    assert low < s.rpm < rpm and st.ias_kt == pytest.approx(80, abs=.5) and st.pitch_deg > pitch + 3


def test_a_descent_at_a_steady_speed_lowers_the_rpm():
    s = cruise()
    rpm = s.rpm
    s.command(vs=-500.0)
    st = fly(s, 20)
    assert st.ias_kt == pytest.approx(105, abs=.5) and s.rpm < rpm - 150


def test_a_descent_too_steep_for_idle_gains_speed():
    s = cruise()
    s.command(vs=-1600.0)
    st = fly(s, 30)
    assert st.ias_kt > 109 and s.rpm == pytest.approx(perf.idle_rpm(st.tas_kt), abs=2)


def test_a_climb_too_steep_for_full_throttle_costs_speed_then_eases():
    s = cruise()
    s.command(vs=1600.0)
    assert fly(s, 10).ias_kt < 100
    st = fly(s, 80)
    assert st.ias_kt == pytest.approx(perf.VY_IAS_KT, abs=1) and 350 < st.vs_fpm < 700
    assert s.rpm == pytest.approx(perf.full_throttle_rpm(st.tas_kt, density_ratio(st.altitude_ft)), abs=2)


@pytest.mark.parametrize("dt", [1 / 30, 0.5])
def test_the_vsi_moves_at_once_and_settles_in_six_to_nine_seconds(dt):
    v = VerticalSpeed()
    v.update(0.0, 4000.0, dt)
    t, shown = 0.0, []
    while t < 9.0:
        t += dt
        shown.append((t, v.update(500.0, 4000.0, dt)))
    assert 0 < shown[0][1] < 200                                        # the trend, not yet the rate
    assert next(fpm for t, fpm in shown if t >= 3.0) < 420
    assert next(fpm for t, fpm in shown if t >= 8.0) > 485


def test_the_vsi_starts_afresh_after_a_reposition():
    v = VerticalSpeed()
    v.update(0.0, 4000.0, 0.1)
    assert v.update(700.0, 9000.0, 0.1) == 700.0
