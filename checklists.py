"""checklists.py - AUX > Utility > Checklists: the pilot's own checklists.

GNS 430 Pilot's Guide sec. 10.3 (190-00140-00 Rev P), the same in the 530's (190-00181-00 Rev H): up to nine lists of up to
30 items, 16 characters each. `guide_extras.GuideExtras` inherits :class:`Checklists`. No file access: `unit_settings` keeps
the lists between runs. The ticks belong to one reading of a list: they are gone when it is opened again.
"""

from __future__ import annotations

from scheduler import _TEXT_CHARS

LISTS_MAX, ITEMS_MAX, CHECK_CELLS = 9, 30, 16


class Checklists:
    def _check_init(self) -> None:
        self.checklists: list[tuple[str, list[str]]] = []      # as entered: (name, items)
        self.check_by_name = False                             # "Sort List By Name?"
        self._check_start()

    def _check_start(self) -> None:
        self.check_sel = 0                       # the cursor on the Checklists page: a row of `check_order`, or the blank one
        self.check_open: int | None = None       # the list on the Checklist page
        self.check_row = 0                       # the cursor on its items, or on the blank one after them
        self.check_done: set[int] = set()
        self.check_edit: list | None = None      # text being entered: [characters, position, "name" | "item" | "insert"]

    def check_order(self) -> list[int]:
        """The lists as the page shows them."""
        rows = range(len(self.checklists))
        return sorted(rows, key=lambda i: self.checklists[i][0]) if self.check_by_name else list(rows)

    def _check_picked(self) -> int | None:
        rows = self.check_order()
        return rows[self.check_sel] if self.check_sel < len(rows) else None

    def _checklists_event(self, pressed: tuple, outer: int, inner: int) -> None:
        if self.check_edit is not None:
            self._check_typing(pressed, outer, inner)
        elif self.check_open is None:
            self._check_lists_event(pressed, outer, inner)
        else:
            self._check_items_event(pressed, outer, inner)

    def _check_lists_event(self, pressed: tuple, outer: int, inner: int) -> None:
        n = len(self.checklists)
        if set(pressed) & {"KNOB", "CLR"}:
            self.aux_open = ""
            self._left_checklists()
        elif "ENT" in pressed:
            picked = self._check_picked()
            if picked is not None:
                self.check_open, self.check_row, self.check_done = picked, 0, set()
        elif outer:
            self.check_sel = max(0, min(min(n, LISTS_MAX - 1), self.check_sel + outer))
        elif inner and self.check_sel == n:
            self._check_type("name", "", inner)

    def _check_items_event(self, pressed: tuple, outer: int, inner: int) -> None:
        items = self.checklists[self.check_open][1]
        last = min(len(items), ITEMS_MAX - 1)                # the blank line after the items, if there is room
        if set(pressed) & {"KNOB", "CLR"}:
            self.check_open = None
        elif "ENT" in pressed:
            if self.check_row < len(items):
                self.check_done.add(self.check_row)
                self.check_row = min(last, self.check_row + 1)
        elif outer:
            self.check_row = max(0, min(last, self.check_row + outer))
        elif inner and len(items) < ITEMS_MAX:
            self._check_type("insert", "", inner)            # a new step, ahead of the one under the cursor

    def _check_type(self, what: str, text: str, inner: int = 0) -> None:
        self.check_edit = [list(text.ljust(CHECK_CELLS)), 0, what]
        self._check_turn(inner)

    def _check_turn(self, inner: int) -> None:
        cells, at, _ = self.check_edit
        if inner:
            cells[at] = _TEXT_CHARS[(max(0, _TEXT_CHARS.find(cells[at])) + inner) % len(_TEXT_CHARS)]

    def _check_typing(self, pressed: tuple, outer: int, inner: int) -> None:
        e = self.check_edit
        if "ENT" in pressed:
            self.check_edit = None
            self._check_accept(" ".join("".join(e[0]).split()), e[2])
        elif set(pressed) & {"CLR", "KNOB"}:
            self.check_edit = None
        else:
            e[1] = max(0, min(CHECK_CELLS - 1, e[1] + outer))
            self._check_turn(inner)

    def _check_accept(self, text: str, what: str) -> None:
        if what == "name":
            if text and len(self.checklists) < LISTS_MAX:
                self.checklists.append((text, []))           # the new list opens for its first item
                self.check_open, self.check_row, self.check_done = len(self.checklists) - 1, 0, set()
                self.check_sel = self.check_order().index(self.check_open)
            return
        items, row = self.checklists[self.check_open][1], self.check_row
        if what == "insert":
            if not text:
                return
            items.insert(row, text)
            self.check_done = {i + (i >= row) for i in self.check_done}
        elif text:
            items[row] = text
        else:                                                # an item emptied with the knobs is taken out
            del items[row]
            self.check_done = {i - (i > row) for i in self.check_done if i != row}
            return
        self.check_row = min(len(items), ITEMS_MAX - 1, row + 1)

    # -- the page menus ---------------------------------------------------------------
    def _check_menu(self) -> None:
        self.check_edit = None
        if self.check_open is not None:
            there = self.check_row < len(self.checklists[self.check_open][1])
            self._open_menu(["Edit Item?"], [] if there else [0])
            return
        n, grey = len(self.checklists), set()
        if self._check_picked() is None:
            grey |= {0, 2}
        if n >= LISTS_MAX:
            grey |= {0, 1}
        if not n:
            grey |= {3, 4}
        self._open_menu(["Copy Checklist?", "Create New Checklist?", "Delete Checklist?", "Delete All Checklists?",
                         f"Sort List By {'Entry' if self.check_by_name else 'Name'}?"], grey)

    def _check_menu_apply(self, choice: str) -> None:
        picked = self._check_picked()
        if choice == "Edit Item?":
            self._check_type("item", self.checklists[self.check_open][1][self.check_row])
        elif choice == "Copy Checklist?":
            name, items = self.checklists[picked]
            self.checklists.append((name, list(items)))
        elif choice == "Create New Checklist?":
            self.check_sel = len(self.checklists)
            self._check_type("name", "")
        elif choice == "Delete Checklist?":
            self._remove_confirm = {"kind": "checklist", "row": picked}
        elif choice == "Delete All Checklists?":
            self._remove_confirm = {"kind": "checklists", "row": None}
        elif choice.startswith("Sort "):
            self.check_by_name = choice.endswith("Name?")

    def _check_delete(self, row: int | None) -> None:
        if row is None:
            self.checklists.clear()
        else:
            del self.checklists[row]
        self.check_sel = min(self.check_sel, len(self.checklists))

    # -- kept between runs ------------------------------------------------------------
    def checklist_store(self) -> dict:
        return {"by_name": self.check_by_name, "lists": [{"name": n, "items": list(i)} for n, i in self.checklists]}

    def set_checklist_store(self, d: dict) -> None:
        self.check_by_name = bool(d.get("by_name"))
        self.checklists = [(str(c["name"])[:CHECK_CELLS], [str(i)[:CHECK_CELLS] for i in c["items"][:ITEMS_MAX]])
                           for c in d.get("lists", ())[:LISTS_MAX]]


__all__ = ["LISTS_MAX", "ITEMS_MAX", "CHECK_CELLS", "Checklists"]
