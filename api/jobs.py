from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from typing import Optional

jobs: dict[str, "Job"] = {}


@dataclass
class Job:
    id: str
    status: str  # pending | running | done | error
    queue: asyncio.Queue = field(default_factory=asyncio.Queue)
    stop_event: asyncio.Event = field(default_factory=asyncio.Event)
    results: list = field(default_factory=list)
    error: Optional[str] = None


def create_job(job_id: str) -> Job:
    job = Job(id=job_id, status="pending")
    jobs[job_id] = job
    return job


def get_job(job_id: str) -> Optional[Job]:
    return jobs.get(job_id)
