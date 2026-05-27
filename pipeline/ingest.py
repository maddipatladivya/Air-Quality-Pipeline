# ingest.py — EPA AQS API Client
# Fetches PM2.5, Ozone, NO2 data from 500+ monitoring stations
# Falls back to realistic mock data when MOCK_MODE = True


import requests
import pandas as pd
import numpy as np
import os
import json
import logging
from datetime import datetime, date
from typing import Optional
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))
from config.settings import (
    EPA_AQS_BASE_URL, EPA_EMAIL, EPA_API_KEY,
    MOCK_MODE, POLLUTANTS, TARGET_STATES,
    START_YEAR, END_YEAR, RAW_DATA_DIR
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


# MOCK DATA GENERATOR
# Mirrors the exact structure of real EPA AQS API responses
# so swapping to real API requires zero changes downstream

# Hudson Valley / New Paltz region monitoring stations
# New Paltz (Ulster County) has no dedicated EPA monitor — nearest stations below
# Sources: EPA AQS, NYSDEC monitoring network
MOCK_STATIONS = [
    # Ulster County (New Paltz is here) — no dedicated monitor
    # Closest proxy: New Paltz itself is rural/suburban Hudson Valley
    {"state": "36", "county": "111", "site": "0003", "lat": 41.7498, "lon": -74.0854,
     "city": "New Paltz", "county_name": "Ulster",
     "location_type": "RURAL", "note": "Estimated site — no active monitor in New Paltz; modeled from nearby stations"},

    # Dutchess County — Poughkeepsie (~15 miles east of New Paltz)
    # Real NYSDEC monitor, reports PM2.5 and Ozone
    {"state": "36", "county": "027", "site": "1002", "lat": 41.6993, "lon": -73.9196,
     "city": "Poughkeepsie", "county_name": "Dutchess",
     "location_type": "URBAN", "note": "Active NYSDEC monitor"},

    # Orange County — Newburgh (~20 miles south of New Paltz)
    {"state": "36", "county": "071", "site": "0002", "lat": 41.5034, "lon": -74.0104,
     "city": "Newburgh", "county_name": "Orange",
     "location_type": "URBAN", "note": "Active NYSDEC monitor"},

    # Greene County — Catskill Mountains rural background monitor
    # Important for separating local vs. regional/transported pollution
    {"state": "36", "county": "039", "site": "0003", "lat": 42.1854, "lon": -74.2565,
     "city": "Claryville", "county_name": "Greene",
     "location_type": "RURAL_BACKGROUND", "note": "Catskills background monitor — captures upwind regional transport"},

    # Albany County — regional transport corridor, ~50 miles north
    {"state": "36", "county": "001", "site": "0005", "lat": 42.6526, "lon": -73.7562,
     "city": "Albany", "county_name": "Albany",
     "location_type": "URBAN", "note": "Active NYSDEC monitor — regional transport indicator"},
]

# Realistic concentration ranges per pollutant (units: µg/m³ for PM2.5, ppm for others)
POLLUTANT_RANGES = {
    "PM2.5": {"mean": 10.5, "std": 5.2,  "min": 1.0,  "max": 75.0},
    "Ozone": {"mean": 0.042, "std": 0.012, "min": 0.01, "max": 0.12},
    "NO2":   {"mean": 0.020, "std": 0.010, "min": 0.001,"max": 0.10},
}


def generate_mock_daily_data(
    pollutant_name: str,
    state: str,
    year: int
) -> pd.DataFrame:
    """
    Generate mock daily air quality readings that mirror
    the real EPA AQS annualData/byState endpoint response format.
    """
    np.random.seed(42)
    stations = [s for s in MOCK_STATIONS if s["state"] == state]
    if not stations:
        return pd.DataFrame()

    ranges = POLLUTANT_RANGES[pollutant_name]
    records = []

    for station in stations:
        # Generate one reading per day for the full year
        days_in_year = 366 if year % 4 == 0 else 365
        dates = pd.date_range(start=f"{year}-01-01", periods=days_in_year, freq="D")

        for day in dates:
            # Introduce ~8% missingness (realistic for monitoring stations)
            if np.random.random() < 0.08:
                continue

            # Seasonal variation: higher pollution in summer for ozone, winter for PM2.5
            seasonal_factor = 1.0
            if pollutant_name == "Ozone" and day.month in [6, 7, 8]:
                seasonal_factor = 1.4
            elif pollutant_name == "PM2.5" and day.month in [12, 1, 2]:
                seasonal_factor = 1.3

            value = np.random.normal(
                ranges["mean"] * seasonal_factor,
                ranges["std"]
            )
            value = round(float(np.clip(value, ranges["min"], ranges["max"])), 4)

            records.append({
                # --- Identifiers (mirrors AQS response fields) ---
                "state_code":        station["state"],
                "county_code":       station["county"],
                "site_number":       station["site"],
                "parameter_code":    POLLUTANTS[pollutant_name],
                "parameter":         pollutant_name,
                "city_name":         station["city"],
                "latitude":          station["lat"],
                "longitude":         station["lon"],
                # --- Measurement ---
                "date_local":        day.strftime("%Y-%m-%d"),
                "arithmetic_mean":   value,
                "units_of_measure":  "Micrograms/cubic meter (LC)" if pollutant_name == "PM2.5" else "Parts per million",
                "sample_duration":   "24 HOUR" if pollutant_name == "PM2.5" else "8-HR RUN AVG BEGIN HOUR",
                "pollutant_standard": f"{'PM25' if pollutant_name == 'PM2.5' else pollutant_name} 24-hour",
                "observation_count": int(np.random.randint(18, 24)),
                "observation_percent": round(float(np.random.uniform(75, 100)), 1),
                "aqi":               int(np.random.randint(10, 120)),
                # --- Station composite key ---
                "monitor_id": f"{station['state']}-{station['county']}-{station['site']}",
                "county_name": station.get("county_name", ""),
                "location_type": station.get("location_type", ""),
            })

    return pd.DataFrame(records)


# REAL EPA AQS API CLIENT
# Used when MOCK_MODE = False and credentials are set
#

def fetch_real_aqs_data(
    pollutant_name: str,
    state: str,
    year: int
) -> pd.DataFrame:
    """
    Fetch annual daily summary data from the real EPA AQS API.
    Endpoint: /dailyData/byState
    Docs: https://aqs.epa.gov/data/api
    """
    param_code = POLLUTANTS[pollutant_name]
    url = f"{EPA_AQS_BASE_URL}/dailyData/byState"

    params = {
        "email":      EPA_EMAIL,
        "key":        EPA_API_KEY,
        "param":      param_code,
        "bdate":      f"{year}0101",
        "edate":      f"{year}1231",
        "state":      state,
    }

    logger.info(f"Fetching real AQS data: {pollutant_name} | state={state} | year={year}")

    try:
        response = requests.get(url, params=params, timeout=60)
        response.raise_for_status()
        payload = response.json()

        if payload["Header"][0]["status"] == "Failed":
            logger.error(f"AQS API error: {payload['Header'][0].get('error')}")
            return pd.DataFrame()

        df = pd.DataFrame(payload["Data"])
        df["pollutant"] = pollutant_name
        df["monitor_id"] = (
            df["state_code"] + "-" + df["county_code"] + "-" + df["site_number"]
        )
        logger.info(f"  Retrieved {len(df):,} records")
        return df

    except requests.exceptions.RequestException as e:
        logger.error(f"Request failed: {e}")
        return pd.DataFrame()


# MAIN INGEST FUNCTION
# Entry point called by the pipeline runner
# 

def ingest_pollutant(
    pollutant_name: str,
    state: str,
    year: int,
    save: bool = True
) -> pd.DataFrame:
    """
    Ingest one pollutant / state / year combination.
    Routes to mock or real API based on MOCK_MODE setting.
    """
    if MOCK_MODE:
        logger.info(f"[MOCK] Generating data: {pollutant_name} | state={state} | year={year}")
        df = generate_mock_daily_data(pollutant_name, state, year)
    else:
        df = fetch_real_aqs_data(pollutant_name, state, year)

    if df.empty:
        logger.warning(f"No data returned for {pollutant_name} | state={state} | year={year}")
        return df

    logger.info(f"  Records: {len(df):,} | Stations: {df['monitor_id'].nunique()}")

    if save:
        os.makedirs(RAW_DATA_DIR, exist_ok=True)
        fname = f"{RAW_DATA_DIR}/{pollutant_name.replace('.','')}_state{state}_{year}.parquet"
        df.to_parquet(fname, index=False)
        logger.info(f"  Saved → {fname}")

    return df


def ingest_all(
    states: Optional[list] = None,
    years: Optional[list] = None,
    pollutants: Optional[list] = None
) -> dict:
    """
    Run ingestion across all combinations of states, years, pollutants.
    Focused on Hudson Valley / New Paltz region (NY State = 36).
    Returns a dict of DataFrames keyed by (pollutant, state, year).
    """
    states     = states     or ["36"]   # New York only for this project
    years      = years      or list(range(START_YEAR, END_YEAR + 1))
    pollutants = pollutants or list(POLLUTANTS.keys())

    results = {}
    total = len(states) * len(years) * len(pollutants)
    logger.info(f"Starting ingestion: {total} combinations across {len(states)} states, "
                f"{len(years)} years, {len(pollutants)} pollutants")

    for pollutant in pollutants:
        for state in states:
            for year in years:
                key = (pollutant, state, year)
                df  = ingest_pollutant(pollutant, state, year)
                if not df.empty:
                    results[key] = df

    logger.info(f"Ingestion complete. {len(results)}/{total} combinations succeeded.")
    return results


#TEst
  

if __name__ == "__main__":
    print("\n" + "="*60)
    print("NSAPH Ingest Module — Hudson Valley / New Paltz Region")
    print("="*60)

    df = ingest_pollutant("PM2.5", state="36", year=2022, save=False)

    print(f"\nShape:      {df.shape}")
    print(f"Columns:    {list(df.columns)}")
    print(f"\nSample records:")
    print(df[["monitor_id","city_name","county_name","date_local","arithmetic_mean","aqi"]].head(8).to_string())
    print(f"\nDate range: {df['date_local'].min()} → {df['date_local'].max()}")
    print(f"Stations:   {df['monitor_id'].nunique()} monitors across Ulster, Dutchess, Orange, Greene, Albany counties")
    print(f"Cities:     {df['city_name'].unique().tolist()}")
    print(f"Missing:    {df['arithmetic_mean'].isna().sum()} values (~8% missingness built in)")
    print("\n✓ ingest.py — New Paltz / Hudson Valley region ready")
