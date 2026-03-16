"""Celery application and all background tasks."""
from __future__ import annotations

from celery import Celery
from app.core.config import settings

celery_app = Celery(
    "booking_worker",
    broker=settings.celery_broker_url,
    backend=settings.celery_result_backend,
    include=["app.worker.tasks"],
)

celery_app.conf.update(
    task_serializer="json",
    accept_content=["json"],
    result_serializer="json",
    timezone="UTC",
    enable_utc=True,
    task_track_started=True,
    task_acks_late=True,
    worker_prefetch_multiplier=1,
    beat_schedule={
        "auto-release-no-show-bookings": {
            "task": "app.worker.tasks.auto_release_no_shows",
            "schedule": 60.0,  # Every 60 seconds
        },
        "sync-azure-users": {
            "task": "app.worker.tasks.sync_users_task",
            "schedule": 3600.0,  # Hourly
        },
        "escalate-overdue-overrides": {
            "task": "app.worker.tasks.auto_escalate_overrides",
            "schedule": 300.0,  # Every 5 minutes
        },
    },
)
