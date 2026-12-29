"""A :class:`batc.route.Plan` in the shape of SimBrief's ``xml.fetcher.php?json=1`` reply.

BeyondATC only talks to SimBrief, so the reply keeps SimBrief's keys and its
conventions: every scalar is a string and "nothing" is ``{}``. The key structure
lives in ``ofp_skeleton.json``; anything we do not have (NOTAMs, SIGMETs,
takeoff / landing performance, terrain) stays empty rather than invented.
Fuel, times and weights are estimates from the aircraft profile.
"""

from __future__ import annotations

import copy
import datetime as dt
import json
import random
import re
import time
from pathlib import Path

from navmath import great_circle_nm, initial_bearing, norm360
from windsaloft import isa_temp_c

from .mora import mora_at
from .route import Plan, PlanError, pick_runway
from .weather import ceiling_ft, visibility_m

EMPTY: dict = {}
_SKELETON = Path(__file__).with_name("ofp_skeleton.json")
WIND_LEVELS = (0, 5000, 10000, 14000, 18000, 24000, 30000, 34000, 39000, 45000)
ISA_TROPOPAUSE_FT = 36000


def _s(v: float) -> str:
    return str(int(round(v)))


def _dir(deg: float) -> str:
    return f"{int(round(deg)) % 360:03d}"


def _iso(epoch: str) -> str | dict:
    try:
        return dt.datetime.fromtimestamp(int(float(epoch)), dt.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    except (TypeError, ValueError):
        return str(epoch) if epoch else EMPTY


def callsign(form: dict) -> tuple[str, str, str]:
    """(airline, flight number, callsign); a bare tail number is the callsign for GA."""
    airline = (form.get("airline") or "").strip().upper()
    flight = (form.get("flight") or "").strip().upper()
    reg = ((form.get("aircraft") or {}).get("reg") or "").replace("-", "").strip().upper()
    if not flight:
        if airline or not reg:
            raise PlanError("Enter a flight number, or a tail number on the aircraft.")
        flight = reg
    cs = airline + flight
    if not re.fullmatch(r"[A-Z0-9]{2,8}", cs):
        raise PlanError(f"Callsign {cs} is not valid. Use up to 8 letters and digits.")
    return airline, flight, cs


def departure_epoch(form: dict, now: int) -> int:
    text = (form.get("dep_time") or "").strip()
    if not text:
        return now + 1800
    m = re.fullmatch(r"(\d{1,2}):?(\d{2})Z?", text, re.I)
    if not m or int(m[1]) > 23 or int(m[2]) > 59:
        raise PlanError("Departure time must be a UTC time such as 14:30.")
    d = dt.datetime.fromtimestamp(now, dt.timezone.utc).replace(hour=int(m[1]), minute=int(m[2]), second=0)
    if d.timestamp() < now - 3600:
        d += dt.timedelta(days=1)
    return int(d.timestamp())


def _airport(node: dict, apt, rwy: str, wx) -> None:
    metar, taf = wx.metar(apt.ident), wx.taf(apt.ident)
    raw = metar.raw if metar else ""
    vis, ceil = visibility_m(raw), ceiling_ft(raw)
    ta = str(apt.transition_alt_ft or 18000)
    node.update(
        icao_code=apt.ident, iata_code=apt.iata or EMPTY, icao_region=apt.region or EMPTY, elevation=str(apt.elev_ft or 0),
        pos_lat=f"{apt.pos.lat:.6f}", pos_long=f"{apt.pos.lon:.6f}", name=(apt.name or apt.ident).upper(),
        timezone=_s(apt.pos.lon / 15.0), plan_rwy=rwy or EMPTY, trans_alt=ta, trans_level=ta,
        metar=raw or EMPTY, metar_time=_iso(metar.obs_time) if metar else EMPTY,
        metar_category=metar.flight_category.lower() or EMPTY if metar else EMPTY,
        metar_visibility=EMPTY if vis is None else str(vis),
        metar_ceiling=str(ceil) if ceil is not None else "9999" if raw else EMPTY,
        taf=taf.raw or EMPTY if taf else EMPTY, taf_time=_iso(taf.issue_time) if taf else EMPTY)


def _wind_data(shape: dict, profile) -> dict:
    out = []
    for alt in WIND_LEVELS:
        w_from, w_kt = profile.wind_at(alt) if profile else (0.0, 0.0)
        oat = profile.temp_at(alt) if profile else None
        out.append(dict(shape["level"][0], altitude=str(alt), wind_dir=_dir(w_from), wind_spd=_s(w_kt),
                        oat=_s(isa_temp_c(alt) if oat is None else oat)))
    return {"level": out}


def build(plan: Plan, db, wx, winds, grid: dict, *, now: int | None = None) -> dict:
    now = int(time.time()) if now is None else now
    form, ac = plan.form, plan.form.get("aircraft") or {}
    dep, arr, alt = plan.dep, plan.arr, plan.alt
    airline, flight, cs = callsign(form)
    num = lambda k, d=0.0: float(ac.get(k) or d)                            # noqa: E731
    o = json.loads(_SKELETON.read_text(encoding="utf-8"))
    tas, flow, ete = num("tas"), num("burn"), int(plan.time_s)
    reg = (ac.get("reg") or "").replace("-", "").strip().upper() or cs
    typ = (ac.get("type") or "ZZZZ").strip().upper()
    wake, equip = ac.get("wake") or "L", (ac.get("equip") or "SG/C").upper()
    nav_eq, _, xpdr = equip.partition("/")
    rules, ftype = form.get("rules") or "I", "S" if airline else "G"

    # -- fuel, weights, clock ---------------------------------------------
    alt_nm = great_circle_nm(arr.pos, alt.pos) if alt else 0.0
    alt_s = int(alt_nm / tas * 3600) + 300 if alt else 0
    alt_burn, reserve, cont, taxi = flow * alt_s / 3600, flow * 0.75, plan.burn_lb * 0.05, flow * 0.05
    takeoff = plan.burn_lb + alt_burn + reserve + cont
    out = departure_epoch(form, now)
    taxi_out, taxi_in = 600, 300
    clock = {"out": out, "off": out + taxi_out, "on": out + taxi_out + ete, "in": out + taxi_out + ete + taxi_in}
    try:
        payload, pax = float(form.get("payload") or 0), str(int(float(form.get("pax") or 1)))
    except ValueError:
        raise PlanError("People and payload must be numbers.") from None
    zfw = num("oew") + payload

    # -- identity and route -------------------------------------------------
    fl = f"{plan.cruise_ft // 100:03d}"
    unit = "F" if plan.cruise_ft >= (dep.transition_alt_ft or 18000) else "A"
    spd = f"{round(tas):04d}"
    atc_route = f"N{spd}{unit}{fl} {plan.route}"
    out_dt = dt.datetime.fromtimestamp(out, dt.timezone.utc)
    other = f"DOF/{out_dt:%y%m%d} REG/{reg}"
    fpl = (f"(FPL-{cs}-{rules}{ftype}\n-{typ}/{wake}-{equip}\n-{dep.ident}{out_dt:%H%M}\n-{atc_route}\n"
           f"-{arr.ident}{ete // 3600:02d}{ete % 3600 // 60:02d}{' ' + alt.ident if alt else ''}\n-{other})")
    legs = plan.legs
    avg_gs = plan.distance_nm / max(ete, 1) * 3600
    cruise_legs = [x for x in legs if x.stage == "CRZ"] or legs
    mid = max(cruise_legs, key=lambda x: x.dist_nm)

    o["fetch"].update(userid=EMPTY, status="Success", time="0.01")
    o["params"].update(request_id=str(random.randint(10 ** 8, 10 ** 9 - 1)), sequence_id=f"{random.getrandbits(48):012x}",
                       time_generated=str(now), airac=str(db.cycle), units="lbs")
    o["general"].update(
        icao_airline=airline or EMPTY, flight_number=flight, dx_rmk="LOCAL PLAN, NOT FROM SIMBRIEF", costindex="0",
        cruise_profile="LOCAL", climb_profile="LOCAL", descent_profile="LOCAL", alternate_profile="LOCAL",
        reserve_profile="45 MIN", cont_rule="5 PCT", initial_altitude=str(plan.cruise_ft),
        stepclimb_string=f"{dep.ident}/0{fl}", avg_temp_dev=_s(mid.oat_c - isa_temp_c(mid.alt_ft)),
        avg_tropopause=str(ISA_TROPOPAUSE_FT), avg_wind_comp=_s(avg_gs - tas), avg_wind_dir=_dir(mid.wind[0]),
        avg_wind_spd=f"{round(mid.wind[1]):03d}", gc_distance=_s(great_circle_nm(dep.pos, arr.pos)),
        route_distance=_s(plan.distance_nm), air_distance=_s(sum(x.tas * x.time_s for x in legs) / 3600),
        total_burn=_s(plan.burn_lb), cruise_tas=_s(tas), cruise_mach=f"{tas / 600:.2f}", passengers=pax,
        route=plan.route, route_ifps=plan.route, route_navigraph=plan.route, sid_ident=plan.sid or EMPTY,
        sid_trans=plan.sid_trans or EMPTY, star_ident=plan.star or EMPTY, star_trans=plan.star_trans or EMPTY)
    _airport(o["origin"], dep, plan.dep_rwy, wx)
    _airport(o["destination"], arr, plan.arr_rwy, wx)
    if alt:
        track = initial_bearing(arr.pos, alt.pos)
        _airport(o["alternate"], alt, pick_runway(alt, *wx.surface_wind(alt.ident)), wx)
        o["alternate"].update(
            cruise_altitude=str(min(plan.cruise_ft, (max(arr.elev_ft or 0, alt.elev_ft or 0) // 1000 + 3) * 1000)),
            distance=_s(alt_nm), gc_distance=_s(alt_nm), air_distance=_s(alt_nm), track_true=_s(track),
            track_mag=_s(norm360(track - arr.magvar_deg)), tas=_s(tas), gs=_s(tas), avg_wind_comp="P000", avg_wind_dir="000",
            avg_wind_spd="000", avg_tropopause=str(ISA_TROPOPAUSE_FT), avg_tdv="P00", ete=str(alt_s), burn=_s(alt_burn),
            route="DCT", route_ifps="DCT")
    else:
        o["alternate"] = EMPTY

    shape, rows = o["navlog"]["fix"][0], []
    for x in legs:
        p, row = x.point, copy.deepcopy(shape)
        mora = mora_at(grid, p.pos)
        row.update(
            ident=p.ident, name=p.name.upper(), type=p.kind, icao_region=p.region or EMPTY, region_code=p.region or EMPTY,
            frequency=p.freq or EMPTY, pos_lat=f"{p.pos.lat:.6f}", pos_long=f"{p.pos.lon:.6f}", stage=x.stage,
            via_airway=p.via or "DCT", is_sid_star="1" if p.proc else "0", distance=_s(x.dist_nm),
            track_true=_s(x.track), track_mag=_s(norm360(x.track - x.magvar)), heading_true=_s(x.heading),
            heading_mag=_s(norm360(x.heading - x.magvar)), altitude_feet=str(x.alt_ft),
            ind_airspeed=_s(x.tas / (1 + x.alt_ft / 1000 * 0.02)), true_airspeed=_s(x.tas), mach=f"{x.tas / 600:.2f}",
            mach_thousandths=f"{x.tas / 600:.2f}", wind_component=_s(x.gs - x.tas), groundspeed=_s(x.gs), time_leg=_s(x.time_s),
            time_total=_s(x.total_s), fuel_flow=_s(x.flow), fuel_leg=_s(x.burn), fuel_totalused=_s(x.total_burn),
            fuel_min_onboard=_s(max(0, takeoff - cont - x.total_burn)), fuel_plan_onboard=_s(max(0, takeoff - x.total_burn)),
            oat=_s(x.oat_c), oat_isa_dev=_s(x.oat_c - isa_temp_c(x.alt_ft)), wind_dir=_dir(x.wind[0]), wind_spd=_s(x.wind[1]),
            shear="0", tropopause_feet=str(ISA_TROPOPAUSE_FT), ground_height="0", mora=str(mora or 0),
            wind_data=_wind_data(shape["wind_data"], winds.profile(p.pos)))
        rows.append(row)
    o["navlog"]["fix"] = rows

    o["atc"].update(flightplan_text=fpl, route=atc_route, route_ifps=atc_route, callsign=cs, flight_type=ftype, flight_rules=rules,
                    initial_spd=spd, initial_spd_unit="N", initial_alt=fl, initial_alt_unit=unit, section18=other)
    o["aircraft"].update(icaocode=typ, icao_code=typ, base_type=typ, list_type=typ, name=ac.get("name") or typ, reg=reg,
                         equip=f"{wake}-{equip}", equip_category=wake, equip_navigation=nav_eq, equip_transponder=xpdr or "C",
                         max_passengers=_s(num("seats", 4)), internal_id=typ, is_custom="0")
    o["fuel"].update(taxi=_s(taxi), enroute_burn=_s(plan.burn_lb), contingency=_s(cont), alternate_burn=_s(alt_burn),
                     reserve=_s(reserve), min_takeoff=_s(takeoff), plan_takeoff=_s(takeoff), plan_ramp=_s(takeoff + taxi),
                     plan_landing=_s(takeoff - plan.burn_lb), avg_fuel_flow=_s(flow), max_tanks=_s(num("tanks", takeoff + taxi)))
    times = {f"{k}_{n}": str(v) for k in ("sched", "est") for n, v in clock.items()}
    times |= {f"{k}_block": str(taxi_out + ete + taxi_in) for k in ("sched", "est")}
    times |= {f"{k}_time_enroute": str(ete) for k in ("sched", "est")}
    o["times"].update(times, orig_timezone=_s(dep.pos.lon / 15), dest_timezone=_s(arr.pos.lon / 15), taxi_out=str(taxi_out),
                      taxi_in=str(taxi_in), reserve_time="2700", contfuel_time=_s(ete * 0.05),
                      endurance=_s(takeoff / flow * 3600 if flow else 0))
    mtow = _s(num("mtow") or zfw + takeoff + taxi)
    o["weights"].update(oew=_s(num("oew")), pax_count=pax, pax_count_actual=pax, bag_count="0", bag_count_actual="0", pax_weight="175",
                        bag_weight="0", cargo="0", payload=_s(payload), est_zfw=_s(zfw), est_tow=_s(zfw + takeoff),
                        est_ldw=_s(zfw + takeoff - plan.burn_lb), est_ramp=_s(zfw + takeoff + taxi), max_zfw=mtow, max_tow=mtow,
                        max_tow_struct=mtow, max_ldw=mtow)
    for key, node in (("orig", o["origin"]), ("dest", o["destination"]), ("altn", o["alternate"])):
        o["weather"][f"{key}_metar"], o["weather"][f"{key}_taf"] = node.get("metar", EMPTY), node.get("taf", EMPTY)
    o["text"]["plan_html"] = f"<div><pre>LOCAL FLIGHT PLAN {cs} {dep.ident}-{arr.ident}\n{fpl}</pre></div>"
    o["database_updates"]["metar_taf"] = str(now)
    o["api_params"].update(
        airline=airline or EMPTY, fltnum=flight, type=typ, orig=dep.ident, dest=arr.ident, route=plan.route, reg=reg,
        altn=alt.ident if alt else EMPTY, origrwy=plan.dep_rwy or EMPTY, destrwy=plan.arr_rwy or EMPTY, flightrules=rules.lower(),
        flighttype=ftype.lower(), date=str(out - out % 86400), dephour=str(out % 86400 // 3600 * 3600), depmin=str(out % 3600 // 60 * 60))
    return o


def fms_text(plan: Plan, cycle: str) -> str:
    """X-Plane 11/12 ``.fms`` (v1100). SID / STAR fixes are left out: X-Plane adds them itself."""
    code = {"apt": 1, "ndb": 2, "vor": 3, "wpt": 11}
    out = ["I", "1100 Version", f"CYCLE {cycle}", f"ADEP {plan.dep.ident}"]
    out += [f"DEPRWY RW{plan.dep_rwy}"] if plan.dep_rwy else []
    out += [f"SID {plan.sid}"] if plan.sid else []
    out += [f"SIDTRANS {plan.sid_trans}"] if plan.sid and plan.sid_trans else []
    out.append(f"ADES {plan.arr.ident}")
    out += [f"DESRWY RW{plan.arr_rwy}"] if plan.arr_rwy else []
    out += [f"STAR {plan.star}"] if plan.star else []
    out += [f"STARTRANS {plan.star_trans}"] if plan.star and plan.star_trans else []
    mid = [p for p in plan.points[1:-1] if not p.proc]
    out.append(f"NUMENR {len(mid) + 2}")

    def row(kind, ident, via, alt_ft, pos):
        return f"{kind} {ident} {via} {alt_ft:.6f} {pos.lat:.6f} {pos.lon:.6f}"
    out.append(row(1, plan.dep.ident, "ADEP", plan.dep.elev_ft or 0, plan.dep.pos))
    out += [row(code[p.kind], p.ident, "DRCT" if p.via == "DCT" else p.via, plan.cruise_ft, p.pos) for p in mid]
    out.append(row(1, plan.arr.ident, "ADES", plan.arr.elev_ft or 0, plan.arr.pos))
    return "\n".join(out) + "\n"
