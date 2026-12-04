"""Prüfung der Eignungslogik gegen eine unabhängige, absichtlich einfache Referenz und gegen Eigenschaften,
die aus dem PRD folgen. Zufallsdaten mit festem Seed (reproduzierbar).

Referenz (PRD Kap. 3, Entscheide A4/A5/A11): pro Zelle und lokalem Kalendertag
- Sonne ok: Sonnenhöhe ≥ 35°
- Wolken ok: CFC bekannt und ≤ 10 %
- geeignet: ≥ 3 zusammenhängende Stunden mit Sonne ok UND Wolken ok, Wochen-Schnee bekannt und ≤ 5 %
- fehlende Daten dürfen nie zu „geeignet“ führen; was trotz fehlender Daten sicher feststeht, wird entschieden
"""
import datetime as dt

import numpy as np
import pandas as pd
import pytest

from fse import suitability as S

RNG_SEED = 20261204
N_CELLS = 60
DAYS = [dt.date(2023, 3, 1) + dt.timedelta(days=7 * i + (i % 3)) for i in range(34)]   # März–Oktober, je eine ISO-Woche


def _longest(flags):
    best = run = 0
    for f in flags:
        run = run + 1 if f else 0
        best = max(best, run)
    return best


def reference_status(elev, cfc, snow, t):
    """Schleifen-Referenz; cfc/snow = None bedeutet fehlend."""
    k = t["min_consecutive_hours"]
    sun = [e >= t["sun_min_elevation_deg"] for e in elev]
    ok = [s and c is not None and c <= t["cfc_max_pct"] for s, c in zip(sun, cfc)]
    maybe = [s and (c is None or c <= t["cfc_max_pct"]) for s, c in zip(sun, cfc)]
    if _longest(sun) < k:
        return S.STATUS_SUN
    if snow is not None and snow > t["snow_max_pct"]:
        return S.STATUS_SNOW
    if _longest(maybe) < k:
        return S.STATUS_CLOUD
    if _longest(ok) >= k and snow is not None and snow <= t["snow_max_pct"]:
        return S.STATUS_SUITABLE
    return S.STATUS_UNKNOWN


def random_case(cfg, seed=RNG_SEED):
    """Zufällige, aber realistische Stunden- und Wochenwerte für N_CELLS × DAYS."""
    rng = np.random.default_rng(seed)
    h0, h1 = cfg["clouds"]["daytime_hours_utc"]
    hours = np.arange(h0, h1)
    sun_rows, cfc_rows, weekly_rows, truth = [], [], [], {}
    for c in range(N_CELLS):
        cell = f"C{c:03d}"
        weeks = {}
        for d in DAYS:
            peak, noon = rng.uniform(20, 66), rng.uniform(10.5, 11.8)
            elev = peak - 2.2 * (hours - noon) ** 2 + rng.normal(0, 0.5, len(hours))
            # Bewölkung: Mischung aus klaren, grenzwertigen und bewölkten Stunden; Grenzwerte exakt treffen
            cfc = rng.choice([0.0, 5.0, 9.99, 10.0, 10.01, 30.0, 100.0], size=len(hours), p=[.25, .15, .05, .1, .05, .15, .25])
            miss = rng.random(len(hours)) < rng.choice([0.0, 0.1, 0.4])
            iso = d.isocalendar()[:2]
            if iso not in weeks:
                weeks[iso] = rng.choice([np.nan, 0.0, 2.0, 5.0, 5.001, 30.0], p=[.25, .25, .15, .1, .1, .15])
                weekly_rows.append({"cell_id": cell, "iso_year": iso[0], "iso_week": iso[1], "snow_pct": weeks[iso],
                                    "n_obs": 0 if np.isnan(weeks[iso]) else 1, "n_scenes": 1})
            for h, e, v, m in zip(hours, elev, cfc, miss):
                t = pd.Timestamp(d.year, d.month, d.day, int(h), tz="UTC")
                sun_rows.append({"cell_id": cell, "time_utc": t, "sun_elev_deg": float(e)})
                if not (m and rng.random() < 0.5):   # fehlend: halb als Lücke (keine Zeile), halb als NaN-Zeile
                    cfc_rows.append({"cell_id": cell, "time_utc": t, "cfc_mean": np.nan if m else v,
                                     "cfc_missing": bool(m), "missing_reason": "duplicate" if m else ""})
            truth[(cell, d)] = (list(elev), [None if m else float(v) for v, m in zip(cfc, miss)],
                                None if np.isnan(weeks[iso]) else float(weeks[iso]))
    return pd.DataFrame(sun_rows), pd.DataFrame(cfc_rows), pd.DataFrame(weekly_rows), truth


def run_pipeline_logic(cfg, sun, cfc, weekly):
    return S.daily_status(S.hourly_states(sun, cfc, cfg), weekly, DAYS, cfg).set_index(["cell_id", "date"])


@pytest.fixture(scope="module")
def case(base_cfg):
    return random_case(base_cfg)


@pytest.fixture(scope="module")
def result(base_cfg, case):
    sun, cfc, weekly, _ = case
    return run_pipeline_logic(base_cfg, sun, cfc, weekly)


def test_matches_reference(base_cfg, case, result):
    truth = case[3]
    t = base_cfg["thresholds"]
    wrong = [(k, result.loc[k, "status"], reference_status(*v, t)) for k, v in truth.items()
             if result.loc[k, "status"] != reference_status(*v, t)]
    assert not wrong, wrong[:5]
    # alle fünf Ausgänge kommen in den Testdaten vor
    assert set(result["status"]) == set(S.STATUS_ORDER)


def test_suitable_requires_all_three_conditions(base_cfg, case, result):
    """Soundness: jeder geeignete Tag hat 3 zusammenhängende Stunden, in denen Sonne UND Wolken gleichzeitig
    nachweislich passen, und einen bekannten Schneewert ≤ 5 %."""
    t = base_cfg["thresholds"]
    for k, (elev, cfc, snow) in case[3].items():
        if result.loc[k, "status"] != S.STATUS_SUITABLE:
            continue
        both = [e >= t["sun_min_elevation_deg"] and c is not None and c <= t["cfc_max_pct"] for e, c in zip(elev, cfc)]
        assert _longest(both) >= t["min_consecutive_hours"], k
        assert snow is not None and snow <= t["snow_max_pct"], k


def test_complete_data_is_never_unknown(base_cfg, case, result):
    for k, (_, cfc, snow) in case[3].items():
        if snow is not None and all(c is not None for c in cfc):
            assert result.loc[k, "status"] != S.STATUS_UNKNOWN, k


def _filled(cfg, case, cfc_value, snow_value):
    """Alle fehlenden CFC-Stunden und Schneewerte mit einem festen Wert auffüllen."""
    sun, cfc, weekly, _ = case
    h = sun[["cell_id", "time_utc"]].merge(cfc, on=["cell_id", "time_utc"], how="left")
    h["cfc_mean"] = h["cfc_mean"].fillna(cfc_value)
    h["cfc_missing"], h["missing_reason"] = False, ""
    w = weekly.copy()
    w["snow_pct"] = w["snow_pct"].fillna(snow_value)
    w["n_obs"] = 1
    return run_pipeline_logic(cfg, sun, h, w)


@pytest.mark.parametrize("cfc_value,snow_value", [(0.0, 0.0), (100.0, 100.0), (10.0, 5.0), (10.01, 5.001)])
def test_decided_status_is_stable_when_missing_data_is_filled(base_cfg, case, result, cfc_value, snow_value):
    """Ein entschiedener Status darf nie von fehlenden Daten abhängen:
    - „geeignet“ bleibt „geeignet“;
    - „ungeeignet“ bleibt „ungeeignet“, und die festgestellte Ursache bleibt als Flag gesetzt. Die angezeigte
      Hauptursache kann wechseln, weil die feste Reihenfolge Sonne → Schnee → Wolken nur bekannte Ursachen sieht
      (Beispiel: Wolken sicher > 10 %, Schnee unbekannt → „ungeeignet_wolken“; wird Schnee > 5 % bekannt,
      lautet die Hauptursache „ungeeignet_schnee“, das Wolken-Flag bleibt)."""
    filled = _filled(base_cfg, case, cfc_value, snow_value)
    st, fst = result["status"], filled["status"]
    suit = st == S.STATUS_SUITABLE
    assert (fst[suit] == S.STATUS_SUITABLE).all()
    flag_of = {S.STATUS_SUN: S.FLAG_SUN, S.STATUS_SNOW: S.FLAG_SNOW, S.STATUS_CLOUD: S.FLAG_CLOUD}
    for status, flag in flag_of.items():
        m = st == status
        assert (fst[m] != S.STATUS_SUITABLE).all() and (fst[m] != S.STATUS_UNKNOWN).all(), status
        assert ((filled.loc[m, "reason_flags"] & flag) > 0).all(), status
    # Sonne ist nie von fehlenden Daten betroffen: diese Hauptursache bleibt exakt
    assert (fst[st == S.STATUS_SUN] == S.STATUS_SUN).all()


def test_unknown_is_genuinely_undetermined(base_cfg, case, result):
    """„Unbekannt“ nur dort, wo die fehlenden Daten das Ergebnis tatsächlich entscheiden würden."""
    best = _filled(base_cfg, case, 0.0, 0.0)
    worst = _filled(base_cfg, case, 100.0, 100.0)
    unk = result["status"] == S.STATUS_UNKNOWN
    assert unk.sum() > 50
    assert (best.loc[unk, "status"] == S.STATUS_SUITABLE).all()
    assert (worst.loc[unk, "status"] != S.STATUS_SUITABLE).all()


def test_result_independent_of_input_order(base_cfg, case, result):
    sun, cfc, weekly, _ = case
    rng = np.random.default_rng(1)
    shuffled = run_pipeline_logic(base_cfg, sun.sample(frac=1, random_state=rng), cfc.sample(frac=1, random_state=rng),
                                  weekly.sample(frac=1, random_state=rng))
    pd.testing.assert_frame_equal(result, shuffled)


def test_repeated_run_identical(base_cfg, case, result):
    sun, cfc, weekly, _ = case
    pd.testing.assert_frame_equal(result, run_pipeline_logic(base_cfg, sun, cfc, weekly))
