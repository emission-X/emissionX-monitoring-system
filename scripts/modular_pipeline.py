import ee
import pandas as pd
import matplotlib.pyplot as plt
from fpdf import FPDF
import os
import json
import requests
from datetime import datetime, timedelta

# 1. Load the config file
with open('config.json', 'r') as f:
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

# Function to calculate indices safely (using a 3-month window to avoid empty images)
def get_monthly_data(area, year, month):
    # Look 1 month before and 1 month after to ensure we get a clear image
    start_date = f'{year}-{max(1, month-1):02d}-01'
    end_date = f'{year}-{min(12, month+1):02d}-28'
        
    s2 = ee.ImageCollection('COPERNICUS/S2_SR_HARMONIZED') \
        .filterBounds(area).filterDate(start_date, end_date) \
        .filter(ee.Filter.lt('CLOUDY_PIXEL_PERCENTAGE', 30)).median().clip(area)
    
    if s2.bandNames().size().getInfo() == 0:
        return {'NDVI': 0, 'NDMI': 0, 'Radar_VV': 0}
    
    ndvi = s2.normalizedDifference(['B8', 'B4']).rename('NDVI')
    ndmi = s2.normalizedDifference(['B8', 'B11']).rename('NDMI')
    
    s1 = ee.ImageCollection('COPERNICUS/S1_GRD') \
        .filterBounds(area).filterDate(start_date, end_date) \
        .filter(ee.Filter.listContains('transmitterReceiverPolarisation', 'VV')) \
        .select('VV').median().clip(area)
    
    combined = ndvi.addBands(ndmi).addBands(s1)
    stats = combined.reduceRegion(reducer=ee.Reducer.mean(), geometry=area, scale=10, maxPixels=1e9)
    
    return {
        'NDVI': round(stats.get('NDVI').getInfo(), 3) if stats.get('NDVI').getInfo() else 0,
        'NDMI': round(stats.get('NDMI').getInfo(), 3) if stats.get('NDMI').getInfo() else 0,
        'Radar_VV': round(stats.get('VV').getInfo(), 3) if stats.get('VV').getInfo() else 0
    }

# 6. Loop through properties
for prop in config['properties']:
    if prop['type'] == 'control_site':
        continue
        
    prop_name = prop['name']
    bbox = prop['bounding_box']
    lat = (bbox[1] + bbox[3]) / 2
    lon = (bbox[0] + bbox[2]) / 2
    area = ee.Geometry.Rectangle(bbox)
    
    print(f"\nProcessing {prop_name} for Month {current_month}, {current_year}...")
    
    current_data = get_monthly_data(area, current_year, current_month)
    prev_data = get_monthly_data(area, prev_year, current_month)
    
    # Fetch Dynamic Rainfall
    rainfall_data = []
    years = list(range(current_year - 10, current_year + 1))
    try:
        # API only goes up to 2025 for historical, so we handle 2026 as a fallback
        weather_url = f"https://archive-api.open-meteo.com/v1/archive?latitude={lat}&longitude={lon}&start_date={current_year-10}-01-01&end_date={prev_year}-12-31&daily=precipitation_sum&timezone=Europe%2FBerlin"
        weather_response = requests.get(weather_url).json()
        dates = pd.to_datetime(weather_response['daily']['time'])
        rain = weather_response['daily']['precipitation_sum']
        weather_df = pd.DataFrame({'Date': dates, 'Rainfall': rain})
        
        for year in years:
            if year == current_year:
                # If we are in 2026, use the 2025 value as a fallback for the chart
                rainfall_data.append(rainfall_data[-1] if rainfall_data else 0.0)
            else:
                year_rain = weather_df[(weather_df['Date'].dt.year == year) & 
                                       (weather_df['Date'].dt.month == current_month)]['Rainfall'].sum()
                rainfall_data.append(round(year_rain, 1) if not pd.isna(year_rain) else 0.0)
    except Exception as e:
        rainfall_data = [0] * len(years)

    # Control Site Comparison
    control_data = None
    control_name = prop.get('control_site')
    if control_name:
        for c_prop in config['properties']:
            if c_prop['name'] == control_name:
                c_area = ee.Geometry.Rectangle(c_prop['bounding_box'])
                control_current = get_monthly_data(c_area, current_year, current_month)
                control_prev = get_monthly_data(c_area, prev_year, current_month)
                control_data = {'current_ndmi': control_current['NDMI'], 'prev_ndmi': control_prev['NDMI']}
                break

    # Chart
    chart_filename = f'temp_chart_{prop_name.replace(" ", "_")}.png'
    plt.figure(figsize=(10, 4))
    plt.plot(years, rainfall_data, color='blue', marker='o', label='Rainfall (mm)')
    plt.title(f"{prop_name} - 10 Year Rainfall Trend (Month {current_month})")
    plt.xlabel("Year"); plt.ylabel("Rainfall (mm)"); plt.grid(True)
    plt.savefig(chart_filename, bbox_inches='tight')
    plt.close()

    # Generate PDF
    pdf = PDF()
    pdf.add_page()
    pdf.set_font('Helvetica', 'B', 14)
    pdf.cell(0, 10, f'Property: {prop_name}', new_x="LMARGIN", new_y="NEXT")
    pdf.ln(2)
    
    pdf.set_font('Helvetica', 'B', 11)
    pdf.cell(0, 8, f'Latest Observations ({current_month}/{current_year}):', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font('Helvetica', '', 10)
    pdf.cell(0, 6, f"NDVI: {current_data['NDVI']} | NDMI: {current_data['NDMI']} | Radar VV: {current_data['Radar_VV']}", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    pdf.set_font('Helvetica', 'B', 11)
    pdf.cell(0, 8, f'Comparison with {prev_year}:', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font('Helvetica', '', 10)
    pdf.cell(0, 6, f"NDVI: {current_data['NDVI']} (Prev. Year: {prev_data['NDVI']})", new_x="LMARGIN", new_y="NEXT")
    pdf.cell(0, 6, f"NDMI: {current_data['NDMI']} (Prev. Year: {prev_data['NDMI']})", new_x="LMARGIN", new_y="NEXT")
    pdf.ln(3)

    if control_data:
        pdf.set_font('Helvetica', 'B', 11)
        pdf.cell(0, 8, f'Control Site Comparison ({control_name}):', new_x="LMARGIN", new_y="NEXT")
        pdf.set_font('Helvetica', '', 10)
        pdf.cell(0, 6, f"Control NDMI: {control_data['current_ndmi']} (Prev. Year: {control_data['prev_ndmi']})", new_x="LMARGIN", new_y="NEXT")
        pdf.ln(3)

    pdf.image(chart_filename, x=15, w=180)
    pdf.ln(5)

    pdf.set_font('Helvetica', 'B', 11)
    pdf.cell(0, 8, 'Automated Summary:', new_x="LMARGIN", new_y="NEXT")
    pdf.set_font('Helvetica', '', 10)
    summary = f"In {current_month}/{current_year}, NDVI is {current_data['NDVI']} (compared to {prev_data['NDVI']} last year). NDMI is {current_data['NDMI']} (compared to {prev_data['NDMI']} last year)."
    pdf.multi_cell(0, 6, summary)
    pdf.ln(3)

    pdf.set_font('Helvetica', 'I', 9)
    pdf.multi_cell(0, 5, "Data Quality Note: This report uses Sentinel-2 (10m) and Sentinel-1 Radar. Cloud coverage may affect optical indices. Spatial resolution is limited for small properties. This is an observational report, not a validated ecological impact assessment.")

    output_filename = os.path.join(output_dir, f'{prop_name.replace(" ", "_")}_Monthly_Report.pdf')
    pdf.output(output_filename)
    
    if os.path.exists(chart_filename): os.remove(chart_filename)
    print(f"✅ Success! {prop_name} report saved to {output_filename}")

print("\nAll properties processed successfully!")
