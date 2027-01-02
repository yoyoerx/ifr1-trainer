"""Mouse control of the N7153W photo panel (photo_controls.py)."""
import os

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

import pygame
import pytest

import autopilot
import main as main_mod
import navdata
import photo_controls as pc
import photo_panel as pp
from navmath import Point
from render import _FONT_DIR
from test_render import db  # noqa: F401  (fixture)

K = 0.5


class Clock:
    now = 100.0

    def __call__(self):
        return self.now


@pytest.fixture
def rig(db, monkeypatch):  # noqa: F811
    monkeypatch.setattr(navdata, "load", lambda *a, **k: db)
    pygame.init()
    pygame.display.set_mode((64, 64))
    w = main_mod.World(main_mod.parse_args(["--layout", "n7153w", "--no-device", "--plan", "ALFA BRAVO CHAR"]))
    ui = {"gns_zoom": False, "map_range": 20.0}
    c = main_mod._photo_controls(w, ui)
    c._clock = Clock()
    c.set_scale(K)
    return c, w, ui


def where(name, dx=0.0):
    kind, x, y, *size = pc.CONTROLS[name]
    if kind == "r":
        x, y = x + size[0] / 2, y + size[1] / 2
    elif name.endswith(":out"):                # the ring, clear of the cap
        y -= size[0] * .85
    return ((x + dx) * K, y * K)


def press(c, name, *, button=1, dx=0.0, up=True):
    pos = where(name, dx)
    c.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=button, pos=pos))
    if up:
        c.handle(pygame.event.Event(pygame.MOUSEBUTTONUP, button=button, pos=pos))


def roll(c, name, n, monkeypatch, shift=False):
    monkeypatch.setattr(pygame.key, "get_mods", lambda: pygame.KMOD_SHIFT if shift else 0)
    c.handle(pygame.event.Event(pygame.MOUSEWHEEL, y=n, pos=where(name)))


def test_every_control_is_found_where_it_is_drawn(rig):
    c, w, _ = rig
    w.xp_drive = Link()                        # its button is only there when linked
    for name in pc.CONTROLS:
        assert c.hit(where(name)) == name
        head, _ = c.describe(name)
        assert head and head != name
    assert c.hit((5, 5)) == ""


def test_com1_knob_tunes_standby_and_push_moves_to_vloc_for_a_while(rig, monkeypatch):
    c, w, _ = rig
    com, nav = w.radios.com1, w.radios.nav1
    m0, n0 = com.standby_mhz, nav.standby_mhz
    roll(c, "gns:cv:out", 2, monkeypatch)
    assert com.standby_mhz == pytest.approx(m0 + 2)
    roll(c, "gns:cv:in", -2, monkeypatch, shift=True)
    assert com.standby_mhz == pytest.approx(m0)
    roll(c, "gns:cv:in", 1, monkeypatch)
    assert 0 < com.standby_mhz - m0 < .1
    press(c, "gns:cv:in")
    roll(c, "gns:cv:in", 1, monkeypatch)
    assert nav.standby_mhz == pytest.approx(n0 + .05)
    c._clock.now += pc.CV_TIMEOUT_S + 1
    assert c.cv == "COM"


def test_swap_keys_and_holding_the_com_one_for_121_5(rig):
    c, w, _ = rig
    com, nav = w.radios.com1, w.radios.nav1
    a, s = com.active_mhz, com.standby_mhz
    press(c, "gns:comswap", up=False)
    assert com.active_mhz == a                 # waits to see if it is a hold
    c.handle(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=where("gns:comswap")))
    assert (com.active_mhz, com.standby_mhz) == (s, a)
    press(c, "gns:comswap", up=False)
    c._clock.now += 1
    c.tick()
    c.handle(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=where("gns:comswap")))
    assert (com.active_mhz, com.standby_mhz) == (121.5, s)
    a, s = nav.active_mhz, nav.standby_mhz
    press(c, "gns:navswap")
    assert (nav.active_mhz, nav.standby_mhz) == (s, a)


def test_gns_keys_and_knobs_work_the_430(rig, monkeypatch):
    c, w, ui = rig
    g = w.gns
    press(c, "gns:FPL")
    assert g.cursor.page_name == "Flight Plan"
    press(c, "gns:MNU")
    assert g._fpl_menu is not None
    press(c, "gns:CLR")
    assert g._fpl_menu is None
    press(c, "gns:CLR", button=3)              # right-click is the hold
    assert g.cursor.page_name == "Default NAV"
    roll(c, "gns:crsr:in", 1, monkeypatch)
    assert g.cursor.page_name != "Default NAV"
    grp = g.cursor.group_name
    roll(c, "gns:crsr:out", 1, monkeypatch)
    assert g.cursor.group_name != grp
    press(c, "gns:DCT")
    assert g._dto_dialog is not None
    press(c, "gns:CLR")
    press(c, "gns:PROC")
    press(c, "gns:CDI")                        # works with a window up, as on the unit
    press(c, "gns:rng+")
    assert ui["map_range"] == 35.0             # the 430's own steps
    press(c, "gns:rng-")
    assert ui["map_range"] == 20.0


def test_screen_click_enlarges_and_the_enlarged_copy_takes_the_mouse(rig):
    c, _, ui = rig
    x, y, bw, bh = pp.SCREENS["gns"]
    pos = ((x + bw / 2) * K, (y + bh / 2) * K)
    down = lambda p: c.handle(pygame.event.Event(pygame.MOUSEBUTTONDOWN, button=1, pos=p))
    down(pos)
    assert ui["gns_zoom"]
    zoom = pygame.Rect(1200, 300, 300, 200)
    c.set_scale(K, zoom)
    down(zoom.center)
    assert not ui["gns_zoom"]


def test_sl40_keys(rig, monkeypatch):
    c, w, _ = rig
    com = w.radios.com2
    s = com.standby_mhz
    press(c, "sl:mem")
    press(c, "sl:ec")
    assert com.standby_mhz == 121.5
    press(c, "sl:ec")
    assert com.standby_mhz == s
    roll(c, "sl:out", 1, monkeypatch)
    assert com.standby_mhz == pytest.approx(s + 1)
    press(c, "sl:rcl")
    assert com.standby_mhz == s
    press(c, "sl:swap")
    assert com.active_mhz == s


def test_typing_a_squawk(rig):
    c, w, _ = rig
    x = w.radios.xpdr
    for d in "47":
        press(c, f"x:{d}")
    press(c, "x:9")                            # no such digit
    assert (c.xpdr_text(), x.squawk) == ("47--", "1200")
    press(c, "x:clr")
    for d in "012":
        press(c, f"x:{d}")
    assert (c.xpdr_text(), x.squawk) == (None, "4012")
    press(c, "x:vfr")
    assert x.squawk == "1200"
    press(c, "x:vfr")
    assert x.squawk == "4012"
    press(c, "x:1")
    c._clock.now += pc.ENTRY_TIMEOUT_S + 1
    c.tick()
    assert c.xpdr_text() is None
    press(c, "x:ident")
    assert x.identing and w.ident_timer > 0
    press(c, "x:SBY")
    assert x.mode == "SBY"


def test_instrument_knobs(rig, monkeypatch):
    c, w, _ = rig
    roll(c, "baro", 3, monkeypatch)
    assert w.baro_inhg == pytest.approx(29.95)
    press(c, "baro", dx=-15)                   # left half of a knob turns it down
    assert w.baro_inhg == pytest.approx(29.94)
    o = w.radios.nav1.obs_deg
    roll(c, "obs", 1, monkeypatch, shift=True)
    assert (w.radios.nav1.obs_deg - o) % 360 == pytest.approx(10)
    b = w.ap.heading_bug
    w.gps_follow = False
    roll(c, "dg", -2, monkeypatch)
    press(c, "dg", dx=-12)
    assert c.dg_error == pytest.approx(-3) and w.ap.heading_bug == b       # turns the card and nothing else
    roll(c, "dg", 1, monkeypatch, shift=True)
    assert c.dg_error == pytest.approx(7)
    w.ap.press_hdg()
    roll(c, "hdg", 2, monkeypatch)
    assert (w.ap.heading_bug - b) % 360 == pytest.approx(2)
    w.ap.press_hdg()
    ias = w.ias_target
    roll(c, "ias", 1, monkeypatch)
    assert w.ias_target == ias + 5
    alt = w.sim.target_altitude
    roll(c, "alt", 2, monkeypatch)
    assert w.sim.target_altitude + w.altimeter_error_ft == pytest.approx(alt + 200)     # on the altimeter, set to 29.94
    w.gps_follow = True
    h = w.manual_heading
    roll(c, "hdg", 1, monkeypatch)
    assert w.manual_heading == h               # it is following the plan
    w.gps_follow = False
    roll(c, "hdg", 1, monkeypatch)
    assert (w.manual_heading - h) % 360 == pytest.approx(1)


def test_timers_count_up_down_and_clear(rig):
    c, w, _ = rig
    w.t = 50.0
    press(c, "t1:go")
    w.t = 125.0
    assert pc.hms(c.timers[1].shown(w.t)) == "01:15"
    press(c, "t1:go")
    w.t = 500.0
    assert c.timers[1].shown(w.t) == pytest.approx(75)
    press(c, "t0:min")
    press(c, "t0:sec")
    press(c, "t0:go")
    assert pc.hms(c.timers[0].shown(w.t)) == "01:01"
    w.t += 61
    assert c.timers[0].ringing(w.t) and c.timers[0].shown(w.t) == 0
    press(c, "t0:go")                          # silences it, set to run again
    assert c.timers[0].shown(w.t) == 61 and not c.timers[0].ringing(w.t)
    press(c, "t0:min", button=3)
    assert c.timers[0].shown(w.t) == 0


def test_stop_start_acts_on_the_press_and_resets_when_held(rig):
    c, w, _ = rig
    w.t = 10.0
    press(c, "t2:go", up=False)
    assert c.timers[2].since == 10.0           # running before the button comes up
    c._clock.now += .8                         # a slow click is not a hold
    c.tick()
    c.handle(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=where("t2:go")))
    w.t = 40.0
    assert c.timers[2].shown(w.t) == pytest.approx(30)
    press(c, "t2:go", up=False)
    c._clock.now += 1.1
    c.tick()
    c.handle(pygame.event.Event(pygame.MOUSEBUTTONUP, button=1, pos=where("t2:go")))
    w.t = 60.0
    assert c.timers[2].shown(w.t) == 0 and c.timers[2].since is None
    press(c, "t0:min")
    press(c, "t0:sec", up=False)               # holding MIN or SEC resets too
    c._clock.now += .7
    c.tick()
    assert c.timers[0].set_s == 0


def test_audio_panel_picks_what_is_heard_and_sent(rig, monkeypatch):
    c, w, _ = rig
    a = w.radios.audio
    press(c, "mic:com2")
    assert a.mic == "com2" and a.hears("com2")
    was = a.hears("com1")
    press(c, "aud:com1")
    assert a.hears("com1") != was
    v = a.com2_vol
    roll(c, "sl:vol", -2, monkeypatch)
    assert a.com2_vol == pytest.approx(v - .1)
    v = a.com1_vol
    roll(c, "gns:comvol", -1, monkeypatch)
    assert a.com1_vol == pytest.approx(v - .05)


def test_nav_keys_and_the_vloc_volume_knob(rig, monkeypatch):
    c, w, _ = rig
    a = w.radios.audio
    press(c, "aud:nav1")
    press(c, "aud:nav2")
    assert a.ident_level("nav1") and a.ident_level("nav2")
    press(c, "aud:nav2")
    assert not a.ident_level("nav2")
    roll(c, "gns:navvol", 2, monkeypatch)
    assert a.nav1_vol == pytest.approx(.6)
    press(c, "gns:navvol")                     # PUSH ID: the tone goes, NAV1 stays selected
    assert a.hears("nav1") and not a.ident_level("nav1")
    assert "tone off" in c.describe("gns:navvol")[0]


def test_drawing_with_the_mouse_over_each_control(rig):
    c, w, _ = rig
    w.xp_drive = Link()
    size = (1400, round(1400 * pp.MASTER_H / pp.MASTER_W))
    p = pp.PhotoPanel(size, pp._ROOT / "assets" / "fonts", art_dirs=())
    s = pygame.Surface(size)
    c.set_scale(p.k)
    p.draw(s, sixpack=None, nav_head=None, radios=w.radios, markers=None, baro_inhg=29.92, t=0.0, controls=c)
    for name, (kind, x, y, *_r) in pc.CONTROLS.items():
        c.handle(pygame.event.Event(pygame.MOUSEMOTION, pos=((x + 2) * p.k, (y + 2) * p.k), rel=(0, 0), buttons=(0, 0, 0)))
        assert c.hover
        before = pygame.image.tobytes(s, "RGB")
        c.draw_hover(s, p)
        assert pygame.image.tobytes(s, "RGB") != before
    c._clock.now += pc.TIP_S + 1               # and it goes away by itself
    before = pygame.image.tobytes(s, "RGB")
    c.draw_hover(s, p)
    assert pygame.image.tobytes(s, "RGB") == before


def test_airspeed_and_attitude_knobs(rig, monkeypatch):
    c, w, _ = rig
    f = c.tas_factor
    roll(c, "tas", 2, monkeypatch)
    assert f < c.tas_factor < f * 1.01
    ias = w.ias_target
    roll(c, "tas", -500, monkeypatch)
    assert c.tas_factor == pc._TAS_F[0] and w.ias_target == ias        # stops, and is not the speed set-point
    w.pressure_inhg, w.baro_inhg = 29.42, 29.50                       # pressure altitude 500 ft above the true one
    pa = w.sim.altitude + 500
    assert f"Pressure altitude {pa:,.0f} ft" in c.describe("tas")[0]
    assert f"turn until {pa / 1000:.1f} " in c.describe("tas")[1]
    c.tas_factor = pp.true_airspeed_factor(pa, w.sim.oat_c)
    assert c.describe("tas")[1].startswith("set")
    roll(c, "bar", 4, monkeypatch)
    assert c.bar_deg == pytest.approx(1.0)
    press(c, "bar", dx=-15)
    assert c.bar_deg == pytest.approx(.75)
    roll(c, "bar", 500, monkeypatch)
    assert c.bar_deg == pc._BAR_DEG


def test_hour_meters_run_and_are_kept(rig, tmp_path):
    c, w, ui = rig
    tach, hobbs = c.tach_hours, c.hobbs_hours
    w.t += 3600.0
    c.tick()
    assert c.hobbs_hours == pytest.approx(hobbs + 1)
    assert tach + .4 < c.tach_hours < tach + 1.15           # by engine speed
    w.paused = True                                         # the flight has ended
    w.t += 3600.0
    c.tick()
    assert c.hobbs_hours == pytest.approx(hobbs + 1)
    c._hours_file = tmp_path / "n7153w" / "hours.json"
    c.save_hours()
    kw = dict(bezel=None, turn_obs=None)
    again = pc.PhotoControls(w, ui, hours_file=c._hours_file, **kw)
    assert (again.tach_hours, again.hobbs_hours) == pytest.approx((c.tach_hours, c.hobbs_hours), abs=1e-3)
    c._hours_file.write_text("not json")
    assert pc.PhotoControls(w, ui, hours_file=c._hours_file, **kw).hobbs_hours == pp.HOBBS_HOURS


def test_hours_are_saved_during_the_flight(rig, tmp_path):
    c, w, ui = rig
    now = [100.0]
    c._clock = lambda: now[0]
    c._hours_file, c._hours_saved_at = tmp_path / "hours.json", now[0]
    w.t += 360.0
    c.tick()
    assert not c._hours_file.exists()
    now[0] += pc.HOURS_SAVE_S
    w.t += 360.0
    c.tick()                                                # and then the trainer is killed: no save_hours()
    again = pc.PhotoControls(w, ui, hours_file=c._hours_file, bezel=None, turn_obs=None)
    assert again.hobbs_hours == pytest.approx(pp.HOBBS_HOURS + .2, abs=1e-3)
    assert [f.name for f in tmp_path.iterdir()] == ["hours.json"]


def fly(w, seconds, dt=0.1):
    for _ in range(round(seconds / dt)):
        w.tick(dt)


def test_vsi_sets_the_autopilots_vertical_speed(rig, monkeypatch):
    c, w, ui = rig
    fly(w, 1)
    w.ap.press_hdg()
    w.ap.press_alt()
    w.ap.set_preselect(round(w.sim.altitude))              # sitting on the selected altitude
    fly(w, 1)
    assert "not engaged" in c.describe("vs")[0]
    alt = w.sim.altitude
    roll(c, "vs", 5, monkeypatch)
    fly(w, 60)
    assert w.ap.vertical is autopilot.Vert.VS and w.ap.vs_target == 500
    assert w.sim.altitude == pytest.approx(alt + 500, abs=20) and "+500" in c.describe("vs")[0]
    roll(c, "vs", -8, monkeypatch)
    assert w.ap.vs_target == -300
    w.ap.set_preselect(alt + 200)
    fly(w, 90)
    assert w.ap.vertical is autopilot.Vert.ALT and w.sim.altitude == pytest.approx(alt + 200, abs=5)


def test_vsi_by_hand_and_the_altitude_dial_ends_it(rig, monkeypatch):
    c, w, ui = rig
    fly(w, 1)
    alt = w.sim.altitude
    roll(c, "vs", -5, monkeypatch)
    fly(w, 60)
    assert not w.ap.engaged and w.sim.altitude == pytest.approx(alt - 500, abs=20)
    roll(c, "vs", 5, monkeypatch)                          # back to zero: level here
    here = w.sim.altitude
    fly(w, 1)
    assert -400 < w.sim.state.vs_fpm < -200                # easing out, not snapped level
    fly(w, 29)
    assert w.sim.altitude == pytest.approx(here - 10.4, abs=1)
    roll(c, "vs", 5, monkeypatch)
    roll(c, "alt", 1, monkeypatch)
    fly(w, 60)
    assert w.sim.altitude == pytest.approx(w.sim.target_altitude)


def test_turn_coordinator_flies_two_minute_turns(rig):
    c, w, ui = rig
    fly(w, 1)
    assert w.gps_follow
    h = w.sim.heading
    press(c, "turn:r")
    fly(w, 30)
    assert not w.gps_follow and (w.sim.heading - h) % 360 == pytest.approx(90 - 4.5, abs=1)        # rolling in cost 4.5
    assert w.sim.state.turn_rate_dps == pytest.approx(3)
    fly(w, 150)                                            # goes on past a full circle
    assert w.sim.state.turn_rate_dps == pytest.approx(3)
    press(c, "turn:level")
    h = w.sim.heading
    fly(w, 1.5)
    assert 1 < w.sim.state.turn_rate_dps < 2               # rolling out, not snapped level
    fly(w, 10)
    assert (w.sim.heading - h) % 360 == pytest.approx(4.5, abs=.5) and w.sim.state.turn_rate_dps == 0
    assert w.hand_turn is None
    h = w.sim.heading
    press(c, "turn:l")
    fly(w, 60)                                             # timed: a minute, then level, is 180 degrees
    press(c, "turn:level")
    fly(w, 10)
    assert (h - w.sim.heading) % 360 == pytest.approx(180, abs=1)


def test_half_standard_rate_turns(rig):
    c, w, ui = rig
    fly(w, 1)
    for name, way in (("turn:half-r", 1), ("turn:half-l", -1)):
        h = w.sim.heading
        press(c, name)
        fly(w, 60)
        assert w.sim.state.turn_rate_dps == pytest.approx(1.5 * way)
        assert "Half standard rate" in c.describe(name)[0]
        press(c, "turn:level")
        fly(w, 10)
        assert (w.sim.heading - h) * way % 360 == pytest.approx(90, abs=1)
    press(c, "turn:r")
    fly(w, 10)
    w.steer_by(5)                                          # steering ends the turn, 5 deg past where it rolls out
    h = w.sim.heading
    fly(w, 15)
    assert (w.sim.heading - h) % 360 == pytest.approx(9.5, abs=.5)


def test_turning_by_hand_disconnects_the_autopilot_but_keeps_the_climb(rig, monkeypatch):
    c, w, ui = rig
    fly(w, 1)
    w.ap.press_hdg()
    fly(w, 1)
    roll(c, "vs", 5, monkeypatch)
    fly(w, 1)
    assert "autopilot" in c.describe("turn:l")[1]
    press(c, "turn:l")
    alt = w.sim.altitude
    fly(w, 60)
    assert not w.ap.roll_engaged and w.sim.state.turn_rate_dps == pytest.approx(-3)
    assert w.sim.altitude == pytest.approx(alt + 500, abs=20)
    w.ap.press_hdg()                                       # and the autopilot takes it back
    fly(w, 1)
    assert not w.hand_turn


def test_heading_indicator_drifts_until_it_is_reset(rig, monkeypatch):
    c, w, ui = rig
    assert c.dg_error == 0 and pc.DG_DRIFT[0] <= abs(c.dg_drift) <= pc.DG_DRIFT[1]
    c.dg_drift = 12.0
    w.t += 900.0
    c.tick()
    assert c.dg_error == pytest.approx(3)                   # 3 degrees in 15 minutes
    roll(c, "dg", -3, monkeypatch)
    assert c.dg_error == pytest.approx(0)
    seen = {}
    p = pp.PhotoPanel((1584, 672), _FONT_DIR, [])
    monkeypatch.setattr(p, "draw_heading", lambda dst, h: seen.update(dg=h))
    fr = w.tick(0.1)
    c.dg_error = 5.0
    p.draw(pygame.Surface((1584, 672)), sixpack=fr.sixpack, nav_head=fr.nav1, radios=w.radios, markers=None,
           baro_inhg=29.92, t=0.0, controls=c)
    assert (seen["dg"] - fr.sixpack.heading_deg) % 360 == pytest.approx(5)


class Link:
    engaged, next_action = False, ("TAXI", "")
    pressed = 0

    def press_action(self):
        self.pressed += 1
        return self.next_action[0]


def test_next_action_button_is_there_only_when_linked(rig):
    c, w, _ = rig
    assert c.hit(where("next")) == ""
    w.xp_drive = Link()
    assert c.hit(where("next")) == "next"
    press(c, "next")
    assert w.xp_drive.pressed == 1
    assert c.describe("next") == ("Taxi", "click when ATC has cleared you")
    w.xp_drive.next_action = ("TAXI", "under way")
    assert c.describe("next") == ("Taxi", "under way")


def test_next_action_button_shows_its_word_lit_dim_or_not_at_all(rig, tmp_path):
    c, w, _ = rig
    w.xp_drive = Link()
    panel = pp.PhotoPanel((1584, 672), _FONT_DIR, art_dirs=[tmp_path])
    q = panel.rect(pp.BUTTON)

    def brightest():
        s = pygame.Surface((1584, 672))
        c.draw_next(s, panel)
        return max(sum(s.get_at((x, y))[:3]) for x in range(q.x, q.right) for y in range(q.y, q.bottom))
    lit = brightest()
    w.xp_drive.next_action = ("TAXI", "under way")
    dim = brightest()
    w.xp_drive.next_action = ("", "")
    assert lit > dim + 100 > brightest() + 150


def test_a_flight_plan_turn_rolls_out_on_the_next_leg(monkeypatch):
    d = navdata.NavDatabase(source="test")
    for ident, lat, lon in (("ALFA", 40.0, -74.0), ("BRAVO", 40.1, -74.0), ("CHAR", 40.1, -73.7)):
        d.add_waypoint(navdata.Waypoint(ident, Point(lat, lon)))
    monkeypatch.setattr(navdata, "load", lambda *a, **k: d)
    w = main_mod.World(main_mod.parse_args(["--no-device", "--plan", "ALFA BRAVO CHAR"]))
    right = left = 0.0
    for _ in range(3000):
        r = w.tick(0.1).own.turn_rate_dps * 0.1
        right, left = right + max(r, 0.0), left - min(r, 0.0)
    assert w.gns.fpl.active == 2 and right == pytest.approx(90, abs=3) and left < 2       # no swing past and back
    assert abs(w.gns.nav.xtk_nm) < 0.05


def test_clicking_a_fuel_gauge_switches_tanks(rig):
    c, w, ui = rig
    w.sim.command(altitude=w.sim.altitude, clear_vs=True)
    fly(w, 1)
    c.tick()
    start = dict(c.fuel.gal)
    w.t += 1800
    c.tick()
    assert 4.5 < start["l"] - c.fuel.gal["l"] < 5 and c.fuel.gal["r"] == start["r"] == 25
    press(c, "fuel:r")
    left = c.fuel.gal["l"]
    w.t += 3600
    c.tick()
    assert c.fuel.gal["l"] == left and 15 < c.fuel.gal["r"] < 16
    assert c.fuel_status == "FUEL RIGHT 15 GAL" and "click" not in c.describe("fuel:r")[1]
    w.paused = True
    w.t += 3600
    c.tick()
    assert 15 < c.fuel.gal["r"] < 16


@pytest.mark.parametrize("coupled", [False, True])
def test_a_dry_tank_stops_the_engine_and_a_full_one_restarts_it(rig, coupled):
    c, w, ui = rig

    def go(sec):
        for _ in range(int(sec * 10)):
            w.tick(.1)
            c.tick()
    if coupled:
        w.ap.press_hdg()
        w.ap.press_alt()
    go(5)
    speed, alt = w.sim.state.ias_kt, w.sim.altitude
    c.fuel.gal["l"] = 0.0
    go(10)
    st = w.sim.state
    assert w.sim.engine_out and st.ias_kt < speed - 15 and st.altitude_ft == pytest.approx(alt, abs=30)     # slowing first
    go(60)
    st = w.sim.state
    assert st.ias_kt == pytest.approx(69.5, abs=.5) and -950 < st.vs_fpm < -700
    assert st.tas_kt * 101.27 / -st.vs_fpm == pytest.approx(9, abs=.2)
    assert c.rpm() < 1200
    assert w.ap.roll_engaged is coupled and w.ap.vertical is autopilot.Vert.OFF
    press(c, "fuel:r")
    go(3)
    assert w.sim.engine_out
    go(3)
    assert not w.sim.engine_out
    here = w.sim.altitude
    go(90)
    st = w.sim.state
    assert abs(st.vs_fpm) < 5 and here - 60 < st.altitude_ft < here and st.ias_kt == pytest.approx(speed, abs=2)
    assert c.fuel.gal["r"] < 25


def test_fuel_is_only_used_while_its_gauges_are_on_the_screen(rig):
    c, w, ui = rig
    ui["layout"] = "steam"
    c.tick()
    w.t += 20000
    c.tick()
    assert c.fuel.gal["l"] == 25 and not w.sim.engine_out


def test_a_popped_breaker_shows_and_pushes_back_in(rig):
    c, w, ui = rig
    size = (round(pp.MASTER_W * K), round(pp.MASTER_H * K))
    panel = pp.PhotoPanel(size, _FONT_DIR)

    def shot():
        s = pygame.Surface(size)
        panel.draw_breakers(s, c.breakers_out)
        return pygame.image.tobytes(s, "RGB")
    flush = shot()
    for name, label in (("gen", "Generator"), ("amp", "Amp")):
        assert label in c.describe(f"cb:{name}")[0] and "popped" not in c.describe(f"cb:{name}")[0]
        c.breakers_out.add(name)
        assert shot() != flush and "popped" in c.describe(f"cb:{name}")[0]
        press(c, f"cb:{name}")
        assert not c.breakers_out and shot() == flush


def test_fuel_burn_follows_the_power_in_use(rig):
    c, w, _ = rig

    def gph(**cmd):
        w.sim.command(**cmd)
        for _ in range(900):
            w.tick(.1)
            c.tick()
        return c.fuel.gph
    fast = gph(ias=112)
    slow = gph(ias=85)
    assert 8 < fast < 11 and slow < fast - 2.5                     # slowing down saves fuel
    assert gph(vs=-500) < slow - 1
    assert gph(vs=600) > fast                                      # full throttle
