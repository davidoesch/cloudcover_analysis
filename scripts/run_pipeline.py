"""Gesamte Verarbeitung für eine Region ausführen.

Beispiele:
    python scripts/run_pipeline.py --region test
    python scripts/run_pipeline.py --region ch --steps clouds,s2,snow,suit,qc

Schritte: grid, clouds, sun, s2, glacier, snow, suit, qc, web. Jeder Schritt verwendet vorhandene Zwischenprodukte
wieder; ein abgebrochener Lauf setzt beim nächsten Start dort fort.
"""
from __future__ import annotations

import argparse
import copy
import datetime as dt
import importlib.metadata as md
import logging
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

import geopandas as gpd  # noqa: E402
import pandas as pd  # noqa: E402

from fse import clouds, export_web, glaciers as glac, grid, qc, s2_catalog, snow, sun, suitability  # noqa: E402
from fse.config import (PROJECT_ROOT, config_hash, interim_dir, iso_week_bounds, load_config,  # noqa: E402
                        output_dir, processed_dir, region_dates)
from fse.io_utils import setup_logging, write_json_atomic, write_parquet_atomic  # noqa: E402

ALL_STEPS = ["grid", "clouds", "sun", "s2", "glacier", "snow", "suit", "qc", "web"]
log = logging.getLogger("fse.pipeline")


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--region", default="test", help="Region aus config.yaml (test | ch)")
    ap.add_argument("--steps", default=",".join(ALL_STEPS), help="Kommagetrennte Liste der Schritte")
    ap.add_argument("--config", default=None, help="Pfad zur YAML-Konfiguration")
    ap.add_argument("--force", action="store_true", help="Zwischenprodukte neu berechnen")
    args = ap.parse_args()

    cfg = load_config(args.config)
    if args.region not in cfg["regions"]:
        ap.error(f"Unbekannte Region {args.region}")
    steps = [s.strip() for s in args.steps.split(",") if s.strip()]
    unknown = set(steps) - set(ALL_STEPS)
    if unknown:
        ap.error(f"Unbekannte Schritte: {unknown}")
    setup_logging(PROJECT_ROOT / cfg["paths"]["log_dir"] / f"pipeline_{args.region}.log")
    region = args.region
    days = region_dates(cfg, region)
    log.info("Region %s: %d Saisontage %s – %s, Schritte %s", region, len(days), days[0], days[-1], steps)
    t0 = time.time()
    proc = processed_dir(cfg, region)
    inter = interim_dir(cfg, region)

    # 1. Raster
    cells = grid.run_grid(cfg, region, force=args.force and "grid" in steps) if "grid" in steps else grid.load_cells(cfg, region)

    # 2. CLOUDS
    if "clouds" in steps:
        clouds.run_clouds(cfg, region, cells, days, force=args.force)

    # 3. Sonnenstand (billig, wird bei Bedarf neu berechnet)
    sun_path = inter / "sun_hourly.parquet"
    if "sun" in steps or not sun_path.exists():
        write_parquet_atomic(sun.compute_sun(cells, days, cfg), sun_path)
        log.info("Sonnenstand berechnet")

    # 4. S2-Katalog
    items_path, noimg_path = inter / "s2_items.parquet", inter / "s2_no_imagery.parquet"
    # Schnee wird nur für die ISO-Wochen gebraucht, die einen Saisontag enthalten (pro Saison erweitert)
    windows = [iso_week_bounds([d for d in days if d.year == y]) for y in sorted({d.year for d in days})]
    needed = {lo + dt.timedelta(days=i) for lo, hi in windows for i in range((hi - lo).days + 1)}
    if "s2" in steps or not items_path.exists():
        parts = [s2_catalog.search_scl_items(cfg, lo - dt.timedelta(days=1), hi + dt.timedelta(days=1)) for lo, hi in windows]
        items = pd.concat(parts, ignore_index=True).drop_duplicates("item_id")
        items = items[items["date"].isin(needed)].sort_values(["date", "item_id"]).reset_index(drop=True)
        write_parquet_atomic(items, items_path)
        write_parquet_atomic(s2_catalog.fetch_no_imagery(cfg), noimg_path)
        log.info("S2-Katalog: %d Items an %d Tagen in %d Saisonfenstern %s", len(items), items["date"].nunique(),
                 len(windows), [(str(a), str(b)) for a, b in windows])
    items = pd.read_parquet(items_path)
    no_imagery = pd.read_parquet(noimg_path)

    # 5. Gletschermaske (statisch, swissTLM3D; einmaliger Teil-Download)
    glaciers = glac.load_glaciers(cfg)
    gcells = glac.glacier_cells(cells, glaciers)
    write_parquet_atomic(gcells, inter / "glacier_cells.parquet")
    if "glacier" in steps:
        log.info("Gletscher: %.1f km² in %d Zellen", gcells["glacier_km2"].sum(), int((gcells["glacier_km2"] > 0).sum()))

    # 6. SCL → Schnee
    if "snow" in steps:
        snow.run_scl(cfg, region, cells, items, glaciers, force=args.force)
    counts = snow.load_scl_counts(cfg, region)
    counts = counts[counts["date"].isin(set(items["date"]))]   # nur Tage des aktuellen Katalogs
    obs = snow.snow_observations(counts, cfg)
    weekly = snow.snow_weekly(obs)
    # Vergleichsvariante mit umgekehrter Gletscher-Einstellung (nur für den QC-Bericht)
    cfg_alt = copy.deepcopy(cfg)
    cfg_alt["glaciers"]["exclude"] = not cfg["glaciers"]["exclude"]
    weekly_alt = snow.snow_weekly(snow.snow_observations(counts, cfg_alt))
    write_parquet_atomic(obs, proc / "snow_observations.parquet")
    write_parquet_atomic(weekly, proc / "snow_weekly.parquet")

    # 7. Eignung
    hourly = suitability.hourly_states(pd.read_parquet(sun_path), clouds.load_cfc_hourly(cfg, region), cfg)
    daily = suitability.daily_status(hourly, weekly, days, cfg)
    daily_alt = suitability.daily_status(hourly, weekly_alt, days, cfg_alt)
    if "suit" in steps:
        write_parquet_atomic(hourly, proc / "cell_hourly.parquet")
        write_parquet_atomic(daily, proc / "cell_daily.parquet")
        gpd.GeoDataFrame(cells.merge(gcells, on="cell_id", how="left"), crs=cells.crs).to_crs("EPSG:4326").to_file(
            proc / "cells.geojson", driver="GeoJSON")
        log.info("Eignung: %s", daily["status"].value_counts().to_dict())

    # 8. Manifest + QC
    manifest = build_manifest(cfg, region, days, items)
    write_json_atomic(manifest, proc / "manifest.json")
    if "qc" in steps:
        cross = qc.crosscheck_daily_means(cfg, region, days)
        report = output_dir(cfg) / f"qc_report_{region}.md"
        qc.write_report(cfg, region, cells, days, items, no_imagery, obs, weekly, hourly, daily, cross, manifest, report,
                        gcells=gcells, weekly_alt=weekly_alt, daily_alt=daily_alt)
        log.info("QC-Bericht: %s", report)
    if "web" in steps:
        export_web.write_app(cfg, region, cells, days, daily, hourly, manifest,
                             output_dir(cfg) / f"flight_suitability_{region}.html")
    log.info("Fertig in %.1f min", (time.time() - t0) / 60)
    return 0


def build_manifest(cfg: dict, region: str, days, items: pd.DataFrame) -> dict:
    """Herkunft aller Eingangsdaten mit Checksummen, Konfigurations-Hash und Bibliotheksversionen."""
    import json
    cfc_sources = []
    for f in sorted(interim_dir(cfg, region, "cfc_qc").glob("*.json")):
        q = json.loads(f.read_text(encoding="utf-8"))
        cfc_sources.append({"month": f.stem, "href": q["href"], "checksum": q["checksum"],
                            "product_version": q["product_version"]})
    libs = {}
    for p in ["numpy", "pandas", "pyarrow", "netCDF4", "rasterio", "geopandas", "shapely", "pyproj", "pvlib", "pystac-client"]:
        try:
            libs[p] = md.version(p)
        except md.PackageNotFoundError:
            libs[p] = None
    return {
        "region": region,
        "created": dt.datetime.now().isoformat(timespec="seconds"),
        "config_hash": config_hash(cfg),
        "thresholds": cfg["thresholds"],
        "period": {"first_day": str(days[0]), "last_day": str(days[-1]), "n_days": len(days)},
        "sources": {
            "boundaries": f"{cfg['sources']['boundaries_collection']}/{cfg['sources']['boundaries_item']}",
            "glaciers": {k: v for k, v in glac.glacier_meta(cfg).items() if k != "members"},
            "cfc": cfc_sources,
            "scl": items[["item_id", "scl_href", "scl_checksum", "item_updated"]].astype(str).to_dict("records"),
        },
        "libraries": libs,
        "python": sys.version.split()[0],
    }


if __name__ == "__main__":
    sys.exit(main())
