"""The NAV ident sound (ident_audio.py): what is in the samples, and when they are played."""
import math

import pytest

import ident_audio as ia
from radios import RadioStack, ident_segments, station_clock


def _power(samples, hz):
    """Goertzel-style power of one frequency."""
    w = 2 * math.pi * hz / ia.RATE_HZ
    re = sum(s * math.cos(w * i) for i, s in enumerate(samples))
    im = sum(s * math.sin(w * i) for i, s in enumerate(samples))
    return math.hypot(re, im)


def test_the_tone_is_1020_hz_and_keyed_like_the_ident():
    out = ia.render_ident("EMI")
    segs = ident_segments("EMI")
    assert len(out) / ia.RATE_HZ == pytest.approx(sum(s for _, s in segs), abs=.01)
    pos = 0
    for keyed, sec in segs:
        n = round(sec * ia.RATE_HZ)
        part = out[pos:pos + n]
        pos += n
        assert (max(part) > 10000) == keyed
        assert abs(part[0]) < 50 and abs(part[-1]) < 50               # soft edges, no clicks
    dash = out[round(4 * .125 * ia.RATE_HZ):][:round(.375 * ia.RATE_HZ)]   # E, gap, then M's first dash
    peak = max(range(900, 1150, 10), key=lambda hz: _power(dash, hz))
    assert peak == 1020


class Channel:
    def __init__(self):
        self.log, self.vol = [], None

    def play(self, sound):
        self.log.append(sound)

    def stop(self):
        self.log.append("stop")

    def set_volume(self, v):
        self.vol = v


class Mixer:
    def __init__(self):
        self.ch = [Channel(), Channel()]

    def Channel(self, i):
        return self.ch[i]

    def Sound(self, buffer):
        return len(buffer) // 2


def _rig(has_dme=False):
    m, r = Mixer(), RadioStack()
    for rx in (r.nav1, r.nav2):
        rx.station_ident, rx.has_dme = "BOS", has_dme
    return m, r, ia.IdentAudio(m)


def _run(audio, r, start, seconds):
    """Frames at 30 Hz from ``start`` on the station's clock."""
    base = start - station_clock("BOS", 0.0)
    for i in range(round(seconds * 30)):
        audio.update(base + i / 30, r)


def _plays(ch):
    return [x for x in ch.log if x != "stop"]


def test_only_the_selected_receiver_sounds_once_per_period():
    m, r, audio = _rig()
    _run(audio, r, 60.0, 5)
    assert not m.ch[0].log and not m.ch[1].log
    r.audio.toggle("nav2")
    _run(audio, r, 60.0, 30)
    assert _plays(m.ch[1]) == [len(ia.render_ident("BOS"))] * 4 and not m.ch[0].log
    assert m.ch[1].vol == r.audio.nav2_vol


def test_a_vor_with_dme_leaves_one_period_in_four_silent():
    m, r, audio = _rig(has_dme=True)
    r.audio.toggle("nav1")
    _run(audio, r, 60.0, 60)
    assert len(_plays(m.ch[0])) == 6


def test_selecting_it_part_way_through_plays_only_the_rest():
    m, r, audio = _rig()
    r.audio.toggle("nav1")
    _run(audio, r, 62.0, 1)
    assert _plays(m.ch[0]) == [len(ia.render_ident("BOS")) - 2 * ia.RATE_HZ]
    m.ch[0].log.clear()
    m, r, audio = _rig()
    r.audio.toggle("nav1")
    _run(audio, r, 66.0, 1)                    # after the ident: wait for the next one
    assert not _plays(m.ch[0])


def test_it_stops_when_deselected_or_when_the_station_is_lost():
    for change in (lambda r: r.audio.toggle("nav1"), lambda r: setattr(r.nav1, "station_ident", "")):
        m, r, audio = _rig()
        r.audio.toggle("nav1")
        _run(audio, r, 60.0, 1)
        change(r)
        _run(audio, r, 61.0, 1)
        assert m.ch[0].log[-1] == "stop" and len(_plays(m.ch[0])) == 1


def test_both_receivers_on_one_station_are_in_step_and_two_stations_are_not():
    assert station_clock("BOS", 1.0) == station_clock("BOS", 1.0)
    assert station_clock("BOS", 0.0) % 7.5 != pytest.approx(station_clock("EMI", 0.0) % 7.5)


def test_it_plays_through_the_real_mixer(monkeypatch):
    pygame = pytest.importorskip("pygame")
    monkeypatch.setenv("SDL_AUDIODRIVER", "dummy")
    audio = ia.IdentAudio.open()
    try:
        assert pygame.mixer.get_init() == (ia.RATE_HZ, -16, 1)
        r = RadioStack()
        r.nav1.station_ident = "BOS"
        r.audio.toggle("nav1")
        audio.update(-station_clock("BOS", 0.0) + 60.0, r)
        ch = pygame.mixer.Channel(0)
        assert ch.get_busy() and ch.get_volume() == pytest.approx(.5, abs=.02)
        assert ch.get_sound().get_length() == pytest.approx(len(ia.render_ident("BOS")) / ia.RATE_HZ, abs=.01)
    finally:
        audio.close()
        pygame.mixer.quit()


def test_the_autopilot_alert_beeps_while_it_is_on():
    fast, slow = ia.render_alert("disconnect"), ia.render_alert("trim")
    on = round(ia._ALERT_S["trim"][0] * ia.RATE_HZ)
    assert fast[:on] == slow[:on] and len(fast) < len(slow) and not any(slow[on:])        # one beep, two rates
    assert 10000 < max(fast) <= 32767 * ia._PEAK
    ups = sum(a < 0 <= b for a, b in zip(fast[:on], fast[1:on]))
    assert ups / (on / ia.RATE_HZ) == pytest.approx(2900, abs=30)

    m = Mixer()
    m.ch.append(Channel())
    m.ch[2].play = lambda sound, loops=0: m.ch[2].log.append(("play", loops))
    a = ia.AlertAudio(m)
    for state in ("", "disconnect", "disconnect", "trim", "", ""):
        a.update(state)
    assert m.ch[2].log == [("play", -1), ("play", -1), "stop"]
