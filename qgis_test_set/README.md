# QGIS test set

Rasters covering Klein Breesen Moor and Klein Breesen Süd, July 2025 and September 2026.

## Contents

- 8 GeoTIFFs (2 sites x 2 months x 2 metrics):
  - `klein_breesen_moor_NDMI_2025-07.tif`
  - `klein_breesen_moor_VV_2025-07.tif`
  - `klein_breesen_moor_NDMI_2026-09.tif`
  - `klein_breesen_moor_VV_2026-09.tif`
  - `klein_breesen_sued_NDMI_2025-07.tif`
  - `klein_breesen_sued_VV_2025-07.tif`
  - `klein_breesen_sued_NDMI_2026-09.tif`
  - `klein_breesen_sued_VV_2026-09.tif`
- `site_boundaries.geojson` — one Polygon per site

## Raster properties

- **CRS:** EPSG:32632 (UTM zone 32N)
- **Resolution:** 10 m pixel grid
- **Extent:** each raster covers the site polygon plus a 500 m buffer
- **NoData:** -9999 (also in the GeoTIFF nodata tag)
- **Value type:** float32

## Sources and processing

- **NDMI:** Sentinel-2 Surface Reflectance (`COPERNICUS/S2_SR_HARMONIZED`), monthly median over all acquisitions, SCL cloud-masked (classes 3, 8, 9, 10). NDMI = (B8 - B11) / (B8 + B11).
- **VV:** Sentinel-1 GRD (`COPERNICUS/S1_GRD`), DESCENDING orbit, monthly median over all acquisitions, VV band (dB).
- **Resampling note:** NDMI is exported on a 10 m grid. B8 is native 10 m, B11 is native 20 m. GEE resamples B11 to the 10 m grid using default nearest-neighbour resampling before the NDMI calculation. The VV band is native 10 m.

## Site boundaries

- **Klein Breesen Moor:** Polygon, valid.
- **Klein Breesen Süd:** Polygon, dissolved from the two source parcels in the master GeoJSON (flurstueck 239 and 240), valid.

## Value ranges

- NDMI: roughly -0.4 to 0.6
- VV: roughly -25 to -3 dB
- ~8% of pixels per raster are NoData
