"""MeteoSchweiz CLOUDS CFC (stündlich, Raster ch02) → flächengewichtete Mittelwerte pro 25-km-Zelle.

Quelle: STAC-Item `archive-ch` der Collection `ch.meteoschweiz.ogd-satellite-derived-grid`,
eine NetCDF-Datei pro Monat (`…msg.cfc.h_ch02.lonlat_YYYYMM01000000_YYYYMMDD230000.nc`).

Zeitkonvention (ProdDoc CLOUDS Kap. 2.2): Zeitstempel `hh` UTC = Mittel der SEVIRI-Scans, die um
hh:00, hh:15, hh:30 und hh:45 beginnen. Wir speichern `time_utc` = Slotbeginn.

Fehlende Daten: Die OGD-Dateien enthalten keine Fill-Werte und kein `record_status`.
Lücken sind mit dem Vorwert aufgefüllt. Ein Zeitschritt, der bitgenau mit dem vorherigen identisch ist,
gilt deshalb als fehlend (Entscheid A2).
"""
from __future__ import annotations

import logging
import re
from pathlib import Path

import netCDF4
import numpy as np
import pandas as pd
import shapely
from pyproj import Transformer
from tqdm import tqdm

from .config import interim_dir, raw_dir
from .io_utils import download_file, get_json, write_json_atomic, write_parquet_atomic

log = logging.getLogger("fse.clouds")

_NAME_RE = re.compile(r"_(\d{14})_(\d{14})\.nc$")


# ---------------------------------------------------------------------------
# Katalog
# ---------------------------------------------------------------------------

def list_archive_assets(cfg: dict, marker: str) -> dict[str, dict]:
    """Reale Assets des Items `archive-ch` mit dem Teilstring `marker`, Schlüssel = Startzeit 'YYYYMMDD'."""
    src = cfg["sources"]
    item = get_json(f"{src['stac_api']}/collections/{src['clouds_collection']}/items/{src['clouds_archive_item']}")
    out = {}
    for key, a in item["assets"].items():
        if marker not in key:
            continue
        m = _NAME_RE.search(key)
        if not m:
            log.warning("Unerwarteter Asset-Name übersprungen: %s", key)
            continue
        out[m.group(1)[:8]] = {"key": key, "href": a["href"], "checksum": a.get("file:checksum"),
                               "start": m.group(1), "end": m.group(2)}
    return out


# ---------------------------------------------------------------------------
# NetCDF lesen
# ---------------------------------------------------------------------------

def read_cfc_file(source: str | Path, hourly: bool = True) -> dict:
    """CFC-Datei lesen. Rückgabe: times (UTC), frames (T, P) float32 mit NaN, lat, lon, Attribute.

    `source` ist ein lokaler Pfad oder eine URL mit Suffix `#mode=bytes` (HTTP-Range-Streaming).
    Die Pixelreihenfolge ist (lat, lon) in C-Ordnung, also identisch mit der Gewichtsmatrix.
    `hourly=False` erlaubt das Tagesprodukt `cfc.d` (Zeiteinheit „days since“, nur für die QC).
    """
    with netCDF4.Dataset(str(source)) as ds:
        var = ds.variables["CFC"]
        tvar = ds.variables["time"]
        units = tvar.units
        allowed = ("hours",) if hourly else ("hours", "days")
        if "since" not in units or not units.startswith(allowed):
            raise ValueError(f"Unerwartete Zeiteinheit: {units}")
        # CF-Zeit ohne Zeitzonenangabe = UTC (bestätigt durch lückenlose Stundenschritte ohne Sommerzeitsprung)
        times = netCDF4.num2date(tvar[:], units, calendar=getattr(tvar, "calendar", "standard"),
                                 only_use_cftime_datetimes=False, only_use_python_datetimes=True)
        times = pd.DatetimeIndex(times).tz_localize("UTC").round("h")
        data = var[:]  # maskiertes Array (FillValue → masked)
        frames = np.ma.filled(data.astype(np.float32), np.nan)
        lat = np.asarray(ds.variables["lat"][:], dtype=np.float64)
        lon = np.asarray(ds.variables["lon"][:], dtype=np.float64)
        attrs = {"product_version": getattr(ds, "product_version", None),
                 "date_created": getattr(ds, "date_created", None),
                 "units": getattr(var, "units", None)}
    if attrs["units"] != "%":
        raise ValueError(f"Unerwartete CFC-Einheit: {attrs['units']}")
    out_of_range = (frames < 0) | (frames > 100)
    if out_of_range.any():
        log.warning("%d CFC-Werte ausserhalb 0–100 %% → als fehlend behandelt", int(out_of_range.sum()))
        frames[out_of_range] = np.nan
    return {"times": times, "frames": frames.reshape(frames.shape[0], -1), "lat": lat, "lon": lon, **attrs}


def flag_missing_frames(times: pd.DatetimeIndex, frames: np.ndarray) -> np.ndarray:
    """Grund für fehlende Zeitschritte: '' (ok), 'fill' (alles NoData) oder 'duplicate'.

    'duplicate': Das Feld ist bitgenau identisch mit dem Feld der direkt vorangehenden Stunde.
    Bei rund 25 000 Pixeln mit kontinuierlichen Werten ist das physikalisch praktisch ausgeschlossen
    und weist auf eine Persistenz-Füllung einer Datenlücke hin.
    """
    reason = np.full(len(times), "", dtype=object)
    allnan = np.isnan(frames).all(axis=1)
    reason[allnan] = "fill"
    for i in range(1, len(times)):
        if reason[i] or times[i] - times[i - 1] != pd.Timedelta(hours=1):
            continue
        if np.array_equal(frames[i], frames[i - 1], equal_nan=True):
            reason[i] = "duplicate"
    return reason


# ---------------------------------------------------------------------------
# Flächengewichte Pixel → Zelle
# ---------------------------------------------------------------------------

def _edges(centres: np.ndarray) -> np.ndarray:
    """Pixelkanten aus regelmässigen Zellzentren (Mittelpunkte, aussen extrapoliert)."""
    mid = (centres[:-1] + centres[1:]) / 2
    return np.concatenate([[centres[0] - (mid[0] - centres[0])], mid, [centres[-1] + (centres[-1] - mid[-1])]])


def pixel_polygons_lv95(lat: np.ndarray, lon: np.ndarray, crs: str, densify: int = 8) -> np.ndarray:
    """Jedes Lat/Lon-Pixel als Polygon in LV95.

    Die Pixelkanten werden vor der Transformation verdichtet (`densify` Punkte pro Kante).
    In LV95 sind die Pixel leicht gedreht und gekrümmt; so bleibt die Schnittflächenberechnung exakt.
    """
    late, lone = _edges(lat), _edges(lon)
    t = np.linspace(0, 1, densify, endpoint=False)
    # Ring: unten (W→O), rechts (S→N), oben (O→W), links (N→S) – als Parameter in Einheitskoordinaten
    ux = np.concatenate([t, np.ones_like(t), 1 - t, np.zeros_like(t), [0.0]])
    uy = np.concatenate([np.zeros_like(t), t, np.ones_like(t), 1 - t, [0.0]])
    lo0, la0 = np.meshgrid(lone[:-1], late[:-1])       # (nlat, nlon), C-Ordnung wie die Daten
    lo1, la1 = np.meshgrid(lone[1:], late[1:])
    lo0, la0, lo1, la1 = (a.ravel()[:, None] for a in (lo0, la0, lo1, la1))
    ring_lon = lo0 + (lo1 - lo0) * ux[None, :]
    ring_lat = la0 + (la1 - la0) * uy[None, :]
    tr = Transformer.from_crs("EPSG:4326", crs, always_xy=True)
    e, n = tr.transform(ring_lon, ring_lat)
    return shapely.polygons(np.stack([e, n], axis=-1))


def compute_weights(lat: np.ndarray, lon: np.ndarray, cells, crs: str) -> tuple[np.ndarray, np.ndarray]:
    """Gewichtsmatrix W (n_Zellen × n_Pixel): Anteil jedes Pixels an der Fläche Zelle ∩ CH.

    Der räumlich flächengewichtete Mittelwert einer Zelle ist dann `W @ frame`. Die Zeilen von W
    summieren sich auf 1. Zusätzlich wird die Abdeckung (Summe der Schnittflächen / Zellfläche)
    zurückgegeben; sie muss 1 sein, sonst liegt die Zelle teilweise ausserhalb des CFC-Rasters.
    """
    polys = pixel_polygons_lv95(lat, lon, crs)
    tree = shapely.STRtree(polys)
    W = np.zeros((len(cells), len(polys)), dtype=np.float64)
    coverage = np.zeros(len(cells))
    for ci, geom in enumerate(cells.geometry):
        idx = tree.query(geom, predicate="intersects")
        areas = shapely.area(shapely.intersection(polys[idx], geom))
        W[ci, idx] = areas / areas.sum()
        coverage[ci] = areas.sum() / geom.area
    return W, coverage


def aggregate_frames(frames: np.ndarray, W: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    """Zellmittel für alle Zeitschritte: (T, P) × (P, C) → (T, C).

    Fehlt in einem Zeitschritt auch nur ein Pixel mit Gewicht > 0, ist der Zellwert fehlend
    (kein stilles Umgewichten, damit fehlende Daten nie als wolkenfrei erscheinen).
    """
    nan = np.isnan(frames)
    filled = np.where(nan, 0.0, frames).astype(np.float64)
    cfc = filled @ W.T
    touched = (W > 0).T.astype(np.float64)
    missing = (nan.astype(np.float64) @ touched) > 0
    cfc[missing] = np.nan
    return cfc, missing


# ---------------------------------------------------------------------------
# Verarbeitung pro Monat
# ---------------------------------------------------------------------------

def _weights_path(cfg: dict, region: str) -> Path:
    return interim_dir(cfg, region) / "cfc_weights.npz"


def get_weights(cfg: dict, region: str, cells, lat: np.ndarray, lon: np.ndarray) -> np.ndarray:
    """Gewichte einmal pro Region berechnen und zwischenspeichern; das CFC-Raster muss identisch bleiben."""
    path = _weights_path(cfg, region)
    if path.exists():
        z = np.load(path, allow_pickle=False)
        if (list(z["cell_ids"]) == list(cells["cell_id"]) and z["lat"].shape == lat.shape
                and z["lon"].shape == lon.shape and np.allclose(z["lat"], lat) and np.allclose(z["lon"], lon)):
            return z["W"]
        log.warning("Gespeicherte Gewichte passen nicht zum Raster/den Zellen – Neuberechnung")
    W, coverage = compute_weights(lat, lon, cells, cfg["grid"]["crs"])
    if (np.abs(coverage - 1) > 1e-6).any():
        bad = cells["cell_id"][np.abs(coverage - 1) > 1e-6].tolist()
        raise RuntimeError(f"CFC-Raster deckt Zellen nicht vollständig ab: {bad}")
    np.savez_compressed(path, W=W, lat=lat, lon=lon, cell_ids=np.array(cells["cell_id"], dtype=str),
                        coverage=coverage)
    log.info("CFC-Gewichte berechnet: %d Zellen × %d Pixel, %.0f–%.0f Pixel pro Zelle",
             W.shape[0], W.shape[1], (W > 0).sum(1).min(), (W > 0).sum(1).max())
    return W


def month_to_table(cfg: dict, data: dict, cells, W: np.ndarray, month_start: pd.Timestamp) -> tuple[pd.DataFrame, dict]:
    """Ein Monat → Tabelle (cell_id, time_utc, cfc_mean, cfc_missing, missing_reason) nur für Tagslots."""
    times, frames = data["times"], data["frames"]
    reason = flag_missing_frames(times, frames)
    cfc, missing_px = aggregate_frames(frames, W)

    # erwartete Zeitachse: jede Stunde des Monats; Zeitschritte, die in der Datei fehlen = 'absent'
    month_end = month_start + pd.offsets.MonthBegin(1)
    expected = pd.date_range(month_start, month_end, freq="h", inclusive="left", tz="UTC")
    h0, h1 = cfg["clouds"]["daytime_hours_utc"]
    slots = expected[(expected.hour >= h0) & (expected.hour < h1)]
    pos = pd.Series(np.arange(len(times)), index=times)
    if pos.index.duplicated().any():
        raise ValueError("Doppelte Zeitstempel in der CFC-Datei")

    n_c = len(cells)
    idx = pos.reindex(slots).to_numpy()
    present = ~np.isnan(idx)
    ii = np.where(present, idx, 0).astype(int)

    vals = np.where(present[:, None], cfc[ii], np.nan)
    r = np.where(present, reason[ii], "absent").astype(object)
    rr = np.repeat(r[:, None], n_c, axis=1)
    partial = present[:, None] & (rr == "") & np.where(present[:, None], missing_px[ii], False)
    rr[partial] = "partial"
    is_missing = rr != ""
    vals[is_missing] = np.nan

    df = pd.DataFrame({
        "cell_id": np.tile(cells["cell_id"].to_numpy(), len(slots)),
        "time_utc": np.repeat(slots, n_c),
        "cfc_mean": np.round(vals.ravel(), 3).astype(np.float32),
        "cfc_missing": is_missing.ravel(),
        "missing_reason": rr.ravel().astype(str),
    })
    day_reason = pd.Series(r, index=slots)
    qc = {
        "n_timesteps_file": int(len(times)),
        "n_timesteps_expected": int(len(expected)),
        "n_absent_all_hours": int(len(expected.difference(times))),
        "daytime_slots": int(len(slots)),
        "daytime_missing": {k: int(v) for k, v in day_reason[day_reason != ""].value_counts().items()},
        "daytime_missing_times": [t.isoformat() for t in day_reason[day_reason != ""].index],
        "duplicates_all_hours": [t.isoformat() for t in times[reason == "duplicate"]],
        "product_version": data["product_version"],
        "date_created": data["date_created"],
    }
    return df, qc


def run_clouds(cfg: dict, region: str, cells, days: list, force: bool = False) -> list[Path]:
    """Alle benötigten Monate verarbeiten (fortsetzbar: vorhandene Monatsdateien werden übersprungen)."""
    months = sorted({(d.year, d.month) for d in days})
    assets = list_archive_assets(cfg, cfg["sources"]["clouds_asset_marker"])
    out_dir = interim_dir(cfg, region, "cfc_hourly")
    qc_dir = interim_dir(cfg, region, "cfc_qc")
    mode = cfg["clouds"]["download_mode"]
    W = None
    written = []
    for y, m in tqdm(months, desc="CLOUDS CFC", unit="Monat"):
        tag = f"{y:04d}-{m:02d}"
        out = out_dir / f"{tag}.parquet"
        qc_path = qc_dir / f"{tag}.json"
        if out.exists() and qc_path.exists() and not force:
            written.append(out)
            continue
        asset = assets.get(f"{y:04d}{m:02d}01")
        if asset is None:
            # Monat fehlt im Archiv: keine Datei schreiben → alle Stunden gelten später als fehlend ('absent')
            log.error("Kein CFC-Archivasset für %s gefunden – Stunden bleiben 'unbekannt'", tag)
            continue
        if mode == "file":
            local = download_file(asset["href"], raw_dir(cfg, "clouds") / Path(asset["href"]).name, asset["checksum"])
            source = local
        elif mode == "stream":
            source = asset["href"] + "#mode=bytes"
        else:
            raise ValueError(f"Unbekannter download_mode: {mode}")
        data = read_cfc_file(source)
        expected_version = cfg["clouds"].get("expected_product_version")
        if expected_version and data["product_version"] != expected_version:
            log.warning("%s: Produktversion %s statt %s", tag, data["product_version"], expected_version)
        if W is None:
            W = get_weights(cfg, region, cells, data["lat"], data["lon"])
        else:
            z = np.load(_weights_path(cfg, region))
            if not (np.allclose(z["lat"], data["lat"]) and np.allclose(z["lon"], data["lon"])):
                raise RuntimeError(f"{tag}: CFC-Raster weicht vom Raster der Gewichte ab")
        df, qc = month_to_table(cfg, data, cells, W, pd.Timestamp(y, m, 1, tz="UTC"))
        qc.update({"asset_key": asset["key"], "href": asset["href"], "checksum": asset["checksum"], "mode": mode})
        if qc["daytime_missing"]:
            log.warning("%s: fehlende Tagslots %s", tag, qc["daytime_missing"])
        write_parquet_atomic(df, out)
        write_json_atomic(qc, qc_path)
        if mode == "file" and not cfg["clouds"].get("keep_raw", True):
            Path(source).unlink(missing_ok=True)
        written.append(out)
    return written


def load_cfc_hourly(cfg: dict, region: str) -> pd.DataFrame:
    files = sorted(interim_dir(cfg, region, "cfc_hourly").glob("*.parquet"))
    if not files:
        return pd.DataFrame(columns=["cell_id", "time_utc", "cfc_mean", "cfc_missing", "missing_reason"])
    return pd.concat([pd.read_parquet(f) for f in files], ignore_index=True)
