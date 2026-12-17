"""Celery wiring. Beat fires `dispatch` every minute; it queues only the jobs that are due."""
from __future__ import annotations

import logging
import os

from celery import Celery
from celery.signals import after_setup_logger

from . import pipeline
from .db import get_db

app = Celery("ipo", broker=os.environ.get("REDIS_URL", "redis://redis:6379/0"))
app.conf.update(timezone="Asia/Kolkata", task_ignore_result=True, worker_prefetch_multiplier=1, task_default_queue="fast",
                broker_connection_retry_on_startup=True, task_time_limit=1800, worker_hijack_root_logger=False,
                beat_schedule={"dispatch": {"task": "ipo.dispatch", "schedule": 60.0, "options": {"expires": 50}}})


@after_setup_logger.connect
def quiet(**_):
    for name in ("httpx", "httpx2"):        # one line per request is noise
        logging.getLogger(name).setLevel(logging.WARNING)


@app.task(name="ipo.run")
def run(job: str):
    db = get_db()
    result = pipeline.run_job(db, job)
    if job == "watch":                          # act on fresh numbers at once
        pipeline.run_job(db, "demand_alerts")
    if job in ("watch", "demand_alerts", "discover"):       # decisions made or dates changed: update the standby warnings
        pipeline.run_job(db, "safety_net")
    if job in ("research", "videos"):
        pipeline.run_job(db, "research_alerts")
    return result


def enqueue(job: str) -> None:
    run.apply_async((job,), queue=pipeline.JOBS[job][1], expires=300)


@app.task(name="ipo.dispatch")
def dispatch():
    db = get_db()
    due = pipeline.due_jobs(db)
    pipeline.heartbeat(db)
    running = {r["_id"] for r in db.runs.find({"running": {"$ne": None}}, {"_id": 1})}
    for job in due:
        if job not in running:
            enqueue(job)
