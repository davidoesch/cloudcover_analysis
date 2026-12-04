"""Eignungslogik: drei gleichzeitige Bedingungen, zusammenhängende Stunden, dreiwertige Logik, MEZ/MESZ."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from fse import suitability as S


def make_inputs(cfg, day, elev, cfc, missing=None, cell="E2600_N1175"):
    """Synthetische Stundentabellen für einen Tag; elev/cfc sind Dicts {UTC-Stunde: Wert}."""
    h0, h1 = cfg["clouds"]["daytime_hours_utc"]
    hours = list(range(h0, h1))
    t = pd.DatetimeIndex([pd.Timestamp(day.year, day.month, day.day, h, tz="UTC") for h in hours])
    sun = pd.DataFrame({"cell_id": cell, "time_utc": t, "sun_elev_deg": [elev.get(h, 10.0) for h in hours]})
    missing = missing or set()
    cf = pd.DataFrame({"cell_id": cell, "time_utc": t,
                       "cfc_mean": [np.nan if h in missing else cfc.get(h, 100.0) for h in hours],
                       "cfc_missing": [h in missing for h in hours],
                       "missing_reason": ["duplicate" if h in missing else "" for h in hours]})
    return sun, cf


def weekly_for(day, snow_pct, cell="E2600_N1175", n_obs=1):
    y, w, _ = day.isocalendar()
    return pd.DataFrame({"cell_id": [cell], "iso_year": [y], "iso_week": [w],
                         "snow_pct": [snow_pct], "n_obs": [n_obs], "n_scenes": [n_obs]})


DAY = dt.date(2023, 6, 15)
HIGH_SUN = {h: 50.0 for h in range(7, 16)}


def status_of(cfg, elev, cfc, snow=0.0, missing=None, day=DAY):
    sun, cf = make_inputs(cfg, day, elev, cfc, missing)
    hourly = S.hourly_states(sun, cf, cfg)
    weekly = weekly_for(day, snow) if snow is not None else weekly_for(day, np.nan, n_obs=0)
    return S.daily_status(hourly, weekly, [day], cfg).iloc[0]


def test_max_run():
    x = np.array([[0, 1, 1, 0, 1, 1, 1, 0], [1, 1, 1, 1, 0, 0, 0, 0]], dtype=bool)
    assert S.max_run(x).tolist() == [3, 4]


def test_three_consecutive_clear_hours_suitable(cfg):
    r = status_of(cfg, HIGH_SUN, {9: 0, 10: 5, 11: 10})
    assert r.status == S.STATUS_SUITABLE
    assert r.max_ok_run == 3
    assert r.ok_hours_local == "11,12,13"  # MESZ = UTC+2


def test_non_consecutive_clear_hours_not_suitable(cfg):
    r = status_of(cfg, HIGH_SUN, {8: 0, 9: 0, 11: 0, 12: 0})
    assert r.n_ok_h == 4 and r.max_ok_run == 2
    assert r.status == S.STATUS_CLOUD


def test_thresholds_inclusive(cfg):
    assert status_of(cfg, HIGH_SUN, {9: 10.0, 10: 10.0, 11: 10.0}, snow=5.0).status == S.STATUS_SUITABLE
    assert status_of(cfg, HIGH_SUN, {9: 10.0, 10: 10.01, 11: 10.0}).status == S.STATUS_CLOUD
    assert status_of(cfg, HIGH_SUN, {9: 0, 10: 0, 11: 0}, snow=5.001).status == S.STATUS_SNOW
    elev = {9: 35.0, 10: 35.0, 11: 35.0}
    assert status_of(cfg, elev, {9: 0, 10: 0, 11: 0}).status == S.STATUS_SUITABLE
    elev = {9: 35.0, 10: 34.999, 11: 35.0}
    assert status_of(cfg, elev, {9: 0, 10: 0, 11: 0}).status == S.STATUS_SUN


def test_missing_cfc_is_never_suitable(cfg):
    r = status_of(cfg, HIGH_SUN, {9: 0, 10: 0}, missing={11})
    assert r.status == S.STATUS_UNKNOWN
    assert r.reason_flags & S.FLAG_CFC_MISSING
    r = status_of(cfg, HIGH_SUN, {}, missing=set(range(4, 18)))
    assert r.status == S.STATUS_UNKNOWN and r.n_ok_h == 0


def test_missing_cfc_but_clouds_rule_out_anyway(cfg):
    # bewölkt 7–10 und 12–15, nur 11 UTC fehlt → nirgends 3 mögliche Stunden am Stück
    r = status_of(cfg, HIGH_SUN, {}, missing={11})
    assert r.status == S.STATUS_CLOUD


def test_missing_snow_is_not_snow_free(cfg):
    r = status_of(cfg, HIGH_SUN, {9: 0, 10: 0, 11: 0}, snow=None)
    assert r.status == S.STATUS_UNKNOWN
    assert r.reason_flags & S.FLAG_SNOW_UNKNOWN


def test_no_weekly_row_is_unknown(cfg):
    sun, cf = make_inputs(cfg, DAY, HIGH_SUN, {9: 0, 10: 0, 11: 0})
    hourly = S.hourly_states(sun, cf, cfg)
    empty = pd.DataFrame(columns=["cell_id", "iso_year", "iso_week", "snow_pct", "n_obs", "n_scenes"])
    assert S.daily_status(hourly, empty, [DAY], cfg).iloc[0].status == S.STATUS_UNKNOWN


def test_low_sun_is_unsuitable_even_without_data(cfg):
    r = status_of(cfg, {10: 36.0, 11: 36.0}, {}, snow=None, missing=set(range(4, 18)))
    assert r.status == S.STATUS_SUN
    assert r.reason_flags & S.FLAG_SUN


def test_known_snow_excludes_even_with_missing_cfc(cfg):
    r = status_of(cfg, HIGH_SUN, {}, snow=40.0, missing=set(range(4, 18)))
    assert r.status == S.STATUS_SNOW


def test_all_three_conditions_required(cfg):
    clear = {9: 0, 10: 0, 11: 0}
    assert status_of(cfg, HIGH_SUN, clear, snow=0).status == S.STATUS_SUITABLE
    assert status_of(cfg, {9: 50, 10: 50}, clear, snow=0).status == S.STATUS_SUN
    assert status_of(cfg, HIGH_SUN, {9: 0, 10: 0, 11: 30}, snow=0).status == S.STATUS_CLOUD
    assert status_of(cfg, HIGH_SUN, clear, snow=20).status == S.STATUS_SNOW


def test_clear_hours_must_coincide_with_high_sun(cfg):
    # wolkenfrei nur 5–7 UTC, Sonne erst ab 7 UTC hoch genug → nicht geeignet
    r = status_of(cfg, HIGH_SUN, {5: 0, 6: 0, 7: 0})
    assert r.status == S.STATUS_CLOUD


@pytest.mark.parametrize("day,utc_hour,local_hour", [
    (dt.date(2021, 3, 27), 10, 11),   # MEZ
    (dt.date(2021, 3, 28), 10, 12),   # MESZ ab 28.3.2021
    (dt.date(2021, 10, 30), 10, 12),  # MESZ
    (dt.date(2021, 10, 31), 10, 11),  # MEZ ab 31.10.2021
])
def test_local_time_dst(cfg, day, utc_hour, local_hour):
    sun, cf = make_inputs(cfg, day, {utc_hour: 50.0}, {utc_hour: 0.0})
    h = S.hourly_states(sun, cf, cfg)
    rec = h[pd.DatetimeIndex(h["time_utc"]).hour == utc_hour].iloc[0]
    assert rec["local_hour"] == local_hour
    assert rec["date"] == day


def test_absent_cfc_rows_are_missing(cfg):
    sun, cf = make_inputs(cfg, DAY, HIGH_SUN, {9: 0, 10: 0, 11: 0})
    h = S.hourly_states(sun, cf.iloc[0:0], cfg)   # keine CFC-Zeilen vorhanden
    assert h["cfc_missing"].all()
    assert set(h["missing_reason"]) == {"absent"}
    r = S.daily_status(h, weekly_for(DAY, 0.0), [DAY], cfg).iloc[0]
    assert r.status == S.STATUS_UNKNOWN
