"""Booking service — create, walkin, checkin, cancel, cost, conflict."""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone
from typing import Optional

import structlog
from fastapi import HTTPException

from app.core.redis import LockHelper, LockAcquisitionError

logger = structlog.get_logger()


class BookingService:
    def __init__(self, session) -> None:
        self.session = session

    async def list_bookings(self, user_id, role, status_filter, room_id, start_after, start_before, page, limit):
        from sqlalchemy import select
        from app.models import Booking
        query = select(Booking)
        if user_id:
            query = query.where(Booking.organizer_id == user_id)
        if status_filter:
            query = query.where(Booking.status == status_filter)
        if room_id:
            query = query.where(Booking.room_id == room_id)
        if start_after:
            query = query.where(Booking.start_time >= start_after)
        if start_before:
            query = query.where(Booking.start_time <= start_before)
        result = await self.session.execute(query.order_by(Booking.start_time).offset((page-1)*limit).limit(limit))
        items = result.scalars().all()
        return {"total": len(items), "page": page, "limit": limit, "data": items}

    async def create_booking(self, organizer_id: uuid.UUID, payload) -> dict:
        """Create single booking or dispatch recurring to Celery (202)."""
        from app.models import Booking, RecurrenceGroup
        from app.services.room import RoomService

        # Conflict check via availability engine
        avail = await RoomService(self.session).check_availability(
            room_id=payload.room_id, start=payload.start_time, end=payload.end_time
        )
        if avail and not avail[0]["available"]:
            raise HTTPException(status_code=409, detail="Room is not available for the requested time slot.")

        if payload.recurrence:
            # Dispatch to Celery asynchronously
            from app.worker.tasks import create_recurring_bookings
            task = create_recurring_bookings.delay(
                organizer_id=str(organizer_id),
                room_id=str(payload.room_id),
                title=payload.title,
                description=payload.description,
                start_time=payload.start_time.isoformat(),
                end_time=payload.end_time.isoformat(),
                recurrence=payload.recurrence.model_dump(),
            )
            return {"status": "accepted", "task_id": task.id, "message": "Recurring bookings are being created."}

        # Single booking
        import json
        booking = Booking(
            room_id=payload.room_id,
            organizer_id=organizer_id,
            title=payload.title,
            description=payload.description,
            start_time=payload.start_time,
            end_time=payload.end_time,
            meeting_type=payload.meeting_type,
            importance=payload.importance,
            vc_platform=payload.vc_platform,
            attendee_count=len(payload.attendee_emails),
            status="confirmed",
        )
        self.session.add(booking)
        await self.session.flush()
        await self.session.refresh(booking)

        # Notify participants via WebSocket
        from app.routers.websocket import publish_event
        for email in payload.attendee_emails:
            # Non-blocking — best effort
            pass

        logger.info("booking.created", booking_id=str(booking.id), room_id=str(payload.room_id))
        return booking

    async def create_walkin(self, organizer_id: uuid.UUID, payload) -> dict:
        """Walk-in booking with per-room Redis lock to prevent double-booking."""
        from app.core.redis import get_redis_client, LockHelper, LockAcquisitionError
        from app.models import Booking
        from datetime import timezone

        redis = await get_redis_client()
        lock_helper = LockHelper(redis)
        now = datetime.now(timezone.utc)
        end = now + timedelta(minutes=payload.duration_minutes)

        try:
            async with lock_helper.acquire(f"room_lock:{payload.room_id}", ttl_ms=8000):
                # Verify still available inside the lock
                from app.services.room import RoomService
                avail = await RoomService(self.session).check_availability(
                    room_id=payload.room_id, start=now, end=end
                )
                if avail and not avail[0]["available"]:
                    raise HTTPException(status_code=409, detail="Room was just taken. Please try another.")

                booking = Booking(
                    room_id=payload.room_id,
                    organizer_id=organizer_id,
                    title=payload.title,
                    start_time=now,
                    end_time=end,
                    status="confirmed",
                    attendee_count=1,
                )
                self.session.add(booking)
                await self.session.flush()
                await self.session.refresh(booking)

                logger.info("walkin.created", booking_id=str(booking.id))
                return booking
        except LockAcquisitionError:
            raise HTTPException(
                status_code=409,
                detail="Room is being booked by someone else. Please try again in a moment.",
            )

    async def check_conflicts(self, room_id, start, end, exclude_booking_id=None) -> dict:
        from sqlalchemy import select, and_
        from app.models import Booking

        query = select(Booking).where(and_(
            Booking.room_id == room_id,
            Booking.status == "confirmed",
            Booking.start_time < end,
            Booking.end_time > start,
        ))
        if exclude_booking_id:
            query = query.where(Booking.id != exclude_booking_id)

        result = await self.session.execute(query)
        conflicts = result.scalars().all()

        # Return 3 alternative slots
        alternatives = []
        if conflicts:
            latest_end = max(b.end_time for b in conflicts)
            duration = end - start
            for i in range(3):
                alt_start = latest_end + timedelta(minutes=15 * i if i > 0 else 0)
                alternatives.append({
                    "start": alt_start.isoformat(),
                    "end": (alt_start + duration).isoformat(),
                })

        return {
            "has_conflicts": bool(conflicts),
            "conflicts": [{"booking_id": str(b.id), "title": b.title} for b in conflicts],
            "alternatives": alternatives,
        }

    async def update_booking(self, booking_id, user_id, role, payload) -> object:
        from sqlalchemy import select
        from app.models import Booking

        result = await self.session.execute(select(Booking).where(Booking.id == booking_id))
        booking = result.scalar_one_or_none()
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if str(booking.organizer_id) != str(user_id) and role != "admin":
            raise HTTPException(status_code=403, detail="Not allowed to modify this booking.")

        for k, v in payload.model_dump(exclude_none=True).items():
            setattr(booking, k, v)
        self.session.add(booking)
        await self.session.flush()
        return booking

    async def cancel_booking(self, booking_id, user_id, role, scope="this_only"):
        from sqlalchemy import select
        from app.models import Booking

        result = await self.session.execute(select(Booking).where(Booking.id == booking_id))
        booking = result.scalar_one_or_none()
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if str(booking.organizer_id) != str(user_id) and role != "admin":
            raise HTTPException(status_code=403, detail="Not allowed to cancel this booking.")

        if scope == "this_only" or not booking.recurrence_group_id:
            booking.status = "cancelled"
            self.session.add(booking)
        elif scope in ("this_and_future", "all"):
            from app.worker.tasks import cancel_recurrence_series
            cancel_recurrence_series.delay(
                recurrence_group_id=str(booking.recurrence_group_id),
                from_booking_id=str(booking_id),
                scope=scope,
            )

    async def checkin(self, booking_id: uuid.UUID, user_id: uuid.UUID) -> dict:
        from sqlalchemy import select
        from app.models import Booking, BookingPolicy
        from datetime import timezone

        result = await self.session.execute(select(Booking).where(Booking.id == booking_id))
        booking = result.scalar_one_or_none()
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found.")
        if str(booking.organizer_id) != str(user_id):
            raise HTTPException(status_code=403, detail="Only the organizer can check in.")

        # Get policy
        policy_r = await self.session.execute(select(BookingPolicy).limit(1))
        policy = policy_r.scalar_one_or_none()
        checkin_window = (policy.checkin_window_minutes if policy else 15)

        now = datetime.now(timezone.utc)
        window_open = booking.start_time - timedelta(minutes=checkin_window)

        if now < window_open:
            raise HTTPException(status_code=422, detail=f"Check-in opens {checkin_window} minutes before start.")
        if now > booking.end_time:
            raise HTTPException(status_code=422, detail="Booking has already ended.")

        booking.checked_in_at = now
        self.session.add(booking)

        # Cancel any pending auto-release Celery tasks for this booking
        from app.worker.tasks import cancel_auto_release_task
        cancel_auto_release_task.delay(str(booking_id))

        return {"booking_id": str(booking_id), "checked_in_at": now.isoformat()}

    async def get_cost_estimate(self, booking_id: uuid.UUID) -> dict:
        from sqlalchemy import select
        from app.models import Booking, CostBand, User

        result = await self.session.execute(select(Booking).where(Booking.id == booking_id))
        booking = result.scalar_one_or_none()
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found.")

        organizer_r = await self.session.execute(select(User).where(User.id == booking.organizer_id))
        organizer = organizer_r.scalar_one_or_none()
        if not organizer or not organizer.role_id:
            return {"cost": 0.0, "currency": "USD"}

        band_r = await self.session.execute(
            select(CostBand).where(CostBand.role_id == organizer.role_id)
        )
        band = band_r.scalar_one_or_none()
        if not band:
            return {"cost": 0.0, "currency": "USD"}

        duration_hours = (booking.end_time - booking.start_time).total_seconds() / 3600
        cost = float(band.cost_per_hour) * duration_hours
        return {"cost": round(cost, 2), "currency": "USD", "rate_per_hour": float(band.cost_per_hour)}

    async def suggest_conflict_resolution(self, booking_id: uuid.UUID) -> dict:
        """Groq AI suggests alternative time slots for a conflicted booking."""
        from sqlalchemy import select
        from app.models import Booking
        from app.core.config import settings

        result = await self.session.execute(select(Booking).where(Booking.id == booking_id))
        booking = result.scalar_one_or_none()
        if not booking:
            raise HTTPException(status_code=404, detail="Booking not found.")

        try:
            from groq import AsyncGroq
            client = AsyncGroq(api_key=settings.groq_api_key)
            prompt = (
                f"A meeting '{booking.title}' from {booking.start_time} to {booking.end_time} has a conflict. "
                "Suggest 3 alternative time slots within the same week that might work for attendees."
            )
            completion = await client.chat.completions.create(
                model=settings.groq_model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=300,
            )
            return {"suggestions": completion.choices[0].message.content}
        except Exception:
            duration = booking.end_time - booking.start_time
            now = datetime.now(timezone.utc)
            return {
                "suggestions": [
                    {"start": (now + timedelta(hours=i * 2 + 1)).isoformat(),
                     "end": (now + timedelta(hours=i * 2 + 1) + duration).isoformat()}
                    for i in range(3)
                ]
            }

    async def queue_recurrence_modify(self, booking_id, user_id, payload) -> str:
        from app.worker.tasks import modify_recurrence_series
        task = modify_recurrence_series.delay(
            booking_id=str(booking_id),
            user_id=str(user_id),
            scope=payload.scope,
            changes=payload.model_dump(exclude_none=True),
        )
        return task.id
