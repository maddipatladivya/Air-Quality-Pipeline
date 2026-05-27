# NSAPH Air Quality & Environmental Health Data Pipeline

---

## Overview

A reproducible data processing pipeline that ingests PM2.5, Ozone, and NO2
measurements from the EPA Air Quality System (AQS) API across monitoring
stations in the **Hudson Valley / New Paltz, New York** region, performs
geospatial linkage to census tract-level demographic data, and exposes the
results via a FastAPI REST API with automated scheduling and SQLite audit logging.


---

## Project Structure

```
nsaph-air-quality-pipeline/
├── config/
│   └── settings.py          # API keys, paths, pollutant codes, geography
├── pipeline/
│   ├── ingest.py             # EPA AQS API client (+ synthetic data fallback)
│   ├── process.py            # Cleaning, exposure metrics, NAAQS flags
│   ├── geo_link.py           # GeoPandas census tract linkage + ACS demographics
│   └── catalog.py            # JSON metadata schema & variable dictionary
├── api/
│   └── main.py               # FastAPI REST endpoints
├── scheduler/
│   └── runner.py             # APScheduler + SQLite audit logging
├── data/
│   ├── raw/                  # Raw parquet files from ingest (gitignored)
│   └── processed/            # Analytic parquet files (gitignored)
├── metadata/                 # JSON catalog files per run
├── requirements.txt
└── README.md
```

---

## Monitoring Stations — Hudson Valley Region

| Monitor ID     | City         | County   | Distance from New Paltz | Role                        |
|----------------|--------------|----------|------------------------|-----------------------------|
| 36-071-0002    | Newburgh     | Orange   | ~20 miles south        | Downstream urban            |
| 36-039-0003    | Claryville   | Greene   | ~25 miles north        | Catskills rural background  |
| 36-001-0005    | Albany       | Albany   | ~50 miles north        | Regional transport corridor |

---

## Analytic Variables Created

All variable names follow epidemiological naming conventions: `{pollutant}_{metric}_{aggregation}`

### Exposure Metrics (per pollutant)
| Variable | Description | Units |
|---|---|---|
| `pm25_daily_mean` | Cleaned daily concentration | µg/m³ |
| `pm25_roll7d_mean` | 7-day rolling mean (short-term exposure) | µg/m³ |
| `pm25_roll28d_mean` | 28-day rolling mean (medium-term) | µg/m³ |
| `pm25_roll365d_mean` | 365-day rolling mean (chronic exposure) | µg/m³ |
| `pm25_annual_mean` | Calendar year mean per monitor | µg/m³ |
| `pm25_daily_z` | Standardized z-score (regression-ready) | dimensionless |

### Missingness Flags
| Variable | Description |
|---|---|
| `pm25_miss_flag` | 1 = missing that station-day |
| `pm25_obs_completeness_pct` | % valid readings in calendar month |

### NAAQS Exceedance Flags
| Variable | Standard |
|---|---|
| `pm25_naaqs_daily_exceed` | 1 if > 35 µg/m³ (24-hr standard) |
| `pm25_naaqs_annual_exceed` | 1 if annual mean > 12 µg/m³ |

### Temporal Covariates
`year`, `month`, `day_of_year`, `week_of_year`, `season` (DJF/MAM/JJA/SON), `is_weekend`

### Census Tract Demographics (ACS 5-year)
`median_hh_income`, `pct_poverty`, `pct_white`, `pct_black`, `pct_hispanic`,
`pct_uninsured`, `pop_density_km2`, `urbanicity`

### Environmental Justice Flags
| Variable | Definition |
|---|---|
| `is_low_income_tract` | Poverty rate ≥ 20% (EPA EJ threshold) |
| `is_majority_nonwhite` | % white < 50% |
| `is_urban` | Urbanicity = urban |

---

## Quickstart

### 1. Install dependencies
```bash
pip install -r requirements.txt
```

### 2. Configure (optional — works out of the box with synthetic data)
```python
# config/settings.py
MOCK_MODE   = True    # synthetic data (default)
EPA_EMAIL   = "email"   # after EPA registration # i haven't configured yet
EPA_API_KEY = "your_key_here"            # after key arrives
```

### 3. Run the full pipeline manually
```bash
python scheduler/runner.py
```

### 4. Start the API
```bash
uvicorn api.main:app --reload --port 8000
```
Then visit: http://localhost:8000/docs

### 5. Start the scheduler
```bash
python -c "from scheduler.runner import start_scheduler; start_scheduler()"
```

---

## API Endpoints

| Method | Endpoint | Description |
|---|---|---|
| GET | `/` | Health check |
| GET | `/summary` | Dataset overview |
| GET | `/stations` | All monitoring stations + demographics |
| GET | `/pollutants/{pollutant}` | Stats for PM2.5, Ozone, or NO2 |
| GET | `/exposure/{monitor_id}` | Daily time series for one station |
| GET | `/equity` | PM2.5 exposure by income and race |
| GET | `/catalog` | Full JSON metadata catalog |
| POST | `/pipeline/run` | Trigger a pipeline run |
| GET | `/pipeline/status` | Last run status from audit log |

---

## EPA API Key Registration

This pipeline works with synthetic data by default. To use real EPA AQS data:

1. Register at: `https://aqs.epa.gov/data/api/signup?email=YOUR_EMAIL`
2. Wait 1–2 business days for your key
3. Update `config/settings.py`:
   ```python
   MOCK_MODE   = False
   EPA_EMAIL   = "your_email@example.com"
   EPA_API_KEY = "your_key_here"
   ```

All data from EPA AQS is **public domain** — no data use agreement required.

---

## Data Sources

| Source | Description | Access |
|---|---|---|
| EPA AQS API | PM2.5, Ozone, NO2 daily measurements | Free, key required |
| US Census ACS | Tract-level demographics (5-year estimates) | Free, no key needed |
| Census TIGER/Line | Census tract boundaries (shapefiles) | Free, public domain |

---

## Tech Stack

`Python` · `Pandas` · `GeoPandas` · `FastAPI` · `APScheduler` · `SQLite` · `Parquet` · `GitHub`

---
