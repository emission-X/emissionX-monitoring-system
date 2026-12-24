# Rainfall and Sentinel-1 association for Klein Breesen Moor and Klein Breesen Süd

## Scope

Two sites: Klein Breesen Moor (peatland) and Klein Breesen Süd (grassland), both in Mecklenburg-Vorpommern.

Rainfall source: RADKLIM (DWD RADKLIM_RW_2017.002) as the historical reference, read from the eMission-X central weather API.

Satellite sensor: Sentinel-1 (VV, VH), monthly medians.

## Method

- Rolling 30, 60 and 90-day rainfall totals computed from daily records. Window ends on the last day of the observation month (same-month alignment) or the last day of the previous month (lag 1).
- 90% valid days threshold per window (27/30, 54/60, 81/90). If fewer days are valid, the rolling total is NaN.
- Pearson correlation between monthly S1 values and rolling rainfall, filtered to months where `S1_usable_for_analysis = True`.
- Seasonal adjustment: the calendar-month mean (across years) is subtracted from both the S1 value and the rolling rainfall before correlation. Raw r and adjusted r are reported side by side.
- Autocorrelation: 30/60/90-day rolling windows overlap across consecutive months, so the two series are not independent. Newey-West HAC standard errors are used, with lag 0 (30d), 1 (60d), 2 (90d) matched to the window overlap.
- All results are monthly associations. Monthly S1 values are medians over multiple acquisitions in the month, and the month-end rainfall window can include rain that fell after some of those acquisitions. The results describe how monthly S1 relates to recent rainfall, not a per-acquisition or lagged-causation relationship.

## Results after seasonal adjustment

Seasonally adjusted correlations (calendar-month mean subtracted from both the S1 value and the rolling rainfall) with Newey-West HAC p-values. Both alignments side by side.

| Site | Sensor | Window | r same-month | r lag 1 | n |
|---|---|---|---|---|---|
| Klein Breesen Süd | VH | 90 d | 0.556 | 0.374 | 89 |
| Klein Breesen Süd | VV | 90 d | 0.526 | 0.283 | 89 |
| Klein Breesen Moor | VH | 90 d | 0.479 | 0.310 | 89 |
| Klein Breesen Moor | VV | 90 d | 0.354 | 0.331 | 89 |
| Klein Breesen Süd | VV | 60 d | 0.484 | 0.278 | 93 |
| Klein Breesen Süd | VH | 60 d | 0.445 | 0.290 | 93 |
| Klein Breesen Moor | VH | 60 d | 0.327 | 0.299 | 93 |
| Klein Breesen Moor | VV | 60 d | 0.334 | 0.227 | 93 |
| Klein Breesen Süd | VH | 30 d | 0.464 | 0.217 | 94 |
| Klein Breesen Süd | VV | 30 d | 0.414 | 0.282 | 94 |
| Klein Breesen Moor | VH | 30 d | 0.287 | 0.231 | 94 |
| Klein Breesen Moor | VV | 30 d | 0.228 | 0.266 | 94 |

All eight 60- and 90-day lag-1 correlations have HAC p < 0.05 after seasonal adjustment, as do the same-month ones.

The strongest associations were generally found with the 60- and 90-day windows. This is consistent across sensors, sites and alignments: at 60 and 90 days both VV and VH reach their highest r values, while 30-day correlations are weaker overall (r in the 0.22 to 0.46 range). The 30-day window still comes out ahead in a few comparisons (e.g. KB Süd VH same-month 30 d, r = 0.464, higher than its 60- and 90-day lag-1 values), which is why the wording is "generally" rather than absolute. Most 30-day correlations remain significant after HAC; one borderline case (KB Süd VH 30 d lag 1, HAC p = 0.074) is not significant.

Same-month alignment is generally stronger than lag 1.

## Notes on other rainfall sources

**RADOLAN vs RADKLIM.** On the 9 to 10 months where both are valid (RADOLAN starts in 2025), the two rolling series correlate at r = 0.985 to 0.996, and correlations with Sentinel-1 computed from either source differ by at most 0.062. RADKLIM is kept as the historical reference and RADOLAN is reported separately.

**Bright Sky and Goldberg.** Bright Sky's primary station for both sites is Goldberg (DWD 01694), via Bright Sky's source_id 207584. The monthly Bright Sky and direct Goldberg series correlate at r = 0.990 (n = 120). Goldberg is kept as a cross-check, not as a separate rainfall source in the main CSVs.

## Caveats

- Monthly S1 values are medians over multiple acquisitions. The month-end rainfall window can include rain after some of those acquisitions. Results are monthly associations, not per-acquisition.
- 30/60/90-day windows overlap across consecutive months. Newey-West HAC standard errors account for this, but the effective sample size is smaller than n for the longer windows.
- No multiple-comparisons correction across the correlation grid. The strongest results (HAC p < 0.001) are robust; borderline ones should be treated with care.

## Data files

- `results/correlation_results.csv` — full correlation grid (2 sites x 4 sensors x 3 windows x 2 alignments x 4 sources)
- `results/seasonality_check_solid.csv` — raw vs seasonal-adjusted correlations, with HAC p-values
- `results/matched_sample_solid.csv` — RADOLAN vs RADKLIM on matched months
- `results/klein_breesen_moor_monitoring_full.csv`, `results/klein_breesen_sued_monitoring_full.csv` — monthly site data
