"""The sound of the radios and the autopilot.

A NAV receiver: the station's Morse ident, as the audio panel lets it through.

`radios` decides what is on the air at a given moment (`ident_slot`) and what the pilot has
selected (`AudioPanel.ident_level`); this module only turns that into a tone. The samples are
built in the stdlib (`render_ident`); playing them needs pygame's mixer, and with no sound card
the trainer runs on silently.

`AlertAudio` is the autopilot's audible alert. The S-TEC 55X drives a Sonalert, a piezo buzzer that sounds at about 2900 Hz.
Its handbook has it beep on a disconnect, and the same beep at a slower rate for TRIM; how fast is the trainer's choice.

Call `IdentAudio.update` once per rendered frame with a REAL-time clock, not the simulation's:
time warp must not speed up the code.
"""
from __future__ import annotations

import math
from array import array

from radios import IDENT_TONE_HZ, ident_segments, ident_slot, station_clock

__all__ = ["IdentAudio", "AlertAudio", "render_ident", "render_alert", "RATE_HZ"]

RATE_HZ = 22050
_PEAK = 0.6                  # of full scale at 100% volume, so that both receivers together barely clip
_RAMP_S = 0.005              # raised-cosine edges; a hard-keyed tone clicks
_LATE_S = 0.1                # a frame or two late still plays the whole ident
_RECEIVERS = ("nav1", "nav2")
_ALERT_HZ, _ALERT_LEVEL = 2900.0, 0.5
_ALERT_S = {"disconnect": (0.12, 0.24), "trim": (0.12, 0.6)}        # a beep, and from one to the next


def _tone(seconds: float, hz: float = IDENT_TONE_HZ, overtone: float = 0.0, ramp_s: float = _RAMP_S) -> array:
    """``overtone``: how much of it is the third harmonic, for a harder sound."""
    n, ramp = round(seconds * RATE_HZ), round(ramp_s * RATE_HZ)
    w = 2 * math.pi * hz / RATE_HZ
    out = array("h", bytes(2 * n))
    for i in range(n):
        edge = min(i, n - 1 - i)
        env = 0.5 - 0.5 * math.cos(math.pi * edge / ramp) if edge < ramp else 1.0
        out[i] = round(32767 * _PEAK * env * ((1 - overtone) * math.sin(w * i) + overtone * math.sin(3 * w * i)))
    return out


def render_ident(ident: str) -> array:
    """One sending of ``ident`` as 16-bit mono samples at `RATE_HZ`."""
    out, made = array("h"), {}
    for keyed, seconds in ident_segments(ident):
        if keyed:
            if seconds not in made:
                made[seconds] = _tone(seconds)
            out.extend(made[seconds])
        else:
            out.frombytes(bytes(2 * round(seconds * RATE_HZ)))
    return out


def render_alert(kind: str) -> array:
    """One beep of the autopilot's alert and the pause after it, to be looped."""
    on, every = _ALERT_S[kind]
    out = _tone(on, _ALERT_HZ, overtone=0.2, ramp_s=0.002)
    out.frombytes(bytes(2 * round((every - on) * RATE_HZ)))
    return out


class AlertAudio:
    """Beeps while the autopilot's `alert` is on, on the mixer channel after the receivers'."""

    def __init__(self, mixer):
        self._channel, self._on = mixer.Channel(len(_RECEIVERS)), ""
        self._sounds = {k: mixer.Sound(buffer=render_alert(k).tobytes()) for k in _ALERT_S}

    def update(self, on: str) -> None:
        """``on``: which alert, or "" for none."""
        if on != self._on:
            self._on = on
            if on:
                self._channel.play(self._sounds[on], loops=-1)
                self._channel.set_volume(_ALERT_LEVEL)
            else:
                self._channel.stop()

    def close(self) -> None:
        self._channel.stop()


class IdentAudio:
    """Plays NAV1 and NAV2 on a mixer channel each. ``mixer`` is `pygame.mixer` or a stand-in."""

    def __init__(self, mixer):
        self._mixer = mixer
        self._channels = {rx: mixer.Channel(i) for i, rx in enumerate(_RECEIVERS)}
        self._playing: dict[str, tuple | None] = dict.fromkeys(_RECEIVERS)
        self._cache: tuple[str, array] = ("", array("h"))

    @classmethod
    def open(cls) -> "IdentAudio":
        """Start the mixer in our own format; raises ``pygame.error`` with no sound device."""
        import pygame
        pygame.mixer.quit()                    # pygame.init() may have opened it in another format
        pygame.mixer.init(RATE_HZ, -16, 1, 512, allowedchanges=0)
        return cls(pygame.mixer)

    def _samples(self, ident: str) -> array:
        if self._cache[0] != ident:
            self._cache = (ident, render_ident(ident))
        return self._cache[1]

    def update(self, t: float, radios) -> None:
        for rx in _RECEIVERS:
            nav, ch = getattr(radios, rx), self._channels[rx]
            level = radios.audio.ident_level(rx)
            ident = nav.station_ident
            slot = ident_slot(ident, station_clock(ident, t), nav.has_dme) if level > 0.0 else None
            if slot is None:
                if self._playing[rx] is not None:
                    ch.stop()
                    self._playing[rx] = None
                continue
            number, into = slot
            ch.set_volume(level)
            if self._playing[rx] == (ident, number):
                continue
            self._playing[rx] = (ident, number)
            samples = self._samples(ident)
            # selected in the middle of an ident: you hear the rest of it, as on a real receiver
            skip = 0 if into < _LATE_S else round(into * RATE_HZ)
            ch.stop()
            if skip < len(samples):
                ch.play(self._mixer.Sound(buffer=samples[skip:].tobytes()))
                ch.set_volume(level)           # play() resets a channel to full volume

    def close(self) -> None:
        for ch in self._channels.values():
            ch.stop()
