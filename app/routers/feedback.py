"""Feedback router — Module 10"""
from __future__ import annotations

import uuid
from datetime import datetime, timedelta, timezone

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel
from typing import Optional

from app.core.auth import get_current_user
from app.core.database import get_db

router = APIRouter()


class FeedbackCreate(BaseModel):
    booking_id: uuid.UUID
    room_rating: Optional[int] = None
    equipment_rating: Optional[int] = None
    comments: Optional[str] = None


@router.post("", status_code=status.HTTP_201_CREATED)
async def submit_feedback(
    payload: FeedbackCreate,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Submit post-meeting feedback. Valid within 24 hours of meeting end."""
    from sqlalchemy import select
    from app.models import Booking, BookingParticipant, MeetingFeedback

    # Check booking exists
    result = await db.execute(select(Booking).where(Booking.id == payload.booking_id))
    booking = result.scalar_one_or_none()
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")

    # Enforce 24h window
    if datetime.now(timezone.utc) > booking.end_time + timedelta(hours=24):
        raise HTTPException(status_code=422, detail="Feedback window has closed (24 hours after meeting end).")

    # Verify user was a participant or organizer
    is_organizer = str(booking.organizer_id) == str(current_user.id)
    if not is_organizer:
        p_result = await db.execute(
            select(BookingParticipant)
            .where(BookingParticipant.booking_id == payload.booking_id)
            .where(BookingParticipant.user_id == current_user.id)
        )
        if not p_result.scalar_one_or_none():
            raise HTTPException(status_code=403, detail="Only booking participants can submit feedback.")

    feedback = MeetingFeedback(
        booking_id=payload.booking_id,
        reviewer_id=current_user.id,
        room_rating=payload.room_rating,
        equipment_rating=payload.equipment_rating,
        comments=payload.comments,
    )
    db.add(feedback)
    await db.flush()
    return feedback


@router.get("")
async def list_feedback(
    room_id: Optional[uuid.UUID] = None,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from app.models import MeetingFeedback, Booking
    if current_user.role and current_user.role.name in ("admin", "manager"):
        query = select(MeetingFeedback)
        if room_id:
            query = query.join(Booking).where(Booking.room_id == room_id)
        result = await db.execute(query)
        return result.scalars().all()
    raise HTTPException(status_code=403, detail="Not authorized to view all feedback.")
