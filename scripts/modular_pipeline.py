import ee
import pandas as pd
import matplotlib.pyplot as plt
from fpdf import FPDF
import os
import json
import requests
import numpy as np
from datetime import datetime, timedelta

# 1. Load the config
with open('config.json', 'r', encoding='utf-8') as f:
    config = json.load(f)

# 2. Initialize Earth Engine
project_id = config.get("project_id", "emissionx-cloud")
ee.Initialize(project=project_id)

# 3. Dates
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

# 5. Load the Master GeoJSON
with open(config['master_geojson'], 'r', encoding='utf-8') as f:
    master_data = json.load(f)

# 6. Group geometries by site_id
sites = {}
for feature in master_data['features']:
    site_id = feature['properties']['site_id']
    site_name = feature['properties']['site_name']
    if site_id not in sites:
        sites[site_id] = {'name': site_name, 'coordinates': []}
    geom = feature['geometry']
    if geom['type'] == 'Polygon':
        sites[site_id]['coordinates'].append(geom['coordinates'])
    elif geom['type'] == 'MultiPolygon':
        for poly in geom['coordinates']:
            sites[site_id]['coordinates'].append(poly)

# 7. Bright Sky Rainfall Function (10-year fetch)
def fetch_brightsky_rainfall_10yr(lat, lon):
    """Fetches 10 years of rainfall (2017-2026) and sums by year for the specific month."""
    results = {}
    # We will query year by year to avoid huge requests
    for year in range(2017, 2027):
        start_date = f"{year}-{current_month:02d}-01"
        if current_month == 12:
            end_date = f"{year}-12-31"
        else:
            end_date = f"{year}-{current_month+1:02d}-01"
            
        base_url = "https://api.brightsky.dev/weather"
        params = {
            "lat": lat, "lon": lon,
            "date": start_date, "last_date": end_date,
            "tz": "Europe/Berlin", "units": "dwd"
        }
        headers = {"User-Agent": "eMissionX-Monitoring (contact: aamna@emission-x.eco)"}
        try:
            response = requests.get(base_url, params=params, headers=headers)
            response.raise_for_status()
            data = response.json()
            if 'weather' in data:
                df = pd.DataFrame(data['weather'])
                df['precipitation'] = pd.to_numeric(df['precipitation'], errors='coerce')
                results[year] = round(df['precipitation'].sum(), 1)
            else:
                results[year] = np.nan
        except:
            results[year] = np.nan
    return results

# 8. PDF Class
class PDF(FPDF):
    def header(self):
        self.set_font('Helvetica', 'B', 16)
        self.cell(0, 10, 'eMission-X Environmental Monitoring', align='C')
        self.ln(10)

# 9. Function to get satellite data
def get_monthly_data(area, year, month):
    start_date = f'{year}-{month:02d}-01'
    end_date = f'{year}-{month+1:02d}-01' if month < 12 else f'{year}-12-31'
    s2 = ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED') \
        .filterBounds(area).filterDate(start_date, end_date) \
        .filter(ee.Filter.lt('CLOUDY_PIXEL_PERCENTAGE', 30)).median().clip(area)
    if s2.bandNames().size().getInfo() == 0:
        return {'NDVI': np.nan, 'NDMI': np.nan, 'Radar_VV': np.nan}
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
        'Radar_VV': round(stats.get('VV').getInfo(), 3) if stats.get('VV').getInfo() else np.nan
    }

# 10. Loop through all sites
for site_id, site_info in sites.items():
    prop_name = site_info['name']
    print(f"\nProcessing {prop_name}...")
    if len(site_info['coordinates']) == 1:
        area = ee.Geometry.Polygon(site_info['coordinates'][0])
    else:
        area = ee.Geometry.MultiPolygon(site_info['coordinates'])

    centroid = area.centroid().coordinates().getInfo()
    lon = centroid[0]
    lat = centroid[1]
    
    # Satellite Data
    data_current = get_monthly_data(area, current_year, current_month)
    data_prev = get_monthly_data(area, prev_year, current_month)
    data_prev_prev = get_monthly_data(area, prev_prev_year, current_month)
    
    # Rainfall Data (10 years)
    print("  Fetching 10-year rainfall from Bright Sky...")
    rainfall_dict = fetch_brightsky_rainfall_10yr(lat, lon)
    
    # Save CSV (3 years)
    csv_data = [
        {'Year': current_year, 'Month': current_month, 'NDVI': data_current['NDVI'], 'NDMI': data_current['NDMI'], 'Radar_VV': data_current['Radar_VV'], 'Rainfall_mm': rainfall_dict.get(current_year, np.nan)},
        {'Year': prev_year, 'Month': current_month, 'NDVI': data_prev['NDVI'], 'NDMI': data_prev['NDMI'], 'Radar_VV': data_prev['Radar_VV'], 'Rainfall_mm': rainfall_dict.get(prev_year, np.nan)},
        {'Year': prev_prev_year, 'Month': current_month, 'NDVI': data_prev_prev['NDVI'], 'NDMI': data_prev_prev['NDMI'], 'Radar_VV': data_prev_prev['Radar_VV'], 'Rainfall_mm': rainfall_dict.get(prev_prev_year, np.nan)}
    ]
    df_csv = pd.DataFrame(csv_data)
    csv_filename = os.path.join(output_dir, f'{prop_name.replace(" ", "_")}_Data_V5.4.csv')
    df_csv.to_csv(csv_filename, index=False)

    # Generate Chart
    chart_filename = f'temp_chart_{prop_name.replace(" ", "_")}.png'
    plt.figure(figsize=(8, 3))
    # Filter out NaN values for plotting
    years = [y for y in range(2017, 2027)]
    rain_values = [rainfall_dict.get(y, np.nan) for y in years]
    valid_years = [y for y, r in zip(years, rain_values) if not pd.isna(r)]
    valid_rain = [r for r in rain_values if not pd.isna(r)]
    plt.plot(valid_years, valid_rain, color='blue', marker='o')
    plt.title(f"{prop_name} - 10 Year Rainfall Trend (Month {current_month})")
    plt.xlabel("Year"); plt.ylabel("Rainfall (mm)"); plt.grid(True)
    plt.xticks(valid_years)
    plt.savefig(chart_filename, bbox_inches='tight')
    plt.close()

    # Generate PDF
    pdf = PDF()
    pdf.add_page()
    pdf.set_font('Helvetica', 'B', 14)
    pdf.cell(0, 10, f'Property: {prop_name}', new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    
    pdf.set_font('Helvetica', 'B', 11)
    pdf.cell(0, 8, 'Latest Observations:', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font('Helvetica', '', 10)
    pdf.cell(0, 6, f"NDVI: {data_current['NDVI']} | NDMI: {data_current['NDMI']} | Radar: {data_current['Radar_VV']} | Rain: {rainfall_dict.get(current_year, 'No Data')} mm", new_x="LMARGIN", new_y="NEXT")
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

    # Add Chart
    pdf.image(chart_filename, x=15, w=120)
    
    output_filename = os.path.join(output_dir, f'{prop_name.replace(" ", "_")}_Report_V5.4.pdf')
    pdf.output(output_filename)
    
    if os.path.exists(chart_filename): os.remove(chart_filename)
    print(f"✅ Saved {prop_name} (Rain: {rainfall_dict.get(current_year, 'NaN')} mm)")

print("\nAll properties processed successfully with V5.4 Bright Sky & 10-year charts!")
