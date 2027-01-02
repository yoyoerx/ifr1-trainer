"""What fails, how it shows and what cures it (failures.py), and the same in the whole trainer."""
import random
from dataclasses import replace

import pygame
import pytest

import config
import failures
import main as main_mod
import switches_window
from instruments import SixPack
from test_photo_controls import press, rig  # noqa: F401  (fixture)
from test_render import db  # noqa: F401  (fixture)

LEVEL = SixPack(airspeed_kt=105, pitch_deg=2, altitude_ft=5000, pressure_alt_ft=5000, heading_deg=90, turn_rate_dps=1)


def systems(fid=None, variant=None, **kw):
    s = failures.Systems(**kw)
    if fid:
        if variant:
            s.rng.choice = lambda options: variant if variant in options else options[0]
        s.begin(fid, 105, 5000)
    return s


def run(s, seconds, dt=0.5, **kw):
    for _ in range(round(seconds / dt)):
        s.step(dt, **{"ias_kt": 105, "pressure_alt_ft": 5000, **kw})


def test_nothing_fails_and_nothing_changes_unless_asked():
    s = systems()
    run(s, 7200, dt=5)
    assert s.indicate(LEVEL) is LEVEL
    assert not s.began and s.engine_ok and s.power_factor == 1 and s.rpm_change(3) == 0 and s.fuel_psi(4) == 4
    assert s.amps == pytest.approx(s.load_amps + 2) and s.volts == 14


def test_the_allowed_ones_start_inside_the_window_and_only_as_many_as_asked():
    for seed in range(20):
        s = failures.Systems(failures.IDS, 3, (5, 10), rng=random.Random(seed))
        assert len(s.due) == 3 and all(300 <= t <= 600 for t in s.due.values())
    s = failures.Systems(("gps",), 5, (1, 1))
    run(s, 300, ias_kt=5)                      # on the ground behind X-Plane
    assert not s.began
    run(s, 59)
    assert not s.began
    run(s, 2)
    assert set(s.began) == {"gps"}


@pytest.mark.parametrize("how, breaker", [("field", "amp"), ("output", "gen")])
def test_a_popped_breaker_takes_the_alternator_and_pushing_it_in_brings_it_back(how, breaker):
    s = systems("alternator", how)
    assert s.breakers_out == {breaker} and s.amps == 0
    run(s, 600)
    assert s.volts < 12.5 and s.charge < 1
    s.breakers_out.discard(breaker)
    run(s, 1)
    assert s.amps > s.load_amps + 2 and "alternator" in s.acted       # it also charges the battery


def test_the_relay_resets_after_30_seconds_with_the_master_off():
    s = systems("alternator", "relay")
    s.press("master")
    run(s, 20)
    assert not s.powered("gns")
    s.press("master")
    run(s, 5)
    assert s.amps == 0                         # too short
    s.press("master")
    run(s, 31)
    s.press("master")
    assert s.amps > 0


def test_a_short_pops_its_breaker_again():
    s = systems("alternator", "short")
    s.press("breakers")
    run(s, 5)
    assert s.amps > 0
    run(s, 45)
    assert s.breakers_out == {"gen"} and s.amps == 0


def test_shedding_load_makes_the_battery_last():
    def minutes(s):
        n = 0
        while s.powered("gns"):
            run(s, 60, dt=5)
            n += 1
        return n
    full, shed = systems("alternator", "dead"), systems("alternator", "dead")
    for name in ("lights", "com2"):
        shed.press(name)
    assert 30 < minutes(full) < 90 and minutes(shed) > 1.8 * minutes(systems("alternator", "dead"))
    run(full, 3 * 3600, dt=5)
    assert full.volts == 0 and not full.powered("turn") and full.indicate(LEVEL).turn_rate_dps == 0


def test_the_vacuum_gyros_run_down_slowly_and_the_rest_stays_true():
    s = systems("vacuum")
    run(s, 30)
    soon = s.indicate(LEVEL)
    assert abs(soon.bank_deg) < 3              # easy to miss at first
    run(s, 300)
    late = s.indicate(LEVEL)
    assert s.vacuum_in == 0 and abs(late.bank_deg) > 15 and abs(s.dg_offset) > 20
    assert (late.airspeed_kt, late.altitude_ft, late.turn_rate_dps) == (105, 5000, 1)


def test_a_dead_attitude_indicator_sticks_then_sinks_and_only_it_is_wrong():
    s = systems("attitude", "dead")
    turning = replace(LEVEL, bank_deg=18.0, pitch_deg=2.0)
    assert s.indicate(turning).bank_deg == 18
    run(s, 10)
    stuck = s.indicate(LEVEL)                                # rolled out, and it has not noticed
    assert 12 < stuck.bank_deg < 22
    run(s, 120)
    assert abs(s.indicate(LEVEL).bank_deg) == 50 and s.indicate(turning).bank_deg == s.indicate(LEVEL).bank_deg
    assert replace(s.indicate(LEVEL), bank_deg=LEVEL.bank_deg, pitch_deg=LEVEL.pitch_deg) == LEVEL
    assert s.vacuum_in == 5 and s.dg_offset == 0


def test_a_spinning_attitude_indicator_goes_all_the_way_round():
    s = systems("attitude", "spinning")
    s.indicate(LEVEL)
    run(s, 10, dt=.1)
    banks = []
    for _ in range(100):
        run(s, .1, dt=.1)
        banks.append(s.indicate(LEVEL).bank_deg)
    steps = [(b - a + 180) % 360 - 180 for a, b in zip(banks, banks[1:])]
    assert min(banks) < -170 and max(banks) > 170
    assert all(x > 0 for x in steps) or all(x < 0 for x in steps)
    assert max(map(abs, steps)) < 20 and s.vacuum_in == 5 and s.dg_offset == 0


def test_without_an_alternate_static_source_the_vsi_glass_is_the_way_in():
    s = systems("static", alt_static=False)
    assert s.switches[6] == ("vsi_glass", "BREAK VSI GLASS") and "alt_static" not in dict(s.switches)
    assert not any("ALTERNATE STATIC" in x for x in s.steps(failures.IDS.index("static")))
    up = climbed(500)
    run(s, 5)
    assert s.indicate(up).altitude_ft == 5000 and s.indicate(up).vsi_fpm == 0 and s.indicate(up).airspeed_kt < 105
    s.press("vsi_glass")
    s.press("vsi_glass")                                     # it does not mend
    run(s, 5)
    assert s.indicate(up).altitude_ft == 5550 and s.indicate(up).airspeed_kt == 108 and s.indicate(up).vsi_fpm == -500
    assert "static" in s.acted


def test_glass_broken_for_nothing_costs_only_the_vsi():
    s = systems(alt_static=False)
    s.press("vsi_glass")
    assert s.indicate(climbed(500)) == replace(climbed(500), vsi_fpm=0)


def test_only_n7153w_lacks_the_alternate_static_source(rig):  # noqa: F811
    for layout, name in (("steam", "alt_static"), ("n7153w", "vsi_glass")):
        w = main_mod.World(main_mod.parse_args(["--layout", layout, "--no-device", "--plan", "ALFA BRAVO CHAR"]))
        assert w.systems.switches[6][0] == name


def test_the_attitude_failure_is_dealt_with_by_its_own_checklist():
    s = systems("attitude")
    for fid, done in (("vacuum", False), ("attitude", True)):
        s.window_open, s.page = True, failures.IDS.index(fid)
        run(s, 5)
        assert ("attitude" in s.acted) is done


def climbed(ft, ias=105):
    return SixPack(airspeed_kt=ias, altitude_ft=5000 + ft, pressure_alt_ft=5000 + ft, vsi_fpm=500 if ft > 0 else -500, turn_rate_dps=1)


def test_pitot_with_its_drain_open_falls_to_zero_and_heat_cures_it():
    s = systems("pitot", "drain open")
    run(s, 20)
    assert s.indicate(LEVEL).airspeed_kt == 0 and s.indicate(climbed(500)).vsi_fpm == 500
    s.press("pitot_heat")
    run(s, 60)
    assert s.indicate(LEVEL).airspeed_kt == 105
    s.press("pitot_heat")
    run(s, 60)
    assert s.indicate(LEVEL).airspeed_kt == 105


def test_pitot_blocked_with_its_drain_acts_as_an_altimeter():
    s = systems("pitot", "drain blocked")
    run(s, 20)
    assert s.indicate(LEVEL).airspeed_kt == pytest.approx(105, abs=.5)
    assert s.indicate(climbed(1000)).airspeed_kt > 130 and s.indicate(climbed(-500)).airspeed_kt < 90


def test_a_blocked_static_port_freezes_the_altimeter_and_fools_the_airspeed():
    s = systems("static")
    up, down = s.indicate(climbed(1000)), s.indicate(climbed(-500))
    assert up.altitude_ft == down.altitude_ft == 5000 and up.vsi_fpm == down.vsi_fpm == 0
    assert up.airspeed_kt < 90 and down.airspeed_kt > 115
    s.press("alt_static")
    cured = s.indicate(climbed(1000))
    assert cured.altitude_ft == 6050 and cured.airspeed_kt == 108 and cured.vsi_fpm == 500


def test_heat_prevents_ice():
    for fid, switch in (("pitot", "pitot_heat"), ("carb_ice", "carb_heat")):
        s = failures.Systems((fid,), 1, (0, 0))
        s.press(switch)
        run(s, 60)
        assert not s.began
        s.press(switch)
        run(s, 1)
        assert s.active(fid)


def test_carburetor_ice_takes_power_then_the_engine_and_heat_gives_it_back():
    s = systems("carb_ice")
    run(s, 240)
    assert s.engine_ok and .85 < s.power_factor < .95 and s.rpm_change(0) < -80
    before = s.rpm_change(0)
    s.press("carb_heat")
    assert s.rpm_change(0) < before            # worse at first
    run(s, 70)
    s.press("carb_heat")
    run(s, 60)
    assert s.power_factor == 1
    s = systems("carb_ice")
    run(s, 620)
    assert not s.engine_ok
    s.press("carb_heat")
    run(s, 40)
    assert s.engine_ok


def test_the_boost_pump_replaces_the_engine_driven_one():
    s = systems("fuel_pump")
    run(s, 3)
    assert s.fuel_psi(4) == 0 and s.engine_ok
    run(s, 5)
    assert not s.engine_ok
    s.press("boost_pump")
    run(s, 7)
    assert s.engine_ok and s.fuel_psi(4) == failures.BOOST_PSI and s.fuel_psi(0) == 0


@pytest.mark.parametrize("how, stops", [("leak", True), ("gauge", False)])
def test_oil_pressure_gone_stops_the_engine_only_if_the_temperature_rises(how, stops):
    s = systems("oil", how)
    run(s, 300)
    assert s.oil_psi == 0 and s.engine_ok and (s.oil_hot > .5) is stops
    run(s, 1200)
    assert s.engine_ok is not stops


def test_when_the_trainer_names_a_failure():
    now, late, never = (systems("gps", alert=a) for a in ("now", "late", "never"))
    for s in (now, late, never):
        run(s, 5)
    assert "GPS SIGNAL LOSS" in now.banner and not late.banner
    for s in (late, never):
        run(s, 60)
    assert late.banner and not never.banner
    late.open_window()
    assert failures.FAILURES[late.page].id == "gps"
    run(late, 3)
    assert not late.banner and "right action" in late.debrief()[0] and "not dealt" in never.debrief()[0]


def test_ids_and_window_from_the_command_line(capsys):
    assert failures.parse_ids("alternator, carb-ice,alternator bogus") == ("alternator", "carb_ice")
    assert "bogus" in capsys.readouterr().out
    assert failures.parse_window("5-45") == (5, 45) and failures.parse_window("0") == (0, 0)
    for bad in ("x", "9-3", "1-2-3", "-4"):
        with pytest.raises(ValueError):
            failures.parse_window(bad)
    cfg = main_mod.parse_args(["--failures", "gps,oil", "--failure-count", "2", "--failure-alert", "never"])
    assert cfg.failures == ("gps", "oil") and cfg.failure_count == 2 and cfg.failure_alert == "never"
    assert not main_mod.parse_args([]).failures
    assert {"failures", "failure_count", "failure_window", "failure_alert"} <= set(config.DEFAULTS)


def test_every_checklist_fits_its_window():
    pygame.font.init()
    import render
    font = render._load_font("B612-Regular.ttf", 12, sysfallback="arial")
    room = switches_window.W - switches_window._LEFT_W - 36
    for f in failures.FAILURES:
        bare = failures.Systems(alt_static=False).steps(failures.IDS.index(f.id))
        assert max(font.size(s)[0] for s in f.steps + bare) <= room and len(bare) < 10, f.id
        assert 34 + 26 + 20 * len(f.steps) <= switches_window.H - 27
    assert 34 + 21 * len(failures.FAILURES) <= switches_window.H - 8      # the list of them


# -- in the whole trainer ---------------------------------------------------------------------------
def fail(w, fid, variant=None):
    w.systems = systems(fid, variant)


def test_gps_loss_flags_the_needle_and_shows_integ(rig):  # noqa: F811
    c, w, _ = rig
    assert w.tick(.1).nav.valid
    fail(w, "gps")
    f = w.tick(.1)
    assert not f.nav.valid and not f.panel.cdi.valid and "INTEG" in f.nav.annunciators
    assert "Poor GPS coverage" in w.gns.messages
    w.systems = systems()
    assert w.tick(.1).nav.valid


def test_a_dead_battery_takes_radios_gps_autopilot_and_transponder(rig):  # noqa: F811
    c, w, _ = rig
    w.radios.nav1.active_mhz = 113.0
    assert w.tick(.1).nav1.ident == "OMN"
    w.ap.press_ap()
    w.ap.press_hdg()
    w.systems.press("master")
    f = w.tick(.1)
    assert not f.nav.valid and not f.nav1.valid and w.radios.xpdr.mode == "OFF" and not w.ap.engaged
    w.systems.press("master")
    f = w.tick(.1)
    assert f.nav.valid and f.nav1.ident == "OMN" and w.radios.xpdr.mode == "ALT"


def test_nav1_fails_alone(rig):  # noqa: F811
    c, w, _ = rig
    w.radios.nav1.active_mhz = w.radios.nav2.active_mhz = 113.0
    fail(w, "nav1")
    f = w.tick(.1)
    assert not f.nav1.valid and f.nav2.valid and f.nav.valid


def test_the_panels_own_breaker_button_resets_the_alternator(rig):  # noqa: F811
    c, w, _ = rig
    w.systems.rng.choice = lambda options: "field"
    w.systems.begin("alternator")
    assert c.breakers_out == {"amp"} and c.engine_strip[1] == 0
    press(c, "cb:amp")
    w.tick(.1)
    assert c.engine_strip[1] > 0


def test_a_failed_fuel_pump_stops_the_airplanes_engine_until_the_boost_pump_is_on(rig):  # noqa: F811
    c, w, ui = rig

    def fly(s):
        for _ in range(round(s / .1)):
            w.tick(.1)
            c.tick()
    fly(1)
    w.systems.begin("fuel_pump")
    fly(10)
    assert w.sim.engine_out and c.fuel.running
    w.systems.press("boost_pump")
    fly(8)
    assert not w.sim.engine_out


def test_carburetor_ice_slows_the_airplane(rig):  # noqa: F811
    c, w, _ = rig
    for _ in range(100):
        w.tick(.1)
    was = w.sim.state.ias_kt
    w.systems.ice = .5
    for _ in range(100):
        w.tick(.1)
    assert w.sim.state.ias_kt < was * .92


def key(k):
    return pygame.event.Event(pygame.KEYDOWN, key=k, mod=0)


def test_the_window_takes_its_keys_only_while_open(rig):  # noqa: F811
    c, w, ui = rig
    alt = w.sim.target_altitude
    main_mod._on_key(key(pygame.K_3), w, ui)
    assert not w.systems.switch["pitot_heat"] and ui["time_warp"] == 10
    main_mod._on_key(key(pygame.K_SLASH), w, ui)
    main_mod._on_key(key(pygame.K_3), w, ui)
    main_mod._on_key(key(pygame.K_DOWN), w, ui)
    assert w.systems.switch["pitot_heat"] and w.systems.page == 0 and w.sim.target_altitude == alt
    main_mod._on_key(key(pygame.K_ESCAPE), w, ui)
    assert not w.systems.window_open


@pytest.mark.parametrize("layout", ["gps", "steam", "stack", "n7153w"])
@pytest.mark.parametrize("unit", ["430", "530", "530w"])
def test_every_panel_draws_every_failure_and_the_mouse_works_the_window(rig, monkeypatch, layout, unit):  # noqa: F811
    from render import Renderer, Scene
    c, _, ui = rig
    w = main_mod.World(main_mod.parse_args(["--layout", layout, "--unit", unit, "--no-device", "--terrain", "--plan", "ALFA BRAVO CHAR"]))
    c.w = w
    surf = pygame.display.set_mode(main_mod._window_size(layout, None))
    r = Renderer(surf)
    for n, fid in enumerate(failures.IDS):
        w.systems.begin(fid)
        w.systems.window_open, w.systems.page = True, n if n else None
        f = w.tick(.1)
        sc = Scene(own=f.own, nav=f.nav, panel=f.panel, gns=w.gns, db=w.db, variant=w.gns.variant, layout=layout, sixpack=f.sixpack,
                   nav1_head=f.nav1, nav2_head=f.nav2, ap=w.ap, radios=w.radios, systems=w.systems, photo=c if layout == "n7153w" else None)
        r.draw(sc)
        if n == 0:
            hit = r._switch_hits["sw:carb_heat"].center
            assert r.switches_click(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=hit), w.systems)
            assert w.systems.switch["carb_heat"]
            assert not r.switches_click(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=(3, 3)), w.systems)
    w.systems.press("master")
    w.tick(.1)
    r.draw(sc)
