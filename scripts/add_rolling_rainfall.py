# Add rolling 30/60/90-day rainfall (same-month) columns to all site CSVs
# Sources: RADKLIM, RADOLAN, BRIGHTSKY
# 90% valid days threshold. Same-month alignment = window ending last day of month.
# Reads existing CSVs from results/, adds columns, writes back. No GEE.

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
BASE_URL = "https://www.emission-x.eco/api/weather/v1"
BRIGHTSKY_UA = "eMissionX-Monitoring (contact: aamna@emission-x.eco)"
WINDOWS = [30, 60, 90]
VALID_THRESHOLD = 0.90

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

def get_brightsky_daily(lat, lon):
    base_url = "https://api.brightsky.dev/weather"
    headers = {"User-Agent": BRIGHTSKY_UA}
    all_records = []
    now_utc = datetime.now(timezone.utc)
    for year in range(2017, 2027):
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
            print(f"    Bright Sky error {year}: {e}")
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

def rolling_total_end(daily_df, end_date, window):
    start = end_date - timedelta(days=window - 1)
    sub = daily_df[(daily_df["day"] >= start) & (daily_df["day"] <= end_date)]
    valid_days = int(sub["precipitation_mm"].notna().sum())
    if valid_days / window >= VALID_THRESHOLD:
        return round(float(sub["precipitation_mm"].sum()), 1), valid_days
    return np.nan, valid_days

def last_day_of_month(year, month):
    return date(year, month, calendar.monthrange(year, month)[1])

def main():
    release = get_json(f"{BASE_URL}/latest.json")["release"]
    print(f"API release: {release}")

    # load master geojson for centroids
    with open(config.get("master_geojson", "data/emissionx_master.geojson"), 'r', encoding='utf-8') as f:
        master = json.load(f)
    centroid = {}
    for feat in master["features"]:
        sid = feat["properties"].get("site_id")
        if sid and sid not in centroid:
            ring = feat["geometry"]["coordinates"][0]
            lons = [p[0] for p in ring]
            lats = [p[1] for p in ring]
            centroid[sid] = (sum(lats)/len(lats), sum(lons)/len(lons))

    files = sorted(glob.glob(os.path.join(OUTPUT_DIR, "*_monitoring_full.csv")))
    print(f"Found {len(files)} CSVs")

    for fp in files:
        sid = os.path.basename(fp).replace("_monitoring_full.csv", "")
        if sid not in centroid:
            print(f"  {sid}: no centroid, skipping")
            continue
        print(f"\n{sid}")
        df = pd.read_csv(fp)

        rain_api = get_weather_api_daily(sid, release)
        lat, lon = centroid[sid]
        print(f"  fetching Bright Sky...")
        bs = get_brightsky_daily(lat, lon)

        sources = {
            "RADKLIM": rain_api["RADKLIM"],
            "RADOLAN": rain_api["RADOLAN"],
            "BRIGHTSKY": bs,
        }

        # compute for each row
        new_cols = {}
        for src in sources:
            for win in WINDOWS:
                new_cols[f"{src}_rolling_{win}d_mm"] = []
                new_cols[f"{src}_rolling_{win}d_valid_days"] = []

        for _, row in df.iterrows():
            y, m = int(row["year"]), int(row["month"])
            end = last_day_of_month(y, m)
            for src_name, src_daily in sources.items():
                for win in WINDOWS:
                    mm, vd = rolling_total_end(src_daily, end, win)
                    new_cols[f"{src_name}_rolling_{win}d_mm"].append(mm)
                    new_cols[f"{src_name}_rolling_{win}d_valid_days"].append(vd)

        for k, v in new_cols.items():
            df[k] = v

        df.to_csv(fp, index=False)
        print(f"  saved ({len(df)} rows, +{len(new_cols)} columns)")

    print("\nDone.")

if __name__ == "__main__":
    main()
