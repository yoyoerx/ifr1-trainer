"""xplane_drive.py - let the trainer fly X-Plane 12's aircraft.

The opposite direction from ``xplane_feed``: the trainer's own flight model
moves the user aircraft in a running X-Plane, so anything that watches X-Plane
(BeyondATC through its own official plugin, for one) sees the trainer's flight.
Radios, transponder and altimeter setting are kept the same on both sides, so a
frequency tuned for you in X-Plane also shows up in the trainer.

Everything is X-Plane's stock UDP interface on port 49000 - no plugin:

* ``VEHX`` places aircraft 0 (lat / lon in doubles, metres MSL, true heading,
  pitch, roll) and switches X-Plane's physics off for it.
* ``DREF`` writes one dataref. Used for the velocity vector (``VEHX`` carries
  none, and X-Plane derives ground speed / track / vertical speed from it), the
  physics override, and the radios.
* ``CMND`` runs a command - the transponder IDENT.
* ``RREF`` reads the radios back (codec shared with ``xplane_feed``).

If the simulator side can taxi, take off or land by itself, it can offer the next
of these in one dataref, ``NEXT_ACTION``; the n7153w panel's button shows it and a
press writes it back. X-Plane has no such dataref, so the button then stays blank.

Local OpenGL axes for the velocity: +x east, +y up, +z SOUTH, in m/s.
"""

from __future__ import annotations

import atexit
import math
import socket
import struct
import time

from xplane_feed import build_rref_request, parse_rref_response

__all__ = ["XPlaneDriver", "SyncChannel", "build_vehx", "build_dref", "build_cmnd",
           "velocity_vector", "NEXT_ACTION"]

_XPLANE_UDP_PORT = 49000
_FT_TO_M = 0.3048
_KT_TO_MS = 1852.0 / 3600.0

_OVERRIDE = "sim/operation/override/override_planepath[0]"
_VEL = ("sim/flightmodel/position/local_vx",
        "sim/flightmodel/position/local_vy",
        "sim/flightmodel/position/local_vz")
_IDENT_CMD = "sim/transponder/transponder_ident"
# units: 0 nothing, 1 taxi, 2 take off, 3 land. tens: why it cannot be pressed now
NEXT_ACTION = "ifr1_trainer/next_action"
ACTIONS = {1: "TAXI", 2: "TAKEOFF", 3: "LAND"}
ACTION_WAITS = {0: "", 1: "under way", 2: "waiting for ATC to assign a runway",
                3: "waiting for a taxi clearance from ground"}
_ACTION_STALE_S = 3.0

# trainer transponder mode <-> sim/cockpit2/radios/actuators/transponder_mode
_XPDR_TO_SIM = {"OFF": 0, "SBY": 1, "ON": 2, "ALT": 3, "GND": 5}
_XPDR_FROM_SIM = {0: "OFF", 1: "SBY", 2: "ON", 3: "ALT", 5: "GND",
                  6: "ALT", 7: "ALT"}                # TA / TA-RA still squawk altitude


# --------------------------------------------------------------------------- #
# pure protocol
# --------------------------------------------------------------------------- #
def build_vehx(lat: float, lon: float, alt_ft: float, heading_deg: float,
               pitch_deg: float, bank_deg: float) -> bytes:
    """45-byte ``VEHX`` datagram for aircraft 0 (the user's)."""
    return struct.pack("<4sxidddfff", b"VEHX", 0, lat, lon, alt_ft * _FT_TO_M,
                       heading_deg, pitch_deg, bank_deg)


def _path(name: str) -> bytes:
    raw = name.encode("ascii")
    if len(raw) >= 500:
        raise ValueError("path too long")
    return raw


def build_dref(dataref: str, value: float) -> bytes:
    """509-byte ``DREF`` datagram. The value is always a float on the wire."""
    return struct.pack("<4sxf500s", b"DREF", float(value), _path(dataref))


def build_cmnd(command: str) -> bytes:
    """505-byte ``CMND`` datagram."""
    return struct.pack("<4sx500s", b"CMND", _path(command))


def velocity_vector(track_deg: float, gs_kt: float, vs_fpm: float) -> tuple[float, float, float]:
    """(local_vx, local_vy, local_vz) in m/s."""
    gs = gs_kt * _KT_TO_MS
    trk = math.radians(track_deg)
    return gs * math.sin(trk), vs_fpm * _FT_TO_M / 60.0, -gs * math.cos(trk)


# --------------------------------------------------------------------------- #
# two-way radio sync
# --------------------------------------------------------------------------- #
class SyncChannel:
    """Keeps one value equal on both sides; whichever side changed last wins.

    Values are compared in a normalised wire form (ints, or a rounded baro).
    After the trainer sends a change, X-Plane's answers are ignored for
    ``hold_s`` so a stale reading cannot undo it. If X-Plane still disagrees
    after that, the trainer takes X-Plane's value rather than showing one the
    controller does not see.
    """

    def __init__(self, *, sim_first: bool = False, hold_s: float = 1.0):
        self.sim_first = sim_first      # who wins the first time the two meet
        self.hold_s = hold_s
        self.agreed = None
        self._hold_until = -1e9

    def update(self, local, remote, now: float) -> tuple[object | None, object | None]:
        """-> ``(value to send, value to adopt)``; at most one is not ``None``."""
        if remote is None:                       # X-Plane has not answered yet
            return None, None
        if self.agreed is None:
            self.agreed = remote if self.sim_first else local
            if local == remote:
                return None, None
            if self.sim_first:
                return None, remote
            self._hold_until = now + self.hold_s
            return local, None
        if local != self.agreed:
            self.agreed = local
            self._hold_until = now + self.hold_s
            return local, None
        if remote != self.agreed and now >= self._hold_until:
            self.agreed = remote
            return None, remote
        return None, None


def _norm_com(v: float) -> int | None:
    khz = int(round(v))
    return khz if 118_000 <= khz <= 136_990 else None


def _norm_code(v: float) -> int | None:
    code = int(round(v))
    s = f"{code:04d}"
    return code if len(s) == 4 and all(c in "01234567" for c in s) else None


def _norm_mode(v: float) -> str | None:
    return _XPDR_FROM_SIM.get(int(round(v)))


def _norm_baro(v: float) -> float | None:
    return round(v, 2) if 27.0 <= v <= 32.0 else None


def _com(radio: str, attr: str):
    def get(w):
        return int(round(getattr(getattr(w.radios, radio), attr) * 1000.0))

    def put(w, khz):
        setattr(getattr(w.radios, radio), attr, khz / 1000.0)
    return get, put


def _norm_mic(v: float) -> str | None:
    return {6: "com1", 7: "com2"}.get(int(round(v)))


def _norm_volume(v: float) -> int | None:
    return round(v * 100) if 0.0 <= v <= 1.0 else None


def _audio(attr: str, scale: int):
    """An audio panel field: listen flag (scale 1) or volume in percent (scale 100)."""
    def get(w):
        return int(round(getattr(w.radios.audio, attr) * scale))

    def put(w, v):
        setattr(w.radios.audio, attr, bool(v) if scale == 1 else v / scale)
    return get, put


def _set_mic(w, v):
    w.radios.audio.mic = v


def _set_code(w, v):
    w.radios.xpdr.code = v


def _set_baro(w, v):
    w.baro_inhg = v


_ACT = "sim/cockpit2/radios/actuators/"
# dataref, normalise reading, (get, put) on the World, value -> wire float
_CHANNELS = (
    (_ACT + "com1_frequency_hz_833", _norm_com, _com("com1", "active_mhz"), float),
    (_ACT + "com1_standby_frequency_hz_833", _norm_com, _com("com1", "standby_mhz"), float),
    (_ACT + "com2_frequency_hz_833", _norm_com, _com("com2", "active_mhz"), float),
    (_ACT + "com2_standby_frequency_hz_833", _norm_com, _com("com2", "standby_mhz"), float),
    (_ACT + "transponder_code", _norm_code, (lambda w: w.radios.xpdr.code, _set_code), float),
    (_ACT + "transponder_mode", _norm_mode,
     (lambda w: w.radios.xpdr.mode, lambda w, v: w.radios.xpdr.set_mode(v)), _XPDR_TO_SIM.get),
    ("sim/cockpit2/gauges/actuators/barometer_setting_in_hg_pilot", _norm_baro,
     (lambda w: round(w.baro_inhg, 2), _set_baro), float),
    # audio panel: transmit radio (6 = COM1, 7 = COM2), listen buttons, volumes
    (_ACT + "audio_com_selection", _norm_mic,
     (lambda w: w.radios.audio.mic, _set_mic), {"com1": 6, "com2": 7}.get),
    (_ACT + "audio_selection_com1", lambda v: int(v != 0), _audio("com1_on", 1), float),
    (_ACT + "audio_selection_com2", lambda v: int(v != 0), _audio("com2_on", 1), float),
    (_ACT + "audio_volume_com1", _norm_volume, _audio("com1_vol", 100), lambda v: v / 100),
    (_ACT + "audio_volume_com2", _norm_volume, _audio("com2_vol", 100), lambda v: v / 100),
)


# --------------------------------------------------------------------------- #
# the socket wrapper
# --------------------------------------------------------------------------- #
class XPlaneDriver:
    """``engage`` / ``send`` / ``release`` move the aircraft; ``sync_radios``
    runs all the time, whoever is flying."""

    def __init__(self, *, host: str = "127.0.0.1", xplane_port: int = _XPLANE_UDP_PORT,
                 radio_hz: int = 5, sim_first: bool = False):
        self.addr = (host, int(xplane_port))
        self.radio_hz = int(radio_hz)
        self.engaged = False
        self.sock: socket.socket | None = None
        self._channels = [SyncChannel(sim_first=sim_first) for _ in _CHANNELS]
        self._remote: dict[int, float] = {}
        self._identing = False
        self._action, self._t_action = 0, -1e9
        self._t_override = -1e9
        self._t_subscribe = -1e9
        self._clock = time.monotonic

    # -- lifecycle ------------------------------------------------------
    def open(self) -> "XPlaneDriver":
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.bind(("", 0))
        s.setblocking(False)
        self.sock = s
        atexit.register(self.close)               # a crash must not leave physics off
        return self

    def close(self) -> None:
        if self.sock is not None:
            self.release()
            self._subscribe(0)
            self.sock.close()
            self.sock = None
            atexit.unregister(self.close)

    def _emit(self, pkt: bytes) -> None:
        if self.sock is not None:
            try:
                self.sock.sendto(pkt, self.addr)
            except OSError:
                pass

    # -- flying the aircraft ---------------------------------------
    def engage(self) -> None:
        self.engaged = True
        self._t_override = -1e9

    def release(self) -> None:
        """Give the aircraft back to X-Plane's own physics."""
        if self.engaged:
            self.engaged = False
            for _ in range(3):                    # UDP: do not leave physics off
                self._emit(build_dref(_OVERRIDE, 0.0))

    def send(self, own, *, stopped: bool = False) -> None:
        """Place the aircraft at ``own`` (``sim_model.Ownship``). ``stopped``
        zeroes the velocity (the trainer froze after touching the ground)."""
        if not self.engaged:
            return
        now = self._clock()
        if now - self._t_override >= 1.0:         # repeated: a flight reload clears it
            self._emit(build_dref(_OVERRIDE, 1.0))
            self._t_override = now
        self._emit(build_vehx(own.pos.lat, own.pos.lon, own.altitude_ft,
                              own.heading_deg, own.pitch_deg, own.bank_deg))
        vel = (0.0, 0.0, 0.0) if stopped else velocity_vector(
            own.track_deg, own.gs_kt, own.vs_fpm)
        for path, v in zip(_VEL, vel):
            self._emit(build_dref(path, v))

    # -- radios -------------------------------------------------------
    def _subscribe(self, hz: int) -> None:
        for i, (path, *_rest) in enumerate(_CHANNELS):
            self._emit(build_rref_request(hz, i, path))
        self._emit(build_rref_request(hz, len(_CHANNELS), NEXT_ACTION))

    def _poll(self, now: float) -> None:
        if now - self._t_subscribe >= 5.0:        # repeated: X-Plane may start later
            self._subscribe(self.radio_hz)
            self._t_subscribe = now
        while self.sock is not None:
            try:
                data, _addr = self.sock.recvfrom(4096)
            except BlockingIOError:
                break
            except OSError:                       # Windows: ICMP refused while X-Plane is down
                break
            got = parse_rref_response(data)
            if len(_CHANNELS) in got:
                self._action, self._t_action = int(round(got.pop(len(_CHANNELS)))), now
            self._remote.update(got)

    # -- the next thing the simulator side can do by itself --------------
    @property
    def next_action(self) -> tuple[str, str]:
        """``(TAXI / TAKEOFF / LAND or "", why it cannot be pressed now or "")``."""
        if self._clock() - self._t_action > _ACTION_STALE_S:
            return "", ""
        wait, what = divmod(self._action, 10)
        name = ACTIONS.get(what, "")
        return name, ACTION_WAITS.get(wait, "not available") if name else ""

    def press_action(self) -> str:
        """Ask for the action on offer; returns its name, or "" if there is none."""
        name, wait = self.next_action
        if not name or wait:
            return ""
        self._emit(build_dref(NEXT_ACTION, self._action))
        self._action += 10                        # under way, until the simulator says otherwise
        return name

    def sync_radios(self, world) -> None:
        """``world`` needs ``radios`` (a ``RadioStack``) and ``baro_inhg``."""
        now = self._clock()
        self._poll(now)
        for i, (path, norm, (get, put), wire) in enumerate(_CHANNELS):
            raw = self._remote.get(i)
            remote = None if raw is None else norm(raw)
            out, adopt = self._channels[i].update(get(world), remote, now)
            if out is not None:
                self._emit(build_dref(path, wire(out)))
            elif adopt is not None:
                put(world, adopt)
        identing = bool(world.radios.xpdr.identing)
        if identing and not self._identing:
            self._emit(build_cmnd(_IDENT_CMD))
        self._identing = identing
