# QGIS test set: NDMI and VV GeoTIFFs for Klein Breesen Moor and Klein Breesen Sued
# July 2025 and September 2026, 500 m buffer, UTM 32N, native 10 m
# Plus site boundaries as GeoJSON

import os
import json
import ee

with open('config.json', 'r', encoding='utf-8') as f:
    config = json.load(f)

PROJECT_ID = config.get("project_id", "emissionx-cloud")
MASTER_GEOJSON = config.get("master_geojson", "data/emissionx_master.geojson")
OUT_DIR = "qgis_test_set"

SITES = ["klein_breesen_moor", "klein_breesen_sued"]
MONTHS = [(2025, 7), (2026, 9)]
BUFFER_M = 500
CRS = "EPSG:32632"
SCALE = 10

CLOUDY_PIXEL_FILTER = 50
CLOUD_MASK_BAND = "SCL"
S1_ORBIT_PASS = "DESCENDING"

os.makedirs(OUT_DIR, exist_ok=True)
ee.Initialize(project=PROJECT_ID)

with open(MASTER_GEOJSON, 'r', encoding='utf-8') as f:
    master = json.load(f)

site_geoms = {sid: [] for sid in SITES}
for feat in master["features"]:
    sid = feat["properties"].get("site_id")
    if sid in site_geoms:
        site_geoms[sid].append(feat["geometry"]["coordinates"])

def to_ee_geom(coords_list):
    if len(coords_list) == 1:
        return ee.Geometry.Polygon(coords_list[0])
    return ee.Geometry.MultiPolygon(coords_list)

boundary_features = []
for sid in SITES:
    coords = site_geoms[sid]
    props = None
    for feat in master["features"]:
        if feat["properties"].get("site_id") == sid:
            props = feat["properties"]
            break
    geom_type = "Polygon" if len(coords) == 1 else "MultiPolygon"
    geom = {"type": geom_type, "coordinates": coords[0] if len(coords) == 1 else coords}
    boundary_features.append({
        "type": "Feature",
        "properties": {
            "site_id": sid,
            "site_name": props.get("site_name") if props else sid,
        },
        "geometry": geom,
    })

boundary_path = os.path.join(OUT_DIR, "site_boundaries.geojson")
with open(boundary_path, "w", encoding="utf-8") as f:
    json.dump({"type": "FeatureCollection", "features": boundary_features}, f, indent=2)
print(f"Saved boundaries: {boundary_path}")

def mask_s2_clouds(image):
    scl = image.select(CLOUD_MASK_BAND)
    return image.updateMask(scl.neq(3).And(scl.neq(8)).And(scl.neq(9)).And(scl.neq(10)))

def export_ndmi(site_id, area, buffered, year, month):
    start = f"{year}-{month:02d}-01"
    end = f"{year}-{month+1:02d}-01" if month < 12 else f"{year}-12-31"

    s2 = ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED') \
        .filterBounds(area).filterDate(start, end) \
        .filter(ee.Filter.lt('CLOUDY_PIXEL_PERCENTAGE', CLOUDY_PIXEL_FILTER)) \
        .select(['B8', 'B11', 'SCL']) \
        .map(mask_s2_clouds)

    img = s2.median().clip(buffered)
    ndmi = img.normalizedDifference(['B8', 'B11']).rename('NDMI')

    name = f"{site_id}_NDMI_{year}-{month:02d}"
    task = ee.batch.Export.image.toDrive(
        image=ndmi.toFloat(),
        description=name,
        folder="emissionx_qgis_test_set",
        fileNamePrefix=name,
        region=buffered,
        scale=SCALE,
        crs=CRS,
        maxPixels=1e9,
    )
    task.start()
    print(f"  Started: {name}")

def export_vv(site_id, area, buffered, year, month):
    start = f"{year}-{month:02d}-01"
    end = f"{year}-{month+1:02d}-01" if month < 12 else f"{year}-12-31"

    s1 = ee.ImageCollection('COPERNICUS/S1_GRD') \
        .filterBounds(area).filterDate(start, end) \
        .filter(ee.Filter.listContains('transmitterReceiverPolarisation', 'VV')) \
        .filter(ee.Filter.listContains('transmitterReceiverPolarisation', 'VH')) \
        .filter(ee.Filter.eq('orbitProperties_pass', S1_ORBIT_PASS)) \
        .select(['VV'])

    img = s1.median().clip(buffered)

    name = f"{site_id}_VV_{year}-{month:02d}"
    task = ee.batch.Export.image.toDrive(
        image=img.toFloat(),
        description=name,
        folder="emissionx_qgis_test_set",
        fileNamePrefix=name,
        region=buffered,
        scale=SCALE,
        crs=CRS,
        maxPixels=1e9,
    )
    task.start()
    print(f"  Started: {name}")

print("\nExporting layers to Google Drive folder 'emissionx_qgis_test_set'...")
for sid in SITES:
    area = to_ee_geom(site_geoms[sid])
    buffered = area.buffer(BUFFER_M).bounds()
    for year, month in MONTHS:
        export_ndmi(sid, area, buffered, year, month)
        export_vv(sid, area, buffered, year, month)

print("\nAll export tasks started.")
