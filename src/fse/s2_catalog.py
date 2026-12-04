"""Katalog swissEO S2-SR v200: Items und SCL-Assets aus der STAC-API.

Das SCL-Asset wird über das reale Suffix des Asset-Keys gefunden (`_scl_20m.tif`), nicht konstruiert.
"""
from __future__ import annotations

import datetime as dt
import io
import logging

import pandas as pd
from pystac_client import Client

from .io_utils import get_json, session

log = logging.getLogger("fse.s2")


def search_scl_items(cfg: dict, start: dt.date, end: dt.date) -> pd.DataFrame:
    """Alle Items im Zeitraum [start, end] (UTC-Tage) mit SCL-Asset."""
    src = cfg["sources"]
    client = Client.open(src["stac_api"])
    search = client.search(collections=[src["s2_collection"]],
                           datetime=f"{start.isoformat()}T00:00:00Z/{end.isoformat()}T23:59:59Z", limit=100)
    rows = []
    for it in search.items_as_dicts():
        keys = [k for k in it["assets"] if k.endswith(src["s2_scl_suffix"])]
        if len(keys) != 1:
            log.warning("Item %s: kein eindeutiges SCL-Asset (%d) – übersprungen", it["id"], len(keys))
            continue
        a = it["assets"][keys[0]]
        t = pd.Timestamp(it["properties"]["datetime"])
        rows.append({
            "item_id": it["id"],
            "datetime_utc": t,
            # Aufnahmen um ca. 10 UTC → lokaler Kalendertag (Europe/Zurich)
            "date": t.tz_convert(cfg["timezone"]).date(),
            "scl_key": keys[0],
            "scl_href": a["href"],
            "scl_checksum": a.get("file:checksum"),
            "item_updated": it["properties"].get("updated"),
        })
    df = pd.DataFrame(rows)
    if len(df):
        df = df.sort_values(["date", "item_id"]).reset_index(drop=True)
    return df


def fetch_no_imagery(cfg: dict) -> pd.DataFrame:
    """Collection-Asset `dates_with_no_imagery.csv` (Begründung für Tage ohne Mosaik)."""
    src = cfg["sources"]
    col = get_json(f"{src['stac_api']}/collections/{src['s2_collection']}")
    asset = col["assets"][src["s2_no_imagery_asset"]]
    r = session().get(asset["href"], timeout=120)
    r.raise_for_status()
    df = pd.read_csv(io.StringIO(r.text))
    df["date"] = pd.to_datetime(df["date"]).dt.date
    return df[["date", "remark"]]
