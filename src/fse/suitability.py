"""Kombination von Bewölkung, Sonnenstand und Schnee zur Tageseignung pro Rasterzelle.

Dreiwertige Logik: geeignet / ungeeignet / unbekannt. Fehlende Daten sind nie „geeignet“.

Stunde (Slot):
  sonne_ok  = Sonnenhöhe ≥ 35°                         (immer bekannt)
  wolke_ok  = CFC-Zellmittel ≤ 10 %                    (unbekannt, wenn CFC fehlt)
  Zustand   = 1 geeignet  : sonne_ok und wolke_ok
              -1 unbekannt: sonne_ok und CFC fehlt
              0 ungeeignet: sonst

Tag (lokaler Kalendertag Europe/Zurich), k = 3 zusammenhängende Stunden (A4):
  1. längste Folge sonne_ok < k                    → ungeeignet_sonne
  2. Wochen-Schneeanteil bekannt und > 5 %         → ungeeignet_schnee
  3. längste Folge mit Zustand ∈ {1, -1} < k       → ungeeignet_wolken (auch mit fehlenden Stunden unmöglich)
  4. längste Folge mit Zustand = 1 ≥ k und Schnee bekannt ≤ 5 % → geeignet
  5. sonst                                         → unbekannt
Zusätzlich werden alle zutreffenden Gründe als Bitflags gespeichert.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd

STATUS_SUITABLE = "geeignet"
STATUS_SUN = "ungeeignet_sonne"
STATUS_SNOW = "ungeeignet_schnee"
STATUS_CLOUD = "ungeeignet_wolken"
STATUS_UNKNOWN = "unbekannt"
STATUS_ORDER = [STATUS_SUITABLE, STATUS_CLOUD, STATUS_SNOW, STATUS_SUN, STATUS_UNKNOWN]

FLAG_SUN = 1            # zu wenig zusammenhängende Stunden mit Sonnenhöhe ≥ 35°
FLAG_SNOW = 2           # Schneeanteil der Woche > 5 %
FLAG_CLOUD = 4          # keine k zusammenhängenden Stunden ohne Bewölkung möglich
FLAG_CFC_MISSING = 8    # mindestens eine Stunde mit Sonne ≥ 35° ohne CFC-Daten
FLAG_SNOW_UNKNOWN = 16  # kein gültiger Schneewert für die ISO-Woche


def max_run(x: np.ndarray) -> np.ndarray:
    """Längste Folge aufeinanderfolgender True-Werte entlang der letzten Achse."""
    run = np.zeros(x.shape[:-1], dtype=np.int16)
    best = np.zeros_like(run)
    for i in range(x.shape[-1]):
        run = np.where(x[..., i], run + 1, 0)
        best = np.maximum(best, run)
    return best


def hourly_states(sun: pd.DataFrame, cfc: pd.DataFrame, cfg: dict) -> pd.DataFrame:
    """Stundentabelle: Sonne und CFC zusammenführen. Die Sonnentabelle ist vollständig (alle Slots);
    fehlt eine CFC-Zeile, gilt die Stunde als fehlend ('absent')."""
    t = cfg["thresholds"]
    df = sun.merge(cfc[["cell_id", "time_utc", "cfc_mean", "cfc_missing", "missing_reason"]],
                   on=["cell_id", "time_utc"], how="left")
    df["cfc_missing"] = df["cfc_missing"].fillna(True).astype(bool) | df["cfc_mean"].isna()
    df["missing_reason"] = df["missing_reason"].fillna("absent")
    df.loc[~df["cfc_missing"], "missing_reason"] = ""
    df["sun_ok"] = df["sun_elev_deg"] >= t["sun_min_elevation_deg"]
    cloud_ok = df["cfc_mean"] <= t["cfc_max_pct"]
    df["state"] = np.where(df["sun_ok"] & df["cfc_missing"], -1,
                           np.where(df["sun_ok"] & ~df["cfc_missing"] & cloud_ok, 1, 0)).astype(np.int8)
    tz = cfg["timezone"]
    off = pd.Timedelta(minutes=cfg["sun"]["slot_offset_minutes"])
    ts = pd.DatetimeIndex(df["time_utc"])
    df["date"] = (ts + off).tz_convert(tz).date
    df["local_hour"] = ts.tz_convert(tz).hour.astype(np.int8)   # Slotbeginn in MEZ/MESZ
    return df


def daily_status(hourly: pd.DataFrame, weekly: pd.DataFrame, days: list[dt.date], cfg: dict) -> pd.DataFrame:
    """Tagesstatus für alle Zellen × Tage (vektorisiert über ein Array Zelle × Tag × Slot)."""
    t = cfg["thresholds"]
    k = int(t["min_consecutive_hours"])
    h0, h1 = cfg["clouds"]["daytime_hours_utc"]
    nslot = h1 - h0
    cells = sorted(hourly["cell_id"].unique())
    day_idx = {d: i for i, d in enumerate(days)}
    cell_idx = {c: i for i, c in enumerate(cells)}

    h = hourly[hourly["date"].isin(day_idx)].copy()
    ci = h["cell_id"].map(cell_idx).to_numpy()
    di = h["date"].map(day_idx).to_numpy()
    si = pd.DatetimeIndex(h["time_utc"]).hour.to_numpy() - h0
    shape = (len(cells), len(days), nslot)
    if len(h) != shape[0] * shape[1] * shape[2]:
        raise ValueError(f"Stundentabelle unvollständig: {len(h)} statt {np.prod(shape)} Slots")

    def arr(col, fill, dtype):
        a = np.full(shape, fill, dtype=dtype)
        a[ci, di, si] = h[col].to_numpy()
        return a

    state = arr("state", 0, np.int8)
    sun_ok = arr("sun_ok", False, bool)
    cfc = arr("cfc_mean", np.nan, np.float32)
    local_hour = arr("local_hour", -1, np.int8)

    sun_run = max_run(sun_ok)
    ok_run = max_run(state == 1)
    possible_run = max_run(state != 0)
    n_sun = sun_ok.sum(-1)
    n_ok = (state == 1).sum(-1)
    n_unknown = (state == -1).sum(-1)
    cfc_sun = np.where(sun_ok, cfc, np.nan)
    with np.errstate(all="ignore"):
        cfc_min = np.where(np.isnan(cfc_sun).all(-1), np.nan, np.nanmin(np.where(np.isnan(cfc_sun), np.inf, cfc_sun), -1))

    # Schnee: Wochenwert der ISO-Woche des lokalen Kalendertags
    iso = [d.isocalendar() for d in days]
    grid = pd.DataFrame({
        "cell_id": np.repeat(cells, len(days)),
        "iso_year": np.tile([int(i[0]) for i in iso], len(cells)),
        "iso_week": np.tile([int(i[1]) for i in iso], len(cells)),
    })
    wcols = ["cell_id", "iso_year", "iso_week", "snow_pct", "n_obs"]
    wk = weekly[wcols] if len(weekly) else pd.DataFrame(columns=wcols)
    wk = wk.astype({"iso_year": int, "iso_week": int})
    m = grid.merge(wk, on=["cell_id", "iso_year", "iso_week"], how="left", validate="many_to_one")
    snow = m["snow_pct"].to_numpy(dtype=float).reshape(len(cells), len(days))
    snow_n = m["n_obs"].fillna(0).to_numpy(dtype=np.int16).reshape(len(cells), len(days))
    snow_known = ~np.isnan(snow)
    snow_bad = snow_known & (snow > t["snow_max_pct"])
    snow_ok = snow_known & (snow <= t["snow_max_pct"])

    sun_bad = sun_run < k
    cloud_bad = possible_run < k
    cloud_ok = ok_run >= k

    status = np.full(snow.shape, STATUS_UNKNOWN, dtype=object)
    status[cloud_ok & snow_ok] = STATUS_SUITABLE
    status[cloud_bad] = STATUS_CLOUD
    status[snow_bad] = STATUS_SNOW
    status[sun_bad] = STATUS_SUN

    flags = (sun_bad * FLAG_SUN + snow_bad * FLAG_SNOW + cloud_bad * FLAG_CLOUD
             + (n_unknown > 0) * FLAG_CFC_MISSING + (~snow_known) * FLAG_SNOW_UNKNOWN).astype(np.int16)

    ok_hours = np.empty(snow.shape, dtype=object)
    for a in range(shape[0]):
        for b in range(shape[1]):
            hrs = local_hour[a, b][state[a, b] == 1]
            ok_hours[a, b] = ",".join(str(int(x)) for x in hrs)

    out = pd.DataFrame({
        "cell_id": np.repeat(cells, len(days)),
        "date": np.tile(np.array(days, dtype=object), len(cells)),
        "status": status.ravel(),
        "reason_flags": flags.ravel(),
        "n_sun_h": n_sun.ravel().astype(np.int8),
        "max_sun_run": sun_run.ravel(),
        "n_ok_h": n_ok.ravel().astype(np.int8),
        "max_ok_run": ok_run.ravel(),
        "n_unknown_h": n_unknown.ravel().astype(np.int8),
        "cfc_min": np.round(cfc_min.ravel(), 2),
        "snow_pct_week": np.round(snow.ravel(), 3),
        "snow_n_obs": snow_n.ravel(),
        "ok_hours_local": ok_hours.ravel(),
    })
    return out
