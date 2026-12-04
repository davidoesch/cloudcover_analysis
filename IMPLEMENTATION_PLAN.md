# Technischer Implementierungsplan (Phase B)

Grundlage sind `PRD.md` und die geprüften Befunde in `DATA_AVAILABILITY.md`.
Dieser Plan ist noch nicht umgesetzt. Die Implementierung beginnt erst nach Freigabe.

---

## 1. Grundprinzipien

1. **Teure Schritte speichern nur Rohgrössen, keine Schwellenwerte.**
   - Die CFC-Verarbeitung speichert den flächengewichteten Zellmittelwert pro Stunde.
   - Die SCL-Verarbeitung speichert Klassenzählungen pro Zelle und Datum.
   - Die Schwellenwerte (10 % CFC, 5 % Schnee, 35° Sonnenhöhe, 3 h, 70 % Abdeckung) werden erst im billigen Kombinationsschritt angewendet. Eine geänderte Schwelle erfordert so keinen neuen Download.
2. **Dreiwertige Logik:** geeignet, ungeeignet, unbekannt. Fehlende Daten werden nie als „wolkenfrei“ oder „schneefrei“ interpretiert.
3. **Fortsetzbar:** Jede Verarbeitungseinheit (ein CFC-Monat, ein S2-Datum) schreibt eine eigene Parquet-Teildatei atomar (zuerst `tmp`, dann `rename`). Ein erneuter Lauf überspringt vorhandene Teile.
4. **Reproduzierbar:**
   - Ein Manifest hält fest, welche Quelle mit welcher STAC-`file:checksum` verarbeitet wurde.
   - Es enthält ausserdem den Hash der Konfiguration und die Versionen aller Bibliotheken.
5. **Einfache Skripte, wenige Abhängigkeiten.** Es gibt Funktionen, aber keine Klassenhierarchie.

---

## 2. Verzeichnis- und Modulstruktur

```
config/config.yaml            zentrale Konfiguration (Schwellen, Zeitraum, Pfade, Testregion)
src/fse/
  config.py                   YAML laden, validieren, Config-Hash berechnen
  io_utils.py                 HTTP mit Retry, Checksummen (Multihash sha2-256), atomares Parquet-Schreiben, Logging
  grid.py                     25-km-LV95-Raster, Verschnitt mit der Landesgrenze, Zellzentren (LV95 + WGS84)
  clouds.py                   CLOUDS: Asset-Liste aus archive-ch, Download/Streaming, Duplikat-Erkennung,
                              Gewichtsmatrix Pixel→Zelle, Zellmittel pro Stunde
  sun.py                      Sonnenhöhe pro Zelle und Stundenslot (pvlib)
  s2_catalog.py               STAC-Enumeration S2-SR v200, SCL-Asset per Suffix "_scl_20m.tif",
                              dates_with_no_imagery.csv
  snow.py                     SCL-Fenster (Level 0) streamen, Mosaik pro Tag, Klassenzählung pro Zelle,
                              Wochenaggregation nach ISO-Woche
  suitability.py              Kombination Stunde → Tag, Statuscodes, Begründungen
  export_web.py               Aggregate und data.js erzeugen, HTML aus Vorlage
scripts/run_pipeline.py       CLI: --steps grid,clouds,sun,s2,snow,suit,web  --region test|ch  --start --end
web/template.html             Leaflet-App (Phase D)
tests/                        pytest (Phase E)
data/  raw/ interim/ processed/   (in .gitignore)
output/flight_suitability.html + output/data.js
```

---

## 3. Datenfluss

```
swissBOUNDARIES3D ──► grid.py ──► cells.gpkg (cell_id, Quadrat, Quadrat∩CH, Zentrum)
                                    │
     ┌──────────────────────────────┼─────────────────────────────┐
     ▼                              ▼                             ▼
clouds.py                        sun.py                     s2_catalog.py ─► s2_items.parquet
 archive-ch NetCDF (monatlich)    pvlib, Zellzentrum              │
 → Duplikat-Flag                  → sun_hourly.parquet            ▼
 → W (Zellen × Pixel) · CFC(t)                              snow.py (COG-Streaming, nur SCL, Level 0)
 → cfc_hourly/YYYY-MM.parquet                               → scl_counts/YYYY-MM-DD.parquet
     │                                                       → snow_weekly.parquet
     └──────────────┬───────────────────────────────────────────┘
                    ▼
             suitability.py → cell_hourly.parquet, cell_daily.parquet
                    ▼
             export_web.py → output/data.js + output/flight_suitability.html
```

---

## 4. Rasterzellen (grid.py)

- Das 25-km-Raster wird in EPSG:2056 auf Vielfache von 25 km ausgerichtet.
  - E: 2 475 000 bis 2 850 000 (15 Spalten)
  - N: 1 075 000 bis 1 300 000 (9 Zeilen)
  - Verwendet werden alle Zellen, welche die Landesgrenze schneiden (die Grenze stammt aus swissBOUNDARIES3D 2026-01).
- Die Zell-ID entsteht aus den Koordinaten der linken unteren Ecke, z. B. `E2600_N1175`. Sie ist stabil und lesbar.
- Für jede Zelle werden gespeichert:
  - das volle Quadrat
  - der Verschnitt mit der Schweiz
  - der CH-Flächenanteil
  - das geometrische Zentrum des Quadrats (siehe Annahme A1)
- Die Zellkanten fallen exakt auf das 20-m-SCL-Gitter (1250 × 1250 px). Pro Zelle wird einmal eine Rastermaske „Zelle ∩ CH“ in 20 m gerastert und gespeichert.

---

## 5. CLOUDS CFC → LV95-Zellen (clouds.py)

### 5.1 Effiziente flächengewichtete Aggregation

Das CFC-Raster ist fix: 103 × 241 = 24 823 Pixel, in allen Dateien identisch. Die Gewichte werden deshalb **einmal** berechnet:

1. Jedes CFC-Pixel wird als Polygon aus seinen Kanten gebildet (Zentrum ± 1/96°).
2. Die Kanten werden verdichtet (z. B. 8 Punkte pro Kante) und mit pyproj nach EPSG:2056 transformiert. So bleibt die Flächenberechnung exakt, obwohl die Pixel in LV95 leicht schief liegen.
3. Über einen shapely-`STRtree` wird jedes Pixel mit „Zelle ∩ CH“ verschnitten. Das Gewicht ist die Schnittfläche. Pro Zelle werden die Gewichte auf die Summe 1 normiert.
4. Ergebnis ist eine dichte Matrix `W` mit (n_Zellen ≈ 100) × 24 823 Einträgen in float32. Das sind ca. 10 MB. scipy ist nicht nötig.
5. Pro Monat werden die Tagstunden-Frames geladen (Array `(T, 24 823)`). Die Zellmittel sind dann `CFC_cell = frames @ W.T`. Das dauert für einen Monat Millisekunden.

Damit ist der PRD-Grundsatz „räumlicher flächengewichteter Mittelwert“ exakt umgesetzt. Es gibt kein Resampling und keine Annahme über Pixelzentren. Ein Test prüft: Die Gewichte summieren sich auf 1, und ein konstantes Feld ergibt den konstanten Zellwert.

### 5.2 Download-Strategie

- Die Monatsdateien (`archive-ch`, `msg.cfc.h_ch02`) werden über die realen Asset-URLs aus dem STAC-Item `archive-ch` geladen. Die URLs werden nicht konstruiert.
- **Standard:** Die ganze Monatsdatei (74 MB) wird nach `data/raw/clouds/` geladen. Danach wird die STAC-Checksumme geprüft. Der Download ist bei Abbruch fortsetzbar (HTTP Range).
  - Total: 40 Dateien, ca. 3,0 GB. Optional können sie nach der Verarbeitung gelöscht werden (`keep_raw: false`).
- **Alternative** (konfigurierbar): Streaming per `netCDF4.Dataset(url + "#mode=bytes")`. Gelesen werden nur die Stunden 04–17 UTC. Das sind ca. 1,4 GB, und die Methode ist getestet. Nachteil: keine Checksummenprüfung, empfindlicher bei Netzwerkfehlern.

  Ich empfehle den Standard (robuster und prüfbar). Der Volumenunterschied ist gering.

### 5.3 Fehlende Daten

Ein Zeitschritt gilt als **fehlend**, wenn eine der folgenden Bedingungen zutrifft:

- er enthält `_FillValue` oder NaN
- er ist bitgenau identisch mit dem vorherigen Zeitschritt (Persistenz-Füllung, siehe DATA_AVAILABILITY §2.4)
- er fehlt in der Zeitachse

Fehlende Zeitschritte werden gespeichert als `cfc = NaN` und `cfc_missing_reason`. Alle Fälle werden im Log und im QC-Bericht aufgeführt.

### 5.4 Ausgabe

`cfc_hourly/YYYY-MM.parquet` mit den Spalten `cell_id`, `time_utc` (Slotbeginn), `cfc_mean`, `cfc_missing`.

---

## 6. Sonnenstand (sun.py)

- Berechnung mit `pvlib.solarposition.get_solarposition` am geometrischen Zellzentrum (WGS84). Verwendet wird die scheinbare Elevation (mit Refraktion; bei 35° vernachlässigbar).
- Auswertezeitpunkt pro Stundenslot: **hh:30 UTC** (Annahme A3). Das ist die Mitte der 4 SEVIRI-Scans, die hh:00–hh:45 beginnen.
- Gerechnet wird in UTC. Erst die Zuordnung zum Kalendertag und die Anzeige erfolgen in `Europe/Zurich`. Alle Slots mit einer Sonnenhöhe von mindestens 35° liegen zwischen ca. 06 und 16 UTC. Der lokale Kalendertag ist deshalb für alle relevanten Slots identisch mit dem UTC-Tag. Tests an den Umstellungstagen (z. B. 28.03.2021, 31.10.2021) sichern das ab.

---

## 7. Schnee aus SCL (s2_catalog.py, snow.py)

### 7.1 Katalog

- Alle Items von `ch.swisstopo.swisseo_s2-sr_v200` werden für die Saison plus die Rand-ISO-Wochen abgefragt (pystac-client, `/api/stac/v1`).
- Das SCL-Asset wird über das Suffix `_scl_20m.tif` des Asset-Keys gefunden.
- `dates_with_no_imagery.csv` wird mitgespeichert, damit sich in der Detailansicht erklären lässt, warum für einen Tag keine Beobachtung vorliegt.

### 7.2 COG-Streaming

- Gelesen wird ausschliesslich das SCL-Asset, mit rasterio/GDAL `/vsicurl/` und ausschliesslich in voller Auflösung (Level 0). Die Overviews sind nicht klassentreu (siehe DATA_AVAILABILITY §3.2). Ein Test stellt sicher, dass kein `out_shape`-Downsampling verwendet wird.
- Pro Datum:
  1. Alle Items dieses Datums werden geöffnet (1–2 Orbits).
  2. Für jede Zelle, die die Item-Bounds schneidet, wird ein Fenster von 1250 × 1250 px gelesen.
  3. Die Fenster werden pixelweise gemischt. Ein gültiger Landpixel hat Vorrang vor einem ungültigen Pixel (Annahme A8).
  4. Die Maske „Zelle ∩ CH“ wird angewendet, dann werden die Klassen gezählt (`np.bincount`, 0–11).
- GDAL-Umgebung: `GDAL_DISABLE_READDIR_ON_OPEN=EMPTY_DIR`, `GDAL_HTTP_MAX_RETRY`, `GDAL_HTTP_RETRY_DELAY`, `GDAL_HTTP_MERGE_CONSECUTIVE_RANGES=YES`.
- Mit 4–6 parallelen Threads (I/O-gebunden) bleibt die Last auf geo.admin.ch moderat.
- Die COGs werden nicht lokal gespeichert. Persistiert werden nur die Zählungen in `scl_counts/YYYY-MM-DD.parquet` mit den Spalten `cell_id`, `date`, `item_ids`, `n_0` … `n_11`, `n_mask`.

### 7.3 Beobachtung pro Zelle und Datum (Vorschlag, Annahmen A6/A7)

| Grösse | Definition |
|---|---|
| gültige Landpixel `L` | Klassen 4 (Vegetation), 5 (nicht vegetiert), 11 (Schnee/Eis) |
| Wasser `Wa` | Klasse 6, wird separat ausgewiesen und fliesst weder in Zähler noch Nenner ein |
| ungültig | 0 (NoData), 1 (gesättigt/defekt), 2 (dunkle Fläche/Topografie-Schatten), 3 (Wolkenschatten), 7 (unklassifiziert), 8/9 (Wolke), 10 (Cirrus) |
| Abdeckung | `L / (n_mask − Wa)` |
| gültige Beobachtung | Abdeckung ≥ `min_valid_land_coverage` (Standard 0,70, konfigurierbar) |
| Schneeanteil | `n_11 / L` |

### 7.4 Wochenwert

- Der Wochenwert ist das arithmetische Mittel der Schneeanteile aller gültigen Beobachtungen der Zelle in der ISO-Kalenderwoche. Dazu zählen auch Tage dieser Woche, die im Februar oder November liegen.
- Gespeichert werden zusätzlich die Anzahl der Beobachtungen, die Daten und der Schneeanteil der einzelnen Beobachtungen.
- Gibt es keine gültige Beobachtung, ist der Schneestatus der ganzen Woche **unbekannt**. Es findet keine zeitliche Interpolation statt.

---

## 8. Eignungslogik (suitability.py)

Pro Zelle und Stundenslot:

- `sonne_ok = elevation ≥ 35°`. Dieser Wert ist immer bekannt.
- `wolke_ok = cfc_mean ≤ 10`. Ist der Zeitschritt fehlend, ist `wolke_ok` unbekannt.
- Die Stunde ist geeignet, wenn `sonne_ok ∧ wolke_ok`. Unbekannt ist sie, wenn `sonne_ok` gilt und CFC fehlt.

Pro Zelle und Tag (lokaler Kalendertag `Europe/Zurich`):

| Reihenfolge | Bedingung | Status |
|---|---|---|
| 1 | Anzahl Slots mit `sonne_ok` < 3 | **ungeeignet – Sonnenstand** |
| 2 | Wochen-Schneeanteil bekannt und > 5 % | **ungeeignet – Schnee** |
| 3 | geeignete Stunden + unbekannte Stunden < 3 | **ungeeignet – Bewölkung** |
| 4 | geeignete Stunden ≥ 3 und Schnee bekannt ≤ 5 % | **geeignet** |
| 5 | alle übrigen Fälle | **unbekannt** (Grund: CFC fehlt und/oder Schnee unbekannt) |

- Wenn mehrere Ausschlussgründe gleichzeitig gelten, wird jeder Grund als Bitflag gespeichert. Der Hauptstatus folgt der Reihenfolge in der Tabelle.
- In allen Statistiken der Web-App wird „unbekannt“ immer separat ausgewiesen. Es fliesst weder in „geeignet“ noch in „ungeeignet“ ein.
- Ausgabe:
  - `cell_daily.parquet` mit den Spalten `cell_id`, `date`, `status`, `reason_flags`, `n_sun_h`, `n_ok_h`, `n_unknown_h`, `snow_week`, `snow_n_obs`, `cfc_min` und `ok_hours_local`
  - `cell_hourly.parquet` für die Detailansicht

---

## 9. Web-Export (Kurzfassung, Details in Phase D)

- Die Daten werden als `data.js` (`window.FSE_DATA = …`) neben der HTML-Datei abgelegt oder direkt in die HTML-Datei eingebettet. `fetch()` auf lokale JSON-Dateien funktioniert unter `file://` nicht, `<script src>` dagegen schon.
- Geschätzte Grösse:
  - Tagesstatus: ca. 100 Zellen × 1225 Tage, kompakt ca. 1 MB
  - Stundendetails: ca. 1,3 Mio. Werte, als Integer-Arrays ca. 3–5 MB
- Die Zellen werden in WGS84 umgerechnet. Hintergrund ist ein swisstopo-WMTS-Layer in Web-Mercator.

---

## 10. Speicherbedarf und Aufwand

| Schritt | Download | Lokaler Speicher | Laufzeit (geschätzt, erster Lauf) |
|---|---|---|---|
| Grenze + Raster | < 100 MB (einmalig) | < 50 MB | < 1 min |
| CLOUDS CFC | 3,0 GB (bzw. 1,4 GB beim Streaming) | 3,0 GB Rohdaten (optional löschbar) + ca. 10 MB Parquet | 10–20 min, abhängig von der Bandbreite |
| Sonnenstand | – | ca. 10 MB | < 1 min |
| SCL | 4,5 GB werden gestreamt, nicht gespeichert | ca. 5 MB Parquet + ca. 160 MB Zellmasken | 20–60 min (855 Daten, ca. 2–5 s pro Datum, 4–6 Threads) |
| Kombination + Web | – | < 20 MB | < 1 min |

Der Arbeitsspeicher bleibt unter 2 GB. Ein CFC-Monat belegt ca. 74 MB, ein SCL-Fenster ca. 1,6 MB pro Zelle und Item.

---

## 11. Qualitätskontrollen

**Automatisch während der Verarbeitung (QC-Bericht `output/qc_report.md`):**

- CFC:
  - erwartete Anzahl Zeitschritte pro Monat
  - monotone Zeitachse
  - Werte im Bereich 0–100
  - Anzahl und Liste der fehlenden bzw. duplizierten Stunden
  - Produktversion = v4.2.0
- Gewichte: Die Summe pro Zelle ist 1. Jede Zelle ∩ CH ist vollständig vom CFC-Raster abgedeckt.
- Plausibilität: Die aus unseren Stundenwerten berechneten Tagesmittel werden für Stichproben mit dem offiziellen `cfc.d_ch02` verglichen (über Pixel gemittelt, Toleranz dokumentiert).
- SCL:
  - nur Klassen 0–11 erlaubt; unbekannte Werte führen zum Abbruch
  - Pixelgitter-Ausrichtung geprüft (Ursprung mod 20 = 0)
  - Anzahl gültiger Beobachtungen pro Zelle und Woche
  - Anteil Wochen mit Status „unbekannt“
- Plausibilität Schnee: Mittelland im Juli ≈ 0 %, hochalpine Zellen im März deutlich > 5 %.
- Manifest mit den Checksummen aller verwendeten Quellen und dem Config-Hash.

**pytest (Phase E), Auswahl:**

- Fehlende CFC ergibt eine unbekannte Stunde, nie eine geeignete.
- Fehlendes SCL ergibt unbekannten Schnee, nie schneefrei.
- Wasserpixel fliessen nicht in den Schneeanteil ein.
- Die drei Bedingungen gelten gleichzeitig (Wahrheitstabelle inkl. unbekannt).
- MEZ/MESZ: Tageszuordnung und lokale Stundenanzeige an den Umstellungstagen.
- Grenzwerte: 10 % CFC, 5 % Schnee und 35° sind inklusiv bzw. wie bestätigt (Annahme A5).
- ISO-Woche über den Jahreswechsel bzw. den Saisonrand.
- Die Duplikat-Erkennung schlägt bei identischen Frames an.
- Synthetische Gewichtsmatrix: Ein konstantes Feld ergibt den konstanten Zellwert.
- Reproduzierbarkeit: Zwei Läufe mit gleicher Konfiguration ergeben identische Parquet-Dateien (Hash).

---

## 12. End-to-End-Test (vor dem Gesamtlauf)

- **Vorschlag Region:** 2 × 2 Zellen E 2600–2650 / N 1150–1200. Sie liegen im Raum Bern–Thun–Berner Oberland und decken Mittelland und Alpen ab, also beide Schneeregime.
- **Vorschlag Zeitraum:** 1.–30. April 2023. Das sind 1 CFC-Datei (74 MB) und ca. 15 SCL-Daten (ISO-Wochen 13–18).
- **Erfolgskriterien:**
  - Alle Zwischenprodukte sind vorhanden.
  - Der QC-Bericht ist ohne Fehler.
  - Die HTML-Datei öffnet lokal.
  - Stichproben-Tage werden manuell gegen die MeteoSchweiz-Tagesdatei und das swissEO-TCI (Sichtprüfung) geprüft.

---

## 13. Erkannte technische Risiken

| # | Risiko | Auswirkung | Massnahme |
|---|---|---|---|
| R1 | CLOUDS-Lücken sind ohne `record_status` durch Persistenz gefüllt | Fehlende Stunden könnten fälschlich als „wolkenfrei“ gelten | Duplikat-Erkennung führt zu „unbekannt“; bei MeteoSchweiz `record_status` anfragen |
| R2 | Verwechslung Wolke/Schnee in CFC (Alpen, Frühling) und in SCL (Sen2Cor) | Systematische Fehlklassifikation im Hochgebirge | Dokumentieren; optional später die OmniCloudMask aus v200 als Gegenprüfung (nicht im PRD) |
| R3 | SCL-Overviews sind nicht klassentreu | Falsche Klassenanteile | Nur Level 0 lesen, per Test erzwingen |
| R4 | „cloudy“-Tage haben kein S2-Mosaik; bewölkte Wochen haben keine Schneebeobachtung | Viele Wochen mit Schnee „unbekannt“, besonders im Frühling | Als „unbekannt“ ausweisen; Anteil im QC-Bericht quantifizieren |
| R5 | Ab 2025 gibt es mehr S2-Beobachtungen (Sentinel-2C) | Jahresvergleich der Schnee-Verfügbarkeit ist inhomogen | In der App und der Dokumentation kennzeichnen |
| R6 | Astronomisch geeignet nur von ca. 8.3. bis 12.10. | Grosser Anteil ungeeigneter Saisontage im März und Oktober | Eigener Status „ungeeignet – Sonnenstand“ |
| R7 | Archivdateien werden von MeteoSchweiz gelegentlich neu erzeugt (Archiv aktualisiert Juni 2026) | Ergebnisse könnten sich später ändern | Checksummen im Manifest; Neuverarbeitung nur bei geänderter Checksumme |
| R8 | Die URL `/api/stac/v0.9` im PRD ist veraltet | – | `/api/stac/v1` verwenden |
| R9 | Python-Umgebung: pvlib/xarray/rioxarray fehlen; das aktuelle venv gehört einem anderen Projekt | – | Eigenes venv mit `requirements.txt`; xarray und rioxarray sind verzichtbar (netCDF4 und rasterio genügen) |
| R10 | Randzellen mit kleinem CH-Anteil | Instabile Statistik | CH-Anteil pro Zelle ausweisen; optional einen Mindestanteil konfigurieren |

---

## 14a. Entscheide (bestätigt am 3. Dezember 2026)

| # | Entscheid |
|---|---|
| A1 | Statistik (CFC und SCL) **nur über den Schweizer Teil der Zelle** (Zelle ∩ CH). Raster auf Vielfache von 25 km in LV95. Sonnenstand am Zentrum des vollen Quadrats. |
| A2 | Bitgenau duplizierte CFC-Stunden gelten als fehlend; Status „unbekannt“. |
| A3 | Sonnenhöhe zur Slotmitte hh:30 UTC. |
| A4 | **Die 3 Stunden müssen zusammenhängend sein** (abweichend vom Vorschlag). |
| A5 | Grenzwerte inklusiv: CFC ≤ 10 %, Schnee ≤ 5 %, Sonnenhöhe ≥ 35°, ≥ 3 h. |
| A6 | Gültige Landklassen 4, 5, 11; Schnee = 11; Wasser = 6 separat. |
| A7 | Abdeckung = (Land 4/5/11 + Wasser 6) / (Zelle ∩ CH) ≥ 70 %. Schneeanteil = 11 / (4+5+11), also ohne Wasser. *Interpretation der Antwort „gültige Zellen Land und Wasser“, konfigurierbar.* |
| A8 | Zwei Orbits am selben Tag werden pixelweise zu einer Tagesbeobachtung gemischt. |
| A9 | Wochenmittel = Mittel der Schneeanteile der gültigen Tagesbeobachtungen, inkl. Tage der ISO-Woche ausserhalb der Saison. |
| A10 | Tag = lokaler Kalendertag `Europe/Zurich`. |
| A11 | Zu tiefe Sonne ergibt „ungeeignet – Sonnenstand“. |
| A12 | Kein xarray/rioxarray; pvlib wird verwendet. |
| A13 | Zellen mit einem CH-Anteil < 1 % werden ausgeschlossen (`grid.min_ch_share: 0.01`). Das betrifft `E2525_N1100` (0,03 km²). Damit bleiben 95 Zellen. |
| A14 | **Gletscher werden aus der Schneeberechnung ausgenommen** (Entscheid B, 4. Dezember 2026; weicht von PRD Kap. 3 ab, das Klasse 11 ohne Ausnahme zählt). Grund: Klasse 11 umfasst Schnee und Eis; 8 Gletscherzellen lagen sonst ganzjährig über 5 %. Maske: swissTLM3D Bodenbedeckung, Objektart `Gletscher`, Ausgabe `swisstlm3d_2021-04` (Ausdehnung zu Beginn des Zeitraums, deckt das schrumpfende Eis 2021–2025 ab). Pixel zählt als Gletscher, wenn sein Zentrum im Polygon liegt. Abdeckung und Schneeanteil beziehen sich auf Zelle ∩ CH ohne Gletscher. Die SCL-Zählungen enthalten beide Varianten; `glaciers.exclude: false` stellt die wörtliche PRD-Regel ohne neuen Download wieder her. |

Folge von A4 für die Tageslogik (ersetzt die Stundenzählung in Abschnitt 8):

- `sonne`: Die längste zusammenhängende Folge von Slots mit `sonne_ok` ist kürzer als 3 → ungeeignet – Sonnenstand.
- `wolken_ok`: Es gibt eine Folge von mindestens 3 zusammenhängenden Stunden, die **alle** geeignet sind.
- `wolken_unmöglich`: Auch wenn man unbekannte Stunden als geeignet zählt, gibt es keine solche Folge → ungeeignet – Bewölkung.
- Alle anderen Fälle sind unbekannt, sofern Sonne und Schnee nicht bereits zum Ausschluss führen.

Sonnenhöhe: Verwendet wird die wahre (geometrische) Elevation von pvlib ohne Refraktion. Bei 35° beträgt der Unterschied ca. 0,02°.

## 14. Fachliche Annahmen (ursprüngliche Vorschläge)

| # | Frage | Vorschlag |
|---|---|---|
| A1 | Rasterursprung und Zellauswahl; Bezugsfläche der Statistik; Punkt für den Sonnenstand | Raster auf Vielfache von 25 km in LV95. Alle Zellen, welche die Schweiz schneiden. CFC und SCL werden über Zelle ∩ CH ausgewertet. Sonnenstand am Zentrum des vollen Quadrats. |
| A2 | Umgang mit bitgenau duplizierten CFC-Stunden | Als fehlend werten, Status „unbekannt“ |
| A3 | Zeitpunkt der Sonnenhöhe pro Stundenslot | hh:30 UTC (Slotmitte). Alternative: Minimum über die Stunde (strenger) |
| A4 | Müssen die 3 Stunden zusammenhängend sein? | Nein, Summe pro Tag. Die längste zusammenhängende Dauer wird zusätzlich ausgewiesen. |
| A5 | Grenzwerte inklusiv? | CFC ≤ 10 %, Schnee ≤ 5 %, Sonnenhöhe ≥ 35°, ≥ 3 h |
| A6 | Welche SCL-Klassen gelten als gültige Landbeobachtung? | Gültig: 4, 5, 11. Wasser 6 separat. Ungültig: 0, 1, 2, 3, 7, 8, 9, 10 |
| A7 | Bezugsgrösse der 70-%-Abdeckung | Gültige Landpixel / (Zelle ∩ CH − Wasserpixel der Szene) |
| A8 | Zwei Orbits am selben Tag | Pixelweise zu einer Tagesbeobachtung mischen (keine Doppelzählung) |
| A9 | Wochenmittel | Mittel der Schneeanteile der gültigen Tagesbeobachtungen (nicht über Pixel gepoolt), inkl. Tage der ISO-Woche ausserhalb der Saison |
| A10 | Tagesdefinition | Lokaler Kalendertag `Europe/Zurich`. Anzeige der Stunden in MEZ/MESZ |
| A11 | Tage mit zu tiefer Sonne | Status „ungeeignet – Sonnenstand“, nicht „unbekannt“ |
| A12 | Abhängigkeiten | Kein xarray/rioxarray (netCDF4 + rasterio genügen); pvlib wird ergänzt |

---

## 15. Nächste Schritte nach Freigabe

1. Antworten zu A1–A12 einarbeiten und `config/config.yaml` festlegen.
2. venv und `requirements.txt` anlegen; Grundgerüst und `grid.py`.
3. End-to-End-Test (Abschnitt 12) inkl. Tests und QC-Bericht.
4. Review mit dir. Danach erst der Gesamtlauf Schweiz 2021–2025.
5. Phase D (Web-App) und Phase E (vollständige Testsuite, README, Methodendokumentation).
