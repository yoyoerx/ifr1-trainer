"""stored_plans.py - editing the plans in the Flight Plan Catalog, and crossfill between two units.

GNS 430 Pilot's Guide sec. 5.1 (stored plans, their comment line) and 10.2 (crossfill). `guide_extras.GuideExtras`
inherits both mixins, so this is part of the one state machine. No I/O.
"""

from __future__ import annotations

COMMENT_CELLS = 16
PLAN_MAX = 31                        # "does not allow more than 31 waypoints per flight plan" (sec. 14)
_COMMENT_CHARS = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789/-."

# what a crossfill can send: (key, the words on the page)
TRANSFERS = (("active", "Active Flight Plan"), ("plan", "Flight Plan"), ("users", "User Waypoints (all)"),
             ("user", "User Waypoint"))
XFILL_ROWS = ("method", "transfer", "detail", "side", "act")


def auto_comment(waypoints) -> str:
    """"By default ... the comment shows the first and last waypoints in the flight plan" (sec. 5.1)."""
    return f"{waypoints[0].ident}/{waypoints[-1].ident}" if waypoints else ""


class StoredPlans:
    """The page of one stored plan: ENT on it in the catalog, or Create New Flight Plan?."""

    def _stored_init(self) -> None:
        # {"slot", "row": -1 = the comment line, "buf": identifier being entered, "text": [characters, position] of the comment}
        self.stored: dict | None = None

    def stored_plan(self):
        """The plan on the page. An empty place holds a plan with no waypoints while its page is up."""
        return self.fpl_catalog[self.stored["slot"]]

    def open_stored(self, slot: int) -> None:
        if self.fpl_catalog[slot] is None:
            self.fpl_catalog[slot] = type(self.fpl)()
        self.cat_sel = slot
        self.stored = {"slot": slot, "row": 0, "buf": None, "text": None}
        self.cursor.cursor_on = True

    def close_stored(self) -> None:
        if self.stored is None:
            return
        if not self.stored_plan().waypoints:
            self.fpl_catalog[self.stored["slot"]] = None
        self.stored = None

    def create_plan(self) -> None:
        slot = next((i for i, p in enumerate(self.fpl_catalog) if p is None), None)
        if slot is None:
            self.messages.append("FLIGHT PLAN CATALOG FULL")
        else:
            self.open_stored(slot)

    def _stored_changed(self, before: str) -> None:
        plan = self.stored_plan()
        if plan.comment in ("", before):                   # still the unit's own words
            plan.comment = auto_comment(plan.waypoints)

    def _stored_insert(self, ident: str) -> None:
        st, plan = self.stored, self.stored_plan()
        if len(plan.waypoints) >= PLAN_MAX:
            self.messages.append("FPL is full - remove unnecessary waypoints")
            return
        row = st["row"]
        near = plan.waypoints[max(0, min(row, len(plan.waypoints)) - 1)].pos if plan.waypoints else self._pos
        entry = self._resolve(ident, near)
        if entry is None:
            self.messages.append(f"NO WAYPOINT: {ident}")
            return
        before = auto_comment(plan.waypoints)
        plan.waypoints.insert(row, self._plan_waypoint_class.from_entry(entry))
        st["row"] = row + 1
        self._stored_changed(before)

    def stored_remove(self, row: int) -> None:
        """A waypoint out of the plan on the page; one of a procedure takes the whole procedure, as in the active plan."""
        plan = self.stored_plan()
        if not 0 <= row < len(plan.waypoints):
            return
        before, kind = auto_comment(plan.waypoints), plan.waypoints[row].proc_kind
        plan.waypoints[:] = [w for i, w in enumerate(plan.waypoints) if (w.proc_kind != kind if kind else i != row)]
        self.stored["row"] = min(row, len(plan.waypoints))
        self._stored_changed(before)

    def _stored_event(self, pressed: tuple, outer: int, inner: int) -> None:
        st, plan = self.stored, self.stored_plan()
        if st["text"] is not None:
            chars, at = st["text"]
            at = st["text"][1] = max(0, min(COMMENT_CELLS - 1, at + outer))
            if inner:
                chars[at] = _COMMENT_CHARS[(max(0, _COMMENT_CHARS.find(chars[at])) + inner) % len(_COMMENT_CHARS)]
            if "ENT" in pressed:
                self.catalog_set_comment(st["slot"], "".join(chars))
                if not plan.comment:
                    plan.comment = auto_comment(plan.waypoints)
            if set(pressed) & {"ENT", "CLR", "KNOB"}:
                st["text"] = None
        elif st["buf"] is not None:
            if "ENT" in pressed:
                ident, st["buf"] = st["buf"].ident(), None
                if ident:
                    self._stored_insert(ident)
            elif set(pressed) & {"CLR", "KNOB"}:
                st["buf"] = None
            else:
                st["buf"].move_cursor(outer)
                self._spell(st["buf"], inner)
        elif "KNOB" in pressed:                            # "press the small right knob to return to the Flight Plan Catalog"
            self.close_stored()
        elif "MNU" in pressed:
            self._guide_menu("Flight Plan Catalog")
        elif "CLR" in pressed:
            if 0 <= st["row"] < len(plan.waypoints):
                self._remove_confirm = {"kind": "stored_wp", "row": st["row"]}
        elif "ENT" in pressed:
            if st["row"] < 0:
                self._comment_start()
            else:
                st["buf"] = self._entry_class.seeded("")
        elif outer:
            st["row"] = max(-1 if plan.waypoints else 0, min(len(plan.waypoints), st["row"] + outer))
        elif inner and st["row"] < 0:
            self._comment_start()
            self._stored_event((), 0, inner)
        elif inner:
            st["buf"] = self._entry_class.seeded("")
            self._spell(st["buf"], inner)

    def _comment_start(self) -> None:
        self.stored["text"] = [list(self.stored_plan().comment.upper()[:COMMENT_CELLS].ljust(COMMENT_CELLS)), 0]


class Crossfill:
    """AUX > Flight Planning > Crossfill, on a unit that has a ``partner``."""

    def _xfill_init(self) -> None:
        self.partner = None                                # the other unit, set by the caller
        self.xfill_auto = False                            # METHOD: Manual as delivered (a guess; the guide does not say)
        self.xfill = self._blank_xfill()
        self._xfill_seen = None                            # the plan and direct-to both units last had together
        self._xfill_return: tuple | None = None

    @staticmethod
    def _blank_xfill() -> dict:
        return {"row": 0, "list": None, "kind": 0, "slot": 0, "ident": "", "buf": None, "to": True, "done": False}

    def open_crossfill(self, kind: str = "active", *, slot: int = 0, ident: str = "") -> None:
        """From a page's menu, with what that page shows already chosen."""
        self._xfill_return = (self.cursor.group, self.cursor.page)
        self.cursor.go_to("AUX", "Flight Planning")
        self.cursor.cursor_on = True
        self.aux_open = "Crossfill"
        self.xfill = {**self._blank_xfill(), "kind": [k for k, _ in TRANSFERS].index(kind), "slot": slot, "ident": ident}

    def _close_crossfill(self) -> None:
        self.aux_open = ""
        if self._xfill_return is not None:
            self.cursor.group, self.cursor.page = self._xfill_return
            self._xfill_return, self.cursor.cursor_on = None, False

    def xfill_rows(self) -> list[str]:
        has_detail = TRANSFERS[self.xfill["kind"]][0] in ("plan", "user")
        return [r for r in XFILL_ROWS if r != "detail" or has_detail]

    def xfill_options(self) -> tuple[str, list[str], int]:
        """The window for the field under the cursor: title, options, the one now set."""
        x = self.xfill
        row = self.xfill_rows()[x["row"]]
        if row == "method":
            return "METHOD", ["Auto", "Manual"], 0 if self.xfill_auto else 1
        if row == "transfer":
            return "TRANSFER", [t for _, t in TRANSFERS], x["kind"]
        return "TRANSFER", ["From", "To"], int(x["to"])

    def _xfill_event(self, pressed: tuple, outer: int, inner: int) -> None:
        x, rows = self.xfill, self.xfill_rows()
        row = rows[x["row"]]
        source = self if x["to"] else self.partner
        if x["list"] is not None:
            options = self.xfill_options()[1]
            x["list"] = max(0, min(len(options) - 1, x["list"] + outer + inner))
            if "ENT" in pressed:
                if row == "method":
                    self.xfill_auto = x["list"] == 0
                    self._xfill_seen = self._xfill_key()   # from the next change on
                elif row == "transfer":
                    x["kind"] = x["list"]
                else:
                    x["to"] = bool(x["list"])
                x["row"] += 1
            if set(pressed) & {"ENT", "CLR", "KNOB"}:
                x["list"] = None
            return
        if x["buf"] is not None:
            if "ENT" in pressed:
                x["ident"], x["buf"] = x["buf"].ident(), None
                x["row"] += 1
            elif set(pressed) & {"CLR", "KNOB"}:
                x["buf"] = None
            else:
                x["buf"].move_cursor(outer)
                self._xfill_spell(source, inner)
            return
        if set(pressed) & {"CLR", "KNOB"}:
            self._close_crossfill()
        elif "ENT" in pressed:
            if row == "act":
                x["done"] = self.xfill_send()
            else:
                x["row"] += 1
        elif outer:
            x["row"], x["done"] = max(0, min(len(rows) - 1, x["row"] + outer)), False
        elif inner and row == "detail":
            if TRANSFERS[x["kind"]][0] == "plan":
                x["slot"] = max(0, min(len(self.fpl_catalog) - 1, x["slot"] + inner))
            else:
                x["buf"] = self._entry_class.seeded("")
                self._xfill_spell(source, inner)
        elif inner and row != "act":
            x["list"] = self.xfill_options()[2]

    def _xfill_spell(self, source, inner: int) -> None:
        """The names of the sending unit's own waypoints only."""
        buf = self.xfill["buf"]
        if inner:
            buf.scroll_char(inner)
            typed = "".join(buf.chars[:buf.cursor + 1]).rstrip()
            full = next((n for n in source.user_wpts if typed and n.startswith(typed)), typed)
            buf.chars[:] = list(full[:len(buf.chars)].ljust(len(buf.chars)))

    def xfill_send(self) -> bool:
        """Initiate Transfer?. False when there is nothing to send."""
        x = self.xfill
        src, dst = (self, self.partner) if x["to"] else (self.partner, self)
        kind = TRANSFERS[x["kind"]][0]
        if kind == "active":
            return src.crossfill(dst)
        if kind == "plan":
            plan = src.fpl_catalog[x["slot"]]
            if plan is None:
                return False
            dst.fpl_catalog[x["slot"]] = type(plan)(list(plan.waypoints), 1, comment=plan.comment)
            src._send_users(dst, plan.waypoints)
            return True
        names = list(src.user_wpts) if kind == "users" else [x["ident"]] if x["ident"] in src.user_wpts else []
        for n in names:
            dst.user_put(n, src.user_wpts[n].pos)
        return bool(names)

    def _send_users(self, dst, waypoints) -> None:
        """A plan takes its user waypoints along, where the other unit has none of that name."""
        for w in waypoints:
            if w.kind == "user" and w.ident not in dst.user_wpts:
                dst.user_put(w.ident, w.pos)

    # -- automatic operation: "a change in the active flight plan of one unit is also seen in the other" ----------------
    def _xfill_key(self) -> tuple:
        d = self.dto
        return tuple(self.fpl.waypoints), (d.target.ident, d.target.pos, d.course) if d is not None else None

    def _xfill_auto_send(self) -> None:
        if self.partner is None or not self.xfill_auto:
            return
        key = self._xfill_key()
        if key == self._xfill_seen:
            return
        self._xfill_seen = key
        if self.partner._xfill_key() != key:
            self.crossfill(self.partner, empty=True)
        self.partner._xfill_seen = key


__all__ = ["COMMENT_CELLS", "PLAN_MAX", "TRANSFERS", "StoredPlans", "Crossfill", "auto_comment"]
