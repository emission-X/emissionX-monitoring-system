# Parse DWD Goldberg daily precipitation (produkt_nieder_tag)
# Reads all produkt_nieder_tag_*_01694.txt files in the current folder
# Deduplicates overlap (keeps most recent file's value)
# Writes goldberg_daily.csv with columns: day, precipitation_mm

import os
import glob
import pandas as pd
import numpy as np

GOLDBERG_DIR = "."
OUT_CSV = "goldberg_daily.csv"
START_DATE = "2017-01-01"

def parse_file(path):
    rows = []
    with open(path, "r", encoding="latin-1") as f:
        f.readline()  # skip header
        for line in f:
            line = line.strip()
            if not line:
                continue
            parts = [p.strip() for p in line.split(";")]
            if len(parts) < 4:
                continue
            mess_datum = parts[1]
            rs = parts[3]
            if len(mess_datum) != 8 or not mess_datum.isdigit():
                continue
            try:
                day = pd.to_datetime(mess_datum, format="%Y%m%d").date()
            except Exception:
                continue
            try:
                rs_val = float(rs)
                if rs_val <= -900:
                    rs_val = np.nan
            except Exception:
                rs_val = np.nan
            rows.append({"day": day, "precipitation_mm": rs_val})
    return pd.DataFrame(rows)

files = sorted(glob.glob(os.path.join(GOLDBERG_DIR, "produkt_nieder_tag_*_01694.txt")))
print(f"Found {len(files)} file(s):")
for fp in files:
    print(f"  {fp}")

if not files:
    print("No file found.")
else:
    frames = []
    for fp in files:
        print(f"\nParsing {os.path.basename(fp)} ...")
        df = parse_file(fp)
        print(f"  rows: {len(df)}, date range: {df['day'].min()} to {df['day'].max()}")
        frames.append(df)

    df_all = pd.concat(frames, ignore_index=True)

    # Deduplicate by day — keep last occurrence (recent file sorts after historical)
    before = len(df_all)
    df_all = df_all.drop_duplicates(subset="day", keep="last")
    if before != len(df_all):
        print(f"Deduplicated: {before} -> {len(df_all)} (overlap between files)")

    # Check for conflicting values on overlapping dates (sanity)
    if len(frames) == 2:
        df1 = frames[0].drop_duplicates(subset="day", keep="last")
        df2 = frames[1].drop_duplicates(subset="day", keep="last")
        overlap = set(df1["day"]).intersection(set(df2["day"]))
        if overlap:
            m1 = df1.set_index("day")["precipitation_mm"]
            m2 = df2.set_index("day")["precipitation_mm"]
            common = list(overlap)
            diffs = [(d, m1[d], m2[d]) for d in common if not (pd.isna(m1[d]) and pd.isna(m2[d])) and not (pd.notna(m1[d]) and pd.notna(m2[d]) and abs(m1[d] - m2[d]) < 0.05)]
            print(f"Overlap: {len(overlap)} days, value differences: {len(diffs)}")
            if diffs:
                print(f"  first few differences: {diffs[:10]}")

    # Filter to study period
    df_all["day_dt"] = pd.to_datetime(df_all["day"])
    df_all = df_all[df_all["day_dt"] >= START_DATE].sort_values("day_dt").reset_index(drop=True)
    df_all = df_all.drop(columns=["day_dt"])

    print("\n--- SUMMARY ---")
    print(f"Rows: {len(df_all)}")
    print(f"Date range: {df_all['day'].min()} to {df_all['day'].max()}")
    valid = df_all["precipitation_mm"].notna().sum()
    nulls = df_all["precipitation_mm"].isna().sum()
    print(f"Valid days: {valid}, Null days: {nulls}")
    print(f"Valid pct: {valid / len(df_all) * 100:.1f}%")
    if valid:
        s = df_all["precipitation_mm"].dropna()
        print(f"Min: {s.min():.1f} mm, Max: {s.max():.1f} mm, Mean: {s.mean():.2f} mm")

    full_range = pd.date_range(df_all["day"].min(), df_all["day"].max(), freq="D").date
    missing_dates = sorted(set(full_range) - set(df_all["day"]))
    print(f"Missing dates (not in file): {len(missing_dates)}")
    if 0 < len(missing_dates) <= 20:
        print(f"  {missing_dates}")
    elif len(missing_dates) > 20:
        print(f"  first: {missing_dates[:10]}")
        print(f"  last: {missing_dates[-10:]}")

    df_all["year"] = df_all["day"].apply(lambda d: d.year)
    df_all["month"] = df_all["day"].apply(lambda d: d.month)
    monthly = df_all.groupby(["year", "month"]).agg(
        days=("day", "count"),
        valid=("precipitation_mm", lambda x: x.notna().sum()),
        nulls=("precipitation_mm", lambda x: x.isna().sum()),
        mm=("precipitation_mm", "sum")
    ).reset_index()
    print("\n--- LAST 14 MONTHS ---")
    print(monthly.tail(14).to_string(index=False))

    nov2026 = df_all[(df_all["year"] == 2026) & (df_all["month"] == 11)]
    print("\n--- NOV 2026 ---")
    if len(nov2026):
        print(f"Days: {len(nov2026)}, valid: {nov2026['precipitation_mm'].notna().sum()}, total: {nov2026['precipitation_mm'].sum():.1f} mm")
    else:
        print("No November 2026 rows")

    dec2026 = df_all[(df_all["year"] == 2026) & (df_all["month"] == 12)]
    print("\n--- DEC 2026 (partial) ---")
    if len(dec2026):
        print(f"Days: {len(dec2026)}, valid: {dec2026['precipitation_mm'].notna().sum()}, total: {dec2026['precipitation_mm'].sum():.1f} mm")
        print(f"Last day: {dec2026['day'].max()}")

    df_out = df_all[["day", "precipitation_mm"]].copy()
    df_out["day"] = df_out["day"].astype(str)
    df_out.to_csv(OUT_CSV, index=False)
    print(f"\nSaved: {OUT_CSV}")