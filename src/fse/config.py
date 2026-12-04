"""Laden und Prüfen der zentralen YAML-Konfiguration, Hilfsfunktionen für Zeiträume und Pfade."""
from __future__ import annotations

import datetime as dt
import hashlib
import json
from pathlib import Path

import yaml

PROJECT_ROOT = Path(__file__).resolve().parents[2]
DEFAULT_CONFIG = PROJECT_ROOT / "config" / "config.yaml"

REQUIRED_SECTIONS = ["period", "timezone", "grid", "thresholds", "scl", "sun", "glaciers", "clouds", "s2", "sources", "paths", "regions"]


def load_config(path: str | Path | None = None) -> dict:
    """YAML laden und die wichtigsten Werte prüfen."""
    path = Path(path) if path else DEFAULT_CONFIG
    with open(path, encoding="utf-8") as f:
        cfg = yaml.safe_load(f)
    missing = [s for s in REQUIRED_SECTIONS if s not in cfg]
    if missing:
        raise ValueError(f"Konfiguration unvollständig, fehlende Abschnitte: {missing}")
    t = cfg["thresholds"]
    if not 0 <= t["cfc_max_pct"] <= 100 or not 0 <= t["snow_max_pct"] <= 100:
        raise ValueError("Schwellenwerte für CFC/Schnee müssen zwischen 0 und 100 liegen")
    if not 0 < t["min_scl_coverage"] <= 1:
        raise ValueError("min_scl_coverage muss in (0, 1] liegen")
    if int(t["min_consecutive_hours"]) < 1:
        raise ValueError("min_consecutive_hours muss >= 1 sein")
    if cfg["grid"]["cell_size_m"] % 20 != 0:
        raise ValueError("Zellgrösse muss ein Vielfaches des 20-m-SCL-Gitters sein")
    return cfg


def config_hash(cfg: dict) -> str:
    """Hash über alle fachlich relevanten Teile der Konfiguration (für das Manifest)."""
    relevant = {k: cfg.get(k) for k in ["period", "timezone", "grid", "thresholds", "scl", "sun", "glaciers"]}
    blob = json.dumps(relevant, sort_keys=True, ensure_ascii=True).encode()
    return hashlib.sha256(blob).hexdigest()[:16]


def in_season(day: dt.date, cfg: dict) -> bool:
    """Liegt der Tag in der Saison (1. März – 31. Oktober, inklusiv)?"""
    s = cfg["period"]["season_start"]
    e = cfg["period"]["season_end"]
    md = day.strftime("%m-%d")
    return s <= md <= e


def region_dates(cfg: dict, region: str) -> list[dt.date]:
    """Alle auszuwertenden Kalendertage einer Region (nur Saisontage)."""
    reg = cfg["regions"][region]
    if reg.get("start"):
        start = dt.date.fromisoformat(reg["start"])
        end = dt.date.fromisoformat(reg["end"])
    else:
        start = dt.date(cfg["period"]["start_year"], 1, 1)
        end = dt.date(cfg["period"]["end_year"], 12, 31)
    days = []
    d = start
    while d <= end:
        if in_season(d, cfg):
            days.append(d)
        d += dt.timedelta(days=1)
    return days


def iso_week_bounds(days: list[dt.date]) -> tuple[dt.date, dt.date]:
    """Erweitert einen Zeitraum auf vollständige ISO-Wochen (Montag bis Sonntag)."""
    start, end = min(days), max(days)
    return start - dt.timedelta(days=start.weekday()), end + dt.timedelta(days=6 - end.weekday())


def data_dir(cfg: dict) -> Path:
    return PROJECT_ROOT / cfg["paths"]["data_dir"]


def raw_dir(cfg: dict, source: str) -> Path:
    p = data_dir(cfg) / "raw" / source
    p.mkdir(parents=True, exist_ok=True)
    return p


def interim_dir(cfg: dict, region: str, name: str = "") -> Path:
    """Zwischenprodukte werden pro Region getrennt abgelegt (Testregion vs. ganze Schweiz)."""
    p = data_dir(cfg) / "interim" / region / name
    p.mkdir(parents=True, exist_ok=True)
    return p


def processed_dir(cfg: dict, region: str) -> Path:
    p = data_dir(cfg) / "processed" / region
    p.mkdir(parents=True, exist_ok=True)
    return p


def output_dir(cfg: dict) -> Path:
    p = PROJECT_ROOT / cfg["paths"]["output_dir"]
    p.mkdir(parents=True, exist_ok=True)
    return p
