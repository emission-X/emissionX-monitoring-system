# Add S2_usable_for_analysis, S2_usable_reason, S1_usable_for_analysis, S1_usable_reason
# Reads results/<site_id>_monitoring_full.csv for all sites, adds columns, writes back.
# No GEE. Derived from existing flags only.

import os
import glob
import json
import pandas as pd
import numpy as np

with open('config.json', 'r', encoding='utf-8') as f:
    config = json.load(f)

OUTPUT_DIR = config.get("output_dir", "results")

def s2_usable(row):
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

def s1_usable(row):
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
        return True, ""  # still usable, just a note
    return False, f"Unusable flag: {flag}"

def process_csv(path):
    df = pd.read_csv(path)
    s2_res = df.apply(lambda r: s2_usable(r), axis=1)
    s1_res = df.apply(lambda r: s1_usable(r), axis=1)

    df["S2_usable_for_analysis"] = [r[0] for r in s2_res]
    df["S2_usable_reason"] = [r[1] for r in s2_res]
    df["S1_usable_for_analysis"] = [r[0] for r in s1_res]
    df["S1_usable_reason"] = [r[1] for r in s1_res]

    # Reorder: put usable columns right after the S2 and S1 blocks
    cols = list(df.columns)
    # Remove the new ones
    new_cols = ["S2_usable_for_analysis", "S2_usable_reason", "S1_usable_for_analysis", "S1_usable_reason"]
    cols = [c for c in cols if c not in new_cols]

    # Insert S2 usable after S2_thresholds, S1 usable after S1_resolution
    try:
        i_s2 = cols.index("S2_thresholds") + 1
    except ValueError:
        i_s2 = len(cols)
    cols = cols[:i_s2] + ["S2_usable_for_analysis", "S2_usable_reason"] + cols[i_s2:]

    try:
        i_s1 = cols.index("S1_resolution") + 1
    except ValueError:
        i_s1 = len(cols)
    cols = cols[:i_s1] + ["S1_usable_for_analysis", "S1_usable_reason"] + cols[i_s1:]

    df = df[cols]
    df.to_csv(path, index=False)

    s2_true = df["S2_usable_for_analysis"].sum()
    s1_true = df["S1_usable_for_analysis"].sum()
    print(f"  {os.path.basename(path)}: {len(df)} rows, S2 usable {s2_true}, S1 usable {s1_true}")

def main():
    files = sorted(glob.glob(os.path.join(OUTPUT_DIR, "*_monitoring_full.csv")))
    print(f"Found {len(files)} CSVs in {OUTPUT_DIR}")
    for fp in files:
        process_csv(fp)
    print("\nDone. All CSVs updated.")

if __name__ == "__main__":
    main()