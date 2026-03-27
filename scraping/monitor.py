"""
Scheduled monitoring engine powered by APScheduler.

Each MonitorJob stores a ScrapeConfig + cron schedule + optional alert rule.
Results are persisted to DuckDB; ChangeEvents are emitted as Qt signals so
the UI can surface desktop-level change notifications.
"""

from __future__ import annotations

import asyncio
import json
import uuid
from dataclasses import dataclass, field
from datetime import datetime
from typing import Callable, Optional

from PyQt6.QtCore import QObject, pyqtSignal

from scraping.engine import ScrapeConfig, ScrapingEngine
from utils.logger import logger


# ─── Data model ────────────────────────────────────────────────────────────────

@dataclass
class MonitorJob:
    id:              str
    name:            str
    url:             str
    config:          ScrapeConfig
    schedule:        str             # cron: "min hr dom mon dow"
    nl_query:        str  = ""
    selectors_raw:   list = field(default_factory=list)
    alert_field:     str  = ""
    alert_threshold: float = 0.0
    alert_direction: str  = "any"
    enabled:         bool = True
    last_run:        Optional[datetime] = None
    created_at:      datetime = field(default_factory=datetime.now)

    @staticmethod
    def new(
        name: str,
        url: str,
        config: ScrapeConfig,
        schedule: str = "0 */6 * * *",
        **kwargs,
    ) -> "MonitorJob":
        return MonitorJob(
            id=str(uuid.uuid4()),
            name=name,
            url=url,
            config=config,
            schedule=schedule,
            **kwargs,
        )


# ─── Manager ───────────────────────────────────────────────────────────────────

class MonitorManager(QObject):
    """
    Manages scheduled scraping jobs.

    Signals
    -------
    job_started(job_id, job_name)
    job_finished(job_id, result_count)
    job_error(job_id, error_message)
    change_detected(job_name, field, old_value, new_value)
    """

    job_started      = pyqtSignal(str, str)
    job_finished     = pyqtSignal(str, int)
    job_error        = pyqtSignal(str, str)
    change_detected  = pyqtSignal(str, str, str, str)

    def __init__(self, parent=None):
        super().__init__(parent)
        self._jobs: dict[str, MonitorJob] = {}
        self._scheduler = None
        self._running   = False

    # ── Lifecycle ──────────────────────────────────────────────────────────────

    def start(self) -> None:
        try:
            from apscheduler.schedulers.background import BackgroundScheduler
            self._scheduler = BackgroundScheduler(
                job_defaults={"misfire_grace_time": 300, "coalesce": True},
                timezone="UTC",
            )
            self._scheduler.start()
            self._running = True
            self._reload_from_db()
            logger.info("MonitorManager: scheduler started.")
        except ImportError:
            logger.warning("APScheduler not installed — pip install apscheduler. Monitoring disabled.")
        except Exception as exc:
            logger.error(f"MonitorManager start failed: {exc}")

    def stop(self) -> None:
        if self._scheduler and self._running:
            try:
                self._scheduler.shutdown(wait=False)
            except Exception:
                pass
            self._running = False

    # ── CRUD ───────────────────────────────────────────────────────────────────

    def add_job(self, job: MonitorJob) -> None:
        self._jobs[job.id] = job
        self._persist(job)
        if self._scheduler and job.enabled:
            self._schedule(job)

    def remove_job(self, job_id: str) -> None:
        if self._scheduler:
            try:
                self._scheduler.remove_job(job_id)
            except Exception:
                pass
        self._jobs.pop(job_id, None)
        try:
            from utils.database import delete_monitor_job
            delete_monitor_job(job_id)
        except Exception:
            pass

    def toggle_job(self, job_id: str, enabled: bool) -> None:
        job = self._jobs.get(job_id)
        if not job:
            return
        job.enabled = enabled
        self._persist(job)
        if not self._scheduler:
            return
        if enabled:
            self._schedule(job)
        else:
            try:
                self._scheduler.remove_job(job_id)
            except Exception:
                pass

    def get_jobs(self) -> list[MonitorJob]:
        return list(self._jobs.values())

    def run_now(self, job_id: str) -> None:
        """Immediately trigger a job outside its schedule."""
        job = self._jobs.get(job_id)
        if job:
            import threading
            threading.Thread(
                target=self._execute_job,
                args=(job_id,),
                daemon=True,
            ).start()

    # ── Internal ───────────────────────────────────────────────────────────────

    def _schedule(self, job: MonitorJob) -> None:
        if not self._scheduler:
            return
        try:
            from apscheduler.triggers.cron import CronTrigger
            parts = job.schedule.split()
            while len(parts) < 5:
                parts.append("*")
            trigger = CronTrigger(
                minute=parts[0], hour=parts[1],
                day=parts[2], month=parts[3], day_of_week=parts[4],
                timezone="UTC",
            )
            self._scheduler.add_job(
                func=self._execute_job,
                trigger=trigger,
                args=[job.id],
                id=job.id,
                replace_existing=True,
                name=job.name,
            )
            logger.info(f"MonitorManager: scheduled '{job.name}' ({job.schedule})")
        except Exception as exc:
            logger.error(f"MonitorManager: failed to schedule '{job.name}': {exc}")

    def _execute_job(self, job_id: str) -> None:
        job = self._jobs.get(job_id)
        if not job:
            return

        self.job_started.emit(job_id, job.name)
        logger.info(f"MonitorManager: running job '{job.name}' for {job.url}")

        results: list[list] = []

        def on_result(data):
            results.extend(data)

        try:
            asyncio.run(self._run_async(job.config, on_result))

            # Delta detection BEFORE persisting (so DB still holds prior values)
            change_events = []
            if job.alert_field and results:
                from utils.alerts import AlertConfig, check_all_alerts
                change_events = check_all_alerts(
                    job.url,
                    results,
                    [AlertConfig(
                        field=job.alert_field,
                        threshold_pct=job.alert_threshold,
                        direction=job.alert_direction,
                    )],
                )

            # Persist to DuckDB
            from utils.database import create_run, finish_run, save_run_results
            run_id = create_run(job.url, job.nl_query, mode="monitor")
            save_run_results(run_id, job.url, results)
            finish_run(run_id, len(results))

            for ev in change_events:
                self.change_detected.emit(
                    job.name, ev.field, ev.old_value, ev.new_value,
                )

            job.last_run = datetime.now()
            from utils.database import update_monitor_job_run
            update_monitor_job_run(job.id, job.last_run)

            self.job_finished.emit(job_id, len(results))
            logger.info(f"MonitorManager: job '{job.name}' finished — {len(results)} results")

        except Exception as exc:
            logger.error(f"MonitorManager: job '{job.name}' failed: {exc}")
            self.job_error.emit(job_id, str(exc))

    async def _run_async(self, config: ScrapeConfig, on_result: Callable) -> None:
        engine = ScrapingEngine(config=config, on_result=on_result)
        await engine.run()

    def _persist(self, job: MonitorJob) -> None:
        try:
            from utils.database import save_monitor_job
            save_monitor_job(job)
        except Exception as exc:
            logger.warning(f"MonitorManager: DB persist failed: {exc}")

    def _reload_from_db(self) -> None:
        try:
            from utils.database import load_monitor_jobs
            from scraping.configs import StealthConfig, IntelligenceConfig
            for jd in load_monitor_jobs():
                selectors = []
                try:
                    raw = json.loads(jd.get("selectors", "[]") or "[]")
                    selectors = [tuple(s) for s in raw if len(s) == 3]
                except Exception:
                    pass

                config = ScrapeConfig(
                    url=jd["url"],
                    selectors=selectors,
                    intelligence_config=IntelligenceConfig(enabled=not selectors),
                    nl_query=jd.get("nl_query", ""),
                )
                job = MonitorJob(
                    id=jd["id"],
                    name=jd["name"],
                    url=jd["url"],
                    config=config,
                    schedule=jd.get("schedule", "0 */6 * * *"),
                    nl_query=jd.get("nl_query", ""),
                    selectors_raw=selectors,
                    alert_field=jd.get("alert_field", ""),
                    alert_threshold=float(jd.get("alert_threshold") or 0),
                    alert_direction=jd.get("alert_direction", "any"),
                    enabled=bool(jd.get("enabled", True)),
                    last_run=jd.get("last_run"),
                )
                self._jobs[job.id] = job
                if job.enabled:
                    self._schedule(job)
            logger.info(f"MonitorManager: loaded {len(self._jobs)} job(s) from DB")
        except Exception as exc:
            logger.warning(f"MonitorManager: DB reload failed: {exc}")
