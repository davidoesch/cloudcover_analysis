# Berechnungsmethoden – swisstopo Flight Suitability Explorer

Dieses Dokument beschreibt, wie die Eignung für Luftbildflüge berechnet wird, so wie es im Code umgesetzt ist
(Stand 4. Dezember 2026, Config-Hash `c5c37065eff6c48a`). Es richtet sich an Fachleute, welche die Ergebnisse
prüfen, interpretieren oder nachrechnen wollen.

- Verbindliche Regeln: `PRD.md`, Kapitel 3.
- Geprüfte Datenquellen: `DATA_AVAILABILITY.md`.
- Entscheide A1–A14: `IMPLEMENTATION_PLAN.md`, Abschnitt 14a. Der Plan war die Vorlage; wo er vom Code abweicht, gilt dieses Dokument.

## 1. Ergebnis in einem Satz

Für jede 25-km-Rasterzelle der Schweiz und jeden Tag vom 1. März bis 31. Oktober 2021–2025 gibt es einen von
fünf Status: **geeignet**, **ungeeignet – Sonnenstand**, **ungeeignet – Schnee**, **ungeeignet – Bewölkung**
oder **unbekannt**. Geeignet ist ein Tag nur, wenn alle drei Bedingungen gleichzeitig und nachweislich erfüllt
sind. Fehlende Daten führen nie zu „geeignet“.

## 2. Raum: Rasterzellen

| Grösse | Festlegung |
|---|---|
| Bezugssystem | LV95, EPSG:2056 |
| Raster | 25 × 25 km, Kanten auf Vielfachen von 25 km; E 2 475 000–2 850 000, N 1 075 000–1 300 000 |
| Zell-ID | linke untere Ecke in km, z. B. `E2600_N1175` |
| Bezugsfläche der Statistik | Zelle ∩ Landesgebiet (swissBOUNDARIES3D 2026-01, `tlm_landesgebiet`, `icc = CH`); Seen gehören dazu |
| Ausschluss | Zellen mit weniger als 1 % Schweizer Fläche (betrifft `E2525_N1100`, 0,03 km²) |
| Ergebnis | 95 Zellen, 41 291 km² |
| Punkt für den Sonnenstand | geometrisches Zentrum des **vollen** Quadrats, auch bei Randzellen |

## 3. Zeit

- **Saison:** 1. März bis 31. Oktober, beide inklusiv, 2021–2025: 1225 Saisontage.
- **Tag:** lokaler Kalendertag in `Europe/Zurich`. Die Stunden werden in MEZ (UTC+1) bzw. MESZ (UTC+2) ausgegeben.
- **Stundenslot:** CLOUDS-Stunde mit Zeitstempel hh:00 UTC. Sie ist das Mittel der vier SEVIRI-Scans hh:00–hh:45 UTC; bestätigt durch den Kreuzvergleich in Abschnitt 9.
- **Zugeordneter Zeitpunkt:** Jeder Slot wird zur Slotmitte hh:30 UTC ausgewertet, und zwar für den Sonnenstand und für die Tageszuordnung.
- **Ausgewertete Slots:** 04–17 UTC. Ein Test stellt sicher, dass ausserhalb dieses Fensters an keinem Ort der Schweiz und an keinem Saisontag die Sonne 35° erreicht.
- **Sommerzeit:** Alle Slots im Fenster liegen am selben lokalen Kalendertag, auch an den Umstellungstagen. Getestet für 2021 und 2025.

## 4. Bewölkung (MeteoSchweiz CLOUDS CFC)

**Daten:**
- STAC-Collection `ch.meteoschweiz.ogd-satellite-derived-grid`, Item `archive-ch`, Assets `…msg.cfc.h_ch02.lonlat_YYYYMM…nc`.
- Eine NetCDF-Datei pro Monat, 40 Monate, alle in Produktversion v4.2.0.
- Variable `CFC` in %, Gitter 1/48° in WGS84, 103 × 241 Pixel.
- Die Dateien werden mit STAC-Checksumme geladen.

**Flächengewichteter Zellmittelwert (PRD):**

1. Jedes CFC-Pixel wird als Polygon aus seinen Kanten gebildet (Zentrum ± 1/96°). Die Kanten werden verdichtet (8 Punkte pro Kante) und exakt nach LV95 transformiert.
2. Das Gewicht eines Pixels für eine Zelle ist seine Schnittfläche mit Zelle ∩ CH, normiert auf die Summe 1:

   `w(p, z) = Fläche(Pixel p ∩ Zelle z ∩ CH) / Σ_p Fläche(Pixel p ∩ Zelle z ∩ CH)`

3. Das Zellmittel einer Stunde ist `CFC(z, t) = Σ_p w(p, z) · CFC(p, t)`. Pro Zelle tragen 9–204 Pixel bei.

**Fehlende Stunden:** Eine Stunde gilt für eine Zelle als fehlend, wenn mindestens einer dieser Fälle zutrifft:

| Fall | Erkennung |
|---|---|
| `absent` | Zeitschritt fehlt in der Datei |
| `fill` | ganzes Feld ohne Daten |
| `duplicate` | Feld bitgenau identisch mit der direkt vorangehenden Stunde; deutet auf eine Persistenz-Füllung einer Lücke hin |
| Pixel fehlt | mindestens ein beitragendes Pixel ohne Wert |

Im letzten Fall wird bewusst nicht auf die übrigen Pixel umgewichtet: Ein Teilfeld könnte sonst als wolkenfrei erscheinen.

**Umfang:** 3 754 von 699 331 Zellstunden mit Sonne ≥ 35° haben keinen CFC-Wert (0,5 %). Die meisten liegen im Mai/Juni 2021.

## 5. Sonnenstand

- Bibliothek: pvlib, `solarposition.get_solarposition`, Spalte `elevation`.
- Verwendet wird die geometrische Sonnenhöhe ohne Refraktion; bei 35° beträgt der Unterschied etwa 0,02°.
- Ort und Zeit: Zentrum des vollen Quadrats (WGS84), Slotmitte hh:30 UTC.
- Eine Stunde erfüllt die Sonnenbedingung bei einer Sonnenhöhe von mindestens 35°.
- Gelände wird nicht berücksichtigt: Abschattung durch Berge fliesst nicht ein (Abschnitt 11).

## 6. Schnee (swissEO S2-SR v200, Scene Classification Layer)

**Daten:**
- Collection `ch.swisstopo.swisseo_s2-sr_v200`, nur das Asset `*_scl_20m.tif`: COG, uint8, 20 m, EPSG:2056.
- Ausgewertet werden 855 Items an 801 Tagen, das ist die Saison erweitert auf ganze ISO-Wochen.
- Gelesen wird nur die volle Auflösung, per HTTP-Range-Streaming. Die Übersichtsstufen der COGs sind nicht klassentreu.
- Die Zellkanten liegen exakt auf dem 20-m-Gitter; ein Pixel gehört zur Zelle, wenn sein Zentrum in Zelle ∩ CH liegt.

**Tagesbeobachtung pro Zelle:**

1. **Mehrere Orbits mischen:** Gibt es am selben Tag mehrere Orbits, werden sie pixelweise gemischt. Ein gültiger Pixel (Klassen 4, 5, 6, 11) hat Vorrang vor einem ungültigen, dieser vor NoData (0). Bei Gleichstand gilt das Item mit der kleineren Item-ID. Das ergibt eine Reihenfolge, die nicht vom Lauf abhängt.
2. **Klassen zählen** innerhalb von Zelle ∩ CH: `n_k` für die Klassen k = 0…11, dazu `n_mask` = Anzahl Pixel in Zelle ∩ CH. Werte über 11 führen zum Abbruch.
3. **Gletscher abziehen (Entscheid A14):** Die Pixel der Gletschermaske (Abschnitt 6a) werden vor allen Quotienten von `n_k` und `n_mask` abgezogen.
4. Kennzahlen:

| Grösse | Formel |
|---|---|
| Abdeckung | `(n_4 + n_5 + n_6 + n_11) / n_mask` (Land und Wasser, Entscheid A7) |
| gültig | Abdeckung ≥ 0,70 (konfigurierbar, `thresholds.min_scl_coverage`) und `n_4 + n_5 + n_11 > 0` |
| Schneeanteil | `n_11 / (n_4 + n_5 + n_11)` in %; Wasser (6) zählt nicht mit |

Ungültig sind die Klassen:
- 0 NoData
- 1 gesättigt/defekt
- 2 dunkle Fläche/Schatten
- 3 Wolkenschatten
- 7 unklassifiziert
- 8, 9 Wolken
- 10 dünne Cirrus

**Wochenwert:**
- Er ist das arithmetische Mittel der Schneeanteile aller gültigen Tagesbeobachtungen der Zelle in der ISO-Kalenderwoche (PRD).
- Es wird pro Beobachtung gemittelt, nicht über alle Pixel der Woche gepoolt.
- Tage derselben ISO-Woche ausserhalb der Saison (Februar, November) zählen mit.
- Ohne gültige Beobachtung bleibt die Woche **unbekannt**. Es gibt keine zeitliche Interpolation und keine Übernahme aus Nachbarwochen.
- Jeder Saisontag erhält den Wochenwert seiner ISO-Woche.

### 6a. Gletschermaske (Entscheid A14, Abweichung vom PRD mit Zustimmung)

**Warum:** Die SCL-Klasse 11 umfasst Schnee und Eis. Acht hochalpine Zellen lagen deshalb das ganze Jahr über 5 % und hatten in fünf Jahren keinen einzigen geeigneten Tag.

**Quelle:**
- swissTLM3D, Ausgabe `swisstlm3d_2021-04`, Bodenbedeckung, Objektart `Gletscher`: 8 337 Polygone, 1 010 km².
- Gewählt ist die Ausdehnung vom Beginn des Zeitraums. Gletscher schrumpfen, diese Fläche deckt also das Eis aller Jahre ab.

**Wirkung:**
- Abdeckung und Schneeanteil beziehen sich auf Zelle ∩ CH ohne Gletscher.
- Die 5-%-Grenze misst damit saisonalen Schnee ausserhalb der Gletscher.
- Ob ein Gletscher selbst schneebedeckt ist, fliesst nicht ein.

**Umschalten:** Die SCL-Zählungen enthalten beide Varianten. `glaciers.exclude: false` stellt die wörtliche PRD-Regel ohne neues Lesen der Bilder wieder her.

## 7. Tageslogik

**Stundenzustand pro Zelle (Slot):**

| Zustand | Bedingung |
|---|---|
| geeignet | Sonnenhöhe ≥ 35° **und** CFC bekannt **und** CFC ≤ 10 % |
| unbekannt | Sonnenhöhe ≥ 35° und CFC fehlt |
| ungeeignet | sonst (Sonne zu tief oder CFC > 10 %) |

**Tagesstatus**, mit k = 3 zusammenhängenden Stunden (Entscheid A4; alle Grenzen inklusiv, A5). Die erste zutreffende Zeile gilt:

| # | Bedingung | Status |
|---|---|---|
| 1 | längste Folge von Stunden mit Sonnenhöhe ≥ 35° ist kürzer als k | ungeeignet – Sonnenstand |
| 2 | Wochen-Schneeanteil bekannt und > 5 % | ungeeignet – Schnee |
| 3 | auch wenn alle unbekannten Stunden geeignet wären, gibt es keine Folge von k Stunden | ungeeignet – Bewölkung |
| 4 | Folge von ≥ k nachweislich geeigneten Stunden **und** Schnee bekannt ≤ 5 % | geeignet |
| 5 | alle übrigen Fälle | unbekannt |

**Eigenschaften der Logik** (durch Tests abgesichert, Abschnitt 10):

- Die drei Bedingungen müssen gleichzeitig gelten. Die k Stunden müssen zusammenhängen, und in jeder dieser Stunden müssen Sonne und Bewölkung passen.
- „Unbekannt“ entsteht nur, wenn die fehlenden Daten das Ergebnis tatsächlich entscheiden würden:
  - Werden sie günstig ergänzt (CFC 0 %, Schnee 0 %), wird der Tag geeignet.
  - Werden sie ungünstig ergänzt, wird er ungeeignet.
- Ein entschiedener Status hängt nie von fehlenden Daten ab:
  - „geeignet“ bleibt „geeignet“, „ungeeignet“ bleibt „ungeeignet“.
  - Die angezeigte **Hauptursache** ist die erste *bekannte* Ursache in der Reihenfolge Sonne → Schnee → Bewölkung. Beispiel: Ist die Bewölkung sicher zu hoch und der Schnee unbekannt, lautet der Status „ungeeignet – Bewölkung“. Wäre der Schnee bekannt und > 5 %, hiesse er „ungeeignet – Schnee“.
  - Alle zutreffenden Ursachen stehen zusätzlich in `reason_flags`.

| Flag | Bedeutung |
|---|---|
| 1 | Sonnenstand: weniger als k zusammenhängende Stunden ≥ 35° |
| 2 | Schnee: Wochenwert > 5 % |
| 4 | Bewölkung: keine k zusammenhängenden Stunden möglich |
| 8 | mindestens eine Stunde mit Sonne ≥ 35° ohne CFC |
| 16 | Wochen-Schneewert unbekannt |

## 8. Fehlende Daten: Übersicht

| Situation | Behandlung | Folge |
|---|---|---|
| CFC-Stunde fehlt (Lücke, Füllwert, Duplikat, fehlendes Pixel) | Stunde „unbekannt“ | Tag „unbekannt“, ausser Sonne, Schnee oder die übrigen Stunden entscheiden ihn sicher |
| SCL: kein Mosaik, NoData, Abdeckung < 70 %, nur Wasser | keine gültige Beobachtung | zählt nicht zum Wochenmittel |
| Woche ohne gültige Beobachtung | Schnee unbekannt | Tag höchstens „unbekannt“, nie „geeignet“ |
| Sonnenstand | immer berechenbar | nie unbekannt |

In allen Auswertungen und in der Karte wird „unbekannt“ separat ausgewiesen. Es fliesst weder in „geeignet“ noch in „ungeeignet“ ein.

## 9. Qualitätskontrollen der Daten (QC-Bericht `output/qc_report_ch.md`)

- **Flächengewichte:** Pro Zelle summieren sie sich auf 1,000000. Das CFC-Raster deckt jede Zelle vollständig ab. Die CH-Fläche von 41 291 km² entspricht der amtlichen Landesfläche.
- **Zeitachse CLOUDS:**
  - Methode: Aus den Stundenwerten berechnete Pixel-Tagesmittel werden für alle 40 Monate mit dem offiziellen Tagesprodukt `cfc.d_ch02` verglichen.
  - Ergebnis: Die Abweichung ist bei 0 h Verschiebung minimal und kleiner als bei ±1 h. Sie beträgt höchstens 1 % (Rundung des offiziellen Produkts auf ganze Prozent).
  - Schluss: Damit sind UTC und Slotbeginn bestätigt.
- **Fehlende Zeitschritte:** Sie werden pro Monat nach Grund aufgelistet, ebenso alle betroffenen Stunden mit Sonne ≥ 35°.
- **SCL:**
  - Pro Zelle: Anzahl Szenen, gültige Beobachtungen, mittlere Abdeckung, Wochen ohne Wert.
  - Pro Monat: Anteil der Zelltage ohne gültigen Schneewert. Er liegt je nach Monat bei 11–82 %.
  - Saisontage ohne Mosaik: 438 von 1225, laut `dates_with_no_imagery.csv`.
- **Gletscher:** Gletscheranteil pro Zelle. Dazu der kleinste Schneeanteil Juli–September und die geeigneten Tage, jeweils mit und ohne Gletschermaske.

## 10. Automatisierte Tests

Mit `pytest` laufen 80 Tests ohne Netzwerk. Mit `pytest -m network` laufen 7 weitere Tests gegen data.geo.admin.ch.

| PRD-Anforderung (Phase E) | Tests |
|---|---|
| keine Verwechslung von fehlenden Daten und ungeeigneten Bedingungen | `test_reference_logic.py`: Vergleich mit einer unabhängigen Schleifen-Referenz an 2 040 zufälligen Zelltagen (fester Seed); Stabilität entschiedener Status beim Auffüllen fehlender Daten; „unbekannt“ ist echt unentschieden. Dazu `test_suitability.py` (fehlende CFC, fehlende Zeilen) und `test_clouds.py` (fehlendes Pixel ⇒ Zelle fehlt, Duplikate) |
| MEZ und MESZ | `test_qa.py`: Umstellungstage 2021 und 2025, lokale Stunden, Zeitfenster deckt alle Stunden ≥ 35° ab. Dazu `test_suitability.py::test_local_time_dst`, `test_config_sun.py` und `test_web.py` (Stunden-CSV in MEZ/MESZ) |
| fehlende SCL-Daten nie schneefrei | `test_qa.py::test_missing_scl_never_snow_free`: ganze Kette Zählung → Woche → Tag für NoData, Abdeckung < 70 %, Schatten/Wolken, nur Wasser, Woche ohne Szene. Dazu `test_snow.py` (Abdeckung, Wasser, Gletscher) |
| drei Bedingungen gleichzeitig | `test_reference_logic.py::test_suitable_requires_all_three_conditions`, `test_suitability.py` (zusammenhängend, gleichzeitig mit hoher Sonne, Grenzwerte inklusiv) |
| reproduzierbare Ergebnisse | `test_qa.py::test_stored_results_reproducible`: Schnee-Wochenwerte und alle 116 375 Zelltage aus den Zwischenprodukten neu berechnet, identisch mit den gespeicherten Ergebnissen. Dazu `test_config_hash_stable_and_sensitive`, Unabhängigkeit von der Zeilenreihenfolge, wiederholter Lauf identisch |
| keine erfundenen Asset-Namen | `test_sources_network.py`: alle 40 CFC-Monate, Tagesprodukt, Struktur der NetCDF, SCL als 20-m-COG in LV95, Boundaries- und Gletscher-Asset |
| Web-Karte zeigt die Pipeline-Ergebnisse | `test_web.py`: Kodierung der Daten und CSV-Export im Browser gegen die Python-Werte; dieser Test wird ohne Chromium übersprungen |

## 11. Reproduzierbarkeit

- **Manifest:** `data/processed/<region>/manifest.json` enthält:
  - alle Eingangsdateien mit URL und STAC-Checksumme (CFC, SCL)
  - Herkunft von Landesgrenze und Gletschermaske
  - Schwellenwerte und Config-Hash
  - Bibliotheksversionen
- **Config-Hash:** Er wird über alle fachlich relevanten Konfigurationsteile gebildet: Zeitraum, Zeitzone, Raster, Schwellenwerte, SCL-Klassen, Sonnenstand, Gletscher. Technische Einstellungen ändern ihn nicht.
- **Determinismus:**
  - Die Verarbeitung ist deterministisch: feste Mischreihenfolge der Orbits, Sortierung nach IDs, keine Zufallsanteile.
  - Wiederholte Läufe liefern identische Ergebnisse.
- **Fortsetzbarkeit:**
  - Zwischenprodukte werden atomar geschrieben, pro Monat (CLOUDS) und pro Tag (SCL).
  - Ein abgebrochener Lauf setzt fort.
  - Schwellenwerte wirken erst im letzten Schritt; eine Änderung braucht keinen neuen Download.

## 12. Grenzen und bekannte Einschränkungen

- **Massstab:** Ein Zellmittel CFC ≤ 10 % bedeutet nicht, dass jeder Teil der 625 km² wolkenfrei ist. Lokale Wolken können unter dem Mittel verschwinden. Umgekehrt kann ein Teil der Zelle fliegbar sein, obwohl die Zelle als bewölkt gilt.
- **Gelände:** Die Sonnenhöhe ist astronomisch, ohne Horizont. In tiefen Tälern ist die direkte Besonnung später und kürzer, als es 35° am Zellzentrum nahelegen.
- **Randzellen:** Der Sonnenstand gilt für das Zentrum des vollen Quadrats. Bei Zellen mit kleinem CH-Anteil kann dieser Punkt im Ausland liegen. Der Unterschied beträgt höchstens rund 0,2° Sonnenhöhe.
- **Wolkenmaske der Satellitendaten:**
  - CFC stammt aus MSG/SEVIRI, mit einem Pixel von etwa 1,6 × 2,3 km.
  - Persistenz-Füllungen werden nur erkannt, wenn das Feld bitgenau gleich ist.
- **Schnee:**
  - Beobachtungen gibt es nur an Tagen mit Sentinel-2-Überflug und ausreichend klarer Sicht. An 11–82 % der Zelltage (je nach Monat) fehlt ein gültiger Wochenwert.
  - Schattenklassen (2, 3) gelten als ungültig. Schnee in schattigen Nordhängen fehlt deshalb in Zähler und Nenner; der Schneeanteil kann im Frühling unterschätzt sein.
  - Ab 2025 ergänzt Sentinel-2C die Beobachtungen, die Datendichte ist dann höher.
  - Das Wochenmittel glättet Neuschneeereignisse innerhalb der Woche.
- **Gletschermaske:** Sie ist statisch (2021) und folgt dem TLM-Nachführungszyklus. Toteis oder schuttbedeckte Gletscherteile ausserhalb der Polygone zählen weiter als Schnee, wenn das SCL sie als Klasse 11 einstuft.
- **Herkunft der Klassifikationen:** Das SCL stammt aus ESA Sen2Cor. swissEO verwendet für die Wolkenmaske der Reflexionsbilder ein anderes Verfahren (OmniCloudMask). Die beiden Masken können sich unterscheiden.

## 13. Kennzahlen des Gesamtlaufs (2021–2025, 95 Zellen, 116 375 Zelltage)

| Status | Anteil |
|---|---|
| geeignet | 9,2 % |
| ungeeignet – Bewölkung | 61,9 % |
| ungeeignet – Schnee | 13,6 % |
| ungeeignet – Sonnenstand | 11,7 % |
| unbekannt | 3,7 % |

**Nach Jahr:**

| Jahr | geeignet |
|---|---|
| 2021 | 6,2 % |
| 2022 | 13,5 % |
| 2023 | 8,7 % |
| 2024 | 4,1 % |
| 2025 | 13,3 % |

**Nach Monat:** Am besten ist der August (19,8 %). Im Oktober sind die meisten Tage wegen des tiefen Sonnenstands ungeeignet, nur 0,5 % sind geeignet.

Details pro Zelle stehen im QC-Bericht und in der interaktiven Karte `output/flight_suitability_ch.html`.
