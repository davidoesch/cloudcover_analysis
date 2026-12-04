# QC-Bericht – Region `test`

Erstellt: 2026-12-04T09:28:15 · Config-Hash `c5c37065eff6c48a` · Zeitraum 2023-04-01 – 2023-04-30 (30 Saisontage)

## Rasterzellen

- 4 Zellen, CH-Fläche total 2500 km²
- CH-Anteil pro Zelle: 1.000 – 1.000
- CFC-Pixel pro Zelle: 192 – 204; Gewichtssummen 1.000000 – 1.000000; Abdeckung durch das CFC-Raster 1.000000 – 1.000000

## MeteoSchweiz CLOUDS CFC

| Monat | Zeitschritte | Version | Tagslots fehlend | Gründe | Duplikate (alle Stunden) |
|---|---|---|---|---|---|
| 2023-04 | 720/720 | v4.2.0 | 0 | – | 0 |

- Stunden mit Sonne ≥ 35.0° ohne gültige CFC (Zelle × Stunde): 0 von 778

### Kreuzvergleich mit dem offiziellen Tagesprodukt `cfc.d_ch02`

| month | mean_abs_diff_m1h | mean_abs_diff_0h | days | max_abs_diff_0h | mean_abs_diff_p1h | ok |
|---|---|---|---|---|---|---|
| 2023-04 | 1.515 | 0.248 | 30 | 0.75 | 1.562 | True |

Erwartung: minimale Abweichung bei 0 h Verschiebung, Rest ≤ 1 % durch die Rundung des offiziellen Tagesprodukts auf ganze Prozent. Das bestätigt die Zeitachse (UTC, Slotbeginn).

## Sonnenstand

- Tage mit ≥ 3 zusammenhängenden Stunden Sonne ≥ 35.0°: 30 – 30 von 30 pro Zelle

## swissEO S2-SR v200 SCL

- 17 Items an 17 Tagen (2023-03-27 – 2023-04-29, pro Saison auf ganze ISO-Wochen erweitert)
- Saisontage ohne Mosaik laut `dates_with_no_imagery.csv` (15 von 30): cloudy: 9, No candidate scene: 6

| cell_id | Szenen | gueltig | Abdeckung_median | Wochen | Wochen_ohne_Wert |
|---|---|---|---|---|---|
| E2600_N1150 | 13 | 1 | 0.069 | 5 | 4 |
| E2600_N1175 | 13 | 2 | 0.046 | 5 | 4 |
| E2625_N1150 | 13 | 4 | 0.121 | 5 | 2 |
| E2625_N1175 | 13 | 2 | 0.139 | 5 | 4 |

### Zelltage ohne gültigen Schneewert (%)

| month | ohne_Schneewert_pct |
|---|---|
| 2023-04 | 65.0 |

### Wochenwerte Schnee

| cell_id | iso_year | iso_week | n_scenes | snow_pct | n_obs | obs_dates |
|---|---|---|---|---|---|---|
| E2600_N1150 | 2023 | 13 | 2 |  | 0 |  |
| E2600_N1150 | 2023 | 14 | 3 | 34.86 | 1 | 2023-04-09 |
| E2600_N1150 | 2023 | 15 | 3 |  | 0 |  |
| E2600_N1150 | 2023 | 16 | 2 |  | 0 |  |
| E2600_N1150 | 2023 | 17 | 3 |  | 0 |  |
| E2600_N1175 | 2023 | 13 | 2 |  | 0 |  |
| E2600_N1175 | 2023 | 14 | 3 | 0.35 | 2 | 2023-04-04,2023-04-09 |
| E2600_N1175 | 2023 | 15 | 3 |  | 0 |  |
| E2600_N1175 | 2023 | 16 | 2 |  | 0 |  |
| E2600_N1175 | 2023 | 17 | 3 |  | 0 |  |
| E2625_N1150 | 2023 | 13 | 2 |  | 0 |  |
| E2625_N1150 | 2023 | 14 | 3 | 62.75 | 2 | 2023-04-06,2023-04-09 |
| E2625_N1150 | 2023 | 15 | 3 |  | 0 |  |
| E2625_N1150 | 2023 | 16 | 2 | 67.01 | 1 | 2023-04-19 |
| E2625_N1150 | 2023 | 17 | 3 | 62.48 | 1 | 2023-04-26 |
| E2625_N1175 | 2023 | 13 | 2 |  | 0 |  |
| E2625_N1175 | 2023 | 14 | 3 | 26.44 | 2 | 2023-04-06,2023-04-09 |
| E2625_N1175 | 2023 | 15 | 3 |  | 0 |  |
| E2625_N1175 | 2023 | 16 | 2 |  | 0 |  |
| E2625_N1175 | 2023 | 17 | 3 |  | 0 |  |

## Gletschermaske (Entscheid B)

- Quelle: ch.swisstopo.swisstlm3d/swisstlm3d_2021-04, Objektart „Gletscher“, 8337 Polygone, 1010.254 km² (ganzer Datensatz)
- Gletscherfläche in den Zellen: 77.9 km² in 2 Zellen
- Aktive Variante: Gletscher ausgenommen; die Vergleichsspalten zeigen die andere Variante

Zellen mit ≥ 0,5 % Gletscheranteil (Schnee in %, geeignete Tage 2021–2025):

| cell_id | glacier_km2 | Gletscher_% | Schnee_min_JulSep_ohne_Gl | Schnee_min_JulSep_mit_Gl | geeignet_ohne_Gl | geeignet_mit_Gl |
|---|---|---|---|---|---|---|
| E2625_N1150 | 77.639 | 12.42 |  |  | 0 | 0 |

- Geeignete Zelltage total: 2 (ohne_Gl) gegenüber 2 (mit_Gl)

## Eignung (Tage pro Zelle)

| cell_id | geeignet | ungeeignet_wolken | ungeeignet_schnee | unbekannt |
|---|---|---|---|---|
| E2600_N1150 | 0 | 22 | 7 | 1 |
| E2600_N1175 | 2 | 28 | 0 | 0 |
| E2625_N1150 | 0 | 9 | 21 | 0 |
| E2625_N1175 | 0 | 23 | 7 | 0 |
