"""Two fuel tanks, a selector and a burn rate, for the N7153W panel. Pure: no I/O, no clock.

Figures from the Cherokee C owner's handbook for the PA-28-180: two 25-gallon tanks, 10 gal/hr at 75% power and 7.2 at 55%.
Without a power figure (an X-Plane feed), climbs and descents take the factors the BeyondATC planner uses (``batc/route.py``). The engine stops when the
tank in use is dry, and runs again a few seconds after there is fuel.
"""
from __future__ import annotations

TANK_GAL = 25.0
CRUISE_GPH = 10.0
LB_PER_GAL = 6.0                       # avgas
_CLIMB, _DESCENT, _IDLE = 1.35, 0.6, 0.15
_FULL_RATE_FPM = 500.0                 # climbing or descending this fast takes the whole factor
_ECONOMY = 0.72                        # 7.2 gal/hr for 10, at 55% power
_IDLE_BELOW_KT = 30.0                  # taxiing, or stopped with the engine running
_PRESS_PSI = 4.0
REFILL_S = 5.0                         # the empty fuel line fills first; "up to ten seconds" in a later handbook


def burn_factor(ias_kt: float, vs_fpm: float, power: float | None = None) -> float:
    """Fuel flow as a multiple of the cruise figure. ``power`` is the share of full rated power, if it is known."""
    if ias_kt < _IDLE_BELOW_KT:
        return _IDLE
    if power is not None:
        if power < .55:
            return _IDLE + (_ECONOMY - _IDLE) * max(0.0, power) / .55
        return 1.0 + (1.0 - _ECONOMY) * (power - .75) / .20
    f = max(-1.0, min(1.0, vs_fpm / _FULL_RATE_FPM))
    return 1.0 + f * (_CLIMB - 1.0 if f > 0 else 1.0 - _DESCENT)


class Fuel:
    def __init__(self, cruise_gph: float = CRUISE_GPH):
        self.cruise_gph = cruise_gph if cruise_gph > 0 else CRUISE_GPH
        self.gal = {"l": TANK_GAL, "r": TANK_GAL}
        self.tank = "l"
        self.gph = self.cruise_gph     # right now
        self.running = True
        self._flowing_s = 0.0

    def select(self, tank: str) -> None:
        self.tank = tank

    def add(self, tank: str, gal: float) -> None:
        self.gal[tank] = max(0.0, min(TANK_GAL, self.gal[tank] + gal))

    def burn(self, hours: float, ias_kt: float, vs_fpm: float, power: float | None = None) -> None:
        self.gph = self.cruise_gph * burn_factor(ias_kt, vs_fpm, power) if self.running else 0.0
        self.add(self.tank, -self.gph * hours)
        if self.empty:
            self.running, self._flowing_s = False, 0.0
        elif not self.running:
            self._flowing_s += hours * 3600.0
            self.running = self._flowing_s >= REFILL_S

    @property
    def empty(self) -> bool:
        """The tank in use has run dry."""
        return self.gal[self.tank] <= 0.0

    @property
    def press_psi(self) -> float:
        return 0.0 if self.empty else _PRESS_PSI
