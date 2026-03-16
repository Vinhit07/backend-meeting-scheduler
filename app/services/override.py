"""Override service — create, respond, escalate, approve, auto-reschedule."""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Optional

import structlog
from fastapi import HTTPException

logger = structlog.get_logger()


class OverrideService:
    def __init__(self, session) -> None:
        self.session = session

    async def list_overrides(self, user_id, direction, status_filter, page, limit):
        from sqlalchemy import select
        from app.models import OverrideRequest

        query = select(OverrideRequest)
        if direction == "incoming":
            # Overrides targeting bookings the user owns
            from app.models import Booking
            query = query.join(Booking, OverrideRequest.target_booking_id == Booking.id).where(Booking.organizer_id == user_id)
        else:
            query = query.where(OverrideRequest.requester_id == user_id)
        if status_filter:
            query = query.where(OverrideRequest.status == status_filter)
        result = await self.session.execute(query.offset((page - 1) * limit).limit(limit))
        items = result.scalars().all()
        return {"total": len(items), "page": page, "limit": limit, "data": items}

    async def create_override(self, requester, payload) -> object:
        from sqlalchemy import select
        from app.models import OverrideRequest, Booking, BookingPolicy
        from dateutil.parser import parse

        target_result = await self.session.execute(select(Booking).where(Booking.id == payload.target_booking_id))
        target = target_result.scalar_one_or_none()
        if not target:
            raise HTTPException(status_code=404, detail="Target booking not found.")
        if str(target.organizer_id) == str(requester.id):
            raise HTTPException(status_code=422, detail="Cannot override your own booking.")

        # Resolve SLA deadline from escalation config
        policy_r = await self.session.execute(select(BookingPolicy).limit(1))
        policy = policy_r.scalar_one_or_none()

        sla_minutes = 60  # default
        override = OverrideRequest(
            requester_id=requester.id,
            target_booking_id=payload.target_booking_id,
            requested_start=parse(payload.requested_start),
            requested_end=parse(payload.requested_end),
            reason=payload.reason,
            status="pending",
            escalated_to=[],
            escalation_level=0,
            sla_deadline=datetime.now(timezone.utc).replace(
                minute=datetime.now(timezone.utc).minute,
            ),
            original_organizer_hierarchy_level=target.organizer.role.hierarchy_level if hasattr(target, 'organizer') and target.organizer and target.organizer.role else 0,
        )
        self.session.add(override)
        await self.session.flush()

        # Notify target booking organizer via WebSocket
        from app.routers.websocket import publish_event
        await publish_event(str(target.organizer_id), "override.received", {
            "override_id": str(override.id),
            "requester": requester.display_name,
        })

        return override

    async def respond(self, request_id, responder, payload) -> object:
        from sqlalchemy import select
        from app.models import OverrideRequest, Booking

        result = await self.session.execute(select(OverrideRequest).where(OverrideRequest.id == request_id))
        override = result.scalar_one_or_none()
        if not override:
            raise HTTPException(status_code=404, detail="Override not found.")

        if payload.action == "accept":
            override.status = "accepted"
            override.resolved_at = datetime.now(timezone.utc)
            # Reschedule target booking
            target_r = await self.session.execute(select(Booking).where(Booking.id == override.target_booking_id))
            target = target_r.scalar_one_or_none()
            if target:
                target.status = "cancelled"
                self.session.add(target)
        elif payload.action == "reject":
            override.status = "rejected"
            override.resolved_at = datetime.now(timezone.utc)
        elif payload.action == "suggest_alternate":
            override.status = "countered"

        self.session.add(override)
        await self.session.flush()

        # Notify requester
        from app.routers.websocket import publish_event
        await publish_event(str(override.requester_id), "override.response_received", {
            "override_id": str(override.id),
            "action": payload.action,
        })

        return override

    async def escalate(self, request_id, actor) -> object:
        from sqlalchemy import select
        from app.models import OverrideRequest, EscalationConfig

        result = await self.session.execute(select(OverrideRequest).where(OverrideRequest.id == request_id))
        override = result.scalar_one_or_none()
        if not override:
            raise HTTPException(status_code=404, detail="Override not found.")

        config_r = await self.session.execute(select(EscalationConfig))
        config = config_r.scalar_one_or_none()
        levels = config.levels if config else []
        max_level = len(levels) - 1 if levels else 0

        if override.escalation_level >= max_level:
            # Auto-resolve in favor of requester
            override.status = "auto_approved"
            override.resolved_at = datetime.now(timezone.utc)
        else:
            override.escalation_level += 1
            override.status = "escalated"

        self.session.add(override)
        await self.session.flush()
        return override

    async def approve(self, request_id, approver) -> object:
        from sqlalchemy import select
        from app.models import OverrideRequest

        result = await self.session.execute(select(OverrideRequest).where(OverrideRequest.id == request_id))
        override = result.scalar_one_or_none()
        if not override:
            raise HTTPException(status_code=404, detail="Override not found.")
        override.status = "approved"
        override.resolved_at = datetime.now(timezone.utc)
        self.session.add(override)
        await self.session.flush()
        return override

    async def auto_reschedule(self, request_id) -> dict:
        """Groq AI suggests a reschedule time for the displaced booking."""
        from sqlalchemy import select
        from app.models import OverrideRequest, Booking
        from app.core.config import settings

        result = await self.session.execute(select(OverrideRequest).where(OverrideRequest.id == request_id))
        override = result.scalar_one_or_none()
        if not override:
            raise HTTPException(status_code=404, detail="Override not found.")

        target_r = await self.session.execute(select(Booking).where(Booking.id == override.target_booking_id))
        target = target_r.scalar_one_or_none()

        try:
            from groq import AsyncGroq
            client = AsyncGroq(api_key=settings.groq_api_key)
            prompt = (
                f"A booking '{target.title}' was displaced. "
                f"Original time: {target.start_time} to {target.end_time}. "
                "Suggest 3 alternative times within the next 5 business days."
            )
            completion = await client.chat.completions.create(
                model=settings.groq_model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=300,
            )
            return {"suggestions": completion.choices[0].message.content}
        except Exception:
            from datetime import timedelta
            duration = target.end_time - target.start_time
            now = datetime.now(timezone.utc)
            return {
                "suggestions": [
                    {"start": (now + timedelta(days=i+1)).isoformat(),
                     "end": (now + timedelta(days=i+1) + duration).isoformat()}
                    for i in range(3)
                ]
            }
