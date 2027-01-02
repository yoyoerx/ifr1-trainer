"""The N7153W panel's tanks (fuel.py)."""
import pytest

from fuel import Fuel, burn_factor


@pytest.mark.parametrize("ias, vs, factor", [(110, 0, 1), (85, 700, 1.35), (110, 250, 1.175), (110, -500, .6), (5, 0, .15)])
def test_burn_follows_the_phase_of_flight(ias, vs, factor):
    assert burn_factor(ias, vs) == pytest.approx(factor)


@pytest.mark.parametrize("power, gph", [(.75, 10), (.55, 7.2), (1, 13.5), (0, 1.5)])
def test_burn_follows_the_engines_power(power, gph):
    f = Fuel()
    f.burn(.1, 110, -500, power)                       # the power counts, not the descent
    assert f.gph == pytest.approx(gph)


def test_only_the_tank_in_use_runs_down_and_it_can_run_dry():
    f = Fuel()
    f.burn(1, 110, 0)
    assert f.gal == {"l": 15, "r": 25} and f.press_psi > 0
    f.burn(2, 110, 0)
    assert f.gal["l"] == 0 and f.empty and f.press_psi == 0
    f.select("r")
    assert not f.empty and f.press_psi > 0 and not f.running
    f.burn(3 / 3600, 70, -780)
    assert not f.running and f.gph == 0                # the line is still filling
    f.burn(3 / 3600, 70, -780)
    assert f.running and f.gal["r"] == 25
    f.add("r", 5)
    assert f.gal["r"] == 25                            # no more than it holds
    f.add("l", 5)
    assert f.gal["l"] == 5


def test_a_cruise_burn_of_nothing_means_the_handbook_figure():
    assert Fuel(0).gph == 10 and Fuel(11.5).gph == 11.5
