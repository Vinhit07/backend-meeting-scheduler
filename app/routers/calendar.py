"""Calendar router — bulk grid endpoint + calendar sync + VC link"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query
from app.core.auth import get_current_user
from app.core.database import get_db

router = APIRouter()


@router.get("/grid")
async def get_calendar_grid(
    ref_date: date = Query(..., alias="date"),
    view: str = Query("week", regex="^(day|week|month)$"),
    floor: Optional[int] = None,
    capacity_min: Optional[int] = None,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Bulk timeline for all rooms — avoids N+1 queries on the calendar page."""
    from app.services.room import RoomService
    service = RoomService(db)
    return await service.get_calendar_grid(ref_date=ref_date, view=view, floor=floor)


@router.post("/sync/{booking_id}")
async def sync_booking_calendar(
    booking_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Sync a booking with Outlook calendar via Graph API."""
    from app.repositories.booking import BookingRepository
    from app.services.graph import GraphService
    repo = BookingRepository(db)
    booking = await repo.get_by_id(booking_id)
    if not booking:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Booking not found.")
    graph = GraphService()
    event_id = await graph.create_calendar_event(
        room_email=booking.room.calendar_resource_id or "",
        booking=booking,
    )
    if event_id:
        await repo.update(booking, outlook_event_id=event_id)
    return {"outlook_event_id": event_id, "synced": event_id is not None}


@router.post("/vc-link")
async def create_vc_link(
    payload: dict,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Create a Teams or Zoom meeting link for a booking."""
    from app.services.graph import GraphService
    graph = GraphService()
    result = await graph.create_teams_meeting(organizer_email=current_user.email)
    return result
