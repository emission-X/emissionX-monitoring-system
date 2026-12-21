# Rainfall correlation analysis for Klein Breesen Moor and Klein Breesen Sued
# Reads: results/<site>_monitoring_full.csv (satellite values + usable flags)
#        goldberg_daily.csv (Goldberg daily, top level)
#        Weather API daily (RADKLIM, RADOLAN)
#        Bright Sky daily
# Writes: results/correlation_results.csv
# No GEE.

import os
import json
import glob
import requests
import calendar
import numpy as np
import pandas as pd
from datetime import datetime, timezone, date, timedelta

with open('config.json', 'r', encoding='utf-8') as f:
    config = json.load(f)

OUTPUT_DIR = config.get("output_dir", "results")
GOLDBERG_CSV = "goldberg_daily.csv"
BRIGHTSKY_UA = "eMissionX-Monitoring (contact: aamna@emission-x.eco)"
BASE_URL = "https://www.emission-x.eco/api/weather/v1"
SITES = ["klein_breesen_moor", "klein_breesen_sued"]
WINDOWS = [30, 60, 90]
VALID_THRESHOLD = 0.90
START_DATE = date(2017, 1, 1)

# ---------- helpers ----------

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

def get_json(url):
    r = requests.get(url, timeout=30)
    r.raise_for_status()
    return r.json()

def get_weather_api_daily(site_id, release):
    data = get_json(f"{BASE_URL}/{release}/sites/{site_id}/daily.json")
    df = pd.DataFrame(data["records"])
    df["day"] = df["day"].apply(_to_date)
    df = df[df["day"].notna()].copy()
    out = {}
    for src, label in [("DWD_RADKLIM_RW_2017.002", "RADKLIM"), ("DWD_RADOLAN_SF", "RADOLAN")]:
        sub = df[df["source"] == src][["day", "precipitation_mm"]].copy()
        sub = sub.sort_values("day").reset_index(drop=True)
        out[label] = sub
    return out

def get_brightsky_daily(lat, lon, years):
    base_url = "https://api.brightsky.dev/weather"
    headers = {"User-Agent": BRIGHTSKY_UA}
    all_records = []
    now_utc = datetime.now(timezone.utc)
    for year in years:
        params = {
            "lat": lat, "lon": lon,
            "date": f"{year}-01-01", "last_date": f"{year}-12-31",
            "tz": "UTC", "units": "dwd"
        }
        try:
            r = requests.get(base_url, params=params, headers=headers, timeout=30)
            r.raise_for_status()
            all_records.extend(r.json().get("weather", []))
        except Exception as e:
            print(f"  Bright Sky error {year}: {e}")
    if not all_records:
        return pd.DataFrame(columns=["day", "precipitation_mm"])
    df = pd.DataFrame(all_records)
    df["precipitation"] = pd.to_numeric(df["precipitation"], errors="coerce")
    df["ts_utc"] = df["timestamp"].apply(_parse_ts_to_utc)
    df = df[df["ts_utc"].notna()].copy()
    df = df[df["ts_utc"] <= now_utc].copy()
    df["day"] = df["ts_utc"].apply(lambda d: d.date())
    daily = df.groupby("day").agg(
        precipitation_mm=("precipitation", "sum"),
        valid_hours=("precipitation", lambda x: x.notna().sum())
    ).reset_index()
    daily["precipitation_mm"] = daily["precipitation_mm"].where(daily["valid_hours"] > 0, np.nan)
    return daily[["day", "precipitation_mm"]].sort_values("day").reset_index(drop=True)

def get_goldberg_daily():
    df = pd.read_csv(GOLDBERG_CSV)
    df["day"] = df["day"].apply(_to_date)
    df = df[df["day"].notna()].copy()
    return df[["day", "precipitation_mm"]].sort_values("day").reset_index(drop=True)

def rolling_total_end(daily_df, end_date, window):
    start = end_date - timedelta(days=window - 1)
    sub = daily_df[(daily_df["day"] >= start) & (daily_df["day"] <= end_date)]
    valid_days = int(sub["precipitation_mm"].notna().sum())
    if valid_days / window >= VALID_THRESHOLD:
        return round(float(sub["precipitation_mm"].sum()), 1), valid_days
    return np.nan, valid_days

def last_day_of_month(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])

def previous_month_end(year, month):
    if month == 1:
        return date(year - 1, 12, 31)
    return last_day_of_month(year, month - 1)

def correlate(x, y):
    m = (~np.isnan(x)) & (~np.isnan(y))
    n = int(m.sum())
    if n < 3:
        return np.nan, n
    xv = x[m]
    yv = y[m]
    if np.std(xv) == 0 or np.std(yv) == 0:
        return np.nan, n
    r = float(np.corrcoef(xv, yv)[0, 1])
    return round(r, 3), n

# ---------- main ----------

def main():
    release = get_json(f"{BASE_URL}/latest.json")["release"]
    print(f"API release: {release}")

    goldberg = get_goldberg_daily()
    print(f"Goldberg daily: {len(goldberg)} rows, {goldberg['day'].min()} to {goldberg['day'].max()}")

    site_data = {}
    for sid in SITES:
        path = os.path.join(OUTPUT_DIR, f"{sid}_monitoring_full.csv")
        if not os.path.exists(path):
            print(f"Missing: {path}")
            continue
        df = pd.read_csv(path)
        site_data[sid] = df
        print(f"{sid}: {len(df)} rows, {len(df[df['S2_usable_for_analysis'] == True])} S2 usable, {len(df[df['S1_usable_for_analysis'] == True])} S1 usable")

    with open(config.get("master_geojson", "data/emissionx_master.geojson"), 'r', encoding='utf-8') as f:
        master = json.load(f)
    centroid = {}
    for feat in master["features"]:
        sid = feat["properties"].get("site_id")
        if sid in SITES and sid not in centroid:
            ring = feat["geometry"]["coordinates"][0]
            lons = [p[0] for p in ring]
            lats = [p[1] for p in ring]
            centroid[sid] = (sum(lats)/len(lats), sum(lons)/len(lons))

    results = []

    for sid in SITES:
        df = site_data[sid]
        rain_api = get_weather_api_daily(sid, release)
        lat, lon = centroid[sid]
        print(f"\nFetching Bright Sky daily for {sid}...")
        bs = get_brightsky_daily(lat, lon, range(2017, 2027))

        sources = {
            "RADKLIM": rain_api["RADKLIM"],
            "RADOLAN": rain_api["RADOLAN"],
            "BRIGHTSKY": bs,
            "GOLDBERG": goldberg,
        }

        for _, row in df.iterrows():
            y, m = int(row["year"]), int(row["month"])
            same_end = last_day_of_month(y, m)
            prev_end = previous_month_end(y, m)

            for src_name, src_daily in sources.items():
                for win in WINDOWS:
                    same_mm, same_vd = rolling_total_end(src_daily, same_end, win)
                    lag1_mm, lag1_vd = rolling_total_end(src_daily, prev_end, win)
                    row_dict = {
                        "site_id": sid,
                        "year": y,
                        "month": m,
                        "source": src_name,
                        "window": win,
                        "same_month_rain_mm": same_mm,
                        "same_month_valid_days": same_vd,
                        "lag1_rain_mm": lag1_mm,
                        "lag1_valid_days": lag1_vd,
                    }
                    for metric in ["NDVI_S2", "NDMI_S2", "VV_S1", "VH_S1"]:
                        row_dict[metric] = row.get(metric, np.nan)
                    row_dict["S2_usable_for_analysis"] = row.get("S2_usable_for_analysis", False)
                    row_dict["S1_usable_for_analysis"] = row.get("S1_usable_for_analysis", False)
                    results.append(row_dict)

    full = pd.DataFrame(results)
    print(f"\nLong table: {len(full)} rows")

    corr_rows = []
    sensors = {
        "NDVI_S2": "S2_usable_for_analysis",
        "NDMI_S2": "S2_usable_for_analysis",
        "VV_S1": "S1_usable_for_analysis",
        "VH_S1": "S1_usable_for_analysis",
    }
    alignments = ["same_month_rain_mm", "lag1_rain_mm"]

    for sid in SITES:
        for sensor, usable_col in sensors.items():
            for win in WINDOWS:
                for align in alignments:
                    for src in ["RADKLIM", "RADOLAN", "BRIGHTSKY", "GOLDBERG"]:
                        sub = full[(full["site_id"] == sid) & (full["window"] == win) & (full["source"] == src)].copy()
                        sub = sub[sub[usable_col] == True]
                        x = sub[sensor].values.astype(float)
                        y = sub[align].values.astype(float)
                        r, n = correlate(x, y)
                        corr_rows.append({
                            "site_id": sid,
                            "sensor": sensor,
                            "window_days": win,
                            "alignment": "same_month" if align == "same_month_rain_mm" else "lag1",
                            "source": src,
                            "n": n,
                            "pearson_r": r,
                        })

    corr_df = pd.DataFrame(corr_rows)
    corr_path = os.path.join(OUTPUT_DIR, "correlation_results.csv")
    corr_df.to_csv(corr_path, index=False)
    print(f"\nSaved: {corr_path}")
    print(f"Total correlation rows: {len(corr_df)}")

    print("\n--- SUMMARY (n >= 10 and |r| >= 0.3) ---")
    show = corr_df[(corr_df["n"] >= 10) & (corr_df["pearson_r"].abs() >= 0.3)].sort_values("pearson_r", key=lambda s: s.abs(), ascending=False)
    if len(show) == 0:
        print("No correlations with n >= 10 and |r| >= 0.3")
    else:
        print(show.to_string(index=False))

    print("\n--- n<3 rows ---")
    low = corr_df[corr_df["n"] < 3]
    print(f"{len(low)} rows with n < 3")

if __name__ == "__main__":
    main()
