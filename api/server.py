from __future__ import annotations

import asyncio
import json
import uuid
from typing import Any

from fastapi import FastAPI, HTTPException, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from api.jobs import Job, create_job, get_job, jobs
from api.models import ScrapeRequest, to_scrape_config
from scraping.engine import ScrapingEngine
from scraping.profiles import delete_profile, list_profiles, load_profile, save_profile

app = FastAPI(title="Elite Web Scraper API")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["http://localhost:5173", "http://127.0.0.1:5173"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def run_job(job: Job, req: ScrapeRequest) -> None:
    job.status = "running"
    try:
        config = to_scrape_config(req)

        def on_result(rows: list) -> None:
            job.results.extend(rows)
            job.queue.put_nowait({"type": "result", "data": rows})

        def on_progress(pct: int) -> None:
            job.queue.put_nowait({"type": "progress", "pct": pct})

        def on_status(info: dict) -> None:
            job.queue.put_nowait({
                "type": "status",
                "url": info.get("current_url", ""),
                "page": info.get("page", 0),
                "total": info.get("total_pages", 0),
                "results_count": info.get("results_count", 0),
                "status_text": info.get("status_text", ""),
            })

        def should_stop() -> bool:
            return job.stop_event.is_set()

        engine = ScrapingEngine(
            config=config,
            on_result=on_result,
            on_progress=on_progress,
            on_status=on_status,
            should_stop=should_stop,
        )

        await engine.run()

        job.status = "done"
        job.queue.put_nowait({"type": "done"})
    except Exception as exc:
        job.status = "error"
        job.error = str(exc)
        job.queue.put_nowait({"type": "error", "msg": str(exc)})


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------

@app.post("/scrape")
async def start_scrape(req: ScrapeRequest) -> dict[str, str]:
    job_id = str(uuid.uuid4())
    job = create_job(job_id)
    asyncio.create_task(run_job(job, req))
    return {"job_id": job_id}


@app.websocket("/ws/{job_id}")
async def websocket_stream(websocket: WebSocket, job_id: str) -> None:
    await websocket.accept()
    job = get_job(job_id)
    if job is None:
        await websocket.send_text(json.dumps({"type": "error", "msg": "Job not found"}))
        await websocket.close()
        return

    try:
        while True:
            try:
                event: Any = await asyncio.wait_for(job.queue.get(), timeout=30.0)
            except asyncio.TimeoutError:
                # send a keepalive ping
                await websocket.send_text(json.dumps({"type": "ping"}))
                continue

            await websocket.send_text(json.dumps(event))

            if event.get("type") in ("done", "error"):
                break
    except WebSocketDisconnect:
        pass
    finally:
        await websocket.close()


@app.post("/jobs/{job_id}/stop")
async def stop_job(job_id: str) -> dict[str, str]:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")
    job.stop_event.set()
    return {"status": "stopping"}


@app.get("/results/{job_id}")
async def get_results(job_id: str) -> dict:
    job = get_job(job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Job not found")

    # Pivot rows [field, value, url] into list-of-dicts grouped by url
    by_url: dict[str, dict] = {}
    for row in job.results:
        if len(row) >= 3:
            field_name, value, url = row[0], row[1], row[2]
            if url not in by_url:
                by_url[url] = {"_url": url}
            by_url[url][field_name] = value

    return {
        "job_id": job_id,
        "status": job.status,
        "error": job.error,
        "results": list(by_url.values()),
        "raw": job.results,
    }


# ---------------------------------------------------------------------------
# Profile routes
# ---------------------------------------------------------------------------

@app.get("/profiles")
async def api_list_profiles() -> dict:
    return {"profiles": list_profiles()}


@app.get("/profiles/{name}")
async def api_load_profile(name: str) -> dict:
    try:
        data = load_profile(name)
    except FileNotFoundError:
        raise HTTPException(status_code=404, detail="Profile not found")
    return data


@app.post("/profiles")
async def api_save_profile(payload: dict) -> dict:
    name = payload.get("name")
    if not name:
        raise HTTPException(status_code=400, detail="name is required")
    config_dict = {k: v for k, v in payload.items() if k != "name"}
    save_profile(name, config_dict)
    return {"saved": name}


@app.delete("/profiles/{name}")
async def api_delete_profile(name: str) -> dict:
    delete_profile(name)
    return {"deleted": name}
