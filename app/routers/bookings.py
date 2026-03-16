"""
Bookings router — Unit 7
Module 4: create (single + recurrence), walkin, conflicts, checkin, cost, edit, cancel
"""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, model_validator

from app.core.auth import get_current_user
from app.core.database import get_db

router = APIRouter()
logger = structlog.get_logger()


# ── Schemas ───────────────────────────────────────────────────────────────────

class RecurrenceOptions(BaseModel):
    frequency: str  # daily|weekly|monthly
    interval: int = 1
    until: Optional[datetime] = None
    count: Optional[int] = None
    days: Optional[list[str]] = None


class BookingCreate(BaseModel):
    room_id: uuid.UUID
    title: str
    description: Optional[str] = None
    start_time: datetime
    end_time: datetime
    attendee_emails: list[str] = []
    meeting_type: Optional[str] = None
    importance: Optional[str] = None
    vc_platform: Optional[str] = None
    recurrence: Optional[RecurrenceOptions] = None

    @model_validator(mode="after")
    def validate_times(self):
        if self.end_time <= self.start_time:
            raise ValueError("end_time must be after start_time")
        return self


class BookingUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    meeting_type: Optional[str] = None


class WalkinCreate(BaseModel):
    room_id: uuid.UUID
    duration_minutes: int
    title: str = "Walk-in booking"


class ConflictCheck(BaseModel):
    room_id: uuid.UUID
    start_time: datetime
    end_time: datetime
    booking_id: Optional[uuid.UUID] = None  # Exclude from check on edit


class RecurrenceModify(BaseModel):
    scope: str  # this_only|this_and_future|all
    start_time: Optional[datetime] = None
    end_time: Optional[datetime] = None
    title: Optional[str] = None


# ── List / My Bookings ────────────────────────────────────────────────────────

@router.get("")
async def list_bookings(
    scope: str = Query("me", regex="^(me|all)$"),
    status: Optional[str] = None,
    room_id: Optional[uuid.UUID] = None,
    start_after: Optional[datetime] = None,
    start_before: Optional[datetime] = None,
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.services.booking import BookingService
    service = BookingService(db)
    return await service.list_bookings(
        user_id=current_user.id if scope == "me" else None,
        role=current_user.role.name if current_user.role else "employee",
        status_filter=status, room_id=room_id,
        start_after=start_after, start_before=start_before,
        page=page, limit=limit,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_booking(
    payload: BookingCreate,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Create a booking. Recurring → returns 202 Accepted with task_id (Celery)."""
    from app.services.booking import BookingService
    service = BookingService(db)
    return await service.create_booking(
        organizer_id=current_user.id,
        payload=payload,
    )


@router.post("/walkin", status_code=status.HTTP_201_CREATED)
async def walkin_booking(
    payload: WalkinCreate,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Instant walk-in booking — acquires Redis lock per room to prevent races."""
    from app.services.booking import BookingService
    service = BookingService(db)
    return await service.create_walkin(
        organizer_id=current_user.id,
        payload=payload,
    )


@router.post("/conflicts")
async def check_conflicts(
    payload: ConflictCheck,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Dry-run conflict check — no DB write. Returns conflicts + 3 alternative slots."""
    from app.services.booking import BookingService
    service = BookingService(db)
    return await service.check_conflicts(
        room_id=payload.room_id,
        start=payload.start_time,
        end=payload.end_time,
        exclude_booking_id=payload.booking_id,
    )


@router.get("/{booking_id}")
async def get_booking(
    booking_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.repositories.booking import BookingRepository
    repo = BookingRepository(db)
    booking = await repo.get_by_id(booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    # Owners or admin can view
    if str(booking.organizer_id) != str(current_user.id):
        if not current_user.role or current_user.role.name != "admin":
            raise HTTPException(status_code=403, detail="Access denied.")
    return booking


@router.patch("/{booking_id}")
async def update_booking(
    booking_id: uuid.UUID,
    payload: BookingUpdate,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.services.booking import BookingService
    from app.services.audit import AuditService
    service = BookingService(db)
    booking = await service.update_booking(
        booking_id=booking_id,
        user_id=current_user.id,
        role=current_user.role.name if current_user.role else "employee",
        payload=payload,
    )
    await AuditService(db).log(
        actor_id=current_user.id, action="booking.modified",
        entity_type="booking", entity_id=booking_id,
        changes=payload.model_dump(exclude_none=True),
    )
    return booking


@router.delete("/{booking_id}", status_code=status.HTTP_204_NO_CONTENT)
async def cancel_booking(
    booking_id: uuid.UUID,
    scope: str = Query("this_only", regex="^(this_only|this_and_future|all)$"),
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.services.booking import BookingService
    service = BookingService(db)
    await service.cancel_booking(
        booking_id=booking_id,
        user_id=current_user.id,
        role=current_user.role.name if current_user.role else "employee",
        scope=scope,
    )


@router.patch("/{booking_id}/recurrence", status_code=status.HTTP_202_ACCEPTED)
async def modify_recurrence(
    booking_id: uuid.UUID,
    payload: RecurrenceModify,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Modify recurring series — dispatched to Celery. Returns task_id."""
    from app.services.booking import BookingService
    service = BookingService(db)
    task_id = await service.queue_recurrence_modify(
        booking_id=booking_id,
        user_id=current_user.id,
        payload=payload,
    )
    return {"status": "accepted", "task_id": task_id, "message": "Recurrence update queued."}


@router.post("/{booking_id}/checkin")
async def checkin_booking(
    booking_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Check in to a booking. Enforces check-in window. Cancels auto-release timer."""
    from app.services.booking import BookingService
    service = BookingService(db)
    return await service.checkin(booking_id=booking_id, user_id=current_user.id)


@router.get("/{booking_id}/cost")
async def get_booking_cost(
    booking_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Retrieve cost estimate from cost_bands table."""
    from app.services.booking import BookingService
    service = BookingService(db)
    return await service.get_cost_estimate(booking_id=booking_id)


@router.post("/{booking_id}/resolve-conflict")
async def resolve_conflict_ai(
    booking_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """AI-powered conflict resolution — returns alternate time/room suggestions via Groq."""
    from app.services.booking import BookingService
    service = BookingService(db)
    return await service.suggest_conflict_resolution(booking_id=booking_id)


# ── Guest Management ──────────────────────────────────────────────────────────

@router.get("/{booking_id}/guests")
async def list_guests(
    booking_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.repositories.booking import BookingRepository
    from sqlalchemy import select
    from app.models import Guest
    repo = BookingRepository(db)
    booking = await repo.get_by_id(booking_id)
    if not booking:
        raise HTTPException(status_code=404, detail="Booking not found.")
    result = await db.execute(select(Guest).where(Guest.booking_id == booking_id))
    return result.scalars().all()


@router.post("/{booking_id}/guests", status_code=status.HTTP_201_CREATED)
async def add_guest(
    booking_id: uuid.UUID,
    payload: dict,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.models import Guest
    guest = Guest(
        booking_id=booking_id,
        name=payload["name"],
        email=payload["email"],
        company=payload.get("company"),
        nda_required=payload.get("nda_required", False),
    )
    db.add(guest)
    await db.flush()
    return guest


@router.delete("/{booking_id}/guests/{guest_id}", status_code=status.HTTP_204_NO_CONTENT)
async def remove_guest(
    booking_id: uuid.UUID,
    guest_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from app.models import Guest
    result = await db.execute(
        select(Guest).where(Guest.id == guest_id, Guest.booking_id == booking_id)
    )
    guest = result.scalar_one_or_none()
    if not guest:
        raise HTTPException(status_code=404, detail="Guest not found.")
    await db.delete(guest)
