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
from test_photo_controls import press, rig, roll  # noqa: F401  (fixture)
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
    assert s.switches[6][:2] == ("vsi_glass", "BREAK VSI GLASS") and "alt_static" not in [x[0] for x in s.switches]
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
        assert font.size(f.sign)[0] <= (room - 6) // 2 - 10, f.id              # in the list, which has two columns
    assert len(failures.FAILURES) <= 2 * switches_window._LIST_ROWS and 34 + 21 * switches_window._LIST_ROWS <= switches_window.H - 8
    keys = [k for _, _, k in failures.Systems(gns2=True, ap=True).switches]
    assert len(set(keys)) == len(keys) <= 2 * switches_window._ROWS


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
    w.tick(.1)
    assert w.radios.xpdr.mode == "ALT" and w.gns.start_page       # the GNS begins with its startup pages (F148)
    w.gns._started()
    w.tick(.1)
    assert w.tick(.1).nav1.ident == "OMN"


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


# -- the radios' own switches ------------------------------------------------------------------------
def test_each_radio_has_a_switch_that_takes_its_load_off():
    s = failures.Systems(gns2=True, ap=True)
    for name, _, _ in s.switches:
        if name in failures._AMPS and name not in ("pitot_heat", "boost_pump"):
            before, what = s.amps, name
            s.press(name)
            assert s.amps == pytest.approx(before - failures._AMPS[name]), name
            if what in failures._MIN_VOLTS:
                assert not s.powered(what)
            s.press(name)
            assert s.amps == pytest.approx(before)
    bare = failures.Systems()
    assert not {"gns2", "ap"} & {n for n, _, _ in bare.switches} and bare.amps < s.amps
    s.press("gns2")
    assert not s.powered("com2") and "com2" not in [x[0] for x in s.switches]      # the second unit's own radio
    assert bare.powered("gns2")                              # the NAV2 receiver, which then has no switch


def test_the_switches_work_the_units(rig):  # noqa: F811
    c, w, _ = rig
    amps = w.systems.amps
    w.radios.xpdr.set_mode("ALT")
    w.tick(.1)
    w.systems.press("xpdr")
    w.tick(.1)
    assert w.radios.xpdr.mode == "OFF" and w.systems.amps < amps
    w.systems.press("xpdr")
    w.tick(.1)
    assert w.radios.xpdr.mode == "ALT"
    press(c, "x:OFF")                                        # its own key is the same switch
    w.tick(.1)
    assert not w.systems.switch["xpdr"]
    press(c, "x:SBY")
    w.tick(.1)
    assert w.systems.switch["xpdr"] and w.radios.xpdr.mode == "SBY"
    w.systems.press("gns")
    f = w.tick(.1)
    assert not f.nav.valid and w.gns.no_fix and not w.gns.peek_messages()
    press(c, "aud:pwr")
    w.tick(.1)
    a = w.radios.audio
    assert a.hears("com1") and not a.hears("com2") and not a.powered


def test_a_volume_knob_past_zero_switches_its_unit_off(rig, monkeypatch):  # noqa: F811
    c, w, _ = rig
    for knob, unit, vol in (("gns:comvol", "gns", "com1_vol"), ("sl:vol", "com2", "com2_vol")):
        setattr(w.radios.audio, vol, .05)
        roll(c, knob, -1, monkeypatch)
        assert w.systems.switch[unit] and getattr(w.radios.audio, vol) == 0
        roll(c, knob, -1, monkeypatch)
        assert not w.systems.switch[unit] and "off" in c.describe(knob)[0]
        roll(c, knob, 1, monkeypatch)
        assert w.systems.switch[unit] and getattr(w.radios.audio, vol) == .05


def test_every_switch_key_works_and_no_other_is_taken():
    s = failures.Systems(gns2=True, ap=True)
    assert not main_mod._switches_key(pygame.K_9, s)
    s.open_window()
    for name, key in (("gns", pygame.K_9), ("xpdr", pygame.K_KP0), ("audio", pygame.K_MINUS), ("gns2", pygame.K_LEFTBRACKET), ("master", pygame.K_KP1)):
        assert main_mod._switches_key(key, s) and not s.switch[name], name
    assert main_mod._switches_key(pygame.K_EQUALS, s) and s.mags == "L"
    assert not main_mod._switches_key(pygame.K_n, s)


# -- the other typical failures ----------------------------------------------------------------------
def test_a_dead_heading_indicator_stays_put_and_a_spinning_one_goes_round():
    s = systems("heading", "dead")
    run(s, 5, heading_deg=90)
    run(s, 5, heading_deg=300)
    assert s.indicate(replace(LEVEL, heading_deg=300)).heading_deg == pytest.approx(90)
    s = systems("heading", "spinning")
    run(s, 1, heading_deg=90)
    a = s.dg_offset
    run(s, 2, heading_deg=90)
    assert abs(abs(s.dg_offset - a) - 50) < 1 and s.vacuum_in == 5 and s.indicate(LEVEL).bank_deg == LEVEL.bank_deg


def test_the_turn_coordinator_can_fail_alone():
    s = systems("turn")
    run(s, 1)
    assert s.indicate(LEVEL).turn_rate_dps == 0 and s.powered("gauges") and s.amps > 0


def test_the_good_magneto_runs_smooth():
    s = systems("magneto", "L")
    run(s, 1)
    both = s.power_factor
    assert s.rough and "ENGINE ROUGH" in s.symptoms and both < 1
    s.press("mags")
    run(s, 1)
    assert s.mags == "L" and s.power_factor < both and "magneto" not in s.acted
    s.press("mags")
    run(s, 1)
    assert s.mags == "R" and not s.rough and s.power_factor > both and "magneto" in s.acted
    ok = systems()
    ok.press("mags")
    assert ok.rpm_change(1) == -75


def test_an_engine_failed_for_good_does_not_restart():
    s = systems("engine")
    for name in ("boost_pump", "carb_heat", "mags"):
        s.press(name)
    run(s, 60)
    assert not s.engine_ok and "engine" not in s.acted
    s.window_open, s.page, s.squawk = True, failures.IDS.index("engine"), 7700
    run(s, 5)
    assert "engine" in s.acted


def test_wing_ice_grows_until_the_airplane_leaves_it_and_takes_the_pitot_tube():
    s = systems("airframe_ice")
    run(s, 300)
    assert .25 < s.air_ice < .4 and s.power_factor < .95 and "ICE ON THE WING" in s.symptoms
    assert s.indicate(LEVEL).airspeed_kt < 5
    s.press("pitot_heat")
    run(s, 60)
    assert s.indicate(LEVEL).airspeed_kt == 105 and "airframe_ice" not in s.acted
    run(s, 400, pressure_alt_ft=3000)
    assert s.air_ice == 0 and s.power_factor == 1 and "airframe_ice" in s.acted


def test_lost_communications_need_the_other_radio_or_7600():
    s = systems("com", "com1")
    run(s, 1)
    assert "ATC DOES NOT ANSWER" in s.symptoms and not s.acted
    s.mic = "com2"
    run(s, 1)
    assert not s.symptoms and "com" in s.acted
    s = systems("com", "both")
    s.mic = "com2"
    run(s, 1)
    assert s.symptoms and not s.acted
    s.squawk = 7600
    run(s, 1)
    assert "com" in s.acted


@pytest.mark.parametrize("fid,unit", [("gns", "gns"), ("transponder", "xpdr")])
def test_a_unit_comes_back_by_its_breaker_or_its_switch_or_not_at_all(fid, unit):
    s = systems(fid, "breaker")
    assert not s.powered(unit)
    s.press("breakers")
    assert s.powered(unit)
    s = systems(fid, "hung")
    s.press("breakers")
    for wait, back in ((2, False), (6, True)):
        s.press(unit)
        run(s, wait)
        s.press(unit)
        assert s.powered(unit) is back
    s = systems(fid, "dead")
    s.press("breakers")
    s.press(unit)
    run(s, 10)
    s.press(unit)
    assert not s.powered(unit) and s.alternator_on


def test_smoke_goes_with_the_master_and_comes_back_with_the_culprit():
    s = systems("smoke", "com2")
    run(s, 60)
    assert "SMOKE IN THE CABIN" in s.symptoms
    s.press("master")
    run(s, 30)
    assert not s.symptoms and "smoke" in s.acted
    s.press("com2")
    s.press("master")
    run(s, 60)
    assert not s.symptoms
    s.press("com2")
    run(s, 20)
    assert "SMELL OF BURNING" in s.symptoms


@pytest.mark.parametrize("how", ["roll left", "roll right", "pitch up", "pitch down"])
def test_a_runaway_autopilot_lets_go_when_disconnected(rig, how):  # noqa: F811
    _, w, _ = rig
    w.systems = failures.Systems(("autopilot",), window=(0, 0), ap=True)
    w.systems.rng.choice = lambda options: how if how in options else options[0]
    for _ in range(20):
        w.tick(.1)
    assert not w.systems.began                               # nothing to go wrong with yet
    w.ap.engage()
    w.ap.press_hdg()
    w.ap.press_alt()
    w.gps_follow = False                                     # so that level flight by hand comes after it
    w.ap.heading_bug = w.sim.heading - w.magvar
    hdg, alt = w.sim.heading, w.sim.altitude
    for _ in range(200):
        w.tick(.1)
    turned, climbed_ft = (w.sim.heading - hdg + 180) % 360 - 180, w.sim.altitude - alt
    if "roll" in how:
        assert turned * (1 if "right" in how else -1) > 30 and abs(climbed_ft) < 20
    else:
        assert climbed_ft * (1 if "up" in how else -1) > 100 and abs(turned) < 2 and w.ap.trim
    w.ap.disconnect()
    for _ in range(100):
        w.tick(.1)
    hdg, alt = w.sim.heading, w.sim.altitude
    for _ in range(50):
        w.tick(.1)
    assert abs(w.sim.heading - hdg) < .5 and abs(w.sim.altitude - alt) < 2 and "autopilot" in w.systems.acted


def test_integrity_is_lost_only_past_the_final_approach_fix(rig):  # noqa: F811
    _, w, _ = rig
    w.systems = failures.Systems(("raim",), window=(0, 0), alert="never")
    w.tick(.1)
    assert not w.systems.began and "did not come up" in w.systems.debrief()[0]
    g = w.gns
    g.fpl.waypoints = [replace(x, is_faf=i == 0, is_map=i == 2) for i, x in enumerate(g.fpl.waypoints)]
    g._approach_active = True
    f = w.tick(.1)
    f = w.tick(.1)
    assert "raim" in w.systems.began and not f.nav.valid and "RAIM position warning" in g.peek_messages()
    w.systems.step(.1, pressure_alt_ft=w.pressure_alt_ft + 300)
    assert "raim" in w.systems.acted


def test_n7153ws_toggles_feed_the_avionics_and_the_pitot_heat(rig):  # noqa: F811
    c, w, _ = rig
    s = w.systems
    assert [x[:2] for x in s.switches[-2:]] == [("avionics1", "AVIONICS LEFT"), ("avionics2", "AVIONICS CENTER")]
    keys = [k for _, _, k in s.switches]
    assert len(set(keys)) == len(keys) <= 2 * switches_window._ROWS
    amps = s.amps
    press(c, "sw:avionics1")
    w.tick(.1)
    assert not s.powered("gns") and not s.powered("audio") and s.powered("com2") and s.powered("xpdr") and w.gns.no_fix
    assert s.switch["gns"] and s.amps == pytest.approx(amps - 4.0) and "off" in c.describe("sw:avionics1")[0]
    press(c, "sw:avionics1")
    press(c, "sw:avionics2")
    w.tick(.1)
    assert s.powered("gns") and not s.powered("com2") and w.radios.xpdr.mode == "OFF" and s.switch["xpdr"]
    press(c, "sw:avionics2")
    w.tick(.1)
    assert w.radios.xpdr.mode != "OFF" and s.amps == pytest.approx(amps)
    press(c, "sw:pitot_heat")
    assert s.switch["pitot_heat"] and s.amps == pytest.approx(amps + 9)
    assert "avionics1" not in [x[0] for x in failures.Systems().switches]


def test_an_avionics_switch_stops_the_smoke_and_restarts_a_hung_unit():
    s = systems("smoke", "com2", avionics=True)
    s.press("avionics2")
    run(s, 1)
    assert "smoke" in s.acted
    s = systems("gns", "hung", avionics=True)
    s.press("avionics1")
    run(s, 6)
    s.press("avionics1")
    assert s.powered("gns")


def test_the_levers_move_on_the_panel():
    import photo_panel
    import render
    pp = photo_panel.PhotoPanel((1584, 672), render._FONT_DIR)
    if not pp.has_art:
        pytest.skip("no panel art")
    off, on = pp.bg.copy(), pp.bg.copy()
    pp.draw_toggles(off, dict.fromkeys(photo_panel.TOGGLES, False))
    pp.draw_toggles(on, dict.fromkeys(photo_panel.TOGGLES, True))
    for (x, y), _, _ in photo_panel.TOGGLES.values():
        tip = (x // 2, (y - 45) // 2)
        assert off.get_at(tip) == pp.bg.get_at(tip) and on.get_at(tip) != off.get_at(tip)
