/* Flight Suitability Explorer – Leaflet-Anwendung (Phase D).
 * Liest window.FSE_DATA (siehe src/fse/export_web.py). Die Statuslogik wird hier nicht neu berechnet:
 * angezeigt wird das Ergebnis der Python-Pipeline. */
(function () {
  "use strict";
  const D = window.FSE_DATA;
  const C = D.cells;
  const NC = C.id.length, ND = D.dates.length, NS = D.slots_utc.length;

  // ---------- Daten dekodieren ----------
  function bytes(s) {
    const bin = atob(s), u = new Uint8Array(bin.length);
    for (let i = 0; i < bin.length; i++) u[i] = bin.charCodeAt(i);
    return u;
  }
  const u16 = (s) => { const b = bytes(s); return new Uint16Array(b.buffer, 0, b.length / 2); };
  const A = {
    status: bytes(D.daily.status), flags: bytes(D.daily.reason_flags),
    nOk: bytes(D.daily.n_ok_h), maxOk: bytes(D.daily.max_ok_run), nUnk: bytes(D.daily.n_unknown_h),
    maxSun: bytes(D.daily.max_sun_run), cfcMin: u16(D.daily.cfc_min), snow: u16(D.daily.snow_pct),
    snowN: bytes(D.daily.snow_n_obs),
    hCfc: bytes(D.hourly.h_cfc), hElev: new Int8Array(bytes(D.hourly.h_elev).buffer), hState: bytes(D.hourly.h_state),
  };
  const U16NA = 65535, U8NA = 255;

  // ---------- Konstanten ----------
  const STATUS = [
    { label: "geeignet", short: "geeignet", sym: "✓", color: "#008a17" },
    { label: "ungeeignet – Sonnenstand", short: "Sonnenstand", sym: "☼", color: "#f2a600" },
    { label: "ungeeignet – Schnee", short: "Schnee", sym: "❄︎", color: "#ee7fac" },
    { label: "ungeeignet – Bewölkung", short: "Bewölkung", sym: "☁︎", color: "#257de0" },
    { label: "unbekannt (Daten fehlen)", short: "unbekannt", sym: "?", color: "#c2c2c2", hatch: true },
  ];
  const HSTATE = ["Sonne zu tief", "geeignet", "bewölkt", "CFC fehlt"];
  const HSTATE_CLS = ["st-1", "st-0", "st-3", "st-4"];
  // Sequenzielle Rampe (eine Farbe, hell → dunkel)
  const SEQ = ["#cce3fd", "#b6d5f8", "#9dc8f7", "#84b9f3", "#6aabf1", "#519ced", "#338ced",
    "#257de0", "#2370cd", "#1b64be", "#1757ac", "#0f4a96", "#0e3d7e"];
  const MONTHS = ["Januar", "Februar", "März", "April", "Mai", "Juni", "Juli", "August", "September", "Oktober", "November", "Dezember"];
  const MSHORT = ["Jan", "Feb", "Mär", "Apr", "Mai", "Jun", "Jul", "Aug", "Sep", "Okt", "Nov", "Dez"];
  const WD = ["So", "Mo", "Di", "Mi", "Do", "Fr", "Sa"];
  const FLAGS = [[1, "Sonnenhöhe ≥ " + D.meta.thresholds.sun_min_elevation_deg + "° an weniger als " + D.meta.thresholds.min_consecutive_hours + " zusammenhängenden Stunden"],
    [2, "Schneeanteil der Woche > " + D.meta.thresholds.snow_max_pct + " %"],
    [4, "keine " + D.meta.thresholds.min_consecutive_hours + " zusammenhängenden Stunden mit CFC ≤ " + D.meta.thresholds.cfc_max_pct + " %"],
    [8, "CFC-Werte fehlen in möglichen Stunden"], [16, "Schneeanteil der Woche unbekannt (keine gültige Beobachtung)"]];

  const nf = (v, d = 0) => v.toLocaleString("de-CH", { minimumFractionDigits: d, maximumFractionDigits: d });
  const pct = (a, b, d = 1) => (b > 0 ? nf(100 * a / b, d) + " %" : "–");

  // Datumsindizes
  const dY = new Int16Array(ND), dM = new Int8Array(ND), dDoS = new Int16Array(ND);
  D.dates.forEach((s, i) => {
    dY[i] = +s.slice(0, 4); dM[i] = +s.slice(5, 7);
    const d = new Date(Date.UTC(dY[i], dM[i] - 1, +s.slice(8, 10)));
    dDoS[i] = Math.round((d - Date.UTC(dY[i], 2, 1)) / 864e5);   // Tag seit 1. März
  });
  const YEARS = [...new Set(dY)].sort(), MONTHS_IN = [...new Set(dM)].sort((a, b) => a - b);
  const SEASON_LEN = Math.max(...dDoS) + 1;
  const PERIOD = YEARS.length > 1 ? YEARS[0] + "–" + YEARS[YEARS.length - 1] : String(YEARS[0]);
  const dateObj = (i) => new Date(Date.UTC(dY[i], dM[i] - 1, +D.dates[i].slice(8, 10)));
  const fmtDate = (i) => { const d = dateObj(i); return WD[d.getUTCDay()] + " " + D.dates[i].slice(8, 10) + "." + D.dates[i].slice(5, 7) + "." + dY[i]; };
  const isoWeek = (i) => {
    const d = dateObj(i), day = (d.getUTCDay() + 6) % 7;
    d.setUTCDate(d.getUTCDate() - day + 3);
    const y = d.getUTCFullYear(), first = new Date(Date.UTC(y, 0, 4));
    return [y, 1 + Math.round(((d - first) / 864e5 - 3 + ((first.getUTCDay() + 6) % 7)) / 7)];
  };

  // ---------- Zustand (auch in der URL, damit Links teilbar sind) ----------
  const st = { mode: "heat", year: 0, month: 0, di: 0, cell: -1, base: "grau", labels: true };
  (function initDate() {   // Standard: Tag mit den meisten geeigneten Zellen
    let best = 0, bi = 0;
    for (let d = 0; d < ND; d++) { let n = 0; for (let c = 0; c < NC; c++) if (A.status[c * ND + d] === 0) n++; if (n > best) { best = n; bi = d; } }
    st.di = bi;
  })();
  function readHash() {
    const p = new URLSearchParams(location.hash.slice(1));
    if (p.get("m") === "day") st.mode = "day";
    if (p.get("y")) st.year = +p.get("y") || 0;
    if (p.get("mo")) st.month = +p.get("mo") || 0;
    if (p.get("d")) { const i = D.dates.indexOf(p.get("d")); if (i >= 0) st.di = i; }
    if (p.get("c")) { const i = C.id.indexOf(p.get("c")); if (i >= 0) st.cell = i; }
  }
  function writeHash() {
    const p = new URLSearchParams();
    p.set("m", st.mode); if (st.year) p.set("y", st.year); if (st.month) p.set("mo", st.month);
    p.set("d", D.dates[st.di]); if (st.cell >= 0) p.set("c", C.id[st.cell]);
    history.replaceState(null, "", "#" + p.toString());
  }
  const inFilter = (d) => (!st.year || dY[d] === st.year) && (!st.month || dM[d] === st.month);
  const filterText = () => (st.year ? st.year : PERIOD) + (st.month ? ", " + MONTHS[st.month - 1] : ", ganze Saison");

  // ---------- Aggregation ----------
  function counts(cells, pred) {   // [n0..n4, total]
    const out = [0, 0, 0, 0, 0, 0];
    for (const c of cells) {
      const base = c * ND;
      for (let d = 0; d < ND; d++) if (pred(d)) { out[A.status[base + d]]++; out[5]++; }
    }
    return out;
  }
  const allCells = [...Array(NC).keys()];
  const selCells = () => (st.cell >= 0 ? [st.cell] : allCells);

  // ---------- Tooltip ----------
  const tip = document.getElementById("tip");
  function showTip(ev, html) {
    tip.innerHTML = html; tip.hidden = false;
    const r = tip.getBoundingClientRect();
    let x = ev.clientX + 14, y = ev.clientY + 14;
    if (x + r.width > innerWidth - 8) x = ev.clientX - r.width - 14;
    if (y + r.height > innerHeight - 8) y = ev.clientY - r.height - 14;
    tip.style.left = x + "px"; tip.style.top = y + "px";
  }
  const hideTip = () => { tip.hidden = true; };
  function bindTip(el, fn) {
    el.addEventListener("mousemove", (e) => showTip(e, fn()));
    el.addEventListener("mouseleave", hideTip);
  }

  // ---------- Karte ----------
  const map = L.map("map", { zoomSnap: 0.25, minZoom: 7, maxZoom: 14, preferCanvas: false });
  const BASES = {
    grau: "ch.swisstopo.pixelkarte-grau", farbe: "ch.swisstopo.pixelkarte-farbe", bild: "ch.swisstopo.swissimage",
  };
  let baseLayer = null;
  function setBase(key) {
    if (baseLayer) map.removeLayer(baseLayer);
    baseLayer = L.tileLayer("https://wmts.geo.admin.ch/1.0.0/" + BASES[key] + "/default/current/3857/{z}/{x}/{y}.jpeg", {
      maxZoom: 19, attribution: '© <a href="https://www.swisstopo.admin.ch/" target="_blank" rel="noopener">swisstopo</a>',
    }).addTo(map);
    baseLayer.bringToBack();
  }
  const renderer = L.svg({ padding: 0.5 });
  const layers = new Array(NC);
  const gj = L.geoJSON(D.geojson, {
    renderer,
    style: () => ({ weight: 1.5, color: "#ffffff", opacity: 1, fillOpacity: 0.75 }),
    onEachFeature: (f, layer) => {
      const i = f.properties.i;
      layers[i] = layer;
      layer.bindTooltip(() => cellTip(i), { sticky: true, direction: "top", opacity: 1 });
      layer.on("click", () => { st.cell = st.cell === i ? -1 : i; update(); });
    },
  }).addTo(map);
  map.fitBounds(gj.getBounds(), { padding: [10, 10] });
  map.setMaxBounds(gj.getBounds().pad(0.6));
  // Schraffur für „unbekannt“ (zweiter Kanal neben der Farbe)
  (function addHatch() {
    const svg = renderer._container, ns = "http://www.w3.org/2000/svg";
    const defs = document.createElementNS(ns, "defs");
    defs.innerHTML = '<pattern id="hatch" patternUnits="userSpaceOnUse" width="6" height="6" patternTransform="rotate(45)">' +
      '<rect width="6" height="6" fill="#c2c2c2"/><line x1="0" y1="0" x2="0" y2="6" stroke="#8a8a8a" stroke-width="2"/></pattern>';
    svg.insertBefore(defs, svg.firstChild);
  })();
  const labelLayer = L.layerGroup().addTo(map);
  const labelMarkers = C.id.map((_, i) => L.marker([C.label_lat[i], C.label_lon[i]], {
    interactive: false, keyboard: false,
    icon: L.divIcon({ className: "cell-label", html: "", iconSize: [40, 14], iconAnchor: [20, 7] }),
  }));
  map.on("zoomend", drawLabels);

  // Legende
  const legendCtl = L.control({ position: "bottomright" });
  legendCtl.onAdd = () => { const d = L.DomUtil.create("div", "map-legend"); d.id = "map-legend"; return d; };
  legendCtl.addTo(map);

  let heat = null;   // {share[], n[], g[], u[], max}
  function computeHeat() {
    const share = new Float64Array(NC), n = new Int32Array(NC), g = new Int32Array(NC), u = new Int32Array(NC);
    let mx = 0;
    for (let c = 0; c < NC; c++) {
      const k = counts([c], inFilter);
      n[c] = k[5]; g[c] = k[0]; u[c] = k[4]; share[c] = k[5] ? k[0] / k[5] : NaN;
      if (share[c] > mx) mx = share[c];
    }
    const max = Math.max(0.05, Math.ceil(mx * 20) / 20);   // auf 5 % aufrunden
    heat = { share, n, g, u, max };
  }
  const seqColor = (v, max) => SEQ[Math.max(0, Math.min(SEQ.length - 1, Math.round((v / max) * (SEQ.length - 1))))];

  function styleMap() {
    for (let i = 0; i < NC; i++) {
      let fill;
      if (st.mode === "heat") fill = isNaN(heat.share[i]) ? "url(#hatch)" : seqColor(heat.share[i], heat.max);
      else { const s = A.status[i * ND + st.di]; fill = STATUS[s].hatch ? "url(#hatch)" : STATUS[s].color; }
      const sel = i === st.cell;
      layers[i].setStyle({ fillColor: fill, fillOpacity: st.mode === "heat" ? 0.78 : 0.82,
        color: sel ? "#191919" : "#ffffff", weight: sel ? 3 : 1.5 });
      if (sel) layers[i].bringToFront();
    }
    drawLegend();
    drawLabels();
  }
  function drawLabels() {
    labelLayer.clearLayers();
    if (!st.labels || map.getZoom() < 7.75) return;
    for (let i = 0; i < NC; i++) {
      if (C.ch_share[i] < 0.08) continue;   // sehr kleine Randzellen ohne Beschriftung
      const txt = st.mode === "heat"
        ? (isNaN(heat.share[i]) ? "–" : nf(100 * heat.share[i]))
        : STATUS[A.status[i * ND + st.di]].sym;
      labelMarkers[i].setIcon(L.divIcon({ className: "cell-label", html: txt, iconSize: [40, 14], iconAnchor: [20, 7] }));
      labelLayer.addLayer(labelMarkers[i]);
    }
  }
  function drawLegend() {
    const el = document.getElementById("map-legend");
    if (st.mode === "heat") {
      const grad = "linear-gradient(90deg," + SEQ.join(",") + ")";
      el.innerHTML = '<div class="ttl">Anteil geeigneter Tage</div><div class="sub">' + filterText() + "</div>" +
        '<div class="ramp" style="background:' + grad + '"></div>' +
        '<div class="ramp-ticks"><span>0 %</span><span>' + nf(50 * heat.max) + " %</span><span>" + nf(100 * heat.max) + " %</span></div>" +
        (st.labels ? '<div class="sub">Zahlen in den Zellen: Anteil in %</div>' : "");
    } else {
      const k = [0, 0, 0, 0, 0];
      for (let c = 0; c < NC; c++) k[A.status[c * ND + st.di]]++;
      el.innerHTML = '<div class="ttl">' + fmtDate(st.di) + "</div>" + STATUS.map((s, i) =>
        '<div class="it"><span class="sw st-' + i + '"></span>' + s.sym + " " + s.label + " <span class=\"sub\">(" + k[i] + ")</span></div>").join("");
    }
  }
  function cellTip(i) {
    const id = "<b>" + C.id[i] + "</b>";
    if (st.mode === "heat") {
      return id + "<br>geeignet: " + nf(heat.g[i]) + " von " + nf(heat.n[i]) + " Tagen (" + pct(heat.g[i], heat.n[i]) + ")" +
        "<br>unbekannt: " + nf(heat.u[i]) + " Tage<br><span class=\"sub\">" + filterText() + "</span>";
    }
    const s = A.status[i * ND + st.di];
    const hrs = okHoursText(i, st.di);
    return id + "<br>" + STATUS[s].sym + " " + STATUS[s].label + (hrs ? "<br>geeignete Stunden: " + hrs : "") +
      "<br><span class=\"sub\">" + fmtDate(st.di) + "</span>";
  }

  // ---------- Stunden ----------
  const hIdx = (c, d, s) => (c * ND + d) * NS + s;
  const localHour = (d, s) => D.slots_utc[s] + D.utc_offset[d];
  const tzName = (d) => (D.utc_offset[d] === 2 ? "MESZ" : "MEZ");
  function okHoursText(c, d) {   // zusammenhängende geeignete Stunden als „10–13 Uhr“
    const runs = []; let start = -1;
    for (let s = 0; s <= NS; s++) {
      const ok = s < NS && A.hState[hIdx(c, d, s)] === 1;
      if (ok && start < 0) start = s;
      if (!ok && start >= 0) { runs.push(localHour(d, start) + "–" + (localHour(d, s - 1) + 1)); start = -1; }
    }
    return runs.length ? runs.join(", ") + " Uhr " + tzName(d) : "";
  }

  // ---------- Panel ----------
  function drawPanel() {
    const c = st.cell;
    document.getElementById("sel-clear").hidden = c < 0;
    document.getElementById("sel-title").textContent = c < 0 ? "Schweiz gesamt" : "Rasterzelle " + C.id[c];
    document.getElementById("sel-sub").textContent = c < 0
      ? NC + " Rasterzellen à 25 × 25 km (LV95) · Statistik über alle Zelltage"
      : "LV95 E " + nf(C.e_min[c] / 1000) + "–" + nf(C.e_min[c] / 1000 + 25) + " km, N " + nf(C.n_min[c] / 1000) + "–" +
        nf(C.n_min[c] / 1000 + 25) + " km · CH-Fläche " + nf(C.ch_km2[c], 1) + " km² (" + nf(100 * C.ch_share[c]) +
        " %) · Gletscher " + nf(100 * C.glacier_share[c], 1) + " %";
    const k = counts(selCells(), inFilter);
    const tiles = c < 0
      ? [[pct(k[0], k[5]), "Zelltage geeignet"], [nf(k[0] / NC, 1), "Ø geeignete Tage pro Zelle"], [pct(k[4], k[5]), "Zelltage unbekannt"]]
      : [[nf(k[0]), "geeignete Tage"], [pct(k[0], k[5]), "Anteil geeignet"], [nf(k[4]), "Tage unbekannt"]];
    document.getElementById("tiles").innerHTML = tiles.map((t) =>
      '<div class="tile"><div class="v">' + t[0] + '</div><div class="k">' + t[1] + "</div></div>").join("") +
      '<div class="sub" style="grid-column:1/-1">' + filterText() + " · " + nf(c < 0 ? k[5] / NC : k[5]) + " Saisontage</div>";
    drawDay();
    drawYearChart();
    drawMonthChart();
  }

  function drawDay() {
    const d = st.di, c = st.cell;
    const [wy, ww] = isoWeek(d);
    document.getElementById("day-title").textContent = "Tagesdetail " + fmtDate(d) + " (" + tzName(d) + ")";
    const body = document.getElementById("day-body");
    if (c < 0) {
      const k = [0, 0, 0, 0, 0];
      for (let i = 0; i < NC; i++) k[A.status[i * ND + d]]++;
      body.innerHTML = '<dl class="facts">' + STATUS.map((s, i) => "<dt>" + chip(i) + "</dt><dd>" + k[i] + " Zellen</dd>").join("") +
        '</dl><p class="sub">Eine Zelle auf der Karte anklicken, um Stundenwerte, Schnee und Begründung zu sehen.</p>';
      return;
    }
    const j = c * ND + d, s = A.status[j], fl = A.flags[j];
    const reasons = FLAGS.filter((f) => fl & f[0]).map((f) => "<li>" + f[1] + "</li>").join("");
    const snow = A.snow[j] === U16NA ? "unbekannt" : nf(A.snow[j] / 10, 1) + " %";
    const facts = [
      ["Geeignete Stunden", okHoursText(c, d) || "keine"],
      ["Längste geeignete Folge", A.maxOk[j] + " h (nötig: " + D.meta.thresholds.min_consecutive_hours + " h)"],
      ["Stunden mit Sonne ≥ " + D.meta.thresholds.sun_min_elevation_deg + "°", "längste Folge " + A.maxSun[j] + " h"],
      ["Kleinstes CFC (Sonne ok)", A.cfcMin[j] === U16NA ? "–" : nf(A.cfcMin[j] / 10, 1) + " %"],
      ["Unbekannte Stunden", String(A.nUnk[j])],
      ["Schnee KW " + ww + "/" + wy, snow + " (" + A.snowN[j] + " gültige Beobachtungen)"],
    ];
    let rows = "";
    for (let t = 0; t < NS; t++) {
      const h = hIdx(c, d, t), el = A.hElev[h];
      if (el < 0) continue;   // nur Stunden mit Sonne über dem Horizont
      const cf = A.hCfc[h], hs = A.hState[h], lh = localHour(d, t);
      rows += '<tr class="' + (hs === 1 ? "run" : "") + '"><td>' + String(lh).padStart(2, "0") + "–" + String(lh + 1).padStart(2, "0") +
        '</td><td class="num">' + el + '°</td><td class="num">' + (cf === U8NA ? "fehlt" : nf(cf / 2, 1) + " %") +
        '</td><td><span class="chip"><span class="sw ' + HSTATE_CLS[hs] + '"></span>' + HSTATE[hs] + "</span></td></tr>";
    }
    body.innerHTML = '<div class="daystatus">' + chip(s, true) + "</div>" +
      (reasons ? '<ul class="sub" style="margin:0 0 8px;padding-left:18px">' + reasons + "</ul>" : "") +
      '<dl class="facts">' + facts.map((f) => "<dt>" + f[0] + "</dt><dd>" + f[1] + "</dd>").join("") + "</dl>" +
      '<table class="t"><thead><tr><th>Stunde (' + tzName(d) + ')</th><th class="num">Sonnenhöhe</th><th class="num">CFC</th><th>Zustand</th></tr></thead><tbody>' +
      rows + "</tbody></table>" +
      '<p class="sub">CFC: flächengewichtetes Zellmittel der Stunde (Mittel der Scans hh:00–hh:45 UTC); Sonnenhöhe zur Stundenmitte am Zellzentrum.</p>';
  }
  function chip(i, long) {
    return '<span class="chip"><span class="sw st-' + i + '"></span>' + STATUS[i].sym + " " + (long ? STATUS[i].label : STATUS[i].short) + "</span>";
  }

  // ---------- Diagramme: gestapelte 100-%-Balken ----------
  const SVGNS = "http://www.w3.org/2000/svg";
  function svgEl(tag, attrs, parent) {
    const e = document.createElementNS(SVGNS, tag);
    for (const k in attrs) e.setAttribute(k, attrs[k]);
    if (parent) parent.appendChild(e);
    return e;
  }
  function stackedRows(container, rows, unit) {
    container.innerHTML = "";
    const W = Math.max(280, container.clientWidth || 380), LW = 64, RW = 58, RH = 18, GAP = 8;
    const H = rows.length * (RH + GAP);
    const svg = svgEl("svg", { width: W, height: H, viewBox: "0 0 " + W + " " + H, role: "img" }, container);
    const bw = W - LW - RW;
    rows.forEach((r, ri) => {
      const y = ri * (RH + GAP);
      const lab = svgEl("text", { x: LW - 8, y: y + RH / 2 + 4, "text-anchor": "end", class: r.sel ? "strong" : "" }, svg);
      lab.textContent = r.label;
      const tot = r.k[5];
      let x = LW;
      for (let s = 0; s < 5; s++) {
        if (!tot || !r.k[s]) continue;
        const w = (r.k[s] / tot) * bw;
        const seg = svgEl("rect", { x: x, y: y, width: Math.max(0.5, w - 2), height: RH, rx: 2,
          fill: STATUS[s].hatch ? "url(#hatch-c)" : STATUS[s].color }, svg);
        bindTip(seg, () => "<b>" + r.label + "</b> · " + STATUS[s].label + "<br>" + nf(r.k[s]) + " " + unit + " (" + pct(r.k[s], tot) + ")");
        x += w;
      }
      if (r.sel) svgEl("rect", { x: LW - 2, y: y - 2, width: bw + 2, height: RH + 4, rx: 3, class: "sel-outline" }, svg);
      const v = svgEl("text", { x: W - RW + 6, y: y + RH / 2 + 4, class: "strong" }, svg);
      v.textContent = tot ? pct(r.k[0], tot) : "–";
    });
    addHatchDefs(svg);
  }
  function addHatchDefs(svg) {
    const defs = svgEl("defs", {}, null);
    defs.innerHTML = '<pattern id="hatch-c" patternUnits="userSpaceOnUse" width="6" height="6" patternTransform="rotate(45)">' +
      '<rect width="6" height="6" fill="#c2c2c2"/><line x1="0" y1="0" x2="0" y2="6" stroke="#8a8a8a" stroke-width="2"/></pattern>';
    svg.insertBefore(defs, svg.firstChild);
  }
  function statTable(el, rows, head) {
    el.innerHTML = '<table class="t"><thead><tr><th>' + head + "</th>" + STATUS.map((s) => '<th class="num">' + s.short + "</th>").join("") +
      '<th class="num">Total</th><th class="num">geeignet %</th></tr></thead><tbody>' +
      rows.map((r) => "<tr><td>" + r.label + "</td>" + r.k.slice(0, 5).map((v) => '<td class="num">' + nf(v) + "</td>").join("") +
        '<td class="num">' + nf(r.k[5]) + '</td><td class="num">' + pct(r.k[0], r.k[5]) + "</td></tr>").join("") + "</tbody></table>";
  }
  const unitText = () => (st.cell < 0 ? "Zelltage" : "Tage");
  function drawYearChart() {
    const rows = YEARS.map((y) => ({ label: String(y), sel: st.year === y,
      k: counts(selCells(), (d) => dY[d] === y && (!st.month || dM[d] === st.month)) }));
    document.getElementById("year-sub").textContent = "· " + (st.month ? MONTHS[st.month - 1] : "ganze Saison") + " · Wert rechts: Anteil geeignet";
    stackedRows(document.getElementById("chart-year"), rows, unitText());
    statTable(document.getElementById("table-year"), rows, "Jahr");
  }
  function drawMonthChart() {
    const rows = MONTHS_IN.map((m) => ({ label: MSHORT[m - 1], sel: st.month === m,
      k: counts(selCells(), (d) => dM[d] === m && (!st.year || dY[d] === st.year)) }));
    document.getElementById("month-sub").textContent = "· " + (st.year || PERIOD);
    stackedRows(document.getElementById("chart-month"), rows, unitText());
    statTable(document.getElementById("table-month"), rows.map((r, i) => ({ ...r, label: MONTHS[MONTHS_IN[i] - 1] })), "Monat");
  }

  // ---------- Saisonkalender ----------
  let dailyShare = null;   // Anteil geeigneter Zellen pro Tag (Schweiz gesamt)
  function computeDailyShare() {
    dailyShare = new Float64Array(ND);
    const unk = new Int32Array(ND), ok = new Int32Array(ND);
    for (let d = 0; d < ND; d++) {
      for (let c = 0; c < NC; c++) { const s = A.status[c * ND + d]; if (s === 0) ok[d]++; else if (s === 4) unk[d]++; }
      dailyShare[d] = ok[d] / NC;
    }
    dailyShare.ok = ok; dailyShare.unk = unk;
  }
  function drawCalendar() {
    const el = document.getElementById("calendar");
    el.innerHTML = "";
    const c = st.cell;
    document.getElementById("cal-sub").textContent = "· " + (c < 0 ? "Schweiz gesamt: Anteil geeigneter Zellen pro Tag" : "Zelle " + C.id[c] + ": Status pro Tag") +
      " · Klick auf einen Tag öffnet die Tageskarte";
    const leg = document.getElementById("legend-cal");
    leg.innerHTML = c < 0
      ? '<span class="it">0 %</span><span class="it"><span class="ramp" style="width:160px;margin:0;background:linear-gradient(90deg,' + SEQ.join(",") + ')"></span></span><span class="it">100 % der Zellen geeignet</span>'
      : STATUS.map((s, i) => '<span class="it"><span class="sw st-' + i + '"></span>' + s.label + "</span>").join("");
    const LW = 44, TOP = 18, RH = 18, GAP = 6;
    const avail = Math.max(600, el.clientWidth - LW - 8);
    const cw = Math.max(3, Math.floor(avail / SEASON_LEN));
    const W = LW + cw * SEASON_LEN + 4, H = TOP + YEARS.length * (RH + GAP);
    const svg = svgEl("svg", { width: W, height: H, role: "img", "aria-label": "Saisonkalender" }, el);
    addHatchDefs(svg);
    // Monatsbeschriftung (Lage des Monatsersten im Jahr 2021 – Saisonlänge ist jedes Jahr gleich)
    MONTHS_IN.forEach((m) => {
      const dos = Math.round((Date.UTC(2021, m - 1, 1) - Date.UTC(2021, 2, 1)) / 864e5);
      const t = svgEl("text", { x: LW + dos * cw + 2, y: 12, class: st.month === m ? "strong" : "" }, svg);
      t.textContent = MSHORT[m - 1];
      svgEl("line", { x1: LW + dos * cw, x2: LW + dos * cw, y1: 14, y2: H, stroke: "#e7e7e7" }, svg);
    });
    YEARS.forEach((y, yi) => {
      const t = svgEl("text", { x: LW - 8, y: TOP + yi * (RH + GAP) + RH / 2 + 4, "text-anchor": "end", class: st.year === y ? "strong" : "" }, svg);
      t.textContent = y;
    });
    const g = svgEl("g", {}, svg);
    for (let d = 0; d < ND; d++) {
      const yi = YEARS.indexOf(dY[d]);
      const x = LW + dDoS[d] * cw, y = TOP + yi * (RH + GAP);
      let fill;
      if (c < 0) fill = seqColor(dailyShare[d], 1);
      else { const s = A.status[c * ND + d]; fill = STATUS[s].hatch ? "url(#hatch-c)" : STATUS[s].color; }
      const r = svgEl("rect", { x: x, y: y, width: Math.max(1, cw - (cw > 3 ? 1 : 0)), height: RH, fill: fill, class: "day",
        opacity: inFilter(d) ? 1 : 0.22 }, g);
      r.dataset.d = d;
    }
    const sx = LW + dDoS[st.di] * cw, sy = TOP + YEARS.indexOf(dY[st.di]) * (RH + GAP);
    svgEl("rect", { x: sx - 1.5, y: sy - 2, width: cw + 2, height: RH + 4, class: "sel-outline", rx: 1 }, svg);
    g.addEventListener("mousemove", (e) => {
      const d = e.target.dataset && e.target.dataset.d;
      if (d === undefined) return hideTip();
      const i = +d;
      const html = c < 0
        ? "<b>" + fmtDate(i) + "</b><br>" + dailyShare.ok[i] + " von " + NC + " Zellen geeignet (" + pct(dailyShare.ok[i], NC) + ")<br>" + dailyShare.unk[i] + " Zellen unbekannt"
        : "<b>" + fmtDate(i) + "</b><br>" + chip(A.status[c * ND + i], true) + (okHoursText(c, i) ? "<br>" + okHoursText(c, i) : "");
      showTip(e, html);
    });
    g.addEventListener("mouseleave", hideTip);
    g.addEventListener("click", (e) => {
      const d = e.target.dataset && e.target.dataset.d;
      if (d === undefined) return;
      st.di = +d; st.mode = "day"; update();
    });
  }

  // ---------- CSV-Export ----------
  function csvDownload(name, header, rows) {
    const esc = (v) => { const s = v === null || v === undefined ? "" : String(v); return /[",\n;]/.test(s) ? '"' + s.replace(/"/g, '""') + '"' : s; };
    const txt = "﻿" + [header, ...rows].map((r) => r.map(esc).join(",")).join("\r\n") + "\r\n";
    const url = URL.createObjectURL(new Blob([txt], { type: "text/csv;charset=utf-8" }));
    const a = document.createElement("a");
    a.href = url; a.download = name; document.body.appendChild(a); a.click(); a.remove();
    setTimeout(() => URL.revokeObjectURL(url), 2000);
  }
  const KEYS = D.meta.statuses;
  const out = (name, header, rows) => ({ name, header, rows });
  function exportCsv() {
    const r = buildCsv(document.getElementById("x-kind").value);
    csvDownload(r.name, r.header, r.rows);
  }
  function buildCsv(kind) {   // → {name, header, rows}
    const sel = st.cell >= 0 ? C.id[st.cell] : "CH";
    const per = (st.year || PERIOD.replace("–", "-")) + (st.month ? "-" + String(st.month).padStart(2, "0") : "");
    const okHoursList = (c, d) => { const o = []; for (let s = 0; s < NS; s++) if (A.hState[hIdx(c, d, s)] === 1) o.push(localHour(d, s)); return o.join(" "); };
    if (kind === "daily") {
      const rows = [];
      for (const c of selCells()) for (let d = 0; d < ND; d++) {
        if (!inFilter(d)) continue;
        const j = c * ND + d;
        rows.push([C.id[c], D.dates[d], KEYS[A.status[j]], A.flags[j], A.nOk[j], A.maxOk[j], A.nUnk[j], A.maxSun[j],
          A.cfcMin[j] === U16NA ? "" : (A.cfcMin[j] / 10).toFixed(1), A.snow[j] === U16NA ? "" : (A.snow[j] / 10).toFixed(1),
          A.snowN[j], okHoursList(c, d)]);
      }
      return out("fse_tagesstatus_" + sel + "_" + per + ".csv",
        ["cell_id", "date", "status", "reason_flags", "n_ok_h", "max_ok_run", "n_unknown_h", "max_sun_run", "cfc_min_pct",
          "snow_pct_week", "snow_n_obs", "ok_hours_local"], rows);
    } else if (kind === "heat") {
      const rows = allCells.map((c) => {
        const k = counts([c], inFilter);
        return [C.id[c], k[5], k[0], k[1], k[2], k[3], k[4], k[5] ? (100 * k[0] / k[5]).toFixed(2) : "", C.ch_km2[c],
          (100 * C.glacier_share[c]).toFixed(2), C.lat[c], C.lon[c]];
      });
      return out("fse_heatmap_" + per + ".csv", ["cell_id", "days", ...KEYS.map((k) => "n_" + k), "share_geeignet_pct",
        "ch_area_km2", "glacier_share_pct", "centre_lat", "centre_lon"], rows);
    } else {
      // Stundenwerte: gewählte Zelle im gefilterten Zeitraum, ohne Zellwahl nur der gewählte Tag (alle Zellen)
      const rows = [];
      const cellsX = st.cell >= 0 ? [st.cell] : allCells;
      for (const c of cellsX) for (let d = 0; d < ND; d++) {
        if (st.cell >= 0 ? !inFilter(d) : d !== st.di) continue;
        for (let s = 0; s < NS; s++) {
          const h = hIdx(c, d, s), cf = A.hCfc[h];
          rows.push([C.id[c], D.dates[d], String(D.slots_utc[s]).padStart(2, "0") + ":00", String(localHour(d, s)).padStart(2, "0") + ":00",
            D.utc_offset[d], A.hElev[h], cf === U8NA ? "" : (cf / 2).toFixed(1), ["sun_low", "ok", "cloudy", "cfc_missing"][A.hState[h]]]);
        }
      }
      return out("fse_stunden_" + sel + "_" + (st.cell >= 0 ? per : D.dates[st.di]) + ".csv",
        ["cell_id", "date_local", "slot_utc", "slot_local", "utc_offset_h", "sun_elev_deg", "cfc_pct", "state"], rows);
    }
  }

  // ---------- Steuerung ----------
  const $ = (id) => document.getElementById(id);
  $("f-year").innerHTML = '<option value="0">alle</option>' + YEARS.map((y) => '<option value="' + y + '">' + y + "</option>").join("");
  $("f-month").innerHTML = '<option value="0">alle</option>' + MONTHS_IN.map((m) => '<option value="' + m + '">' + MONTHS[m - 1] + "</option>").join("");
  $("f-date").min = D.dates[0]; $("f-date").max = D.dates[ND - 1];
  $("mode-heat").onclick = () => { st.mode = "heat"; update(); };
  $("mode-day").onclick = () => { st.mode = "day"; update(); };
  $("f-year").onchange = (e) => { st.year = +e.target.value; snapDateToFilter(); update(); };
  $("f-month").onchange = (e) => { st.month = +e.target.value; snapDateToFilter(); update(); };
  $("f-date").onchange = (e) => {
    const v = e.target.value; if (!v) return;
    let i = D.dates.findIndex((s) => s >= v);   // ausserhalb der Saison: nächster Saisontag
    if (i < 0) i = ND - 1;
    st.di = i; st.mode = "day"; update();
  };
  $("d-prev").onclick = () => { if (st.di > 0) { st.di--; st.mode = "day"; update(); } };
  $("d-next").onclick = () => { if (st.di < ND - 1) { st.di++; st.mode = "day"; update(); } };
  $("f-base").onchange = (e) => { st.base = e.target.value; setBase(st.base); };
  $("f-labels").onchange = (e) => { st.labels = e.target.checked; drawLegend(); drawLabels(); };
  $("sel-clear").onclick = () => { st.cell = -1; update(); };
  $("x-go").onclick = exportCsv;
  function snapDateToFilter() {   // Datum in den gewählten Zeitraum legen, falls es ausserhalb liegt
    if (inFilter(st.di)) return;
    const i = D.dates.findIndex((_, d) => inFilter(d));
    if (i >= 0) st.di = i;
  }

  $("legend-status").innerHTML = STATUS.map((s, i) => '<span class="it"><span class="sw st-' + i + '"></span>' + s.label + "</span>").join("");
  const T = D.meta.thresholds;
  $("subtitle").textContent = "Eignung der 25-km-Rasterzellen für Luftbildflüge, Saison 1. März – 31. Oktober, " + PERIOD;
  $("foot").innerHTML =
    "<b>Regel:</b> Ein Tag ist geeignet, wenn mindestens " + T.min_consecutive_hours + " zusammenhängende Stunden CFC ≤ " + T.cfc_max_pct +
    " % (flächengewichtetes Zellmittel) und Sonnenhöhe ≥ " + T.sun_min_elevation_deg + "° (Zellzentrum) aufweisen und der Schneeanteil der ISO-Woche ≤ " +
    T.snow_max_pct + " % ist (SCL-Klasse 11, Mittel der gültigen Beobachtungen, Mindestabdeckung " + Math.round(100 * T.min_scl_coverage) + " %" +
    (D.meta.glaciers_excluded ? "; Gletscherflächen ausgenommen: " + D.meta.glacier_source : "") + "). Fehlende Daten ergeben „unbekannt“, nie „geeignet“. " +
    "Tage = lokaler Kalendertag (Europe/Zurich, MEZ/MESZ).<br>" +
    "<b>Quellen:</b> MeteoSchweiz CLOUDS CFC (Source: MeteoSwiss); swisstopo swissEO S2-SR v200 (enthält modifizierte Copernicus-Sentinel-Daten), " +
    "swissBOUNDARIES3D, swissTLM3D; Hintergrundkarte © swisstopo. Erstellt " + D.meta.created.replace("T", " ") + " · Config-Hash " + D.meta.config_hash + ".";

  function update() {
    $("mode-heat").classList.toggle("on", st.mode === "heat");
    $("mode-day").classList.toggle("on", st.mode === "day");
    $("f-year").value = String(st.year); $("f-month").value = String(st.month); $("f-date").value = D.dates[st.di];
    $("maphint").textContent = st.mode === "heat"
      ? "Heatmap: Anteil geeigneter Tage pro Zelle (" + filterText() + "). Zelle anklicken für Details."
      : "Tageskarte " + fmtDate(st.di) + ". Zelle anklicken für Stundenwerte; ◀ ▶ blättert durch die Saisontage.";
    computeHeat();
    styleMap();
    drawPanel();
    drawCalendar();
    writeHash();
  }

  // Schnittstelle für automatisierte Tests (tests/test_web.py) und eigene Auswertungen im Browser
  window.FSE_APP = {
    state: st, update: update, buildCsv: buildCsv,
    select: (cellId, date, mode) => {
      st.cell = cellId ? C.id.indexOf(cellId) : -1;
      if (date) st.di = D.dates.indexOf(date);
      if (mode) st.mode = mode;
      update();
    },
  };

  readHash();
  setBase(st.base);
  computeDailyShare();
  update();
  let rt = null;
  addEventListener("resize", () => { clearTimeout(rt); rt = setTimeout(() => { drawPanel(); drawCalendar(); }, 150); });
})();
