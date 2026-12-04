"""25-km-Rasterzellen in LV95 (EPSG:2056), verschnitten mit der Landesgrenze.

Jede Zelle hat
- `geometry`    : Zelle ∩ Schweiz (Bezugsfläche aller Statistiken, Entscheid A1)
- `e_min/n_min` : linke untere Ecke des vollen Quadrats (Zellkanten liegen auf Vielfachen von 25 km)
- `centre_*`    : geometrisches Zentrum des vollen Quadrats (Punkt für den Sonnenstand, PRD Kap. 3)
"""
from __future__ import annotations

import logging
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely
from shapely.geometry import box

from .config import interim_dir, raw_dir
from .io_utils import download_file, get_json

log = logging.getLogger("fse.grid")


def fetch_boundary(cfg: dict) -> Path:
    """swissBOUNDARIES3D (GPKG) über die realen STAC-Assets laden und entpacken."""
    src = cfg["sources"]
    item = get_json(f"{src['stac_api']}/collections/{src['boundaries_collection']}/items/{src['boundaries_item']}")
    keys = [k for k in item["assets"] if k.endswith(src["boundaries_asset_suffix"])]
    if len(keys) != 1:
        raise RuntimeError(f"GPKG-Asset nicht eindeutig gefunden: {list(item['assets'])}")
    asset = item["assets"][keys[0]]
    out = raw_dir(cfg, "boundaries")
    zpath = download_file(asset["href"], out / keys[0], asset.get("file:checksum"))
    with zipfile.ZipFile(zpath) as z:
        gpkgs = [n for n in z.namelist() if n.endswith(".gpkg")]
        if len(gpkgs) != 1:
            raise RuntimeError(f"Unerwarteter ZIP-Inhalt: {z.namelist()}")
        target = out / gpkgs[0]
        if not target.exists():
            z.extract(gpkgs[0], out)
    return target


def load_switzerland(cfg: dict) -> shapely.Geometry:
    """Landesgebiet der Schweiz (inkl. Seen, ohne Enklaven) als 2D-Geometrie in EPSG:2056."""
    gpkg = fetch_boundary(cfg)
    src = cfg["sources"]
    gdf = gpd.read_file(gpkg, layer=src["boundaries_layer"])
    gdf = gdf[gdf["icc"] == src["boundaries_country_code"]]
    if len(gdf) != 1:
        raise RuntimeError(f"Landesgebiet {src['boundaries_country_code']} nicht eindeutig: {len(gdf)} Objekte")
    if gdf.crs.to_epsg() != 2056:
        raise RuntimeError(f"Unerwartetes CRS der Landesgrenze: {gdf.crs}")
    geom = shapely.force_2d(gdf.geometry.iloc[0])
    return shapely.make_valid(geom)


def build_cells(cfg: dict, switzerland: shapely.Geometry, bbox_lv95: list | None = None) -> gpd.GeoDataFrame:
    """Alle 25-km-Zellen, welche die Schweiz schneiden; optional auf eine Bounding Box eingeschränkt."""
    g = cfg["grid"]
    size = g["cell_size_m"]
    rows = []
    for r in range(g["nrows"]):
        for c in range(g["ncols"]):
            e0 = g["origin_e"] + c * size
            n0 = g["origin_n"] + r * size
            if bbox_lv95 is not None:
                # nur Zellen, die vollständig innerhalb der Region-Box liegen
                if e0 < bbox_lv95[0] or n0 < bbox_lv95[1] or e0 + size > bbox_lv95[2] or n0 + size > bbox_lv95[3]:
                    continue
            square = box(e0, n0, e0 + size, n0 + size)
            part = shapely.intersection(square, switzerland)
            if part.is_empty or part.area <= 0:
                continue
            if part.area / square.area < g.get("min_ch_share", 0.0):
                log.info("Zelle E%d_N%d ausgeschlossen: CH-Anteil %.4f < %.4f", e0 // 1000, n0 // 1000,
                         part.area / square.area, g["min_ch_share"])
                continue
            rows.append({
                "cell_id": f"E{e0 // 1000}_N{n0 // 1000}",
                "col": c, "row": r, "e_min": e0, "n_min": n0,
                "ch_area_km2": part.area / 1e6,
                "ch_share": part.area / square.area,
                "centre_e": e0 + size / 2, "centre_n": n0 + size / 2,
                "geometry": part,
            })
    if not rows:
        raise RuntimeError("Keine Rasterzelle schneidet die Schweiz in der gewählten Region")
    cells = gpd.GeoDataFrame(rows, geometry="geometry", crs=g["crs"])
    centres = gpd.GeoSeries(gpd.points_from_xy(cells["centre_e"], cells["centre_n"]), crs=g["crs"]).to_crs("EPSG:4326")
    cells["centre_lon"] = np.round(centres.x.to_numpy(), 6)
    cells["centre_lat"] = np.round(centres.y.to_numpy(), 6)
    return cells.sort_values(["row", "col"], ascending=[False, True]).reset_index(drop=True)


def cells_path(cfg: dict, region: str) -> Path:
    return interim_dir(cfg, region) / "cells.parquet"


def run_grid(cfg: dict, region: str, force: bool = False) -> gpd.GeoDataFrame:
    path = cells_path(cfg, region)
    if path.exists() and not force:
        return gpd.read_parquet(path)
    ch = load_switzerland(cfg)
    cells = build_cells(cfg, ch, cfg["regions"][region].get("bbox_lv95"))
    cells.to_parquet(path, index=False)
    log.info("%d Rasterzellen für Region '%s' erstellt (CH-Fläche %.0f km²)",
             len(cells), region, cells["ch_area_km2"].sum())
    return cells


def load_cells(cfg: dict, region: str) -> gpd.GeoDataFrame:
    path = cells_path(cfg, region)
    if not path.exists():
        raise FileNotFoundError(f"{path} fehlt – zuerst Schritt 'grid' ausführen")
    return gpd.read_parquet(path)


def cell_table(cells: gpd.GeoDataFrame) -> pd.DataFrame:
    """Zellattribute ohne Geometrie (für Exporte)."""
    return pd.DataFrame(cells.drop(columns="geometry"))
