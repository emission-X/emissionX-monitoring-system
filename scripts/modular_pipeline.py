# eMission-X Monitoring Pipeline
# Processes all sites in the master GeoJSON.
# Outputs: results/<site_id>_monitoring_full.csv, results/<site_id>_report_YYYY-MM.pdf
# Produces: S2/S1 usable columns + 30/60/90d rolling rainfall columns directly in the CSV.
# PDF: valid px count, low pixel flag, rolling lines.

import ee
import requests
import json
import os
import calendar
import pandas as pd
import numpy as np
from datetime import datetime, timezone, date, timedelta
from fpdf import FPDF
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

# ---------- CONFIG ----------
FORCE_RERUN = []
# Checkpoint: site skipped only if BOTH CSV and PDF exist.
# ---------- END CONFIG ----------

with open('config.json', 'r', encoding='utf-8') as f:
    config = json.load(f)

PROJECT_ID = config.get("project_id", "emissionx-cloud")
OUTPUT_DIR = config.get("output_dir", "results")
MASTER_GEOJSON = config.get("master_geojson", "data/emissionx_master.geojson")
YEARS = list(range(2017, 2027))
MONTHS = list(range(1, 13))
S2_THRESHOLD_HIGH = 80.0
S2_THRESHOLD_USABLE = 60.0
OUTLIER_THRESHOLD = 0.25
CLOUDY_PIXEL_FILTER = 50
CLOUD_MASK_BAND = "SCL"
S1_ORBIT_PASS = "DESCENDING"
S1_VV_MIN = -25.0
S1_VH_MIN = -30.0
BRIGHTSKY_UA = "eMissionX-Monitoring (contact: aamna@emission-x.eco)"
ROLLING_WINDOWS = [30, 60, 90]
ROLLING_VALID_THRESHOLD = 0.90
LOW_PIXEL_THRESHOLD = 20

now_utc = datetime.now(timezone.utc)
if now_utc.month == 1:
    REPORTING_YEAR = now_utc.year - 1
    REPORTING_MONTH = 12
else:
    REPORTING_YEAR = now_utc.year
    REPORTING_MONTH = now_utc.month - 1

os.makedirs(OUTPUT_DIR, exist_ok=True)
ee.Initialize(project=PROJECT_ID)

with open(MASTER_GEOJSON, 'r', encoding='utf-8') as f:
    master = json.load(f)

all_sites = {}
for feat in master['features']:
    props = feat['properties']
    sid = props.get('site_id')
    if not sid:
        continue
    if sid not in all_sites:
        all_sites[sid] = {
            'site_id': sid,
            'site_name': props.get('site_name', sid),
            'geometry_area_m2': props.get('geometry_area_m2'),
            'official_area_m2': props.get('official_area_m2'),
            'coords': []
        }
    all_sites[sid]['coords'].append(feat['geometry']['coordinates'])

print(f"Master GeoJSON: {len(all_sites)} unique sites")
sites = all_sites
print(f"Reporting period: {REPORTING_MONTH:02d}/{REPORTING_YEAR}")

BASE_URL = "https://www.emission-x.eco/api/weather/v1"

def get_json(url):
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    return r.json()

latest = get_json(f"{BASE_URL}/latest.json")
API_RELEASE = latest["release"]
print(f"API release: {API_RELEASE}")

rain_cache = {}

def _to_date(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        return date.fromisoformat(s[:10])
    except Exception:
        return None

def get_site_rain(site_id):
    if site_id in rain_cache:
        return rain_cache[site_id]
    data = get_json(f"{BASE_URL}/{API_RELEASE}/sites/{site_id}/daily.json")
    df = pd.DataFrame(data["records"])
    df["day"] = df["day"].apply(_to_date)
    df = df[df["day"].notna()].copy()
    df["Year"] = df["day"].apply(lambda d: d.year).astype(int)
    df["Month"] = df["day"].apply(lambda d: d.month).astype(int)
    rain_cache[site_id] = df
    return df

brightsky_cache = {}

def _parse_ts_to_utc(val):
    if val is None:
        return None
    s = str(val).strip()
    if not s:
        return None
    try:
        if s.endswith("Z"):
            s = s[:-1] + "+00:00"
        dt = datetime.fromisoformat(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone(timezone.utc)
    except Exception:
        return None

def get_brightsky_daily(lat, lon):
    key = (round(lat, 4), round(lon, 4))
    if key in brightsky_cache:
        return brightsky_cache[key]

    base_url = "https://api.brightsky.dev/weather"
    headers = {"User-Agent": BRIGHTSKY_UA}
    all_records = []
    now_utc_here = datetime.now(timezone.utc)

    for year in YEARS:
        params = {
            "lat": lat, "lon": lon,
            "date": f"{year}-01-01", "last_date": f"{year}-12-31",
            "tz": "UTC", "units": "dwd"
        }
        try:
            r = requests.get(base_url, params=params, headers=headers, timeout=300)
            r.raise_for_status()
            data = r.json()
            recs = data.get("weather", [])
            print(f"    Bright Sky {year}: {len(recs)} records")
            all_records.extend(recs)
        except Exception as e:
            print(f"  Bright Sky error for {lat},{lon} {year}: {e}")

    if not all_records:
        brightsky_cache[key] = pd.DataFrame(
            columns=["day","precipitation_mm","valid_hours","total_hours","Year","Month"]
        )
        return brightsky_cache[key]

    df = pd.DataFrame(all_records)
    df["precipitation"] = pd.to_numeric(df["precipitation"], errors="coerce")
    df["ts_utc"] = df["timestamp"].apply(_parse_ts_to_utc)
    df = df[df["ts_utc"].notna()].copy()
    df = df[df["ts_utc"] <= now_utc_here].copy()
    df["day"] = df["ts_utc"].apply(lambda d: d.date())

    daily = df.groupby("day").agg(
        precipitation_sum=("precipitation", "sum"),
        valid_hours=("precipitation", lambda x: x.notna().sum()),
        total_hours=("precipitation", lambda x: len(x))
    ).reset_index()

    daily["precipitation_mm"] = daily["precipitation_sum"].where(daily["valid_hours"] > 0, np.nan)
    daily = daily.drop(columns=["precipitation_sum"])
    daily["Year"] = daily["day"].apply(lambda d: d.year).astype(int)
    daily["Month"] = daily["day"].apply(lambda d: d.month).astype(int)
    brightsky_cache[key] = daily
    return daily

def brightsky_month_stats(df_bs, year, month):
    if df_bs is None or df_bs.empty:
        return np.nan, np.nan, 0, 0, "", False
    sub = df_bs[(df_bs["Year"] == year) & (df_bs["Month"] == month)]
    if sub.empty:
        return np.nan, np.nan, 0, 0, "", False

    days_in_month = calendar.monthrange(year, month)[1]
    expected_hours = days_in_month * 24
    valid_hours_total = int(sub["valid_hours"].sum())
    coverage_pct = round(valid_hours_total / expected_hours * 100.0, 1) if expected_hours else np.nan

    valid_days = int((sub["valid_hours"] > 0).sum())
    null_days = int((sub["valid_hours"] == 0).sum())

    total = sub["precipitation_mm"].sum()
    total = round(float(total), 1) if not pd.isna(total) else np.nan

    last_day = sub["day"].max()
    last_day_str = last_day.strftime("%Y-%m-%d") if last_day is not None else ""

    last_calendar_day = date(year, month, days_in_month)
    partial = (last_day is not None) and (last_day < last_calendar_day) and (valid_days > 0)

    return total, coverage_pct, valid_days, null_days, last_day_str, bool(partial)

def mask_s2_clouds(image):
    scl = image.select(CLOUD_MASK_BAND)
    return image.updateMask(scl.neq(3).And(scl.neq(8)).And(scl.neq(9)).And(scl.neq(10)))

def get_s2(area, year, month):
    start = f"{year}-{month:02d}-01"
    end = f"{year}-12-31" if month == 12 else f"{year}-{month+1:02d}-01"

    s2 = ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED') \
        .filterBounds(area).filterDate(start, end) \
        .filter(ee.Filter.lt('CLOUDY_PIXEL_PERCENTAGE', CLOUDY_PIXEL_FILTER)) \
        .select(['B4', 'B8', 'B11', 'SCL']) \
        .map(mask_s2_clouds)

    n_acq = s2.size().getInfo()
    if n_acq == 0:
        return {
            'NDVI_S2': np.nan, 'NDMI_S2': np.nan,
            'S2_coverage_flag': 'No data', 'S2_flag': 'No data',
            'S2_reason': '0 acquisitions after cloud filter',
            'S2_valid_pct': 0.0, 'S2_valid_px': 0, 'S2_total_px': 0,
            'S2_acquisitions': 0,
            'S2_resolution': '10m NDVI / 20m NDMI',
            'S2_cloud_mask': CLOUD_MASK_BAND,
            'S2_thresholds': '80% High / 60% Usable / <60% Insufficient'
        }

    img = s2.median().clip(area)
    ndvi = img.normalizedDifference(['B8', 'B4']).rename('NDVI')
    ndmi = img.normalizedDifference(['B8', 'B11']).rename('NDMI')
    combined = ndvi.addBands(ndmi)

    total_px = ee.Image.constant(1).clip(area).reduceRegion(
        reducer=ee.Reducer.count(), geometry=area, scale=10, maxPixels=1e9
    ).get('constant').getInfo() or 0
    valid_px = combined.select('NDVI').reduceRegion(
        reducer=ee.Reducer.count(), geometry=area, scale=10, maxPixels=1e9
    ).get('NDVI').getInfo() or 0
    valid_pct = (valid_px / total_px * 100.0) if total_px else 0.0

    if valid_pct >= S2_THRESHOLD_HIGH:
        cov_flag = 'High'
    elif valid_pct >= S2_THRESHOLD_USABLE:
        cov_flag = 'Usable'
    elif valid_px > 0:
        cov_flag = 'Insufficient'
    else:
        cov_flag = 'No valid pixels'

    reason = ''
    if cov_flag == 'No valid pixels':
        reason = f"0 valid pixels out of {total_px}"
    elif cov_flag == 'Insufficient':
        reason = f"Only {valid_px}/{total_px} valid ({valid_pct:.1f}%)"

    base = {
        'S2_coverage_flag': cov_flag,
        'S2_valid_pct': round(valid_pct, 1),
        'S2_valid_px': valid_px,
        'S2_total_px': total_px,
        'S2_acquisitions': n_acq,
        'S2_resolution': '10m NDVI / 20m NDMI',
        'S2_cloud_mask': CLOUD_MASK_BAND,
        'S2_thresholds': '80% High / 60% Usable / <60% Insufficient'
    }

    if cov_flag in ('Insufficient', 'No valid pixels'):
        base.update({
            'NDVI_S2': np.nan, 'NDMI_S2': np.nan,
            'S2_flag': cov_flag, 'S2_reason': reason
        })
        return base

    stats = combined.reduceRegion(
        reducer=ee.Reducer.median(), geometry=area, scale=10, maxPixels=1e9
    )
    base.update({
        'NDVI_S2': round(stats.get('NDVI').getInfo(), 3) if stats.get('NDVI').getInfo() else np.nan,
        'NDMI_S2': round(stats.get('NDMI').getInfo(), 3) if stats.get('NDMI').getInfo() else np.nan,
        'S2_flag': cov_flag,
        'S2_reason': ''
    })
    return base

def get_s1(area, year, month):
    start = f"{year}-{month:02d}-01"
    end = f"{year}-12-31" if month == 12 else f"{year}-{month+1:02d}-01"

    s1 = ee.ImageCollection('COPERNICUS/S1_GRD') \
        .filterBounds(area).filterDate(start, end) \
        .filter(ee.Filter.listContains('transmitterReceiverPolarisation', 'VV')) \
        .filter(ee.Filter.listContains('transmitterReceiverPolarisation', 'VH')) \
        .filter(ee.Filter.eq('orbitProperties_pass', S1_ORBIT_PASS)) \
        .select(['VV', 'VH', 'angle'])

    n_acq = s1.size().getInfo()
    if n_acq == 0:
        return {
            'VV_S1': np.nan, 'VH_S1': np.nan, 'VV_minus_VH': np.nan,
            'S1_flag': 'No data',
            'S1_quality_note': 'No acquisitions',
            'S1_season_flag': 'Check snow/frozen' if month in (11, 12, 1, 2) else '',
            'S1_incidence_angle': np.nan,
            'S1_orbit': S1_ORBIT_PASS,
            'S1_pixels': 0, 'S1_acquisitions': 0,
            'S1_resolution': '10m'
        }

    img = s1.median().clip(area)
    stats = img.select(['VV', 'VH']).reduceRegion(
        reducer=ee.Reducer.median(), geometry=area, scale=10, maxPixels=1e9
    )
    vv = round(stats.get('VV').getInfo(), 3) if stats.get('VV').getInfo() else np.nan
    vh = round(stats.get('VH').getInfo(), 3) if stats.get('VH').getInfo() else np.nan
    inc = s1.select('angle').mean().reduceRegion(
        reducer=ee.Reducer.mean(), geometry=area, scale=10, maxPixels=1e9
    ).get('angle').getInfo()
    count = img.select('VV').reduceRegion(
        reducer=ee.Reducer.count(), geometry=area, scale=10, maxPixels=1e9
    ).get('VV').getInfo() or 0

    flag = 'OK'
    if inc is not None and inc > 45:
        flag = 'High incidence angle'

    if (not pd.isna(vv) and vv < S1_VV_MIN) or (not pd.isna(vh) and vh < S1_VH_MIN):
        flag = 'Suspicious low backscatter'
        vv = np.nan
        vh = np.nan

    note = 'Surface roughness and flooding not assessed (requires DEM/hydrology).'
    season_flag = 'Check snow/frozen' if month in (11, 12, 1, 2) else ''
    if season_flag:
        note += ' Seasonal caution: Check snow/frozen.'

    return {
        'VV_S1': vv, 'VH_S1': vh,
        'VV_minus_VH': round(vv - vh, 3) if (not pd.isna(vv) and not pd.isna(vh)) else np.nan,
        'S1_flag': flag,
        'S1_quality_note': note,
        'S1_season_flag': season_flag,
        'S1_incidence_angle': round(inc, 1) if inc is not None else np.nan,
        'S1_orbit': S1_ORBIT_PASS,
        'S1_pixels': count, 'S1_acquisitions': n_acq,
        'S1_resolution': '10m'
    }

def s2_usable_from_row(row):
    ndvi = row.get("NDVI_S2")
    ndmi = row.get("NDMI_S2")
    flag = str(row.get("S2_flag", ""))
    if pd.isna(ndvi) or pd.isna(ndmi):
        if flag == "No data":
            return False, "No data - 0 acquisitions"
        if flag == "No valid pixels":
            return False, "No valid pixels"
        if flag == "Insufficient":
            return False, "Insufficient coverage"
        if flag == "Potential artifact":
            return False, "Potential artifact - outlier check"
        return False, f"Missing value ({flag})"
    if flag in ("High", "Usable"):
        return True, ""
    return False, f"Unusable flag: {flag}"

def s1_usable_from_row(row):
    vv = row.get("VV_S1")
    vh = row.get("VH_S1")
    flag = str(row.get("S1_flag", ""))
    if pd.isna(vv) or pd.isna(vh):
        if flag == "No data":
            return False, "No data - 0 acquisitions"
        if flag == "Suspicious low backscatter":
            return False, "Suspicious low backscatter"
        return False, f"Missing value ({flag})"
    if flag == "OK":
        return True, ""
    if flag == "High incidence angle":
        return True, ""
    return False, f"Unusable flag: {flag}"

def rain_stats(df, year, month, source):
    sub = df[(df["Year"] == year) & (df["Month"] == month) & (df["source"] == source)]
    if sub.empty:
        return np.nan, np.nan, 0, 0
    return round(sub["precipitation_mm"].sum(),1), round(sub["coverage_percent"].mean(),1), int(sub["precipitation_mm"].notna().sum()), int(sub["precipitation_mm"].isna().sum())

def rain_status(valid_days, null_days, year, month, source_kind):
    total = valid_days + null_days
    if total == 0:
        return "Not released" if source_kind == "RADKLIM" else "Not available"
    if null_days == 0 and valid_days > 0:
        return "Full"
    if valid_days > 0 and null_days > 0:
        return f"Partial - gaps ({null_days}d)"
    return "No valid days"

def rolling_total_end(daily_day_mm, end_date, window):
    if daily_day_mm is None or daily_day_mm.empty:
        return np.nan, 0
    start = end_date - timedelta(days=window - 1)
    sub = daily_day_mm[(daily_day_mm["day"] >= start) & (daily_day_mm["day"] <= end_date)]
    vd = int(sub["precipitation_mm"].notna().sum())
    if vd / window >= ROLLING_VALID_THRESHOLD:
        return round(float(sub["precipitation_mm"].sum()), 1), vd
    return np.nan, vd

def last_day_of_month(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])

def apply_temporal_outlier(df, threshold=OUTLIER_THRESHOLD):
    df = df.copy()
    for month in df['month'].unique():
        sub = df[df['month'] == month]
        valid = sub['NDVI_S2'].notna()
        if valid.sum() >= 3:
            med_ndvi = sub.loc[valid, 'NDVI_S2'].median()
            med_ndmi = sub.loc[valid, 'NDMI_S2'].median()
            for i, row in sub[valid].iterrows():
                if abs(row['NDVI_S2'] - med_ndvi) > threshold or abs(row['NDMI_S2'] - med_ndmi) > threshold:
                    df.at[i, 'S2_flag'] = 'Potential artifact'
                    df.at[i, 'S2_reason'] = f'Deviation from median > {threshold}'
                    df.at[i, 'NDVI_S2'] = np.nan
                    df.at[i, 'NDMI_S2'] = np.nan
    return df

class PDF(FPDF):
    def header(self):
        self.set_font('Helvetica', 'B', 15)
        self.cell(0, 10, 'eMission-X Environmental Monitoring', align='C')
        self.ln(8)

def fmt(val, unit=""):
    if val is None or (isinstance(val, float) and np.isnan(val)):
        return "not available"
    if unit:
        return f"{val} {unit}"
    return str(val)

def short_s2_reason(s2_flag, s2_reason, valid_px, total_px):
    if s2_flag == 'Potential artifact':
        return "Potential artifact - outlier check"
    if s2_flag == 'No data':
        return "No data - 0 acquisitions"
    if s2_flag == 'No valid pixels':
        return "No valid pixels"
    if s2_flag == 'Insufficient':
        if valid_px is not None and total_px is not None and not pd.isna(valid_px) and not pd.isna(total_px):
            return f"Insufficient coverage - {int(valid_px)}/{int(total_px)} valid px"
        return "Insufficient coverage"
    return s2_flag or "not available"

def rain_cell_text(mm, status, add_unit=False):
    if status is not None and not pd.isna(status):
        s = str(status)
        if s == "Not released":
            return "not yet released"
        if s == "Not available":
            return "not available"
        if s.startswith("Partial"):
            if pd.isna(mm):
                return "not available"
            try:
                n = s.split("(")[1].split("d")[0]
                return f"{mm} mm ({n}d gap)"
            except Exception:
                return f"{mm} mm"
    if pd.isna(mm):
        return "not available"
    return f"{fmt(mm)} mm" if add_unit else fmt(mm)

def short_rolling(mm30, mm60, mm90):
    vals = []
    for mm in (mm30, mm60, mm90):
        if mm is None or pd.isna(mm):
            vals.append("-")
        else:
            vals.append(f"{mm:.1f}")
    if all(v == "-" for v in vals):
        return None
    return " / ".join(vals)

COL_ORDER = [
    'site_id','site_name','year','month',
    'geometry_area_m2','official_area_m2',
    'NDVI_S2','NDMI_S2',
    'S2_coverage_flag','S2_flag','S2_reason',
    'S2_valid_pct','S2_valid_px','S2_total_px','S2_acquisitions',
    'S2_resolution','S2_cloud_mask','S2_thresholds',
    'S2_usable_for_analysis','S2_usable_reason',
    'VV_S1','VH_S1','VV_minus_VH',
    'S1_flag','S1_quality_note','S1_season_flag',
    'S1_incidence_angle','S1_orbit','S1_pixels','S1_acquisitions','S1_resolution',
    'S1_usable_for_analysis','S1_usable_reason',
    'RADKLIM_mm','RADKLIM_coverage_pct','RADKLIM_valid_days','RADKLIM_null_days','RADKLIM_status',
    'RADOLAN_mm','RADOLAN_coverage_pct','RADOLAN_valid_days','RADOLAN_null_days','RADOLAN_status',
    'BRIGHTSKY_mm','BRIGHTSKY_coverage_pct','BRIGHTSKY_valid_days','BRIGHTSKY_null_days',
    'BRIGHTSKY_last_day_covered','BRIGHTSKY_partial_month',
    'RADKLIM_rolling_30d_mm','RADKLIM_rolling_30d_valid_days',
    'RADKLIM_rolling_60d_mm','RADKLIM_rolling_60d_valid_days',
    'RADKLIM_rolling_90d_mm','RADKLIM_rolling_90d_valid_days',
    'RADOLAN_rolling_30d_mm','RADOLAN_rolling_30d_valid_days',
    'RADOLAN_rolling_60d_mm','RADOLAN_rolling_60d_valid_days',
    'RADOLAN_rolling_90d_mm','RADOLAN_rolling_90d_valid_days',
    'BRIGHTSKY_rolling_30d_mm','BRIGHTSKY_rolling_30d_valid_days',
    'BRIGHTSKY_rolling_60d_mm','BRIGHTSKY_rolling_60d_valid_days',
    'BRIGHTSKY_rolling_90d_mm','BRIGHTSKY_rolling_90d_valid_days',
    'api_release'
]

def checkpoint_paths(sid):
    csv_path = os.path.join(OUTPUT_DIR, f"{sid}_monitoring_full.csv")
    pdf_path = os.path.join(OUTPUT_DIR, f"{sid}_report_{REPORTING_YEAR}-{REPORTING_MONTH:02d}.pdf")
    return csv_path, pdf_path

def is_done(sid):
    csv_path, pdf_path = checkpoint_paths(sid)
    return os.path.exists(csv_path) and os.path.exists(pdf_path)

run_metadata = {
    'run_timestamp_utc': now_utc.isoformat(),
    'reporting_period': f"{REPORTING_MONTH:02d}/{REPORTING_YEAR}",
    'api_release': API_RELEASE,
    'project_id': PROJECT_ID,
    'force_rerun': FORCE_RERUN,
    'sites_skipped': [],
    'sites_processed': [],
    'sites_failed': [],
    'years': [min(YEARS), max(YEARS)],
    'months': [min(MONTHS), max(MONTHS)],
    'attribution': 'DWD CC BY 4.0, processed by eMission-X gGmbH; Bright Sky (DWD)',
    'parameters': {
        's2_threshold_high': S2_THRESHOLD_HIGH,
        's2_threshold_usable': S2_THRESHOLD_USABLE,
        'outlier_threshold': OUTLIER_THRESHOLD,
        'cloudy_pixel_filter': CLOUDY_PIXEL_FILTER,
        'cloud_mask_band': CLOUD_MASK_BAND,
        's1_orbit_pass': S1_ORBIT_PASS,
        's1_vv_min': S1_VV_MIN,
        's1_vh_min': S1_VH_MIN,
        'rolling_windows': ROLLING_WINDOWS,
        'rolling_valid_threshold': ROLLING_VALID_THRESHOLD,
        'low_pixel_threshold': LOW_PIXEL_THRESHOLD
    }
}

def save_metadata():
    with open(os.path.join(OUTPUT_DIR, 'run_metadata.json'), 'w', encoding='utf-8') as f:
        json.dump(run_metadata, f, indent=2)

for sid, site in sites.items():
    site_name = site['site_name']

    if sid in FORCE_RERUN:
        print(f"\n[FORCE RERUN] {site_name} ({sid}) - will reprocess")
    elif is_done(sid):
        print(f"\n[SKIP] {site_name} ({sid}) - CSV and PDF already exist")
        run_metadata['sites_skipped'].append(sid)
        save_metadata()
        continue

    print(f"\n[PROCESS] {site_name} ({sid})")
    try:
        coords = site['coords']
        area = ee.Geometry.Polygon(coords[0]) if len(coords) == 1 else ee.Geometry.MultiPolygon(coords)

        df_rain = get_site_rain(sid)
        daily_rk = df_rain[df_rain["source"] == "DWD_RADKLIM_RW_2017.002"][["day", "precipitation_mm"]].sort_values("day").reset_index(drop=True)
        daily_ro = df_rain[df_rain["source"] == "DWD_RADOLAN_SF"][["day", "precipitation_mm"]].sort_values("day").reset_index(drop=True)

        centroid = area.centroid().coordinates().getInfo()
        lon, lat = centroid[0], centroid[1]
        df_bs = get_brightsky_daily(lat, lon)

        if df_bs is not None and not df_bs.empty:
            daily_bs = df_bs[["day", "precipitation_mm"]].sort_values("day").reset_index(drop=True)
        else:
            daily_bs = pd.DataFrame(columns=["day", "precipitation_mm"])

        rows = []
        for year in YEARS:
            for month in MONTHS:
                print(f"  {sid} {year}-{month:02d}...", flush=True)
                s2 = get_s2(area, year, month)
                s1 = get_s1(area, year, month)

                rk_total, rk_cov, rk_valid, rk_null = rain_stats(df_rain, year, month, "DWD_RADKLIM_RW_2017.002")
                ro_total, ro_cov, ro_valid, ro_null = rain_stats(df_rain, year, month, "DWD_RADOLAN_SF")
                bs_total, bs_cov, bs_valid, bs_null, bs_last_day, bs_partial = brightsky_month_stats(df_bs, year, month)

                end = last_day_of_month(year, month)
                roll_rk_30, roll_rk_30_vd = rolling_total_end(daily_rk, end, 30)
                roll_rk_60, roll_rk_60_vd = rolling_total_end(daily_rk, end, 60)
                roll_rk_90, roll_rk_90_vd = rolling_total_end(daily_rk, end, 90)
                roll_ro_30, roll_ro_30_vd = rolling_total_end(daily_ro, end, 30)
                roll_ro_60, roll_ro_60_vd = rolling_total_end(daily_ro, end, 60)
                roll_ro_90, roll_ro_90_vd = rolling_total_end(daily_ro, end, 90)
                roll_bs_30, roll_bs_30_vd = rolling_total_end(daily_bs, end, 30)
                roll_bs_60, roll_bs_60_vd = rolling_total_end(daily_bs, end, 60)
                roll_bs_90, roll_bs_90_vd = rolling_total_end(daily_bs, end, 90)

                s2_usable, s2_usable_reason = s2_usable_from_row(s2)
                s1_usable, s1_usable_reason = s1_usable_from_row(s1)

                rows.append({
                    'site_id': sid, 'site_name': site_name,
                    'year': year, 'month': month,
                    'geometry_area_m2': site.get('geometry_area_m2'),
                    'official_area_m2': site.get('official_area_m2'),
                    **s2,
                    'S2_usable_for_analysis': s2_usable, 'S2_usable_reason': s2_usable_reason,
                    **s1,
                    'S1_usable_for_analysis': s1_usable, 'S1_usable_reason': s1_usable_reason,
                    'RADKLIM_mm': rk_total, 'RADKLIM_coverage_pct': rk_cov,
                    'RADKLIM_valid_days': rk_valid, 'RADKLIM_null_days': rk_null,
                    'RADKLIM_status': rain_status(rk_valid, rk_null, year, month, "RADKLIM"),
                    'RADOLAN_mm': ro_total, 'RADOLAN_coverage_pct': ro_cov,
                    'RADOLAN_valid_days': ro_valid, 'RADOLAN_null_days': ro_null,
                    'RADOLAN_status': rain_status(ro_valid, ro_null, year, month, "RADOLAN"),
                    'BRIGHTSKY_mm': bs_total, 'BRIGHTSKY_coverage_pct': bs_cov,
                    'BRIGHTSKY_valid_days': bs_valid, 'BRIGHTSKY_null_days': bs_null,
                    'BRIGHTSKY_last_day_covered': bs_last_day,
                    'BRIGHTSKY_partial_month': bs_partial,
                    'RADKLIM_rolling_30d_mm': roll_rk_30, 'RADKLIM_rolling_30d_valid_days': roll_rk_30_vd,
                    'RADKLIM_rolling_60d_mm': roll_rk_60, 'RADKLIM_rolling_60d_valid_days': roll_rk_60_vd,
                    'RADKLIM_rolling_90d_mm': roll_rk_90, 'RADKLIM_rolling_90d_valid_days': roll_rk_90_vd,
                    'RADOLAN_rolling_30d_mm': roll_ro_30, 'RADOLAN_rolling_30d_valid_days': roll_ro_30_vd,
                    'RADOLAN_rolling_60d_mm': roll_ro_60, 'RADOLAN_rolling_60d_valid_days': roll_ro_60_vd,
                    'RADOLAN_rolling_90d_mm': roll_ro_90, 'RADOLAN_rolling_90d_valid_days': roll_ro_90_vd,
                    'BRIGHTSKY_rolling_30d_mm': roll_bs_30, 'BRIGHTSKY_rolling_30d_valid_days': roll_bs_30_vd,
                    'BRIGHTSKY_rolling_60d_mm': roll_bs_60, 'BRIGHTSKY_rolling_60d_valid_days': roll_bs_60_vd,
                    'BRIGHTSKY_rolling_90d_mm': roll_bs_90, 'BRIGHTSKY_rolling_90d_valid_days': roll_bs_90_vd,
                    'api_release': API_RELEASE
                })

        df_site = pd.DataFrame(rows)
        df_site = apply_temporal_outlier(df_site)
        s2_res = df_site.apply(lambda r: s2_usable_from_row(r), axis=1)
        df_site["S2_usable_for_analysis"] = [r[0] for r in s2_res]
        df_site["S2_usable_reason"] = [r[1] for r in s2_res]
        df_site = df_site[COL_ORDER]

        csv_path, pdf_path = checkpoint_paths(sid)
        df_site.to_csv(csv_path, index=False)
        print(f"  Saved CSV: {csv_path}")

        rep = df_site[(df_site['year'] == REPORTING_YEAR) & (df_site['month'] == REPORTING_MONTH)]
        if rep.empty:
            print("  No data for reporting month, skipping PDF.")
            run_metadata['sites_processed'].append(sid)
            save_metadata()
            continue
        r = rep.iloc[0]

        rk_text_latest = rain_cell_text(r['RADKLIM_mm'], r.get('RADKLIM_status', ''), add_unit=True)
        ro_text_latest = rain_cell_text(r['RADOLAN_mm'], r.get('RADOLAN_status', ''), add_unit=True)

        s2_valid_px = r.get('S2_valid_px')
        s2_total_px = r.get('S2_total_px')
        if s2_valid_px is not None and not pd.isna(s2_valid_px) and s2_total_px is not None and not pd.isna(s2_total_px):
            px_text = f" ({int(s2_valid_px)}/{int(s2_total_px)} px)"
            low_px = int(s2_total_px) < LOW_PIXEL_THRESHOLD
        else:
            px_text = ""
            low_px = False

        rolling_lines = []
        for label, disp in (("RADKLIM", "RADKLIM"), ("RADOLAN", "RADOLAN"), ("BRIGHTSKY", "BrightSky")):
            s = short_rolling(r.get(f"{label}_rolling_30d_mm"), r.get(f"{label}_rolling_60d_mm"), r.get(f"{label}_rolling_90d_mm"))
            if s:
                rolling_lines.append(f"{disp}: {s}")

        pdf = PDF()
        pdf.add_page()
        pdf.set_font('Helvetica', 'B', 13)
        pdf.cell(0, 8, f"Property: {site_name}", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font('Helvetica', '', 9)
        pdf.cell(0, 6, f"Reporting Period: {REPORTING_MONTH:02d}/{REPORTING_YEAR}", new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 6, f"Generated: {now_utc.strftime('%Y-%m-%d %H:%M UTC')}", new_x="LMARGIN", new_y="NEXT")
        pdf.cell(0, 6, f"API release: {API_RELEASE}", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(1)

        pdf.set_font('Helvetica', 'B', 10)
        pdf.cell(0, 6, "Latest Observations", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font('Helvetica', '', 8)
        latest_text = (
            f"NDVI: {fmt(r['NDVI_S2'])} | NDMI: {fmt(r['NDMI_S2'])} (S2 flag: {r['S2_flag']}){px_text}\n"
            f"VV: {fmt(r['VV_S1'], 'dB')} | VH: {fmt(r['VH_S1'], 'dB')} | VV-VH: {fmt(r['VV_minus_VH'], 'dB')} (S1 flag: {r['S1_flag']})\n"
            f"Rainfall: RADKLIM {rk_text_latest} | RADOLAN {ro_text_latest} | Bright Sky {fmt(r['BRIGHTSKY_mm'], 'mm')}"
        )
        pdf.multi_cell(0, 4, latest_text, new_x="LMARGIN", new_y="NEXT")

        if rolling_lines:
            pdf.set_font('Helvetica', '', 7)
            pdf.multi_cell(0, 3.5, "Rolling 30/60/90 d (mm): " + " | ".join(rolling_lines), new_x="LMARGIN", new_y="NEXT")

        if low_px:
            pdf.set_font('Helvetica', 'I', 7)
            pdf.multi_cell(0, 3, f"Low pixel count: site has only {int(s2_total_px)} px. Interpret with care.", new_x="LMARGIN", new_y="NEXT")

        pdf.ln(1)

        pdf.set_font('Helvetica', 'B', 10)
        pdf.cell(0, 6, "Three-Year Comparison", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font('Helvetica', 'B', 7)
        headers = ['Year','NDVI','NDMI','S2_flag','VV','VH','RADKLIM','RADOLAN','BrightSky']
        widths = [15,18,18,26,18,18,22,22,22]
        for h, w in zip(headers, widths):
            pdf.cell(w, 5, h, border=1)
        pdf.ln()
        pdf.set_font('Helvetica', '', 7)
        gap_notes = []
        for y in [REPORTING_YEAR, REPORTING_YEAR-1, REPORTING_YEAR-2]:
            row = df_site[(df_site['year'] == y) & (df_site['month'] == REPORTING_MONTH)]
            if row.empty:
                continue
            row = row.iloc[0]
            rk_text = rain_cell_text(row['RADKLIM_mm'], row.get('RADKLIM_status', ''))
            ro_text = rain_cell_text(row['RADOLAN_mm'], row.get('RADOLAN_status', ''))
            vals = [str(y), fmt(row['NDVI_S2']), fmt(row['NDMI_S2']), str(row['S2_flag']),
                    fmt(row['VV_S1']), fmt(row['VH_S1']),
                    rk_text, ro_text, fmt(row['BRIGHTSKY_mm'])]
            for v, w in zip(vals, widths):
                pdf.cell(w, 5, v, border=1)
            pdf.ln()
            if pd.isna(row['NDVI_S2']):
                reason = short_s2_reason(str(row['S2_flag']), str(row['S2_reason']) if not pd.isna(row['S2_reason']) else '', row['S2_valid_px'], row['S2_total_px'])
                gap_notes.append(f"{y}-{REPORTING_MONTH:02d}: {reason}")
        if gap_notes:
            pdf.set_font('Helvetica', 'I', 6)
            pdf.multi_cell(0, 3, "Gaps in the table above: " + "; ".join(gap_notes))
        pdf.ln(1)

        sub_month = df_site[df_site['month'] == REPORTING_MONTH].sort_values('year')
        chart1 = os.path.join(OUTPUT_DIR, f"temp_{sid}_veg.png")
        chart2 = os.path.join(OUTPUT_DIR, f"temp_{sid}_rain.png")

        plt.figure(figsize=(6, 2.0))
        plt.plot(sub_month['year'], sub_month['NDVI_S2'], marker='o', color='green', label='NDVI')
        plt.plot(sub_month['year'], sub_month['NDMI_S2'], marker='^', color='purple', label='NDMI')
        plt.title(f"{site_name} - {REPORTING_MONTH:02d} NDVI/NDMI trend", fontsize=8)
        plt.xlabel("Year", fontsize=7); plt.ylabel("Value", fontsize=7)
        plt.tick_params(labelsize=6); plt.grid(True); plt.legend(fontsize=6)
        plt.tight_layout(); plt.savefig(chart1, dpi=120); plt.close()

        plt.figure(figsize=(6, 2.0))
        plt.plot(sub_month['year'], sub_month['RADKLIM_mm'], marker='o', color='blue', label='RADKLIM')
        plt.plot(sub_month['year'], sub_month['RADOLAN_mm'], marker='s', color='orange', label='RADOLAN')
        plt.plot(sub_month['year'], sub_month['BRIGHTSKY_mm'], marker='d', color='teal', label='Bright Sky')
        plt.title(f"{site_name} - {REPORTING_MONTH:02d} rainfall trend", fontsize=8)
        plt.xlabel("Year", fontsize=7); plt.ylabel("mm", fontsize=7)
        plt.tick_params(labelsize=6); plt.grid(True); plt.legend(fontsize=6)
        plt.tight_layout(); plt.savefig(chart2, dpi=120); plt.close()

        pdf.image(chart1, x=15, w=175)
        pdf.image(chart2, x=15, w=175)

        pdf.set_font('Helvetica', 'B', 8)
        pdf.cell(0, 5, "Automated Summary (observations only)", new_x="LMARGIN", new_y="NEXT")
        pdf.set_font('Helvetica', '', 7)
        summary = (
            f"In {REPORTING_MONTH:02d}/{REPORTING_YEAR}, NDVI is {fmt(r['NDVI_S2'])} and NDMI is {fmt(r['NDMI_S2'])} "
            f"(S2 flag: {r['S2_flag']}). Sentinel-1 VV is {fmt(r['VV_S1'], 'dB')} and VH is {fmt(r['VH_S1'], 'dB')} "
            f"(S1 flag: {r['S1_flag']}). RADKLIM is {rk_text_latest}, RADOLAN is {ro_text_latest}, "
            f"Bright Sky is {fmt(r['BRIGHTSKY_mm'], 'mm')}."
        )
        pdf.multi_cell(0, 3.5, summary)
        pdf.ln(1)

        pdf.set_font('Helvetica', 'I', 6)
        pdf.multi_cell(0, 3,
            "Data quality: S2 thresholds 80% High / 60% Usable / <60% Insufficient; resolution 10m NDVI / 20m NDMI; "
            "cloud mask SCL; outlier threshold 0.25; S1 orbit DESCENDING; roughness/flooding not assessed; "
            "snow/frozen caution Nov-Feb; S1 low backscatter check (VV<-25 dB, VH<-30 dB); "
            "RADKLIM, RADOLAN, Bright Sky kept separate; null=NaN. Optical missing not replaced by S1. "
            "Attribution: DWD CC BY 4.0, processed by eMission-X gGmbH; Bright Sky (DWD)."
        )

        pdf.output(pdf_path)
        print(f"  Saved PDF: {pdf_path}")

        if os.path.exists(chart1): os.remove(chart1)
        if os.path.exists(chart2): os.remove(chart2)

        run_metadata['sites_processed'].append(sid)
        save_metadata()

    except Exception as e:
        print(f"  ERROR processing {site_name}: {e}")
        run_metadata['sites_failed'].append({'site_id': sid, 'error': str(e)})
        save_metadata()

save_metadata()
print("\nAll sites complete.")
print(f"Processed: {run_metadata['sites_processed']}")
print(f"Skipped: {run_metadata['sites_skipped']}")
print(f"Failed: {run_metadata['sites_failed']}")
