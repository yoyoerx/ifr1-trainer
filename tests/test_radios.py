"""Unit tests for radios.py - COM/NAV tuning, transponder, station resolve."""

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from navmath import Point, destination, initial_bearing, norm360, reciprocal  # noqa: E402
from navdata.model import Airport, NavDatabase, Runway, VhfNavaid  # noqa: E402
from radios import (  # noqa: E402
    ComRadio,
    KeyTuner,
    NavReceiver,
    RadioStack,
    Transponder,
    morse_is_keyed,
    AudioPanel,
    IDENT_DOT_S,
    ident_segments,
    ident_slot,
    morse_pattern,
)


# --------------------------------------------------------------------------- #
# COM tuning
# --------------------------------------------------------------------------- #
def test_com_swap():
    c = ComRadio(118.000, 121.500)
    c.swap()
    assert (c.active_mhz, c.standby_mhz) == (121.500, 118.000)


def test_com_set_emergency():
    c = ComRadio(118.000, 126.700)
    c.set_emergency()
    assert c.active_mhz == 121.500 and c.standby_mhz == 118.000
    c.set_emergency()                       # already on 121.5 -> standby untouched
    assert c.active_mhz == 121.500 and c.standby_mhz == 118.000


def test_com_khz_knob_wraps_within_1mhz():
    c = ComRadio(standby_mhz=121.500)
    c.tune(khz=1)
    assert c.standby_mhz == pytest.approx(121.525)
    c = ComRadio(standby_mhz=121.975)
    c.tune(khz=1)
    assert c.standby_mhz == pytest.approx(121.000)     # wraps, MHz digit unchanged


def test_com_mhz_knob_wraps_within_band():
    c = ComRadio(standby_mhz=136.900)
    c.tune(mhz=1)
    assert int(c.standby_mhz) == 118                    # 136 -> 118, kHz digits kept
    assert c.standby_mhz == pytest.approx(118.900)
    c = ComRadio(standby_mhz=118.400)
    c.tune(mhz=-1)
    assert int(c.standby_mhz) == 136


# --------------------------------------------------------------------------- #
# NAV tuning / OBS
# --------------------------------------------------------------------------- #
def test_nav_khz_step_is_50():
    n = NavReceiver(standby_mhz=110.00)
    n.tune(khz=1)
    assert n.standby_mhz == pytest.approx(110.05)


def test_obs_wraps():
    n = NavReceiver()
    n.set_obs(350)
    n.turn_obs(20)
    assert n.obs_deg == pytest.approx(10.0)


# --------------------------------------------------------------------------- #
# station resolution
# --------------------------------------------------------------------------- #
@pytest.fixture
def db():
    d = NavDatabase(source="test")
    # a VOR-DME on 113.00 near (40, -74)
    d.add_vhf(VhfNavaid("ABE", Point(40.0, -74.0), 113.00, magvar_deg=-11.0,
                        name="ALLENTOWN", nav_class="VDHW"))
    # a far VOR sharing the frequency - should not win
    d.add_vhf(VhfNavaid("FAR", Point(10.0, -74.0), 113.00, nav_class="VDHW"))
    # a localizer on 110.30 off the departure end of RW04 at KTST
    rwy_thr = Point(40.00, -74.20)
    brg = 40.0
    loc_antenna = destination(rwy_thr, brg, 1.4)       # ~1.4 nm past the threshold
    d.add_vhf(VhfNavaid("ITST", loc_antenna, 110.30, nav_class="ITW", name="ILS RWY 04"))
    apt = Airport("KTST", Point(40.0, -74.19), elev_ft=200)
    apt.runways["RW04"] = Runway("RW04", rwy_thr, brg, length_ft=7000)
    d.add_airport(apt)
    return d


def test_resolve_picks_nearest_cofrequency_vor(db):
    n = NavReceiver(active_mhz=113.00)
    n.resolve(db, Point(40.1, -74.0))
    assert n.tuned and n.station_ident == "ABE"
    assert not n.is_localizer
    assert n.station_magvar == pytest.approx(-11.0)
    assert n.has_dme
    assert n.course_deg == n.obs_deg                    # VOR course follows the OBS


def test_resolve_localizer_pairs_runway_for_course_and_gs(db):
    n = NavReceiver(active_mhz=110.30)
    n.resolve(db, Point(40.05, -74.15))
    assert n.tuned and n.is_localizer
    assert n.loc_course_deg == pytest.approx(40.0, abs=0.5)
    assert n.course_deg == pytest.approx(40.0, abs=0.5)  # ignores OBS for a localizer
    assert n.has_gs
    thr, elev, ang = n.gs_ref
    assert elev == pytest.approx(200.0) and ang == pytest.approx(3.0)


def test_resolve_is_cached_until_frequency_changes(db):
    n = NavReceiver(active_mhz=113.00)
    n.resolve(db, Point(40.1, -74.0))
    n._resolved_freq = 999.0                            # force a re-resolve marker
    n.active_mhz = 110.30
    n.resolve(db, Point(40.05, -74.15))
    assert n.station_ident == "ITST"


def test_unresolved_frequency_clears_station(db):
    n = NavReceiver(active_mhz=116.55)
    n.resolve(db, Point(40.0, -74.0))
    assert not n.tuned and n.station_ident == ""


def test_nav_swap_forces_reresolve(db):
    n = NavReceiver(active_mhz=113.00, standby_mhz=110.30)
    n.resolve(db, Point(40.1, -74.0))
    assert n.station_ident == "ABE"
    n.swap()
    n.resolve(db, Point(40.05, -74.15))
    assert n.station_ident == "ITST"


def test_resolve_pi_localizer_uses_the_airport_station_declination(db):
    # A CIFP section P.I localizer (loc_bearing_deg + airport/runway_ident,
    # no magvar_deg of its own - real published courses are magnetic and need
    # the station declination, NOT zero, or the CDI reads persistently off-
    # centre even when the aircraft is right on the true extended centreline.
    rwy_thr = Point(40.12031388888889, -76.30285555555555)
    brg_mag = 77.0
    apt = Airport("KTST2", Point(40.12, -76.30), elev_ft=400, magvar_deg=-9.0)
    apt.runways["RW08"] = Runway("RW08", rwy_thr, brg_mag, length_ft=6900)
    d = NavDatabase(source="test")
    d.add_airport(apt)
    antenna = destination(rwy_thr, reciprocal(norm360(brg_mag - 9.0)), 1.2)
    d.add_vhf(VhfNavaid("ILNS", antenna, 108.70, nav_class="ILSW",
                        loc_bearing_deg=brg_mag, runway_ident="RW08", airport_ident="KTST2"))

    # a point on the TRUE extended centreline (course = published mag + magvar)
    on_course = destination(rwy_thr, reciprocal(norm360(brg_mag - 9.0)), 6.0)
    n = NavReceiver(active_mhz=108.70)
    n.resolve(d, on_course)
    assert n.is_localizer and n.loc_course_deg == pytest.approx(77.0)
    assert n.station_magvar == pytest.approx(-9.0)      # the airport's declination, not 0

    import instruments as instr
    dfl = instr.nav_head(n, on_course, 3000.0, 130.0, -9.0).deflection
    assert dfl == pytest.approx(0.0, abs=0.02)           # centred, not skewed by ~9 deg


def test_navaid_range_scales_with_class_and_altitude():
    from radios import _navaid_range_nm

    class N:
        def __init__(self, cls):
            self.nav_class = cls
            self.elev_ft = 0

    assert _navaid_range_nm(N("VTTW"), 5000) == pytest.approx(25.0)   # terminal
    assert _navaid_range_nm(N("VDLW"), 5000) == pytest.approx(40.0)   # low
    assert _navaid_range_nm(N("VDHW"), 3000) == pytest.approx(40.0)   # high, low tier
    assert _navaid_range_nm(N("VDHW"), 20000) == pytest.approx(130.0)  # high, FL200
    assert _navaid_range_nm(N("VDHW"), 50000) == pytest.approx(100.0)  # high, FL500
    # very low altitude -> radio line of sight, not the full service volume
    assert _navaid_range_nm(N("VDHW"), 900) < 40.0


def test_vor_times_out_when_leaving_its_service_volume():
    d = NavDatabase(source="test")
    d.add_vhf(VhfNavaid("LOW", Point(40.0, -74.0), 112.00, nav_class="VDLW"))  # 40 nm
    n = NavReceiver(active_mhz=112.00)
    n.resolve(d, destination(Point(40.0, -74.0), 90.0, 20.0), 6000.0)
    assert n.station_ident == "LOW"
    n.resolve(d, destination(Point(40.0, -74.0), 90.0, 60.0), 6000.0)   # now 60 nm out
    assert not n.tuned                                                  # dropped


def test_receiver_hands_off_between_cofrequency_vors():
    d = NavDatabase(source="test")
    a = Point(40.0, -74.0)
    b = destination(a, 90.0, 150.0)                       # 150 nm east, same freq
    d.add_vhf(VhfNavaid("AAA", a, 113.50, nav_class="VDLW"))
    d.add_vhf(VhfNavaid("BBB", b, 113.50, nav_class="VDLW"))
    n = NavReceiver(active_mhz=113.50)
    n.resolve(d, destination(a, 90.0, 15.0), 8000.0)
    assert n.station_ident == "AAA"
    n.resolve(d, destination(a, 90.0, 75.0), 8000.0)      # gap between the two SSVs
    assert not n.tuned
    n.resolve(d, destination(b, 270.0, 15.0), 8000.0)     # into BBB's area
    assert n.station_ident == "BBB"


def test_locked_station_has_hysteresis_at_the_edge():
    d = NavDatabase(source="test")
    d.add_vhf(VhfNavaid("EDG", Point(40.0, -74.0), 111.00, nav_class="VDLW"))  # 40 nm
    n = NavReceiver(active_mhz=111.00)
    n.resolve(d, destination(Point(40.0, -74.0), 90.0, 20.0), 6000.0)
    n.resolve(d, destination(Point(40.0, -74.0), 90.0, 43.0), 6000.0)  # just past 40 nm
    assert n.station_ident == "EDG"                                    # held (hysteresis)
    n.resolve(d, destination(Point(40.0, -74.0), 90.0, 50.0), 6000.0)  # well past
    assert not n.tuned


def test_localizer_only_received_inside_its_beam():
    """Two ILS on the same freq: you receive the one whose centreline you are on,
    not the geographically closer field."""
    d = NavDatabase(source="test")
    # localizer A: RW09 at (40.00, -75.00), antenna 1.4 nm east of the threshold
    thrA = Point(40.00, -75.00)
    d.add_vhf(VhfNavaid("IAAA", destination(thrA, 90.0, 1.4), 109.30, nav_class="ITW"))
    aA = Airport("KAAA", Point(40.0, -75.0), elev_ft=100)
    aA.runways["RW09"] = Runway("RW09", thrA, 90.0, length_ft=7000)
    d.add_airport(aA)
    # localizer B on the same freq, ~35 nm north, RW36
    thrB = Point(40.60, -75.00)
    d.add_vhf(VhfNavaid("IBBB", destination(thrB, 360.0, 1.4), 109.30, nav_class="ITW"))
    aB = Airport("KBBB", Point(40.6, -75.0), elev_ft=100)
    aB.runways["RW36"] = Runway("RW36", thrB, 360.0, length_ft=7000)
    d.add_airport(aB)

    n = NavReceiver(active_mhz=109.30)
    # on the RW09 final ~8 nm west of the threshold -> receives A
    n.resolve(d, destination(thrA, 270.0, 8.0))
    assert n.station_ident == "IAAA"
    # abeam KAAA but well off its centreline, 20 nm south of everything -> nothing
    n._resolved_freq = None
    n.resolve(d, Point(39.70, -75.00))
    assert not n.tuned


def test_resolve_prefers_the_full_ils_record_over_a_courseless_duplicate():
    """F74 (playtest, KJFK ILS/LOC 22R): an airport's ILS can legitimately
    appear twice under the same ident+frequency - once as the real Section
    P.I precision-approach record (course + runway), once as a plain
    Section D navaid-directory duplicate of the same transmitter with no
    course data at all. Picking by raw nearest-distance let the course-less
    duplicate win purely because it happened to sit closer; `resolve` then
    had to guess a runway pairing from the duplicate's own (not the real
    antenna's) position, which resolved to the wrong runway's course
    entirely - the autopilot then steered onto a nonsensical course the
    instant the CDI auto-switched to VLOC near the FAF. The complete record
    must always win, even when the duplicate is closer."""
    rwy_thr = Point(40.00, -74.00)
    brg = 220.0
    real_antenna = destination(rwy_thr, brg, 1.4)
    d = NavDatabase(source="test")
    apt = Airport("KDUP", Point(40.0, -73.98), elev_ft=100, magvar_deg=-12.0)
    apt.runways["RW22"] = Runway("RW22", rwy_thr, brg, length_ft=7000)
    d.add_airport(apt)
    # the real Section P.I record - correct course, but placed FARTHER away
    d.add_vhf(VhfNavaid("IDUP", real_antenna, 109.90, nav_class="ILSW",
                        loc_bearing_deg=brg, runway_ident="RW22", airport_ident="KDUP"))
    # a course-less Section D duplicate of the same ident+frequency, placed
    # CLOSER to the test point than the real antenna - nothing to disambiguate
    # it from the real one except the missing course data
    stub_pos = destination(rwy_thr, reciprocal(brg), 5.5)   # near the aircraft below
    d.add_vhf(VhfNavaid("IDUP", stub_pos, 109.90, nav_class="ITW"))

    n = NavReceiver(active_mhz=109.90)
    on_course = destination(rwy_thr, reciprocal(brg), 6.0)   # established on final
    n.resolve(d, on_course)
    assert n.is_localizer
    assert n.loc_course_deg == pytest.approx(220.0)         # the real record's course
    assert n._station.runway_ident == "RW22"


def test_resolve_disambiguates_parallel_runways_sharing_a_frequency():
    """F74: real airports legitimately reuse one ILS frequency between two
    runways whose beams point in different directions (never simultaneously
    receivable in reality, since the beams don't overlap where it matters -
    e.g. KJFK's 109.5 serves both 22R's course 221 and 04R's course 44). The
    front-or-back beam cone used to decide *receivability* is deliberately
    generous per station (it has to admit a genuine back-course approach),
    so both can independently pass it - `resolve` must still prefer whichever
    one the aircraft is actually established on, not whichever antenna is a
    few tenths of a mile closer."""
    d = NavDatabase(source="test")
    apt = Airport("KPAR", Point(40.0, -74.0), elev_ft=100, magvar_deg=0.0)
    # runway A: course 220, antenna near the aircraft's position below
    thrA = Point(40.00, -74.00)
    antA = destination(thrA, 220.0, 1.4)
    apt.runways["RW22"] = Runway("RW22", thrA, 220.0, length_ft=7000)
    # runway B: a parallel/crossing runway, course ~40 (near A's reciprocal),
    # antenna placed CLOSER to the test aircraft than A's real antenna
    thrB = Point(40.02, -74.05)
    antB = destination(thrB, 40.0, 0.3)
    apt.runways["RW04"] = Runway("RW04", thrB, 40.0, length_ft=7000)
    d.add_airport(apt)
    d.add_vhf(VhfNavaid("IPAR", antA, 109.70, nav_class="ILSW",
                        loc_bearing_deg=220.0, runway_ident="RW22", airport_ident="KPAR"))
    d.add_vhf(VhfNavaid("IPAR", antB, 109.70, nav_class="ILSW",
                        loc_bearing_deg=40.0, runway_ident="RW04", airport_ident="KPAR"))

    n = NavReceiver(active_mhz=109.70)
    # established on RW22's final, well aligned with A's front course
    on_a = destination(thrA, reciprocal(220.0), 6.0)
    n.resolve(d, on_a)
    assert n.is_localizer and n.loc_course_deg == pytest.approx(220.0)
    assert n._station.runway_ident == "RW22"


def test_resolve_prefers_the_full_ils_record_at_a_second_real_airport():
    """F74, second real-data confirmation: the course-less-duplicate pattern
    isn't a KJFK oddity - a scan of the loaded FAA CIFP+NASR data found it
    at 116 different airports (essentially every major ILS field). This one
    is KYIP (Willow Run, MI) RW23: a real Section P.I record (ident ILSW,
    109.5, course 232.7) and a course-less Section D duplicate that happens
    to share the same literal ident ("ILSW" is both the class-code-like
    string used elsewhere in this file for a *different* airport's stub and,
    coincidentally, KYIP's actual assigned ILS identifier). Numbers are the
    real published ones (not synthesised), reproduced via the synthetic
    fixture pattern the rest of this file uses rather than a live
    `navdata.load()` call, since the fetched FAA data isn't available in
    every environment this suite runs in."""
    d = NavDatabase(source="test")
    apt = Airport("KYIP", Point(42.240275, -83.531461), elev_ft=707, magvar_deg=-6.0)
    apt.runways["RW23"] = Runway("RW23", Point(42.244817, -83.519575), 233.0, length_ft=7543)
    d.add_airport(apt)
    # the real Section P.I record for RW23
    d.add_vhf(VhfNavaid("ILSW", Point(42.228722, -83.542567), 109.5, nav_class="ILSW",
                        loc_bearing_deg=232.7, runway_ident="RW23", airport_ident="KYIP"))
    # the real course-less Section D duplicate, same ident+frequency,
    # positioned closer to the approach path than the real antenna
    d.add_vhf(VhfNavaid("ILSW", Point(42.245803, -83.515864), 109.5, nav_class="ITW"))

    n = NavReceiver(active_mhz=109.5)
    on_course = destination(Point(42.244817, -83.519575), reciprocal(232.7), 6.0)
    n.resolve(d, on_course)
    assert n.is_localizer
    assert n.loc_course_deg == pytest.approx(232.7)          # the real record's course
    assert n._station.runway_ident == "RW23"


def test_resolve_prefers_the_gns_expected_station_on_a_reciprocal_runway_pair():
    """F75 (validation sweep: random approaches at major-metro airports,
    KIAD ILS 19L flagged a ~172 deg autopilot heading swing). The most
    common real-world frequency-sharing case isn't F74's parallel-runway
    oddity - it's one frequency shared between the two ENDS of the SAME
    runway (a standard, intentional FAA setup; only one end is ever really
    "on the air" at a time in reality, which this trainer's static navdata
    doesn't model). Real KIAD 110.1 numbers: ISGC (RW19L, course 190.7) and
    IIAD (RW01R, course 10.7, its exact reciprocal) sit almost exactly on
    the same physical line, so beam-alignment error alone can't reliably
    tell them apart - ordinary wind-drift noise in the aircraft's track was
    enough to make IIAD read (very slightly) better-aligned AND closer
    mid-approach, snapping the CDI onto the reciprocal course outright.
    Real geometry can't fully resolve this; what actually disambiguates it
    is the GNS's own knowledge of which station it staged the frequency
    for (`GpsNav.approach_ref`), threaded through as `prefer_ident` - that
    must win outright even when the other candidate is closer and (very
    slightly) better aligned."""
    d = NavDatabase(source="test")
    apt = Airport("KIAD", Point(38.94, -77.44), elev_ft=313, magvar_deg=-10.0)
    apt.runways["RW19L"] = Runway("RW19L", Point(38.955331, -77.435975), 191.0, length_ft=11500)
    apt.runways["RW01R"] = Runway("RW01R", Point(38.923756, -77.436447), 11.0, length_ft=11500)
    d.add_airport(apt)
    d.add_vhf(VhfNavaid("ISGC", Point(38.919947, -77.436506), 110.1, nav_class="ILSW",
                        loc_bearing_deg=190.7, runway_ident="RW19L", airport_ident="KIAD"))
    d.add_vhf(VhfNavaid("IIAD", Point(38.958575, -77.435925), 110.1, nav_class="ILSW",
                        loc_bearing_deg=10.7, runway_ident="RW01R", airport_ident="KIAD"))

    # ~9nm out on 19L's final, nudged 0.05nm off the exact centreline (the
    # kind of ordinary track noise a real crosswind-corrected approach has)
    # - just enough for IIAD to read very slightly better-aligned AND closer
    # than ISGC, flipping the pick to the wrong (reciprocal) station without
    # a hint. `bearing_deg` is magnetic (navdata/model.py); navmath's
    # destination()/reciprocal() work in true, hence the magvar conversion.
    true_course = norm360(191.0 - 10.0)              # magnetic runway heading -> true (magvar -10)
    base = destination(Point(38.955331, -77.435975), reciprocal(true_course), 9.0)
    on_19l_final = destination(base, norm360(true_course + 90.0), 0.05)

    unhinted = NavReceiver(active_mhz=110.1)
    unhinted.resolve(d, on_19l_final)
    assert unhinted._station.ident == "ISGC"                 # F93: right without a hint too (was IIAD)

    hinted = NavReceiver(active_mhz=110.1)
    hinted.resolve(d, on_19l_final, prefer_ident="ISGC")
    assert hinted._station.ident == "ISGC"                   # the GNS-expected station wins
    assert hinted.loc_course_deg == pytest.approx(190.7)

    # once locked onto the expected station, later hysteresis re-resolves
    # (e.g. the aircraft moving further) must not un-pick it either
    closer_still = destination(Point(38.955331, -77.435975), reciprocal(true_course), 6.0)
    hinted.resolve(d, closer_still, prefer_ident="ISGC")
    assert hinted._station.ident == "ISGC"


def test_the_other_runway_end_is_off_the_air_before_the_expected_localizer_is_in_range():
    """F89: KHGR 111.9 is IHGR (RW27) and IUYK (RW09). Inbound to 27, IUYK's antenna is the nearer
    one, so it alone was in range for the last mile and turned the autopilot onto the reciprocal."""
    d = NavDatabase(source="test")
    apt = Airport("KHGR", Point(39.7085, -77.7265), elev_ft=703, magvar_deg=-11.0)
    d.add_airport(apt)
    d.add_vhf(VhfNavaid("IHGR", Point(39.706506, -77.741906), 111.9, nav_class="ILSW",
                        loc_bearing_deg=271.5, runway_ident="RW27", airport_ident="KHGR"))
    d.add_vhf(VhfNavaid("IUYK", Point(39.710589, -77.710289), 111.9, nav_class="ILSW",
                        loc_bearing_deg=91.5, runway_ident="RW09", airport_ident="KHGR"))
    between, inside = Point(39.7251, -77.1795), Point(39.7586, -77.2150)

    r = NavReceiver(active_mhz=111.9)
    r.resolve(d, between, prefer_ident="IUYK")
    assert r.station_ident == "IUYK"
    r.resolve(d, between, prefer_ident="IHGR")      # also lets go of a station already received
    assert r.station_ident == "" and r.loc_course_deg is None
    r.resolve(d, inside, prefer_ident="IHGR")
    assert r.station_ident == "IHGR"


@pytest.mark.parametrize("duplicate", [False, True])
def test_the_runway_end_being_flown_is_received_with_no_approach_loaded(duplicate):
    """F93: positions and tracks from the flight log of 2026-12-30, ILS 27 at KHGR with nothing loaded
    in the GNS. The receiver changed between IHGR and IUYK eight times."""
    d = NavDatabase(source="test")
    d.add_airport(Airport("KHGR", Point(39.7085, -77.7265), elev_ft=703, magvar_deg=-11.0))
    for ident, pos, crs, rwy in (("IHGR", Point(39.706506, -77.741906), 271.5, "RW27"),
                                 ("IUYK", Point(39.710589, -77.710289), 91.5, "RW09")):
        if duplicate:                                # the course-less Section D record of the same antenna
            d.add_vhf(VhfNavaid(ident, pos, 111.9, nav_class="ILSW"))
        d.add_vhf(VhfNavaid(ident, pos, 111.9, nav_class="ILSW", loc_bearing_deg=crs, runway_ident=rwy,
                            airport_ident="KHGR"))
    r = NavReceiver(active_mhz=111.9)

    def ident(lat, lon, track_mag):
        r.resolve(d, Point(lat, lon), 4000.0, track_deg=norm360(track_mag - 11.0))
        return r.station_ident

    assert ident(39.7251, -77.1795, 324) == ""       # 27 is still out of range; 09 is not a substitute
    for lat, lon, trk in ((39.7471, -77.3848, 282), (39.7394, -77.4849, 272), (39.7357, -77.5172, 272),
                          (39.7301, -77.5600, 269), (39.7284, -77.5706, 269), (39.7162, -77.6669, 272),
                          (39.7149, -77.6776, 271), (39.7074, -77.7526, 274), (39.7038, -77.7913, 273)):
        assert ident(lat, lon, trk) == "IHGR"        # down final, over the runway, out the other side
    assert ident(39.7300, -77.7419, 360) in ("", "IHGR")   # abeam the antennas, out of both beams
    assert ident(39.7038, -77.7913, 273) == "IHGR"
    assert ident(39.7003, -77.8600, 91) == "IUYK"    # turned back toward runway 09
    assert ident(39.7070, -77.7600, 91) == "IUYK"
    assert ident(39.7284, -77.5706, 91) == "IUYK"    # over the field and away to the east: no change
    assert ident(39.7301, -77.5600, 180) == "IUYK"   # across the final of 27
    assert ident(39.7271, -77.5820, 271) == "IHGR"   # inbound to 27
    assert ident(39.7007, -77.8400, 91) == "IUYK"
    ident(39.7760, -77.7300, 91)                     # downwind for 27, 4 nm abeam the field
    assert r.loc_course_deg is None
    assert ident(39.7900, -77.5600, 91) == "IHGR"    # ... and back in the beam on that side


# --------------------------------------------------------------------------- #
# transponder
# --------------------------------------------------------------------------- #
def test_transponder_octal_digit_edit_wraps():
    t = Transponder(code=1200)
    t.edit_digit(3, 5)
    assert t.squawk == "1205"
    t.edit_digit(0, 7)
    assert t.squawk == "0205"                           # 1 -> (1+7)%8 = 0


def test_transponder_mode_cycle():
    t = Transponder(mode="ALT")
    t.cycle_mode(1)
    assert t.mode == "GND"
    t.cycle_mode(1)
    assert t.mode == "OFF"


def test_radiostack_resolves_both_navs(db):
    rs = RadioStack()
    rs.nav1.active_mhz = 113.00
    rs.nav2.active_mhz = 110.30
    rs.resolve(db, Point(40.05, -74.1))
    assert rs.nav1.station_ident == "ABE"
    assert rs.nav2.station_ident == "ITST" and rs.nav2.is_localizer


# --------------------------------------------------------------------------- #
# VLOC Morse ident (FINDINGS D8 remainder)                                    #
# --------------------------------------------------------------------------- #
def test_morse_pattern_known_letters():
    assert morse_pattern("A") == ".-"
    assert morse_pattern("SOS") == "... --- ..."
    assert morse_pattern("i08") == ".. ----- ---.."      # non A-Z0-9 dropped, none here


def test_morse_pattern_ignores_unknown_characters():
    assert morse_pattern("I-N") == ".. -."               # "-" isn't in the table


def test_morse_is_keyed_follows_the_dot_dash_timeline():
    # "A" -> ".-": dot(1u) gap(1u) dash(3u)
    dit = IDENT_DOT_S
    assert morse_is_keyed("A", 0.0)                       # inside the dot
    assert morse_is_keyed("A", dit * 0.5)
    assert not morse_is_keyed("A", dit * 1.5)              # inside the inter-symbol gap
    assert morse_is_keyed("A", dit * 2.5)                  # inside the dash (starts at 2u)
    assert not morse_is_keyed("A", dit * 5 + 0.1)          # into the trailing silence


def test_morse_is_keyed_false_for_an_empty_or_unresolved_ident():
    assert not morse_is_keyed("", 0.0)
    assert not morse_is_keyed("---", 0.0)
    assert ident_slot("", 0.0) is None


def test_ident_keying_is_inside_the_faa_standard():
    """F81, AC 00-31A par. 30: dots 0.100-0.125 s, dashes three dots, 5 s at most."""
    for ident in ("EMI", "BOS", "JFK", "YYY", "QQQ", "OJC", "IHGR"):
        segs = ident_segments(ident)
        dot = min(s for _, s in segs)
        assert 0.100 <= dot <= 0.125
        assert max(s for _, s in segs) == pytest.approx(3 * dot)
        assert sum(s for _, s in segs) <= 5.0 + 1e-9
    assert min(s for _, s in ident_segments("EMI")) == 0.125          # no faster than it has to be


def test_ident_is_sent_four_times_in_thirty_seconds():
    starts = [ident_slot("BOS", t / 10)[0] for t in range(300)]
    assert [starts.count(n) for n in range(4)] == [75] * 4
    assert not morse_is_keyed("A", 5.0) and morse_is_keyed("A", 7.5)
    # an ident longer than the period still gets a gap before it repeats
    assert morse_is_keyed("0123456789", 0.0)


def test_the_dme_period_is_silent_on_the_nav_receiver():
    """AC 00-31A par. 32: a co-located DME sends its ident in one of the VOR's periods."""
    assert [ident_slot("BOS", 7.5 * n, True) is None for n in range(8)] == [False, False, False, True] * 2


def test_nav_audio_selection_volume_and_ident_tone():
    a = AudioPanel()
    assert a.ident_level("nav1") == a.ident_level("nav2") == 0.0      # off until selected
    a.toggle("nav1")
    a.turn_volume("nav1", 2)
    assert a.ident_level("nav1") == pytest.approx(.6) and a.ident_level("nav2") == 0.0
    a.nav1_id = False                                                 # PUSH ID on the GNS
    assert a.hears("nav1") and a.ident_level("nav1") == 0.0
    a.toggle("nav2")
    assert a.ident_level("nav2") == .5
    a.turn_volume("nav2", -20)
    assert a.ident_level("nav2") == 0.0


# --------------------------------------------------------------------------- #
# the keyboard's frequency entry (F95)
# --------------------------------------------------------------------------- #
def _dial(which, digits):
    r = RadioStack()
    t = KeyTuner(r, which=which, open=True)
    for d in digits:
        t.type(d)
    return r, t


@pytest.mark.parametrize("which, digits, mhz", [
    ("com1", "1219", 121.9), ("com2", "12172", 121.725), ("com1", "121725", 121.725), ("com1", "118", 118.0),
    ("nav1", "1103", 110.3), ("nav2", "11035", 110.35)])
def test_a_typed_frequency_goes_to_standby(which, digits, mhz):
    r, t = _dial(which, digits)
    active = getattr(r, which).active_mhz
    assert t.accept() and not t.open
    assert (getattr(r, which).standby_mhz, getattr(r, which).active_mhz) == (mhz, active)


@pytest.mark.parametrize("which, digits", [("com1", "12"), ("com1", "137"), ("com1", "121730"), ("nav1", "1219"),
                                           ("nav1", "11033"), ("xpdr", "120")])
def test_a_wrong_entry_stays_open_and_says_so(which, digits):
    r, t = _dial(which, digits)
    before = (r.com1.standby_mhz, r.nav1.standby_mhz, r.xpdr.code)
    assert not t.accept() and t.open and t.text.endswith("?")
    assert before == (r.com1.standby_mhz, r.nav1.standby_mhz, r.xpdr.code)


def test_a_squawk_takes_four_octal_digits():
    r, t = _dial("xpdr", "49271")
    assert t.text == "XPDR 4271"                            # there is no 9 on a transponder
    assert t.accept() and r.xpdr.squawk == "4271"


def test_the_entry_shows_what_is_typed():
    _, t = _dial("com1", "1217")
    assert t.text == "COM1 STBY 121.7__"
    t.backspace()
    t.cycle()
    assert t.text == "COM2 STBY ___.___"
