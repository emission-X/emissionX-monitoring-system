import ee
import pandas as pd
import matplotlib.pyplot as plt
from fpdf import FPDF
import os
import json
import requests
import numpy as np
from datetime import datetime, timedelta

# 1. Load the config file
with open('config.json', 'r', encoding='utf-8') as f:
    config = json.load(f)

# 2. Initialize Earth Engine
project_id = config.get("project_id", "emissionx-cloud")
ee.Initialize(project=project_id)

# 3. BULLETPROOF DATE LOGIC: Get the last completed month
now = datetime.now()
first_day_of_this_month = now.replace(day=1)
last_month_date = first_day_of_this_month - timedelta(days=1)

current_month = last_month_date.month
current_year = last_month_date.year
prev_year = current_year - 1
prev_prev_year = current_year - 2

# 4. Setup Output Directory
output_dir = config.get("output_dir", "results")
if not os.path.exists(output_dir):
    os.makedirs(output_dir)

# 5. Create the PDF class
class PDF(FPDF):
    def header(self):
        self.set_font('Helvetica', 'B', 16)
        self.cell(0, 10, 'eMission-X Environmental Monitoring', align='C')
        self.ln(10)
        self.set_font('Helvetica', 'I', 10)
        self.cell(0, 10, f'Report Generated: {now.strftime("%B %Y")}', align='C')
        self.ln(15)

# Function to calculate indices safely for EXACT calendar months
def get_monthly_data(area, year, month):
    start_date = f'{year}-{month:02d}-01'
    if month == 12:
        end_date = f'{year}-12-31'
    else:
        end_date = f'{year}-{month+1:02d}-01'
        
    s2 = ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED') \
        .filterBounds(area).filterDate(start_date, end_date) \
        .filter(ee.Filter.lt('CLOUDY_PIXEL_PERCENTAGE', 30)).median().clip(area)
    
    if s2.bandNames().size().getInfo() == 0:
        return {'NDVI': np.nan, 'NDMI': np.nan, 'Radar_VV': np.nan, 'Cloud_Cover': np.nan}
    
    cloud_cover = ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED') \
        .filterBounds(area).filterDate(start_date, end_date).first().get('CLOUDY_PIXEL_PERCENTAGE').getInfo()
    
    ndvi = s2.normalizedDifference(['B8', 'B4']).rename('NDVI')
    ndmi = s2.normalizedDifference(['B8', 'B11']).rename('NDMI')
    
    s1 = ee.ImageCollection('COPERNICUS/S1_GRD') \
        .filterBounds(area).filterDate(start_date, end_date) \
        .filter(ee.Filter.listContains('transmitterReceiverPolarisation', 'VV')) \
        .select('VV').median().clip(area)
    
    combined = ndvi.addBands(ndmi).addBands(s1)
    stats = combined.reduceRegion(reducer=ee.Reducer.mean(), geometry=area, scale=10, maxPixels=1e9)
    
    return {
        'NDVI': round(stats.get('NDVI').getInfo(), 3) if stats.get('NDVI').getInfo() else np.nan,
        'NDMI': round(stats.get('NDMI').getInfo(), 3) if stats.get('NDMI').getInfo() else np.nan,
        'Radar_VV': round(stats.get('VV').getInfo(), 3) if stats.get('VV').getInfo() else np.nan,
        'Cloud_Cover': cloud_cover
    }

# 6. Loop through properties
for prop in config['properties']:
    if prop['type'] == 'control_site':
        continue
        
    prop_name = prop['name']
    
    if 'geojson_file' in prop:
        with open(prop['geojson_file'], 'r', encoding='utf-8') as gf:
            gj = json.load(gf)
            coords = gj['features'][0]['geometry']['coordinates']
            area = ee.Geometry.Polygon(coords)
    else:
        bbox = prop['bounding_box']
        area = ee.Geometry.Rectangle(bbox)

    centroid = area.centroid().coordinates().getInfo()
    lon = centroid[0]
    lat = centroid[1]
    
    print(f"\nProcessing {prop_name} for Month {current_month}, {current_year}...")
    
    data_current = get_monthly_data(area, current_year, current_month)
    data_prev = get_monthly_data(area, prev_year, current_month)
    data_prev_prev = get_monthly_data(area, prev_prev_year, current_month)
    
    # --- Fetch Rainfall (Placeholder for Netatmo/BrightSky) ---
    rainfall_current = np.nan
    rainfall_prev = np.nan
    rainfall_prev_prev = np.nan
    try:
        weather_url = f"https://archive-api.open-meteo.com/v1/archive?latitude={lat}&longitude={lon}&start_date={prev_prev_year}-01-01&end_date={prev_year}-12-31&daily=precipitation_sum&timezone=Europe%2FBerlin"
        weather_response = requests.get(weather_url).json()
        dates = pd.to_datetime(weather_response['daily']['time'])
        rain = weather_response['daily']['precipitation_sum']
        weather_df = pd.DataFrame({'Date': dates, 'Rainfall': rain})
        
        r_prev = weather_df[(weather_df['Date'].dt.year == prev_year) & (weather_df['Date'].dt.month == current_month)]['Rainfall'].sum()
        rainfall_prev = round(r_prev, 1) if not pd.isna(r_prev) else np.nan
        
        r_prev_prev = weather_df[(weather_df['Date'].dt.year == prev_prev_year) & (weather_df['Date'].dt.month == current_month)]['Rainfall'].sum()
        rainfall_prev_prev = round(r_prev_prev, 1) if not pd.isna(r_prev_prev) else np.nan
    except:
        pass

    # --- Control Site Comparison ---
    control_data = None
    control_name = prop.get('control_site')
    if control_name:
        for c_prop in config['properties']:
            if c_prop['name'] == control_name:
                c_area = ee.Geometry.Rectangle(c_prop['bounding_box'])
                c_curr = get_monthly_data(c_area, current_year, current_month)
                c_prev = get_monthly_data(c_area, prev_year, current_month)
                control_data = {'curr': c_curr['NDMI'], 'prev': c_prev['NDMI']}
                break

    # --- SAVE TO CSV ---
    csv_data = [
        {'Year': current_year, 'Month': current_month, 'NDVI': data_current['NDVI'], 'NDMI': data_current['NDMI'], 'Radar_VV': data_current['Radar_VV'], 'Rainfall_mm': rainfall_current, 'Control_NDMI': control_data['curr'] if control_data else np.nan},
        {'Year': prev_year, 'Month': current_month, 'NDVI': data_prev['NDVI'], 'NDMI': data_prev['NDMI'], 'Radar_VV': data_prev['Radar_VV'], 'Rainfall_mm': rainfall_prev, 'Control_NDMI': control_data['prev'] if control_data else np.nan},
        {'Year': prev_prev_year, 'Month': current_month, 'NDVI': data_prev_prev['NDVI'], 'NDMI': data_prev_prev['NDMI'], 'Radar_VV': data_prev_prev['Radar_VV'], 'Rainfall_mm': rainfall_prev_prev, 'Control_NDMI': np.nan}
    ]
    df_csv = pd.DataFrame(csv_data)
    csv_filename = os.path.join(output_dir, f'{prop_name.replace(" ", "_")}_Data_V5.1.csv')
    df_csv.to_csv(csv_filename, index=False)

    # --- Generate Chart (FIXED: Ignores NaN and cleans X-axis) ---
    chart_filename = f'temp_chart_{prop_name.replace(" ", "_")}.png'
    plt.figure(figsize=(8, 3))
    
    valid_years = []
    valid_rainfall = []
    # Filter out NaN values so the chart doesn't look broken
    for yr, rf in zip([prev_prev_year, prev_year, current_year], [rainfall_prev_prev, rainfall_prev, rainfall_current]):
        if not pd.isna(rf):
            valid_years.append(yr)
            valid_rainfall.append(rf)
            
    plt.plot(valid_years, valid_rainfall, color='blue', marker='o')
    plt.title(f"{prop_name} - Rainfall Trend")
    plt.xlabel("Year"); plt.ylabel("Rainfall (mm)"); plt.grid(True)
    # Force X-axis to show clean integers (e.g., 2024, 2025) instead of decimals
    plt.xticks(valid_years) 
    plt.savefig(chart_filename, bbox_inches='tight')
    plt.close()

    # --- Generate PDF ---
    pdf = PDF()
    pdf.add_page()
    pdf.set_font('Helvetica', 'B', 14)
    pdf.cell(0, 10, f'Property: {prop_name}', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font('Helvetica', '', 10)
    pdf.cell(0, 6, f'Reporting Period: {current_month}/{current_year}', new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    
    pdf.set_font('Helvetica', 'B', 11)
    pdf.cell(0, 8, 'Latest Observations:', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font('Helvetica', '', 10)
    pdf.cell(0, 6, f"NDVI: {data_current['NDVI']} | NDMI: {data_current['NDMI']} | Radar VV: {data_current['Radar_VV']} | Rainfall: {rainfall_current} mm", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)

    # 3-Year Table
    pdf.set_font('Helvetica', 'B', 10)
    pdf.cell(0, 8, 'Three-Year Comparison:', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font('Helvetica', 'B', 9)
    pdf.cell(30, 7, 'Year', border=1)
    pdf.cell(35, 7, 'NDVI', border=1)
    pdf.cell(35, 7, 'NDMI', border=1)
    pdf.cell(35, 7, 'Rainfall', border=1)
    pdf.ln()
    
    pdf.set_font('Helvetica', '', 9)
    for row in csv_data:
        pdf.cell(30, 7, str(row['Year']), border=1)
        pdf.cell(35, 7, str(row['NDVI']), border=1)
        pdf.cell(35, 7, str(row['NDMI']), border=1)
        pdf.cell(35, 7, str(row['Rainfall_mm']), border=1)
        pdf.ln()
    pdf.ln(3)

    # Chart
    pdf.image(chart_filename, x=15, w=120)
    pdf.ln(3)

    # Smart Summary
    pdf.set_font('Helvetica', 'B', 11)
    pdf.cell(0, 8, 'Automated Summary:', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font('Helvetica', '', 10)
    
    if control_data:
        ndmi_diff = data_current['NDMI'] - data_prev['NDMI'] if not pd.isna(data_current['NDMI']) and not pd.isna(data_prev['NDMI']) else np.nan
        ctrl_diff = control_data['curr'] - control_data['prev'] if not pd.isna(control_data['curr']) and not pd.isna(control_data['prev']) else np.nan
        summary = f"In {current_month}/{current_year}, NDMI for {prop_name} changed by {ndmi_diff:.3f}. The control site ({control_name}) changed by {ctrl_diff:.3f}."
    else:
        summary = f"In {current_month}/{current_year}, NDVI is {data_current['NDVI']} and NDMI is {data_current['NDMI']}."
    
    pdf.multi_cell(0, 6, summary)
    pdf.ln(2)

    # Data Quality
    pdf.set_font('Helvetica', 'I', 9)
    pdf.multi_cell(0, 5, f"Data Quality Note: Cloud cover was {data_current['Cloud_Cover']}%. This report uses Sentinel-2 (10m) and Sentinel-1 Radar. Observation period: {current_month}/{current_year}.")

    # FIXED: Filename changed to _V5.1.pdf
    output_filename = os.path.join(output_dir, f'{prop_name.replace(" ", "_")}_Monthly_Report_V5.1.pdf')
    pdf.output(output_filename)
    
    if os.path.exists(chart_filename): os.remove(chart_filename)
    print(f"✅ Success! {prop_name} report saved to {output_filename}")

print("\nAll properties processed successfully!")
