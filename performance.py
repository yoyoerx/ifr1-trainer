"""Power, drag and propeller speed of a Cherokee 180, for the N7153W panel. Pure: no I/O, no clock.

It ties the speed, the vertical speed and the tachometer together (FINDINGS F118): thrust not used by drag either climbs
the airplane or speeds it up. The coefficients are fitted to the charts of Piper's handbooks for the PA-28-180 at 2400 lb
(FINDINGS F119): cruise rpm and true airspeed by density altitude, top speed and climb.
"""
from __future__ import annotations

import math

VY_IAS_KT = 74.0                       # 85 mph
MAX_TAS_KT = 140.0                     # a faster airplane on this panel does not get this model
REDLINE_RPM = 2700.0
_KT = 6076.115 / 3600.0
_G = 32.174
_RHO0 = 0.0023769
_LB, _S = 2400.0, 160.0
_CD0, _K = 0.0321, 0.0806              # drag coefficient = CD0 + K * lift coefficient squared
_D = 76.0 / 12.0                       # propeller, ft
_CT0, _CT1 = 0.0911, 0.0777            # thrust coefficient = CT0 - CT1 * J^2, J = V / (n D)
_CP0, _CP1 = 0.0565, 0.0203            # power coefficient, the same way
_WORK = 180.0 * 550.0 / 45.0           # ft-lb each turn of the propeller at full throttle, sea level
_LAPSE = 0.073                         # full throttle loses this much more than the air does
_IDLE_J = 1.15                         # closed throttle: the airflow keeps the propeller near zero thrust
_IDLE_RPM = 700.0
_POWER_HIGH = 0.025                    # these coefficients read this much above the charts' percent power in cruise
_LIFT_PER_DEG, _CRUISE_IAS_KT = 0.0733, 105.0


def _q(tas_kt: float, sigma: float) -> float:
    return 0.5 * _RHO0 * sigma * (max(tas_kt, 30.0) * _KT) ** 2


def drag_lb(tas_kt: float, sigma: float, bank_deg: float = 0.0) -> float:
    q, lift = _q(tas_kt, sigma), _LB / math.cos(math.radians(bank_deg))
    return q * _S * _CD0 + _K * lift * lift / (q * _S)


def _thrust(rpm: float, tas_kt: float, sigma: float) -> float:
    n, v = rpm / 60.0, max(tas_kt, 30.0) * _KT
    return _RHO0 * sigma * _D ** 2 * (_CT0 * (n * _D) ** 2 - _CT1 * v * v)


def full_throttle_rpm(tas_kt: float, sigma: float) -> float:
    v = max(tas_kt, 30.0) * _KT
    work = _WORK * max(0.0, sigma - _LAPSE * (1.0 - sigma))
    n2 = (work / (_RHO0 * sigma * _D ** 5) + _CP1 * (v / _D) ** 2) / _CP0
    return min(REDLINE_RPM, 60.0 * math.sqrt(n2))


def idle_rpm(tas_kt: float) -> float:
    return max(_IDLE_RPM, 60.0 * tas_kt * _KT / (_IDLE_J * _D))


def accel_limits(tas_kt: float, sigma: float, vs_fpm: float, bank_deg: float = 0.0) -> tuple[float, float]:
    """The speed change (kt/s) at idle and at full throttle, while climbing at ``vs_fpm``."""
    v = max(tas_kt, 30.0) * _KT
    used = drag_lb(tas_kt, sigma, bank_deg) + _LB * vs_fpm / 60.0 / v
    return tuple((_thrust(rpm, tas_kt, sigma) - used) * _G / _LB / _KT
                 for rpm in (idle_rpm(tas_kt), full_throttle_rpm(tas_kt, sigma)))


def climb_at_full_throttle(tas_kt: float, sigma: float, bank_deg: float = 0.0) -> float:
    """The climb (fpm) that full throttle holds without losing speed."""
    spare = _thrust(full_throttle_rpm(tas_kt, sigma), tas_kt, sigma) - drag_lb(tas_kt, sigma, bank_deg)
    return spare / _LB * max(tas_kt, 30.0) * _KT * 60.0


def rpm(tas_kt: float, sigma: float, vs_fpm: float, accel_kt_s: float = 0.0, bank_deg: float = 0.0) -> float:
    """What the tachometer reads for this speed, climb and speed change."""
    v = max(tas_kt, 30.0) * _KT
    need = drag_lb(tas_kt, sigma, bank_deg) + _LB * (vs_fpm / 60.0 / v + accel_kt_s * _KT / _G)
    n2 = (need / (_RHO0 * sigma * _D ** 2) + _CT1 * v * v) / (_CT0 * _D ** 2)
    return max(idle_rpm(tas_kt), min(full_throttle_rpm(tas_kt, sigma), 60.0 * math.sqrt(max(0.0, n2))))


def power(rpm_: float, tas_kt: float, sigma: float) -> float:
    """The share of the rated 180 hp the propeller takes at this speed, 0 to 1."""
    n, v = rpm_ / 60.0, max(tas_kt, 30.0) * _KT
    hp = (_CP0 - _CP1 * (v / (n * _D)) ** 2) * _RHO0 * sigma * n ** 3 * _D ** 5 / 550.0
    return max(0.0, min(1.0, hp / 180.0 - _POWER_HIGH))


def pitch_from_speed(ias_kt: float) -> float:
    """Nose-up degrees beyond the climb angle: 0 at cruise, more the slower it flies."""
    lift = lambda ias: _LB / (_q(ias, 1.0) * _S)
    return min(12.0, (lift(ias_kt) - lift(_CRUISE_IAS_KT)) / _LIFT_PER_DEG)
