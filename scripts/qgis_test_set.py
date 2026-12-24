# QGIS test set: NDMI and VV GeoTIFFs for Klein Breesen Moor and Klein Breesen Sued
# July 2025 and September 2026, 500 m buffer, UTM 32N, native 10 m, NoData = -9999
# Plus site boundaries as GeoJSON (valid Polygons).

import os
import json
import ee
from shapely.geometry import shape, mapping, MultiPolygon
from shapely.validation import make_valid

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
NODATA = -9999

CLOUDY_PIXEL_FILTER = 50
CLOUD_MASK_BAND = "SCL"
S1_ORBIT_PASS = "DESCENDING"

os.makedirs(OUT_DIR, exist_ok=True)
ee.Initialize(project=PROJECT_ID)

with open(MASTER_GEOJSON, 'r', encoding='utf-8') as f:
    master = json.load(f)

site_geoms = {sid: [] for sid in SITES}
site_props = {}
for feat in master["features"]:
    sid = feat["properties"].get("site_id")
    if sid in site_geoms:
        site_geoms[sid].append(feat["geometry"]["coordinates"])
        if sid not in site_props:
            site_props[sid] = feat["properties"]

def to_ee_geom(coords_list):
    if len(coords_list) == 1:
        return ee.Geometry.Polygon(coords_list[0])
    return ee.Geometry.MultiPolygon(coords_list)

# --- Boundary: valid Polygons via shapely ---
def extract_polys(geom):
    if geom.geom_type == "Polygon":
        return [geom]
    if geom.geom_type == "MultiPolygon":
        return list(geom.geoms)
    if geom.geom_type == "GeometryCollection":
        polys = []
        for g in geom.geoms:
            polys.extend(extract_polys(g))
        return polys
    return []

def clean_geom(shapely_geom):
    if not shapely_geom.is_valid:
        shapely_geom = make_valid(shapely_geom)
    polys = extract_polys(shapely_geom)
    if len(polys) == 1:
        return polys[0]
    if len(polys) > 1:
        return MultiPolygon(polys)
    return shapely_geom

boundary_features = []
for sid in SITES:
    coords = site_geoms[sid]
    if len(coords) == 1:
        geom_dict = {"type": "Polygon", "coordinates": coords[0]}
    else:
        geom_dict = {"type": "MultiPolygon", "coordinates": coords}
    shapely_geom = shape(geom_dict)
    cleaned = clean_geom(shapely_geom)
    print(f"Boundary {sid}: {shapely_geom.geom_type} -> {cleaned.geom_type}, valid={cleaned.is_valid}")
    boundary_features.append({
        "type": "Feature",
        "properties": {
            "site_id": sid,
            "site_name": site_props[sid].get("site_name", sid),
        },
        "geometry": mapping(cleaned),
    })

boundary_path = os.path.join(OUT_DIR, "site_boundaries.geojson")
with open(boundary_path, "w", encoding="utf-8") as f:
    json.dump({"type": "FeatureCollection", "features": boundary_features}, f, indent=2)
print(f"Saved boundaries: {boundary_path}")

# --- Raster export ---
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

    # NoData: fill masked pixels with NODATA value
    ndmi_filled = ndmi.unmask(NODATA).toFloat()

    name = f"{site_id}_NDMI_{year}-{month:02d}"
    task = ee.batch.Export.image.toDrive(
        image=ndmi_filled,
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
    vv_filled = img.unmask(NODATA).toFloat()

    name = f"{site_id}_VV_{year}-{month:02d}"
    task = ee.batch.Export.image.toDrive(
        image=vv_filled,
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
print("Note: NoData is written by unmask(-9999). The GeoTIFF nodata tag may need to be set on download.")
