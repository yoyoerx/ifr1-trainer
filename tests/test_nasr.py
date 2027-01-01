"""Unit tests for navdata.nasr (NASR CSV comm-frequency merge)."""

import os
import sys
from pathlib import Path

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from navmath import Point  # noqa: E402
from navdata.model import Airport, NavDatabase  # noqa: E402
from navdata.nasr import (  # noqa: E402
    _category,
    _vhf_voice,
    faa_icao_crosswalk,
    load_frequencies,
    merge_comms,
)

APT_BASE = """EFF_DATE,ARPT_ID,ICAO_ID,ARPT_NAME
2026/09/03,TST,KTST,TEST TOWERED
2026/09/03,0J0,,ABBEVILLE MUNI
"""

FRQ = """EFF_DATE,SERVICED_FACILITY,FREQ_USE,FREQ
2026/09/03,TST,LCL/P,119.1
2026/09/03,TST,LCL/P,119.1
2026/09/03,TST,GND/P,121.9
2026/09/03,TST,D-ATIS,128.7
2026/09/03,TST,CLASS B,125.0
2026/09/03,TST,EMERG,121.5
2026/09/03,TST,APCH/P DEP/P,124.35
2026/09/03,TST,JFK VOR/DME,115.9/106X
2026/09/03,0J0,CTAF,122.8
2026/09/03,0J0,UNICOM,122.8
2026/09/03,0J0,0J0 AWOS-3,121.25
"""


@pytest.fixture
def data_dir(tmp_path: Path) -> Path:
    (tmp_path / "APT_BASE.csv").write_text(APT_BASE, encoding="utf-8")
    (tmp_path / "FRQ.csv").write_text(FRQ, encoding="utf-8")
    return tmp_path


# --------------------------------------------------------------------------- #
# field parsers                                                              #
# --------------------------------------------------------------------------- #
@pytest.mark.parametrize(
    "raw, expected",
    [
        ("121.9", 121.9),
        ("119.100", 119.1),
        ("115.9/106X", None),   # nav band -> rejected
        ("108.5", None),        # nav band
        ("243.0", None),        # UHF
        ("", None),
        ("n/a", None),
        ("136.975", 136.975),
    ],
)
def test_vhf_voice(raw, expected):
    assert _vhf_voice(raw) == expected


@pytest.mark.parametrize(
    "use, cat",
    [
        ("LCL/P", "TWR"), ("LCL/S", "TWR"),
        ("GND/P", "GND"),
        ("D-ATIS", "ATIS"), ("ATIS", "ATIS"),
        ("CD/P", "CLNC"), ("CLNC DEL", "CLNC"),
        ("APCH/P DEP/P", "APP"), ("DEP/P", "DEP"),
        ("CTAF", "CTAF"), ("UNICOM", "UNICOM"),
        ("HGR ASOS", "ASOS"), ("DMW AWOS-3", "AWOS"), ("GND AWOS-3PT", "AWOS"),
        ("CLASS B", None), ("EMERG", None), ("RAMP CTL", None),
    ],
)
def test_category(use, cat):
    assert _category(use) == cat


# --------------------------------------------------------------------------- #
# csv readers                                                                #
# --------------------------------------------------------------------------- #
def test_crosswalk_only_when_icao_present(data_dir):
    assert faa_icao_crosswalk(data_dir) == {"TST": "KTST"}


def test_load_frequencies_filters_and_dedups(data_dir):
    freqs = load_frequencies(data_dir)
    assert freqs["TST"] == {
        "TWR": [119.1],        # duplicate collapsed
        "GND": [121.9],
        "ATIS": [128.7],
        "APP": [124.35],
    }
    assert freqs["0J0"] == {"CTAF": [122.8], "UNICOM": [122.8], "AWOS": [121.25]}


# --------------------------------------------------------------------------- #
# merge                                                                      #
# --------------------------------------------------------------------------- #
def test_merge_comms_matches_icao_and_faa_keyed_airports(data_dir):
    db = NavDatabase()
    db.add_airport(Airport("KTST", Point(40, -74)))   # towered -> match via crosswalk
    db.add_airport(Airport("0J0", Point(31, -85)))    # small field -> match directly
    db.add_airport(Airport("KXXX", Point(0, 0)))      # no NASR data

    n = merge_comms(db, data_dir)
    assert n == 2

    ktst = db.airport("KTST")
    assert ktst.comm("TWR") == 119.1
    assert ktst.comm("ATIS") == 128.7
    assert ktst.comm("APP") == 124.35
    assert db.airport("0J0").comm("CTAF") == 122.8
    assert db.airport("KXXX").comms == {}
    assert db.counts()["airport_comms"] == 2


def test_merge_comms_missing_csvs_raises(tmp_path):
    with pytest.raises(FileNotFoundError):
        merge_comms(NavDatabase(), tmp_path)


def test_airport_comm_helper_prefers_first_listed():
    a = Airport("K1", Point(0, 0), comms={"TWR": [120.0, 121.0]})
    assert a.comm("TWR") == 120.0
    assert a.comm("GND") is None
    assert a.comm("GND", "TWR") == 120.0   # falls through to the next use


# --------------------------------------------------------------------------- #
# load_fss / merge_fss - Flight Service remote comm outlets (F62)            #
# --------------------------------------------------------------------------- #
FSS_BASE = """EFF_DATE,FSS_ID,NAME,VOICE_CALL
2026/09/03,DCA,LEESBURG,LEESBURG
"""

FSS_FRQ = """EFF_DATE,ARTCC_OR_FSS_ID,FACILITY_TYPE,FAC_NAME,SERVICED_FAC_NAME,FREQ,LAT_DECIMAL,LONG_DECIMAL
2026/09/03,DCA,RCO,MARTINSBURG,MARTINSBURG,122.2,39.4,-77.9
2026/09/03,DCA,RCO,MARTINSBURG,MARTINSBURG,122.2,39.4,-77.9
2026/09/03,,RCO,NO ID,NO ID,122.5,39.0,-77.0
2026/09/03,ABQ,ARTCC,ALBUQUERQUE,ALBUQUERQUE,121.5,35.0,-106.0
"""


@pytest.fixture
def fss_dir(tmp_path):
    (tmp_path / "FSS_BASE.csv").write_text(FSS_BASE, encoding="utf-8")
    (tmp_path / "FRQ.csv").write_text(FSS_FRQ, encoding="utf-8")
    return tmp_path


def test_load_fss_groups_rco_sites_by_controlling_fss_and_dedupes(fss_dir):
    from navdata.nasr import load_fss

    sites = load_fss(fss_dir)
    assert len(sites) == 1                              # the no-FSS-id row is dropped, dupes collapsed
    s = sites[0]
    assert s.fss_id == "DCA" and s.voice_call == "LEESBURG" and s.ident == "MARTINSBURG"
    assert s.freqs == (122.2,)
    assert s.pos.lat == pytest.approx(39.4)


def test_load_fss_falls_back_to_the_fss_id_with_no_fss_base_row(tmp_path):
    from navdata.nasr import load_fss

    (tmp_path / "FSS_BASE.csv").write_text(FSS_BASE, encoding="utf-8")
    (tmp_path / "FRQ.csv").write_text(
        "EFF_DATE,ARTCC_OR_FSS_ID,FACILITY_TYPE,FAC_NAME,SERVICED_FAC_NAME,FREQ,LAT_DECIMAL,LONG_DECIMAL\n"
        "2026/09/03,ZZZ,RCO,SOMEWHERE,SOMEWHERE,122.6,10.0,20.0\n", encoding="utf-8")
    sites = load_fss(tmp_path)
    assert sites[0].fss_id == "ZZZ" and sites[0].voice_call == "ZZZ"


def test_merge_fss_sets_db_fss(fss_dir):
    from navdata.nasr import merge_fss

    db = NavDatabase()
    assert merge_fss(db, fss_dir) == 1
    assert len(db.fss) == 1


def test_merge_fss_missing_csv_raises(tmp_path):
    from navdata.nasr import merge_fss

    with pytest.raises(FileNotFoundError):
        merge_fss(NavDatabase(), tmp_path)


# --------------------------------------------------------------------------- #
# merge_airspace_controlling - Class B/C TRACON + Class D tower (F64)        #
# --------------------------------------------------------------------------- #
CTRL_FRQ = """EFF_DATE,SERVICED_FACILITY,FAC_NAME,FREQ_USE,FREQ
2026/09/03,TST,TEST TRACON,CLASS B,119.85
2026/09/03,TST,TEST TRACON,CLASS B,124.2
2026/09/03,TST,TEST TRACON,CLASS B,124.2
2026/09/03,TST,TEST TRACON,APCH/P DEP/P,119.85
2026/09/03,TST,TEST FIELD,LCL/P,118.3
2026/09/03,0J0,SOME OTHER TRACON,CLASS C,127.4
2026/09/03,ZZZ,NOWHERE,CLASS B,120.0
"""


@pytest.fixture
def ctrl_dir(tmp_path):
    (tmp_path / "APT_BASE.csv").write_text(APT_BASE, encoding="utf-8")
    (tmp_path / "FRQ.csv").write_text(CTRL_FRQ, encoding="utf-8")
    return tmp_path


def test_merge_airspace_controlling_class_b_from_frq_tag(ctrl_dir):
    from navdata.nasr import merge_airspace_controlling, merge_comms

    db = NavDatabase()
    db.add_airport(Airport("KTST", Point(40, -74)))
    merge_comms(db, ctrl_dir)                          # Class D lookup needs comms merged first
    n = merge_airspace_controlling(db, ctrl_dir)
    assert n >= 2
    assert db.airspace_controlling[("TST", "B")] == ("TEST TRACON", (119.85, 124.2))


def test_merge_airspace_controlling_class_c_at_a_different_airport(ctrl_dir):
    from navdata.nasr import merge_airspace_controlling, merge_comms

    db = NavDatabase()
    db.add_airport(Airport("KTST", Point(40, -74)))
    merge_comms(db, ctrl_dir)
    merge_airspace_controlling(db, ctrl_dir)
    assert db.airspace_controlling[("0J0", "C")] == ("SOME OTHER TRACON", (127.4,))


def test_merge_airspace_controlling_class_d_is_the_airports_own_tower(ctrl_dir):
    from navdata.nasr import merge_airspace_controlling, merge_comms

    db = NavDatabase()
    db.add_airport(Airport("KTST", Point(40, -74)))
    merge_comms(db, ctrl_dir)
    merge_airspace_controlling(db, ctrl_dir)
    name, freqs = db.airspace_controlling[("TST", "D")]
    assert freqs == (118.3,) and "TOWER" in name


def test_merge_airspace_controlling_skips_class_b_with_no_matching_airport(ctrl_dir):
    from navdata.nasr import merge_airspace_controlling, merge_comms

    db = NavDatabase()                                  # no airports added at all
    merge_comms(db, ctrl_dir)
    merge_airspace_controlling(db, ctrl_dir)
    assert ("ZZZ", "B") in db.airspace_controlling      # still captured - keyed by FAA id, not dependent on Airport
    assert ("TST", "D") not in db.airspace_controlling  # ... but no tower entry without a matching Airport
