"""CLOUDS: Duplikat-Erkennung, flächengewichtete Aggregation, Monatstabelle."""
import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from fse import clouds

LAT = 46.5 + np.arange(20) / 48.0
LON = 7.2 + np.arange(30) / 48.0


@pytest.fixture(scope="module")
def cells():
    # zwei 10-km-Testzellen mitten im synthetischen Raster (LV95)
    return gpd.GeoDataFrame({"cell_id": ["A", "B"]},
                            geometry=[box(2590000, 1170000, 2600000, 1180000),
                                      box(2600000, 1170000, 2610000, 1175000)], crs="EPSG:2056")


@pytest.fixture(scope="module")
def weights(cells):
    return clouds.compute_weights(LAT, LON, cells, "EPSG:2056")


def test_weights_sum_to_one_and_full_coverage(weights):
    W, coverage = weights
    assert np.allclose(W.sum(1), 1.0)
    assert np.allclose(coverage, 1.0, atol=1e-9)
    assert ((W > 0).sum(1) > 10).all()


def test_constant_field_gives_constant_mean(weights):
    W, _ = weights
    frames = np.full((3, len(LAT) * len(LON)), 37.0, dtype=np.float32)
    cfc, missing = clouds.aggregate_frames(frames, W)
    assert np.allclose(cfc, 37.0) and not missing.any()


def test_area_weighted_mean_matches_brute_force(cells, weights):
    """Vergleich mit einer unabhängigen Monte-Carlo-Flächenschätzung (Punkte in der Zelle)."""
    W, _ = weights
    rng = np.random.default_rng(0)
    field = rng.uniform(0, 100, size=(len(LAT), len(LON))).astype(np.float32)
    cfc, _ = clouds.aggregate_frames(field.reshape(1, -1), W)
    from pyproj import Transformer
    tr = Transformer.from_crs("EPSG:2056", "EPSG:4326", always_xy=True)
    e = rng.uniform(2590000, 2600000, 200000)
    n = rng.uniform(1170000, 1180000, 200000)
    lon, lat = tr.transform(e, n)
    edges_lat = clouds._edges(LAT)
    edges_lon = clouds._edges(LON)
    i = np.searchsorted(edges_lat, lat) - 1
    j = np.searchsorted(edges_lon, lon) - 1
    assert np.isclose(cfc[0, 0], field[i, j].mean(), atol=0.3)


def test_missing_pixel_makes_cell_missing(weights):
    W, _ = weights
    frames = np.full((1, len(LAT) * len(LON)), 5.0, dtype=np.float32)
    px = np.nonzero(W[0])[0][0]
    frames[0, px] = np.nan
    cfc, missing = clouds.aggregate_frames(frames, W)
    assert missing[0, 0] and np.isnan(cfc[0, 0])
    assert not missing[0, 1]


def test_duplicate_and_fill_detection():
    t = pd.date_range("2021-03-03 08:00", periods=5, freq="h", tz="UTC")
    rng = np.random.default_rng(1)
    f = rng.uniform(0, 100, (5, 50)).astype(np.float32)
    f[2] = f[1]          # Persistenz-Füllung
    f[3] = f[1]
    f[4] = np.nan        # Fill
    r = clouds.flag_missing_frames(t, f)
    assert r.tolist() == ["", "", "duplicate", "duplicate", "fill"]


def test_duplicate_only_for_consecutive_hours():
    t = pd.DatetimeIndex(["2021-03-03 08:00", "2021-03-03 10:00"], tz="UTC")
    f = np.ones((2, 4), dtype=np.float32)
    assert clouds.flag_missing_frames(t, f).tolist() == ["", ""]


def test_month_table_marks_absent_and_duplicate(cfg, cells, weights):
    W, _ = weights
    cfg["clouds"]["daytime_hours_utc"] = [8, 12]
    times = pd.date_range("2021-04-01", "2021-04-30 23:00", freq="h", tz="UTC")
    times = times[times != pd.Timestamp("2021-04-02 09:00", tz="UTC")]   # fehlt in der Datei
    rng = np.random.default_rng(2)
    frames = rng.uniform(0, 100, (len(times), len(LAT) * len(LON))).astype(np.float32)
    k = times.get_loc(pd.Timestamp("2021-04-03 10:00", tz="UTC"))
    frames[k] = frames[k - 1]
    data = {"times": times, "frames": frames, "product_version": "v4.2.0", "date_created": None}
    df, qc = clouds.month_to_table(cfg, data, cells, W, pd.Timestamp(2021, 4, 1, tz="UTC"))
    assert len(df) == 30 * 4 * 2
    rec = df.set_index(["cell_id", "time_utc"])
    assert rec.loc[("A", pd.Timestamp("2021-04-02 09:00", tz="UTC")), "missing_reason"] == "absent"
    assert rec.loc[("B", pd.Timestamp("2021-04-03 10:00", tz="UTC")), "missing_reason"] == "duplicate"
    assert np.isnan(rec.loc[("B", pd.Timestamp("2021-04-03 10:00", tz="UTC")), "cfc_mean"])
    assert qc["daytime_missing"] == {"absent": 1, "duplicate": 1}
