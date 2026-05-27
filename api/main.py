# =============================================================================
# main.py — FastAPI REST Endpoints
# NSAPH Air Quality Pipeline
# Harvard T.H. Chan School of Public Health
#
# Endpoints:
#   GET  /                        — health check
#   GET  /summary                 — dataset summary stats
#   GET  /stations                — list all monitoring stations
#   GET  /pollutants/{pollutant}  — stats for one pollutant
#   GET  /exposure/{monitor_id}   — exposure time series for a monitor
#   GET  /equity                  — environmental justice summary
#   GET  /catalog                 — latest metadata catalog
#   POST /pipeline/run            — trigger a pipeline run
#   GET  /pipeline/status         — last run status from audit log
# =============================================================================

from fastapi import FastAPI, HTTPException, Query, BackgroundTasks
from fastapi.responses import JSONResponse
from typing import Optional
import pandas as pd
import numpy as np
import sqlite3
import json
import os
import sys
import logging
from datetime import datetime

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))
from config.settings import PROCESSED_DATA_DIR, METADATA_DIR, AUDIT_DB_PATH

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)

# =============================================================================
# APP INIT
# =============================================================================

app = FastAPI(
    title       = "NSAPH Air Quality Pipeline API",
    description = (
        "REST API for the National Studies on Air Pollution and Health (NSAPH) "
        "air quality data pipeline. Provides access to processed PM2.5, Ozone, "
        "and NO2 data for the Hudson Valley / New Paltz region, linked to "
        "census tract demographics.\n\n"
        "**Institution**: Harvard T.H. Chan School of Public Health\n"
        "**Department**: Biostatistics\n"
        "**Data source**: EPA AQS API + US Census ACS"
    ),
    version     = "1.0.0",
    docs_url    = "/docs",
    redoc_url   = "/redoc",
)


# =============================================================================
# DATA LOADER — loads processed parquet files into memory
# =============================================================================

_cache: dict = {}

def load_data(pollutant: str = "PM25") -> pd.DataFrame:
    """Load processed parquet file, cache in memory."""
    if pollutant not in _cache:
        fname = f"{PROCESSED_DATA_DIR}/{pollutant}_processed.parquet"
        if not os.path.exists(fname):
            raise HTTPException(
                status_code=404,
                detail=f"No processed data found for {pollutant}. Run the pipeline first."
            )
        df = pd.read_parquet(fname)
        df["date_local"] = pd.to_datetime(df["date_local"])
        _cache[pollutant] = df
        logger.info(f"Loaded {pollutant} data: {len(df):,} rows")
    return _cache[pollutant]


def safe_dict(d: dict) -> dict:
    """Convert numpy types to Python native for JSON serialization."""
    out = {}
    for k, v in d.items():
        if isinstance(v, (np.integer,)):
            out[k] = int(v)
        elif isinstance(v, (np.floating,)):
            out[k] = None if np.isnan(v) else round(float(v), 4)
        elif isinstance(v, pd.Timestamp):
            out[k] = str(v.date())
        elif isinstance(v, float) and np.isnan(v):
            out[k] = None
        else:
            out[k] = v
    return out


# =============================================================================
# AUDIT LOG HELPER
# =============================================================================

def get_last_audit() -> Optional[dict]:
    """Retrieve the most recent audit log entry from SQLite."""
    if not os.path.exists(AUDIT_DB_PATH):
        return None
    try:
        conn = sqlite3.connect(AUDIT_DB_PATH)
        row = conn.execute(
            "SELECT * FROM audit_log ORDER BY started_at DESC LIMIT 1"
        ).fetchone()
        conn.close()
        if row:
            cols = ["run_id","started_at","finished_at","status",
                    "pollutant","state","year","rows_processed",
                    "rows_saved","duration_sec","error_message"]
            return dict(zip(cols, row))
    except Exception as e:
        logger.warning(f"Could not read audit log: {e}")
    return None


# =============================================================================
# ROUTES
# =============================================================================

@app.get("/", tags=["Health"])
def root():
    """Health check — confirms API is running."""
    return {
        "status":    "ok",
        "service":   "NSAPH Air Quality Pipeline API",
        "version":   "1.0.0",
        "timestamp": datetime.utcnow().isoformat() + "Z",
        "docs":      "/docs",
    }


# ── Dataset Summary ───────────────────────────────────────────────────────────

@app.get("/summary", tags=["Data"])
def get_summary():
    """
    High-level summary of the processed dataset.
    Returns station count, date range, pollutants, missing data rates.
    """
    try:
        df = load_data("PM25")
    except HTTPException:
        return {"status": "no_data", "message": "Run POST /pipeline/run first"}

    return {
        "dataset":     "Hudson Valley Air Quality — Analytic Dataset",
        "region":      "New Paltz / Hudson Valley, New York",
        "n_rows":      len(df),
        "n_monitors":  df["monitor_id"].nunique(),
        "n_tracts":    df["geoid"].nunique() if "geoid" in df.columns else None,
        "date_range": {
            "start": str(df["date_local"].min().date()),
            "end":   str(df["date_local"].max().date()),
        },
        "pollutants_available": ["PM2.5"],
        "missing_rate_pct": round(df["pm25_miss_flag"].mean() * 100, 2),
        "naaqs_exceed_days": int(df["pm25_naaqs_daily_exceed"].sum()),
        "stations": df.groupby("monitor_id")["city_name"].first().to_dict(),
    }


# ── Monitoring Stations ───────────────────────────────────────────────────────

@app.get("/stations", tags=["Data"])
def get_stations():
    """
    List all monitoring stations with location and demographic context.
    """
    try:
        df = load_data("PM25")
    except HTTPException:
        return {"stations": []}

    meta_cols = ["monitor_id", "city_name", "county_name", "state_code",
                 "latitude", "longitude", "location_type"]
    if "geoid" in df.columns:
        meta_cols += ["geoid", "tract_name", "median_hh_income",
                      "pct_poverty", "urbanicity"]

    stations = (
        df[meta_cols]
        .drop_duplicates(subset="monitor_id")
        .to_dict(orient="records")
    )
    return {"n_stations": len(stations), "stations": [safe_dict(s) for s in stations]}


# ── Pollutant Statistics ──────────────────────────────────────────────────────

@app.get("/pollutants/{pollutant}", tags=["Data"])
def get_pollutant_stats(
    pollutant: str,
    year: Optional[int] = Query(None, description="Filter by year (e.g. 2022)"),
    county: Optional[str] = Query(None, description="Filter by county name"),
):
    """
    Summary statistics for a specific pollutant.
    Supports filtering by year and county.
    """
    key = pollutant.upper().replace(".", "").replace("-", "")
    try:
        df = load_data(key)
    except HTTPException:
        raise HTTPException(status_code=404, detail=f"No data for pollutant: {pollutant}")

    col = f"{key.lower()}_daily_mean"
    if col not in df.columns:
        raise HTTPException(status_code=404, detail=f"Column {col} not found")

    if year:
        df = df[df["year"] == year]
    if county and "county_name" in df.columns:
        df = df[df["county_name"].str.lower() == county.lower()]

    if df.empty:
        raise HTTPException(status_code=404, detail="No data matched filters")

    return {
        "pollutant":   pollutant.upper(),
        "year":        year or "all",
        "county":      county or "all",
        "n_obs":       int(df[col].notna().sum()),
        "mean":        round(float(df[col].mean()), 4),
        "median":      round(float(df[col].median()), 4),
        "std":         round(float(df[col].std()), 4),
        "min":         round(float(df[col].min()), 4),
        "max":         round(float(df[col].max()), 4),
        "p95":         round(float(df[col].quantile(0.95)), 4),
        "missing_pct": round(float(df[f"{key.lower()}_miss_flag"].mean()) * 100, 2),
        "naaqs_exceed_days": int(df[f"{key.lower()}_naaqs_daily_exceed"].sum()),
        "by_station": {
            mid: safe_dict({
                "city":   grp["city_name"].iloc[0],
                "mean":   round(float(grp[col].mean()), 4),
                "max":    round(float(grp[col].max()), 4),
                "missing_pct": round(float(grp[f"{key.lower()}_miss_flag"].mean()) * 100, 2),
            })
            for mid, grp in df.groupby("monitor_id")
        }
    }


# ── Exposure Time Series ──────────────────────────────────────────────────────

@app.get("/exposure/{monitor_id}", tags=["Data"])
def get_exposure_timeseries(
    monitor_id: str,
    start_date: Optional[str] = Query(None, description="Start date YYYY-MM-DD"),
    end_date:   Optional[str] = Query(None, description="End date YYYY-MM-DD"),
    metric:     str           = Query("pm25_daily_mean", description="Exposure metric column"),
):
    """
    Daily exposure time series for a specific monitoring station.
    Returns date + chosen metric (daily, rolling 7d, 28d, etc.)
    """
    try:
        df = load_data("PM25")
    except HTTPException:
        raise HTTPException(status_code=404, detail="No data available")

    df_mon = df[df["monitor_id"] == monitor_id].copy()
    if df_mon.empty:
        raise HTTPException(status_code=404, detail=f"Monitor {monitor_id} not found")

    if start_date:
        df_mon = df_mon[df_mon["date_local"] >= pd.Timestamp(start_date)]
    if end_date:
        df_mon = df_mon[df_mon["date_local"] <= pd.Timestamp(end_date)]

    if metric not in df_mon.columns:
        raise HTTPException(status_code=400, detail=f"Metric '{metric}' not found. "
                            f"Available: {[c for c in df_mon.columns if 'pm25' in c]}")

    series = df_mon[["date_local", metric, "pm25_miss_flag"]].copy()
    series["date_local"] = series["date_local"].dt.strftime("%Y-%m-%d")
    series[metric] = series[metric].round(4)

    city = df_mon["city_name"].iloc[0]
    return {
        "monitor_id": monitor_id,
        "city":       city,
        "metric":     metric,
        "n_days":     len(series),
        "timeseries": series.to_dict(orient="records"),
    }


# ── Environmental Justice Summary ─────────────────────────────────────────────

@app.get("/equity", tags=["Analysis"])
def get_equity_summary():
    """
    Environmental justice analysis: PM2.5 exposure by income and race.
    Compares pollution burden across low-income vs high-income tracts
    and majority non-white vs majority white tracts.
    """
    try:
        df = load_data("PM25")
    except HTTPException:
        return {"status": "no_data"}

    if "is_low_income_tract" not in df.columns:
        return {"status": "geo_linkage_required",
                "message": "Run pipeline with geo_link to get equity analysis"}

    df_obs = df[df["pm25_miss_flag"] == 0]

    def group_stats(col, label_map):
        result = {}
        for val, label in label_map.items():
            grp = df_obs[df_obs[col] == val]["pm25_daily_mean"]
            result[label] = {
                "n_obs":  int(grp.count()),
                "mean":   round(float(grp.mean()), 3),
                "median": round(float(grp.median()), 3),
                "p95":    round(float(grp.quantile(0.95)), 3),
            }
        return result

    by_income   = group_stats("is_low_income_tract",  {1: "low_income",   0: "higher_income"})
    by_race     = group_stats("is_majority_nonwhite", {1: "majority_nonwhite", 0: "majority_white"})
    by_urban    = group_stats("is_urban",             {1: "urban",        0: "non_urban"})

    by_urbanicity = {}
    if "urbanicity" in df.columns:
        for u, grp in df_obs.groupby("urbanicity"):
            col = grp["pm25_daily_mean"]
            by_urbanicity[u] = {
                "n_obs":  int(col.count()),
                "mean":   round(float(col.mean()), 3),
                "median": round(float(col.median()), 3),
            }

    return {
        "region":        "Hudson Valley, New York",
        "pollutant":     "PM2.5",
        "by_income":     by_income,
        "by_race":       by_race,
        "by_urban_flag": by_urban,
        "by_urbanicity": by_urbanicity,
        "note": (
            "Exposure differences reflect monitoring station locations in "
            "different census tracts. Synthetic data — for demonstration only."
        ),
    }


# ── Metadata Catalog ──────────────────────────────────────────────────────────

@app.get("/catalog", tags=["Metadata"])
def get_catalog():
    """
    Return the most recent JSON metadata catalog.
    Documents all variables, provenance, and processing steps.
    """
    if not os.path.exists(METADATA_DIR):
        raise HTTPException(status_code=404, detail="No catalog found. Run pipeline first.")

    catalog_files = sorted([
        f for f in os.listdir(METADATA_DIR) if f.startswith("catalog_")
    ])
    if not catalog_files:
        raise HTTPException(status_code=404, detail="No catalog files found.")

    latest = catalog_files[-1]
    with open(f"{METADATA_DIR}/{latest}") as f:
        catalog = json.load(f)

    return catalog


# ── Pipeline Trigger ──────────────────────────────────────────────────────────

def _run_pipeline_task(pollutant: str, year: int, state: str):
    """Background task: run the full pipeline for one combination."""
    from pipeline.ingest   import ingest_pollutant
    from pipeline.process  import process_pollutant
    from pipeline.geo_link import run_geo_linkage
    from pipeline.catalog  import build_catalog, save_catalog
    from scheduler.runner  import log_audit

    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    start  = datetime.utcnow()
    logger.info(f"[PIPELINE] Starting run {run_id}: {pollutant} | {state} | {year}")

    try:
        df_raw  = ingest_pollutant(pollutant, state=state, year=year, save=False)
        df_proc = process_pollutant(df_raw, pollutant, save=True)
        df_geo  = run_geo_linkage(df_proc)

        catalog = build_catalog(
            df=df_geo, pollutants=[pollutant],
            year_range=(year, year), states=[state], run_id=run_id
        )
        save_catalog(catalog, run_id)

        duration = (datetime.utcnow() - start).total_seconds()
        log_audit(run_id, pollutant, state, year,
                  rows_processed=len(df_raw), rows_saved=len(df_geo),
                  duration_sec=duration, status="success")

        _cache.clear()   # invalidate cache so next request reloads fresh data
        logger.info(f"[PIPELINE] Run {run_id} completed in {duration:.1f}s")

    except Exception as e:
        duration = (datetime.utcnow() - start).total_seconds()
        log_audit(run_id, pollutant, state, year,
                  rows_processed=0, rows_saved=0,
                  duration_sec=duration, status="failed", error=str(e))
        logger.error(f"[PIPELINE] Run {run_id} failed: {e}")


@app.post("/pipeline/run", tags=["Pipeline"])
def trigger_pipeline(
    background_tasks: BackgroundTasks,
    pollutant: str = Query("PM2.5", description="Pollutant to process"),
    year:      int = Query(2022,    description="Year to process"),
    state:     str = Query("36",    description="State FIPS code"),
):
    """
    Trigger a pipeline run in the background.
    Ingests → processes → geo-links → catalogs one pollutant/year/state.
    """
    run_id = datetime.now().strftime("%Y%m%d_%H%M%S")
    background_tasks.add_task(_run_pipeline_task, pollutant, year, state)
    return {
        "status":    "accepted",
        "run_id":    run_id,
        "message":   f"Pipeline started for {pollutant} | state={state} | year={year}",
        "check_status": "/pipeline/status",
    }


@app.get("/pipeline/status", tags=["Pipeline"])
def get_pipeline_status():
    """Return the status of the most recent pipeline run from audit log."""
    audit = get_last_audit()
    if not audit:
        return {"status": "no_runs_yet", "message": "POST /pipeline/run to start"}
    return {"last_run": audit}


# =============================================================================
# RUN
# =============================================================================

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("api.main:app", host="0.0.0.0", port=8000, reload=True)
