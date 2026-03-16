"""Sensor events router — Module 16"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from fastapi import APIRouter, Depends, status
from pydantic import BaseModel

from app.core.auth import get_current_user
from app.core.database import get_db

router = APIRouter()


class SensorEventIn(BaseModel):
    room_id: uuid.UUID
    occupied: bool
    ts: datetime
    idempotency_key: Optional[str] = None


@router.post("/occupancy", status_code=status.HTTP_201_CREATED)
async def record_sensor_event(
    payload: SensorEventIn,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Record an occupancy sensor reading. Idempotent via idempotency_key."""
    from sqlalchemy import select
    from app.models import SensorEvent

    # Deduplication
    if payload.idempotency_key:
        result = await db.execute(
            select(SensorEvent).where(SensorEvent.idempotency_key == payload.idempotency_key)
        )
        if result.scalar_one_or_none():
            return {"status": "duplicate", "message": "Event already recorded."}

    event = SensorEvent(
        room_id=payload.room_id,
        occupied=payload.occupied,
        ts=payload.ts,
        idempotency_key=payload.idempotency_key,
    )
    db.add(event)
    await db.flush()

    # No-show correlation: if unoccupied after auto-release window, trigger auto-release
    if not payload.occupied:
        from app.worker.tasks import check_no_show_auto_release
        check_no_show_auto_release.delay(str(payload.room_id))

    return event
