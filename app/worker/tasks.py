"""Celery tasks — all background jobs."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import structlog

from app.worker.celery_app import celery_app

logger = structlog.get_logger()


# ─────────────────────────────────────────────────────────────────────────────
# Recurring Bookings
# ─────────────────────────────────────────────────────────────────────────────

@celery_app.task(bind=True, max_retries=3, name="app.worker.tasks.create_recurring_bookings")
def create_recurring_bookings(
    self,
    organizer_id: str,
    room_id: str,
    title: str,
    description: Optional[str],
    start_time: str,
    end_time: str,
    recurrence: dict,
) -> dict:
    """Create all occurrences of a recurring booking series.
    Uses synchronous DB session (Celery is sync by default).
    Partial failures update recurrence_groups.cancellation_status.
    """
    import asyncio
    from dateutil.rrule import rrulestr
    from dateutil.parser import parse as parse_dt
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.core.config import settings
    from app.models import Booking, RecurrenceGroup

    engine = create_engine(settings.database_url_sync)

    with Session(engine) as session:
        start = parse_dt(start_time)
        end = parse_dt(end_time)
        duration = end - start

        # Build RRULE string from dict
        freq_map = {"daily": "DAILY", "weekly": "WEEKLY", "monthly": "MONTHLY"}
        freq = freq_map.get(recurrence.get("frequency", "weekly"), "WEEKLY")
        rrule_str = f"RRULE:FREQ={freq};INTERVAL={recurrence.get('interval', 1)}"
        if recurrence.get("count"):
            rrule_str += f";COUNT={recurrence['count']}"
        elif recurrence.get("until"):
            until = parse_dt(recurrence["until"]).strftime("%Y%m%dT%H%M%SZ")
            rrule_str += f";UNTIL={until}"

        # Create parent recurrence group
        group = RecurrenceGroup(
            recurrence_rule=rrule_str,
            frequency=recurrence.get("frequency"),
            interval=recurrence.get("interval", 1),
            cancellation_status="none",
        )
        session.add(group)
        session.flush()

        dates = rrulestr(rrule_str, dtstart=start)
        created = 0
        failed = 0

        for occurrence_start in list(dates)[:52]:  # Max 52 per policy
            occurrence_end = occurrence_start + duration
            b = Booking(
                room_id=uuid.UUID(room_id),
                organizer_id=uuid.UUID(organizer_id),
                recurrence_group_id=group.id,
                title=title,
                description=description,
                start_time=occurrence_start,
                end_time=occurrence_end,
                status="confirmed",
                attendee_count=0,
            )
            try:
                session.add(b)
                session.flush()
                created += 1
            except Exception as exc:
                logger.warning(
                    "recurring_booking.occurrence_failed",
                    start=str(occurrence_start),
                    error=str(exc),
                )
                session.rollback()
                failed += 1
                if failed > 3:
                    group.cancellation_status = "partial"
                    session.add(group)

        group.total_count = created
        session.add(group)
        session.commit()

    logger.info("recurring_bookings.done", created=created, failed=failed, group_id=str(group.id))
    return {"created": created, "failed": failed, "group_id": str(group.id)}


@celery_app.task(name="app.worker.tasks.cancel_recurrence_series")
def cancel_recurrence_series(recurrence_group_id: str, from_booking_id: str, scope: str) -> dict:
    """Cancel bookings in a series. Scope: all | this_and_future."""
    from sqlalchemy import create_engine, select, update
    from sqlalchemy.orm import Session
    from app.core.config import settings
    from app.models import Booking, RecurrenceGroup

    engine = create_engine(settings.database_url_sync)
    with Session(engine) as session:
        base = session.execute(select(Booking).where(Booking.id == uuid.UUID(from_booking_id))).scalar_one_or_none()
        if not base:
            return {"cancelled": 0}

        query = session.query(Booking).filter(
            Booking.recurrence_group_id == uuid.UUID(recurrence_group_id),
            Booking.status == "confirmed",
        )
        if scope == "this_and_future":
            query = query.filter(Booking.start_time >= base.start_time)

        count = query.update({"status": "cancelled"})
        session.commit()

        # Update cancellation_status on the group
        group = session.get(RecurrenceGroup, uuid.UUID(recurrence_group_id))
        if group:
            group.cancellation_status = "complete" if scope == "all" else "partial"
            group.last_cancelled_at = datetime.now(timezone.utc)
            session.add(group)
            session.commit()

    return {"cancelled": count}


@celery_app.task(name="app.worker.tasks.modify_recurrence_series")
def modify_recurrence_series(booking_id: str, user_id: str, scope: str, changes: dict) -> dict:
    """Modify a recurring series — scope: this_only | this_and_future | all."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session
    from app.core.config import settings
    from app.models import Booking

    engine = create_engine(settings.database_url_sync)
    with Session(engine) as session:
        base = session.execute(select(Booking).where(Booking.id == uuid.UUID(booking_id))).scalar_one_or_none()
        if not base:
            return {"updated": 0}

        query = session.query(Booking).filter(
            Booking.recurrence_group_id == base.recurrence_group_id,
            Booking.status == "confirmed",
        )
        if scope == "this_only":
            query = query.filter(Booking.id == base.id)
        elif scope == "this_and_future":
            query = query.filter(Booking.start_time >= base.start_time)

        updates = {k: v for k, v in changes.items() if k not in ("scope",) and v is not None}
        count = query.update(updates)
        session.commit()

    return {"updated": count}


# ─────────────────────────────────────────────────────────────────────────────
# Auto-release / No-show
# ─────────────────────────────────────────────────────────────────────────────

@celery_app.task(name="app.worker.tasks.auto_release_no_shows")
def auto_release_no_shows() -> dict:
    """Beat task: cancel bookings that weren't checked into past the auto-release window."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session
    from app.core.config import settings
    from app.models import Booking, BookingPolicy

    engine = create_engine(settings.database_url_sync)
    released = 0
    with Session(engine) as session:
        policy = session.execute(select(BookingPolicy).limit(1)).scalar_one_or_none()
        auto_release_min = policy.auto_release_minutes if policy else 15

        cutoff = datetime.now(timezone.utc) - timedelta(minutes=auto_release_min)
        bookings = session.query(Booking).filter(
            Booking.status == "confirmed",
            Booking.checked_in_at.is_(None),
            Booking.start_time <= cutoff,
        ).all()

        for b in bookings:
            b.status = "cancelled"
            b.auto_released_at = datetime.now(timezone.utc)
            released += 1

        session.commit()

    logger.info("auto_release.done", released=released)
    return {"released": released}


@celery_app.task(name="app.worker.tasks.cancel_auto_release_task")
def cancel_auto_release_task(booking_id: str) -> None:
    """Cancel the pending auto-release for a booking after check-in."""
    # With Celery Beat the auto_release_no_shows sweep handles this automatically —
    # once checked_in_at is set the sweep won't touch the booking.
    logger.info("auto_release.cancelled", booking_id=booking_id)


@celery_app.task(name="app.worker.tasks.check_no_show_auto_release")
def check_no_show_auto_release(room_id: str) -> None:
    """Triggered by sensor: if sensor reports unoccupied, check for un-checked-in booking."""
    # Implementation reads current confirmed bookings for the room and
    # marks them for auto-release if within the window
    auto_release_no_shows.delay()


# ─────────────────────────────────────────────────────────────────────────────
# User Sync
# ─────────────────────────────────────────────────────────────────────────────

@celery_app.task(bind=True, max_retries=3, name="app.worker.tasks.sync_users_task")
def sync_users_task(self) -> dict:
    """Periodic task: incremental Azure AD user sync."""
    import asyncio

    async def _sync():
        from app.services.graph import GraphService
        service = GraphService()
        count = await service.sync_users()
        return {"synced": count}

    return asyncio.run(_sync())


# ─────────────────────────────────────────────────────────────────────────────
# Override Escalation
# ─────────────────────────────────────────────────────────────────────────────

@celery_app.task(name="app.worker.tasks.auto_escalate_overrides")
def auto_escalate_overrides() -> dict:
    """Beat task: auto-escalate override requests past SLA deadline."""
    from sqlalchemy import create_engine, select
    from sqlalchemy.orm import Session
    from app.core.config import settings
    from app.models import OverrideRequest, EscalationConfig

    engine = create_engine(settings.database_url_sync)
    escalated = 0

    with Session(engine) as session:
        config = session.execute(select(EscalationConfig)).scalar_one_or_none()
        max_levels = len(config.levels) - 1 if config and config.levels else 0

        overdue = session.query(OverrideRequest).filter(
            OverrideRequest.status.in_(["pending", "escalated"]),
            OverrideRequest.sla_deadline <= datetime.now(timezone.utc),
        ).all()

        for override in overdue:
            if override.escalation_level >= max_levels:
                override.status = "auto_approved"
                override.resolved_at = datetime.now(timezone.utc)
            else:
                override.escalation_level += 1
                override.status = "escalated"
            escalated += 1

        session.commit()

    logger.info("auto_escalate.done", escalated=escalated)
    return {"escalated": escalated}


# ─────────────────────────────────────────────────────────────────────────────
# Analytics Export
# ─────────────────────────────────────────────────────────────────────────────

@celery_app.task(name="app.worker.tasks.run_analytics_export")
def run_analytics_export(job_id: str) -> dict:
    """Generate analytics export file and update export_jobs table."""
    from sqlalchemy import create_engine
    from sqlalchemy.orm import Session
    from app.core.config import settings
    from app.models import ExportJob
    from datetime import timezone, timedelta
    import os

    engine = create_engine(settings.database_url_sync)
    with Session(engine) as session:
        job = session.get(ExportJob, uuid.UUID(job_id))
        if not job:
            return {"error": "Job not found"}
        job.status = "processing"
        session.commit()

        try:
            # Simple CSV placeholder — expand with actual analytics queries
            filename = f"export_{job_id}.csv"
            file_path = os.path.join(settings.floor_plan_upload_dir, filename)
            os.makedirs(os.path.dirname(file_path), exist_ok=True)
            with open(file_path, "w") as f:
                f.write("id,type,created_at\n")
            job.status = "ready"
            job.download_url = f"/uploads/exports/{filename}"
            job.expires_at = datetime.now(timezone.utc) + timedelta(hours=24)
        except Exception as exc:
            job.status = "failed"
            logger.error("analytics_export.failed", job_id=job_id, error=str(exc))

        session.commit()
    return {"job_id": job_id, "status": job.status}
