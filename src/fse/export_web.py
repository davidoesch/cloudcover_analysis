"""Export der Ergebnisse in eine eigenständige Leaflet-Anwendung (Phase D).

Die Anwendung ist **eine** HTML-Datei: Leaflet (lokal unter `web/vendor/`), CSS, JavaScript und alle Daten
sind eingebettet. Sie lässt sich per Doppelklick öffnen (`file://`); nur die swisstopo-Hintergrundkarte
braucht eine Internetverbindung. Kein Server, keine Datenbank.

Datenformat (`window.FSE_DATA`): Matrizen Zelle × Tag (bzw. Zelle × Tag × Stundenslot), zellweise
hintereinander, als Base64-kodierte Byte-Arrays (little endian):

| Feld            | Typ    | Inhalt                                                              |
|-----------------|--------|---------------------------------------------------------------------|
| status          | uint8  | 0 geeignet, 1 Sonne, 2 Schnee, 3 Wolken, 4 unbekannt                 |
| reason_flags    | uint8  | Bitmaske wie `cell_daily.reason_flags`                               |
| n_ok_h, max_ok_run, n_unknown_h, max_sun_run | uint8 | Stunden                               |
| cfc_min         | uint16 | kleinstes CFC-Zellmittel bei Sonne ≥ 35° × 10; 65535 = keines        |
| snow_pct        | uint16 | Schneeanteil der ISO-Woche × 10; 65535 = unbekannt                   |
| snow_n_obs      | uint8  | gültige SCL-Beobachtungen der Woche                                  |
| h_cfc           | uint8  | CFC-Zellmittel × 2 (0,5-%-Schritte); 255 = fehlt                     |
| h_elev          | int8   | Sonnenhöhe in Grad (gerundet)                                        |
| h_state         | uint8  | 0 Sonne zu tief, 1 geeignet, 2 bewölkt, 3 CFC fehlt                  |

Die Statuslogik wird im Browser **nicht** neu berechnet; angezeigt wird das Ergebnis der Pipeline.
"""
from __future__ import annotations

import base64
import datetime as dt
import json
import logging
from pathlib import Path
from zoneinfo import ZoneInfo

import geopandas as gpd
import numpy as np
import pandas as pd
import shapely

from .config import PROJECT_ROOT, config_hash, interim_dir

log = logging.getLogger("fse.export_web")

STATUS_CODES = ["geeignet", "ungeeignet_sonne", "ungeeignet_schnee", "ungeeignet_wolken", "unbekannt"]
U16_NA = 65535
U8_NA = 255
WEB_DIR = PROJECT_ROOT / "web"
LEAFLET_DIR = WEB_DIR / "vendor" / "leaflet-1.9.4"


def _b64(a: np.ndarray) -> str:
    return base64.b64encode(np.ascontiguousarray(a).astype(a.dtype.newbyteorder("<")).tobytes()).decode("ascii")


def _clip_u8(a, scale: float = 1.0) -> np.ndarray:
    return np.clip(np.rint(np.asarray(a, dtype=float) * scale), 0, 254).astype(np.uint8)


def _u16(a, scale: float) -> np.ndarray:
    a = np.asarray(a, dtype=float)
    out = np.full(a.shape, U16_NA, dtype=np.uint16)
    ok = ~np.isnan(a)
    out[ok] = np.clip(np.rint(a[ok] * scale), 0, U16_NA - 1).astype(np.uint16)
    return out


def utc_offsets(dates: list[dt.date], tz: str) -> list[int]:
    """UTC-Offset (Stunden) des lokalen Kalendertags um 12 UTC: 1 = MEZ, 2 = MESZ."""
    z = ZoneInfo(tz)
    return [int(dt.datetime(d.year, d.month, d.day, 12, tzinfo=dt.timezone.utc).astimezone(z).utcoffset().total_seconds() // 3600)
            for d in dates]


def cell_features(cells: gpd.GeoDataFrame, gcells: pd.DataFrame | None, tolerance_m: float = 50.0) -> tuple[list, dict]:
    """Zellgeometrien (Zelle ∩ CH) vereinfacht in WGS84 sowie Attribute pro Zelle."""
    c = cells.sort_values("cell_id").reset_index(drop=True)
    if gcells is not None:
        c = c.merge(gcells, on="cell_id", how="left")
    else:
        c["glacier_km2"], c["glacier_share"] = 0.0, 0.0
    simple = shapely.simplify(c.geometry.values, tolerance_m, preserve_topology=True)
    label_pts = shapely.point_on_surface(c.geometry.values)
    g = gpd.GeoSeries(simple, crs=c.crs).to_crs(4326)
    lp = gpd.GeoSeries(label_pts, crs=c.crs).to_crs(4326)
    feats = []
    for i, geom in enumerate(g):
        gj = json.loads(shapely.to_geojson(shapely.set_precision(geom, 1e-5)))
        feats.append({"type": "Feature", "properties": {"i": i}, "geometry": gj})
    attrs = {
        "id": c["cell_id"].tolist(),
        "e_min": c["e_min"].astype(int).tolist(),
        "n_min": c["n_min"].astype(int).tolist(),
        "ch_km2": c["ch_area_km2"].round(2).tolist(),
        "ch_share": c["ch_share"].round(4).tolist(),
        "glacier_km2": c["glacier_km2"].fillna(0).round(2).tolist(),
        "glacier_share": c["glacier_share"].fillna(0).round(4).tolist(),
        "lat": c["centre_lat"].round(5).tolist(),
        "lon": c["centre_lon"].round(5).tolist(),
        "label_lat": [round(p.y, 5) for p in lp],
        "label_lon": [round(p.x, 5) for p in lp],
    }
    return feats, attrs


def daily_arrays(daily: pd.DataFrame, cell_ids: list[str], dates: list[dt.date]) -> dict:
    """Tagesmatrizen Zelle × Tag; jede Kombination muss genau einmal vorkommen."""
    d = daily.copy()
    d["ci"] = d["cell_id"].map({c: i for i, c in enumerate(cell_ids)})
    d["di"] = d["date"].map({x: i for i, x in enumerate(dates)})
    if d[["ci", "di"]].isna().any().any() or len(d) != len(cell_ids) * len(dates) or d.duplicated(["ci", "di"]).any():
        raise ValueError("cell_daily passt nicht zu Zellen × Saisontagen")
    d = d.sort_values(["ci", "di"])
    code = d["status"].map({s: i for i, s in enumerate(STATUS_CODES)})
    if code.isna().any():
        raise ValueError(f"Unbekannte Statuswerte: {set(d['status']) - set(STATUS_CODES)}")
    return {
        "status": _b64(code.to_numpy(np.uint8)),
        "reason_flags": _b64(d["reason_flags"].to_numpy().astype(np.uint8)),
        "n_ok_h": _b64(_clip_u8(d["n_ok_h"])),
        "max_ok_run": _b64(_clip_u8(d["max_ok_run"])),
        "n_unknown_h": _b64(_clip_u8(d["n_unknown_h"])),
        "max_sun_run": _b64(_clip_u8(d["max_sun_run"])),
        "cfc_min": _b64(_u16(d["cfc_min"], 10)),
        "snow_pct": _b64(_u16(d["snow_pct_week"], 10)),
        "snow_n_obs": _b64(_clip_u8(d["snow_n_obs"])),
    }


def hourly_arrays(hourly: pd.DataFrame, cell_ids: list[str], dates: list[dt.date], slots_utc: list[int]) -> dict:
    """Stundenmatrizen Zelle × Tag × Slot (UTC-Stunden `slots_utc`)."""
    nc, nd, ns = len(cell_ids), len(dates), len(slots_utc)
    cfc = np.full(nc * nd * ns, U8_NA, dtype=np.uint8)
    elev = np.zeros(nc * nd * ns, dtype=np.int8)
    state = np.full(nc * nd * ns, 3, dtype=np.uint8)
    h = hourly
    ci = h["cell_id"].map({c: i for i, c in enumerate(cell_ids)}).to_numpy()
    di = h["date"].map({x: i for i, x in enumerate(dates)}).to_numpy()
    si = pd.Series(h["time_utc"].dt.hour.to_numpy()).map({s: i for i, s in enumerate(slots_utc)}).to_numpy()
    keep = ~(pd.isna(ci) | pd.isna(di) | pd.isna(si))
    idx = (ci[keep].astype(int) * nd + di[keep].astype(int)) * ns + si[keep].astype(int)
    if len(np.unique(idx)) != len(idx):
        raise ValueError("cell_hourly enthält doppelte Slots")
    v = h["cfc_mean"].to_numpy(float)[keep]
    miss = h["cfc_missing"].to_numpy(bool)[keep] | np.isnan(v)
    cfc[idx] = np.where(miss, U8_NA, np.clip(np.rint(np.nan_to_num(v) * 2), 0, 200)).astype(np.uint8)
    elev[idx] = np.clip(np.rint(h["sun_elev_deg"].to_numpy(float)[keep]), -90, 90).astype(np.int8)
    sun_ok = h["sun_ok"].to_numpy(bool)[keep]
    st = h["state"].to_numpy()[keep]
    state[idx] = np.where(~sun_ok, 0, np.where(st == 1, 1, np.where(st == -1, 3, 2))).astype(np.uint8)
    return {"h_cfc": _b64(cfc), "h_elev": _b64(elev.view(np.uint8)), "h_state": _b64(state)}


def build_payload(cfg: dict, region: str, cells: gpd.GeoDataFrame, days: list[dt.date], daily: pd.DataFrame,
                  hourly: pd.DataFrame, gcells: pd.DataFrame | None, manifest: dict) -> dict:
    feats, attrs = cell_features(cells, gcells)
    lo, hi = cfg["clouds"]["daytime_hours_utc"]
    slots = list(range(lo, hi))
    t = cfg["thresholds"]
    gl = manifest.get("sources", {}).get("glaciers", {}) or {}
    return {
        "meta": {
            "region": region,
            "created": dt.datetime.now().isoformat(timespec="seconds"),
            "config_hash": config_hash(cfg),
            "thresholds": t,
            "glaciers_excluded": bool(cfg["glaciers"]["exclude"]),
            "glacier_source": f"{gl.get('collection', '')}/{gl.get('item', '')}".strip("/"),
            "statuses": STATUS_CODES,
            "timezone": cfg["timezone"],
            "first_day": str(days[0]),
            "last_day": str(days[-1]),
        },
        "dates": [d.isoformat() for d in days],
        "utc_offset": utc_offsets(days, cfg["timezone"]),
        "slots_utc": slots,
        "cells": attrs,
        "geojson": {"type": "FeatureCollection", "features": feats},
        "daily": daily_arrays(daily, attrs["id"], days),
        "hourly": hourly_arrays(hourly, attrs["id"], days, slots),
    }


def render_html(payload: dict) -> str:
    """Vorlage füllen: Leaflet, CSS, Daten und App-Code werden eingebettet."""
    tpl = (WEB_DIR / "template.html").read_text(encoding="utf-8")
    data_js = "window.FSE_DATA=" + json.dumps(payload, separators=(",", ":"), ensure_ascii=False).replace("</", "<\\/") + ";"
    parts = {
        "/*__LEAFLET_CSS__*/": (LEAFLET_DIR / "leaflet.css").read_text(encoding="utf-8"),
        "/*__APP_CSS__*/": (WEB_DIR / "app.css").read_text(encoding="utf-8"),
        "//__LEAFLET_JS__": (LEAFLET_DIR / "leaflet.js").read_text(encoding="utf-8"),
        "//__DATA__": data_js,
        "//__APP_JS__": (WEB_DIR / "app.js").read_text(encoding="utf-8"),
    }
    for key, val in parts.items():
        if tpl.count(key) != 1:
            raise ValueError(f"Platzhalter {key} fehlt oder ist mehrfach in template.html")
        tpl = tpl.replace(key, val.replace("</script", "<\\/script"))
    return tpl


def write_app(cfg: dict, region: str, cells, days, daily, hourly, manifest: dict, path: Path) -> Path:
    gpath = interim_dir(cfg, region) / "glacier_cells.parquet"
    gcells = pd.read_parquet(gpath) if gpath.exists() else None
    payload = build_payload(cfg, region, cells, days, daily, hourly, gcells, manifest)
    html = render_html(payload)
    tmp = path.with_suffix(".part.html")
    tmp.write_text(html, encoding="utf-8")
    tmp.replace(path)
    log.info("Web-App: %s (%.1f MB)", path, path.stat().st_size / 1e6)
    return path
