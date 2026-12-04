"""Web-Export (Phase D): Kodierung der Daten und – falls ein Chromium vorhanden ist – der CSV-Export im Browser."""
import base64
import datetime as dt
import glob
import html
import json
import os
import re
import subprocess

import geopandas as gpd
import numpy as np
import pandas as pd
import pytest
from shapely.geometry import box

from fse import export_web

DAYS = [dt.date(2021, 3, 27), dt.date(2021, 3, 28), dt.date(2021, 10, 31)]   # MEZ, MESZ, MEZ


def _cells():
    rows = []
    for cid, e in [("A", 2600000), ("B", 2625000)]:
        rows.append({"cell_id": cid, "e_min": e, "n_min": 1175000, "ch_area_km2": 625.0, "ch_share": 1.0,
                     "centre_lat": 46.95, "centre_lon": 7.4 + (e - 2600000) / 1e5, "geometry": box(e, 1175000, e + 25000, 1200000)})
    return gpd.GeoDataFrame(rows, crs=2056)


def _daily():
    st = [["geeignet", "ungeeignet_wolken", "ungeeignet_sonne"], ["unbekannt", "ungeeignet_schnee", "geeignet"]]
    rows = []
    for ci, cid in enumerate("AB"):
        for di, d in enumerate(DAYS):
            rows.append({"cell_id": cid, "date": d, "status": st[ci][di], "reason_flags": [0, 4, 1, 24, 2, 0][ci * 3 + di],
                         "n_sun_h": 6, "max_sun_run": 6, "n_ok_h": 3 if st[ci][di] == "geeignet" else 0,
                         "max_ok_run": 3 if st[ci][di] == "geeignet" else 0, "n_unknown_h": 1 if ci == 1 and di == 0 else 0,
                         "cfc_min": np.nan if (ci, di) == (1, 0) else 7.26, "snow_pct_week": np.nan if (ci, di) == (1, 0) else 12.34,
                         "snow_n_obs": 0 if (ci, di) == (1, 0) else 2, "ok_hours_local": ""})
    return pd.DataFrame(rows)


def _hourly(cfg):
    lo, hi = cfg["clouds"]["daytime_hours_utc"]
    rows = []
    for cid in "AB":
        for d in DAYS:
            for h in range(lo, hi):
                elev = 50.0 - abs(h - 11) * 8
                miss = cid == "B" and d == DAYS[0] and h == 11
                cfc = np.nan if miss else float(h)
                sun_ok = elev >= 35
                state = (-1 if miss else (1 if cfc <= 10 else 0)) if sun_ok else 0
                rows.append({"cell_id": cid, "time_utc": pd.Timestamp(d, tz="UTC") + pd.Timedelta(hours=h),
                             "sun_elev_deg": elev, "cfc_mean": cfc, "cfc_missing": miss, "sun_ok": sun_ok, "state": state, "date": d})
    return pd.DataFrame(rows)


def _dec(s, dtype):
    return np.frombuffer(base64.b64decode(s), dtype=dtype)


@pytest.fixture
def payload(cfg):
    return export_web.build_payload(cfg, "unit", _cells(), DAYS, _daily(), _hourly(cfg), None, {})


def test_daily_encoding_roundtrip(payload):
    d = payload["daily"]
    status = _dec(d["status"], np.uint8).reshape(2, 3)
    assert [[export_web.STATUS_CODES[v] for v in row] for row in status] == \
        [["geeignet", "ungeeignet_wolken", "ungeeignet_sonne"], ["unbekannt", "ungeeignet_schnee", "geeignet"]]
    cfc = _dec(d["cfc_min"], "<u2").reshape(2, 3)
    snow = _dec(d["snow_pct"], "<u2").reshape(2, 3)
    assert cfc[1, 0] == export_web.U16_NA and snow[1, 0] == export_web.U16_NA   # fehlend bleibt fehlend, nie 0
    assert cfc[0, 0] == 73 and snow[0, 0] == 123                                 # ×10 gerundet
    assert _dec(d["reason_flags"], np.uint8).reshape(2, 3)[1, 0] == 24


def test_hourly_encoding(payload, cfg):
    lo, hi = cfg["clouds"]["daytime_hours_utc"]
    ns = hi - lo
    h = payload["hourly"]
    cfc = _dec(h["h_cfc"], np.uint8).reshape(2, 3, ns)
    state = _dec(h["h_state"], np.uint8).reshape(2, 3, ns)
    elev = _dec(h["h_elev"], np.int8).reshape(2, 3, ns)
    s11 = 11 - lo
    assert cfc[1, 0, s11] == export_web.U8_NA and state[1, 0, s11] == 3   # CFC fehlt → unbekannt
    assert cfc[0, 0, s11] == 22 and state[0, 0, s11] == 2                 # 11 % → bewölkt
    assert state[0, 0, 10 - lo] == 1                                      # 10 % (Grenze inklusiv) → geeignet
    assert state[0, 0, 0] == 0 and elev[0, 0, s11] == 50                  # Sonne zu tief


def test_utc_offsets_dst():
    assert export_web.utc_offsets(DAYS, "Europe/Zurich") == [1, 2, 1]


def test_incomplete_daily_rejected(cfg):
    with pytest.raises(ValueError):
        export_web.build_payload(cfg, "unit", _cells(), DAYS, _daily().iloc[1:], _hourly(cfg), None, {})


def test_render_html_embeds_everything(payload):
    out = export_web.render_html(payload)
    assert "__DATA__" not in out and "__APP_JS__" not in out and "__LEAFLET_JS__" not in out
    assert "window.FSE_DATA=" in out and "Leaflet 1.9.4" in out
    assert "unpkg.com" not in out   # Leaflet eingebettet, kein CDN nötig
    assert out.count("<script>") == 3


def _chromium():
    cand = [os.environ.get("FSE_CHROME", "")]
    cand += glob.glob(os.path.expanduser("~/AppData/Local/ms-playwright/chromium-*/chrome-win64/chrome.exe"))
    cand += ["/usr/bin/chromium", "/usr/bin/chromium-browser", "/usr/bin/google-chrome"]
    return next((c for c in cand if c and os.path.exists(c)), None)


@pytest.mark.skipif(_chromium() is None, reason="kein Chromium gefunden (FSE_CHROME setzen)")
def test_browser_csv_matches_python(payload, tmp_path):
    page = export_web.render_html(payload)
    probe = """<script>
      const r = {daily: FSE_APP.buildCsv('daily'), heat: FSE_APP.buildCsv('heat')};
      FSE_APP.select('B', '2021-03-27', 'day');
      r.hourly = FSE_APP.buildCsv('hourly');
      document.body.setAttribute('data-probe', JSON.stringify(r));
    </script></body>"""
    f = tmp_path / "app.html"
    f.write_text(page.replace("</body>", probe), encoding="utf-8")
    res = subprocess.run([_chromium(), "--headless=new", "--disable-gpu", f"--user-data-dir={tmp_path / 'prof'}",
                          "--virtual-time-budget=3000", "--dump-dom", f.as_uri()], capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
    m = re.search(r'data-probe="([^"]*)"', res.stdout)
    assert m, res.stderr[-2000:]
    r = json.loads(html.unescape(m.group(1)))
    daily = {(row[0], row[1]): row for row in r["daily"]["rows"]}
    assert len(daily) == 6
    assert daily[("A", "2021-03-27")][2] == "geeignet"
    assert daily[("B", "2021-03-27")][2] == "unbekannt"
    assert daily[("B", "2021-03-27")][8] == "" and daily[("B", "2021-03-27")][9] == ""   # fehlend, nicht 0
    assert daily[("A", "2021-03-28")][9] == "12.3"
    heat = {row[0]: row for row in r["heat"]["rows"]}
    assert heat["A"][1] == 3 and heat["A"][2] == 1 and heat["B"][2] == 1
    hourly = {(row[1], row[2]): row for row in r["hourly"]["rows"]}
    assert {row[0] for row in r["hourly"]["rows"]} == {"B"}
    h27, h28 = hourly[("2021-03-27", "11:00")], hourly[("2021-03-28", "11:00")]
    assert h27[3] == "12:00" and h27[4] == 1                                   # MEZ am 27.03.2021
    assert h28[3] == "13:00" and h28[4] == 2                                   # MESZ ab 28.03.2021
    assert h27[6] == "" and h27[7] == "cfc_missing"                            # fehlend, nicht 0
