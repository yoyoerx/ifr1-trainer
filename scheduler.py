"""scheduler.py - AUX > Flight Planning > Scheduler: the pilot's own reminders, such as "switch fuel tanks".

GNS 430 Pilot's Guide sec. 10.2 (190-00140-00 Rev P), the same in the 530's (190-00181-00 Rev H): up to nine messages of 20
characters. An Event comes at a date and time (UTC), One Time after a time, and Periodic every time that much has gone by. A
message that is due goes to the unit's message list, so MSG flashes. `guide_extras.GuideExtras` inherits :class:`Scheduler`.
No file access: `unit_settings` keeps the list between runs.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from datetime import datetime, timezone

SCHED_MAX, TEXT_CELLS = 9, 20
TYPES = ("Event", "One Time", "Periodic")
_TEXT_CHARS = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-/.'&"
_MAX_S = 999 * 3600 + 59 * 60 + 59


def utc_now() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)


@dataclass
class Reminder:
    text: str = ""
    type: str = "One Time"
    time_s: int | None = None              # One Time and Periodic: how long
    remaining_s: float | None = None       # ... and how much of it is left
    when: str | None = None                # Event: ISO date and time, UTC
    done: bool = False                     # an Event or One Time message that has been given

    def fields(self) -> tuple[str, ...]:
        """Where the cursor goes in this entry; a blank one has only its text."""
        return ("text",) if not self.text else ("text", "type", "date", "clock") if self.type == "Event" else ("text", "type", "time")


class Scheduler:
    def _sched_init(self) -> None:
        self.reminders = [Reminder() for _ in range(SCHED_MAX)]
        self.sched_row, self.sched_field = 0, "text"
        # what is being entered: text [characters, position]; time [digits, position]; date and clock [numbers, position]
        self.sched_edit: list | None = None
        self.utc_now = utc_now                       # replaced in tests
        self.sched_seeded = False                    # the aircraft's own reminders have been put in once (`main`)

    # -- running -------------------------------------------------------------------
    def add_reminder(self, text: str, type_: str, time_s: int) -> bool:
        """Put a timed message in the first blank entry."""
        r = next((r for r in self.reminders if not r.text), None)
        if r is None:
            return False
        r.text, r.type, r.time_s, r.remaining_s, r.when, r.done = text[:TEXT_CELLS], type_, int(time_s), float(time_s), None, False
        return True

    def update_scheduler(self, dt: float | None) -> None:
        for r in self.reminders:
            if not r.text or r.done:
                continue
            if r.type == "Event":
                if r.when is None or self.utc_now() < datetime.fromisoformat(r.when):
                    continue
                r.done = True
            else:
                if not r.time_s or r.remaining_s is None or not dt:
                    continue
                r.remaining_s -= dt
                if r.remaining_s > 0:
                    continue
                if r.type == "Periodic":
                    r.remaining_s = r.remaining_s % r.time_s or float(r.time_s)
                else:
                    r.remaining_s, r.done = 0.0, True
            if r.text not in self.messages:
                self.messages.insert(0, r.text)        # above airspace messages not read yet, which can fill the page

    # -- the page --------------------------------------------------------------------
    def open_scheduler(self) -> None:
        """"The flashing cursor highlights the first message field." """
        self.sched_row, self.sched_field, self.sched_edit, self.aux_list = 0, "text", None, None

    def _sched_event(self, pressed: tuple, outer: int, inner: int) -> None:
        r, f, e = self.reminders[self.sched_row], self.sched_field, self.sched_edit
        if self.aux_list is not None:                # the TYPE window
            self.aux_list = max(0, min(len(TYPES) - 1, self.aux_list + outer + inner))
            if "ENT" in pressed:
                self._sched_type(r, TYPES[self.aux_list])
            if set(pressed) & {"ENT", "CLR", "KNOB"}:
                self.aux_list = None
            return
        if "KNOB" in pressed:
            if e is None:
                self.aux_open = ""
            self.sched_edit = None
        elif "CLR" in pressed:
            if e is not None:
                self.sched_edit = None
            elif f == "text" and r.text:
                self.sched_edit = [[" "] * TEXT_CELLS, 0]      # "press the CLR Key to delete the message text, followed by the ENT Key"
            else:
                self.aux_open = ""
        elif "ENT" in pressed:
            if e is not None:
                self._sched_accept(r)
            elif f == "type":
                self.aux_list = TYPES.index(r.type)
            else:
                self._sched_move(1)
        elif e is None:
            if outer:
                self._sched_move(outer)
            elif inner:
                self._sched_start(r, inner)
        else:
            cells, at = e
            at = e[1] = max(0, min(len(cells) - 1, at + outer))
            if inner:
                self._sched_turn(cells, at, inner)

    def _sched_move(self, step: int) -> None:
        """The large knob goes through every field of every entry, up to the first blank one."""
        places = []
        for i, r in enumerate(self.reminders):
            places += [(i, f) for f in r.fields()]
        last = next((i for i, r in enumerate(self.reminders) if not r.text), SCHED_MAX)
        places = [p for p in places if p[0] <= last or self.reminders[p[0]].text]
        here = (self.sched_row, self.sched_field)
        i = places.index(here) if here in places else 0
        self.sched_row, self.sched_field = places[max(0, min(len(places) - 1, i + step))]

    def _sched_type(self, r: Reminder, type_: str) -> None:
        if type_ != r.type:
            r.type, r.done = type_, False
            r.remaining_s = float(r.time_s) if r.time_s else None
        self.sched_field = "date" if type_ == "Event" else "time"

    def _sched_start(self, r: Reminder, inner: int) -> None:
        f = self.sched_field
        if f == "type":
            self.aux_list = TYPES.index(r.type)
            return
        if f == "text":
            cells = list(r.text.ljust(TEXT_CELLS))
        elif f == "time":
            t = r.time_s or 0
            text = f"{t // 3600:03d}{t // 60 % 60:02d}{t % 60:02d}"
            cells = [int(c) for c in text[:self.variant.schedule_digits]]
        else:
            t = datetime.fromisoformat(r.when) if r.when else self.utc_now()
            cells = [t.day, t.month, t.year] if f == "date" else [t.hour, t.minute]
        self.sched_edit = [cells, 0]
        self._sched_turn(cells, 0, inner)

    def _sched_turn(self, cells: list, at: int, inner: int) -> None:
        f = self.sched_field
        if f == "text":
            cells[at] = _TEXT_CHARS[(max(0, _TEXT_CHARS.find(cells[at])) + inner) % len(_TEXT_CHARS)]
        elif f == "time":
            cells[at] = (cells[at] + inner) % (6 if at in (3, 5) else 10)
        elif f == "date":
            low, n = ((1, 31), (1, 12), (2000, 100))[at]
            cells[at] = (cells[at] - low + inner) % n + low
        else:
            cells[at] = (cells[at] + inner) % (24, 60)[at]

    def _sched_accept(self, r: Reminder) -> None:
        """ENT: take what was entered, and go on to the next field."""
        f, (cells, _) = self.sched_field, self.sched_edit
        if f == "text":
            text = " ".join("".join(cells).split())
            if not text:                                          # a deleted message: its type and time go too
                self.reminders[self.sched_row] = Reminder()
                self.sched_edit = None
                return
            r.text = text
        elif f == "time":
            d = [*cells, 0, 0][:7]
            r.time_s = min(_MAX_S, int("".join(map(str, d[:3]))) * 3600 + (d[3] * 10 + d[4]) * 60 + d[5] * 10 + d[6]) or None
            r.remaining_s, r.done = float(r.time_s) if r.time_s else None, False
        else:
            t = datetime.fromisoformat(r.when) if r.when else self.utc_now().replace(second=0)
            try:
                t = t.replace(day=cells[0], month=cells[1], year=cells[2]) if f == "date" else t.replace(hour=cells[0], minute=cells[1], second=0)
            except ValueError:                                    # no such day: stay in the field
                return
            r.when, r.done = t.isoformat(), False
        self.sched_edit = None
        self._sched_move(1)

    # -- kept between runs ------------------------------------------------------------
    def schedule_store(self) -> dict:
        rows = [{**asdict(r), "remaining_s": None if r.remaining_s is None else round(r.remaining_s)} for r in self.reminders if r.text]
        return {"seeded": self.sched_seeded, "messages": rows}

    def set_schedule_store(self, d: dict) -> None:
        self.sched_seeded = bool(d.get("seeded"))
        rows = []
        for m in d.get("messages", ())[:SCHED_MAX]:
            r = Reminder(text=str(m["text"])[:TEXT_CELLS], type=m["type"], done=bool(m.get("done")))
            if r.type not in TYPES:
                continue
            if m.get("time_s"):
                r.time_s = max(1, min(_MAX_S, int(m["time_s"])))
                left = m.get("remaining_s")
                r.remaining_s = float(r.time_s if left is None else max(0, min(r.time_s, left)))
            if m.get("when"):
                r.when = datetime.fromisoformat(m["when"]).replace(tzinfo=None).isoformat()
            rows.append(r)
        self.reminders = rows + [Reminder() for _ in range(SCHED_MAX - len(rows))]


__all__ = ["SCHED_MAX", "TEXT_CELLS", "TYPES", "Reminder", "Scheduler", "utc_now"]
