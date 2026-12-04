"""Sonnenhöhe pro Rasterzelle und Stundenslot (pvlib).

- Ort: geometrisches Zentrum des vollen 25-km-Quadrats (PRD Kap. 3), in WGS84.
- Zeitpunkt: Slotmitte hh:30 UTC (Entscheid A3). Der CFC-Stundenwert `hh` ist das Mittel der Scans
  hh:00–hh:45.
- Grösse: wahre (geometrische) Elevation ohne atmosphärische Refraktion. Bei 35° beträgt der Unterschied
  zur scheinbaren Elevation ca. 0,02°. So hängt das Ergebnis nicht von Druck/Temperatur ab.
"""
from __future__ import annotations

import datetime as dt

import numpy as np
import pandas as pd
import pvlib


def slot_times(days: list[dt.date], cfg: dict) -> pd.DatetimeIndex:
    """Alle Stundenslots (Slotbeginn, UTC) der gegebenen lokalen Kalendertage im Tagfenster.

    Das Tagfenster [h0, h1) UTC liegt vollständig im selben lokalen Kalendertag (MEZ = UTC+1,
    MESZ = UTC+2). Das wird hier geprüft, damit kein Slot einem falschen Tag zugeordnet wird.
    """
    h0, h1 = cfg["clouds"]["daytime_hours_utc"]
    tz = cfg["timezone"]
    off = pd.Timedelta(minutes=cfg["sun"]["slot_offset_minutes"])
    out = []
    for d in days:
        base = pd.Timestamp(d.year, d.month, d.day, tz="UTC")
        hours = base + pd.to_timedelta(np.arange(h0, h1), unit="h")
        local_days = (hours + off).tz_convert(tz).date
        if any(ld != d for ld in local_days):
            raise ValueError(f"Tagfenster {h0}-{h1} UTC überschreitet den lokalen Kalendertag {d}")
        out.append(hours)
    if not out:
        return pd.DatetimeIndex([], tz="UTC")
    return out[0].append(out[1:]) if len(out) > 1 else out[0]


def compute_sun(cells: pd.DataFrame, days: list[dt.date], cfg: dict) -> pd.DataFrame:
    """Tabelle (cell_id, time_utc, sun_elev_deg) für alle Zellen und Slots."""
    slots = slot_times(days, cfg)
    mid = slots + pd.Timedelta(minutes=cfg["sun"]["slot_offset_minutes"])
    frames = []
    for row in cells.itertuples():
        sp = pvlib.solarposition.get_solarposition(mid, latitude=row.centre_lat, longitude=row.centre_lon)
        frames.append(pd.DataFrame({
            "cell_id": row.cell_id,
            "time_utc": slots,
            "sun_elev_deg": sp["elevation"].to_numpy().round(4),
        }))
    return pd.concat(frames, ignore_index=True)
