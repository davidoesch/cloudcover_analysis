"""Schneeanteil aus swissEO S2-SR v200 SCL (20 m) pro Rasterzelle und ISO-Kalenderwoche.

Ablauf pro Kalendertag:
1. Alle Items (Orbits) des Tages per COG-Streaming lesen – nur das SCL-Asset, nur volle Auflösung.
   Die Overviews der SCL-COGs sind nicht klassentreu (Mischwerte), deshalb wird nie eine reduzierte
   Auflösung gelesen.
2. Pro Zelle ein Fenster von 1250 × 1250 Pixeln (25 km / 20 m). Die Zellkanten liegen exakt auf dem
   20-m-Pixelgitter der Mosaike; das wird beim Lesen geprüft.
3. Mehrere Orbits desselben Tages werden pixelweise zu einer Tagesbeobachtung gemischt (A8):
   Ein gültiges Pixel (Land/Wasser) hat Vorrang vor einem ungültigen, dieses vor NoData.
4. Klassen zählen innerhalb der Maske Zelle ∩ CH (A1), zusätzlich separat für die Pixel der statischen
   Gletschermaske (swissTLM3D, Entscheid B). So bleiben beide Varianten ohne neues Lesen berechenbar.

Bewertung (A6/A7):
- Abdeckung   = (Land 4/5/11 + Wasser 6) / Pixel in Zelle ∩ CH; gültig, wenn ≥ min_scl_coverage
- Schneeanteil = Klasse 11 / (4 + 5 + 11) – Wasser zählt nicht mit
Mit `glaciers.exclude: true` werden die Gletscherpixel vor beiden Quotienten abgezogen: Abdeckung und
Schneeanteil beziehen sich dann auf Zelle ∩ CH ohne Gletscher.
Wochenwert (A9): arithmetisches Mittel der Schneeanteile der gültigen Tagesbeobachtungen der ISO-Woche.
Ohne gültige Beobachtung bleibt der Schneestatus unbekannt (keine Interpolation).
"""
from __future__ import annotations

import logging
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

import numpy as np
import pandas as pd
import rasterio
from rasterio import features
from rasterio.transform import from_origin
from rasterio.windows import Window
from tqdm import tqdm

from .config import interim_dir
from .io_utils import write_parquet_atomic

log = logging.getLogger("fse.snow")

SCL_RES = 20.0
N_CLASSES = 12  # SCL-Klassen 0–11
COUNT_COLS = [f"n_{k:02d}" for k in range(N_CLASSES)]
GLACIER_COLS = [f"g_{k:02d}" for k in range(N_CLASSES)]

GDAL_ENV = dict(
    GDAL_DISABLE_READDIR_ON_OPEN="EMPTY_DIR",
    CPL_VSIL_CURL_ALLOWED_EXTENSIONS=".tif",
    GDAL_HTTP_MULTIRANGE="YES",
    GDAL_HTTP_MERGE_CONSECUTIVE_RANGES="YES",
    GDAL_HTTP_MAX_RETRY="5",
    GDAL_HTTP_RETRY_DELAY="3",
    VSI_CACHE="TRUE",
)


def cell_masks(cells, cfg: dict) -> dict[str, np.ndarray]:
    """Boolesche Maske Zelle ∩ CH im 20-m-Gitter der Zelle (Pixel zählt, wenn sein Zentrum innen liegt)."""
    size = cfg["grid"]["cell_size_m"]
    n = int(size / SCL_RES)
    masks = {}
    for row in cells.itertuples():
        tr = from_origin(row.e_min, row.n_min + size, SCL_RES, SCL_RES)
        masks[row.cell_id] = features.rasterize([(row.geometry, 1)], out_shape=(n, n), transform=tr,
                                                fill=0, dtype="uint8").astype(bool)
    return masks


def glacier_masks(cells, glaciers, masks: dict[str, np.ndarray], cfg: dict) -> dict[str, np.ndarray]:
    """Gletscherpixel (Zentrum im Gletscherpolygon) innerhalb der Maske Zelle ∩ CH."""
    import shapely
    size = cfg["grid"]["cell_size_m"]
    n = int(size / SCL_RES)
    tree = shapely.STRtree(glaciers.geometry.values)
    out = {}
    for row in cells.itertuples():
        idx = tree.query(shapely.box(row.e_min, row.n_min, row.e_min + size, row.n_min + size), predicate="intersects")
        if len(idx) == 0:
            out[row.cell_id] = np.zeros((n, n), dtype=bool)
            continue
        tr = from_origin(row.e_min, row.n_min + size, SCL_RES, SCL_RES)
        g = features.rasterize([(geom, 1) for geom in glaciers.geometry.values[idx]], out_shape=(n, n),
                               transform=tr, fill=0, dtype="uint8").astype(bool)
        out[row.cell_id] = g & masks[row.cell_id]
    return out


def _rank_lut(cfg: dict) -> np.ndarray:
    """Priorität beim Mischen mehrerer Orbits: 2 = gültig (Land/Wasser), 1 = ungültig, 0 = NoData."""
    lut = np.ones(256, dtype=np.uint8)
    lut[0] = 0
    lut[cfg["scl"]["coverage_classes"]] = 2
    return lut


def merge_scl(stack: list[np.ndarray], lut: np.ndarray) -> np.ndarray:
    """Pixelweises Mischen in fester Reihenfolge (deterministisch): höhere Priorität gewinnt, bei
    gleicher Priorität bleibt das zuerst gelesene Item."""
    merged = stack[0].copy()
    for arr in stack[1:]:
        take = lut[arr] > lut[merged]
        merged[take] = arr[take]
    return merged


def read_cell_window(src, e_min: float, n_min: float, size: float) -> np.ndarray | None:
    """Fenster einer Zelle in voller Auflösung lesen; Teile ausserhalb des Mosaiks = 0 (NoData).

    Gibt None zurück, wenn die Zelle das Mosaik nicht schneidet.
    """
    left, top = src.transform.c, src.transform.f
    col_f = (e_min - left) / SCL_RES
    row_f = (top - (n_min + size)) / SCL_RES
    if col_f != round(col_f) or row_f != round(row_f):
        raise ValueError(f"Zellkante liegt nicht auf dem 20-m-Pixelgitter von {src.name}")
    n = int(size / SCL_RES)
    c0, r0 = int(round(col_f)), int(round(row_f))
    cc0, rr0 = max(c0, 0), max(r0, 0)
    cc1, rr1 = min(c0 + n, src.width), min(r0 + n, src.height)
    if cc1 <= cc0 or rr1 <= rr0:
        return None
    out = np.zeros((n, n), dtype=np.uint8)
    # src.read ohne out_shape → immer Level 0 (volle Auflösung)
    out[rr0 - r0:rr1 - r0, cc0 - c0:cc1 - c0] = src.read(1, window=Window(cc0, rr0, cc1 - cc0, rr1 - rr0))
    return out


def _check_source(src) -> None:
    if src.crs is None or src.crs.to_epsg() != 2056:
        raise ValueError(f"{src.name}: unerwartetes CRS {src.crs}")
    if tuple(src.res) != (SCL_RES, SCL_RES) or src.dtypes[0] != "uint8":
        raise ValueError(f"{src.name}: unerwartete Auflösung/Datentyp {src.res} {src.dtypes}")
    if src.transform.b != 0 or src.transform.d != 0:
        raise ValueError(f"{src.name}: gedrehtes Raster")
    if src.transform.c % SCL_RES or src.transform.f % SCL_RES:
        raise ValueError(f"{src.name}: Ursprung nicht auf dem 20-m-Gitter")


def count_classes(merged: np.ndarray, mask: np.ndarray, max_class: int) -> np.ndarray:
    counts = np.bincount(merged[mask], minlength=256)
    if counts[max_class + 1:].sum():
        bad = np.nonzero(counts[max_class + 1:])[0] + max_class + 1
        raise ValueError(f"Unerwartete SCL-Klassen gefunden: {bad.tolist()}")
    return counts[:N_CLASSES]


def process_date(date, items: pd.DataFrame, cells, masks: dict, gmasks: dict, cfg: dict) -> pd.DataFrame:
    """Klassenzählungen aller Zellen für einen Kalendertag (alle Orbits gemischt)."""
    size = cfg["grid"]["cell_size_m"]
    lut = _rank_lut(cfg)
    max_class = cfg["scl"]["max_valid_class"]
    rows = []
    with rasterio.Env(**GDAL_ENV):
        srcs = []
        try:
            for it in items.sort_values("item_id").itertuples():
                src = rasterio.open(it.scl_href)
                srcs.append((it.item_id, src))
                _check_source(src)
            # Zelle für Zelle: Fenster aller Orbits lesen, mischen, zählen (wenig Speicher)
            for row in cells.itertuples():
                stack, used = [], []
                for item_id, src in srcs:
                    arr = read_cell_window(src, row.e_min, row.n_min, size)
                    if arr is not None:
                        stack.append(arr)
                        used.append(item_id)
                if not stack:
                    continue
                mask, gmask = masks[row.cell_id], gmasks[row.cell_id]
                merged = merge_scl(stack, lut)
                counts = count_classes(merged, mask, max_class)
                gcounts = count_classes(merged, gmask, max_class)
                rec = {"cell_id": row.cell_id, "date": date, "item_ids": "|".join(used), "n_mask": int(mask.sum()),
                       "n_mask_glacier": int(gmask.sum())}
                rec.update({c: int(v) for c, v in zip(COUNT_COLS, counts)})
                rec.update({c: int(v) for c, v in zip(GLACIER_COLS, gcounts)})
                rows.append(rec)
        finally:
            for _, src in srcs:
                src.close()
    cols = ["cell_id", "date", "item_ids", "n_mask", "n_mask_glacier"] + COUNT_COLS + GLACIER_COLS
    return pd.DataFrame(rows, columns=cols)


def _is_current(path: Path) -> bool:
    """Tagesdatei vorhanden und mit Gletscherzählung (ältere Dateien werden neu berechnet)?"""
    import pyarrow.parquet as pq
    return path.exists() and GLACIER_COLS[-1] in pq.read_schema(path).names


def run_scl(cfg: dict, region: str, cells, items: pd.DataFrame, glaciers, force: bool = False) -> list:
    """Alle Tage mit Items verarbeiten; eine Parquet-Datei pro Tag (fortsetzbar)."""
    out_dir = interim_dir(cfg, region, "scl_counts")
    masks = cell_masks(cells, cfg)
    gmasks = glacier_masks(cells, glaciers, masks, cfg)
    todo = []
    for date, grp in items.groupby("date"):
        path = out_dir / f"{date.isoformat()}.parquet"
        if _is_current(path) and not force:
            continue
        todo.append((date, grp, path))
    failed = []

    def work(args):
        date, grp, path = args
        df = process_date(date, grp, cells, masks, gmasks, cfg)
        write_parquet_atomic(df, path)
        return date

    with ThreadPoolExecutor(max_workers=cfg["s2"]["threads"]) as ex:
        futs = {ex.submit(work, t): t[0] for t in todo}
        for f in tqdm(as_completed(futs), total=len(futs), desc="SCL", unit="Tag"):
            try:
                f.result()
            except Exception as e:  # einzelne Tage dürfen den Lauf nicht abbrechen; Wiederholung beim nächsten Lauf
                log.error("SCL %s fehlgeschlagen: %s", futs[f], e)
                failed.append(futs[f])
    if failed:
        raise RuntimeError(f"{len(failed)} SCL-Tage fehlgeschlagen (erneut starten setzt fort): {sorted(failed)[:10]}")
    return sorted(items["date"].unique())


def load_scl_counts(cfg: dict, region: str) -> pd.DataFrame:
    files = sorted(interim_dir(cfg, region, "scl_counts").glob("*.parquet"))
    dfs = [pd.read_parquet(f) for f in files]
    dfs = [d for d in dfs if len(d)]
    if not dfs:
        return pd.DataFrame(columns=["cell_id", "date", "item_ids", "n_mask", "n_mask_glacier"] + COUNT_COLS + GLACIER_COLS)
    return pd.concat(dfs, ignore_index=True)


def snow_observations(counts: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Pro Zelle und Tag: Abdeckung, Gültigkeit und Schneeanteil (in %)."""
    sc = cfg["scl"]
    df = counts.copy()
    if cfg["glaciers"]["exclude"]:
        if GLACIER_COLS[-1] not in df.columns:
            raise ValueError("SCL-Zählungen ohne Gletscherspalten: Schritt 'snow' neu ausführen")
        for c, gc in zip(COUNT_COLS, GLACIER_COLS):
            df[c] = df[c] - df[gc]
        df["n_mask"] = df["n_mask"] - df["n_mask_glacier"]
    land = sum(df[f"n_{k:02d}"] for k in sc["land_classes"])
    cov = sum(df[f"n_{k:02d}"] for k in sc["coverage_classes"])
    df["n_land"] = land
    df["n_water"] = df[f"n_{sc['water_class']:02d}"]
    df["n_snow"] = df[f"n_{sc['snow_class']:02d}"]
    df["coverage"] = np.where(df["n_mask"] > 0, cov / df["n_mask"].where(df["n_mask"] > 0, 1), 0.0)
    df["valid"] = (df["coverage"] >= cfg["thresholds"]["min_scl_coverage"]) & (df["n_land"] > 0)
    df["snow_pct"] = np.where(df["n_land"] > 0, 100.0 * df["n_snow"] / df["n_land"].where(df["n_land"] > 0, 1), np.nan)
    df.loc[~df["valid"], "snow_pct"] = np.nan
    iso = pd.to_datetime(df["date"]).dt.isocalendar()
    df["iso_year"] = iso["year"].astype(int)
    df["iso_week"] = iso["week"].astype(int)
    return df[["cell_id", "date", "iso_year", "iso_week", "item_ids", "n_mask", "n_land", "n_water",
               "n_snow", "coverage", "valid", "snow_pct"]]


def snow_weekly(obs: pd.DataFrame) -> pd.DataFrame:
    """Wochenwert pro Zelle: Mittel der gültigen Tagesbeobachtungen (A9)."""
    valid = obs[obs["valid"]]
    g = valid.groupby(["cell_id", "iso_year", "iso_week"])
    wk = g.agg(snow_pct=("snow_pct", "mean"), n_obs=("snow_pct", "size")).reset_index()
    wk["obs_dates"] = g["date"].apply(lambda s: ",".join(sorted(d.isoformat() for d in s))).to_numpy()
    allobs = obs.groupby(["cell_id", "iso_year", "iso_week"]).size().rename("n_scenes").reset_index()
    wk = allobs.merge(wk, on=["cell_id", "iso_year", "iso_week"], how="left")
    wk["n_obs"] = wk["n_obs"].fillna(0).astype(int)
    return wk
