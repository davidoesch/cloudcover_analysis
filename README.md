# swisstopo Flight Suitability Explorer

Berechnet für die Jahre 2021–2025 (Saison 1. März – 31. Oktober), an welchen Tagen die einzelnen 25 × 25 km grossen Zellen (EPSG:2056) der Schweiz für Luftbildbefliegungen geeignet waren.

Ein Tag ist geeignet, wenn alle drei Bedingungen gleichzeitig erfüllt sind:

- **Bewölkung:** mindestens 3 zusammenhängende Stunden mit MeteoSchweiz CLOUDS CFC ≤ 10 % (Zellmittel).
- **Sonnenstand:** in diesen Stunden eine Sonnenhöhe von mindestens 35°.
- **Schnee:** ein Schneeanteil ≤ 5 % (swissEO S2-SR v200 SCL, Mittel der ISO-Woche). Gletscherflächen (swissTLM3D 2021) sind dabei ausgenommen, weil die SCL-Klasse 11 auch Eis enthält (Entscheid A14, abschaltbar mit `glaciers.exclude: false`).

Fehlende Daten ergeben den Status *unbekannt*, nie *geeignet*.

Fachliche Grundlage: `PRD.md`.
Datenquellen und Prüfungen: `DATA_AVAILABILITY.md`.
Berechnungsmethoden, Tests und Grenzen: `METHODS.md`.
Umsetzungsplan und Entscheide A1–A14: `IMPLEMENTATION_PLAN.md`.

> **Stand:** Phasen A–E abgeschlossen, inkl. Gletschermaske (A14). Gesamtlauf Schweiz 2021–2025 erfolgreich
> (95 Zellen, 1225 Saisontage). Karte: `output/flight_suitability_ch.html`. QC-Bericht: `output/qc_report_ch.md`.

## Installation (Windows, Python 3.11)

```powershell
py -3.11 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
```

## Ausführung

```powershell
# End-to-End-Test: 2×2 Zellen Bern–Thun–Berner Oberland, April 2023 (ca. 1 min, ca. 75 MB Download)
.venv\Scripts\python scripts\run_pipeline.py --region test

# Ganze Schweiz 2021–2025 (ca. 3 GB CLOUDS-Download, 4,5 GB SCL-Streaming)
.venv\Scripts\python scripts\run_pipeline.py --region ch

# Einzelne Schritte: grid, clouds, sun, s2, glacier, snow, suit, qc, web
# (glacier: einmaliger Teil-Download aus swissTLM3D, ca. 1 GB über HTTP-Range; gespeichert werden nur die Gletscher)
.venv\Scripts\python scripts\run_pipeline.py --region test --steps suit,qc

# Tests ohne Netzwerk (80): Logik, MEZ/MESZ, Schnee, Web-Export, Nachrechnen der gespeicherten Ergebnisse
# (der Browser-Test des CSV-Exports braucht Chromium, Pfad via FSE_CHROME, sonst übersprungen)
.venv\Scripts\python -m pytest

# Tests gegen data.geo.admin.ch (7): alle verwendeten STAC-Assets existieren und haben die erwartete Struktur
.venv\Scripts\python -m pytest -m network
```

Die Verarbeitung lässt sich nach einem Abbruch fortsetzen:

- Bereits verarbeitete Monate (CLOUDS) und Tage (SCL) werden übersprungen.
- `--force` berechnet alles neu.
- Alle Schwellenwerte stehen in `config/config.yaml` und werden erst im letzten Schritt angewendet. Eine Änderung erfordert keinen neuen Download.

## Ergebnisse

| Datei | Inhalt |
|---|---|
| `data/processed/<region>/cell_daily.parquet` | Status pro Zelle und Tag, Begründungs-Flags, geeignete Stunden (lokale Zeit) |
| `data/processed/<region>/cell_hourly.parquet` | CFC-Zellmittel, Sonnenhöhe und Zustand pro Stundenslot |
| `data/processed/<region>/snow_observations.parquet` | SCL-Tagesbeobachtungen: Abdeckung, Gültigkeit, Schneeanteil |
| `data/processed/<region>/snow_weekly.parquet` | Schneeanteil pro ISO-Woche |
| `data/processed/<region>/cells.geojson` | Rasterzellen (Zelle ∩ CH) in WGS84 |
| `data/processed/<region>/manifest.json` | Quellen mit Checksummen, Config-Hash, Bibliotheksversionen |
| `output/qc_report_<region>.md` | QC-Bericht |
| `output/flight_suitability_<region>.html` | Interaktive Karte (eine Datei, ca. 9 MB für die Schweiz) |

## Interaktive Karte

`output/flight_suitability_ch.html` per Doppelklick im Browser öffnen. Es braucht keinen Server und keine
Python-Umgebung; Leaflet und alle Daten sind eingebettet. Nur die swisstopo-Hintergrundkarte (WMTS) lädt aus
dem Internet. Neu erzeugen: `--steps web`.

| Funktion | Bedienung |
|---|---|
| Historische Heatmap | Ansicht „Heatmap“: Anteil geeigneter Tage pro Zelle, Zahl in der Zelle (abschaltbar mit „Werte“) |
| Jahr und Monat | Auswahl „Jahr“ und „Monat“ filtern Heatmap, Kennzahlen, Kalender und Export |
| Datum und Tageskarte | Datumsfeld oder ◀ ▶ (nur Saisontage); Ansicht „Tageskarte“ zeigt den Status jeder Zelle mit Farbe und Symbol |
| Rasterzellen | Klick wählt eine Zelle aus (nochmals klicken oder „Schweiz gesamt“ hebt die Auswahl auf) |
| Detailinformationen | Fläche, Gletscheranteil, Kennzahlen; für den gewählten Tag Begründung, Stundenwerte (lokale Zeit MEZ/MESZ), Sonnenhöhe, CFC und Schnee der ISO-Woche |
| Jahresvergleich, Monatsstatistik | Gestapelte Balken aller Status, Wert rechts = Anteil geeignet; Tabelle aufklappbar |
| Saisonkalender | Jahre × Saisontage; Klick auf einen Tag öffnet die Tageskarte |
| CSV-Export | Tagesstatus der Auswahl, Heatmap-Werte pro Zelle oder Stundenwerte (Zelle im Zeitraum bzw. alle Zellen am gewählten Tag) |

Die Auswahl steht in der Adresse (z. B. `…html#m=day&d=2023-08-21&c=E2600_N1175`); so lässt sich ein Zustand als
Lesezeichen speichern. Die Farben wurden auf Unterscheidbarkeit bei Farbsehschwächen geprüft (alle Paare);
„unbekannt“ ist zusätzlich schraffiert, und jeder Status trägt ein Symbol und eine Beschriftung.

Statuswerte:

- `geeignet`
- `ungeeignet_sonne`
- `ungeeignet_schnee`
- `ungeeignet_wolken`
- `unbekannt`

Begründungs-Flags (Bitmaske):

| Wert | Bedeutung |
|---|---|
| 1 | Sonne |
| 2 | Schnee |
| 4 | Wolken |
| 8 | CFC fehlt |
| 16 | Schnee unbekannt |

## Struktur

```
config/config.yaml      zentrale Konfiguration
src/fse/                grid, clouds, sun, s2_catalog, glaciers, snow, suitability, qc, export_web, io_utils, config
web/                    Vorlage, CSS und JavaScript der Karte; vendor/leaflet-1.9.4 (BSD-2-Clause)
scripts/run_pipeline.py Kommandozeile
tests/                  pytest
```

Quellen: MeteoSchweiz (CLOUDS, „Source: MeteoSwiss“); swisstopo (swissEO S2-SR v200, swissBOUNDARIES3D, swissTLM3D). Enthält modifizierte Copernicus-Sentinel-Daten.
