"""SCL: Mischen mehrerer Orbits, Fensterlesen auf dem 20-m-Gitter, Schneeanteil, Abdeckung, ISO-Wochen."""
import datetime as dt

import numpy as np
import pandas as pd
import pytest
import rasterio
from rasterio.io import MemoryFile
from rasterio.transform import from_origin

from fse import snow


def counts_row(cfg, cell="C", date=dt.date(2023, 4, 3), **n):
    """Zählzeile; Schlüssel n4=… für alle Pixel, g4=… für Gletscherpixel, n_mask/n_mask_glacier direkt."""
    rec = {"cell_id": cell, "date": date, "item_ids": "x", "n_mask": n.pop("n_mask", 1000),
           "n_mask_glacier": n.pop("n_mask_glacier", 0)}
    rec.update({c: 0 for c in snow.COUNT_COLS + snow.GLACIER_COLS})
    rec.update({f"{k[0]}_{int(k[1:]):02d}": v for k, v in n.items()})
    return rec


def test_merge_prefers_valid_pixels(cfg):
    lut = snow._rank_lut(cfg)
    a = np.array([[0, 9, 4, 6]], dtype=np.uint8)    # NoData, Wolke, Vegetation, Wasser
    b = np.array([[5, 11, 9, 0]], dtype=np.uint8)
    m = snow.merge_scl([a, b], lut)
    assert m.tolist() == [[5, 11, 4, 6]]


def test_unexpected_class_raises():
    arr = np.array([[4, 12]], dtype=np.uint8)
    with pytest.raises(ValueError):
        snow.count_classes(arr, np.ones_like(arr, bool), 11)


def test_water_excluded_from_snow_share_but_counts_for_coverage(cfg):
    df = pd.DataFrame([counts_row(cfg, n_mask=1000, n4=300, n11=100, n6=400, n9=200)])
    o = snow.snow_observations(df, cfg).iloc[0]
    assert o.coverage == pytest.approx(0.8)        # (300 + 100 + 400) / 1000
    assert o.valid
    assert o.snow_pct == pytest.approx(25.0)       # 100 / (300 + 100)


def test_insufficient_coverage_is_invalid(cfg):
    df = pd.DataFrame([counts_row(cfg, n_mask=1000, n4=500, n11=199, n9=301)])
    o = snow.snow_observations(df, cfg).iloc[0]
    assert o.coverage == pytest.approx(0.699)
    assert not o.valid and np.isnan(o.snow_pct)


def test_coverage_threshold_configurable(cfg):
    cfg["thresholds"]["min_scl_coverage"] = 0.5
    df = pd.DataFrame([counts_row(cfg, n_mask=1000, n4=600, n9=400)])
    assert snow.snow_observations(df, cfg).iloc[0].valid


def test_only_water_is_invalid(cfg):
    df = pd.DataFrame([counts_row(cfg, n_mask=1000, n6=1000)])
    o = snow.snow_observations(df, cfg).iloc[0]
    assert not o.valid


def test_weekly_mean_of_valid_daily_shares(cfg):
    rows = [counts_row(cfg, date=dt.date(2023, 4, 3), n4=900, n11=100),      # 10 %
            counts_row(cfg, date=dt.date(2023, 4, 5), n4=700, n11=300),      # 30 %
            counts_row(cfg, date=dt.date(2023, 4, 7), n4=100, n9=900),       # ungültig
            counts_row(cfg, date=dt.date(2023, 4, 10), n9=1000)]             # nächste Woche, ungültig
    wk = snow.snow_weekly(snow.snow_observations(pd.DataFrame(rows), cfg))
    w14 = wk[(wk.iso_year == 2023) & (wk.iso_week == 14)].iloc[0]
    assert w14.snow_pct == pytest.approx(20.0) and w14.n_obs == 2 and w14.n_scenes == 3
    w15 = wk[(wk.iso_year == 2023) & (wk.iso_week == 15)].iloc[0]
    assert w15.n_obs == 0 and np.isnan(w15.snow_pct)


def test_iso_week_across_year_and_season_boundary(cfg):
    rows = [counts_row(cfg, date=dt.date(2021, 2, 28), n4=1000),   # Sonntag → ISO-Woche 8
            counts_row(cfg, date=dt.date(2021, 3, 1), n4=1000)]    # Montag → ISO-Woche 9
    o = snow.snow_observations(pd.DataFrame(rows), cfg)
    assert o.iso_week.tolist() == [8, 9]
    o = snow.snow_observations(pd.DataFrame([counts_row(cfg, date=dt.date(2023, 1, 1), n4=1)]), cfg)
    assert (o.iso_year.iloc[0], o.iso_week.iloc[0]) == (2022, 52)


def _mem_raster(left, top, w, h, value=4):
    data = np.full((1, h, w), value, dtype=np.uint8)
    mem = MemoryFile()
    with mem.open(driver="GTiff", width=w, height=h, count=1, dtype="uint8", crs="EPSG:2056",
                  transform=from_origin(left, top, 20, 20), nodata=0) as ds:
        ds.write(data)
    return mem


def test_read_cell_window_partial_overlap():
    # Mosaik deckt nur die östliche Hälfte einer 1-km-Zelle ab (50 × 50 px)
    mem = _mem_raster(2600500, 1201000, 100, 100)
    with mem.open() as src:
        arr = snow.read_cell_window(src, 2600000, 1200000, 1000)
    assert arr.shape == (50, 50)
    assert (arr[:, :25] == 0).all() and (arr[:, 25:] == 4).all()


def test_read_cell_window_outside_returns_none():
    mem = _mem_raster(2700000, 1201000, 10, 10)
    with mem.open() as src:
        assert snow.read_cell_window(src, 2600000, 1200000, 1000) is None


def test_read_cell_window_misaligned_raises():
    mem = _mem_raster(2600010, 1201000, 100, 100)
    with mem.open() as src:
        with pytest.raises(ValueError):
            snow.read_cell_window(src, 2600000, 1200000, 1000)


# --- Gletschermaske (Entscheid B) ------------------------------------------------------------------

def test_glacier_pixels_removed_from_snow_share_and_coverage(cfg):
    # 1000 Pixel, davon 200 Gletscher (150 als Schnee/Eis, 50 Wolke)
    row = counts_row(cfg, n_mask=1000, n4=600, n11=200, n9=200, n_mask_glacier=200, g11=150, g9=50)
    o = snow.snow_observations(pd.DataFrame([row]), cfg).iloc[0]
    assert cfg["glaciers"]["exclude"] is True
    assert o.n_mask == 800
    assert o.coverage == pytest.approx((600 + 50) / 800)
    assert o.snow_pct == pytest.approx(100 * 50 / 650)


def test_glacier_exclusion_off_reproduces_prd_rule(cfg):
    cfg["glaciers"]["exclude"] = False
    row = counts_row(cfg, n_mask=1000, n4=600, n11=200, n9=200, n_mask_glacier=200, g11=150, g9=50)
    o = snow.snow_observations(pd.DataFrame([row]), cfg).iloc[0]
    assert o.coverage == pytest.approx(0.8)
    assert o.snow_pct == pytest.approx(25.0)


def test_missing_glacier_columns_raise(cfg):
    row = counts_row(cfg, n4=900)
    df = pd.DataFrame([row]).drop(columns=snow.GLACIER_COLS)
    with pytest.raises(ValueError):
        snow.snow_observations(df, cfg)


def test_glacier_masks_inside_cell_mask(cfg):
    import geopandas as gpd
    from shapely.geometry import box
    e0, n0, size = 2600000, 1150000, cfg["grid"]["cell_size_m"]
    cell_geom = box(e0, n0, e0 + size / 2, n0 + size)              # nur die westliche Hälfte ist CH
    cells = gpd.GeoDataFrame({"cell_id": ["C"], "e_min": [e0], "n_min": [n0]}, geometry=[cell_geom], crs=2056)
    glac = gpd.GeoDataFrame(geometry=[box(e0 + 10000, n0, e0 + 14000, n0 + 1000)], crs=2056)   # 2 km in CH, 2 km ausserhalb
    masks = snow.cell_masks(cells, cfg)
    g = snow.glacier_masks(cells, glac, masks, cfg)["C"]
    assert g.sum() == (2500 // 20) * (1000 // 20)                   # nur der Teil innerhalb Zelle ∩ CH
    assert not (g & ~masks["C"]).any()


def test_glacier_cells_area(cfg):
    import geopandas as gpd
    from shapely.geometry import box
    from fse.glaciers import glacier_cells
    cells = gpd.GeoDataFrame({"cell_id": ["A", "B"]}, geometry=[box(0, 0, 25000, 25000), box(25000, 0, 50000, 25000)], crs=2056)
    glac = gpd.GeoDataFrame(geometry=[box(24000, 0, 26000, 1000)], crs=2056)
    t = glacier_cells(cells, glac).set_index("cell_id")
    assert t.loc["A", "glacier_km2"] == pytest.approx(1.0)
    assert t.loc["B", "glacier_share"] == pytest.approx(1e6 / 625e6, rel=1e-3)
