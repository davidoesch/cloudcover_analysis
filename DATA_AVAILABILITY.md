# DATA_AVAILABILITY – swisstopo Flight Suitability Explorer

Stand der Prüfung: 3. Dezember 2026 (Phase A gemäss `PRD.md`, Kapitel 2).
Alle Angaben unten stammen aus echten STAC-Abfragen, HTTP-HEAD-Abfragen und Stichproben-Dateien.
Es wurde nichts angenommen. Was nicht geprüft werden konnte, ist ausdrücklich gekennzeichnet.

---

## 1. Zusammenfassung

| Datenquelle | Verfügbar 2021–2025 (März–Oktober) | Format / Zugriff | Volumen für das Projekt |
|---|---|---|---|
| MeteoSchweiz CLOUDS CFC, stündlich (`msg.cfc.h_ch02`) | **Ja, lückenlos** (40 von 40 Monatsdateien vorhanden) | NetCDF4, eine Datei pro Monat, per HTTP-Range lesbar | ca. 3,0 GB vollständig, ca. 1,4 GB nur Tagstunden |
| swissEO S2-SR v200, SCL-Asset (`*_scl_20m.tif`) | **Ja**, 841 Items (855 inkl. Rand-ISO-Wochen). Alle Items haben ein SCL-Asset | COG, uint8, EPSG:2056, 20 m | ca. 4,5 GB |
| swissBOUNDARIES3D (Landesgrenze für die Rasterzellen) | Ja, aktuell `swissboundaries3d_2026-01` | GPKG/SHP (ZIP) über STAC | einmalig, klein |

Die drei wichtigsten Befunde:

1. **CLOUDS-Lücken sind nicht als NoData erkennbar.** Die OGD-Dateien enthalten keine Fill-Werte. Lücken sind offenbar mit dem Vorwert aufgefüllt (Beispiel: 03.03.2021, 10–15 UTC). Die Variable `record_status`, die laut Produktdokumentation schlechte Zeitschritte markiert, wurde bei der OGD-Aufbereitung entfernt.
2. **Die SCL-Overviews sind für Klassendaten unbrauchbar.** Sie enthalten Werte (1, 12), die in der vollen Auflösung nicht vorkommen. Gelesen werden darf nur die volle Auflösung (Level 0).
3. **Astronomische Saisonbegrenzung:** Bei mindestens 35° Sonnenhöhe und mindestens 3 Stunden ist kein Tag vor ca. 8.–10. März und nach ca. 10.–12. Oktober geeignet, egal wie das Wetter ist. Ende Oktober beträgt die maximale Sonnenhöhe nur ca. 29–30°.

---

## 2. MeteoSchweiz CLOUDS – Cloud Fractional Cover (CFC)

### 2.1 Fundort

- STAC-Collection: `ch.meteoschweiz.ogd-satellite-derived-grid`
  (<https://data.geo.admin.ch/api/stac/v1/collections/ch.meteoschweiz.ogd-satellite-derived-grid>)
- Die Collection hat drei Arten von Items:

| Item | Inhalt | Lebensdauer (laut opendatadocs) | Für das Projekt |
|---|---|---|---|
| `YYYYMMDD-ch` (z. B. `20261015-ch`) | Tagesdateien, „preliminary results“ | nur die letzten 41 Tage | **nicht verwenden** |
| `YYYYMM-ch` (z. B. `202609-ch`) | Monatsdateien `…-last…` | nur die letzten 14 Monate | nicht verwenden |
| **`archive-ch`** | 7970 Assets, kontrollierte bzw. korrigierte Daten | dauerhaft | **verwenden** |

- Relevantes Asset-Muster im Archiv (real, aus dem Item `archive-ch`):

```
https://data.geo.admin.ch/ch.meteoschweiz.ogd-satellite-derived-grid/archive-ch/
  ogd-satellite-derived-grid-archive.msg.cfc.h_ch02.lonlat_YYYYMM01000000_YYYYMMDD230000.nc
```

  Beispiel: `…msg.cfc.h_ch02.lonlat_20210301000000_20210331230000.nc`
- Die STAC-Assets haben weder `file:size` noch `datetime`. Die Zeitspanne steht nur im Dateinamen. Jedes Asset hat aber eine `file:checksum` (Multihash). Diese eignet sich für die Reproduzierbarkeit.

### 2.2 Zeitliche Verfügbarkeit

- Stündliche CFC (`cfc.h_ch02`): **274 Monatsdateien, Januar 2004 bis Oktober 2026, ohne fehlenden Monat**.
- Damit sind alle 40 benötigten Monate (2021–2025, jeweils März–Oktober) vorhanden.
- Daneben gibt es Tageswerte (`cfc.d_ch02`, eine Jahresdatei mit 2004–2025) und Jahreswerte (`cfc.y`). Beide werden nicht benötigt.
- Zusätzliche Stundenprodukte im Archiv:
  - `pcfc.h` (Probability of correct CFC detection)
  - `cmask.h` (binäre Wolkenmaske)
  - `cmaskscore.h`

  Sie sind optional als Qualitätsinformation nutzbar und werden laut PRD nicht benötigt.

### 2.3 NetCDF-Struktur (geprüft)

Geprüft wurden die Archivdatei März 2021 (vollständig heruntergeladen), Juni 2022, April 2023, Oktober 2024 und Juli 2025 (per HTTP-Range) sowie die Tagesdatei vom 15.10.2026.

| Merkmal | Befund |
|---|---|
| Dimensionen | `time` (744 im März 2021 = 31 × 24), `lat` 103, `lon` 241 |
| Variablen | `time`, `lat`, `lon`, `CFC`, `grid_mapping`. **Kein `record_status`, keine `*_bnds`.** Laut `history` wurden sie mit `ncks -x -v record_status,lon_bnds,lat_bnds,time_bnds` entfernt. |
| `CFC` | `float32`, Einheit `%`, `long_name = "Cloud Fractional Cover (0-100 %)"`, Werte 0–100, nur ganzzahlige Werte |
| `_FillValue` | `-127.0`. Die Produktdokumentation nennt 9.969e36. **In keiner geprüften Datei kam ein Fill-Wert vor.** |
| Zeitachse | `hours since YYYY-MM-01 00:00:00`, Kalender `standard`. Lückenlose 1-h-Schritte und kein Sommerzeit-Sprung, also UTC (laut Produktdokumentation ebenfalls UTC). |
| Zeitstempel-Konvention | Laut Produktdokumentation (Kap. 2.2) ist der Stundenwert `hh` das Mittel aus 4 SEVIRI-Scans, die um hh:00, hh:15, hh:30 und hh:45 UTC beginnen. Der Zeitstempel bezeichnet also den **Beginn** des Stundenintervalls. Ein Stundenwert entsteht, sobald mindestens 1 Scan vorhanden ist. |
| Raster | Regelmässiges Lat/Lon-Raster WGS84 (EPSG:4326). Die Koordinaten sind Zellzentren mit 1/48° Abstand (0,0208333°). Die Dokumentation nennt dies „0.02°“. |
| Ausdehnung | Zentren lon 5,75–10,75°, lat 45,75–47,875°. Kanten lon 5,7396–10,7604°, lat 45,7396–47,8854°. Damit ist die ganze Schweiz abgedeckt. |
| Pixelgrösse in der Schweiz | ca. 1,6 km (Ost-West) × 2,3 km (Nord-Süd), also ca. 170 Pixel pro 25-km-Zelle |
| Reprojektion | Nächster Nachbar aus dem nativen Meteosat-Raster. Orthorektifiziert und parallaxenkorrigiert (Produktdokumentation Kap. 1/2.1). |
| Produktversion | `product_version = v4.2.0` in allen geprüften Dateien von 2021–2025, also homogen |
| Speicherlayout | Unkomprimiert. Chunk = 1 Zeitschritt (`[1, 103, 241]`, ca. 99 kB). 74 MB pro Monat. |
| Werteverteilung März 2021 | 20 % der Werte = 0 %, 24 % ≤ 10 %, 32 % = 100 % |

### 2.4 Fehlende Daten – kritischer Befund

- Es gibt **keine Fill-Werte**. Lücken werden also nicht als NoData geliefert.
- **Identische aufeinanderfolgende Zeitschritte** wurden gefunden: Am 03.03.2021 sind die Felder von 10, 11, 12, 13, 14 und 15 UTC bitgenau identisch mit dem Feld von 09 UTC. Bei rund 25 000 Pixeln mit kontinuierlich variierenden Wolkenwerten ist das physikalisch praktisch ausgeschlossen. Es deutet auf eine Lückenfüllung durch Persistenz oder auf einen fehlenden Satellitenempfang hin.
- In den Tagstunden (04–17 UTC) von Juni 2022, April 2023, Oktober 2024 und Juli 2025 traten keine solchen Duplikate auf.
- Die Variable `record_status`, laut Produktdokumentation „If a record is flagged as not ok, it is recommended not to use it“, ist in den OGD-Dateien **nicht enthalten**.
- **Folgerung:** Fehlende Daten müssen heuristisch erkannt werden. Vorschlag: Ein Zeitschritt, der bitgenau mit dem vorherigen identisch ist, gilt als „fehlend“ und damit als Status *unbekannt*. Zusätzlich sollte bei MeteoSchweiz nachgefragt werden, ob `record_status` erhältlich ist (siehe Annahmen im Implementierungsplan).

### 2.5 Fachliche Einschränkungen laut Produktdokumentation (ProdDoc CLOUDS, Edition 4.2, 10.10.2025)

- Die Unterscheidung Wolke/Schnee ist im Alpenraum „a critical algorithmic component“. Zitat: „The usability of Meteosat CFC in climates with substantial snow and near surface fog has to be tested.“
- CFC ist auf SYNOP-Bodenbeobachtungen trainiert (Bayes-Klassifikator). Der Wert ist ein Bedeckungsgrad pro Pixel, keine räumliche Aggregation einer binären Maske.
- Die Genauigkeit erfüllt die GCOS-Anforderungen im Tages- und Monatsmittel. Für Stundenwerte einzelner Pixel nennt die Dokumentation keine Genauigkeit.

### 2.6 Lizenz

„The Open Data from MeteoSwiss may be used without restriction; the source must be cited … (‚Source: MeteoSwiss‘).“ (opendatadocs). Rate-Limits sind nicht dokumentiert.

---

## 3. swissEO S2-SR v200 (Sentinel-2)

### 3.1 Collection

- STAC-Collection: `ch.swisstopo.swisseo_s2-sr_v200`. Die API läuft unter `/api/stac/v1`. Die im PRD genannte URL `/api/stac/v0.9/…` ist veraltet. Die Abfragen erfolgten über v1.
- Zeitliche Ausdehnung laut Collection: 2015-07-04 bis heute
- Ein Item ist ein Mosaik pro Tag und Orbit („One mosaic is created for each flight path“). Abgedeckt sind die Schweiz, Liechtenstein und ein 5-km-Puffer.
- Die Wolkenmaske in v200 stammt von **OmniCloudMask** (eigenes Asset `cloudmask_10m`). Das SCL stammt aus der ESA-L2A-Prozessierung (Sen2Cor). Die Stichprobe vom 03.07.2023 hat Processing-Baseline `05.10` (Reprocessing).
- v100 wird Ende 2026 abgeschaltet und ist für das Projekt nicht relevant.

### 3.2 SCL-Asset (anhand realer Items identifiziert)

Asset-Key und URL (Beispiel Item `2023-07-03t102609`):

```
key:  swisseo_s2-sr_v200_mosaic_2023-07-03t102609_scl_20m.tif
href: https://data.geo.admin.ch/ch.swisstopo.swisseo_s2-sr_v200/2023-07-03t102609/
      swisseo_s2-sr_v200_mosaic_2023-07-03t102609_scl_20m.tif
type: image/tiff; application=geotiff; profile=cloud-optimized
title: "Scene classification map (SCL) - 20m", gsd 20, proj:epsg 2056
```

Das Asset wird im Code über das Suffix `_scl_20m.tif` im Asset-Key gefunden. Der Name wird nicht konstruiert.

| Merkmal | Befund |
|---|---|
| Datentyp / NoData | `uint8`, `nodata = 0` (ausserhalb des Orbits bzw. des Mosaiks) |
| CRS / Auflösung | EPSG:2056, 20 m |
| Pixelraster | Alle geprüften Items (2021, 2023, 2025) liegen auf einem **gemeinsamen 20-m-Gitter**, dessen Ursprung ein Vielfaches von 20 m ist. 25-km-Zellkanten auf runden LV95-Koordinaten fallen damit exakt auf Pixelkanten (1250 × 1250 px). |
| Ausdehnung | variiert pro Orbit, z. B. 2475600–2765740 / 1053620–1308200 (Westorbit) oder 2798220–2840800 (schmaler Ostrand) |
| COG-Struktur | Kacheln 512 × 512, DEFLATE mit Predictor 2, Overviews 2/4/8/16/32 |
| **Overviews** | **Nicht klassentreu.** Sie enthalten die Werte 1 und 12, die in der vollen Auflösung nicht vorkommen. Nur 87 % der Pixel stimmen mit einer Nearest-Dezimierung überein. **Nur Level 0 lesen.** |
| Klassenwerte (volle Auflösung, 03.07.2023) | 0, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11 (Standard-SCL) |
| Keine Colormap, keine Klassenbeschreibungen in der Datei | Die Klassen werden nach der ESA-L2A-Definition interpretiert (6 = Wasser, 11 = Schnee/Eis). |
| Dateigrösse | 0,2–14,4 MB, je nach Orbitabdeckung |
| Streaming-Leistung (gemessen) | 25-km-Fenster in voller Auflösung: 0,27 s. Ganzes Mosaik (12 MB): 2,1 s |

### 3.3 Historische Verfügbarkeit 2021–2025 (vollständige STAC-Enumeration)

- 1217 Items von 2021 bis 2025, alle mit SCL-Asset.
- Alle Aufnahmezeiten liegen um 10 UTC.
- An 67 Tagen gibt es 2 Items, also zwei Orbits am selben Tag.

Saison 1. März bis 31. Oktober (245 Tage pro Jahr):

| Jahr | Items | Tage mit Item | Tage ohne Item | davon „No candidate scene“ | davon „cloudy“ | davon „Tile upload incomplete“ |
|---|---|---|---|---|---|---|
| 2021 | 155 | 155 | 90 | 49 | 39 | 2 |
| 2022 | 162 | 162 | 83 | 49 | 33 | 1 |
| 2023 | 155 | 155 | 90 | 50 | 40 | 0 |
| 2024 | 145 | 145 | 100 | 50 | 49 | 1 |
| 2025 | 224 | 170 | 75 | 32 | 44 | 3 |

Erläuterungen zur Tabelle:

- **Jeder Saisontag ohne Item ist in der Collection-Datei `dates_with_no_imagery.csv` aufgeführt.** Es gibt keine unerklärten Lücken.
- 2025 enthält die Liste 4 Datumseinträge, für die trotzdem ein Item existiert (anderer Orbit am selben Tag). Deshalb ergibt die Summe 79 statt 75.
- „cloudy“ bedeutet: Für diesen Tag wurde **kein Mosaik erzeugt**, weil es zu bewölkt war. Für die Schneebestimmung fehlt an solchen Tagen jede Beobachtung.
- Ab 2025 gibt es deutlich mehr Items, weil Sentinel-2C hinzugekommen ist. Die Beobachtungsdichte ist damit **nicht homogen** über die 5 Jahre.
- Monatswerte (Items) für März–Oktober:
  - 2021: 19/21/18/22/15/21/18/21
  - 2022: 20/18/22/19/24/21/19/19
  - 2023: 16/15/18/23/22/21/20/20
  - 2024: 18/17/14/17/22/24/16/17
  - 2025: 22/27/29/30/31/24/30/31

### 3.4 Datenvolumen SCL (HEAD-Abfragen auf alle Assets)

Grundlage sind 855 Items. Das sind die Items von März bis Oktober plus die Tage der ISO-Wochen, die den 1. März bzw. den 31. Oktober überlappen. Alle Assets antworteten mit HTTP 200.

| Jahr | Items | Volumen |
|---|---|---|
| 2021 | 155 | 0,81 GB |
| 2022 | 165 | 0,92 GB |
| 2023 | 160 | 0,82 GB |
| 2024 | 148 | 0,77 GB |
| 2025 | 227 | 1,15 GB |
| **Total** | **855** | **4,47 GB** |

---

## 4. Astronomische Randbedingung (Abschätzung, NOAA-Näherung)

Gezählt werden die Stundenslots mit einer Sonnenhöhe von mindestens 35°, ausgewertet zur Slotmitte hh:30 UTC. In Klammern steht die maximale Sonnenhöhe des Tages.

| Ort | 1.3. | 10.3. | 20.3. | 1.4. | 15.9. | 1.10. | 10.10. | 20.10. | 31.10. |
|---|---|---|---|---|---|---|---|---|---|
| Basel | 0 (34,6°) | 3 | 4 | 5 | 5 | 3 | 2 | 0 | 0 (28,6°) |
| Genf | 2 | 3 | 4 | 5 | 5 | 3 | 3 | 0 | 0 |
| Lugano | 1 | 3 | 5 | 5 | 5 | 4 | 2 | 0 | 0 (30,1°) |
| Müstair | 1 | 3 | 5 | 5 | 5 | 4 | 2 | 0 | 0 |

Die Werte werden in der Implementierung mit `pvlib` exakt berechnet. Folgerungen:

- Ungefähr von Anfang März bis ca. 8. März und von ca. 12. bis 31. Oktober ist jeder Tag *astronomisch ungeeignet*. Das betrifft rund 30 der 245 Saisontage.
- Diese Tage sind *ungeeignet*, nicht *unbekannt*. Sie müssen in der Statistik getrennt ausgewiesen werden.

---

## 5. Ergänzende Geodaten

- **Landesgrenze:** Collection `ch.swisstopo.swissboundaries3d`, aktuelles Item `swissboundaries3d_2026-01`. Asset `swissboundaries3d_2026-01_2056_5728.gpkg.zip` (Muster aus realen Items 2016–2020; das 2026er-Item wird bei der Implementierung abgefragt).
- **Hintergrundkarte:** swisstopo WMTS. Der konkrete Layer wird in Phase D festgelegt.

---

## 6. Python-Umgebung (Ist-Zustand auf diesem Rechner)

- Auf dem `PATH` liegt Python 3.11.3. Es ist ein venv eines anderen Projekts (`satromo-dev`).
  - Vorhanden: pystac-client 0.8.5, netCDF4 1.6.5, rasterio 1.3.8, geopandas 0.14.4, shapely 2.0.1, numpy 1.25.2, pandas 2.1.3, pyarrow 15.0.2, pyproj 3.6.0, PyYAML, tqdm, requests.
  - **Fehlt:** xarray, rioxarray, pvlib.
- Für das Projekt wird ein eigenes venv empfohlen.
- netCDF4 1.6.5 unterstützt das Lesen per HTTP-Range (`URL#mode=bytes`). Das wurde erfolgreich getestet: ein Monat Tagstunden in ca. 6 s.

---

## 7. Prüfskripte

Die Stichproben-Skripte liegen nur im temporären Arbeitsverzeichnis dieser Sitzung und sind nicht Teil des Repositorys. Sie werden in Phase C durch die regulären Module ersetzt.

- STAC-Enumeration
- HEAD-Grössen
- NetCDF-Inspektion
- Duplikat-Erkennung
- SCL-Probe

## Nachtrag 4. Dezember 2026

### MeteoSchweiz `archive-ch`: weitere Produkte im selben Item (Hinweis MeteoSchweiz geprüft)

Der Hinweis von MeteoSchweiz („CH-archive, glob `*msg.cfc.h*`“) entspricht der bereits verwendeten Quelle:
Collection `ch.meteoschweiz.ogd-satellite-derived-grid`, Item `archive-ch`, Assets
`ogd-satellite-derived-grid-archive.msg.cfc.h_ch02.lonlat_*.nc`. Es gibt nur diese eine Variante
(274 Monatsdateien, 2004-01 bis 2026-10, Version v4.2.0). Alle Produkte des Items stammen aus derselben
Prozessierung (GeoSatClim, MeteoSchweiz/CM SAF); die Unterscheidung von Schnee und Wolken ist Teil dieses
Algorithmus und in CFC bereits enthalten.

Im selben Item liegen verwandte Stundenprodukte (Kopfdaten geprüft, Juli 2023):

| Produkt | Variable | Inhalt | Nutzung |
|---|---|---|---|
| `msg.cfc.h_ch02` | `CFC` | Cloud Fractional Cover 0–100 % | **verwendet** (PRD) |
| `msg.cmask.h_ch02` | `CMASK` | Wolkenmaske 0 = wolkenfrei, 1 = dünne, 2 = dicke Wolken | nicht verwendet; keine Schneeklasse |
| `msg.cmaskscore.h_ch02` | `CMASKSCORE` | Score < 0 eher wolkenfrei, > 0 eher bewölkt | nicht verwendet |
| `msg.pcfc.h_ch02` | `PCFC` | Retrieval-Wahrscheinlichkeit für CFC (0–100 %) | nicht verwendet; möglicher QC-Indikator |

### swissTLM3D (Gletschermaske, Entscheid A14)

- Collection `ch.swisstopo.swisstlm3d`, Ausgaben 2020-03 bis 2026-02. Verwendet: `swisstlm3d_2021-04`,
  Asset `swisstlm3d_2021-04_2056_5728.shp.zip` (3,1 GB; Range-Requests werden unterstützt).
- Gelesen werden nur `TLM_BB/swissTLM3D_TLM_BODENBEDECKUNG_{ost,west}.*` (ca. 970 MB komprimiert).
- CRS der Shapefiles: zusammengesetzt LV95 + LN02 (EPSG 2056+5728); verwendet wird nur die Lage.
- `OBJEKTART`-Werte: Fels, Gehoelzflaeche, Lockergestein, Wald, Gebueschwald, Fels locker, Lockergestein locker,
  Wald offen, Stehende Gewaesser, Feuchtgebiet, **Gletscher**, Felsbloecke, Felsbloecke locker, Fliessgewaesser.
  Eine eigene Klasse für Firn oder Schneefelder gibt es nicht.
- Ergebnis: 8 337 Gletscherpolygone, 1 010 km² (davon 1 009 km² in den 95 Zellen); gespeichert als
  `data/raw/glaciers/glaciers_swisstlm3d_2021-04.gpkg` (27 MB).
