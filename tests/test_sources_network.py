"""Prüft gegen data.geo.admin.ch, dass alle verwendeten STAC-Assets real existieren und die erwartete Struktur
haben (keine erfundenen Asset-Namen). Nur Kataloge und Dateiköpfe, keine grossen Downloads.

Ausführen: pytest -m network   (sonst mit -m "not network" überspringen)
"""
import datetime as dt

import netCDF4
import pytest
import rasterio

from fse import s2_catalog
from fse.clouds import list_archive_assets
from fse.config import region_dates
from fse.io_utils import get_json
from fse.snow import GDAL_ENV

pytestmark = pytest.mark.network


def test_cfc_hourly_assets_for_every_season_month(cfg):
    assets = list_archive_assets(cfg, cfg["sources"]["clouds_asset_marker"])
    months = sorted({(d.year, d.month) for d in region_dates(cfg, "ch")})
    missing = [f"{y}-{m:02d}" for y, m in months if f"{y:04d}{m:02d}01" not in assets]
    assert len(months) == 40 and not missing
    assert all(a["checksum"] for a in assets.values())


def test_cfc_daily_assets_for_crosscheck(cfg):
    assets = list_archive_assets(cfg, cfg["sources"]["clouds_daily_asset_marker"])
    for y in range(cfg["period"]["start_year"], cfg["period"]["end_year"] + 1):
        assert f"{y}0101" in assets, y


def test_cfc_file_structure(cfg):
    a = list_archive_assets(cfg, cfg["sources"]["clouds_asset_marker"])["20230701"]
    with netCDF4.Dataset(a["href"] + "#mode=bytes") as ds:
        assert ds.variables["CFC"].dimensions == ("time", "lat", "lon")
        assert ds.variables["CFC"].units == "%"
        assert ds.variables["time"].units.startswith("hours since")
        assert ds.product_version == cfg["clouds"]["expected_product_version"]
        assert (ds.dimensions["lat"].size, ds.dimensions["lon"].size) == (103, 241)


def test_scl_asset_is_cog_on_20m_lv95_grid(cfg):
    items = s2_catalog.search_scl_items(cfg, dt.date(2023, 7, 10), dt.date(2023, 7, 16))
    assert len(items) > 0
    assert items["scl_key"].str.endswith(cfg["sources"]["s2_scl_suffix"]).all()
    with rasterio.Env(**GDAL_ENV), rasterio.open(items["scl_href"].iloc[0]) as src:
        assert src.crs.to_epsg() == 2056 and src.res == (20.0, 20.0) and src.dtypes[0] == "uint8"
        assert src.nodata == 0
        assert src.transform.c % 20 == 0 and src.transform.f % 20 == 0


def test_no_imagery_list_available(cfg):
    df = s2_catalog.fetch_no_imagery(cfg)
    assert len(df) > 0 and {"date", "remark"} <= set(df.columns)


@pytest.mark.parametrize("collection,item,suffix", [
    ("boundaries_collection", "boundaries_item", "boundaries_asset_suffix"),
])
def test_boundaries_asset(cfg, collection, item, suffix):
    s = cfg["sources"]
    it = get_json(f"{s['stac_api']}/collections/{s[collection]}/items/{s[item]}")
    assert sum(k.endswith(s[suffix]) for k in it["assets"]) == 1


def test_glacier_asset(cfg):
    g = cfg["glaciers"]
    it = get_json(f"{cfg['sources']['stac_api']}/collections/{g['collection']}/items/{g['item']}")
    keys = [k for k in it["assets"] if k.endswith(g["asset_suffix"])]
    assert len(keys) == 1 and it["assets"][keys[0]].get("file:checksum")
