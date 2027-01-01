"""user_waypoints.py - the pilot's own waypoints on a 400/500 series unit (GNS 430 Pilot's Guide sec. 7.11, 8.6).

`guide_extras.GuideExtras` inherits :class:`UserWaypoints`, so this is part of the one state machine. No I/O: `main` loads
and saves them (`user_store` / `set_user_store`). A position is worked out from a reference waypoint, a magnetic radial and
a distance, or typed in; only the position is kept, as the guide says of the second reference.
"""

from __future__ import annotations

from dataclasses import dataclass, replace

from navdata.model import Point
from navmath import destination, great_circle_nm, initial_bearing, norm360

USER_MAX = 1000                      # "up to 1,000 user-defined waypoints"
USER_NAME_CELLS = 5
PPOS = "P.POS"
USER_FIELDS = ("name", "ref", "rad", "dis", "ref2", "pos", "act")
_MAX_DIS = 9999


@dataclass(frozen=True, slots=True)
class UserWaypoint:
    ident: str
    pos: Point
    name: str = ""
    region: str = ""


def position_digits(p: Point) -> list[str]:
    """The position field as its characters: N 38 53.10 / W 077 02.25 -> ``N3853.10W07702.25`` without the points."""
    out = []
    for v, pos, neg, width in ((p.lat, "N", "S", 2), (p.lon, "E", "W", 3)):
        n = round(abs(v) * 6000)                          # hundredths of a minute
        out += [pos if v >= 0 else neg, *f"{n // 6000:0{width}d}{n % 6000:04d}"]
    return out


def position_from(chars) -> Point | None:
    s = "".join(chars)
    lat, lon = int(s[1:3]) + int(s[3:7]) / 6000.0, int(s[8:11]) + int(s[11:15]) / 6000.0
    if lat > 90 or lon > 180:
        return None
    return Point(-lat if s[0] == "S" else lat, -lon if s[7] == "W" else lon)


class UserWaypoints:
    """Mixed into `guide_extras.GuideExtras`."""

    def _user_init(self) -> None:
        self.user_wpts: dict[str, UserWaypoint] = {}
        self.user_rev = 0                    # counts changes, for the caller that saves them and for the map
        self.user_page: dict = self._blank_user()
        self.user_list: dict | None = None   # User Waypoint List: {"sel", "buf": None | the new name being entered}

    @staticmethod
    def _blank_user() -> dict:
        """The User Waypoint Page: the fields as shown, the one under the cursor, and what is being typed in it."""
        return {"name": "", "field": "name", "edit": None, "pos": None, "ref": None, "ref2": None, "rad": 0.0, "dis": 0.0}

    # -- the store -----------------------------------------------------------------
    def user_store(self) -> list[dict]:
        return [{"ident": w.ident, "lat": round(w.pos.lat, 7), "lon": round(w.pos.lon, 7)} for w in self.user_wpts.values()]

    def set_user_store(self, rows) -> None:
        """From a file: what does not read as a waypoint is left out."""
        for r in rows if isinstance(rows, list) else ():
            try:
                ident, p = str(r["ident"]).strip().upper()[:USER_NAME_CELLS], Point(float(r["lat"]), float(r["lon"]))
            except (KeyError, TypeError, ValueError):
                continue
            if ident and abs(p.lat) <= 90 and abs(p.lon) <= 180 and len(self.user_wpts) < USER_MAX:
                self.user_wpts[ident] = UserWaypoint(ident, p)
        self._user_changed()

    def _user_changed(self) -> None:
        self.user_wpts = dict(sorted(self.user_wpts.items()))
        self.user_rev += 1
        self._idents.pop(None, None)                       # the identifiers that spelling completes from

    def user_active(self, ident: str) -> bool:
        """Whether the unit is navigating by it: the direct-to waypoint, or the "from" or "to" of the plan."""
        used = [self.dto.target] if self.dto is not None else [self.fpl.from_wp, self.fpl.to_wp] if self.fpl.has_active_leg else []
        return any(w is not None and w.kind == "user" and w.ident == ident for w in used)

    def user_in_plan(self, ident: str) -> bool:
        return any(w.kind == "user" and w.ident == ident for p in (self.fpl, *self.fpl_catalog) if p is not None
                   for w in p.waypoints)

    def _user_in_plans(self, old: str, new: UserWaypoint) -> None:
        """A changed waypoint changes in the plans that use it."""
        for p in (self.fpl, *self.fpl_catalog):
            for i, w in enumerate(p.waypoints if p is not None else ()):
                if w.kind == "user" and w.ident == old:
                    p.waypoints[i] = replace(w, ident=new.ident, pos=new.pos)

    def user_put(self, ident: str, pos: Point) -> bool:
        """Create or modify one."""
        ident = ident.strip().upper()[:USER_NAME_CELLS]
        if not ident:
            return False
        if ident in self.user_wpts and self.user_active(ident):
            self.messages.append("Can't change an active waypoint")
            return False
        if ident not in self.user_wpts and len(self.user_wpts) >= USER_MAX:
            self.messages.append("User waypoint memory full")
            return False
        w = self.user_wpts[ident] = UserWaypoint(ident, pos)
        self._user_in_plans(ident, w)
        self._user_changed()
        return True

    def user_delete(self, ident: str) -> bool:
        if ident not in self.user_wpts:
            return False
        if self.user_active(ident):
            self.messages.append("Waypoint is active and can't be deleted")
            return False
        del self.user_wpts[ident]
        self._user_changed()
        if self.user_page["name"] == ident:
            self.user_page = self._blank_user()
        return True

    def user_rename(self, old: str, new: str) -> bool:
        if old not in self.user_wpts or not new or new in self.user_wpts:
            return False
        if self.user_active(old):
            self.messages.append("Can't change an active waypoint")
            return False
        w = UserWaypoint(new, self.user_wpts.pop(old).pos)
        self.user_wpts[new] = w
        self._user_in_plans(old, w)
        self._user_changed()
        return True

    def nearest_user(self, ref: Point, n: int = 9, max_nm: float = 200.0) -> list[UserWaypoint]:
        near = sorted(((great_circle_nm(ref, w.pos), w.ident) for w in self.user_wpts.values()))
        return [self.user_wpts[i] for d, i in near[:n] if d <= max_nm]

    # -- the User Waypoint Page -------------------------------------------------------
    def _user_magvar(self, ref) -> float:
        """A radial is magnetic: by the station's own variation, else that of the nearest one."""
        v = getattr(ref, "magvar_deg", None)
        return v if v is not None else self._magvar_at(ref.pos)

    def user_radial(self, ref, pos) -> tuple[float, float]:
        return norm360(initial_bearing(ref.pos, pos) - self._user_magvar(ref)), great_circle_nm(ref.pos, pos)

    def _user_show(self, name: str, pos: Point) -> None:
        """Fill the page in for a position; both references are then the nearest VORs."""
        pg = self.user_page
        near = self.db.nearest_navaids(pos, 2, max_nm=500.0, ndb=False)
        pg.update(name=name, pos=pos, edit=None, ref=near[0] if near else None, ref2=near[-1] if near else None)
        self._user_from_pos()

    def _user_from_pos(self) -> None:
        pg = self.user_page
        if pg["ref"] is not None:
            rad, d = self.user_radial(pg["ref"], pg["pos"])
            pg["rad"], pg["dis"] = round(rad, 1) % 360.0, round(d, 1)

    def _user_from_ref(self) -> None:
        pg = self.user_page
        if pg["ref"] is not None:
            pg["pos"] = destination(pg["ref"].pos, norm360(pg["rad"] + self._user_magvar(pg["ref"])), pg["dis"])

    def user_select(self, ident: str) -> None:
        w = self.user_wpts.get(ident)
        if w is not None:
            self.user_page = self._blank_user()
            self._user_show(ident, w.pos)

    def create_user_at(self, pos: Point) -> None:
        """ENT with the map pointer on an open spot: the page, with the position and a four-digit name filled in."""
        name = next(f"{i:04d}" for i in range(1, USER_MAX + 2) if f"{i:04d}" not in self.user_wpts)
        self.cursor.go_to("WPT", "User Waypoint")
        self._guide_page_changed()
        self.user_page = self._blank_user()
        self._user_show(name, pos)
        self.user_page["field"] = "act"
        self.cursor.cursor_on = True

    def _user_start(self, inner: int) -> None:
        """The small knob on a field opens it."""
        pg = self.user_page
        f = pg["field"]
        if f in ("name", "ref", "ref2"):
            pg["edit"] = self._entry_class.seeded("")
            self._user_spell(pg["edit"], inner, f)
        elif f in ("rad", "dis"):
            pg["edit"] = [[int(c) for c in f"{round(pg[f] * 10):0{4 if f == 'rad' else 5}d}"], 0]
        elif f == "pos":
            pg["edit"] = [position_digits(pg["pos"]), 0]

    def _user_spell(self, buf, inner: int, f: str) -> None:
        if not inner:
            return
        if f != "name":
            self._spell(buf, inner)
            return
        buf.scroll_char(inner)
        typed = "".join(buf.chars[:buf.cursor + 1])
        full = next((n for n in self.user_wpts if n.startswith(typed.rstrip())), typed) if typed.strip() else typed
        buf.chars[:] = list(full[:len(buf.chars)].ljust(len(buf.chars)))

    def _user_accept(self) -> None:
        """ENT on a field being edited: take it, and go on to the next one the guide names."""
        pg = self.user_page
        f, e = pg["field"], pg["edit"]
        pg["edit"] = None
        if f in ("name", "ref", "ref2"):
            ident = e.ident()
            if not ident:
                return
            if f == "name":
                ident, was = ident[:USER_NAME_CELLS], pg["name"]
                if ident in self.user_wpts:
                    self.user_select(ident)
                elif pg["pos"] is None or was in self.user_wpts:
                    if self._pos is None:
                        return
                    self._user_show(ident, self._pos)      # "the present position appears in the position field"
                else:
                    pg["name"] = ident                     # a new one not saved yet: only its name changes
                    self.user_page["field"] = "act"
                    return
                self.user_page["field"] = "ref"
                return
            ent = self.lookup(ident)
            if ent is None:
                self.messages.append(f"NO WAYPOINT: {ident}")
                return
            pg[f] = ent
            if f == "ref":
                self._user_from_ref()
                pg["field"] = "rad"
            return
        if f == "pos":
            p = position_from(e[0])
            if p is None:
                return
            pg["pos"], pg["field"] = p, "act"
            self._user_from_pos()
            return
        v = int("".join(map(str, e[0]))) / 10.0
        pg[f] = v % 360.0 if f == "rad" else min(v, float(_MAX_DIS))
        self._user_from_ref()
        pg["field"] = "dis" if f == "rad" else "act"

    def _user_event(self, pressed: tuple, outer: int, inner: int) -> bool:
        """The User Waypoint Page. True = the event is used up."""
        if self.user_list is not None:
            self._user_list_event(pressed, outer, inner)
            return True
        if not self.cursor.cursor_on:
            if "KNOB" in pressed:
                self.user_page.update(field="name", edit=None)
            return False
        pg = self.user_page
        e = pg["edit"]
        if "KNOB" in pressed:
            pg["edit"] = None
            return False
        if "DCT" in pressed or "SWAP" in pressed:
            return False
        if "CLR" in pressed:
            if pg["field"] == "ref" and pg["pos"] is not None and self._pos is not None:
                pg.update(edit=None, ref=UserWaypoint(PPOS, self._pos), field="rad")     # radial and distance from here
                self._user_from_pos()
                return True
            pg["edit"] = None
            return e is not None                           # else back to where the page was opened from
        if "ENT" in pressed:
            if e is not None:
                self._user_accept()
            elif pg["field"] == "act" and pg["pos"] is not None:
                self.user_put(pg["name"], pg["pos"])
            elif pg["pos"] is not None:
                pg["field"] = {"name": "ref", "ref": "rad", "rad": "dis"}.get(pg["field"], "act")
            return True
        if e is None:
            if outer:
                self._user_move(outer)
            elif inner and (pg["field"] == "name" or pg["pos"] is not None):
                self._user_start(inner)
            return True
        if pg["field"] in ("name", "ref", "ref2"):
            e.cursor = max(0, min(USER_NAME_CELLS - 1, e.cursor + outer))
            self._user_spell(e, inner, pg["field"])
            return True
        chars, at = e
        at = e[1] = max(0, min(len(chars) - 1, at + outer))
        if inner and pg["field"] == "pos":
            c = chars[at]
            chars[at] = {"N": "S", "S": "N", "E": "W", "W": "E"}.get(c) or str((int(c) + inner) % (6 if at in (3, 11) else 10))
        elif inner:
            chars[at] = (chars[at] + inner) % 10
        return True

    def _user_move(self, step: int) -> None:
        pg = self.user_page
        fields = USER_FIELDS if pg["pos"] is not None else USER_FIELDS[:1]
        i = fields.index(pg["field"]) if pg["field"] in fields else 0
        pg["field"] = fields[max(0, min(len(fields) - 1, i + step))]

    # -- the User Waypoint List -----------------------------------------------------------
    def _user_list_event(self, pressed: tuple, outer: int, inner: int) -> None:
        w, names = self.user_list, list(self.user_wpts)
        w["sel"] = max(0, min(len(names) - 1, w["sel"]))
        buf = w["buf"]
        if "KNOB" in pressed:
            self.user_list = None
        elif "MNU" in pressed:
            self._open_menu(["Delete All User Waypoints?"], [] if names else [0])
        elif not names:
            if "CLR" in pressed:
                self.user_list = None
        elif buf is not None:
            if "ENT" in pressed:
                new, w["buf"] = buf.ident()[:USER_NAME_CELLS], None
                if new and new not in self.user_wpts:
                    self._remove_confirm = {"kind": "user_rename", "row": names[w["sel"]], "new": new}
            elif "CLR" in pressed:
                w["buf"] = None
            else:
                buf.cursor = max(0, min(USER_NAME_CELLS - 1, buf.cursor + outer))
                buf.scroll_char(inner)
        elif "ENT" in pressed:
            self.user_list = None
            self.user_select(names[w["sel"]])
            self.user_page["field"] = "name"
            self.cursor.cursor_on = False
            self._wpt_return = "user list"
        elif "CLR" in pressed:
            self._remove_confirm = {"kind": "user", "row": names[w["sel"]]}
        elif outer:
            w["sel"] = max(0, min(len(names) - 1, w["sel"] + outer))
        elif inner:
            w["buf"] = self._entry_class.seeded(names[w["sel"]])
            w["buf"].cursor = 0
            w["buf"].scroll_char(inner)

    def open_user_list(self) -> None:
        self.user_list = {"sel": 0, "buf": None}


__all__ = ["USER_MAX", "USER_FIELDS", "PPOS", "UserWaypoint", "UserWaypoints", "position_digits", "position_from"]
