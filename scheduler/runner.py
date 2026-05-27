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


def init_audit_db():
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


def log_audit(run_id, pollutant, state, year, rows_processed,
              rows_saved, duration_sec, status="success", error=None):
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


def get_audit_history(limit=20):
    if not os.path.exists(AUDIT_DB_PATH):
        return []
    conn = sqlite3.connect(AUDIT_DB_PATH)
    rows = conn.execute(
        "SELECT * FROM audit_log ORDER BY started_at DESC LIMIT ?", (limit,)
    ).fetchall()
    conn.close()
    cols = ["run_id","started_at","finished_at","status","pollutant",
            "state","year","rows_processed","rows_saved","duration_sec","error_message"]
    return [dict(zip(cols, row)) for row in rows]


def run_pipeline_job(pollutant: str, state: str, year: int):
    from pipeline.ingest   import ingest_pollutant
    from pipeline.process  import process_pollutant
    from pipeline.geo_link import run_geo_linkage
    from pipeline.catalog  import build_catalog, save_catalog

    run_id = f"{pollutant.replace('.','').replace(' ','')}_{state}_{year}_{datetime.now().strftime('%Y%m%d_%H%M%S')}"
    start  = datetime.now(timezone.utc)

    logger.info(f"\n{'='*60}")
    logger.info(f"PIPELINE JOB: {pollutant} | state={state} | year={year}")
    logger.info(f"Run ID: {run_id}")
    logger.info(f"{'='*60}")

    try:
        logger.info("Step 1/4: Ingesting data...")
        df_raw = ingest_pollutant(pollutant, state=state, year=year, save=True)
        if df_raw.empty:
            raise ValueError("Ingestion returned empty DataFrame")

        logger.info("Step 2/4: Processing & variable creation...")
        df_proc = process_pollutant(df_raw, pollutant, save=True)

        logger.info("Step 3/4: Geospatial linkage...")
        df_geo = run_geo_linkage(df_proc)

        logger.info("Step 4/4: Building metadata catalog...")
        catalog = build_catalog(
            df=df_geo, pollutants=[pollutant],
            year_range=(year, year), states=[state], run_id=run_id
        )
        save_catalog(catalog, run_id)

        duration = (datetime.now(timezone.utc) - start).total_seconds()
        log_audit(run_id, pollutant, state, year,
                  len(df_raw), len(df_geo), duration, "success")

        logger.info(f"\n✓ Job complete: {len(df_geo):,} rows saved in {duration:.1f}s")
        return {"status": "success", "run_id": run_id, "rows": len(df_geo)}

    except Exception as e:
        duration = (datetime.now(timezone.utc) - start).total_seconds()
        log_audit(run_id, pollutant, state, year, 0, 0, duration, "failed", str(e))
        logger.error(f"✗ Job failed: {e}")
        raise


def start_scheduler():
    try:
        from apscheduler.schedulers.blocking import BlockingScheduler
        from apscheduler.triggers.cron import CronTrigger
    except ImportError:
        logger.error("APScheduler not installed.")
        return

    scheduler = BlockingScheduler(timezone="UTC")

    scheduler.add_job(
        func=run_pipeline_job,
        trigger=CronTrigger(hour=6, minute=0),
        args=["PM2.5", "36", datetime.now().year],
        id="daily_pm25_ingest",
        name="Daily PM2.5 Ingest — Hudson Valley",
        replace_existing=True,
    )

    def weekly_full_run():
        for pollutant in POLLUTANTS.keys():
            for year in range(START_YEAR, END_YEAR + 1):
                run_pipeline_job(pollutant, state="36", year=year)

    scheduler.add_job(
        func=weekly_full_run,
        trigger=CronTrigger(day_of_week="sun", hour=2, minute=0),
        id="weekly_full_reprocess",
        name="Weekly Full Reprocess — All Pollutants",
        replace_existing=True,
    )

    logger.info("Scheduler started: Daily 06:00 UTC | Weekly Sun 02:00 UTC")

    try:
        scheduler.start()
    except (KeyboardInterrupt, SystemExit):
        logger.info("Scheduler stopped.")


# =============================================================================
# MAIN — Run all pollutants 2022-2025
# =============================================================================

if __name__ == "__main__":
    print("\n" + "="*60)
    print("NSAPH Pipeline — All Pollutants | NY | 2022-2025")
    print("="*60)

    init_audit_db()
    print(f"\n✓ Audit DB initialized: {AUDIT_DB_PATH}")

    pollutants = ["PM2.5", "Ozone", "NO2"]
    years      = [2022, 2023, 2024, 2025]
    results    = []

    for pollutant in pollutants:
        for year in years:
            print(f"\nRunning {pollutant} | NY | {year}...")
            try:
                result = run_pipeline_job(pollutant, state="36", year=year)
                results.append(result)
                print(f"✓ {pollutant} {year}: {result['rows']:,} rows saved")
            except Exception as e:
                print(f"✗ {pollutant} {year} failed: {e}")

    print("\n" + "="*60)
    print("PIPELINE SUMMARY")
    print("="*60)
    successful = [r for r in results if r['status'] == 'success']
    print(f"Jobs run:       {len(pollutants) * len(years)}")
    print(f"Successful:     {len(successful)}")
    print(f"Total rows:     {sum(r['rows'] for r in successful):,}")

    print(f"\n── Audit Log ──")
    for entry in get_audit_history(limit=12):
        print(f"  [{entry['status'].upper()}] {entry['pollutant']} | "
              f"{entry['year']} | "
              f"{entry['rows_saved']:,} rows | "
              f"{entry['duration_sec']:.1f}s")

    print("\n✓ All jobs complete")