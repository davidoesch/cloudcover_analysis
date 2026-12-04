"""Qualitätskontrollen und QC-Bericht (Markdown) pro Region."""
from __future__ import annotations

import datetime as dt
import json
import logging
from pathlib import Path

import numpy as np
import pandas as pd

from .clouds import list_archive_assets, read_cfc_file
from .config import interim_dir, raw_dir
from .suitability import STATUS_ORDER

log = logging.getLogger("fse.qc")


def crosscheck_daily_means(cfg: dict, region: str, days: list[dt.date]) -> list[dict]:
    """Prüft das Verständnis der Zeitachse: Aus den Stundenwerten berechnete Pixel-Tagesmittel werden mit
    dem offiziellen MeteoSchweiz-Tagesprodukt `cfc.d_ch02` verglichen (ProdDoc: Tagesmittel = Mittel der
    Stundenmittel bei ≥ 4 gültigen Stunden). Benötigt die lokal gespeicherten Monatsdateien."""
    qc_dir = interim_dir(cfg, region, "cfc_qc")
    daily_assets = list_archive_assets(cfg, cfg["sources"]["clouds_daily_asset_marker"])
    results = []
    for qc_file in sorted(qc_dir.glob("*.json")):
        meta = json.loads(qc_file.read_text(encoding="utf-8"))
        local = raw_dir(cfg, "clouds") / Path(meta["href"]).name
        if not local.exists():
            continue
        y, m = map(int, qc_file.stem.split("-"))
        sel_days = [d for d in days if d.year == y and d.month == m]
        if not sel_days:
            continue
        asset = daily_assets.get(f"{y:04d}0101")
        if asset is None:
            results.append({"month": qc_file.stem, "note": "kein offizielles Tagesprodukt im Archiv"})
            continue
        hourly = read_cfc_file(local)
        daily = read_cfc_file(asset["href"] + "#mode=bytes", hourly=False)
        pos = pd.Series(np.arange(len(hourly["times"])), index=hourly["times"])
        rec: dict = {"month": qc_file.stem}
        # Sensitivitätstest: Tagesfenster um -1/0/+1 h verschoben; das Minimum muss bei 0 h liegen
        for shift in (-1, 0, 1):
            diffs = []
            for d in sel_days:
                start = pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=shift)
                idx = pos.reindex(pd.date_range(start, periods=24, freq="h")).dropna().astype(int).to_numpy()
                dsel = np.nonzero(daily["times"].date == d)[0]
                if len(idx) != 24 or len(dsel) != 1:
                    continue
                f = hourly["frames"][idx]
                nvalid = (~np.isnan(f)).sum(0)
                with np.errstate(all="ignore"):
                    ours = np.where(nvalid >= 4, np.nanmean(f, 0), np.nan)
                diffs.append(np.abs(ours - daily["frames"][dsel[0]]))
            if diffs:
                a = np.concatenate(diffs)
                key = {-1: "m1h", 0: "0h", 1: "p1h"}[shift]
                rec[f"mean_abs_diff_{key}"] = round(float(np.nanmean(a)), 3)
                if shift == 0:
                    rec["days"] = len(diffs)
                    rec["max_abs_diff_0h"] = round(float(np.nanmax(a)), 3)
        if "mean_abs_diff_0h" in rec:
            others = [rec.get("mean_abs_diff_m1h", np.inf), rec.get("mean_abs_diff_p1h", np.inf)]
            rec["ok"] = bool(rec["mean_abs_diff_0h"] < min(others) and rec["max_abs_diff_0h"] <= 1.0)
            if not rec["ok"]:
                log.error("Kreuzvergleich %s auffällig: %s", qc_file.stem, rec)
        results.append(rec)
    return results


def _md_table(df: pd.DataFrame) -> str:
    cols = list(df.columns)
    lines = ["| " + " | ".join(map(str, cols)) + " |", "|" + "---|" * len(cols)]
    for row in df.itertuples(index=False):
        lines.append("| " + " | ".join("" if (isinstance(v, float) and np.isnan(v)) else str(v) for v in row) + " |")
    return "\n".join(lines)


def write_report(cfg: dict, region: str, cells, days, items: pd.DataFrame, no_imagery: pd.DataFrame,
                 obs: pd.DataFrame, weekly: pd.DataFrame, hourly: pd.DataFrame, daily: pd.DataFrame,
                 crosscheck: list[dict], manifest: dict, path: Path, gcells: pd.DataFrame | None = None,
                 weekly_alt: pd.DataFrame | None = None, daily_alt: pd.DataFrame | None = None) -> None:
    L = [f"# QC-Bericht – Region `{region}`", "",
         f"Erstellt: {dt.datetime.now().isoformat(timespec='seconds')} · Config-Hash `{manifest['config_hash']}` · "
         f"Zeitraum {min(days)} – {max(days)} ({len(days)} Saisontage)", ""]

    # Zellen
    w = np.load(interim_dir(cfg, region) / "cfc_weights.npz")
    npx = (w["W"] > 0).sum(1)
    L += ["## Rasterzellen", "",
          f"- {len(cells)} Zellen, CH-Fläche total {cells['ch_area_km2'].sum():.0f} km²",
          f"- CH-Anteil pro Zelle: {cells['ch_share'].min():.3f} – {cells['ch_share'].max():.3f}",
          f"- CFC-Pixel pro Zelle: {npx.min()} – {npx.max()}; Gewichtssummen {w['W'].sum(1).min():.6f} – "
          f"{w['W'].sum(1).max():.6f}; Abdeckung durch das CFC-Raster {w['coverage'].min():.6f} – {w['coverage'].max():.6f}",
          ""]

    # CLOUDS
    rows = []
    for f in sorted(interim_dir(cfg, region, "cfc_qc").glob("*.json")):
        q = json.loads(f.read_text(encoding="utf-8"))
        rows.append({"Monat": f.stem, "Zeitschritte": f"{q['n_timesteps_file']}/{q['n_timesteps_expected']}",
                     "Version": q["product_version"], "Tagslots fehlend": sum(q["daytime_missing"].values()),
                     "Gründe": ", ".join(f"{k}: {v}" for k, v in q["daytime_missing"].items()) or "–",
                     "Duplikate (alle Stunden)": len(q["duplicates_all_hours"])})
    L += ["## MeteoSchweiz CLOUDS CFC", "", _md_table(pd.DataFrame(rows)) if rows else "_keine Monate verarbeitet_", ""]
    miss = hourly[hourly["sun_ok"] & hourly["cfc_missing"]]
    L += [f"- Stunden mit Sonne ≥ {cfg['thresholds']['sun_min_elevation_deg']}° ohne gültige CFC "
          f"(Zelle × Stunde): {len(miss)} von {int(hourly['sun_ok'].sum())}", ""]
    if len(miss):
        L += ["  Betroffene Zeitpunkte (UTC): " + ", ".join(sorted({pd.Timestamp(t).strftime('%Y-%m-%d %H') for t in miss['time_utc']})[:50]), ""]
    if crosscheck:
        L += ["### Kreuzvergleich mit dem offiziellen Tagesprodukt `cfc.d_ch02`", "",
              _md_table(pd.DataFrame(crosscheck)), "",
              "Erwartung: minimale Abweichung bei 0 h Verschiebung, Rest ≤ 1 % durch die Rundung des "
              "offiziellen Tagesprodukts auf ganze Prozent. Das bestätigt die Zeitachse (UTC, Slotbeginn).", ""]

    # Sonnenstand
    sun_days = daily.groupby("cell_id")["max_sun_run"].apply(lambda s: int((s >= cfg["thresholds"]["min_consecutive_hours"]).sum()))
    L += ["## Sonnenstand", "",
          f"- Tage mit ≥ {cfg['thresholds']['min_consecutive_hours']} zusammenhängenden Stunden Sonne ≥ "
          f"{cfg['thresholds']['sun_min_elevation_deg']}°: {sun_days.min()} – {sun_days.max()} von {len(days)} pro Zelle", ""]

    # S2 / SCL
    wk_lo, wk_hi = (items["date"].min(), items["date"].max()) if len(items) else (None, None)
    season_days = set(days)
    ni = no_imagery[no_imagery["date"].isin(season_days) & ~no_imagery["date"].isin(set(items["date"]))]
    L += ["## swissEO S2-SR v200 SCL", "",
          f"- {len(items)} Items an {items['date'].nunique() if len(items) else 0} Tagen ({wk_lo} – {wk_hi}, "
          "pro Saison auf ganze ISO-Wochen erweitert)",
          f"- Saisontage ohne Mosaik laut `dates_with_no_imagery.csv` ({ni['date'].nunique()} von {len(days)}): " +
          (", ".join(f"{k}: {v}" for k, v in ni["remark"].value_counts().items()) or "–"), ""]
    if len(obs):
        per = obs.groupby("cell_id").agg(Szenen=("valid", "size"), gueltig=("valid", "sum"),
                                         Abdeckung_median=("coverage", "median")).reset_index()
        per["Abdeckung_median"] = per["Abdeckung_median"].round(3)
        wk = weekly.groupby("cell_id").agg(Wochen=("n_obs", "size"), Wochen_ohne_Wert=("n_obs", lambda s: int((s == 0).sum()))).reset_index()
        L += [_md_table(per.merge(wk, on="cell_id", how="left")), ""]
        # Anteil Saisontage ohne gültigen Schneewert, pro Jahr und Monat (über alle Zellen)
        dd = daily.assign(month=pd.to_datetime(daily["date"]).dt.strftime("%Y-%m"))
        unk = dd.groupby("month")["snow_n_obs"].apply(lambda s: round(100 * float((s == 0).mean()), 1))
        L += ["### Zelltage ohne gültigen Schneewert (%)", "", _md_table(unk.rename("ohne_Schneewert_pct").reset_index()), ""]
        if len(cells) <= 10:
            L += ["### Wochenwerte Schnee", "", _md_table(weekly.assign(snow_pct=weekly["snow_pct"].round(2))), ""]

    # Gletscher
    if gcells is not None:
        L += _glacier_section(cfg, manifest, gcells, weekly, weekly_alt, daily, daily_alt)

    # Eignung
    dist = daily.pivot_table(index="cell_id", columns="status", values="date", aggfunc="count", fill_value=0)
    dist = dist.reindex(columns=[s for s in STATUS_ORDER if s in dist.columns]).reset_index()
    L += ["## Eignung (Tage pro Zelle)", "", _md_table(dist), ""]
    path.write_text("\n".join(L), encoding="utf-8")


def _summer_min(weekly: pd.DataFrame) -> pd.Series:
    """Kleinster Wochen-Schneeanteil Juli–September (Montag der ISO-Woche) pro Zelle."""
    mon = [dt.date.fromisocalendar(int(y), int(w), 1).month for y, w in zip(weekly["iso_year"], weekly["iso_week"])]
    sel = weekly[np.isin(mon, [7, 8, 9]) & (weekly["n_obs"] > 0)]
    return sel.groupby("cell_id")["snow_pct"].min()


def _glacier_section(cfg, manifest, gcells, weekly, weekly_alt, daily, daily_alt) -> list[str]:
    g = manifest["sources"].get("glaciers", {})
    excl = cfg["glaciers"]["exclude"]
    L = ["## Gletschermaske (Entscheid B)", "",
         f"- Quelle: {g.get('collection')}/{g.get('item')}, Objektart „{g.get('objektart')}“, "
         f"{g.get('n_polygons')} Polygone, {g.get('area_km2')} km² (ganzer Datensatz)",
         f"- Gletscherfläche in den Zellen: {gcells['glacier_km2'].sum():.1f} km² in "
         f"{int((gcells['glacier_km2'] > 0).sum())} Zellen",
         f"- Aktive Variante: Gletscher {'ausgenommen' if excl else 'eingeschlossen (PRD wörtlich)'}; "
         "die Vergleichsspalten zeigen die andere Variante", ""]
    lab, lab_alt = ("ohne_Gl", "mit_Gl") if excl else ("mit_Gl", "ohne_Gl")
    t = gcells[gcells["glacier_share"] >= 0.005].copy()
    if not len(t):
        return L + ["_keine Zelle mit ≥ 0,5 % Gletscheranteil_", ""]
    t["glacier_share"] = (100 * t["glacier_share"]).round(2)
    t = t.rename(columns={"glacier_share": "Gletscher_%"})
    t[f"Schnee_min_JulSep_{lab}"] = t["cell_id"].map(_summer_min(weekly)).round(2)
    if weekly_alt is not None:
        t[f"Schnee_min_JulSep_{lab_alt}"] = t["cell_id"].map(_summer_min(weekly_alt)).round(2)
    gee = daily[daily["status"] == "geeignet"].groupby("cell_id").size()
    t[f"geeignet_{lab}"] = t["cell_id"].map(gee).fillna(0).astype(int)
    if daily_alt is not None:
        gee_alt = daily_alt[daily_alt["status"] == "geeignet"].groupby("cell_id").size()
        t[f"geeignet_{lab_alt}"] = t["cell_id"].map(gee_alt).fillna(0).astype(int)
    t = t.sort_values("Gletscher_%", ascending=False)
    L += ["Zellen mit ≥ 0,5 % Gletscheranteil (Schnee in %, geeignete Tage im Auswertungszeitraum):", "", _md_table(t), ""]
    if daily_alt is not None:
        L += [f"- Geeignete Zelltage total: {int((daily['status'] == 'geeignet').sum())} ({lab}) gegenüber "
              f"{int((daily_alt['status'] == 'geeignet').sum())} ({lab_alt})", ""]
    return L
