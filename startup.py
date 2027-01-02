"""startup.py - a GNS unit's power, and what it shows from switching on to its first position.

GNS 430 Pilot's Guide sec. 1.3 (190-00140-00 Rev P), the same in the 530's (190-00181-00 Rev H): the unit type and software
pages come and go, the Database Versions page waits for ENT, and so does the Instrument Panel Self-test page, during which
the unit sends test values to the instruments. Then the Satellite Status page until there is a position, and the Map page.
Switching off erases the active flight plan; the stored plans and the settings stay. `guide_extras.GuideExtras` inherits
:class:`Startup`. No I/O.

The guide gives no seconds for the first two pages and "1 to 2 minutes" for the position; the trainer's are shorter.
"""

from __future__ import annotations

TYPE_S, SOFTWARE_S = 5.0, 3.0
ACQUIRE_S = 45.0                       # from switching on to a position
SELFTEST_PLACES = ("cap", "fob", "ff", "full", "lists", "ok")
# what the instruments show meanwhile (magnetic)
TEST_DTK, TEST_BRG, TEST_DIS_NM = 149.5, 135.0, 10.0


class Startup:
    def _startup_init(self) -> None:
        self.power_on = True                     # a flight begins in the air, with everything running
        self.start_page = ""                     # "type" | "software" | "database" | "selftest" | "" = started
        self.start_s = ACQUIRE_S                 # time since it was switched on
        self.start_sel = SELFTEST_PLACES.index("ok")
        self._lost = False                       # the signals are lost, see `set_no_fix`
        self._start_lists = False                # "Go To Chklist?" was taken

    @property
    def awake(self) -> bool:
        """On, and past the startup pages."""
        return self.power_on and not self.start_page

    @property
    def acquiring(self) -> bool:
        return self.start_s < ACQUIRE_S

    @property
    def no_fix(self) -> bool:
        """No position: no satellites received, not found yet, or no power."""
        return self._lost or self.acquiring or not self.power_on

    @property
    def navigating(self) -> bool:
        """What it sends to the instruments and the autopilot is guidance."""
        return self.awake and not self.no_fix

    def set_power(self, on: bool) -> None:
        """Called every loop. Off erases the plan; on again begins with the startup pages."""
        if on == self.power_on:
            return
        self.power_on = on
        if on:
            self.begin_startup()
            return
        self.start_page = ""
        self._close_windows()
        self._guide_page_changed()
        self._delete_plan()
        self.load_flight_plan([])
        self.obs_active, self.cdi_source = False, "GPS"
        self.messages.clear()

    def begin_startup(self) -> None:
        self.start_page, self.start_s, self.start_sel = "type", 0.0, SELFTEST_PLACES.index("ok")
        self.fuel_edit, self._start_lists = None, False

    def _step_startup(self, dt: float | None) -> None:
        if not self.power_on or not dt:
            return
        waited = self.acquiring
        self.start_s = min(ACQUIRE_S, self.start_s + dt)
        if self.start_page == "type" and self.start_s >= TYPE_S:
            self.start_page = "software"
        if self.start_page == "software" and self.start_s >= TYPE_S + SOFTWARE_S:
            self.start_page = "database"
        # "After the unit acquires satellites and computes a position, the Map Page appears automatically"
        if waited and self.navigating and self.cursor.page_name == "Satellite Status" and not self.window_open:
            self.cursor.go_to("NAV", "Map")

    def _startup_event(self, pressed: tuple, outer: int, inner: int) -> None:
        if self.start_page == "database":
            if "ENT" in pressed:
                self.start_page = "selftest"
            return
        if self.start_page != "selftest":
            return
        at = SELFTEST_PLACES[self.start_sel]
        if self.fuel_edit is not None:
            if self._fuel_number(at, pressed, outer, inner):
                self.start_sel += 1
        elif "ENT" in pressed:
            if at == "ok":
                self._started()
            elif at == "lists":
                self._started()
                self.cursor.go_to("AUX", "Utility")
                self.cursor.cursor_on = True
                self.open_aux("Checklists")
                self._start_lists = True
            else:
                if at == "full":
                    self.fuel_fob = self.fuel_cap
                self.start_sel += 1
        elif outer:
            self.start_sel = max(0, min(len(SELFTEST_PLACES) - 1, self.start_sel + outer))
        elif inner and at in ("cap", "fob", "ff"):
            self._fuel_begin(at, inner)

    def _started(self) -> None:
        self.start_page, self._start_lists = "", False
        self.cursor.go_to("NAV", "Satellite Status" if self.no_fix else "Map")

    def _left_checklists(self) -> None:
        """"Press the small right knob again to return to normal operation on the Satellite Status Page or the Map Page." """
        if self._start_lists:
            self._started()


__all__ = ["ACQUIRE_S", "SELFTEST_PLACES", "SOFTWARE_S", "TYPE_S", "TEST_BRG", "TEST_DIS_NM", "TEST_DTK", "Startup"]
