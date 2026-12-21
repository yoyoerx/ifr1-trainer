"""Unit tests for datasrc.wx. No real network: the HTTP layer is stubbed."""

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(__file__)))

from datasrc import wx  # noqa: E402


def _fd_text(levels_used, groups_by_station):
    """Build a synthetic FD product body in the REAL layout: station id in
    cols 0-3, each level column 8 wide, with every group RIGHT-aligned under
    its header number (as the NWS product is - the original left-justified
    fixture is why a slicing bug survived until real text hit it)."""
    header = "FT  " + "".join(f"{lv:>8}" for lv in levels_used)
    lines = [header]
    for ident, groups in groups_by_station.items():
        lines.append(f"{ident:<4}" + "".join(f"{g:>8}" for g in groups))
    return "\n".join(lines)


def _om_json(*, times=(1766325600,), elevation_m=10.0, wind=lambda p: (270.0, 20.0),
             temp=lambda p: -10.0, height_m=None):
    """A synthetic Open-Meteo /v1/gfs pressure-level response. Heights default
    to the ISA pressure altitude of each level (so MSL and flight-level
    interpolation agree); ``wind(p)`` -> (from_deg, kt), ``temp(p)`` -> C."""
    height_m = height_m or (lambda p: wx.pressure_altitude_ft(p) / 3.28084)
    hourly = {"time": list(times)}
    for p in wx.MODEL_PRESSURE_LEVELS_HPA:
        d, k = wind(p)
        hourly[f"wind_direction_{p}hPa"] = [d] * len(times)
        hourly[f"wind_speed_{p}hPa"] = [k] * len(times)
        hourly[f"temperature_{p}hPa"] = [temp(p)] * len(times)
        hourly[f"geopotential_height_{p}hPa"] = [height_m(p)] * len(times)
    return json.dumps({"latitude": 42.36, "longitude": -71.01, "elevation": elevation_m,
                       "hourly": hourly})


# --------------------------------------------------------------------------- #
# FD group decode                                                            #
# --------------------------------------------------------------------------- #
def test_decode_fd_group_basic_wind_and_negative_temp():
    from_deg, kt, temp = wx.decode_fd_group("2225-04", 6000)
    assert from_deg == pytest.approx(220.0)
    assert kt == pytest.approx(25.0)
    assert temp == pytest.approx(-4.0)


def test_decode_fd_group_implied_negative_temp_below_24000():
    from_deg, kt, temp = wx.decode_fd_group("232109", 9000)
    assert from_deg == pytest.approx(230.0)
    assert kt == pytest.approx(21.0)
    assert temp == pytest.approx(-9.0)


def test_decode_fd_group_explicit_positive_temp():
    from_deg, kt, temp = wx.decode_fd_group("2230+05", 6000)
    assert temp == pytest.approx(5.0)


def test_decode_fd_group_high_speed_encoding_adds_100kt():
    # dd=51 -> true dd=01 (010 deg), ff=30 -> 130 kt
    from_deg, kt, _ = wx.decode_fd_group("5130", 9000)
    assert from_deg == pytest.approx(10.0)
    assert kt == pytest.approx(130.0)


def test_decode_fd_group_light_and_variable_is_none():
    assert wx.decode_fd_group("9900", 9000) == (None, None, None)
    assert wx.decode_fd_group("", 9000) == (None, None, None)


def test_decode_fd_group_3000ft_column_has_no_temperature():
    from_deg, kt, temp = wx.decode_fd_group("2113", 3000)
    assert from_deg == pytest.approx(210.0)
    assert kt == pytest.approx(13.0)
    assert temp is None


# --------------------------------------------------------------------------- #
# FD text decode                                                             #
# --------------------------------------------------------------------------- #
def test_decode_fd_text_parses_multiple_stations_and_levels():
    text = _fd_text([3000, 6000, 9000], {
        "BOS": ["2113", "2225-04", "2321-09"],
        "ALB": ["9900", "2230+05", "2540-12"],
    })
    stations = wx.decode_fd_text(text)
    by_id = {s.ident: s for s in stations}
    assert by_id["BOS"].levels == (
        (3000, 210.0, 13.0, None),
        (6000, 220.0, 25.0, -4.0),
        (9000, 230.0, 21.0, -9.0),
    )
    # ALB's 3000 ft group is light-and-variable -> dropped, the rest kept
    assert by_id["ALB"].levels == (
        (6000, 220.0, 30.0, 5.0),
        (9000, 250.0, 40.0, -12.0),
    )


def test_decode_fd_text_ignores_blank_lines_and_preamble():
    text = "DATA BASED ON 122000Z\n\n" + _fd_text([3000], {"BOS": ["2113"]})
    stations = wx.decode_fd_text(text)
    assert [s.ident for s in stations] == ["BOS"]


def test_decode_fd_text_empty_input_returns_nothing():
    assert wx.decode_fd_text("") == []


# --------------------------------------------------------------------------- #
# fetch (HTTP stubbed)                                                       #
# --------------------------------------------------------------------------- #
METAR_JSON = json.dumps([{
    "icaoId": "KLNS", "rawOb": "KLNS 111853Z 28012KT 10SM FEW250 22/09 A3005",
    "obsTime": 1234567890, "wdir": 280, "wspd": 12, "wgst": None,
    "temp": 22.0, "dewp": 9.0, "altim": 1017.5, "fltCat": "VFR",
}])

TAF_JSON = json.dumps([{
    "icaoId": "KLNS", "rawTAF": "TAF KLNS 111740Z 1118/1218 28010KT P6SM FEW250",
    "issueTime": 1234560000, "validTimeFrom": 1234561000, "validTimeTo": 1234600000,
}])


def test_fetch_metar_parses_fields():
    reports = wx.fetch_metar(["KLNS"], get_text=lambda url: METAR_JSON)
    assert len(reports) == 1
    m = reports[0]
    assert m.station == "KLNS"
    assert m.wind_from_deg == pytest.approx(280.0)
    assert m.wind_kt == pytest.approx(12.0)
    assert m.temp_c == pytest.approx(22.0)
    assert m.altim_inhg == pytest.approx(30.05, abs=0.01)


def test_fetch_metar_raises_when_empty():
    with pytest.raises(wx.DataUnavailable):
        wx.fetch_metar(["ZZZZ"], get_text=lambda url: "[]")


def test_fetch_taf_parses_fields():
    reports = wx.fetch_taf(["KLNS"], get_text=lambda url: TAF_JSON)
    assert reports[0].station == "KLNS"
    assert "TAF KLNS" in reports[0].raw


def test_fetch_winds_aloft_decodes_the_model_response_and_raises_when_empty():
    fc = wx.fetch_winds_aloft("kbos", 42.36, -71.01, get_text=lambda url: _om_json())
    assert fc.station == "KBOS"
    assert len(fc.hours) == 1
    valid, rows = fc.hours[0]
    assert valid.startswith("2025-12-21T14:00")
    assert [r[0] for r in rows] == list(wx.FD_LEVELS)
    assert all(r[1] == pytest.approx(270.0) and r[2] == pytest.approx(20.0) for r in rows)
    empty = json.dumps({"elevation": 10, "hourly": {"time": []}})
    with pytest.raises(wx.DataUnavailable):
        wx.fetch_winds_aloft("ZZZ", 0.0, 0.0, get_text=lambda url: empty)
    with pytest.raises(wx.DataUnavailable):
        wx.fetch_winds_aloft("ZZZ", 0.0, 0.0, get_text=lambda url: "<html>")


def test_http_get_text_400_surfaces_the_json_error_detail(monkeypatch):
    """AWC returns 400 (not 404) with a JSON body for a bad query param -
    e.g. {"status":"error","error":"Invalid value for region"} - confirmed
    live. `_http_get_text` should surface that detail in a clean
    DataUnavailable, not let the raw HTTPError propagate as a traceback."""
    import io
    import urllib.error

    def fake_urlopen(req, timeout=None):
        body = json.dumps({"status": "error", "error": "Invalid value for region"}).encode()
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(body))

    monkeypatch.setattr(wx.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(wx.DataUnavailable, match="Invalid value for region"):
        wx._http_get_text("https://example.invalid/x")


def test_http_get_text_400_surfaces_open_meteos_reason(monkeypatch):
    import io
    import urllib.error

    def fake_urlopen(req, timeout=None):
        body = json.dumps({"error": True, "reason": "Latitude must be in range"}).encode()
        raise urllib.error.HTTPError(req.full_url, 400, "Bad Request", {}, io.BytesIO(body))

    monkeypatch.setattr(wx.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(wx.DataUnavailable, match="Latitude must be in range"):
        wx._http_get_text("https://example.invalid/x")


def test_http_get_text_429_is_a_clean_data_unavailable(monkeypatch):
    import io
    import urllib.error

    def fake_urlopen(req, timeout=None):
        body = json.dumps({"reason": "Daily API request limit exceeded.", "error": True}).encode()
        raise urllib.error.HTTPError(req.full_url, 429, "Too Many Requests", {}, io.BytesIO(body))

    monkeypatch.setattr(wx.urllib.request, "urlopen", fake_urlopen)
    with pytest.raises(wx.DataUnavailable, match="429.*Daily API request limit"):
        wx._http_get_text("https://example.invalid/x")


def test_winds_aloft_url_asks_for_knots_utc_and_every_pressure_level():
    url = wx.winds_aloft_url(42.36, -71.01)
    assert url.startswith("https://api.open-meteo.com/v1/gfs?")
    assert "latitude=42.3600" in url and "longitude=-71.0100" in url
    assert "wind_speed_unit=kn" in url and "timeformat=unixtime" in url
    for p in wx.MODEL_PRESSURE_LEVELS_HPA:
        for var in ("wind_speed", "wind_direction", "temperature", "geopotential_height"):
            assert f"{var}_{p}hPa" in url
    assert "models=" not in url
    assert "models=ncep_hrrr_conus" in wx.winds_aloft_url(0, 0, model="ncep_hrrr_conus")


def test_pressure_altitude_matches_the_standard_atmosphere():
    assert wx.pressure_altitude_ft(1013.25) == pytest.approx(0.0, abs=1)
    assert wx.pressure_altitude_ft(500) == pytest.approx(18289, abs=30)
    assert wx.pressure_altitude_ft(300) == pytest.approx(30065, abs=30)
    assert wx.pressure_altitude_ft(200) == pytest.approx(38662, abs=60)


def test_model_to_fb_levels_interpolates_by_height_below_18000():
    levels = [wx.ModelLevel(900, 3000.0, 180.0, 10.0, 10.0),
              wx.ModelLevel(800, 7000.0, 180.0, 30.0, 2.0)]
    rows = wx.model_to_fb_levels(levels, fb_levels=(3000, 6000))
    assert rows[0] == (3000, 180.0, 10.0, 10.0)
    alt, d, k, t = rows[1]
    assert (alt, d) == (6000, 180.0)
    assert k == pytest.approx(25.0) and t == pytest.approx(4.0)


def test_model_to_fb_levels_blends_direction_through_north_not_south():
    levels = [wx.ModelLevel(900, 2000.0, 350.0, 20.0), wx.ModelLevel(800, 4000.0, 10.0, 20.0)]
    (alt, d, k, t), = wx.model_to_fb_levels(levels, fb_levels=(3000,))
    assert d == pytest.approx(0.0, abs=0.1) or d == pytest.approx(360.0, abs=0.1)
    assert k == pytest.approx(19.7, abs=0.1)
    assert t is None


def test_model_to_fb_levels_uses_pressure_altitude_for_flight_levels():
    """FL240+ on the FB table are pressure altitudes - a warm column whose
    400 hPa surface sits well above 23 600 ft still gives 400 hPa's wind at
    FL236-ish, not by its geometric height."""
    levels = [wx.ModelLevel(400, 25500.0, 250.0, 40.0),     # PA ~23 574 ft
              wx.ModelLevel(350, 28000.0, 250.0, 60.0)]     # PA ~26 600 ft
    (alt, d, k, _t), = wx.model_to_fb_levels(levels, fb_levels=(24000,))
    f = (24000 - wx.pressure_altitude_ft(400)) / (wx.pressure_altitude_ft(350) - wx.pressure_altitude_ft(400))
    assert k == pytest.approx(40 + 20 * f, abs=0.1)


def test_model_to_fb_levels_drops_levels_within_1500ft_of_the_ground():
    rows = wx.model_to_fb_levels(
        [wx.ModelLevel(1000, 0.0, 90.0, 5.0), wx.ModelLevel(700, 10000.0, 90.0, 5.0)],
        ground_ft=5300.0, fb_levels=(3000, 6000, 9000))
    assert [r[0] for r in rows] == [9000]


def test_fetch_winds_aloft_ground_elevation_from_the_response_trims_low_levels():
    fc = wx.fetch_winds_aloft("KASE", 39.22, -106.87,
                              get_text=lambda url: _om_json(elevation_m=2400.0))   # ~7900 ft
    rows = fc.hours[0][1]
    assert rows[0][0] == 12000
    assert fc.elevation_ft == pytest.approx(7874, abs=1)


# --------------------------------------------------------------------------- #
# cache + status                                                             #
# --------------------------------------------------------------------------- #
def test_cache_writes_dated_and_latest_files(tmp_path):
    path = wx._cache(tmp_path, "metar", "KLNS", {"stations": [{"station": "KLNS"}]})
    assert path.exists()
    latest = wx.wx_dir(tmp_path) / "metar" / "KLNS_latest.json"
    assert latest.exists()
    payload = json.loads(latest.read_text(encoding="utf-8"))
    assert payload["stations"][0]["station"] == "KLNS"
    assert "fetched_at" in payload


def test_load_latest_returns_none_when_uncached(tmp_path):
    assert wx.load_latest(tmp_path, "metar", "KZZZ") is None


def test_staleness_minutes_computes_elapsed_time():
    import datetime as dt
    fetched = dt.datetime(2026, 9, 11, 12, 0, tzinfo=dt.timezone.utc)
    payload = {"fetched_at": fetched.isoformat()}
    later = fetched + dt.timedelta(minutes=90)
    assert wx.staleness_minutes(payload, on=later) == pytest.approx(90.0)


def test_load_winds_aloft_profile_picks_the_forecast_hour_nearest_now(tmp_path):
    import datetime as dt
    t0 = 1766325600                                           # 2025-12-21 14:00Z
    text = _om_json(times=(t0, t0 + 3600, t0 + 7200))
    data = json.loads(text)
    data["hourly"]["wind_speed_700hPa"] = [10.0, 20.0, 30.0]  # ~9 900 ft
    data["hourly"]["wind_speed_750hPa"] = [10.0, 20.0, 30.0]  # ~8 100 ft
    wx.fetch_and_cache_winds_aloft(tmp_path, "KBOS", 42.36, -71.01,
                                   get_text=lambda url: json.dumps(data))
    on = dt.datetime.fromtimestamp(t0 + 3600 + 600, dt.timezone.utc)   # 15:10Z
    profile = wx.load_winds_aloft_profile(tmp_path, "kbos", on=on)
    assert profile.wind_at(9000)[1] == pytest.approx(20.0)
    late = dt.datetime.fromtimestamp(t0 + 99 * 3600, dt.timezone.utc)
    assert wx.load_winds_aloft_profile(tmp_path, "KBOS", on=late).wind_at(9000)[1] == pytest.approx(30.0)


def test_load_winds_aloft_profile_none_for_a_legacy_fd_cache_file(tmp_path):
    """A `windtemp/BOS_latest.json` written by the old FD-region fetch has
    no hourly data - read as nothing cached, not a crash."""
    wx._cache(tmp_path, "windtemp", "BOS", {"region": "BOS", "stations": []})
    assert wx.load_winds_aloft_profile(tmp_path, "BOS") is None


def test_load_metar_and_taf_round_trip(tmp_path):
    m = wx.Metar.from_json(json.loads(METAR_JSON)[0])
    wx._cache(tmp_path, "metar", m.station, {"stations": [wx.asdict(m)]})
    loaded = wx.load_metar(tmp_path, "KLNS")
    assert loaded == m

    t = wx.Taf.from_json(json.loads(TAF_JSON)[0])
    wx._cache(tmp_path, "taf", t.station, {"stations": [wx.asdict(t)]})
    loaded_t = wx.load_taf(tmp_path, "klns")     # case-insensitive
    assert loaded_t == t


def test_load_metar_and_taf_none_when_uncached(tmp_path):
    assert wx.load_metar(tmp_path, "KZZZ") is None
    assert wx.load_taf(tmp_path, "KZZZ") is None


def test_fetch_and_cache_metar_writes_a_per_station_cache_and_returns_reports(tmp_path):
    reports = wx.fetch_and_cache_metar(tmp_path, ["KLNS"], get_text=lambda url: METAR_JSON)
    assert reports[0].station == "KLNS"
    assert wx.load_metar(tmp_path, "KLNS") == reports[0]


def test_fetch_and_cache_taf_writes_a_per_station_cache_and_returns_reports(tmp_path):
    reports = wx.fetch_and_cache_taf(tmp_path, ["KLNS"], get_text=lambda url: TAF_JSON)
    assert reports[0].station == "KLNS"
    assert wx.load_taf(tmp_path, "KLNS") == reports[0]


def test_fetch_and_cache_winds_aloft_writes_the_station_cache(tmp_path):
    fc = wx.fetch_and_cache_winds_aloft(tmp_path, "KBOS", 42.36, -71.01,
                                        get_text=lambda url: _om_json())
    assert fc.station == "KBOS"
    payload = wx.load_latest(tmp_path, "windtemp", "KBOS")
    assert payload["lat"] == pytest.approx(42.36) and payload["hours"]
    profile = wx.load_winds_aloft_profile(tmp_path, "KBOS")
    assert profile is not None and profile.wind_at(6000) == pytest.approx((270.0, 20.0))
    assert profile.temp_at(6000) == pytest.approx(-10.0)


def test_fetch_and_cache_functions_default_to_the_module_http_get_text(tmp_path, monkeypatch):
    """No get_text passed -> falls back to (a possibly monkeypatched)
    `_http_get_text`, the same hook `wx_auto`'s background poller relies on."""
    monkeypatch.setattr(wx, "_http_get_text", lambda url, timeout=wx.HTTP_TIMEOUT: METAR_JSON)
    reports = wx.fetch_and_cache_metar(tmp_path, ["KLNS"])
    assert reports[0].station == "KLNS"


def test_cli_metar_multiple_idents_are_each_individually_addressable(tmp_path, monkeypatch):
    two = json.dumps([
        json.loads(METAR_JSON)[0],
        {**json.loads(METAR_JSON)[0], "icaoId": "KJFK"},
    ])
    monkeypatch.setattr(wx, "_http_get_text", lambda url, timeout=wx.HTTP_TIMEOUT: two)
    rc = wx.main(["--data-dir", str(tmp_path), "metar", "KLNS", "KJFK"])
    assert rc == 0
    assert wx.load_metar(tmp_path, "KLNS") is not None
    assert wx.load_metar(tmp_path, "KJFK") is not None


def test_load_winds_aloft_profile_none_when_nothing_cached(tmp_path):
    assert wx.load_winds_aloft_profile(tmp_path, "BOS") is None


# --------------------------------------------------------------------------- #
# CLI                                                                        #
# --------------------------------------------------------------------------- #
def test_cli_metar_prints_and_caches(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(wx, "_http_get_text", lambda url, timeout=wx.HTTP_TIMEOUT: METAR_JSON)
    rc = wx.main(["--data-dir", str(tmp_path), "metar", "KLNS"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "KLNS" in out
    assert (wx.wx_dir(tmp_path) / "metar" / "KLNS_latest.json").exists()


def test_cli_status_reports_nothing_cached(tmp_path, capsys):
    rc = wx.main(["--data-dir", str(tmp_path), "status"])
    assert rc == 1
    assert "no cached weather" in capsys.readouterr().out


def test_cli_status_reports_a_cached_entry(tmp_path, capsys):
    wx._cache(tmp_path, "metar", "KLNS", {"stations": []})
    rc = wx.main(["--data-dir", str(tmp_path), "status"])
    assert rc == 0
    assert "KLNS" in capsys.readouterr().out


def test_cli_winds_aloft_unavailable_returns_2(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(wx, "_http_get_text",
                        lambda url, timeout=wx.HTTP_TIMEOUT: '{"hourly": {"time": []}}')
    rc = wx.main(["--data-dir", str(tmp_path), "winds-aloft", "ZZZ", "--lat", "1", "--lon", "2"])
    assert rc == 2


def test_cli_winds_aloft_with_lat_lon_prints_and_caches(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(wx, "_http_get_text", lambda url, timeout=wx.HTTP_TIMEOUT: _om_json())
    rc = wx.main(["--data-dir", str(tmp_path), "winds-aloft", "KBOS",
                  "--lat", "42.36", "--lon", "-71.01"])
    assert rc == 0
    out = capsys.readouterr().out
    assert "KBOS" in out and "270@20" in out
    assert wx.load_winds_aloft_profile(tmp_path, "KBOS") is not None


def test_cli_winds_aloft_resolves_the_station_from_nav_data(tmp_path, monkeypatch, capsys):
    seen = {}
    monkeypatch.setattr(wx, "resolve_station_position", lambda ident, data_dir=None: (40.0, -75.0))
    monkeypatch.setattr(wx, "_http_get_text",
                        lambda url, timeout=wx.HTTP_TIMEOUT: seen.setdefault("url", url) and _om_json())
    assert wx.main(["--data-dir", str(tmp_path), "winds-aloft", "KLNS"]) == 0
    assert "latitude=40.0000" in seen["url"] and "longitude=-75.0000" in seen["url"]


def test_cli_winds_aloft_unknown_station_asks_for_lat_lon(tmp_path, monkeypatch, capsys):
    monkeypatch.setattr(wx, "resolve_station_position", lambda ident, data_dir=None: None)
    assert wx.main(["--data-dir", str(tmp_path), "winds-aloft", "ZZZZ"]) == 2
    assert "--lat" in capsys.readouterr().err


REAL_FD = """(Extracted from FBUS31 KWNO 192001)
FD1US1
DATA BASED ON 191800Z
VALID 200000Z   FOR USE 2000-0300Z. TEMPS NEG ABV 24000

FT  3000    6000    9000   12000   18000   24000  30000  34000  39000
EMI 1417 2511+12 3022+10 3128+05 2828-07 2733-16 254331 263142 282355
PSB      3214+16 3219+11 3021+07 3028-04 2822-15 273231 263542 253755
"""


def test_decode_fd_text_on_real_nws_layout_keeps_every_level():
    """Regression (EMI-KLNS playtest: TRK 083 with DTK 051): on the real,
    right-aligned NWS text the decoder read the wrong columns and kept only
    39000 ft (320@135 by garbage), which the sim then applied at 5000 ft."""
    st = {s.ident: dict((lv, (d, k)) for lv, d, k, _t in s.levels)
          for s in wx.decode_fd_text(REAL_FD)}
    assert st["EMI"][3000] == (140.0, 17.0)
    assert st["EMI"][6000] == (250.0, 11.0)
    assert st["EMI"][39000] == (280.0, 23.0)
    assert len(st["EMI"]) == 9
    assert 3000 not in st["PSB"] and st["PSB"][6000] == (320.0, 14.0)   # blank 3000 col
