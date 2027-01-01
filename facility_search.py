"""facility_search.py - Direct-To by facility name or city (GNS 430 Pilot's Guide sec. 4.1).

"The unit selects the first entry in the database based upon the characters entered up to that point", and "if duplicate
entries exist ... additional entries may be viewed by continuing to turn the small right knob". Airports, VORs and NDBs.
Mixed into `guide_extras.GuideExtras`; no I/O.
"""

from __future__ import annotations

from bisect import bisect_left

TEXT_CELLS = 24
_TEXT_CHARS = " ABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789-/.'&"


class FacilitySearch:
    def _search_init(self) -> None:
        self._facilities: dict[str, tuple[list[str], list]] = {}

    def facility_text(self, entry, field: str) -> str:
        """An entry's facility name or city to spell. The city is without its state, so that the same name in another
        state is a duplicate to scroll through."""
        name = (getattr(entry, "name", "") or "").upper()
        if field == "name":
            return name
        city = (getattr(entry, "city", "") or self.db.navaid_city.get((entry.ident, name), "")).upper()
        return city[:-3] if city[-3:-2] == " " else city

    def _facility_index(self, field: str) -> tuple[list[str], list]:
        """Texts in order, and the entry of each. Made once, at the first search."""
        if field not in self._facilities:
            from guide_pages import public_use              # imports this module's user, so not at the top
            db = self.db
            pool = [a for a in db.airports.values() if public_use(a)]
            pool += [n for found in db.vhf.values() for n in found if not n.is_localizer]
            pool += [n for found in db.ndb.values() for n in found]
            rows = sorted(((self.facility_text(e, field), e.ident, i) for i, e in enumerate(pool)))
            rows = [r for r in rows if r[0]]
            self._facilities[field] = [r[0] for r in rows], [pool[r[2]] for r in rows]
        return self._facilities[field]

    def facility_matches(self, field: str, text: str) -> list:
        """The entries with the first text that begins with ``text``: more than one when that text has duplicates."""
        texts, entries = self._facility_index(field)
        i = bisect_left(texts, text)
        if not text or i >= len(texts) or not texts[i].startswith(text):
            return []
        j = i
        while j < len(texts) and texts[j] == texts[i]:
            j += 1
        return entries[i:j]

    def _dto_text_event(self, dlg, pressed: tuple, outer: int, inner: int) -> bool:
        """The cursor on the facility name or the city. True = the event is used up."""
        t = dlg.typed
        if t is None:
            if inner and not pressed:
                dlg.typed = [[" "] * TEXT_CELLS, 0, None]
                self._dto_spell(dlg, inner)
                return True
            if "ENT" in pressed and self.dto_entry(dlg) is not None:
                dlg.confirming, dlg.field = True, "act"
                return True
            return False
        if "ENT" in pressed:
            if t[2] is not None:
                entry = t[2]
                dlg.set_ident(entry.ident)
                dlg.entry, dlg.target = entry, self._plan_waypoint_class.from_entry(entry)
                dlg.confirming, dlg.field = True, "act"
        elif "CLR" in pressed:
            dlg.typed = None
        elif pressed:
            dlg.typed = None
            return False
        else:
            if outer:
                if t[2] is not None:                       # the text that was filled in becomes what is typed
                    t[0] = list(self.facility_text(t[2], dlg.field)[:TEXT_CELLS].ljust(TEXT_CELLS))
                t[1] = max(0, min(TEXT_CELLS - 1, t[1] + outer))
            for _ in range(abs(inner)):
                self._dto_spell(dlg, 1 if inner > 0 else -1)
        return True

    def _dto_spell(self, dlg, step: int) -> None:
        """One click: the next entry of the same name if there is one, else the next character."""
        chars, at, entry = dlg.typed
        if entry is not None:
            same = self.facility_matches(dlg.field, self.facility_text(entry, dlg.field))
            i = next((k for k, e in enumerate(same) if e is entry), 0) + step
            if 0 <= i < len(same):
                dlg.typed[2] = same[i]
                return
        chars[at] = _TEXT_CHARS[(max(0, _TEXT_CHARS.find(chars[at])) + step) % len(_TEXT_CHARS)]
        chars[at + 1:] = [" "] * (len(chars) - at - 1)
        found = self.facility_matches(dlg.field, "".join(chars[:at + 1]).lstrip())
        dlg.typed[2] = found[0 if step > 0 else -1] if found else None


__all__ = ["TEXT_CELLS", "FacilitySearch"]
