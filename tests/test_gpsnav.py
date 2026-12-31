"""M8 - the GPS core is variant-independent; 530 / 430 are thin views.

Re-runs a slice of the navigator scenario suite against ``GpsNav`` directly
(no unit binding), checks the two ``Variant`` configs, and asserts the 430
view truncates a long flight-plan list to its smaller screen.
"""

import math
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

from navmath import Point, angle_diff, destination, great_circle_nm, initial_bearing  # noqa: E402
from navdata.model import (  # noqa: E402
    Airport,
    LegType,
    NavDatabase,
    PathPoint,
    Procedure,
    ProcedureLeg,
    Runway,
    VhfNavaid,
    Waypoint,
)
from gpsnav import GpsNav, Variant, VARIANT_430, VARIANT_530, VARIANT_530W  # noqa: E402
from ifr1 import Event, Mode  # noqa: E402
from gns530 import Gns530  # noqa: E402
from gns430 import Gns430  # noqa: E402
import render as render_mod  # noqa: E402

ALFA = Point(40.0, -74.0)
BRAVO = Point(40.5, -74.0)
CHAR = Point(41.0, -74.0)


@pytest.fixture
def db():
    d = NavDatabase(source="test")
    d.add_waypoint(Waypoint("ALFA", ALFA))
    d.add_waypoint(Waypoint("BRAVO", BRAVO))
    d.add_waypoint(Waypoint("CHAR", CHAR))
    d.add_vhf(VhfNavaid("OOO", Point(40.25, -74.0), 113.0))
    return d


# --------------------------------------------------------------------------- #
# the core does not fork
# --------------------------------------------------------------------------- #
def test_gpsnav_runs_the_scenario_without_a_unit_binding(db):
    g = GpsNav(db)                       # bare core, default variant
    g.load_flight_plan(["ALFA", "BRAVO", "CHAR"])
    g.update(Point(40.1, -74.0), 0.0, 120.0)
    assert g.fpl.to_wp.ident == "BRAVO"
    g.update(Point(40.55, -74.0), 0.0, 120.0)          # past BRAVO -> sequences
    assert g.fpl.to_wp.ident == "CHAR"
    ns = g.update(Point(41.05, -74.0), 0.0, 120.0)     # past CHAR -> SUSP at the end
    assert g.suspended and "SUSP" in ns.annunciators


def test_530_and_430_are_thin_views_over_the_same_core(db):
    assert issubclass(Gns530, GpsNav) and issubclass(Gns430, GpsNav)
    g530, g430 = Gns530(db), Gns430(db)
    assert g530.variant is VARIANT_530
    assert g430.variant is VARIANT_430
    # identical avionics: same NavState from the same inputs
    for g in (g530, g430):
        g.load_flight_plan(["ALFA", "BRAVO", "CHAR"])
    a = g530.update(Point(40.2, -74.05), 10.0, 130.0)
    b = g430.update(Point(40.2, -74.05), 10.0, 130.0)
    assert (a.dtk, a.xtk_nm, a.to_ident, a.mode) == (b.dtk, b.xtk_nm, b.to_ident, b.mode)


# --------------------------------------------------------------------------- #
# variant view config
# --------------------------------------------------------------------------- #
def test_430_screen_is_shorter_than_the_530():
    assert VARIANT_430.screen_rows < VARIANT_530.screen_rows
    assert VARIANT_430.bezel_aspect > VARIANT_530.bezel_aspect   # wider / shorter
    assert VARIANT_430.short == "430" and VARIANT_530.short == "530"


def test_the_430_front_is_drawn_to_its_variant():
    import gns430_bezel
    assert VARIANT_430.screen_frac == pytest.approx(gns430_bezel.SCREEN, abs=1e-3)
    assert VARIANT_430.bezel_aspect == pytest.approx(gns430_bezel.ASPECT)


def test_visible_fpl_rows_truncates_for_the_430():
    n = 18
    assert render_mod.visible_fpl_rows(n, VARIANT_530.screen_rows) == VARIANT_530.screen_rows
    assert render_mod.visible_fpl_rows(n, VARIANT_430.screen_rows) == VARIANT_430.screen_rows
    # a short plan is shown in full on either unit
    assert render_mod.visible_fpl_rows(3, VARIANT_430.screen_rows) == 3
    # a tighter pixel budget wins over screen_rows
    assert render_mod.visible_fpl_rows(n, VARIANT_530.screen_rows, space_rows=4) == 4


def test_custom_variant_flows_through_unchanged(db):
    tiny = Variant(name="TINY", short="t", screen_rows=2, screen_px=(80, 40),
                   bezel_aspect=2.0,
                   screen_frac=(0.1, 0.1, 0.6, 0.8))
    g = GpsNav(db, variant=tiny)
    g.load_flight_plan(["ALFA", "BRAVO", "CHAR"])
    assert g.variant.screen_rows == 2
    assert render_mod.visible_fpl_rows(len(g.fpl), g.variant.screen_rows) == 2


# --------------------------------------------------------------------------- #
# the 430 view renders headless
# --------------------------------------------------------------------------- #
def test_430_gps_layout_draws_and_truncates(db):
    import pygame
    import sim_model as simmod
    import main as main_mod

    pygame.init()
    surf = pygame.display.set_mode((1000, 640))
    try:
        g = Gns430(db)
        g.load_flight_plan(["ALFA", "BRAVO", "CHAR"])
        # pad the plan well past the 430's row count
        from gpsnav import PlanWaypoint
        for i in range(15):
            g.fpl.append(PlanWaypoint(f"X{i:02d}", Point(41.0 + i * 0.1, -74.0)))
        sim = simmod.SimModel(pos=Point(40.1, -74.0), heading_deg=0.0, tas_kt=120.0)
        nav, panel, st = main_mod.step_once(g, sim, 0.1, autopilot=False, magvar=0.0)
        sc = render_mod.Scene(own=st, nav=nav, panel=panel, gns=g, db=db,
                              variant=g.variant, map_range_nm=20.0)
        render_mod.Renderer(surf).draw(sc)              # must not raise
        assert render_mod.visible_fpl_rows(len(g.fpl), g.variant.screen_rows) == 5
    finally:
        pygame.quit()


# --------------------------------------------------------------------------- #
# PROC > Activate Approach / Vectors-To-Final on a real-world RNAV approach
# --------------------------------------------------------------------------- #
# KFDK RNAV (GPS) RWY 23 (CIFP "R23-Z"), MULRR transition, transcribed from the
# FAA CIFP for AIRAC 2611 so the test runs without the gitignored nav data.
# Pilot's Guide sec.6 p.6-2: activating an approach "proceed[s] directly to the
# 'approach' portion (for a full approach, directly to the initial approach
# fix)" - a Direct-To from present position, not a join of the stale prior leg.
KFDK_FIX = {
    "BINNS": Point(39.78506111111111, -77.01099444444445),   # enroute fix before the IAF
    "MULRR": Point(39.63142222222222, -77.33569722222222),   # IAF
    "GISGE": Point(39.559955555555554, -77.21453055555556),  # IAF / IF
    "SHUEY": Point(39.48205277777778, -77.30060277777777),   # FAF
    "BIYAS": Point(39.3742, -77.41938055555556),
    "FEDIT": Point(39.29250277777778, -77.29651666666666),
}
KFDK_EMI = Point(39.49500833333333, -76.97857222222223)
KFDK_RW23 = Point(39.4205, -77.36843888888889)               # LTP, elev 283 ft
KFDK_FPAP = Point(39.40625277777777, -77.38412222222223)


def _kfdk_db():
    d = NavDatabase(source="test")
    for ident, pos in KFDK_FIX.items():
        d.add_waypoint(Waypoint(ident, pos))
    d.add_vhf(VhfNavaid("EMI", KFDK_EMI, 117.9, magvar_deg=-8.0, nav_class="VTHW"))
    d.add_airport(Airport("KFDK", Point(39.41702222222222, -77.37473333333332), elev_ft=309,
                          runways={"RW23": Runway("RW23", KFDK_RW23, 228.0, length_ft=5819,
                                                  elev_ft=283)}))
    T = LegType
    d.add_procedure(Procedure(
        airport="KFDK", ident="R23-Z", kind="approach", route_type="R",
        transitions={
            "MULRR": (ProcedureLeg(10, T.IF, fix_ident="MULRR", is_iaf=True),
                      ProcedureLeg(20, T.TF, fix_ident="GISGE", is_iaf=True, alt_desc="+", alt1_ft=2800)),
            "": (ProcedureLeg(10, T.IF, fix_ident="GISGE", alt_desc="+", alt1_ft=2800),
                 ProcedureLeg(20, T.TF, fix_ident="SHUEY", is_faf=True, alt_desc="+", alt1_ft=1900),
                 ProcedureLeg(30, T.TF, fix_ident="RW23", is_map=True, is_flyover=True, alt1_ft=333,
                              vertical_angle_deg=-3.0),
                 ProcedureLeg(40, T.CA, course_mag=228.5, alt_desc="+", alt1_ft=690),
                 ProcedureLeg(50, T.DF, fix_ident="BIYAS"),
                 ProcedureLeg(60, T.TF, fix_ident="FEDIT"),
                 ProcedureLeg(70, T.TF, fix_ident="EMI", is_flyover=True, alt_desc="+", alt1_ft=3000),
                 ProcedureLeg(80, T.HM, fix_ident="EMI", turn="R", course_mag=297.6, distance_nm=6.0,
                              alt_desc="+", alt1_ft=3000)),
        }))
    d.path_points[("KFDK", "R23-Z")] = PathPoint("KFDK", "R23-Z", "RW23", "W23A", KFDK_RW23, 3.0, 50.0,
                                                 KFDK_FPAP, 106.75)
    d.approach_service[("KFDK", "R23-Z")] = frozenset({"LPV", "LNAV/VNAV", "LNAV"})
    return d


def _kfdk(variant=VARIANT_530W):
    """EMI -> BINNS -> KFDK with RNAV 23 (MULRR transition) loaded, still flying
    the enroute EMI -> BINNS leg (the approach not yet activated)."""
    g = GpsNav(_kfdk_db(), variant=variant)
    assert g.load_flight_plan(["EMI", "BINNS"]) == []
    assert g.load_procedure("KFDK", "R23-Z", "MULRR") > 0
    idents = [w.ident for w in g.fpl.waypoints]
    assert idents[:6] == ["EMI", "BINNS", "MULRR", "GISGE", "SHUEY", "RW23"]
    assert g.fpl.to_wp.ident == "BINNS"
    return g


def _proc_activate(g, option):
    """PROC key > highlight ``option`` > ENT, the way the pilot does it."""
    assert g.begin_proc_select()
    opts = g._proc_dialog.options
    g._proc_dialog.sel = opts.index(option)
    g.handle_event(Event(mode=Mode.FMS1, pressed=("ENT",)))
    assert g._proc_dialog is None


def _final_course():
    return initial_bearing(KFDK_FIX["SHUEY"], KFDK_RW23)


def _on_gp_alt(pos, offset_ft=0.0):
    """Altitude on the W23A 3.00 deg glidepath (283 ft LTP + 50 ft TCH) at ``pos``."""
    import math
    d = great_circle_nm(pos, KFDK_RW23)
    return 283.0 + 50.0 + d * 6076.115 * math.tan(math.radians(3.0)) + offset_ft


def test_kfdk_activate_approach_goes_direct_to_the_iaf_from_present_position():
    g = _kfdk()
    vectored = destination(KFDK_FIX["MULRR"], 120.0, 12.0)      # vectored well south of BINNS->MULRR
    g.update(vectored, 270.0, 120.0, 1.0)
    _proc_activate(g, "ACTIVATE APPROACH")
    assert g.dto is not None and g.dto.target.ident == "MULRR"
    assert g.dto.origin == vectored
    assert g.dto.course == pytest.approx(initial_bearing(vectored, KFDK_FIX["MULRR"]))
    stale_leg = initial_bearing(KFDK_FIX["BINNS"], KFDK_FIX["MULRR"])
    assert abs(angle_diff(g.dto.course, stale_leg)) > 30.0       # not the BINNS->MULRR course
    assert g._restart_confirm is None                            # first activation: no Restart? window
    assert not g.suspended
    assert "APPROACH ACTIVE: MULRR" in g.peek_messages()
    ns = g.update(destination(vectored, g.dto.course, 1.0), g.dto.course, 120.0, 1.0)
    assert ns.to_ident == "MULRR" and abs(ns.xtk_nm) < 0.05     # centred on the direct course


def test_kfdk_activate_approach_resumes_the_procedure_after_the_iaf():
    g = _kfdk()
    start = destination(KFDK_FIX["MULRR"], 120.0, 12.0)
    g.update(start, 270.0, 120.0, 1.0)
    _proc_activate(g, "ACTIVATE APPROACH")
    crs = g.dto.course
    g.update(destination(KFDK_FIX["MULRR"], crs, 0.2), crs, 120.0, 1.0)   # just past MULRR
    assert g.dto is None
    assert g.fpl.from_wp.ident == "MULRR" and g.fpl.to_wp.ident == "GISGE"


def test_kfdk_vectors_to_final_gives_the_final_approach_course():
    """"With 'vectors to final' selected, the CDI needle remains off center until the aircraft is established on the final
    approach course" (530 guide sec. 6.5): not a direct-to from where the airplane is."""
    g = _kfdk()
    inbound = initial_bearing(KFDK_FIX["GISGE"], KFDK_FIX["SHUEY"])
    base = destination(KFDK_FIX["SHUEY"], inbound + 180.0 + 60.0, 6.0)
    g.update(base, 220.0, 120.0, 1.0)
    _proc_activate(g, "ACTIVATE VECTORS-TO-FINAL")
    assert g.dto.target.ident == "SHUEY" and g.dto.vtf
    assert abs(angle_diff(g.dto.course, inbound)) < 0.2
    assert "VECTORS-TO-FINAL" in g.peek_messages()
    ns = g.update(base, 220.0, 120.0, 1.0)
    assert abs(ns.xtk_nm) == pytest.approx(6.0 * math.sin(math.radians(60.0)), abs=0.05) and ns.to_ident == "SHUEY"
    crs = g.dto.course
    ns = g.update(destination(KFDK_FIX["SHUEY"], crs + 180.0, 3.0), crs, 120.0, 1.0)
    assert abs(ns.xtk_nm) < 0.02
    g.update(destination(KFDK_FIX["SHUEY"], crs, 0.2), crs, 120.0, 1.0)  # past the FAF
    assert g.dto is None and g.fpl.to_wp.ident == "RW23"                # on to the runway


@pytest.mark.parametrize("variant, susp", [(None, True), (VARIANT_530, False)])
def test_kfdk_vectors_to_final_activated_past_the_faf(variant, susp):
    """500W guide p. 118: SUSP on the FROM side, until on the TO side within full-scale deflection. The 530 has no such rule."""
    g = _kfdk(variant) if variant else _kfdk()
    fin = _final_course()
    abeam = destination(destination(KFDK_FIX["SHUEY"], fin, 2.0), fin + 90.0, 4.0)
    g.update(abeam, fin + 180.0, 120.0, 1.0)
    _proc_activate(g, "ACTIVATE VECTORS-TO-FINAL")
    ns = g.update(abeam, fin + 180.0, 120.0, 1.0)
    assert ("SUSP" in ns.annunciators) == susp and (ns.to_from == "FROM") == susp
    if not susp:
        assert ns.to_ident == "RW23"
        return
    out = destination(destination(KFDK_FIX["SHUEY"], fin + 180.0, 5.0), fin + 90.0, 4.0)
    assert "SUSP" in g.update(out, fin + 180.0, 120.0, 1.0).annunciators      # on the TO side, but not yet near the course
    ns = g.update(destination(KFDK_FIX["SHUEY"], g.dto.course + 180.0, 4.0), fin, 120.0, 1.0)
    assert "SUSP" not in ns.annunciators and ns.to_ident == "SHUEY" and ns.to_from == "TO"


def _fly_toward(g, fix, crs, dists):
    out = []
    for d in dists:
        pos = destination(fix, crs + 180.0, d)
        ns = g.update(pos, crs, 120.0, 1.0)
        out.append((ns.service, g.glidepath(_on_gp_alt(pos)).valid, ns.cdi_scale_nm))
    return out


def test_kfdk_lpv_arms_within_2nm_of_the_faf_after_vectors_to_final():
    """Regression: VTF is a course to the FAF, which leaves ``fpl.active`` on the
    enroute leg; the 2 nm-from-FAF check must still see the FAF leg as active,
    or LPV never annunciates and the glidepath stays flagged until the FAF."""
    g = _kfdk()
    base = destination(KFDK_FIX["SHUEY"], _final_course() + 180.0 + 30.0, 8.0)
    g.update(base, 220.0, 120.0, 1.0)
    _proc_activate(g, "ACTIVATE VECTORS-TO-FINAL")
    crs = g.dto.course
    (far_svc, far_gp, far_scale), (near_svc, near_gp, near_scale) = _fly_toward(
        g, KFDK_FIX["SHUEY"], crs, (4.0, 1.5))
    assert far_svc == "TERM" and not far_gp                      # outside 2 nm: not armed yet
    assert near_svc == "LPV" and near_gp                         # inside 2 nm: LPV, glidepath live
    assert near_scale < far_scale                                # CDI tightening toward approach scale
    pos = destination(KFDK_FIX["SHUEY"], crs + 180.0, 1.5)
    assert g.glidepath(_on_gp_alt(pos, -200.0)).vdev > 0.3       # below the path: fly up


def test_kfdk_lpv_arms_within_2nm_of_the_faf_on_the_full_approach():
    g = _kfdk()
    start = destination(KFDK_FIX["MULRR"], 300.0, 5.0)
    g.update(start, 120.0, 120.0, 1.0)
    _proc_activate(g, "ACTIVATE APPROACH")
    crs = g.dto.course
    g.update(destination(KFDK_FIX["MULRR"], crs, 0.2), crs, 120.0, 1.0)   # sequence MULRR
    leg = initial_bearing(KFDK_FIX["MULRR"], KFDK_FIX["GISGE"])
    g.update(destination(KFDK_FIX["GISGE"], leg, 0.2), leg, 120.0, 1.0)  # sequence GISGE
    assert g.fpl.to_wp.ident == "SHUEY"
    leg = initial_bearing(KFDK_FIX["GISGE"], KFDK_FIX["SHUEY"])
    (far_svc, far_gp, _), (near_svc, near_gp, _) = _fly_toward(g, KFDK_FIX["SHUEY"], leg, (4.0, 1.5))
    assert far_svc == "TERM" and not far_gp
    assert near_svc == "LPV" and near_gp


def test_kfdk_vtf_on_a_non_waas_530_has_no_glidepath():
    g = _kfdk(VARIANT_530)
    base = destination(KFDK_FIX["SHUEY"], _final_course() + 180.0 + 30.0, 8.0)
    g.update(base, 220.0, 120.0, 1.0)
    _proc_activate(g, "ACTIVATE VECTORS-TO-FINAL")
    assert g.dto is not None and g.dto.target.ident == "SHUEY"
    pos = destination(KFDK_FIX["SHUEY"], g.dto.course + 180.0, 1.5)
    ns = g.update(pos, g.dto.course, 120.0, 1.0)
    assert ns.service == "" and not g.glidepath(_on_gp_alt(pos)).valid


def test_kfdk_reactivating_after_activate_approach_asks_to_restart():
    """Regression: PROC > Activate Approach is now a Direct-To the IAF, which
    leaves ``fpl.active`` on the enroute leg; pressing Activate again before
    the MAP must still count as "the approach currently being flown" and show
    the Restart Approach confirmation (Pilot's Guide p.62)."""
    g = _kfdk()
    vectored = destination(KFDK_FIX["MULRR"], 120.0, 12.0)
    g.update(vectored, 270.0, 120.0, 1.0)
    _proc_activate(g, "ACTIVATE APPROACH")
    assert g._restart_confirm is None and g.dto.target.ident == "MULRR"
    _proc_activate(g, "ACTIVATE VECTORS-TO-FINAL")
    assert g._restart_confirm == {"vtf": True}


# -- what the 530W does otherwise (500W Pilot's Guide 190-00357-00) --------------------------------------
def test_530w_waas_off_flies_lnav_only():
    g = _kfdk()
    assert g.published_service("KFDK", "R23-Z") == ("LPV", g.db.path_points[("KFDK", "R23-Z")].ref_path_id)
    g.cursor.go_to("AUX", "Setup 2")
    for keys, inner in ((("KNOB",), 0), (("ENT",), 0), ((), 1), ((), -1), (("ENT",), 0)):
        g.handle_event(Event(mode=Mode.FMS1, pressed=keys, inner=inner))
    assert g.waas_on is False and g.aux_open == "SBAS Selection"
    assert g.published_service("KFDK", "R23-Z") == ("LNAV", "")
    g.update(destination(KFDK_FIX["SHUEY"], 90.0, 6.0), 220.0, 120.0, 1.0)
    _proc_activate(g, "ACTIVATE VECTORS-TO-FINAL")
    crs = g.dto.course
    assert _fly_toward(g, KFDK_FIX["SHUEY"], crs, (1.5,))[0][:2] == ("LNAV", False)


def test_530w_counts_the_seconds_to_a_turn():
    g = _kfdk()
    g.cancel_direct_to()
    leg = initial_bearing(KFDK_FIX["MULRR"], KFDK_FIX["GISGE"])
    i = next(i for i, w in enumerate(g.fpl.waypoints) if w.ident == "GISGE")
    g.fpl.active = i
    seen = []
    for d in (3.0, 2.0, 1.5, 1.2, 1.0, 0.8, 0.6, 0.5, 0.4):
        ns = g.update(destination(KFDK_FIX["GISGE"], leg + 180.0, d), leg, 120.0, 1.0)
        if ns.to_ident == "GISGE":
            seen.append(ns.turn_in_s)
    assert seen == sorted(seen, reverse=True) and seen[0] > 40.0
    assert ns.turn_deg is None or abs(ns.turn_deg) < 180.0
