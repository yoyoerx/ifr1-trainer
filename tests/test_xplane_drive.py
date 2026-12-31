"""xplane_drive - the trainer flying X-Plane's aircraft, against a stand-in X-Plane."""

import os
import socket
import struct
import sys
from types import SimpleNamespace

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import main  # noqa: E402
import xplane_drive as xd  # noqa: E402
import xplane_feed as xf  # noqa: E402
from navdata.model import Airport, Runway  # noqa: E402
from navmath import Point  # noqa: E402
from radios import RadioStack  # noqa: E402
from sim_model import Ownship, SimModel  # noqa: E402

OWN = Ownship(pos=Point(39.417623, -77.374301), heading_deg=90.0, track_deg=95.0,
              gs_kt=120.0, tas_kt=125.0, altitude_ft=5000.0, vs_fpm=600.0,
              bank_deg=10.0, pitch_deg=3.0)
COM1 = "sim/cockpit2/radios/actuators/com1_frequency_hz_833"
CODE = "sim/cockpit2/radios/actuators/transponder_code"
MODE = "sim/cockpit2/radios/actuators/transponder_mode"
BARO = "sim/cockpit2/gauges/actuators/barometer_setting_in_hg_pilot"
OVERRIDE = "sim/operation/override/override_planepath[0]"


class FakeXPlane:
    """Holds datarefs, answers RREF subscriptions, records everything else."""

    def __init__(self):
        self.sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        self.sock.bind(("127.0.0.1", 0))
        self.sock.settimeout(0.05)
        self.port = self.sock.getsockname()[1]
        self.refs = {COM1: 122800.0, CODE: 1200.0, MODE: 3.0, BARO: 29.92}
        self.subs, self.vehx, self.commands = {}, [], []

    def pump(self):
        while True:
            try:
                data, addr = self.sock.recvfrom(2048)
            except socket.timeout:
                break
            tag = data[:4]
            if tag == b"RREF":
                hz, idx = struct.unpack_from("<ii", data, 5)
                self.subs[(addr, idx)] = (hz, data[13:].split(b"\0")[0].decode())
            elif tag == b"DREF":
                assert len(data) == 509
                self.refs[data[9:].split(b"\0")[0].decode()] = struct.unpack_from("<f", data, 5)[0]
            elif tag == b"VEHX":
                self.vehx.append(struct.unpack("<4sxidddfff", data)[1:])
            elif tag == b"CMND":
                assert len(data) == 505
                self.commands.append(data[5:].split(b"\0")[0].decode())
        for (addr, idx), (hz, path) in self.subs.items():
            if hz and path in self.refs:
                self.sock.sendto(b"RREF," + struct.pack("<if", idx, self.refs[path]), addr)


@pytest.fixture
def xp():
    x = FakeXPlane()
    yield x
    x.sock.close()


def _driver(xp, **kw):
    d = xd.XPlaneDriver(xplane_port=xp.port, **kw).open()
    d.t = 100.0
    d._clock = lambda: d.t
    return d


def _exchange(d, xp, world, dt=0.1):
    d.t += dt
    d.sync_radios(world)
    xp.pump()
    d.t += dt
    d.sync_radios(world)
    xp.pump()


def _world():
    return SimpleNamespace(radios=RadioStack(), baro_inhg=29.92)


def test_velocity_axes_are_east_up_south():
    vx, vy, vz = xd.velocity_vector(0.0, 100.0, 0.0)              # due north
    assert (vx, vy, vz) == pytest.approx((0.0, 0.0, -51.444), abs=1e-3)
    vx, vy, vz = xd.velocity_vector(90.0, 100.0, 600.0)           # east, climbing
    assert (vx, vy, vz) == pytest.approx((51.444, 3.048, 0.0), abs=1e-3)


def test_send_places_the_aircraft_and_release_gives_it_back(xp):
    d = _driver(xp)
    d.send(OWN)
    xp.pump()
    assert xp.vehx == []                                          # not engaged yet
    d.engage()
    d.send(OWN)
    xp.pump()
    p, lat, lon, ele, psi, the, phi = xp.vehx[-1]
    assert p == 0
    assert (lat, lon) == (OWN.pos.lat, OWN.pos.lon)               # doubles: no rounding
    assert ele == pytest.approx(1524.0)
    assert (psi, the, phi) == (90.0, 3.0, 10.0)
    assert xp.refs[OVERRIDE] == 1.0
    assert xp.refs["sim/flightmodel/position/local_vx"] > 60.0
    d.send(OWN, stopped=True)
    xp.pump()
    assert xp.refs["sim/flightmodel/position/local_vx"] == 0.0
    d.close()
    xp.pump()
    assert xp.refs[OVERRIDE] == 0.0


def test_radios_follow_whichever_side_changed(xp):
    d, w = _driver(xp), _world()
    w.radios.com1.active_mhz = 121.9
    _exchange(d, xp, w)
    assert xp.refs[COM1] == 121900.0                              # trainer wins the first meeting
    _exchange(d, xp, w, dt=1.0)
    xp.refs[COM1] = 126100.0                                      # BeyondATC tunes for you
    xp.refs[CODE] = 4271.0
    xp.refs[BARO] = 30.11
    _exchange(d, xp, w)
    _exchange(d, xp, w)
    assert w.radios.com1.active_mhz == 126.1
    assert w.radios.xpdr.squawk == "4271"
    assert w.baro_inhg == pytest.approx(30.11)
    w.radios.xpdr.set_mode("SBY")
    _exchange(d, xp, w)
    assert xp.refs[MODE] == 1.0
    d.close()


def test_sim_first_takes_x_planes_radios_at_the_start(xp):
    d, w = _driver(xp, sim_first=True), _world()
    _exchange(d, xp, w)
    _exchange(d, xp, w)
    assert w.radios.com1.active_mhz == 122.8
    assert xp.refs[COM1] == 122800.0
    d.close()


def test_stale_reading_does_not_undo_a_fresh_change():
    ch = xd.SyncChannel()
    assert ch.update(1, 1, 0.0) == (None, None)
    assert ch.update(2, 1, 0.1) == (2, None)
    assert ch.update(2, 1, 0.2) == (None, None)                   # old value still in flight
    assert ch.update(2, 2, 0.3) == (None, None)
    assert ch.update(2, 1, 5.0) == (None, 1)                      # a real change from the sim


@pytest.mark.parametrize("bad", [0.0, 99000.0, 137500.0])
def test_nonsense_frequencies_are_ignored(bad):
    assert xd._norm_com(bad) is None


def test_ident_is_sent_once_per_press(xp):
    d, w = _driver(xp), _world()
    w.radios.xpdr.identing = True
    d.sync_radios(w)
    d.sync_radios(w)
    xp.pump()
    assert xp.commands == ["sim/transponder/transponder_ident"]
    d.close()


# -- F12 hand-over ---------------------------------------------------------- #
def _handover_world(xp, state):
    w = main.World.__new__(main.World)
    w.sim = SimModel(pos=Point(0.0, 0.0), heading_deg=0.0)
    w.feed = SimpleNamespace(state=state)
    w.xp_drive = _driver(xp)
    w._ias_managed = False
    w.paused, w.ground_status = False, ""
    return w


def _feed(gs):
    return xf.FeedState(pos=OWN.pos, heading_deg=90.0, track_deg=95.0, gs_kt=gs,
                        tas_kt=125.0, altitude_ft=3200.0, vs_fpm=500.0)


def test_f12_takes_over_where_x_plane_was_and_hands_back(xp):
    w = _handover_world(xp, _feed(110.0))
    w.toggle_xplane_drive()
    assert w.driving_xplane
    assert w.sim.pos == OWN.pos and w.sim.altitude == 3200.0
    own = w.sim.step(0.1)
    assert own.altitude_ft == pytest.approx(3200.8, abs=0.1) and own.vs_fpm == pytest.approx(480) and own.tas_kt == pytest.approx(125.0)
    w.paused, w.ground_status = True, "LANDED"
    w.toggle_xplane_drive()
    assert not w.driving_xplane and not w.paused and w.ground_status == ""
    w.xp_drive.close()


@pytest.mark.parametrize("state", [None, _feed(12.0)])
def test_f12_refuses_without_a_position_or_on_the_ground(xp, state):
    w = _handover_world(xp, state)
    w.toggle_xplane_drive()
    assert not w.driving_xplane
    w.xp_drive.close()


@pytest.mark.parametrize("on_runway", [True, False])
def test_touchdown_on_a_runway_hands_the_aircraft_back_for_the_rollout(xp, on_runway):
    w = _handover_world(xp, _feed(110.0))
    w.toggle_xplane_drive()
    end = Point(OWN.pos.lat, OWN.pos.lon) if on_runway else Point(OWN.pos.lat + 0.05, OWN.pos.lon)
    apt = Airport("KAAA", OWN.pos, elev_ft=300)
    apt.runways["RW09"] = Runway("RW09", end, 90.0, length_ft=5000, width_ft=100)
    w.db = SimpleNamespace(nearest_airports=lambda pos, n, max_nm: [apt])
    w.sim.altitude = 299.0
    w._check_ground_contact()
    assert w.driving_xplane is not on_runway and w.paused is not on_runway
    w.xp_drive.close()


ACT = "sim/cockpit2/radios/actuators/"


def test_audio_panel_goes_to_the_simulator_and_back(xp):
    xp.refs.update({ACT + "audio_com_selection": 6.0, ACT + "audio_selection_com1": 1.0,
                    ACT + "audio_selection_com2": 0.0,            # X-Plane's own default: COM2 silent
                    ACT + "audio_volume_com1": 1.0, ACT + "audio_volume_com2": 1.0})
    d, w = _driver(xp), _world()
    _exchange(d, xp, w)
    assert xp.refs[ACT + "audio_selection_com2"] == 1.0
    w.radios.audio.select_mic("com2")
    w.radios.audio.toggle("com1")
    w.radios.audio.turn_volume("com2", -7)
    _exchange(d, xp, w, dt=1.0)
    assert xp.refs[ACT + "audio_com_selection"] == 7.0
    assert xp.refs[ACT + "audio_selection_com1"] == 0.0
    assert xp.refs[ACT + "audio_volume_com2"] == pytest.approx(0.65)
    _exchange(d, xp, w, dt=1.0)
    assert w.radios.audio.com2_vol == 0.65                        # its own echo changes nothing
    xp.refs[ACT + "audio_volume_com1"] = 0.4
    _exchange(d, xp, w)
    _exchange(d, xp, w)
    assert w.radios.audio.com1_vol == 0.4
    d.close()


def test_audio_panel_rules():
    a = RadioStack().audio
    assert a.hears("com1") and a.hears("com2")
    a.toggle("com1")
    assert a.com1_on                                              # transmitting on it
    a.toggle("com2")
    assert not a.hears("com2") and a.label("com2") == "OFF"
    a.select_mic("com2")
    assert a.hears("com2") and a.label("com2") == "MIC 100%"
    a.turn_volume("com2", 5)
    assert a.com2_vol == 1.0
    a.turn_volume("com2", -50)
    assert a.com2_vol == 0.0 and not a.hears("com2")


# -- the next-action button ------------------------------------------------- #
def test_next_action_is_offered_pressed_once_and_goes_stale(xp):
    d, w = _driver(xp), _world()
    _exchange(d, xp, w)
    assert d.next_action == ("", "") and d.press_action() == ""   # plain X-Plane offers nothing
    assert xd.NEXT_ACTION not in xp.refs
    xp.refs[xd.NEXT_ACTION] = 21.0
    _exchange(d, xp, w)
    _exchange(d, xp, w)
    assert d.next_action[0] == "TAXI" and "runway" in d.next_action[1] and d.press_action() == ""
    xp.refs[xd.NEXT_ACTION] = 1.0
    _exchange(d, xp, w)
    _exchange(d, xp, w)
    assert d.next_action == ("TAXI", "")
    assert d.press_action() == "TAXI" and d.press_action() == ""  # a double click is one press
    assert d.next_action == ("TAXI", "under way")
    d.t += 4.0
    assert d.next_action == ("", "")                              # the other side went away
    d.close()


def test_landing_by_the_button_gives_the_aircraft_away_and_follows_it(xp):
    w = _handover_world(xp, _feed(110.0))
    w.toggle_xplane_drive()
    w.xp_drive._action, w.xp_drive._t_action = 3, w.xp_drive.t
    w.press_sim_action()
    assert not w.driving_xplane
    xp.pump()
    assert xp.refs[xd.NEXT_ACTION] == 3.0 and xp.refs[OVERRIDE] == 0.0
    w.xp_drive.close()
