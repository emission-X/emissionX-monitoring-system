# eMission-X Environmental Monitoring System (EMS)

An automated, modular environmental monitoring system designed for **eMission-X gGmbH**. 

This system pulls satellite and weather data to automatically generate monthly 1-page scientific briefings on rewetting progress, peatland restoration, and ecosystem resilience across eMission-X properties.

## 🏗️ System Architecture

The system is built in Python 3.12 and is designed to be fully modular and deployable via Docker on eMission-X's local server infrastructure (Synology NAS).

1. **Configuration (`config.json`):** Properties are managed here. To add a new plot, simply add its coordinates and control site to the JSON file. No Python coding required.
2. **Data Pipeline:** Automatically fetches Sentinel-2 (NDVI, NDMI) and Sentinel-1 Radar (VV) data from Google Earth Engine. It also fetches dynamic historical rainfall data from the Open-Meteo API.
3. **Output Engine:** Generates a 1-page PDF executive briefing for each property containing:
    * Latest monthly observations.
    * Comparison with the previous year (same month).
    * Control site comparison (if applicable).
    * A 10-year rainfall trend chart.
    * Automated summary (observational only).
    * Data quality and cloud cover disclaimers.
4. **Archiving:** Automatically saves raw numerical data to CSV files to build a permanent historical database.

## 📂 Repository Structure

*   `config.json`: Project ID, output directory, property boundaries, and control site links.
*   `scripts/modular_pipeline.py`: The complete Python V3.0 data engine.
*   `results/`: The output folder containing generated PDF reports and CSV databases.
*   `requirements.txt`: The Python dependencies needed to run the system.
*   `Dockerfile`: The configuration to build the Python 3.12 container.

## 🚀 Current Features (V3.0)

*   **Dynamic Monthly Reporting:** Automatically calculates the last completed month (so if run on Dec 1st, it reports on November).
*   **Multi-Sensor:** Combines optical (NDVI/NDMI) and radar (VV) data.
*   **Control Sites:** Compares restoration properties against unrestored reference areas.
*   **Scientific Transparency:** The PDF explicitly distinguishes between raw observations and ecological interpretations.

## 🐳 Deployment on eMission-X Synology NAS

This system is fully Dockerized and ready to run on the eMission-X Synology DS220+.

### Installation Steps
1. Clone this repository to the Synology NAS.
2. Authenticate Google Earth Engine (Run `earthengine authenticate` once on a local machine, then copy the `.config/earthengine` folder to the NAS).
3. Build the Docker image:
   `docker build -t emissionx-monitor .`
4. Run the container:
   `docker run --rm -v $(pwd)/results:/app/results -v $(pwd)/.config:/root/.config emissionx-monitor`

### Automating Monthly Runs
Use the Synology **Task Scheduler** to run the `docker run` command automatically on the 1st of every month.

## 👩‍💻 Author
**Aamna Naveed**  
*Scientific Monitoring & GIS Developer, eMission-X*
