"""
DuckDB time-series data layer.

Schema:
  scrape_runs     — one record per scraping session
  scrape_results  — raw (field, value, url) triples per run
  field_history   — append-only log for delta / price-change detection
  monitor_jobs    — persistent scheduled monitoring configurations
"""

from __future__ import annotations

import json
import os
import uuid
from datetime import datetime
from typing import Optional

import duckdb

# ─── App data directory ────────────────────────────────────────────────────────
APP_DATA_DIR = os.path.join(os.path.expanduser("~"), ".elite_scraper")
os.makedirs(APP_DATA_DIR, exist_ok=True)
DB_PATH = os.path.join(APP_DATA_DIR, "data.duckdb")


# ─── Connection helper ─────────────────────────────────────────────────────────
def _conn() -> duckdb.DuckDBPyConnection:
    return duckdb.connect(DB_PATH)


# ─── Schema initialisation ─────────────────────────────────────────────────────
def init_db() -> None:
    con = _conn()
    try:
        con.execute("""
            CREATE TABLE IF NOT EXISTS scrape_runs (
                id          VARCHAR PRIMARY KEY,
                url         VARCHAR NOT NULL,
                nl_query    VARCHAR DEFAULT '',
                mode        VARCHAR DEFAULT 'manual',
                started_at  TIMESTAMP,
                finished_at TIMESTAMP,
                result_count INTEGER DEFAULT 0
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS scrape_results (
                run_id        VARCHAR NOT NULL,
                field         VARCHAR NOT NULL,
                value         VARCHAR NOT NULL,
                source_url    VARCHAR DEFAULT '',
                scraped_at    TIMESTAMP,
                confidence    DOUBLE  DEFAULT 0.0,
                source_method VARCHAR DEFAULT ''
            )
        """)

        # Append-only; never UPDATE — only INSERT.
        # LAG() window queries over this table yield deltas.
        con.execute("""
            CREATE TABLE IF NOT EXISTS field_history (
                url           VARCHAR NOT NULL,
                field         VARCHAR NOT NULL,
                value         VARCHAR NOT NULL,
                value_numeric DOUBLE,
                scraped_at    TIMESTAMP NOT NULL,
                run_id        VARCHAR  DEFAULT ''
            )
        """)

        con.execute("""
            CREATE TABLE IF NOT EXISTS monitor_jobs (
                id              VARCHAR PRIMARY KEY,
                name            VARCHAR NOT NULL,
                url             VARCHAR NOT NULL,
                nl_query        VARCHAR DEFAULT '',
                selectors       VARCHAR DEFAULT '[]',
                schedule        VARCHAR DEFAULT '0 */6 * * *',
                alert_field     VARCHAR DEFAULT '',
                alert_threshold DOUBLE  DEFAULT 0.0,
                alert_direction VARCHAR DEFAULT 'any',
                enabled         BOOLEAN DEFAULT TRUE,
                last_run        TIMESTAMP,
                created_at      TIMESTAMP
            )
        """)
    finally:
        con.close()


# ─── Run lifecycle ─────────────────────────────────────────────────────────────
def create_run(url: str, nl_query: str = "", mode: str = "manual") -> str:
    run_id = str(uuid.uuid4())
    con = _conn()
    try:
        con.execute(
            "INSERT INTO scrape_runs (id, url, nl_query, mode, started_at) VALUES (?, ?, ?, ?, ?)",
            [run_id, url, nl_query, mode, datetime.now()],
        )
    finally:
        con.close()
    return run_id


def finish_run(run_id: str, result_count: int) -> None:
    con = _conn()
    try:
        con.execute(
            "UPDATE scrape_runs SET finished_at = ?, result_count = ? WHERE id = ?",
            [datetime.now(), result_count, run_id],
        )
    finally:
        con.close()


# ─── Result storage ────────────────────────────────────────────────────────────
_METADATA_FIELDS = {"[confidence]", "[source]", "[selectors]"}


def _is_metadata(field: str) -> bool:
    return field.strip().lower() in {f.lower() for f in _METADATA_FIELDS}


def save_run_results(
    run_id: str,
    url: str,
    results: list[list],  # [[field, value, source_url], ...]
) -> None:
    """Persist scrape results and update field_history for delta tracking."""
    if not results:
        return

    now = datetime.now()
    con = _conn()
    try:
        # Batch-insert into scrape_results
        rows = [
            (run_id, r[0], r[1], r[2] if len(r) > 2 else url, now)
            for r in results if len(r) >= 2
        ]
        con.executemany(
            "INSERT INTO scrape_results (run_id, field, value, source_url, scraped_at) VALUES (?, ?, ?, ?, ?)",
            rows,
        )

        # Append to field_history (skip metadata fields like [Confidence], [Source])
        from utils.alerts import _to_numeric
        history_rows = [
            (r[2] if len(r) > 2 else url, r[0], r[1], _to_numeric(r[1]), now, run_id)
            for r in results
            if len(r) >= 2 and not _is_metadata(r[0])
        ]
        if history_rows:
            con.executemany(
                "INSERT INTO field_history (url, field, value, value_numeric, scraped_at, run_id) "
                "VALUES (?, ?, ?, ?, ?, ?)",
                history_rows,
            )
    finally:
        con.close()


# ─── Delta / history queries ───────────────────────────────────────────────────
def get_latest_values(url: str, field: str) -> Optional[str]:
    """Return the most recently recorded value for (url, field), or None."""
    con = _conn()
    try:
        res = con.execute(
            "SELECT value FROM field_history WHERE url = ? AND field = ? "
            "ORDER BY scraped_at DESC LIMIT 1",
            [url, field],
        ).fetchone()
        return res[0] if res else None
    finally:
        con.close()


def get_field_history(
    url: str,
    field: str,
    limit: int = 200,
) -> list[dict]:
    """
    Return time-ordered history for (url, field) with LAG-computed deltas.
    Each row: {scraped_at, value, value_numeric, prev_value, change_pct}
    """
    con = _conn()
    try:
        rows = con.execute("""
            SELECT
                scraped_at,
                value,
                value_numeric,
                LAG(value)         OVER (ORDER BY scraped_at) AS prev_value,
                LAG(value_numeric) OVER (ORDER BY scraped_at) AS prev_numeric
            FROM field_history
            WHERE url = ? AND field = ?
            ORDER BY scraped_at DESC
            LIMIT ?
        """, [url, field, limit]).fetchall()

        result = []
        for row in rows:
            scraped_at, value, value_numeric, prev_value, prev_numeric = row
            change_pct = None
            if value_numeric is not None and prev_numeric and prev_numeric != 0:
                change_pct = ((value_numeric - prev_numeric) / prev_numeric) * 100
            result.append({
                "scraped_at": scraped_at,
                "value": value,
                "value_numeric": value_numeric,
                "prev_value": prev_value,
                "change_pct": change_pct,
            })
        return result
    finally:
        con.close()


def get_tracked_urls() -> list[str]:
    """Return all distinct URLs that have history records."""
    con = _conn()
    try:
        rows = con.execute(
            "SELECT DISTINCT url FROM field_history ORDER BY url"
        ).fetchall()
        return [r[0] for r in rows]
    finally:
        con.close()


def get_tracked_fields(url: str) -> list[str]:
    """Return all distinct fields recorded for a given URL."""
    con = _conn()
    try:
        rows = con.execute(
            "SELECT DISTINCT field FROM field_history WHERE url = ? ORDER BY field",
            [url],
        ).fetchall()
        return [r[0] for r in rows]
    finally:
        con.close()


def get_recent_runs(limit: int = 50) -> list[dict]:
    """Return the most recent scrape runs."""
    con = _conn()
    try:
        rows = con.execute("""
            SELECT id, url, nl_query, mode, started_at, finished_at, result_count
            FROM scrape_runs
            ORDER BY started_at DESC
            LIMIT ?
        """, [limit]).fetchall()
        cols = ["id", "url", "nl_query", "mode", "started_at", "finished_at", "result_count"]
        return [dict(zip(cols, r)) for r in rows]
    finally:
        con.close()


# ─── Monitor job persistence ───────────────────────────────────────────────────
def save_monitor_job(job) -> None:  # job: MonitorJob (avoid circular import)
    con = _conn()
    try:
        con.execute("""
            INSERT OR REPLACE INTO monitor_jobs
            (id, name, url, nl_query, selectors, schedule, alert_field,
             alert_threshold, alert_direction, enabled, created_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """, [
            job.id, job.name, job.url, getattr(job, "nl_query", ""),
            json.dumps(getattr(job, "selectors_raw", [])),
            job.schedule, job.alert_field, job.alert_threshold,
            job.alert_direction, job.enabled, job.created_at,
        ])
    finally:
        con.close()


def update_monitor_job_run(job_id: str, last_run: datetime) -> None:
    con = _conn()
    try:
        con.execute(
            "UPDATE monitor_jobs SET last_run = ? WHERE id = ?",
            [last_run, job_id],
        )
    finally:
        con.close()


def delete_monitor_job(job_id: str) -> None:
    con = _conn()
    try:
        con.execute("DELETE FROM monitor_jobs WHERE id = ?", [job_id])
    finally:
        con.close()


def load_monitor_jobs() -> list[dict]:
    con = _conn()
    try:
        rows = con.execute("""
            SELECT id, name, url, nl_query, selectors, schedule,
                   alert_field, alert_threshold, alert_direction, enabled, last_run
            FROM monitor_jobs
            ORDER BY created_at
        """).fetchall()
        cols = ["id", "name", "url", "nl_query", "selectors", "schedule",
                "alert_field", "alert_threshold", "alert_direction", "enabled", "last_run"]
        return [dict(zip(cols, r)) for r in rows]
    finally:
        con.close()


# ─── Legacy CSV/SQLite export (kept for UI compatibility) ──────────────────────
def export_to_duckdb(db_path: str, table_name: str, data: list[dict]) -> tuple[bool, Optional[str]]:
    """Export a list of dicts to an arbitrary DuckDB file (user-specified path)."""
    import re
    def _sanitize(name: str) -> str:
        s = re.sub(r'[^a-zA-Z0-9_]', '', name)
        return s if s and re.match(r'^[a-zA-Z_]', s) else f'_{s}' if s else '_table'

    try:
        con = duckdb.connect(db_path)
        tbl = _sanitize(table_name)
        if not data:
            return True, None
        headers = [_sanitize(k) for k in data[0].keys()]
        cols_def = ", ".join(f'"{h}" VARCHAR' for h in headers)
        con.execute(f'CREATE TABLE IF NOT EXISTS "{tbl}" ({cols_def})')
        placeholders = ", ".join(["?"] * len(headers))
        cols_str = ", ".join(f'"{h}"' for h in headers)
        con.executemany(
            f'INSERT INTO "{tbl}" ({cols_str}) VALUES ({placeholders})',
            [list(row.values()) for row in data],
        )
        con.close()
        return True, None
    except Exception as e:
        return False, str(e)


# Alias used by main_window.py (old SQLite call)
def save_to_db(db_path: str, table_name: str, data: list[dict], batch_size: int = 500) -> tuple[bool, Optional[str]]:
    return export_to_duckdb(db_path, table_name, data)


# ─── Auto-initialise on import ─────────────────────────────────────────────────
try:
    init_db()
except Exception:
    pass
