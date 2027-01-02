"""unit_settings.py - the settings a GNS keeps when it is switched off, as plain data for `unit_memory`'s file.

Kept: the Map Setup window, data fields, map ranges, alarms, CDI scale, crossfill method, the TERRAIN page's
view, the Scheduler's messages, the fuel figures and the checklists. Not kept, as they belong to one flight: OBS, the plan, VNAV, what CLR took off the map and "Inhibit Terrain?" (a unit
left quiet by an old flight would be a trap). No I/O; a value that no longer fits is left at its first setting.
"""

from __future__ import annotations

from guide_extras import ALARMS
from guide_pages import FIELD_TYPES, MAP_SETUP, ORIENTATIONS, TEXT_SIZES

_ROWS = {row[0]: row for rows in MAP_SETUP.values() for row in rows}
_FIELDS = {name for name, _ in FIELD_TYPES}


def store(g) -> dict:
    d = {"map_values": dict(g.map_values), "map_text": dict(g.map_text), "map_range_nm": g.map_range_nm,
         "map_data_on": g.map_data_on, "map_fields": list(g.map_fields),
         "nav_fields": list(g.nav_fields), "nav_range_nm": g.nav_range_nm, "nav_autozoom": g.nav_autozoom,
         "alarm_on": dict(g.alarm_on), "alarm_buffer_ft": g.alarm_buffer_ft, "cdi_scale_nm": g.cdi_alarm_max_nm,
         "xfill_auto": g.xfill_auto, "waas_on": g.waas_on,
         "schedule": g.schedule_store(), "fuel": g.fuel_store(), "checklists": g.checklist_store()}
    if g.terrain is not None:
        d["terrain"] = {"wide": g.terrain.wide, "aviation": g.terrain.aviation}
    return d


def _fits(g, key: str, value) -> bool:
    kind = _ROWS[key][2]
    if kind == "on":
        return isinstance(value, bool)
    if kind == "orientation":
        return value in ORIENTATIONS
    return not isinstance(value, bool) and (value == 0 or value in g.variant.map_ranges)


def restore(g, d) -> None:
    """Put stored settings in a unit."""
    if not isinstance(d, dict):
        return
    for key, value in d.get("map_values", {}).items():
        if key in g.map_values and _fits(g, key, value):
            g.map_values[key] = value
    for key, value in d.get("map_text", {}).items():
        if key in g.map_text and value in TEXT_SIZES:
            g.map_text[key] = value
    for name in ("map_data_on", "nav_autozoom", "xfill_auto", "waas_on"):
        if isinstance(d.get(name), bool):
            setattr(g, name, d[name])
    for name in ("map_fields", "nav_fields"):
        now = d.get(name)
        if isinstance(now, list) and len(now) == len(getattr(g, name)) and set(now) <= _FIELDS:
            setattr(g, name, now)
    if d.get("map_range_nm") in g.variant.map_ranges:
        g.map_range_nm = d["map_range_nm"]
    if d.get("nav_range_nm") in g.variant.nav_ranges:
        g.nav_range_nm = d["nav_range_nm"]
    for key, *_ in ALARMS:
        if isinstance(d.get("alarm_on", {}).get(key), bool):
            g.alarm_on[key] = d["alarm_on"][key]
    if isinstance(d.get("alarm_buffer_ft"), int):
        g.alarm_buffer_ft = max(0, min(9999, d["alarm_buffer_ft"]))
    if "cdi_scale_nm" in d:
        g.set_cdi_scale(d["cdi_scale_nm"])
    if g.terrain is not None:
        for name in ("wide", "aviation"):
            if isinstance(d.get("terrain", {}).get(name), bool):
                setattr(g.terrain, name, d["terrain"][name])
    if isinstance(d.get("schedule"), dict):
        g.set_schedule_store(d["schedule"])
    if isinstance(d.get("fuel"), dict):
        g.set_fuel_store(d["fuel"])
    if isinstance(d.get("checklists"), dict):
        g.set_checklist_store(d["checklists"])


__all__ = ["store", "restore"]
