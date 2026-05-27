# =============================================================================
# runner.py — Pipeline Scheduler & Audit Logger
# NSAPH Air Quality Pipeline
# Harvard T.H. Chan School of Public Health
#
# Schedules automated pipeline runs using APScheduler.
# Logs every run to SQLite with status, row counts, duration.
# =============================================================================

import sqlite3
import os
import sys
import logging
from datetime import datetime, timezone
from typing import Optional

sys.path.append(os.path.join(os.path.dirname(__file__), ".."))
from config.settings import (
    AUDIT_DB_PATH, PROCESSED_DATA_DIR, METADATA_DIR,
    POLLUTANTS, START_YEAR, END_YEAR
)

logging.basicConfig(level=logging.INFO, format="%(asctime)s [%(levelname)s] %(message)s")
logger = logging.getLogger(__name__)


# =============================================================================
# AUDIT LOG — SQLite
# =============================================================================

def init_audit_db():
    """Create audit log table if it doesn't exist."""
    os.makedirs(os.path.dirname(AUDIT_DB_PATH), exist_ok=True)
    conn = sqlite3.connect(AUDIT_DB_PATH)
    conn.execute("""
        CREATE TABLE IF NOT EXISTS audit_log (
            run_id          TEXT PRIMARY KEY,
            started_at      TEXT NOT NULL,
            finished_at     TEXT,
            status          TEXT NOT NULL,
            pollutant       TEXT,
            state           TEXT,
            year            INTEGER,
            rows_processed  INTEGER DEFAULT 0,
            rows_saved      INTEGER DEFAULT 0,
            duration_sec    REAL,
            error_message   TEXT
        )
    """)
    conn.commit()
    conn.close()
    logger.info(f"[AUDIT]  DB initialized: {AUDIT_DB_PATH}")


def log_audit(
    run_id:         str,
    pollutant:      str,
    state:          str,
    year:           int,
    rows_processed: int,
    rows_saved:     int,
    duration_sec:   float,
    status:         str = "success",
    error:          Optional[str] = None
):
    """Write one audit record to SQLite."""
    init_audit_db()
    now = datetime.now(timezone.utc).isoformat()
    conn = sqlite3.connect(AUDIT_DB_PATH)
    conn.execute("""
        INSERT OR REPLACE INTO audit_log
        (run_id, started_at, finished_at, status, pollutant, state, year,
         rows_processed, rows_saved, duration_sec, error_message)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
    """, (run_id, now, now, status, pollutant, state, year,
          rows_processed, rows_saved, duration_sec, error))
    conn.commit()
    conn.close()
    logger.info(f"[AUDIT]  Logged: {run_id} | {status} | {rows_processed} rows | {duration_sec:.1f}s")


def get_audit_history(limit: int = 20) -> list:
    """Return recent audit log entries."""
    if not os.path.exists(AUDIT_DB_PATH):
        return []
    conn = sqlite3.connect(AUDIT_DB_PATH)
    rows = conn.execute(
        "SELECT * FROM audit_log ORDER BY started_at DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    cols = ["run_id", "started_at", "finished_at", "status",
            "pollutant", "state", "year", "rows_processed",
            "rows_saved", "duration_sec", "error_message"]
    return [dict(zip(cols, row)) for row in rows]


# =============================================================================
# PIPELINE JOB — one pollutant / state / year
# =============================================================================

def run_pipeline_job(pollutant: str, state: str, year: int):
    """
    Full pipeline job: ingest → process → geo-link → catalog → audit log.
    Called by the scheduler or manually.
    """
    from pipeline.ingest   import ingest_pollutant
    from pipeline.process  import process_pollutant
    from pipeline.geo_link import run_geo_linkage
    from pipeline.catalog  import build_catalog, save_catalog

    run_id = f"{pollutant.replace('.','').replace(' ','')}_{state}_{year}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    start  = datetime.utcnow()

    logger.info(f"\n{'='*60}")
    logger.info(f"PIPELINE JOB: {pollutant} | state={state} | year={year}")
    logger.info(f"Run ID: {run_id}")
    logger.info(f"{'='*60}")

    try:
        # Step 1 — Ingest
        logger.info("Step 1/4: Ingesting data...")
        df_raw = ingest_pollutant(pollutant, state=state, year=year, save=True)
        if df_raw.empty:
            raise ValueError("Ingestion returned empty DataFrame")

        # Step 2 — Process
        logger.info("Step 2/4: Processing & variable creation...")
        df_proc = process_pollutant(df_raw, pollutant, save=True)

        # Step 3 — Geo linkage
        logger.info("Step 3/4: Geospatial linkage...")
        df_geo = run_geo_linkage(df_proc)

        # Step 4 — Catalog
        logger.info("Step 4/4: Building metadata catalog...")
        catalog = build_catalog(
            df         = df_geo,
            pollutants = [pollutant],
            year_range = (year, year),
            states     = [state],
            run_id     = run_id
        )
        save_catalog(catalog, run_id)

        duration = (datetime.utcnow() - start).total_seconds()

        log_audit(
            run_id         = run_id,
            pollutant      = pollutant,
            state          = state,
            year           = year,
            rows_processed = len(df_raw),
            rows_saved     = len(df_geo),
            duration_sec   = duration,
            status         = "success"
        )

        logger.info(f"\n✓ Job complete: {len(df_geo):,} rows saved in {duration:.1f}s")
        return {"status": "success", "run_id": run_id, "rows": len(df_geo)}

    except Exception as e:
        duration = (datetime.utcnow() - start).total_seconds()
        log_audit(
            run_id         = run_id,
            pollutant      = pollutant,
            state          = state,
            year           = year,
            rows_processed = 0,
            rows_saved     = 0,
            duration_sec   = duration,
            status         = "failed",
            error          = str(e)
        )
        logger.error(f"✗ Job failed: {e}")
        raise


# =============================================================================
# SCHEDULER — APScheduler
# =============================================================================

def start_scheduler():
    """
    Start the APScheduler with configured jobs.

    Schedule:
      - Daily at 06:00 UTC: ingest latest year for all pollutants
      - Weekly Sunday 02:00 UTC: full reprocess of all years
    """
    try:
        from apscheduler.schedulers.blocking import BlockingScheduler
        from apscheduler.triggers.cron import CronTrigger
    except ImportError:
        logger.error("APScheduler not installed. Run: pip install apscheduler")
        return

    scheduler = BlockingScheduler(timezone="UTC")

    # Daily job: ingest current year, PM2.5 only
    scheduler.add_job(
        func     = run_pipeline_job,
        trigger  = CronTrigger(hour=6, minute=0),
        args     = ["PM2.5", "36", datetime.now().year],
        id       = "daily_pm25_ingest",
        name     = "Daily PM2.5 Ingest — Hudson Valley",
        replace_existing = True,
    )

    # Weekly job: full reprocess all pollutants, all years
    def weekly_full_run():
        for pollutant in POLLUTANTS.keys():
            for year in range(START_YEAR, END_YEAR + 1):
                run_pipeline_job(pollutant, state="36", year=year)

    scheduler.add_job(
        func    = weekly_full_run,
        trigger = CronTrigger(day_of_week="sun", hour=2, minute=0),
        id      = "weekly_full_reprocess",
        name    = "Weekly Full Reprocess — All Pollutants",
        replace_existing = True,
    )

    logger.info("Scheduler started:")
    logger.info("  Daily  06:00 UTC — PM2.5 ingest")
    logger.info("  Weekly Sun 02:00 UTC — Full reprocess")

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped.")


# =============================================================================
# QUICK TEST
# =============================================================================

if __name__ == "__main__":
    print("\n" + "="*60)
    print("NSAPH Scheduler & Audit Logger — Test Run")
    print("="*60)

    # Initialize DB
    init_audit_db()
    print(f"\n✓ Audit DB initialized: {AUDIT_DB_PATH}")

    # Run one full pipeline job manually
    print("\nRunning full pipeline job: PM2.5 | NY | 2022...")
    result = run_pipeline_job("PM2.5", state="36", year=2022)
    print(f"\nResult: {result}")

    # Show audit history
    history = get_audit_history(limit=5)
    print(f"\n── Audit Log ──")
    for entry in history:
        print(f"  [{entry['status'].upper()}] {entry['run_id']}")
        print(f"    Pollutant : {entry['pollutant']} | State: {entry['state']} | Year: {entry['year']}")
        print(f"    Rows      : {entry['rows_processed']:,} processed → {entry['rows_saved']:,} saved")
        print(f"    Duration  : {entry['duration_sec']:.1f}s")
        if entry['error_message']:
            print(f"    Error     : {entry['error_message']}")

    print("\n✓ runner.py working correctly")
