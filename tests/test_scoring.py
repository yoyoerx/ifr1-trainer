"""Grading of each approach: when one begins and ends, what counts, and the FAA-S-ACS-8C tolerances."""

import math
import os
import sys
from types import SimpleNamespace as NS

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

import scoring  # noqa: E402
from navmath import Point, destination  # noqa: E402
from scoring import Final, Needle, Sample, ScoreTracker  # noqa: E402
from test_gpsnav import _kfdk  # noqa: E402

RWY = Point(40.0, -76.0)                                     # lands to the east, at 500 ft
FAF = destination(RWY, 270.0, 5.0)
LOADED = Final("KTST RNAV 09", FAF, RWY, 500.0, "GPS", faf_index=3, map_index=4, floors={2: ("INTER", 3000), 3: ("FAFFY", 2100)})
ILS = Final("ILS ITST", FAF, RWY, 500.0, "VLOC")
DT = 0.5


def _path_ft(to_go):
    return 550.0 + max(to_go, 0.0) * 6076.115 * math.tan(math.radians(3.0))


def _fly(t, start=7.0, stop=0.05, *, final=LOADED, course=0.0, glide=0.0, alt=_path_ft, to=None, source=None, steering="by hand"):
    """Fly straight in at 90 kt from ``start`` to ``stop`` nm before the runway. ``course``, ``glide`` and ``alt`` are
    values, or functions of the distance to go."""
    def at(v, d):
        return v(d) if callable(v) else v

    d = start
    while d > stop:
        t.sample(Sample(DT, destination(RWY, 270.0 if d >= 0 else 90.0, abs(d)), at(alt, d), 90.0, 90.0, 90.0, -480.0,
                        to_index=(3 if d > 5.0 else 4) if to is None else to, final=final, source=source or final.source,
                        course=at(course, d), glide=at(glide, d), steering=steering))
        d -= 90.0 * DT / 3600.0


def _touch(t, status="LANDED", final=LOADED, n=1):
    for _ in range(n):
        t.sample(Sample(DT, RWY, 500.0, 90.0, 80.0, 80.0, -300.0, to_index=4, final=final, source=final.source, ground=status))


def _only(t):
    results = t.finish()
    assert len(results) == 1, [r.headline() for r in results]
    return results[0]


def test_a_centered_approach_to_a_landing_scores_100():
    t = ScoreTracker()
    _fly(t)
    _touch(t)
    r = _only(t)
    assert (r.score, r.ending, r.within) == (100, "landed", True)
    assert r.fixes[0][0] == "FAFFY" and r.steering == (("by hand", 1.0),)


def test_time_on_the_ground_after_landing_changes_nothing():
    a, b = ScoreTracker(), ScoreTracker()
    for t, n in ((a, 1), (b, 2000)):
        _fly(t, course=0.3)
        _touch(t, n=n)
    assert _only(a) == _only(b)


def test_vectors_and_the_way_to_the_final_are_not_graded():
    t = ScoreTracker()
    _fly(t, start=30.0, course=lambda d: 1.0 if d > 5.01 else 0.0)     # needle at the stop until the final approach fix
    _touch(t)
    assert _only(t).score == 100


def test_a_flight_without_an_approach_has_no_grade():
    t = ScoreTracker()
    for i in range(500):
        t.sample(Sample(DT, destination(RWY, 0.0, 20 + i * 0.01), 5000.0, 0.0, 90.0, 90.0, 0.0, course=1.0))
    assert t.finish() == []


def test_passing_over_the_final_on_the_way_to_an_earlier_fix_is_not_an_approach():
    t = ScoreTracker()
    _fly(t, stop=-3.0, alt=3000.0, to=2)
    assert t.finish() == []


@pytest.mark.parametrize("held, low, high", [(0.0, 100, 100), (0.25, 89, 91), (0.74, 70, 71), (0.8, 0, 0)])
def test_70_points_is_the_edge_of_three_quarter_scale(held, low, high):
    assert low <= Needle.grade([(DT, held)] * 200).points <= high


def test_a_moment_outside_is_forgiven_but_a_while_is_not():
    blip = Needle.grade([(DT, 0.1)] * 200 + [(DT, 0.9)] * 3)
    a_while = Needle.grade([(DT, 0.1)] * 200 + [(DT, 0.9)] * 20)
    assert blip.points >= 70 > a_while.points > 50


def test_one_item_outside_keeps_the_approach_outside():
    t = ScoreTracker()
    _fly(t, glide=lambda d: 0.9 if 2.0 < d < 3.0 else 0.0)
    _touch(t)
    r = _only(t)
    assert r.course.points == 100 and r.score == r.glidepath.points < 70 and r.glidepath.outside_s == pytest.approx(40.0, abs=1.0)
    assert "(low), outside 3/4 scale for 40 s" in "\n".join(r.lines())


def test_the_last_200_ft_are_flown_by_eye():
    t = ScoreTracker()
    _fly(t, course=lambda d: 1.0 if _path_ft(d) < 695.0 else 0.0)
    _touch(t)
    assert _only(t).score == 100


def test_a_missed_approach_is_graded_down_to_its_lowest_point():
    t = ScoreTracker()
    _fly(t, stop=0.7, glide=0.1)
    _fly(t, start=0.7, stop=-2.0, course=1.0, glide=None, alt=lambda d: _path_ft(0.7) + (0.7 - d) * 700.0)
    r = _only(t)
    assert r.ending == "missed approach" and r.within and r.lowest_ft == pytest.approx(273.0, abs=5.0)


def test_sequencing_past_the_missed_approach_point_ends_it():
    t = ScoreTracker()
    _fly(t, stop=0.3, alt=1000.0)
    _fly(t, start=0.3, stop=0.1, alt=1000.0, to=5)
    assert [r.ending for r in t.results] == ["missed approach"]


def test_each_approach_gets_its_own_grade():
    t = ScoreTracker()
    _fly(t, course=0.5)
    t.new_attempt()
    _fly(t)
    _touch(t)
    first, second = t.finish()
    assert first.ending == "restarted" and first.score < second.score == 100


def test_being_moved_counts_as_a_restart_even_if_nobody_says_so():
    t = ScoreTracker()
    _fly(t, stop=2.0)
    _fly(t)
    _touch(t)
    assert [r.ending for r in t.finish()] == ["restarted", "landed"]


def test_a_crash_scores_zero():
    t = ScoreTracker()
    _fly(t, stop=0.3)
    _touch(t, "CRASHED")
    r = _only(t)
    assert r.score == 0 and r.ending == "crashed"


def test_crossing_a_fix_too_low():
    t = ScoreTracker()
    _fly(t, alt=lambda d: min(_path_ft(d), 1900.0), glide=None)        # 200 ft under the 2,100 ft of FAFFY
    _touch(t)
    r = _only(t)
    assert not r.within and "FAFFY at 1,900 ft (lowest allowed 2,100)" in "\n".join(r.lines())


def test_on_vectors_only_the_final_approach_fix_counts():
    t = ScoreTracker()
    for to, vectors in ((2, True), (3, True)):
        t.sample(Sample(DT, destination(RWY, 270.0, 6.0), 2200.0, 90.0, 90.0, 90.0, 0.0, to_index=to, vectors=vectors, final=LOADED))
    _fly(t, start=5.9)
    _touch(t)
    assert [f[0] for f in _only(t).fixes] == ["FAFFY"]


def test_an_ils_flown_with_the_cdi_on_gps_is_outside():
    t = ScoreTracker()
    _fly(t, final=Final("KTST ILS 09", FAF, RWY, 500.0, "VLOC", 3, 4), source="GPS")
    _touch(t)
    r = _only(t)
    assert not r.within and "CDI on GPS" in r.faults[0]


def test_losing_the_needle_and_going_on():
    t = ScoreTracker()
    _fly(t, course=lambda d: None if d < 3.0 else 0.0, glide=None)
    _touch(t)
    r = _only(t)
    assert not r.within and "flagged" in r.faults[0]


def test_an_ils_that_was_never_loaded_is_graded_from_the_receiver():
    rx = NS(is_localizer=True, station_ident="ITST", station_magvar=-10.0, course_deg=100.0, gs_ref=(RWY, 500.0, 3.0))
    f = scoring.ils_final(rx)
    assert f.name == "ILS ITST" and f.source == "VLOC" and f.start.lon == pytest.approx(FAF.lon, abs=0.001)
    t = ScoreTracker()
    _fly(t, final=f, to=-1)
    _touch(t)
    assert _only(t).score == 100


def test_circling_to_land():
    t = ScoreTracker()
    _fly(t, stop=1.0, alt=lambda d: max(1000.0, _path_ft(d)), glide=None)
    for i in range(100):                                     # turns back, low and close to the field
        t.sample(Sample(DT, destination(RWY, 270.0, 1.0 - i * 0.01), 1000.0, 270.0, 90.0, 90.0, 0.0, to_index=4, final=LOADED, course=1.0))
    _touch(t)
    r = _only(t)
    assert r.ending == "landed after circling" and r.within


def test_turning_away_far_out_is_broken_off():
    t = ScoreTracker()
    _fly(t, stop=3.5, alt=2400.0)
    t.sample(Sample(DT, destination(RWY, 270.0, 3.5), 2400.0, 270.0, 90.0, 90.0, 0.0, to_index=4, final=LOADED, course=1.0))
    assert [r.ending for r in t.results] == ["broken off 3.5 nm from the runway"]


def test_the_loaded_approach_gives_the_fixes_and_their_altitudes():
    g = _kfdk()
    f = scoring.loaded_final(g)
    assert f.name == "KFDK R23-Z" and f.source == "GPS" and f.elev_ft == 283.0
    assert (g.fpl.waypoints[f.faf_index].ident, g.fpl.waypoints[f.map_index].ident) == ("SHUEY", "RW23")
    assert list(f.floors.values()) == [("GISGE", 2800), ("SHUEY", 1900)]


def test_the_trainer_grades_a_flight_and_shows_it_on_the_landed_screen():
    from test_render import _bare_world
    g = _kfdk()
    w = _bare_world(g.db)
    w.gns, w.gps_follow = g, True
    faf = next(x for x in g.fpl.waypoints if x.ident == "SHUEY")
    rwy = g.db.airport("KFDK").runways["RW23"].threshold
    from navmath import great_circle_nm, initial_bearing
    course = initial_bearing(faf.pos, rwy)
    w.sim.pos, w.sim.heading, w.sim.altitude, w.sim.tas = destination(faf.pos, course + 180.0, 2.0), course, 1950.0, 90.0
    w.sim.command(altitude=1950.0, tas=90.0)
    g._pos = w.sim.pos
    g._activate_approach(vtf=True)
    while not w.paused and w.t < 600.0:
        w.tick(0.2)
        to_go = great_circle_nm(w.sim.pos, rwy)
        high = w.sim.altitude - (333.0 + to_go * 6076.115 * math.tan(math.radians(3.0)))
        if to_go < 0.3:
            w.vs_by_hand(-400.0)
        elif high > 0.0:
            w.vs_by_hand(-480.0 - 4.0 * high)
    assert w.ground_status == "LANDED"
    for _ in range(50):
        w.tick(0.2)
    (r,) = w.score.results
    assert r.ending == "landed" and r.within and r.steering[0][0] == "by GPS follow"
    assert w.score_lines[0] == r.headline() and r.name == "KFDK RNAV 23Z"


def test_restarting_keeps_the_grades_and_clears_the_landed_screen():
    from test_render import _bare_world
    g = _kfdk()
    w = _bare_world(g.db)
    w.gns = g
    _fly(w.score)
    _touch(w.score)
    w.score_lines = ("old",)
    w.score.new_attempt()
    w.tick(0.1)
    assert len(w.score.results) == 1 and w.score_lines == ()
