"""The N7153W photo panel (photo_panel.py, --layout n7153w)."""

import dataclasses

import pygame
import pytest

import instruments as instr
import main as main_mod
import navdata
import photo_panel as pp
from render import Renderer, _FONT_DIR
from test_render import _steam_scene as steam_scene, db  # noqa: F401 - fixture

SIZE = (1100, round(1100 * pp.MASTER_H / pp.MASTER_W))
SP = instr.SixPack(airspeed_kt=104, pitch_deg=3, bank_deg=17, altitude_ft=4380, vsi_fpm=450, heading_deg=247)


@pytest.fixture
def panel():
    pygame.display.set_mode((64, 64))
    return pp.PhotoPanel(SIZE, _FONT_DIR, art_dirs=())


def _dial(p, name, draw):
    s = pygame.Surface(SIZE)
    draw(s)
    x, y, r = pp.DIALS[name]
    return pygame.image.tobytes(s.subsurface(p.rect((x - r, y - r, 2 * r, 2 * r))), "RGB")


def test_scales_match_the_marks_on_the_real_dials():
    assert pp.asi_angle(100 / pp.KT_TO_MPH) == pytest.approx(130.9)    # the outer scale is mph
    assert pp.asi_angle(0) == 0
    assert pp.asi_angle(999) == 337.9                                  # stops at the last mark
    assert pp.vsi_angle(0) == 270
    assert pp.vsi_angle(500) == 325 and pp.vsi_angle(-500) == 215       # up is clockwise from 9 o'clock
    assert pp.alt_angles(4380) == pytest.approx((136.8, 157.68, 15.768))
    assert pp.tach_angle(3500) - pp.tach_angle(0) == pytest.approx(288.4)


@pytest.mark.parametrize("desktop,expected_w", [((1920, 1080), 1880), ((1366, 768), 1326), (None, 1680)])
def test_window_fits_the_desktop_and_keeps_the_photo_shape(desktop, expected_w):
    w, h = pp.panel_size(desktop)
    assert w == expected_w
    assert w / h == pytest.approx(pp.MASTER_W / pp.MASTER_H, rel=0.01)


def test_each_dial_follows_its_value(panel):
    for name, draw in {
        "airspeed": lambda s, v: panel.draw_airspeed(s, 80 + v), "altimeter": lambda s, v: panel.draw_altimeter(s, 3000 + 20 * v, 29.92),
        "vsi": lambda s, v: panel.draw_vsi(s, 50 * v), "turn": lambda s, v: panel.draw_turn(s, v / 3, 0),
        "heading": lambda s, v: panel.draw_heading(s, v), "attitude": lambda s, v: panel.draw_attitude(s, 0, v),
        "nav": lambda s, v: panel.draw_nav(s, instr.NavHead(valid=True, deflection=v / 10)),
    }.items():
        assert _dial(panel, name, lambda s: draw(s, 0)) != _dial(panel, name, lambda s: draw(s, 5)), name


def test_a_right_bank_drops_the_horizon_on_the_left(panel):
    s = pygame.Surface(SIZE)
    panel.draw_attitude(s, 0, 30)
    x, y, r = pp.DIALS["attitude"]
    left, right = (s.get_at((round((x + d * r) * panel.k), round(y * panel.k + 4))) for d in (-.7, .7))
    assert left.b > left.r and right.r > right.b                       # sky on the left, ground on the right


def test_localizer_keeps_the_obs_card_where_the_pilot_set_it(panel):
    nh = instr.NavHead(valid=True, is_localizer=True, course_deg=40, obs_deg=200)
    same = dataclasses.replace(nh, course_deg=90)
    other = dataclasses.replace(nh, obs_deg=210)
    img = lambda n: _dial(panel, "nav", lambda s: panel.draw_nav(s, n))
    assert img(nh) == img(same)
    assert img(nh) != img(other)


def test_art_is_used_when_present(tmp_path):
    pygame.display.set_mode((64, 64))
    art = pygame.Surface((330, 140))
    art.fill((200, 10, 10))
    pygame.image.save(art, str(tmp_path / "panel.png"))
    face = pygame.Surface((100, 100))
    face.fill((10, 200, 10))
    pygame.image.save(face, str(tmp_path / "dial-airspeed.png"))
    p = pp.PhotoPanel(SIZE, _FONT_DIR, art_dirs=(tmp_path,))
    assert p.has_art and p.bg.get_at((5, SIZE[1] - 5))[:3] == (200, 10, 10)
    r = p._statics["airspeed"].get_width() // 2
    assert p._statics["airspeed"].get_at((r, r))[:3] == (10, 200, 10)


def test_layout_draws_and_the_gns_screen_enlarges(db, monkeypatch):
    monkeypatch.setattr(pp, "ART_DIRS", ())
    surf = pygame.display.set_mode(SIZE)
    r = Renderer(surf)
    sc = dataclasses.replace(steam_scene(db), layout="n7153w", sixpack=SP)
    r.draw(sc)
    small = pygame.image.tobytes(surf, "RGB")
    r.draw(dataclasses.replace(sc, gns_zoom=True))
    assert pygame.image.tobytes(surf, "RGB") != small
    assert r.surf is surf


def test_layout_survives_missing_data(db, monkeypatch):
    monkeypatch.setattr(pp, "ART_DIRS", ())
    r = Renderer(pygame.display.set_mode(SIZE))
    r.draw(dataclasses.replace(steam_scene(db), layout="n7153w", sixpack=None, nav1_head=None, radios=None, ap=None))


def test_command_line_picks_the_430_unless_told_otherwise(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setattr(main_mod.config_mod, "_USER_DIR", tmp_path)
    assert main_mod.parse_args(["--layout", "n7153w"]).unit == "430"
    assert main_mod.parse_args(["--layout", "n7153w", "--unit", "530"]).unit == "530"
    assert main_mod.parse_args(["--layout", "steam"]).unit == "530"
    assert main_mod.parse_args(["--terrain"]).unit == "530"        # every unit can have it
    assert main_mod.parse_args(["--terrain", "--unit", "530"]).unit == "530"


def test_l_key_only_offers_the_panel_to_a_session_started_on_it():
    assert main_mod._next_layout("stack", dual=False) == "gps"
    assert main_mod._next_layout("stack", dual=False, photo=True) == "n7153w"
    assert main_mod._next_layout("n7153w", dual=False, photo=True) == "gps"


def test_the_trainer_runs_on_the_panel(db, monkeypatch):
    monkeypatch.setattr(navdata, "load", lambda *a, **k: db)
    cfg = main_mod.parse_args(["--layout", "n7153w", "--headless", "--no-device", "--plan", "ALFA BRAVO CHAR"])
    try:
        assert main_mod.run(cfg) == 0
    finally:
        pygame.init()
        pygame.display.set_mode((1000, 640))


def test_close_up_needles_turn_about_the_photographed_hub(tmp_path):
    """The close-ups are seen slightly from the side, so the hub is off-centre."""
    pygame.display.set_mode((64, 64))
    face = pygame.Surface((350, 350))
    for n in pp.FACE_ORIGIN:
        pygame.image.save(face, str(tmp_path / f"dial-{n}.png"))
    p = pp.PhotoPanel((pp.MASTER_W, pp.MASTER_H), _FONT_DIR, art_dirs=(tmp_path,))
    for name, draw in {"airspeed": lambda s: p.draw_airspeed(s, 80 / pp.KT_TO_MPH), "clock": p.draw_clock, "egt": p.draw_egt,
                       "altimeter": lambda s: p.draw_altimeter(s, 12700, 29.92),
                       "tachometer": lambda s: p.draw_tachometer(s, 2500)}.items():
        s = pygame.Surface((pp.MASTER_W, pp.MASTER_H))
        draw(s)
        assert name in p._pivots
        if name == "airspeed":                                    # 80 mph points right, level with the hub
            x, y = pp.PIVOTS[name]
            assert s.get_at((x + 90, y - 2)).r > 120
            assert s.get_at((x - 90, y)).r < 60


def test_tachometer_arcs_and_red_line():
    """N7153W's markings: green 800-2050 rpm, yellow to 2350, green to 2700, red line at 2700."""
    p = pp.PhotoPanel((pp.MASTER_W, pp.MASTER_H), _FONT_DIR, art_dirs=())
    s, r = p._base("tachometer")
    at = lambda rpm: s.get_at(tuple(round(v) for v in p._pt(r, r * .90, pp.tach_angle(rpm))))[:3]
    assert (at(750), at(850), at(1950)) == (pp.FACE, pp.GREEN, pp.GREEN)
    assert (at(2075), at(2325), at(2525), at(2700)) == (pp.YELLOW, pp.YELLOW, pp.GREEN, pp.RED)


def test_compass_shows_the_wet_compass_reading_and_the_heading_indicator_does_not(monkeypatch):
    p = pp.PhotoPanel(SIZE, _FONT_DIR, art_dirs=())
    seen = {}
    monkeypatch.setattr(p, "draw_compass", lambda dst, h: seen.update(compass=h))
    monkeypatch.setattr(p, "draw_heading", lambda dst, h: seen.update(dg=h))
    sp = dataclasses.replace(SP, heading_deg=90.0, compass_deg=64.0)
    kw = dict(nav_head=None, radios=None, markers=None, baro_inhg=29.92, t=0.0)
    p.draw(pygame.Surface(SIZE), sixpack=sp, **kw)
    assert seen == {"compass": 64.0, "dg": 90.0}
    p.draw(pygame.Surface(SIZE), sixpack=dataclasses.replace(sp, compass_deg=None), **kw)
    assert seen["compass"] == 90.0


def test_true_airspeed_ring_reads_the_real_true_airspeed_under_the_needle():
    from sim_model import tas_from_ias
    for ias, alt, oat in ((104, 4380, 7.0), (110, 8000, -10.0), (95, 1000, 30.0)):
        f = pp.true_airspeed_factor(alt, oat)
        tas = tas_from_ias(ias, alt, oat)
        assert f * ias == pytest.approx(tas, rel=.002)
        assert pp.tas_ring_temp(f, alt) == pytest.approx(oat)         # that altitude stands over that temperature
        assert pp.asi_angle(tas / f) == pytest.approx(pp.asi_angle(ias), abs=.2)   # and that TAS mark under the needle


def test_number_drums_roll_and_carry():
    assert pp.drum_positions(270622, 6, rolling=True) == [2, 7, 0, 6, 2, 2]
    assert pp.drum_positions(270622.5, 6, rolling=True)[-1] == pytest.approx(2.5)
    assert pp.drum_positions(1099.5, 4, rolling=True) == pytest.approx([1, .5, 9.5, 9.5])
    assert pp.drum_positions(8761.9, 5, rolling=False) == [0, 8, 7, 6, 1]        # steps, so it stays readable
    assert pp.drum_positions(8761.99, 5, rolling=False)[-1] == pytest.approx(1.8)


def test_ring_bar_and_hours_change_what_is_drawn():
    p = pp.PhotoPanel(SIZE, _FONT_DIR, art_dirs=())
    def shot(draw):
        s = pygame.Surface(SIZE)
        draw(s)
        return pygame.image.tobytes(s, "RGB")
    assert shot(lambda s: p.draw_airspeed(s, 100, 1.0)) != shot(lambda s: p.draw_airspeed(s, 100, 1.1))
    assert shot(lambda s: p.draw_attitude(s, 0, 0)) != shot(lambda s: p.draw_attitude(s, 0, 0, 3.0))
    assert shot(lambda s: p.draw_tachometer(s, 2300, 10.0)) != shot(lambda s: p.draw_tachometer(s, 2300, 11.0))
    assert shot(lambda s: p.draw_hobbs(s, 10.0)) != shot(lambda s: p.draw_hobbs(s, 11.0))


def test_hobbs_close_up_goes_on_the_panel_and_tenths_show(tmp_path):
    tile = pygame.Surface((300, 300))
    tile.fill((200, 10, 10))
    pygame.image.save(tile, str(tmp_path / "dial-hobbs.png"))
    p = pp.PhotoPanel((1584, 672), _FONT_DIR, [tmp_path])
    x, y, n = pp.HOBBS_TILE
    assert p.bg.get_at((round((x + n / 2) * p.k), round((y + 40) * p.k)))[:3] == (200, 10, 10)
    a, b = p.bg.copy(), p.bg.copy()
    p.draw_hobbs(a, 876.1)
    p.draw_hobbs(b, 876.2)
    assert pygame.image.tobytes(a, "RGB") != pygame.image.tobytes(b, "RGB")


def test_drums_use_the_digit_sheet(tmp_path):
    sheet = pygame.Surface((960, 540))                      # each box one colour: red by digit, green by row
    for row in range(4):
        for d in range(10):
            sheet.fill((20 + 20 * d, 50 * row + 50, 0), (d * 96, row * 135, 96, 135))
    pygame.image.save(sheet, str(tmp_path / "digits.png"))
    p = pp.PhotoPanel((pp.MASTER_W, pp.MASTER_H), _FONT_DIR, [tmp_path])
    s = pygame.Surface((200, 40))
    cells = [(20 + 40 * i, 20, 30, 30) for i in range(3)]
    p._drums(s, cells, [7, 3, 4.5], (0,), pp.HOBBS_ROWS, K=1)
    seen = [s.get_at((x, y)) for x, y in ((20, 20), (60, 20), (100, 9), (100, 31))]
    want = [(7, 0), (3, 1), (4, 1), (5, 1)]                 # the last one halfway between two digits
    for got, (d, row) in zip(seen, want):
        assert got[0] / got[1] == pytest.approx((20 + 20 * d) / (50 * row + 50), rel=.06)


def test_bundled_art_loads_and_carries_its_copyright():
    art = pp.ART_DIRS[1]
    names = {"panel.png", "dial-hobbs.png", "digits.png", *(f"dial-{n}.png" for n in pp.FACE_ORIGIN)}
    assert {f.name for f in art.iterdir()} == names
    assert all(b"tEXtCopyright\0Copyright (c)" in (art / n).read_bytes()[:200] for n in names)
    p = pp.PhotoPanel(SIZE, _FONT_DIR, art_dirs=(art,))
    assert p.has_art and p._digits is not None and set(p._pivots) == set(pp.FACE_ORIGIN)


@pytest.mark.parametrize("active, standby, line", [
    (121.9, 121.7, "121.90 s121.70"), (121.925, 136.975, "121.92 s136.97"), (118.0, 121.5, "118.00 s121.50")])
def test_sl40_shows_both_frequencies(active, standby, line):
    assert pp.sl40_line(active, standby) == line
    assert set(line) - {" "} <= set(pp._DOTS)


def test_the_panels_unit_has_the_switch_tanks_message_once(db, monkeypatch):
    """N7153W's 430 reminds of the tanks every 30 minutes; a pilot who deletes the message does not get it back."""
    import unit_memory
    seen = []

    class Memory:
        def __init__(self, path, units, cycle=""):
            units[0].map_range_nm = 50.0
            if seen:
                units[0].set_schedule_store({"seeded": True, "messages": []})
            seen.append(units[0])

        def save(self):
            raise SystemExit

    monkeypatch.setattr(navdata, "load", lambda *a, **k: db)
    monkeypatch.setattr(unit_memory, "UnitMemory", Memory)
    monkeypatch.setattr(main_mod, "_MEMORY_SAVE_S", 0.0)
    args = ["--no-device", "--no-flight-log", "--plan", "ALFA BRAVO CHAR"]
    for layout in ("n7153w", "n7153w"):
        with pytest.raises(SystemExit):
            main_mod.run(main_mod.parse_args(["--layout", layout, *args]))
    pygame.init()
    pygame.display.set_mode((1000, 640))
    first, second = seen
    assert [(r.text, r.type, r.time_s) for r in first.reminders if r.text] == [("SWITCH TANKS", "Periodic", 1800)]
    assert first.reminders[0].remaining_s < 1800 and first.map_range_nm == 50.0
    assert not any(r.text for r in second.reminders)
