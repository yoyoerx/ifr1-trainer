"""guide_extras.py - the parts of a 400/500 series unit's pages that keep data of their own.

`guide_pages.GuidePages` inherits :class:`GuideExtras`, so this is the same state machine and the same state. Section
numbers are the GNS 430 Pilot's Guide's (190-00140-00 Rev P). No I/O, stdlib only: what must outlive a flight is
handed over by the caller.
"""

from __future__ import annotations

from checklists import Checklists
from navmath import great_circle_nm
from facility_search import FacilitySearch
from fuel_planning import FuelPlanning
from scheduler import Scheduler
from startup import Startup
from stored_plans import Crossfill, StoredPlans
from user_waypoints import UserWaypoints

# Setup > Airspace Alarms (sec. 10.4; on the 530, part of its CDI/Alarms page): (key, the line on the 430, on the 530, the
# title of its window, first value). First values and wording are those of Figures 10-55 to 10-57.
ALARMS: tuple[tuple, ...] = (
    ("class_b", "Class B, CTA", "Class B, CTA", "CLASS B/CTA ALARM", True),
    ("class_c", "Class C, TMA", "Class C, TMA", "CLASS C/TMA ALARM", True),
    ("class_d", "Towers, Control Zones", "Towers, Control Zones", "TWR/CTL ZONE ALARM", True),
    ("restricted", "Restricted", "Restricted", "RESTRICTED ALARM", False),
    ("other", "MOAs & Other SUAs", "MOAs & Other Airspace", "MOA/OTHER ALARM", False),
)
ALARM_BUFFER_FT = 200


class GuideExtras(UserWaypoints, StoredPlans, Crossfill, FacilitySearch, Scheduler, FuelPlanning, Checklists, Startup):
    """Mixed into `guide_pages.GuidePages`."""

    def _extras_init(self) -> None:
        self._user_init()
        self._stored_init()
        self._xfill_init()
        self._search_init()
        self._sched_init()
        self._fuel_init()
        self._check_init()
        self._startup_init()
        self.alarm_on = {a[0]: a[4] for a in ALARMS}
        self.alarm_buffer_ft = ALARM_BUFFER_FT
        self.own_alt_ft: float | None = None     # set by the caller; None = alerts go by position alone
        self.wind: tuple[float, float] | None = None     # (true direction it comes from, kt), set by the caller, for the map
        self.waas_on = True                      # 530W: the SBAS Selection page
        self.aux_row = 0                         # the cursor on an open AUX page
        self.aux_list: int | None = None         # the row of its Off / On window
        self.aux_digits: list | None = None      # the altitude buffer being entered: [digits, position]

    # -- airspace alarms (sec. 10.4) ----------------------------------------------
    def alarm_rows(self) -> int:
        """Rows above the alarms on the page: the 530 has them under the CDI scale."""
        return 0 if self.aux_open == "Airspace Alarms" else 1

    def alarms_enabled(self, aw) -> bool:
        """Whether this airspace may give a message now: its line is on, and the airplane is between its limits, or
        within the altitude buffer of them. A prohibited area has no switch."""
        key = {"moa": "other"}.get(aw.alarm, aw.alarm)
        return (self.alarm_on[key] or aw.cls == "PROHIBITED") and \
            (self.own_alt_ft is None or aw.holds_altitude(self.own_alt_ft, self.alarm_buffer_ft))

    def alarms_quiet(self) -> bool:
        """"When an approach has been loaded into the active flight plan, airspace alert messages are disabled within
        30nm of the destination airport" (sec. 10.4); 31 on the 530W."""
        if not any(w.proc_kind == "approach" for w in self.fpl.waypoints):
            return False
        apt = self.db.airport(self._proc_airport or "")
        return apt is not None and great_circle_nm(self._pos, apt.pos) <= self.variant.terminal_nm

    def _sbas_event(self, pressed: tuple, outer: int, inner: int) -> None:
        """AUX > Setup 2 > SBAS Selection of the 530W: WAAS on or off (500W guide p. 194)."""
        if self.aux_list is None:
            if set(pressed) & {"CLR", "KNOB"}:
                self.aux_open = ""
            elif inner or "ENT" in pressed:
                self.aux_list = int(self.waas_on)
            return
        self.aux_list = max(0, min(1, self.aux_list + outer + inner))
        if "ENT" in pressed:
            self.waas_on = bool(self.aux_list)
        if set(pressed) & {"ENT", "CLR", "KNOB"}:
            self.aux_list = None

    def _alarms_event(self, pressed: tuple, outer: int, inner: int) -> None:
        """The cursor on the alarm lines: the small knob opens a line's window, or changes a digit of the buffer."""
        first = self.alarm_rows()
        if self.aux_list is not None:
            self.aux_list = max(0, min(1, self.aux_list + outer + inner))
            if "ENT" in pressed:
                self.alarm_on[ALARMS[self.aux_row - first][0]] = bool(self.aux_list)
            if set(pressed) & {"ENT", "CLR", "KNOB"}:
                self.aux_list = None
            return
        if self.aux_digits is not None:
            digits, at = self.aux_digits
            self.aux_digits[1] = max(0, min(3, at + outer))
            if inner and not outer:
                digits[at] = (digits[at] + inner) % 10
            if "ENT" in pressed:
                self.alarm_buffer_ft = int("".join(map(str, digits)))
            if set(pressed) & {"ENT", "CLR", "KNOB"}:
                self.aux_digits = None
            return
        if set(pressed) & {"CLR", "ENT", "KNOB"}:
            self.aux_open = ""
        elif outer:
            self.aux_row = max(0, min(first + len(ALARMS), self.aux_row + outer))
        elif inner and self.aux_row < first:
            self._cycle_cdi_alarm(inner)
        elif inner and self.aux_row == first + len(ALARMS):
            self.aux_digits = [[int(c) for c in f"{self.alarm_buffer_ft:04d}"], 1]
        elif inner:
            self.aux_list = int(self.alarm_on[ALARMS[self.aux_row - first][0]])


__all__ = ["ALARMS", "ALARM_BUFFER_FT", "GuideExtras"]
