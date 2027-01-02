"""fuel_planning.py - AUX > Flight Planning > Fuel Planning: fuel for the plan, one leg, or between two waypoints.

GNS 430 Pilot's Guide sec. 10.2 (190-00140-00 Rev P), the same in the 530's (190-00181-00 Rev H). The unit has no fuel
sensors, as in N7153W: it knows what the pilot enters here or on the self-test page, and takes the entered flow off the fuel
on board as time goes by. `guide_extras.GuideExtras` inherits :class:`FuelPlanning`. No I/O.
"""

from __future__ import annotations

from navmath import great_circle_nm

# the six results, in the order of the Select Field Type window
FUEL_TYPES: tuple[tuple[str, str], ...] = (
    ("EFF", "Efficiency"), ("ENDUR", "Endurance"), ("LFOB", "Landing FOB"), ("LRES", "Landing Reserve"),
    ("REQ", "Fuel Required"), ("RNG", "Range"))
FUEL_FIELDS = ("REQ", "LFOB", "LRES", "EFF", "RNG", "ENDUR")
_DIGITS = {"cap": 5, "fob": 5, "ff": 4, "gs": 3}       # the flow's last digit is a tenth


class FuelPlanning:
    def _fuel_init(self) -> None:
        self.fuel_cap = self.fuel_fob = self.fuel_ff = 0.0     # gallons, and gallons an hour
        self.fuel_gs: float | None = None        # entered here; None = the speed now
        self.fuel_by_plan = True                 # "FPL" or "POINT TO POINT"
        self.fuel_from = self.fuel_to = None     # database entries; no "from" = the present position
        self.fuel_plan, self.fuel_leg = 0, 0     # 0 = the active plan; 0 = all of it, else the leg to that waypoint
        self.fuel_fields = list(FUEL_FIELDS)
        self._fuel_start()

    def _fuel_start(self) -> None:
        self.fuel_sel = 0                        # the cursor, in `fuel_places`
        self.fuel_edit: list | None = None       # a number being entered: [digits, position]
        self.fuel_ident = None                   # a waypoint being entered: the identifier buffer
        self.fuel_change: int | None = None      # Change Fields?: the result under the cursor
        self.aux_list = None

    def burn_fuel(self, dt: float | None) -> None:
        if dt and self.fuel_fob and self.fuel_ff:
            self.fuel_fob = max(0.0, self.fuel_fob - self.fuel_ff * dt / 3600.0)

    # -- entering a number: also on the self-test page -----------------------------------
    def fuel_digits(self, name: str) -> list[int]:
        v = self.fuel_speed() if name == "gs" else getattr(self, f"fuel_{name}")
        n = _DIGITS[name]
        return [int(c) for c in f"{min(10 ** n - 1, round(v * (10 if name == 'ff' else 1))):0{n}d}"]

    def set_fuel(self, name: str, digits: list[int]) -> None:
        v = float("".join(map(str, digits)))
        setattr(self, f"fuel_{name}", v / 10.0 if name == "ff" else v)

    def _fuel_number(self, name: str, pressed: tuple, outer: int, inner: int) -> bool:
        """The knobs and ENT while a number is entered. True = it was accepted."""
        e = self.fuel_edit
        if "ENT" in pressed:
            self.set_fuel(name, e[0])
            self.fuel_edit = None
            return True
        if set(pressed) & {"CLR", "KNOB"}:
            self.fuel_edit = None
            return False
        e[1] = max(0, min(len(e[0]) - 1, e[1] + outer))
        e[0][e[1]] = (e[0][e[1]] + inner) % 10
        return False

    def _fuel_begin(self, name: str, inner: int) -> None:
        digits = self.fuel_digits(name)
        digits[0] = (digits[0] + inner) % 10
        self.fuel_edit = [digits, 0]

    # -- the page ------------------------------------------------------------------------
    def fuel_places(self) -> tuple[str, ...]:
        return (("plan", "leg") if self.fuel_by_plan else ("from", "to")) + ("fob", "ff", "gs")

    def _fuel_event(self, pressed: tuple, outer: int, inner: int) -> None:
        if self.fuel_change is not None:
            self._fuel_change_event(pressed, outer, inner)
            return
        places = self.fuel_places()
        at = places[self.fuel_sel]
        if self.fuel_edit is not None:
            if self._fuel_number(at, pressed, outer, inner):
                self._fuel_move(1)
        elif self.fuel_ident is not None:
            self._fuel_spell(at, pressed, outer, inner)
        elif set(pressed) & {"KNOB", "CLR"}:
            if "CLR" in pressed and at == "gs" and self.fuel_gs is not None:
                self.fuel_gs = None                         # the speed now again
            else:
                self.aux_open = ""
        elif "ENT" in pressed:
            self._fuel_move(1)
        elif outer:
            self._fuel_move(outer)
        elif not inner:
            return
        elif at == "plan":
            self.fuel_plan, self.fuel_leg = max(0, min(len(self.fpl_catalog), self.fuel_plan + inner)), 0
        elif at == "leg":
            self.fuel_leg = max(0, min(len(self.fuel_waypoints()) - 1, self.fuel_leg + inner))
        elif at in ("from", "to"):
            self.fuel_ident = self._entry_class.seeded("")
            self._spell(self.fuel_ident, inner)
        else:
            self._fuel_begin(at, inner)

    def _fuel_move(self, step: int) -> None:
        self.fuel_sel = max(0, min(len(self.fuel_places()) - 1, self.fuel_sel + step))

    def _fuel_spell(self, at: str, pressed: tuple, outer: int, inner: int) -> None:
        buf = self.fuel_ident
        if "ENT" in pressed:
            ent = self._resolve(buf.ident(), self._pos)
            if ent is None and buf.ident():
                return                                      # no such waypoint: stay in the field
            setattr(self, f"fuel_{at}", ent)
            self.fuel_ident = None
            self._fuel_move(1)
        elif set(pressed) & {"CLR", "KNOB"}:
            self.fuel_ident = None
        else:
            buf.move_cursor(outer)
            self._spell(buf, inner)

    def _fuel_change_event(self, pressed: tuple, outer: int, inner: int) -> None:
        """Change Fields?: the large knob goes to a result, the small one opens the list of what it can show."""
        if self.aux_list is not None:
            self.aux_list = max(0, min(len(FUEL_TYPES) - 1, self.aux_list + outer + inner))
            if "ENT" in pressed:
                self.fuel_fields[self.fuel_change] = FUEL_TYPES[self.aux_list][0]
            if set(pressed) & {"ENT", "CLR", "KNOB"}:
                self.aux_list = None
        elif set(pressed) & {"ENT", "CLR", "KNOB"}:
            self.fuel_change = None
        elif inner:
            self.aux_list = [n for n, _ in FUEL_TYPES].index(self.fuel_fields[self.fuel_change])
        else:
            self.fuel_change = max(0, min(len(self.fuel_fields) - 1, self.fuel_change + outer))

    def _fuel_menu(self) -> None:
        self.fuel_edit = self.fuel_ident = self.fuel_change = None
        # on the 530 only with a fuel computer for two engines (530 guide p. 10-4)
        self._open_menu(["Point to Point?" if self.fuel_by_plan else "Flight Plan?", "Change Fields?", "Restore Defaults?"],
                        [1] if self.variant.full_menus else [])

    def _fuel_menu_apply(self, choice: str) -> None:
        if choice == "Change Fields?":
            self.fuel_change = 0
        elif choice == "Restore Defaults?":
            self.fuel_fields, self.fuel_gs = list(FUEL_FIELDS), None
        else:
            self.fuel_by_plan, self.fuel_sel = choice.startswith("Flight"), 0

    # -- the figures ---------------------------------------------------------------------
    def fuel_speed(self) -> float:
        return self._gs if self.fuel_gs is None else self.fuel_gs

    def fuel_waypoints(self) -> list:
        """The waypoints of the chosen plan."""
        plan = self.fpl if self.fuel_plan == 0 else self.fpl_catalog[self.fuel_plan - 1]
        return list(plan.waypoints) if plan is not None else []

    def fuel_trip(self) -> tuple[str, str, float | None]:
        """From, to, and the distance between them."""
        if not self.fuel_by_plan:
            a, b = self.fuel_from, self.fuel_to
            start = a.pos if a is not None else self._pos
            dist = great_circle_nm(start, b.pos) if b is not None and start is not None else None
            return a.ident if a is not None else "P.POS", b.ident if b is not None else "", dist
        wps = self.fuel_waypoints()
        if len(wps) < 2:
            if self.fuel_plan == 0 and self.dto is not None and self._pos is not None:
                return "P.POS", self.dto.target.ident, great_circle_nm(self._pos, self.dto.target.pos)
            return wps[0].ident if wps else "", "", None
        i = self.fuel_leg if self.fuel_leg < len(wps) else 0       # the plan may have been changed since
        if i:
            return wps[i - 1].ident, wps[i].ident, self._leg_nm(wps[i - 1], wps[i])
        return wps[0].ident, wps[-1].ident, sum(self._leg_nm(a, b) for a, b in zip(wps, wps[1:]))

    def fuel_results(self) -> dict[str, float]:
        """Gallons, nm per gallon, nm and hours; zero while something they need is missing."""
        fob, ff, gs, dist = self.fuel_fob, self.fuel_ff, self.fuel_speed(), self.fuel_trip()[2] or 0.0
        eff = gs / ff if ff else 0.0
        req = dist / eff if eff else 0.0
        left = max(0.0, fob - req)
        return {"REQ": req, "LFOB": left, "LRES": left / ff if ff else 0.0,
                "EFF": eff, "RNG": fob * eff, "ENDUR": fob / ff if ff else 0.0}

    # -- kept between runs ------------------------------------------------------------
    def fuel_store(self) -> dict:
        return {"cap": self.fuel_cap, "fob": round(self.fuel_fob, 1), "ff": self.fuel_ff, "fields": list(self.fuel_fields)}

    def set_fuel_store(self, d: dict) -> None:
        for k in ("cap", "fob", "ff"):
            v = d.get(k)
            if isinstance(v, (int, float)) and not isinstance(v, bool) and 0 <= v < 1e5:
                setattr(self, f"fuel_{k}", float(v))
        f = d.get("fields")
        if isinstance(f, list) and len(f) == len(FUEL_FIELDS) and set(f) <= set(FUEL_FIELDS):
            self.fuel_fields = f


__all__ = ["FUEL_TYPES", "FUEL_FIELDS", "FuelPlanning"]
