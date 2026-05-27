# =============================================================================
# catalog.py — JSON Metadata Schema & Data Catalog
#
# Documents every variable, its source, units, and update timestamps.
# Supports research transparency and reproducibility.
# =============================================================================

import json
import os
import hashlib
import logging
from datetime import datetime, timezone
from typing import Optional
import pandas as pd
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))
from config.settings import METADATA_DIR, PROCESSED_DATA_DIR

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


# =============================================================================
# VARIABLE DICTIONARY
# Defines every analytic variable with epidemiological metadata
# =============================================================================

VARIABLE_CATALOG = {

    # ── Identifiers ──────────────────────────────────────────────────────────
    "monitor_id": {
        "label":       "Monitor Identifier",
        "description": "Composite key: state_code-county_code-site_number",
        "type":        "string",
        "source":      "EPA AQS",
        "example":     "36-111-0003",
    },
    "geoid": {
        "label":       "Census Tract GEOID",
        "description": "11-digit FIPS code: state(2) + county(3) + tract(6)",
        "type":        "string",
        "source":      "US Census TIGER/Line",
        "example":     "36111010100",
    },
    "date_local": {
        "label":       "Measurement Date",
        "description": "Local calendar date of air quality observation",
        "type":        "date",
        "format":      "YYYY-MM-DD",
        "source":      "EPA AQS",
    },

    # ── PM2.5 Variables ───────────────────────────────────────────────────────
    "pm25_daily_mean": {
        "label":       "PM2.5 Daily Mean Concentration",
        "description": "Arithmetic mean of PM2.5 measurements for the calendar day",
        "units":       "µg/m³",
        "type":        "float",
        "source":      "EPA AQS — Parameter 88101",
        "naaqs_standard": "35 µg/m³ (24-hr)",
        "valid_range": [0.0, 500.0],
    },
    "pm25_roll7d_mean": {
        "label":       "PM2.5 7-Day Rolling Mean",
        "description": "Rolling 7-day mean concentration (min 4 obs required)",
        "units":       "µg/m³",
        "type":        "float",
        "source":      "Derived — EPA AQS",
        "window_days": 7,
        "min_periods": 4,
    },
    "pm25_roll28d_mean": {
        "label":       "PM2.5 28-Day Rolling Mean",
        "description": "Rolling 28-day mean concentration (min 21 obs required)",
        "units":       "µg/m³",
        "type":        "float",
        "source":      "Derived — EPA AQS",
        "window_days": 28,
        "min_periods": 21,
    },
    "pm25_roll365d_mean": {
        "label":       "PM2.5 365-Day Rolling Mean",
        "description": "Rolling 365-day mean — proxy for long-term chronic exposure",
        "units":       "µg/m³",
        "type":        "float",
        "source":      "Derived — EPA AQS",
        "window_days": 365,
        "min_periods": 275,
    },
    "pm25_annual_mean": {
        "label":       "PM2.5 Annual Mean",
        "description": "Calendar year mean concentration per monitor",
        "units":       "µg/m³",
        "type":        "float",
        "source":      "Derived — EPA AQS",
        "naaqs_standard": "12 µg/m³ (annual)",
    },
    "pm25_daily_z": {
        "label":       "PM2.5 Standardized Daily Value",
        "description": "Z-score of daily mean (mean=0, SD=1) per monitor",
        "units":       "dimensionless",
        "type":        "float",
        "source":      "Derived — EPA AQS",
        "use":         "Regression covariate",
    },
    "pm25_miss_flag": {
        "label":       "PM2.5 Missingness Flag",
        "description": "1 if PM2.5 daily mean is missing for this station-day",
        "type":        "integer",
        "values":      {"0": "observed", "1": "missing"},
        "source":      "Derived",
    },
    "pm25_obs_completeness_pct": {
        "label":       "PM2.5 Monthly Observation Completeness",
        "description": "Percentage of days with valid PM2.5 readings in calendar month",
        "units":       "%",
        "type":        "float",
        "source":      "Derived",
    },
    "pm25_naaqs_daily_exceed": {
        "label":       "PM2.5 NAAQS 24-Hour Exceedance Flag",
        "description": "1 if daily PM2.5 exceeds EPA 24-hr standard of 35 µg/m³",
        "type":        "integer",
        "values":      {"0": "within standard", "1": "exceeds standard"},
        "source":      "Derived — NAAQS 40 CFR Part 50",
    },
    "pm25_naaqs_annual_exceed": {
        "label":       "PM2.5 NAAQS Annual Exceedance Flag",
        "description": "1 if annual mean PM2.5 exceeds EPA annual standard of 12 µg/m³",
        "type":        "integer",
        "values":      {"0": "within standard", "1": "exceeds standard"},
        "source":      "Derived — NAAQS 40 CFR Part 50",
    },

    # ── Ozone Variables ───────────────────────────────────────────────────────
    "ozone_daily_mean": {
        "label":       "Ozone Daily Mean Concentration",
        "description": "8-hour maximum ozone concentration for the calendar day",
        "units":       "ppm",
        "type":        "float",
        "source":      "EPA AQS — Parameter 44201",
        "naaqs_standard": "0.070 ppm (8-hr)",
        "valid_range": [0.0, 0.30],
    },
    "ozone_roll7d_mean": {
        "label":       "Ozone 7-Day Rolling Mean",
        "units":       "ppm",
        "type":        "float",
        "source":      "Derived — EPA AQS",
    },
    "ozone_miss_flag": {
        "label":       "Ozone Missingness Flag",
        "type":        "integer",
        "values":      {"0": "observed", "1": "missing"},
        "source":      "Derived",
    },
    "ozone_naaqs_daily_exceed": {
        "label":       "Ozone NAAQS 8-Hour Exceedance Flag",
        "description": "1 if 8-hr ozone exceeds EPA standard of 0.070 ppm",
        "type":        "integer",
        "source":      "Derived — NAAQS 40 CFR Part 50",
    },

    # ── NO2 Variables ─────────────────────────────────────────────────────────
    "no2_daily_mean": {
        "label":       "NO2 Daily Mean Concentration",
        "description": "Mean nitrogen dioxide concentration for the calendar day",
        "units":       "ppm",
        "type":        "float",
        "source":      "EPA AQS — Parameter 42602",
        "naaqs_standard": "0.053 ppm (annual)",
        "valid_range": [0.0, 0.60],
    },
    "no2_miss_flag": {
        "label":       "NO2 Missingness Flag",
        "type":        "integer",
        "values":      {"0": "observed", "1": "missing"},
        "source":      "Derived",
    },

    # ── Temporal Variables ────────────────────────────────────────────────────
    "year": {
        "label":       "Calendar Year",
        "type":        "integer",
        "source":      "Derived",
    },
    "month": {
        "label":       "Calendar Month",
        "type":        "integer",
        "values":      "1–12",
        "source":      "Derived",
    },
    "season": {
        "label":       "Meteorological Season",
        "type":        "string",
        "values":      {"DJF": "Winter", "MAM": "Spring", "JJA": "Summer", "SON": "Fall"},
        "source":      "Derived",
    },
    "is_weekend": {
        "label":       "Weekend Indicator",
        "type":        "integer",
        "values":      {"0": "weekday", "1": "weekend"},
        "source":      "Derived",
    },

    # ── Geographic / Demographic Variables ───────────────────────────────────
    "pop_total": {
        "label":       "Census Tract Total Population",
        "type":        "integer",
        "source":      "ACS 5-Year Estimates (Table B01003)",
    },
    "pop_density_km2": {
        "label":       "Population Density",
        "units":       "persons/km²",
        "type":        "float",
        "source":      "ACS / TIGER",
    },
    "median_hh_income": {
        "label":       "Median Household Income",
        "units":       "USD",
        "type":        "float",
        "source":      "ACS 5-Year Estimates (Table B19013)",
    },
    "pct_poverty": {
        "label":       "Percent Below Poverty Line",
        "units":       "%",
        "type":        "float",
        "source":      "ACS 5-Year Estimates (Table B17001)",
    },
    "pct_white": {
        "label":       "Percent Non-Hispanic White",
        "units":       "%",
        "type":        "float",
        "source":      "ACS 5-Year Estimates (Table B03002)",
    },
    "pct_black": {
        "label":       "Percent Non-Hispanic Black or African American",
        "units":       "%",
        "type":        "float",
        "source":      "ACS 5-Year Estimates (Table B03002)",
    },
    "pct_hispanic": {
        "label":       "Percent Hispanic or Latino",
        "units":       "%",
        "type":        "float",
        "source":      "ACS 5-Year Estimates (Table B03002)",
    },
    "pct_uninsured": {
        "label":       "Percent Without Health Insurance",
        "units":       "%",
        "type":        "float",
        "source":      "ACS 5-Year Estimates (Table B27010)",
    },
    "is_low_income_tract": {
        "label":       "Low-Income Tract Flag",
        "description": "1 if tract poverty rate >= 20% (EPA EJ threshold)",
        "type":        "integer",
        "values":      {"0": "not low-income", "1": "low-income"},
        "source":      "Derived — EPA Environmental Justice definition",
    },
    "is_majority_nonwhite": {
        "label":       "Majority Non-White Tract Flag",
        "description": "1 if percent white < 50%",
        "type":        "integer",
        "values":      {"0": "majority white", "1": "majority non-white"},
        "source":      "Derived",
    },
    "urbanicity": {
        "label":       "Urbanicity Classification",
        "type":        "string",
        "values":      ["urban", "suburban", "rural"],
        "source":      "NCHS Urban-Rural Classification",
    },
}


# =============================================================================
# CATALOG BUILDER
# =============================================================================

def build_catalog(
    df: pd.DataFrame,
    pollutants: list,
    year_range: tuple,
    states: list,
    run_id: Optional[str] = None
) -> dict:
    """
    Build the full JSON metadata catalog for a processed dataset.
    """
    now = datetime.now(timezone.utc).isoformat()
    run_id = run_id or datetime.now().strftime("%Y%m%d_%H%M%S")

    # Compute dataset-level stats
    row_count = len(df)
    col_count = len(df.columns)

    # Compute file hash if data is serializable
    data_hash = hashlib.md5(
        pd.util.hash_pandas_object(df, index=True).values.tobytes()
    ).hexdigest()

    # Variable-level statistics
    variable_stats = {}
    for col in df.columns:
        if col in VARIABLE_CATALOG:
            stats = {"defined": True}
            if pd.api.types.is_numeric_dtype(df[col]):
                stats.update({
                    "n_non_null":  int(df[col].notna().sum()),
                    "n_missing":   int(df[col].isna().sum()),
                    "pct_missing": round(df[col].isna().mean() * 100, 2),
                    "mean":        round(float(df[col].mean()), 4) if df[col].notna().any() else None,
                    "std":         round(float(df[col].std()),  4) if df[col].notna().any() else None,
                    "min":         round(float(df[col].min()),  4) if df[col].notna().any() else None,
                    "max":         round(float(df[col].max()),  4) if df[col].notna().any() else None,
                    "p25":         round(float(df[col].quantile(0.25)), 4) if df[col].notna().any() else None,
                    "p50":         round(float(df[col].quantile(0.50)), 4) if df[col].notna().any() else None,
                    "p75":         round(float(df[col].quantile(0.75)), 4) if df[col].notna().any() else None,
                })
            variable_stats[col] = {**VARIABLE_CATALOG.get(col, {}), **stats}
        else:
            variable_stats[col] = {"defined": False}

    catalog = {
        "metadata_version": "1.0.0",
        "schema":           "NSAPH-AQP",
        "run_id":           run_id,
        "generated_at":     now,

        "dataset": {
            "name":        "Hudson Valley Air Quality — Analytic Dataset",
            "description": (
                "Daily PM2.5, Ozone, and NO2 measurements from EPA AQS monitoring "
                "stations across the Hudson Valley / New Paltz region (Ulster, Dutchess, "
                "Orange, Greene, Albany counties), linked to census tract-level "
                "demographic data from the American Community Survey."
            ),
            "project":     "NSAPH — National Studies on Air Pollution and Health",
            # "institution": "Harvard T.H. Chan School of Public Health, Department of Biostatistics",
            # "contact":     "nsaph@hsph.harvard.edu",
            # "license":     "Public domain — EPA AQS data + US Census ACS",
            "data_hash_md5": data_hash,
        },

        "provenance": {
            "primary_source": {
                "name":    "EPA Air Quality System (AQS)",
                "url":     "https://aqs.epa.gov/data/api",
                "api_endpoint": "/dailyData/byState",
                "parameters": {p: {"code": c} for p, c in {
                    "PM2.5": "88101", "Ozone": "44201", "NO2": "42602"
                }.items()},
                "access_mode": "MOCK (synthetic data — real API key pending)",
            },
            "secondary_source": {
                "name": "US Census Bureau — American Community Survey",
                "url":  "https://api.census.gov/data",
                "tables": ["B01003", "B19013", "B17001", "B03002", "B27010"],
                "vintage": "2022 (5-year estimates)",
                "access_mode": "MOCK (synthetic data)",
            },
            "geospatial_source": {
                "name": "US Census TIGER/Line Shapefiles",
                "url":  "https://www.census.gov/geographies/mapping-files/time-series/geo/tiger-line-file.html",
                "year": 2022,
                "crs":  "EPSG:4326 (WGS84)",
            },
        },

        "coverage": {
            "geographic": {
                "region":   "Hudson Valley, New York",
                "state":    "New York (FIPS: 36)",
                "counties": ["Ulster (111)", "Dutchess (027)",
                             "Orange (071)", "Greene (039)", "Albany (001)"],
                "n_monitors": int(df["monitor_id"].nunique()) if "monitor_id" in df else None,
            },
            "temporal": {
                "start_date": str(df["date_local"].min().date()) if "date_local" in df else None,
                "end_date":   str(df["date_local"].max().date()) if "date_local" in df else None,
                "years":      sorted([int(y) for y in year_range]),
                "frequency":  "daily",
            },
            "pollutants": pollutants,
        },

        "dataset_stats": {
            "n_rows":        row_count,
            "n_columns":     col_count,
            "n_monitors":    int(df["monitor_id"].nunique()) if "monitor_id" in df else None,
            "n_tracts":      int(df["geoid"].nunique())      if "geoid" in df else None,
            "pct_missing_overall": round(
                df.isnull().sum().sum() / (row_count * col_count) * 100, 2
            ),
        },

        "variables": variable_stats,

        "processing": {
            "pipeline_version": "1.0.0",
            "steps": [
                "ingest: EPA AQS API fetch (mock mode)",
                "clean: outlier removal, implausible value flagging",
                "expand: complete daily time series per monitor",
                "missingness: daily flags + monthly completeness %",
                "exposure: rolling 7/28/365-day means, annual mean, z-score",
                "naaqs: federal standard exceedance flags",
                "temporal: season, year, month, week, weekend covariates",
                "geo_link: spatial join to census tracts (GeoPandas)",
                "demographics: ACS tract-level variables merged",
                "equity_flags: low-income tract, majority non-white flags",
            ],
            "software": {
                "python":     "3.x",
                "pandas":     pd.__version__,
                "geopandas":  "1.x",
                "fastapi":    "0.x",
            },
        },

        "update_log": [
            {
                "run_id":     run_id,
                "timestamp":  now,
                "status":     "success",
                "rows":       row_count,
                "note":       "Initial pipeline run — synthetic data",
            }
        ],
    }

    return catalog


def save_catalog(catalog: dict, run_id: Optional[str] = None) -> str:
    """Save catalog to metadata/ directory as JSON."""
    os.makedirs(METADATA_DIR, exist_ok=True)
    fname = f"{METADATA_DIR}/catalog_{run_id or catalog['run_id']}.json"
    with open(fname, "w") as f:
        json.dump(catalog, f, indent=2, default=str)
    logger.info(f"[CATALOG] Saved → {fname}")
    return fname


def load_catalog(run_id: str) -> dict:
    """Load a catalog by run_id."""
    fname = f"{METADATA_DIR}/catalog_{run_id}.json"
    with open(fname) as f:
        return json.load(f)


# =============================================================================
# QUICK TEST
# =============================================================================

if __name__ == "__main__":
    import sys
    sys.path.append("..")
    from pipeline.ingest   import ingest_pollutant
    from pipeline.process  import process_pollutant
    from pipeline.geo_link import run_geo_linkage

    print("\n" + "="*60)
    print("NSAPH Catalog Module — Metadata Schema")
    print("="*60)

    df_raw  = ingest_pollutant("PM2.5", state="36", year=2022, save=False)
    df_proc = process_pollutant(df_raw, "PM2.5", save=False)
    df_geo  = run_geo_linkage(df_proc)

    catalog = build_catalog(
        df        = df_geo,
        pollutants= ["PM2.5"],
        year_range= (2022, 2022),
        states    = ["36"],
        run_id    = "test_run_001"
    )

    fname = save_catalog(catalog)

    print(f"\n── Catalog summary ──")
    print(f"  Run ID:       {catalog['run_id']}")
    print(f"  Generated:    {catalog['generated_at']}")
    print(f"  Dataset:      {catalog['dataset']['name']}")
    print(f"  Rows:         {catalog['dataset_stats']['n_rows']:,}")
    print(f"  Monitors:     {catalog['dataset_stats']['n_monitors']}")
    print(f"  Tracts:       {catalog['dataset_stats']['n_tracts']}")
    print(f"  Variables:    {catalog['dataset_stats']['n_columns']}")
    print(f"  Missing pct:  {catalog['dataset_stats']['pct_missing_overall']}%")

    print(f"\n── Variable definitions (sample) ──")
    for var in ["pm25_daily_mean", "pm25_roll7d_mean", "pm25_miss_flag",
                "is_low_income_tract", "median_hh_income"]:
        v = catalog["variables"].get(var, {})
        print(f"  {var}")
        print(f"    label:  {v.get('label','—')}")
        print(f"    units:  {v.get('units','—')}")
        print(f"    source: {v.get('source','—')}")
        if "mean" in v:
            print(f"    mean:   {v['mean']}  |  missing: {v['pct_missing']}%")

    print(f"\n  Saved to: {fname}")
    print("\n✓ catalog.py working correctly")
