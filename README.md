# eMission-X Environmental Monitoring System (EMS)

An automated monitoring pipeline for **eMission-X gGmbH**. It pulls satellite and weather data per site, applies quality checks, and produces monthly 1-page PDF briefings and full monthly CSV databases.

## System overview

- **Sites** come from `data/emissionx_master.geojson` (20 sites, 43 parcels; parcels grouped by `site_id`).
- **Optical data:** Sentinel-2 (NDVI, NDMI) via Google Earth Engine, with SCL pixel-level cloud masking.
- **Radar data:** Sentinel-1 (VV, VH, VV-VH) via Google Earth Engine, DESCENDING orbit, always computed in parallel with S2.
- **Weather data:** eMission-X central weather API (`https://www.emission-x.eco/api/weather/v1`) for RADKLIM and RADOLAN, plus Bright Sky (`https://api.brightsky.dev/weather`) as a separate source.
- **Output:** one CSV (120 rows: 2017-01 to 2026-12) and one 1-page PDF per site, for the last fully completed month (UTC).

## Repository structure

- `config.json` — `project_id`, `output_dir`, `master_geojson`
- `data/emissionx_master.geojson` — site and parcel boundaries (source: ALKIS WFS, states MV / BB / SN / RP)
- `scripts/modular_pipeline.py` — full pipeline (all sites, writes CSV + PDF per site)
- `scripts/generate_pdf.py` — rebuilds PDFs from existing CSVs (no GEE, no network)
- `results/` — `results/<site_id>_monitoring_full.csv`, `results/<site_id>_report_YYYY-MM.pdf`, `results/run_metadata.json`
- `requirements.txt`, `Dockerfile`

## How to run

1. Set up Python 3.12 and install dependencies: `pip install -r requirements.txt`
2. Authenticate Google Earth Engine once: `earthengine authenticate` (or `ee.Authenticate()` in a notebook)
3. From the repo root: `python scripts/modular_pipeline.py`

The script skips a site if both `results/<site_id>_monitoring_full.csv` and `results/<site_id>_report_YYYY-MM.pdf` already exist. To force a re-run, add the site id to `FORCE_RERUN` at the top of the script.

To rebuild only the PDFs from the CSVs (no satellite calls): `python scripts/generate_pdf.py`

## CSV columns

Each row is one site × one month. Key groups:

**Site and period**
- `site_id`, `site_name`, `year`, `month`
- `geometry_area_m2` — area of the mapped polygon(s)
- `official_area_m2` — official book area from ALKIS

**Sentinel-2 (optical)**
- `NDVI_S2`, `NDMI_S2` — median over valid pixels in the site
- `S2_coverage_flag` — raw coverage class before the outlier check: High / Usable / Insufficient / No valid pixels / No data
- `S2_flag` — final flag after the outlier check (can differ from `S2_coverage_flag`)
- `S2_reason` — filled only when there is a problem
- `S2_valid_pct`, `S2_valid_px`, `S2_total_px`, `S2_acquisitions`
- `S2_resolution` — 10m NDVI / 20m NDMI
- `S2_cloud_mask` — SCL
- `S2_thresholds` — 80% High / 60% Usable / <60% Insufficient

**Sentinel-1 (radar)**
- `VV_S1`, `VH_S1`, `VV_minus_VH` (dB)
- `S1_flag` — OK / High incidence angle / Suspicious low backscatter / No data
- `S1_quality_note` — roughness/flooding not assessed (requires DEM/hydrology)
- `S1_season_flag` — Check snow/frozen (Nov–Feb)
- `S1_incidence_angle`, `S1_orbit`, `S1_pixels`, `S1_acquisitions`, `S1_resolution`

**Rainfall — three separate sources, never merged**
- `RADKLIM_mm`, `RADKLIM_coverage_pct`, `RADKLIM_valid_days`, `RADKLIM_null_days`, `RADKLIM_status`
- `RADOLAN_mm`, `RADOLAN_coverage_pct`, `RADOLAN_valid_days`, `RADOLAN_null_days`, `RADOLAN_status`
- `BRIGHTSKY_mm`, `BRIGHTSKY_coverage_pct`, `BRIGHTSKY_valid_days`, `BRIGHTSKY_null_days`, `BRIGHTSKY_last_day_covered`, `BRIGHTSKY_partial_month`

**Metadata**
- `api_release` — Weather API release id used for that row

## Quality rules (current values)

- **S2 cloud mask:** SCL mask on classes 3, 8, 9, 10 (cloud shadow, cloud medium/high probability, thin cirrus).
- **S2 scene-level filter:** CLOUDY_PIXEL_PERCENTAGE < 50.
- **S2 coverage thresholds:** ≥80% valid pixels = High; 60–80% = Usable; <60% = Insufficient; 0 valid pixels = No valid pixels; 0 acquisitions = No data.
- **Temporal outlier check:** per site, per month, across years (>=3 valid years): deviation from the same-month median > 0.25 in NDVI or NDMI → `S2_flag = Potential artifact`, values set to NaN.
- **S1 low backscatter check:** VV < -25 dB or VH < -30 dB → `S1_flag = Suspicious low backscatter`, values set to NaN.
- **S1 incidence angle > 45°** → `High incidence angle`.
- **Missing values** are NaN, never 0. Optical missing is never replaced from S1.
- **RADKLIM / RADOLAN / Bright Sky** are kept separate. Different methods and sources — they will not agree exactly.

## Status columns

`RADKLIM_status` and `RADOLAN_status`:
- `Full` — all days in month present, no gaps
- `Partial - gaps (Nd)` — the archive has the month, with N null days (DWD recommendation: leave gaps as gaps, do not fill from other sources)
- `Not released` — RADKLIM: year not yet published (usually released in spring)
- `Not available` — RADOLAN: before archive start (RADOLAN starts in 2025) or current month not yet complete

`BRIGHTSKY_last_day_covered` and `BRIGHTSKY_partial_month` show whether a Bright Sky month is a partial month (current month in progress), and up to which date it covers.

## Reading the PDF

Each PDF is one page for the reporting month (last fully completed month, UTC):
- **Latest Observations** — NDVI, NDMI, S2 flag; VV, VH, VV-VH, S1 flag; RADKLIM, RADOLAN, Bright Sky
- **Three-Year Comparison** — reporting month for reporting year and the two previous years; RADKLIM/RADOLAN cells carry status where relevant (`not yet released`, `26.2 mm (6d gap)`)
- **Gap notes** below the table when NDVI/NDMI is missing (S2 flag reason, e.g. `Insufficient coverage - 62/140 valid px`, `Potential artifact - outlier check`)
- **NDVI/NDMI 10-year trend chart** for the reporting month
- **Rainfall 10-year trend chart** — RADKLIM, RADOLAN, Bright Sky as separate series
- **Automated Summary (observations only)** — no ecological interpretation
- **Data quality footnote** — thresholds, flags, attribution

## Bright Sky handling

- Query uses `tz=UTC` so day boundaries match the UTC day we aggregate on.
- Forecast records are excluded: only timestamps ≤ now UTC are kept.
- Day with 0 valid hours → `precipitation_mm = NaN` (not 0).
- `coverage_pct = sum(valid_hours) / (days_in_month × 24) × 100`.
- `valid_days` = days with valid_hours > 0; `null_days` = days with valid_hours == 0.

## Caveats

- **Small sites** (roughly <20 pixels, e.g. Karnin 17, Kückenshagen 19, Dissen 7) have more noise; a single pixel shifts the median. Interpret small differences cautiously.
- **S1 in winter** — `S1_flag = OK` means the value passed technical quality checks, not that backscatter is ecologically interpretable in frozen or snow-covered conditions. Cross-check with `S1_season_flag` (Nov–Feb).
- **Thresholds** (outlier 0.25, S2 80/60, S1 -25/-30 dB) are provisional and chosen by eye. They may need per-site or per-season tuning if reference data becomes available.
- **Temporal outlier check** is a sanity check, not a rigorous anomaly detector. It can flag genuinely unusual weather months as `Potential artifact` along with corrupted values.
- **RADKLIM vs RADOLAN** — RADKLIM is the historical reference, RADOLAN is provisional for recent months while waiting for the next RADKLIM release (usually in spring). Once the new RADKLIM release is available, RADKLIM is the reference for the months it covers.

## Attribution

DWD CC BY 4.0, processed by eMission-X gGmbH; Bright Sky (DWD).

## Author

**Aamna Naveed**  
Scientific Monitoring & GIS Developer, eMission-X
