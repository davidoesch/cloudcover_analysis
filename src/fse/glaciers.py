"""Statische Gletschermaske aus swissTLM3D (Bodenbedeckung, Objektart „Gletscher“).

Entscheid B (4. Dezember 2026): SCL-Klasse 11 umfasst Schnee *und* Eis. Gletscherflächen werden deshalb
aus der Schneeberechnung ausgenommen, damit die 5-%-Grenze nur saisonalen Schnee misst.

- Quelle: swissTLM3D, Ausgabe `glaciers.item` (Standard 2021-04 = Beginn des Untersuchungszeitraums).
  Gletscher schrumpfen; die Ausdehnung 2021 deckt das Eis aller Jahre 2021–2025 ab.
- Aus dem 2,5–4,8 GB grossen ZIP werden per HTTP-Range nur die Shapefile-Teile der Bodenbedeckung
  gelesen (ca. 1 GB komprimiert), nacheinander entpackt, gefiltert und sofort wieder gelöscht.
  zipfile prüft beim Lesen die CRC32 jedes Teils. Die Checksumme des ganzen ZIP lässt sich ohne
  Volldownload nicht prüfen; sie wird im Manifest festgehalten.
- Gespeichert wird nur die Gletscher-Teilmenge (2D, EPSG:2056) als GeoPackage plus Metadaten-JSON.
"""
from __future__ import annotations

import io
import json
import logging
import shutil
import zipfile
from pathlib import Path

import geopandas as gpd
import numpy as np
import pandas as pd
import pyogrio
import shapely

from .config import raw_dir
from .io_utils import get_json, session

log = logging.getLogger("fse.glaciers")


class HttpRangeFile(io.RawIOBase):
    """Nur-Lese-Datei über HTTP-Range-Requests (für zipfile: Zentralverzeichnis + einzelne Teile)."""

    def __init__(self, url: str):
        self.url = url
        self.s = session()
        h = self.s.head(url, allow_redirects=True, timeout=60)
        h.raise_for_status()
        self.size = int(h.headers["Content-Length"])
        self.pos = 0

    def readable(self) -> bool:
        return True

    def seekable(self) -> bool:
        return True

    def tell(self) -> int:
        return self.pos

    def seek(self, offset: int, whence: int = 0) -> int:
        self.pos = offset if whence == 0 else self.pos + offset if whence == 1 else self.size + offset
        return self.pos

    def readinto(self, b) -> int:
        n = min(len(b), self.size - self.pos)
        if n <= 0:
            return 0
        r = self.s.get(self.url, headers={"Range": f"bytes={self.pos}-{self.pos + n - 1}"}, timeout=300)
        r.raise_for_status()
        if r.status_code != 206 or len(r.content) != n:
            raise IOError(f"Range-Request fehlgeschlagen ({r.status_code}, {len(r.content)} statt {n} Bytes)")
        b[:n] = r.content
        self.pos += n
        return n


def _horizontal_epsg(crs) -> int | None:
    """EPSG-Code der Lage; bei einem zusammengesetzten CRS (z. B. LV95 + LN02 = 2056+5728) der horizontale Teil."""
    if crs is None:
        return None
    if crs.is_compound:
        return crs.sub_crs_list[0].to_epsg()
    return crs.to_epsg()


def glacier_path(cfg: dict) -> Path:
    return raw_dir(cfg, "glaciers") / f"glaciers_{cfg['glaciers']['item']}.gpkg"


def fetch_glaciers(cfg: dict) -> Path:
    """Gletscherpolygone einmalig aus swissTLM3D extrahieren (fortsetzbar: vorhandene Datei wird verwendet)."""
    g = cfg["glaciers"]
    target = glacier_path(cfg)
    meta_path = target.with_suffix(".json")
    if target.exists() and meta_path.exists():
        return target
    item = get_json(f"{cfg['sources']['stac_api']}/collections/{g['collection']}/items/{g['item']}")
    keys = [k for k in item["assets"] if k.endswith(g["asset_suffix"])]
    if len(keys) != 1:
        raise RuntimeError(f"Asset *{g['asset_suffix']} nicht eindeutig: {list(item['assets'])}")
    asset = item["assets"][keys[0]]
    z = zipfile.ZipFile(io.BufferedReader(HttpRangeFile(asset["href"]), 8 << 20))
    members = [i for i in z.infolist() if g["layer_pattern"] in i.filename]
    stems = sorted({Path(i.filename).with_suffix("").as_posix() for i in members if i.filename.endswith(".shp")})
    if not stems:
        raise RuntimeError(f"Keine Shapefiles mit '{g['layer_pattern']}' im ZIP")
    tmp = target.parent / "_tmp"
    parts, used = [], []
    for stem in stems:
        shutil.rmtree(tmp, ignore_errors=True)
        tmp.mkdir()
        try:
            for i in members:
                if Path(i.filename).with_suffix("").as_posix() != stem:
                    continue
                log.info("Lese %s (%.0f MB komprimiert)", i.filename, i.compress_size / 1e6)
                with z.open(i) as fin, open(tmp / Path(i.filename).name, "wb") as fout:
                    shutil.copyfileobj(fin, fout, 8 << 20)   # CRC32 wird am Ende geprüft
                used.append({"member": i.filename, "crc32": f"{i.CRC:08x}", "size": i.file_size})
            shp = tmp / (Path(stem).name + ".shp")
            gdf = pyogrio.read_dataframe(shp, where=f"OBJEKTART = '{g['objektart']}'",
                                         columns=["UUID", "OBJEKTART", "REVISION_J", "HERKUNFT_J"])
            if _horizontal_epsg(gdf.crs) != 2056:
                raise RuntimeError(f"Unerwartetes CRS in {shp.name}: {gdf.crs}")
            gdf = gdf.set_crs(2056, allow_override=True)   # LV95 + LN02 → nur Lage (Höhe wird verworfen)
            log.info("%s: %d Gletscherpolygone", shp.name, len(gdf))
            parts.append(gdf)
        finally:
            shutil.rmtree(tmp, ignore_errors=True)
    gdf = gpd.GeoDataFrame(pd.concat(parts, ignore_index=True), crs="EPSG:2056")
    gdf["geometry"] = shapely.make_valid(shapely.force_2d(gdf.geometry.values))
    gdf = gdf.drop_duplicates("UUID").reset_index(drop=True)   # Objekte an der Ost/West-Naht
    part = target.with_name(target.stem + ".part.gpkg")
    part.unlink(missing_ok=True)
    gdf.to_file(part, driver="GPKG", layer="gletscher")
    part.replace(target)
    meta = {"collection": g["collection"], "item": g["item"], "href": asset["href"],
            "zip_checksum": asset.get("file:checksum"), "objektart": g["objektart"], "members": used,
            "n_polygons": len(gdf), "area_km2": round(float(gdf.area.sum()) / 1e6, 3)}
    meta_path.write_text(json.dumps(meta, indent=1), encoding="utf-8")
    log.info("Gletscher: %d Polygone, %.1f km²", meta["n_polygons"], meta["area_km2"])
    return target


def load_glaciers(cfg: dict) -> gpd.GeoDataFrame:
    path = fetch_glaciers(cfg)
    gdf = gpd.read_file(path, layer="gletscher")
    if gdf.crs.to_epsg() != 2056:
        raise RuntimeError(f"Unerwartetes CRS der Gletschermaske: {gdf.crs}")
    return gdf


def glacier_meta(cfg: dict) -> dict:
    p = glacier_path(cfg).with_suffix(".json")
    return json.loads(p.read_text(encoding="utf-8")) if p.exists() else {}


def glacier_cells(cells, glaciers: gpd.GeoDataFrame) -> pd.DataFrame:
    """Gletscherfläche pro Zelle (innerhalb Zelle ∩ CH) und Anteil an der CH-Fläche der Zelle."""
    tree = shapely.STRtree(glaciers.geometry.values)
    rows = []
    for row in cells.itertuples():
        idx = tree.query(row.geometry, predicate="intersects")
        area = float(shapely.area(shapely.intersection(glaciers.geometry.values[idx], row.geometry)).sum()) if len(idx) else 0.0
        rows.append({"cell_id": row.cell_id, "glacier_km2": round(area / 1e6, 3),
                     "glacier_share": round(area / row.geometry.area, 5) if row.geometry.area else np.nan})
    return pd.DataFrame(rows)
