"""Konfiguration, Zeiträume und Sonnenstand."""
import datetime as dt

import pandas as pd
import pytest

from fse import sun
from fse.config import in_season, iso_week_bounds, region_dates


def test_binding_values_unchanged(cfg):
    t = cfg["thresholds"]
    assert (t["cfc_max_pct"], t["snow_max_pct"], t["sun_min_elevation_deg"], t["min_consecutive_hours"]) == (10, 5, 35, 3)
    assert cfg["grid"]["cell_size_m"] == 25000 and cfg["grid"]["crs"] == "EPSG:2056"
    assert cfg["scl"]["snow_class"] == 11 and cfg["scl"]["water_class"] == 6
    assert (cfg["period"]["start_year"], cfg["period"]["end_year"]) == (2021, 2025)


def test_season(cfg):
    assert in_season(dt.date(2021, 3, 1), cfg) and in_season(dt.date(2021, 10, 31), cfg)
    assert not in_season(dt.date(2021, 2, 28), cfg) and not in_season(dt.date(2021, 11, 1), cfg)
    days = region_dates(cfg, "ch")
    assert len(days) == 5 * 245 and days[0] == dt.date(2021, 3, 1) and days[-1] == dt.date(2025, 10, 31)


def test_iso_week_bounds():
    lo, hi = iso_week_bounds([dt.date(2023, 4, 1), dt.date(2023, 4, 30)])
    assert lo == dt.date(2023, 3, 27) and hi == dt.date(2023, 4, 30)


def test_slot_window_must_stay_in_local_day(cfg):
    cfg["clouds"]["daytime_hours_utc"] = [0, 24]
    with pytest.raises(ValueError):
        sun.slot_times([dt.date(2023, 6, 1)], cfg)


def test_sun_elevation_bern_summer_noon(cfg):
    cells = pd.DataFrame({"cell_id": ["X"], "centre_lat": [46.95], "centre_lon": [7.45]})
    df = sun.compute_sun(cells, [dt.date(2023, 6, 21)], cfg)
    rec = df[pd.DatetimeIndex(df["time_utc"]).hour == 11].iloc[0]
    # Mittagshöhe ≈ 90 − 46.95 + 23.44 = 66.5°; Slotmitte 11:30 UTC liegt nahe am wahren Mittag
    assert rec.sun_elev_deg == pytest.approx(66.5, abs=0.6)
    assert df["sun_elev_deg"].max() < 66.6


def test_late_october_never_35_degrees(cfg):
    cells = pd.DataFrame({"cell_id": ["X"], "centre_lat": [46.0], "centre_lon": [8.95]})
    df = sun.compute_sun(cells, [dt.date(2023, 10, 31)], cfg)
    assert df["sun_elev_deg"].max() < 35


def test_min_ch_share_excludes_tiny_cells(cfg):
    from shapely.geometry import box
    from fse.grid import build_cells

    # künstliche "Schweiz": eine volle Zelle plus ein Streifen von 0,5 % einer Nachbarzelle
    ch = box(2600000, 1200000, 2625000, 1225000).union(box(2625000, 1200000, 2625125, 1225000))
    cells = build_cells(cfg, ch)
    assert cells["cell_id"].tolist() == ["E2600_N1200"]
    cfg["grid"]["min_ch_share"] = 0.0
    assert len(build_cells(cfg, ch)) == 2
