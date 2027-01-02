"""guide_extras_screen.py - drawing for `guide_extras`: the airspace alarms, user waypoints, stored plans and crossfill.

Mixed into `gns430_screen.Screen430` and so into the 530's screen, which has the same pages on more pixels: what differs is
the table of places, `EXTRAS`. Drawn after the figures of the two Pilot's Guides; no picture of theirs is used.
"""

from __future__ import annotations

import math
from datetime import datetime

import pygame

from gns430_map import BLACK, CYAN, GREEN, WHITE
from guide_extras import ALARMS
from scheduler import SCHED_MAX, TEXT_CELLS, TYPES
from stored_plans import TRANSFERS
from user_waypoints import USER_MAX, position_digits


_MONTHS = ("JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC")


def _hms(s: int | None) -> str:
    """hhhmmss, or blanks."""
    return "_" * 7 if s is None else f"{s // 3600:03d}{s // 60 % 60:02d}{s % 60:02d}"


def _dis(nm: float) -> str:
    return f"{nm:.1f}" if nm < 1000 else f"{nm:.0f}"


# User Waypoint Page: tag, name box, name, labels' y, the two rows' y, columns, DIS right, position box and text, action
_USER_430 = dict(tag=(57, 4), name=(81, 0, 198, 14), at=(84, 2), icon=(134, 7), labels=((60, "REF WPT"), (126, "RAD"), (185, "DIS")),
                 label_y=17, rows=(26, 42), box=(57, 227), cols=(110, 167), text=(62, 157, 218), h=16, pos=(57, 86, 157, 115),
                 pos_label=(60, 77), pos_at=(70, 89), step=12, act=(236, 98))
_USER_530 = dict(tag=(71, 7), name=(97, 0, 246, 19), at=(101, 4), icon=(165, 10), labels=((77, "REF WPT"), (155, "RAD"), (218, "DIS")),
                 label_y=30, rows=(40, 59), box=(73, 258), cols=(134, 196), text=(77, 185, 249), h=19, pos=(73, 119, 185, 152),
                 pos_label=(77, 109), pos_at=(87, 123), step=14, act=(260, 139))


# Scheduler page: box, entries shown, pitch, first rule, text, label and value places (the middle of TYPE, the right of TIME and of
# REMAINING, the left of the date and of an Event's time), scroll bar
_SCHED_430 = dict(box=(60, 9, 234, 113), rows=2, pitch=52, rule=61, x=65, y=(16, 32, 45), mid=(90, 146, 202), right=(168, 232),
                  event=(111, 188), bar=(236, 14, 112))
_SCHED_530 = dict(box=(76, 10, 309, 210), rows=3, pitch=66, rule=76, x=84, y=(20, 40, 56), mid=(115, 192, 269), right=(227, 304),
                  event=(155, 262), bar=(312, 14, 210))


class ExtraPages:
    """Mixed into `gns430_screen.Screen430`."""

    # -- airspace alarms ---------------------------------------------------------------
    def _airspace_alarms(self, sc) -> None:
        self.title("AIRSPACE ALARMS")
        self.box(59, 11, 236, 114)
        self._alarm_lines(sc.gns, 62, 15, 233, 17, 1)

    def _digits(self, digits, at: int, right: int, y: int, *, tenths: bool = False) -> None:
        w, dot = self.width("B", "0") + 1, 3 if tenths else 0
        for k, d in enumerate(digits):
            self.field("B", str(d), right - w * (len(digits) - k) - (dot if k < len(digits) - 1 else 0), y, on=k == at)
        if tenths:
            self.text("B", ".", right - w - dot, y)

    def _alarm_lines(self, g, x: int, y: int, right: int, pitch: int, name: int) -> None:
        """The On / Off lines, the altitude buffer under them, and the window that is open (Figures 10-56 and 10-57)."""
        first = g.alarm_rows()
        for i, a in enumerate(ALARMS):
            t = "On" if g.alarm_on[a[0]] else "Off"
            self.text("B", a[name], x, y + pitch * i)
            self.field("B", t, right - self.width("B", t), y + pitch * i, on=g.aux_row == first + i)
        yb = y + pitch * len(ALARMS)
        self.text("B", "Altitude Buffer" + ("s" if name == 1 else ""), x, yb)
        if g.aux_digits is None:
            t = str(g.alarm_buffer_ft)
            self.field("B", t, right - 8 - self.width("B", t), yb, on=g.aux_row == first + len(ALARMS))
        else:
            self._digits(*g.aux_digits, right - 8, yb)
        self.unit("ft", right - 7, yb, GREEN)
        if g.aux_list is not None:
            self.menu(ALARMS[g.aux_row - first][3], ["Off", "On"], g.aux_list, x1=right + 4, y0=y + pitch * (g.aux_row - first) - 8)

    # -- scheduler (sec. 10.2, Figures 10-27 and 10-28) ------------------------------------
    def _scheduler(self, sc) -> None:
        g, s = sc.gns, self.s
        p = _SCHED_530 if self.SIZE[0] > 240 else _SCHED_430
        self.title("SCHEDULER")
        self.box(*p["box"])
        rows, edit, (ty, ly, vy), (m0, m1, m2) = p["rows"], g.sched_edit, p["y"], p["mid"]
        top = max(0, min(g.sched_row - rows + 1, SCHED_MAX - rows))
        for k in range(rows):
            r, y = g.reminders[top + k], p["pitch"] * k
            hot = g.sched_field if top + k == g.sched_row else ""
            if k:
                yr = p["rule"] + p["pitch"] * (k - 1)
                pygame.draw.line(s, CYAN, (p["box"][0] + 4, yr), (p["box"][2] - 3, yr))
            if hot == "text" and edit is not None:
                self._spelled(*edit, p["x"], ty + y)
            else:
                self.field("B", r.text or "_" * TEXT_CELLS, p["x"], ty + y, on=hot == "text")
            event = r.type == "Event" and bool(r.text)
            for t, x in zip(("TYPE", "DATE", "TIME") if event else ("TYPE", "TIME", "REMAINING"), (m0, m1, m2)):
                self.label(t, x, ly + y, CYAN, "c")
            self.field("B", r.type, m0 - self.width("B", r.type) // 2, vy + y, on=hot == "type")
            if event:
                when = datetime.fromisoformat(r.when) if r.when else None
                d = [when.day, when.month, when.year] if when else None
                c = [when.hour, when.minute] if when else None
                d, da = edit if hot == "date" and edit is not None else (d, -1)
                c, ca = edit if hot == "clock" and edit is not None else (c, -1)
                date = [f"{d[0]:02d}", "-", _MONTHS[d[1] - 1], "-", f"{d[2] % 100:02d}"] if d else ["__", "-", "___", "-", "__"]
                clock = [f"{c[0]:02d}", ":", f"{c[1]:02d}"] if c else ["__", ":", "__"]
                self._parts(date, p["event"][0], vy + y, da * 2 if da >= 0 else None, hot == "date")
                x = self._parts(clock, p["event"][1], vy + y, ca * 2 if ca >= 0 else None, hot == "clock")
                self.unit("utc", x + 1, vy + y, GREEN)
                continue
            n, at = g.variant.schedule_digits, None
            if hot == "time" and edit is not None:
                digits, at = [str(c) for c in edit[0]], edit[1]
            else:
                digits = list(_hms(r.time_s)[:n])
            at = None if at is None else at + (at > 2) + (at > 4)             # past the colons
            parts = [*digits[:3], ":", *digits[3:5], *([":"] + digits[5:] if n > 5 else [])]
            self._parts(parts, p["right"][0] - self._parts_width(parts), vy + y, at, hot == "time")
            d = _hms(None if r.remaining_s is None else math.ceil(r.remaining_s))
            self.text("B", f"{d[:3]}:{d[3:5]}:{d[5:]}", p["right"][1], vy + y, GREEN, "r")
        self.scrollbar(*p["bar"], top, rows, SCHED_MAX)
        if g.aux_list is not None:
            y = vy + p["pitch"] * (g.sched_row - top)
            self.menu("TYPE", TYPES, g.aux_list, x1=m0 + 45, y0=y)

    def _parts_width(self, parts) -> int:
        return sum(self.width("B", t) + 1 for t in parts) - 1

    def _parts(self, parts, x: int, y: int, at: int | None, on: bool) -> int:
        """Text in pieces, with the cursor on all of it or, while it is entered, on one piece. Returns where it ends."""
        if on and at is None and self.blink:
            pygame.draw.rect(self.s, GREEN, (x - 2, y - 1, self._parts_width(parts) + 4, self.ROW_H["B"]))
        for i, t in enumerate(parts):
            w = self.width("B", t)
            if i == at and self.blink:
                pygame.draw.rect(self.s, GREEN, (x - 1, y - 1, w + 2, self.ROW_H["B"]))
            self.text("B", t, x, y, BLACK if on and self.blink and at in (None, i) else GREEN)
            x += w + 1
        return x

    # -- user waypoints (sec. 7.11) ---------------------------------------------------------
    def _user_waypoint(self, sc) -> None:
        g, s = sc.gns, self.s
        if g.user_list is not None:
            self._user_waypoint_list(g)
            return
        big = self.SIZE[0] > 240
        at, pg = _USER_530 if big else _USER_430, g.user_page
        on = g.cursor.cursor_on
        hot = pg["field"] if on else ""
        edit = pg["edit"] if on else None
        self.label("USR", *at["tag"], WHITE)
        self.box(*at["name"])
        x, y = at["at"]
        if hot == "name" and (edit is not None or not pg["name"]):
            self.ident_entry(edit or g._entry_class.seeded(""), x, y)
        else:
            self.field("B", pg["name"] or "_____", x, y, on=hot == "name", width=46 if hot == "name" else 0)
        if pg["name"]:
            self.icon("wpt", at["icon"][0] - 2, at["icon"][1] - 2, CYAN)
        self._done(g)
        for lx, t in at["labels"]:
            self.label(t, lx, at["label_y"])
        (x0, x1), (c1, c2), (y1, y2), h = at["box"], at["cols"], at["rows"], at["h"]
        self.box(x0, y1, x1, y1 + h)
        self.box(x0, y2, c2, y2 + h)
        pygame.draw.line(s, CYAN, (c1, y1), (c1, y2 + h))
        pygame.draw.line(s, CYAN, (c2, y1), (c2, y1 + h))
        tx, rad_x, dis_x = at["text"]
        for name, ry in (("ref", y1), ("ref2", y2)):
            ref, ty = pg[name], ry + 3 + big
            if hot == name and edit is not None:
                self.ident_entry(edit, tx, ty)
            else:
                self.field("B", ref.ident if ref is not None else "_____", tx, ty, on=hot == name, width=44 if hot == name else 0)
            if hot == "rad" and name == "ref" and edit is not None:
                self._digits(*edit, rad_x - 1, ty, tenths=True)
                self.unit("dm", rad_x, ty, GREEN)
                continue
            rad = (pg["rad"] if name == "ref" else g.user_radial(ref, pg["pos"])[0]) if ref is not None and pg["pos"] is not None else None
            t = "___._" if rad is None else f"{round(rad, 1) % 360:05.1f}"
            if hot == "rad" and name == "ref" and self.blink:
                w = self.width("B", t)
                pygame.draw.rect(s, GREEN, (rad_x - w - 2, ty - 1, w + 3, 12))
                self.text("B", t, rad_x - 1, ty, BLACK, "r")
            else:
                self.text("B", t, rad_x - 1, ty, GREEN, "r")
            self.unit("dm", rad_x, ty, GREEN)
        ty = y1 + 3 + big
        if hot == "dis" and edit is not None:
            self._digits(*edit, dis_x - 1, ty, tenths=True)
        else:
            t = "___._" if pg["pos"] is None or pg["ref"] is None else _dis(pg["dis"])
            self.field("B", t, dis_x - 1 - self.width("B", t), ty, on=hot == "dis")
        self.unit("nm", dis_x, ty, GREEN)
        self.label("POSITION", *at["pos_label"])
        self.box(*at["pos"])
        self._user_position(pg["pos"], edit if hot == "pos" else None, hot == "pos", *at["pos_at"], at["step"])
        there = pg["name"] in g.user_wpts
        text, (ax, ay) = "Modify?" if there else "Create?", at["act"]
        if pg["pos"] is None:
            self.text("B", text, ax - self.width("B", text), ay, WHITE, grey=True)
        else:
            self._option(text, ax, ay, hot == "act" and self.blink)

    def _user_position(self, pos, edit, hot: bool, x: int, y: int, step: int) -> None:
        if pos is None:
            self.text("B", "_ __°__.__'", x, y)
            self.text("B", "____°__.__'", x, y + step)
            return
        chars, at = edit if edit is not None else (position_digits(pos), -1)
        for row, (cells, first) in enumerate(((chars[:7], 0), (chars[7:], 7))):
            cx = x
            for k, c in enumerate(cells):
                n = len(cells)
                self.field("B", c, cx, y + step * row, on=hot and (at == first + k or at < 0))
                cx += self.width("B", "0") + 1
                if k == 0 and n == 7:
                    cx += 4
                elif k == n - 5:
                    cx = self.text("B", "°", cx, y + step * row) + 1
                elif k == n - 3:
                    cx = self.text("B", ".", cx, y + step * row) + 1
            self.text("B", "'", cx, y + step * row)

    def _user_waypoint_list(self, g) -> None:
        """Three to a row, by name (Figures 7-50 to 7-53)."""
        big, w, names = self.SIZE[0] > 240, g.user_list, list(g.user_wpts)
        self.title("USER WAYPOINT LIST")
        ly, b0, b1 = (19, 13, 32) if big else (20, 13, 28)
        for t, lx, bx, n in (("USED", 83 if big else 72, 114 if big else 103, len(names)),
                             ("EMPTY" if big else "AVAIL", 194 if big else 146, 232 if big else 182, USER_MAX - len(names))):
            self.label(t, lx, ly)
            self.box(bx, b0, bx + 38, b1)
            self.text("B", str(n), bx + 33, b0 + (4 if big else 2), GREEN, "r")
        x0, y0, x1, y1 = (75, 40, 310, 215) if big else (59, 33, 232, 114)
        self.box(x0, y0, x1, y1)
        rows, pitch = (7, 24) if big else (4, 19)
        top = max(0, min(w["sel"] // 3 - rows + 1, (len(names) + 2) // 3 - rows))
        for k in range(rows * 3):
            i = top * 3 + k
            x, y = x0 + 8 + (x1 - x0) // 3 * (k % 3), y0 + 7 + pitch * (k // 3)
            if i == w["sel"] and w["buf"] is not None:
                self.ident_entry(w["buf"], x, y)
            else:
                self.field("B", names[i] if i < len(names) else "_____", x, y, on=i == w["sel"] and i < len(names), width=0)
        self.scrollbar(x1 + 3, y0 + 4, y1 - 1, top, rows, (len(names) + 2) // 3)

    # -- Direct-to by facility name or city (sec. 4.1) ----------------------------------------
    def _spelled(self, chars, at: int, x: int, y: int) -> None:
        """Text being entered, with the cursor on one character."""
        for i, c in enumerate("".join(chars).rstrip().ljust(at + 1)):
            hot = i == at and self.blink
            w = self.width("B", c) if c != " " else 6
            if hot:
                pygame.draw.rect(self.s, GREEN, (x - 1, y - 1, w + 2, self.ROW_H["B"]))
            if c != " ":
                self.text("B", c, x, y, BLACK if hot else GREEN)
            x += w + 1

    def _dto_text(self, d, shown: str, x: int, y: int) -> None:
        if d.typed is None:
            self.field("B", shown or "_" * 19, x, y, on=True)
        else:
            self._spelled(shown or d.typed[0], d.typed[1], x, y)

    # -- stored flight plans (sec. 5.1) ---------------------------------------------------------
    def _plan_head(self, g, number, comment, nx: int, cx: int, y: int) -> tuple:
        """The top of the Active Flight Plan Page or of a stored plan's page. Returns the waypoints, the cursor's state and
        the active waypoint, -1 in a stored plan."""
        st = g.stored
        plan = g.stored_plan() if st is not None else g.fpl
        wps = plan.waypoints
        self.title("FLIGHT PLAN" if st is not None else "ACTIVE FLIGHT PLAN")
        self.box(*number)
        self.text("B", f"{st['slot'] + 1:02d}" if st is not None else "00", nx, y)
        self.box(*comment)
        if st is not None and st["text"] is not None:
            self._spelled(*st["text"], cx, y)
        elif wps:
            last = next((w.ident for w in reversed(wps) if not w.proc_kind), wps[-1].ident)
            name = (plan.comment or f"{wps[0].ident}/{last}").replace(" / ", "/").replace("/", " / ")
            self.field("B", self.fit(name, comment[2] - cx - 4), cx, y, on=st is not None and st["row"] < 0)
        return wps, g._fpl_edit if st is None else st, g._active_index() if st is None else -1

    # -- crossfill (sec. 10.2) ----------------------------------------------------------------------
    def _crossfill(self, sc) -> None:
        g, x, big = sc.gns, sc.gns.xfill, self.SIZE[0] > 240
        rows = g.xfill_rows()
        row = rows[x["row"]]
        self.title("CROSSFILL")
        # label and box places: method, status, transfer, side; then where "Initiate Transfer?" ends
        (mx, my, mw), (sx, sw), (tx, ty, tw), (dx, dy, dw), (ax, ay), h = (
            ((80, 13, 111), (203, 107), (80, 54, 230), (80, 97, 40), (308, 140), 19) if big else
            ((60, 13, 80), (150, 85), (60, 43, 175), (60, 75, 28), (236, 101), 15))
        off = 10 if big else 9
        pad = 4 if big else 3
        for t, lx, ly in (("METHOD", mx, my), ("STATUS", sx, my), ("TRANSFER", tx, ty), ("CROSS-SIDE", dx + dw + 8, dy + pad + 2)):
            self.label(t, lx, ly)
        self.box(mx - 3, my + off, mx - 3 + mw, my + off + h)
        self.box(sx - 3, my + off, sx - 3 + sw, my + off + h)
        self.box(tx - 3, ty + off, tx - 3 + tw, ty + off + h)
        self.box(dx - 3, dy, dx - 3 + dw, dy + h)
        self.field("B", "Auto" if g.xfill_auto else "Manual", mx + 1, my + off + pad, on=row == "method")
        self.text("B", "Not Avail" if g.partner is None else "Complete" if x["done"] else "Ready", sx + 1, my + off + pad)
        kind, words = TRANSFERS[x["kind"]]
        y = ty + off + pad
        self.field("B", words, tx + 1, y, on=row == "transfer")
        right = tx - 3 + tw - 4
        if kind == "plan":
            t = f"{x['slot'] + 1:02d}"
            self.field("B", t, right - self.width("B", t), y, on=row == "detail")
        elif kind == "user":
            if row == "detail" and (x["buf"] is not None or not x["ident"]):
                self.ident_entry(x["buf"] or g._entry_class.seeded(""), right - 48, y)
            else:
                self.field("B", x["ident"] or "_____", right - 48, y, on=row == "detail")
        self.field("B", "To" if x["to"] else "From", dx + 1, dy + pad, on=row == "side")
        self._option("Initiate Transfer?", ax, ay, row == "act" and self.blink)
        if big:
            self.label("COMPLETE", self.MID, 172, CYAN, "c")
            self.box(130, 182, 254, 200)
            if x["done"]:
                pygame.draw.rect(self.s, GREEN, (132, 184, 121, 15))
            self.label("0%", 130, 204, CYAN, "c")
            self.label("100%", 254, 204, CYAN, "c")
        if x["list"] is not None:
            title, options, _ = g.xfill_options()
            right, y0 = {"method": (mx + mw, my + 4), "transfer": (tx + tw - 10, ty)}.get(row, (dx + 72, dy - 20))
            self.menu(title, options, x["list"], x1=right, y0=y0)

    def _user_window(self, g, rc: dict) -> bool:
        """The confirmation windows of the user waypoints; False = it is another one's."""
        kind, no = rc["kind"], bool(rc.get("no"))
        if kind == "checklist":
            self.question("DELETE CHECKLIST", ["Delete checklist", g.checklists[rc["row"]][0]], no)
            return True
        if kind == "checklists":
            self.question("DELETE CHECKLISTS", ["Delete all checklists?"], no)
            return True
        if kind == "user":
            self.question("DELETE WAYPOINT", [rc["row"], "used in a flight plan" if g.user_in_plan(rc["row"]) else "not currently used"], no)
        elif kind == "user_rename":
            self.question("RENAME WAYPOINT", [rc["new"]], no)
        elif kind == "user_all":
            self.question("DELETE WAYPOINT", ["Delete all waypoints in", "user waypoint list"], no)
        elif kind == "stored_wp":
            wps = g.stored_plan().waypoints if g.stored is not None else []
            w = wps[rc["row"]] if rc["row"] < len(wps) else None
            self.question("REMOVE WAYPOINT", [f"Remove {(w.proc_ident or w.ident) if w is not None else ''}", "from flight plan."], no)
        else:
            return False
        return True


__all__ = ["ExtraPages"]
