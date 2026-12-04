"""Qualitätssicherung gemäss PRD Phase E:
- MEZ/MESZ: Zeitfenster und Tageszuordnung an den Umstellungstagen
- fehlende SCL-Daten werden nie als schneefrei interpretiert (ganze Kette Zählung → Woche → Tag)
- Reproduzierbarkeit: Config-Hash und Nachrechnen der gespeicherten Ergebnisse (Marker `data`)
"""
import copy
import datetime as dt

import numpy as np
import pandas as pd
import pvlib
import pytest

from fse import snow, suitability as S
from fse.config import config_hash, interim_dir, processed_dir, region_dates
from test_snow import counts_row
from test_suitability import HIGH_SUN, make_inputs

# ---------------------------------------------------------------- MEZ / MESZ ----------

CH_EXTREMES = [(45.82, 5.96), (45.82, 10.49), (47.81, 5.96), (47.81, 10.49), (46.0, 9.0)]   # Ecken der Zellen


def test_stored_utc_window_contains_every_hour_with_high_sun(cfg):
    """Ausserhalb des gespeicherten Fensters [h0, h1) UTC darf die Sonne in der Schweiz nie ≥ 35° stehen,
    sonst gingen mögliche Flugstunden verloren."""
    h0, h1 = cfg["clouds"]["daytime_hours_utc"]
    off = cfg["sun"]["slot_offset_minutes"]
    lim = cfg["thresholds"]["sun_min_elevation_deg"]
    days = pd.date_range("2021-03-01", "2021-10-31", freq="D", tz="UTC")
    for lat, lon in CH_EXTREMES:
        for h in [h0 - 1, h1]:
            times = days + pd.Timedelta(hours=h, minutes=off)
            elev = pvlib.solarposition.get_solarposition(times, lat, lon)["elevation"]
            assert elev.max() < lim, (lat, lon, h, elev.max())


@pytest.mark.parametrize("day,offset", [(dt.date(2021, 3, 27), 1), (dt.date(2021, 3, 28), 2),
                                        (dt.date(2021, 10, 30), 2), (dt.date(2021, 10, 31), 1),
                                        (dt.date(2025, 3, 30), 2), (dt.date(2025, 10, 26), 1)])
def test_dst_days_complete_and_local_hours(cfg, day, offset):
    """Alle Slots eines Umstellungstags gehören zum selben lokalen Kalendertag; die geeigneten Stunden
    werden in lokaler Zeit (MEZ = UTC+1, MESZ = UTC+2) ausgegeben."""
    sun, cf = make_inputs(cfg, day, HIGH_SUN, {9: 0.0, 10: 0.0, 11: 0.0})
    h = S.hourly_states(sun, cf, cfg)
    assert set(h["date"]) == {day}
    assert (h["local_hour"].to_numpy() == pd.DatetimeIndex(h["time_utc"]).hour.to_numpy() + offset).all()
    weekly = pd.DataFrame({"cell_id": ["E2600_N1175"], "iso_year": [day.isocalendar()[0]],
                           "iso_week": [day.isocalendar()[1]], "snow_pct": [0.0], "n_obs": [1], "n_scenes": [1]})
    r = S.daily_status(h, weekly, [day], cfg).iloc[0]
    assert r.status == S.STATUS_SUITABLE
    assert r.ok_hours_local == ",".join(str(x + offset) for x in (9, 10, 11))


# ------------------------------------------------- fehlende SCL ≠ schneefrei ----------

DAY = dt.date(2023, 6, 15)


def _status_from_counts(cfg, rows):
    obs = snow.snow_observations(pd.DataFrame(rows, columns=list(counts_row(cfg).keys())), cfg)
    weekly = snow.snow_weekly(obs)
    sun, cf = make_inputs(cfg, DAY, HIGH_SUN, {h: 0.0 for h in range(7, 16)})   # wolkenlos, hohe Sonne
    return S.daily_status(S.hourly_states(sun, cf, cfg), weekly, [DAY], cfg).iloc[0]


@pytest.mark.parametrize("rows,expected", [
    # gültige Beobachtung ohne Schnee → geeignet (Kontrollfall)
    ([dict(n4=900, n9=100)], S.STATUS_SUITABLE),
    # nur NoData (kein Mosaik an dieser Stelle) → unbekannt
    ([dict(n0=1000)], S.STATUS_UNKNOWN),
    # Abdeckung 60 % < 70 % → keine gültige Beobachtung → unbekannt
    ([dict(n4=600, n9=400)], S.STATUS_UNKNOWN),
    # Schatten/Wolken (Klassen 2, 3, 8, 9, 10) zählen nicht als gültige Fläche → unbekannt
    ([dict(n4=200, n2=300, n3=200, n8=150, n10=150)], S.STATUS_UNKNOWN),
    # nur Wasser → kein Landanteil → unbekannt
    ([dict(n6=1000)], S.STATUS_UNKNOWN),
    # eine ungültige und eine gültige Szene mit 10 % Schnee → Schnee bestimmt den Tag
    ([dict(n0=1000), dict(n4=810, n11=90, n9=100)], S.STATUS_SNOW),
    # keine Szene in der Woche → unbekannt
    ([], S.STATUS_UNKNOWN),
])
def test_missing_scl_never_snow_free(cfg, rows, expected):
    dates = [DAY - dt.timedelta(days=1), DAY]
    full = [counts_row(cfg, cell="E2600_N1175", date=dates[i], n_mask=1000, **r) for i, r in enumerate(rows)]
    r = _status_from_counts(cfg, full)
    assert r.status == expected
    if expected == S.STATUS_UNKNOWN:
        assert r.reason_flags & S.FLAG_SNOW_UNKNOWN and np.isnan(r.snow_pct_week) and r.snow_n_obs == 0


# ---------------------------------------------------------- Reproduzierbarkeit ----------

def test_config_hash_stable_and_sensitive(cfg):
    h = config_hash(cfg)
    assert h == config_hash(copy.deepcopy(cfg))
    for path, value in [(("thresholds", "cfc_max_pct"), 10.5), (("thresholds", "min_scl_coverage"), 0.8),
                        (("glaciers", "exclude"), False), (("scl", "snow_class"), 10), (("grid", "min_ch_share"), 0.0)]:
        c = copy.deepcopy(cfg)
        c[path[0]][path[1]] = value
        assert config_hash(c) != h, path
    for path, value in [(("paths", "output_dir"), "x"), (("s2", "threads"), 1)]:   # technisch, nicht fachlich
        c = copy.deepcopy(cfg)
        c[path[0]][path[1]] = value
        assert config_hash(c) == h, path


def _stored(cfg, region):
    proc = processed_dir(cfg, region)
    needed = ["cell_daily.parquet", "cell_hourly.parquet", "snow_weekly.parquet", "manifest.json"]
    if not all((proc / n).exists() for n in needed):
        pytest.skip(f"keine verarbeiteten Daten für Region {region}")
    import json
    man = json.loads((proc / "manifest.json").read_text(encoding="utf-8"))
    if man["config_hash"] != config_hash(cfg):
        pytest.skip(f"Daten der Region {region} stammen von einer anderen Konfiguration")
    return proc


@pytest.mark.data
@pytest.mark.parametrize("region", ["test", "ch"])
def test_stored_results_reproducible(cfg, region):
    """Tagesstatus und Schnee-Wochenwerte aus den gespeicherten Zwischenprodukten neu berechnen und mit den
    gespeicherten Ergebnissen vergleichen (bitgenau gleiche Statuswerte)."""
    proc = _stored(cfg, region)
    days = region_dates(cfg, region)
    # Schnee: SCL-Zählungen → Tagesbeobachtungen → Wochenwerte
    counts = snow.load_scl_counts(cfg, region)
    items = pd.read_parquet(interim_dir(cfg, region) / "s2_items.parquet")
    counts = counts[counts["date"].isin(set(items["date"]))]
    weekly_new = snow.snow_weekly(snow.snow_observations(counts, cfg))
    weekly_old = pd.read_parquet(proc / "snow_weekly.parquet")
    key = ["cell_id", "iso_year", "iso_week"]
    a = weekly_old.sort_values(key).reset_index(drop=True)
    b = weekly_new.sort_values(key).reset_index(drop=True)
    pd.testing.assert_frame_equal(a[key + ["n_obs", "n_scenes"]], b[key + ["n_obs", "n_scenes"]], check_dtype=False)
    np.testing.assert_allclose(a["snow_pct"], b["snow_pct"], rtol=0, atol=1e-9, equal_nan=True)
    # Tagesstatus aus Stundentabelle + Wochenwerten
    hourly = pd.read_parquet(proc / "cell_hourly.parquet")
    daily_new = S.daily_status(hourly, weekly_new, days, cfg)
    daily_old = pd.read_parquet(proc / "cell_daily.parquet")
    k2 = ["cell_id", "date"]
    a = daily_old.sort_values(k2).reset_index(drop=True)
    b = daily_new.sort_values(k2).reset_index(drop=True)
    cols = ["cell_id", "date", "status", "reason_flags", "n_ok_h", "max_ok_run", "n_unknown_h", "snow_n_obs", "ok_hours_local"]
    pd.testing.assert_frame_equal(a[cols], b[cols], check_dtype=False)
    assert len(a) == a["cell_id"].nunique() * len(days)
