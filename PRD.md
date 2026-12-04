# Claude Code Auftrag: swisstopo Flight Suitability Explorer

Du bist ein erfahrener Python-Entwickler mit Schwerpunkt Geospatial Data Engineering, Fernerkundung, STAC, Cloud Optimized GeoTIFF, NetCDF und interaktive Webkarten.

## 1. Auftrag

Implementiere das Projekt gemäss der vollständigen fachlichen und technischen Spezifikation in `PRD.md`.

Das Ziel ist eine reproduzierbare Python-Datenverarbeitung, welche die meteorologische und astronomische Eignung der Schweiz für Luftbildbefliegungen in den Jahren 2021 bis 2025 berechnet und als interaktive HTML-Anwendung visualisiert.

Das PRD ist die verbindliche fachliche Grundlage. Verändere keine definierten Schwellenwerte oder Berechnungsregeln ohne explizite Begründung und Zustimmung.

## 2. Arbeitsweise

Arbeite in folgenden Phasen:

### Phase A: Repository und Datenquellen untersuchen

1. Untersuche das vorhandene Projektverzeichnis.
2. Lies das vollständige `PRD.md`.
3. Prüfe die verfügbaren MeteoSchweiz CLOUDS CFC Daten.
4. Untersuche die STAC Collection `ch.swisstopo.swisseo_s2-sr_v200`.
5. Identifiziere das konkrete SCL-Asset anhand realer STAC-Items.
6. Prüfe die historische Datenverfügbarkeit für 2021–2025.
7. Prüfe die NetCDF-Struktur, Variablennamen, Einheiten, Zeitdimensionen und NoData-Werte.
8. Ermittle das ungefähre Datenvolumen und den erwarteten Verarbeitungsaufwand.

Erstelle einen Bericht `DATA_AVAILABILITY.md`.

Wichtig: Gehe nicht davon aus, dass alle historischen Daten vollständig verfügbar sind. Prüfe dies anhand tatsächlicher STAC-Abfragen und Dateien.

### Phase B: Technisches Konzept

Erstelle einen konkreten Implementierungsplan mit:

- Python-Modulen.
- Datenfluss.
- Datenformaten.
- Downloadstrategie.
- Zwischenspeicherung.
- Speicherbedarf.
- Performanceüberlegungen.
- Qualitätskontrollen.

Prüfe insbesondere, wie die CLOUDS-NetCDF-Daten effizient räumlich auf das LV95-Raster aggregiert werden können.

Verwende für die Sentinel-2-Daten möglichst direktes COG-Streaming und lade ausschliesslich die SCL-Assets.

### Phase C: Implementierung

Implementiere die Lösung modular gemäss `PRD.md`.

Beachte:

- Einfache Python-Skripte.
- Keine unnötige Klassenarchitektur.
- Verständliche Funktionsnamen.
- Ausführliche Kommentare bei komplexen GIS-Berechnungen.
- Zentrale YAML-Konfiguration.
- Logging und Fehlerbehandlung.
- Fortschrittsanzeige.
- Wiederverwendung bereits verarbeiteter Daten.
- Fortsetzbare Verarbeitung nach Unterbrüchen.

Implementiere zuerst einen vollständigen End-to-End-Test für eine ausgewählte Region und einen kurzen Zeitraum.

Erst wenn dieser Test erfolgreich ist, erweitere die Verarbeitung auf die gesamte Schweiz und den vollständigen Zeitraum 2021–2025.

### Phase D: Interaktive Anwendung

Erstelle eine lokale HTML-Anwendung mit Leaflet.

Implementiere:

1. Historische Heatmap.
2. Auswahl eines einzelnen Datums.
3. Tageskarte der Eignung.
4. Auswahl von Jahr und Monat.
5. Jahresvergleich.
6. Monatsstatistik.
7. Anklickbare 25-km-Rasterzellen.
8. Detailinformationen zu jeder Rasterzelle.
9. Saisonkalender.
10. Datenexport als CSV.

Die HTML-Datei muss lokal geöffnet werden können. Die Analyseergebnisse sollen eingebettet oder in einer für lokale Nutzung geeigneten Form bereitgestellt werden. Keine laufende Python-Anwendung und keine Datenbank voraussetzen.

Verwende für die Hintergrundkarte einen geeigneten swisstopo-Kartenlayer.

### Phase E: Qualitätssicherung

Implementiere automatisierte Tests gemäss PRD.

Besonders wichtig:

- Keine Verwechslung zwischen fehlenden Daten und ungeeigneten Bedingungen.
- Korrekte Berücksichtigung von MEZ und MESZ.
- Keine Interpretation fehlender SCL-Daten als schneefrei.
- Korrekte Berechnung der drei gleichzeitig erforderlichen Eignungsbedingungen.
- Reproduzierbare Ergebnisse.

## 3. Verbindliche fachliche Regeln

Die folgenden Werte dürfen nicht eigenständig verändert werden:

- Untersuchungszeitraum: 2021–2025.
- Saison: 1. März bis 31. Oktober.
- Raster: 25 × 25 km.
- Projektion: EPSG:2056.
- CLOUDS CFC: maximal 10 %.
- Schneeanteil: maximal 5 %.
- Mindest-Sonnenhöhe: 35°.
- Mindestanzahl geeigneter Stunden: 3 pro Tag.
- Wolkenaggregation: räumlicher flächengewichteter Mittelwert.
- Schneeaggregation: arithmetischer Mittelwert der gültigen Beobachtungen innerhalb einer ISO-Kalenderwoche.
- Sonnenstandsberechnung: geometrisches Zentrum der Rasterzelle.
- SCL Schnee: Klasse 11.
- SCL Wasser: Klasse 6, separat behandeln.
- Fehlende Daten: Status unbekannt.

Die vorgeschlagene Mindestabdeckung der gültigen SCL-Landfläche von 70 % muss konfigurierbar sein.

## 4. Datenquellen

MeteoSchweiz CLOUDS:
https://opendatadocs.meteoswiss.ch/c-climate-data/c4-satellite-based-climate-data

CLOUDS Product Documentation:
https://www.meteoswiss.admin.ch/dam/jcr:f244aad3-da48-4ae5-95b6-f8c77ce209ae/ProdDoc_CLOUDS.pdf

swissEO S2-SR v200:
https://www.swisstopo.admin.ch/de/satellitenbilder-swisseo-s2-sr

STAC Collection:
https://data.geo.admin.ch/api/stac/v0.9/collections/ch.swisstopo.swisseo_s2-sr_v200/items

## 5. Technische Leitplanken

Bevorzuge:

- Python 3.11 oder eine mit den benötigten GIS-Bibliotheken kompatible Version.
- pystac-client
- xarray
- netCDF4
- rasterio
- rioxarray
- geopandas
- shapely
- numpy
- pandas
- pyarrow
- pvlib
- pyproj
- Leaflet

Vermeide unnötige Abhängigkeiten.

Nutze nach Möglichkeit vorhandene Geodaten und etablierte APIs. Erfinde keine STAC-Asset-Namen oder Downloadpfade.

## 6. Ergebnis

Das fertige Projekt muss enthalten:

- Vollständigen Python-Quellcode.
- Zentrale Konfiguration.
- requirements.txt.
- Automatisierte Tests.
- README.md mit Installations- und Ausführungsanleitung.
- DATA_AVAILABILITY.md.
- Dokumentation der Berechnungsmethoden.
- Analysedaten für 2021–2025.
- Interaktive HTML-Karte.

## 7. Wichtige Arbeitsregel

Beginne nicht sofort mit einer vollständigen Implementierung.

Starte mit Phase A und Phase B. Prüfe die tatsächliche Datenverfügbarkeit und erstelle einen technischen Umsetzungsplan.

Zeige mir anschliessend:

1. Welche Daten tatsächlich verfügbar sind.
2. Welche technischen Probleme erkannt wurden.
3. Welche Datenmengen zu erwarten sind.
4. Wie die Verarbeitung umgesetzt werden soll.
5. Welche fachlichen Annahmen noch bestätigt werden müssen.

Warte nach diesem Bericht auf meine Freigabe, bevor du mit der vollständigen Verarbeitung und Implementierung beginnst.

Arbeite danach schrittweise und überprüfe jede Phase mit Tests.

Erfinde keine Daten, Ergebnisse, Asset-Namen oder Produktinformationen. Wenn eine Datenquelle nicht wie erwartet funktioniert, dokumentiere das Problem und schlage eine nachvollziehbare Alternative vor.