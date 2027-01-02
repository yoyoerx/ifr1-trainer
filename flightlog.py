"""flightlog.py - a small text record of each flight, to explain it afterwards.

One line whenever something the pilot chose changes (who is flying, autopilot mode, course knob,
heading bug, altitude, CDI source, active leg, 530 messages), plus the position every 30 s.
Written to ``data/logs/flights/`` (gitignored); the newest ``KEEP`` files are kept. A file that
cannot be written switches the log off: it must never disturb the flight.
"""

from __future__ import annotations

import time
from datetime import datetime
from pathlib import Path

__all__ = ["FlightLog", "snapshot"]

KEEP = 30
_POSITION_S = 30.0
_SETTLE_S = 1.0        # a knob is logged once it has stopped turning, not at every click
_KNOBS = ("course knob", "heading bug", "altitude select", "altimeter setting", "speed target", "COM audio", "NAV audio")


def _deg(v) -> str:
    return f"{round(v) % 360 or 360:03d}"


def snapshot(w, fr) -> dict[str, str]:
    """What the pilot has set, as short text, from a ``main.World`` and its last ``Frame``."""
    nav, ap = fr.nav, w.ap
    if w.feed_live:
        flying = "X-Plane"
    elif ap.roll_engaged:
        flying = "autopilot"
    elif getattr(w, "hand_turn", None) == 0:
        flying = "rolling level"
    elif getattr(w, "hand_turn", None):
        flying = f"{'2' if abs(w.hand_turn) > 2 else '4'}-minute turn " + ("right" if w.hand_turn > 0 else "left")
    else:
        flying = "GPS follow" if w.gps_follow else f"heading {_deg(w.manual_heading - w.magvar)}"
    leg = "none"
    if nav.valid:
        leg = f"{nav.mode} {nav.from_ident or '-'}>{nav.to_ident}"
        if nav.dtk is not None:
            leg += f" DTK {_deg(nav.dtk - w.magvar)}"
    unit = next((g.terrain for g in (w.gns, getattr(w, "gns2", None)) if getattr(g, "terrain", None) is not None), None)
    return {
        "flying": flying,
        "autopilot": ap.mode_line().removeprefix("AP").strip(),
        "CDI": nav.cdi_source,
        "leg": leg,
        "NAV1": f"{w.radios.nav1.active_mhz:.2f} {w.radios.nav1.station_ident or '-'}",
        "COM audio": f"COM1 {w.radios.audio.label('com1')}, COM2 {w.radios.audio.label('com2')}",
        "NAV audio": f"NAV1 {w.radios.audio.label('nav1')}, NAV2 {w.radios.audio.label('nav2')}",
        "course knob": _deg(w.radios.nav1.obs_deg),
        "heading bug": _deg(ap.heading_bug),
        "altitude select": f"{ap.alt_preselect:.0f}",
        "altimeter setting": f"{w.baro_inhg:.2f}",
        "air pressure": f"{w.pressure_inhg:.2f}",
        "speed target": f"{w.ias_target:.0f}" if w._ias_managed else "off",
        "terrain alert": unit.alert.text if unit is not None and unit.alert is not None else "none",
        "engine": "stopped" if getattr(getattr(w, "sim", None), "engine_out", False) else "running",
        "failures": w.systems.log_text if getattr(w, "systems", None) is not None else "none",
        "restart": getattr(w, "restart_text", "") or "none",
        "switches": w.systems.switches_text if getattr(w, "systems", None) is not None else "normal",
        "in sight": getattr(getattr(w, "lookout", None), "text", "").lower() or "-",
        "paused": (w.ground_status + (f", {w.touchdown}" if getattr(w, "touchdown", "") else "")) if w.ground_status
                  else ("yes" if w.paused else "no"),
    }


class FlightLog:
    def __init__(self, folder: Path, *, clock=time.monotonic, now=datetime.now):
        self._clock, self._now = clock, now
        self._last: dict[str, str] = {}
        self._pending: dict[str, tuple[str, float]] = {}
        self._pos_t = -1e9
        self._messages: list[str] = []
        self._graded = 0
        self._f = None
        try:
            folder.mkdir(parents=True, exist_ok=True)
            for old in sorted(folder.glob("flight-*.log"))[:-(KEEP - 1)]:
                old.unlink(missing_ok=True)
            self.path = folder / f"flight-{now():%Y%m%d-%H%M%S}.log"
            self._f = open(self.path, "w", encoding="utf-8", buffering=1)
        except OSError as e:
            print(f"Flight log off: {e}")

    def _write(self, text: str) -> None:
        if self._f is None:
            return
        try:
            self._f.write(f"{self._now():%H:%M:%S}  {text}\n")
        except OSError as e:
            print(f"Flight log off: {e}")
            self._f = None

    def sample(self, w, fr) -> None:
        if self._f is None:
            return
        t, changed, first = self._clock(), [], not self._last
        for k, v in snapshot(w, fr).items():
            if v == self._last.get(k):
                self._pending.pop(k, None)
            elif k in _KNOBS and not first:
                if self._pending.get(k, ("",))[0] != v:
                    self._pending[k] = (v, t)
                elif t - self._pending[k][1] >= _SETTLE_S:
                    changed.append(k)
                    self._last[k] = self._pending.pop(k)[0]
            else:
                changed.append(k)
                self._last[k] = v
        self.grades(w)
        msgs = list(w.gns.messages)
        for m in msgs:
            if m not in self._messages:
                self._write(f"message: {m}")
        self._messages = msgs
        if changed:
            self._write("; ".join(f"{k}: {self._last[k]}" for k in changed))
        if changed or t - self._pos_t >= _POSITION_S:
            self._pos_t = t
            o, xtk = fr.own, fr.nav.xtk_nm
            self._write(f"  at {o.pos.lat:.4f} {o.pos.lon:.4f}, {o.altitude_ft:.0f} ft, heading "
                        f"{_deg(o.heading_deg - w.magvar)}, track {_deg(o.track_deg - w.magvar)}, {o.gs_kt:.0f} kt"
                        + ("" if xtk is None else f", {abs(xtk):.2f} nm {'right' if xtk > 0 else 'left'} of course"))

    def grades(self, w) -> None:
        """Each approach's grade, once, as soon as it ends."""
        results = getattr(getattr(w, "score", None), "results", [])
        for r in results[self._graded:]:
            for line in r.lines():
                self._write(f"approach {line}" if line[0] != " " else line)
        self._graded = len(results)

    def close(self) -> None:
        if self._f is not None:
            self._f.close()
            self._f = None
