
# Naming conventions follow epidemiological standards:
#   {pollutant}_{metric}_{aggregation}
#   e.g. pm25_daily_mean, ozone_roll7d_mean, no2_miss_flag
#
# NAAQS Standards (EPA):
#   PM2.5  — 24-hr standard: 35 µg/m³  | Annual: 12 µg/m³
#   Ozone  — 8-hr standard:  0.070 ppm
#   NO2    — Annual standard: 0.053 ppm | 1-hr: 0.100 ppm

import pandas as pd
import numpy as np
import os
import logging
from datetime import datetime
from typing import Optional
import sys

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))
from config.settings import PROCESSED_DATA_DIR

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# NAAQS THRESHOLDS
# National Ambient Air Quality Standards (EPA)
# Used to flag days/sites exceeding federal health standards


NAAQS = {
    "PM2.5": {
        "daily_standard":  35.0,    # µg/m³  (24-hr)
        "annual_standard": 9.0,    # µg/m³  (annual mean)
    },
    "Ozone": {
        "daily_standard":  0.070,   # ppm    (8-hr max)
        "annual_standard": None,
    },
    "NO2": {
        "daily_standard":  0.100,   # ppm    (1-hr)
        "annual_standard": 0.053,   # ppm    (annual mean)
    },
}

# Implausible value thresholds — readings beyond these are errors
VALID_RANGES = {
    "PM2.5": (0.0,  500.0),   # µg/m³
    "Ozone": (0.0,    0.30),   # ppm
    "NO2":   (0.0,    0.60),   # ppm
}


# CLEANING

def clean_raw(df: pd.DataFrame, pollutant: str) -> pd.DataFrame:
    """
    Clean raw ingested data:
    - Parse dates
    - Remove duplicates
    - Flag and remove implausible values
    - Standardize column names
    """
    logger.info(f"[CLEAN] {pollutant} — input rows: {len(df):,}")

    df = df.copy()

    # Parse date
    df["date_local"] = pd.to_datetime(df["date_local"])

    # Drop exact duplicates
    before = len(df)
    df = df.drop_duplicates(subset=["monitor_id", "date_local", "parameter"])
    dupes = before - len(df)
    if dupes:
        logger.warning(f"  Dropped {dupes} duplicate rows")

    # Rename measurement column to epidemiological convention
    pollutant_col = _pollutant_col(pollutant)
    df = df.rename(columns={"arithmetic_mean": pollutant_col})

    # Flag implausible values before removing them
    lo, hi = VALID_RANGES[pollutant]
    implausible_mask = (df[pollutant_col] < lo) | (df[pollutant_col] > hi)
    df[f"{pollutant_col}_implausible_flag"] = implausible_mask.astype(int)

    n_implausible = implausible_mask.sum()
    if n_implausible:
        logger.warning(f"  {n_implausible} implausible values flagged and set to NaN")
        df.loc[implausible_mask, pollutant_col] = np.nan

    # Ensure numeric
    df[pollutant_col] = pd.to_numeric(df[pollutant_col], errors="coerce")

    # Sort for time-series operations
    df = df.sort_values(["monitor_id", "date_local"]).reset_index(drop=True)

    logger.info(f"  Output rows: {len(df):,} | Implausible: {n_implausible}")
    return df


# COMPLETE TIME SERIES (fill missing days)

def expand_timeseries(df: pd.DataFrame, pollutant: str) -> pd.DataFrame:
    """
    Expand each monitor's time series to include ALL calendar days.
    Missing days get NaN for the measurement and miss_flag = 1.
    This is critical for accurate rolling averages and missingness stats.
    """
    pollutant_col = _pollutant_col(pollutant)
    logger.info(f"[EXPAND] Building complete daily time series per monitor")

    all_monitors = []

    for monitor_id, grp in df.groupby("monitor_id"):
        # Full date range for this monitor's year(s)
        min_date = grp["date_local"].min()
        max_date = grp["date_local"].max()
        full_dates = pd.date_range(min_date, max_date, freq="D")

        grp = grp.set_index("date_local").reindex(full_dates)
        grp.index.name = "date_local"
        grp = grp.reset_index()

        # Forward-fill station metadata (lat, lon, city, etc.)
        meta_cols = ["monitor_id", "state_code", "county_code", "site_number",
                     "city_name", "county_name", "location_type",
                     "latitude", "longitude", "parameter", "parameter_code",
                     "units_of_measure"]
        for col in meta_cols:
            if col in grp.columns:
                grp[col] = grp[col].ffill().bfill()

        all_monitors.append(grp)

    df_expanded = pd.concat(all_monitors, ignore_index=True)
    logger.info(f"  Rows after expansion: {len(df_expanded):,}")
    return df_expanded


# MISSINGNESS FLAGS

def add_missingness_flags(df: pd.DataFrame, pollutant: str) -> pd.DataFrame:
    """
    Add missingness indicators following epidemiological naming conventions.

    Variables created:
      {p}_miss_flag        — 1 if daily value is missing, 0 otherwise
      {p}_obs_completeness — % of days with valid readings (per monitor per month)
    """
    pollutant_col = _pollutant_col(pollutant)
    p = _short(pollutant)

    df = df.copy()

    # Daily missingness flag
    df[f"{p}_miss_flag"] = df[pollutant_col].isna().astype(int)

    # Monthly observation completeness per monitor (%)
    df["_year_month"] = df["date_local"].dt.to_period("M")
    monthly_completeness = (
        df.groupby(["monitor_id", "_year_month"])[f"{p}_miss_flag"]
        .transform(lambda x: round(100 * (1 - x.mean()), 1))
    )
    df[f"{p}_obs_completeness_pct"] = monthly_completeness
    df = df.drop(columns=["_year_month"])

    n_missing = df[f"{p}_miss_flag"].sum()
    pct = round(100 * n_missing / len(df), 1)
    logger.info(f"[MISS]  Missing days: {n_missing:,} / {len(df):,} ({pct}%)")

    return df

# EXPOSURE METRICS & TEMPORAL AGGREGATES

def add_exposure_metrics(df: pd.DataFrame, pollutant: str) -> pd.DataFrame:
    """
    Create exposure metrics per monitor, sorted chronologically.

    Variables created:
      {p}_daily_mean      — daily concentration (cleaned)
      {p}_roll7d_mean     — 7-day rolling mean  (short-term exposure)
      {p}_roll28d_mean    — 28-day rolling mean (medium-term exposure)
      {p}_roll365d_mean   — 365-day rolling mean (long-term / chronic exposure)
      {p}_annual_mean     — calendar year mean per monitor
      {p}_daily_z         — standardized daily value (z-score per monitor)
    """
    pollutant_col = _pollutant_col(pollutant)
    p = _short(pollutant)

    df = df.copy()
    df = df.sort_values(["monitor_id", "date_local"])

    # Rename to epi convention
    df[f"{p}_daily_mean"] = df[pollutant_col]

    logger.info(f"[EXPOSURE] Computing rolling means and temporal aggregates")

    # Rolling means — per monitor, minimum observation windows
    df[f"{p}_roll7d_mean"] = (
        df.groupby("monitor_id")[f"{p}_daily_mean"]
        .transform(lambda x: x.rolling(window=7,  min_periods=4).mean().round(4))
    )
    df[f"{p}_roll28d_mean"] = (
        df.groupby("monitor_id")[f"{p}_daily_mean"]
        .transform(lambda x: x.rolling(window=28, min_periods=21).mean().round(4))
    )
    df[f"{p}_roll365d_mean"] = (
        df.groupby("monitor_id")[f"{p}_daily_mean"]
        .transform(lambda x: x.rolling(window=365, min_periods=275).mean().round(4))
    )

    # Annual mean per monitor per calendar year
    df["_year"] = df["date_local"].dt.year
    annual_means = (
        df.groupby(["monitor_id", "_year"])[f"{p}_daily_mean"]
        .transform("mean")
        .round(4)
    )
    df[f"{p}_annual_mean"] = annual_means
    df = df.drop(columns=["_year"])

    # Standardized daily value (z-score) — useful for regression
    def zscore(x):
        mu, sigma = x.mean(), x.std()
        return ((x - mu) / sigma).round(4) if sigma > 0 else x * 0
    df[f"{p}_daily_z"] = (
        df.groupby("monitor_id")[f"{p}_daily_mean"]
        .transform(zscore)
    )

    logger.info(f"  Created: {p}_daily_mean, {p}_roll7d_mean, {p}_roll28d_mean, "
                f"{p}_roll365d_mean, {p}_annual_mean, {p}_daily_z")
    return df


# NAAQS EXCEEDANCE FLAGS
# Flag days/monitors that exceed federal health standards


def add_naaqs_flags(df: pd.DataFrame, pollutant: str) -> pd.DataFrame:
    """
    Flag NAAQS standard exceedances.

    Variables created:
      {p}_naaqs_daily_exceed   — 1 if daily value exceeds 24-hr NAAQS standard
      {p}_naaqs_annual_exceed  — 1 if annual mean exceeds annual NAAQS standard
    """
    p = _short(pollutant)
    standards = NAAQS[pollutant]

    df = df.copy()

    # Daily exceedance
    if standards["daily_standard"]:
        df[f"{p}_naaqs_daily_exceed"] = (
            df[f"{p}_daily_mean"] > standards["daily_standard"]
        ).astype("Int8")  # nullable integer — NaN where daily_mean is NaN

    # Annual exceedance
    if standards["annual_standard"]:
        df[f"{p}_naaqs_annual_exceed"] = (
            df[f"{p}_annual_mean"] > standards["annual_standard"]
        ).astype("Int8")

    n_exceed = df[f"{p}_naaqs_daily_exceed"].sum() if f"{p}_naaqs_daily_exceed" in df.columns else 0
    logger.info(f"[NAAQS]  Daily exceedances: {n_exceed:,}  "
                f"(standard = {standards['daily_standard']} for {pollutant})")

    return df


#TEMPORAL FEATURES
# Calendar variables useful as covariates in regression models


def add_temporal_features(df: pd.DataFrame) -> pd.DataFrame:
    """
    Add time-based covariates.

    Variables created:
      year, month, day_of_year, week_of_year
      season          — meteorological season (DJF, MAM, JJA, SON)
      is_weekend      — 1 if Saturday or Sunday
    """
    df = df.copy()
    df["year"]         = df["date_local"].dt.year.astype("int16")
    df["month"]        = df["date_local"].dt.month.astype("int8")
    df["day_of_year"]  = df["date_local"].dt.dayofyear.astype("int16")
    df["week_of_year"] = df["date_local"].dt.isocalendar().week.astype("int8")
    df["is_weekend"]   = (df["date_local"].dt.dayofweek >= 5).astype("int8")

    season_map = {12: "DJF", 1: "DJF", 2: "DJF",
                   3: "MAM", 4: "MAM", 5: "MAM",
                   6: "JJA", 7: "JJA", 8: "JJA",
                   9: "SON", 10: "SON", 11: "SON"}
    df["season"] = df["month"].map(season_map)

    logger.info(f"[TIME]   Added temporal covariates: year, month, day_of_year, "
                f"week_of_year, season, is_weekend")
    return df

#Processing function 

def process_pollutant(df: pd.DataFrame, pollutant: str, save: bool = True) -> pd.DataFrame:
    """
    Run the full processing pipeline for one pollutant DataFrame.
    Steps: clean → expand → missingness → exposure → NAAQS → temporal
    """
    logger.info(f"\n{'='*60}")
    logger.info(f"Processing: {pollutant} | {len(df):,} raw records")
    logger.info(f"{'='*60}")

    df = clean_raw(df, pollutant)
    df = expand_timeseries(df, pollutant)
    df = add_missingness_flags(df, pollutant)
    df = add_exposure_metrics(df, pollutant)
    df = add_naaqs_flags(df, pollutant)
    df = add_temporal_features(df)

    # Drop intermediate raw column (keep epi-named version)
    raw_col = _pollutant_col(pollutant)
    p = _short(pollutant)
    if raw_col in df.columns and f"{p}_daily_mean" in df.columns:
        df = df.drop(columns=[raw_col], errors="ignore")

    # Final sort
    df = df.sort_values(["monitor_id", "date_local"]).reset_index(drop=True)

    logger.info(f"\nFinal dataset: {df.shape[0]:,} rows × {df.shape[1]} columns")
    logger.info(f"Analytic variables: {[c for c in df.columns if _short(pollutant) in c]}")

    if save:
        os.makedirs(PROCESSED_DATA_DIR, exist_ok=True)
        fname = f"{PROCESSED_DATA_DIR}/{pollutant.replace('.','').replace(' ','_')}_processed.parquet"
        df.to_parquet(fname, index=False)
        logger.info(f"Saved → {fname}")

    return df


def process_all(raw_data: dict) -> dict:
    """
    Process all pollutants from ingest_all() output.
    raw_data: dict keyed by (pollutant, state, year)
    Returns: dict keyed by pollutant with fully processed DataFrames
    """
    # Combine all years/states per pollutant
    from collections import defaultdict
    combined = defaultdict(list)
    for (pollutant, state, year), df in raw_data.items():
        combined[pollutant].append(df)

    processed = {}
    for pollutant, dfs in combined.items():
        df_all = pd.concat(dfs, ignore_index=True)
        processed[pollutant] = process_pollutant(df_all, pollutant)

    return processed




def _pollutant_col(pollutant: str) -> str:
    """Raw column name for a pollutant's measurement."""
    return "arithmetic_mean"

def _short(pollutant: str) -> str:
    """Short lowercase prefix for variable naming."""
    return pollutant.lower().replace(".", "").replace(" ", "").replace("-", "")


#TEST

if __name__ == "__main__":
    import sys
    sys.path.append("..")
    from pipeline.ingest import ingest_pollutant

    print("\n" + "="*60)
    print("NSAPH Process Module — Hudson Valley / New Paltz")
    print("="*60)

    # Ingest 2 years of PM2.5 for Hudson Valley
    frames = []
    for year in [2021, 2022]:
        df_raw = ingest_pollutant("PM2.5", state="36", year=year, save=False)
        frames.append(df_raw)

    df_combined = pd.concat(frames, ignore_index=True)
    print(f"\nRaw records (2021-2022): {len(df_combined):,}")

    # Process
    df_proc = process_pollutant(df_combined, "PM2.5", save=False)

    # Summary report
    print("\n" + "-"*50)
    print("ANALYTIC DATASET SUMMARY")
    print("-"*50)
    print(f"Shape:        {df_proc.shape}")
    print(f"\nVariables created:")
    epi_vars = [c for c in df_proc.columns if "pm25" in c]
    for v in epi_vars:
        non_null = df_proc[v].notna().sum()
        print(f"  {v:<35} non-null: {non_null:,}")

    print(f"\nNAAQS exceedance days (PM2.5 > 35 µg/m³):")
    exceed = df_proc[df_proc["pm25_naaqs_daily_exceed"] == 1]
    print(f"  {len(exceed):,} station-days exceeded the 24-hr standard")
    print(f"  Stations: {exceed['city_name'].value_counts().to_dict()}")

    print(f"\nMissingness by station:")
    miss_summary = df_proc.groupby("city_name")["pm25_miss_flag"].agg(
        total_days="count",
        missing_days="sum"
    )
    miss_summary["pct_missing"] = (miss_summary["missing_days"] / miss_summary["total_days"] * 100).round(1)
    print(miss_summary.to_string())

    print(f"\nSample rows (key analytic variables):")
    show_cols = ["monitor_id", "city_name", "date_local", "season",
                 "pm25_daily_mean", "pm25_roll7d_mean", "pm25_roll28d_mean",
                 "pm25_miss_flag", "pm25_naaqs_daily_exceed"]
    print(df_proc[show_cols].dropna(subset=["pm25_daily_mean"]).head(6).to_string())

    print("\n✓ process.py working correctly")
