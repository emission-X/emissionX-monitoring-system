# eMission-X Monitoring - PDF regeneration from existing CSVs
# Reads results/<site_id>_monitoring_full.csv, writes results/<site_id>_report_YYYY-MM.pdf
# No GEE, no network.
# Changes: valid pixel count in Latest Observations + low-pixel flag; short rolling lines.

import os
import json
import pandas as pd
import numpy as np
from datetime import datetime, timezone
from fpdf import FPDF
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt

with open('config.json', 'r', encoding='utf-8') as f:
    config = json.load(f)

OUTPUT_DIR = config.get("output_dir", "results")

LOW_PIXEL_THRESHOLD = 20

now_utc = datetime.now(timezone.utc)
if now_utc.month == 1:
    REPORTING_YEAR = now_utc.year - 1
    REPORTING_MONTH = 12
else:
    REPORTING_YEAR = now_utc.year
    REPORTING_MONTH = now_utc.month - 1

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
    """Short numeric rolling line, e.g. '43.2 / 71.0 / 92.5'. Skips if all NaN."""
    vals = []
    for mm in (mm30, mm60, mm90):
        if mm is None or pd.isna(mm):
            vals.append("-")
        else:
            vals.append(f"{mm:.1f}")
    if all(v == "-" for v in vals):
        return None
    return " / ".join(vals)

def build_pdf_for_site(df_site, site_name, sid, api_release):
    rep = df_site[(df_site['year'] == REPORTING_YEAR) & (df_site['month'] == REPORTING_MONTH)]
    if rep.empty:
        print(f"  {sid}: no reporting month row, skipping")
        return None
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
    pdf.cell(0, 6, f"API release: {api_release}", new_x="LMARGIN", new_y="NEXT")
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

    pdf_path = os.path.join(OUTPUT_DIR, f"{sid}_report_{REPORTING_YEAR}-{REPORTING_MONTH:02d}.pdf")
    pdf.output(pdf_path)

    if os.path.exists(chart1): os.remove(chart1)
    if os.path.exists(chart2): os.remove(chart2)

    return pdf_path

def main():
    csv_files = sorted([f for f in os.listdir(OUTPUT_DIR) if f.endswith('_monitoring_full.csv')])
    print(f"Found {len(csv_files)} CSVs in {OUTPUT_DIR}")

    done = 0
    for fname in csv_files:
        sid = fname.replace('_monitoring_full.csv', '')
        csv_path = os.path.join(OUTPUT_DIR, fname)
        try:
            df = pd.read_csv(csv_path)
            site_name = df['site_name'].iloc[0] if 'site_name' in df.columns and len(df) else sid
            api_release = df['api_release'].iloc[0] if 'api_release' in df.columns and len(df) else ""
            out = build_pdf_for_site(df, site_name, sid, api_release)
            if out:
                print(f"  [{done+1}/{len(csv_files)}] {sid} -> {out}")
                done += 1
        except Exception as e:
            print(f"  ERROR {sid}: {e}")

    print(f"\nDone. {done} PDFs regenerated.")

if __name__ == '__main__':
    main()
