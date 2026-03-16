"""
Room management router — Unit 6
Module 3: full CRUD + availability + timeline + instant + suggest + floor plan + calendar grid
"""
from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Optional

import structlog
from fastapi import APIRouter, Depends, HTTPException, Query, UploadFile, File, status
from pydantic import BaseModel

from app.core.auth import get_current_user, require_roles
from app.core.database import get_db

router = APIRouter()
logger = structlog.get_logger()


# ── Schemas ───────────────────────────────────────────────────────────────────

class RoomOut(BaseModel):
    id: uuid.UUID
    name: str
    floor: int
    floor_id: uuid.UUID
    capacity: int
    room_category: str
    status: str
    amenities: list
    description: Optional[str] = None
    photo_url: Optional[str] = None
    calendar_resource_id: Optional[str] = None
    svg_zone_id: Optional[str] = None

    model_config = {"from_attributes": True}


class RoomCreate(BaseModel):
    floor_id: uuid.UUID
    name: str
    room_number: Optional[str] = None
    capacity: int
    room_category: str = "standard"
    amenities: list[str] = []
    description: Optional[str] = None
    calendar_resource_id: Optional[str] = None


class RoomUpdate(BaseModel):
    name: Optional[str] = None
    capacity: Optional[int] = None
    room_category: Optional[str] = None
    amenities: Optional[list[str]] = None
    description: Optional[str] = None
    status: Optional[str] = None
    calendar_resource_id: Optional[str] = None
    svg_zone_id: Optional[str] = None


class AvailabilitySlot(BaseModel):
    room_id: uuid.UUID
    room_name: str
    available: bool
    blocked_by: Optional[str] = None


# ── Endpoints ─────────────────────────────────────────────────────────────────

@router.get("")
async def list_rooms(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    floor: Optional[int] = None,
    capacity_min: Optional[int] = None,
    category: Optional[str] = None,
    amenities: Optional[list[str]] = Query(None),
    q: Optional[str] = None,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """List rooms with optional filters. Full-text search via q param routes to OpenSearch."""
    from app.services.room import RoomService
    service = RoomService(db)
    total, rooms = await service.list_rooms(
        page=page, limit=limit,
        floor=floor, capacity_min=capacity_min,
        category=category, amenities=amenities, q=q,
    )
    return {"total": total, "page": page, "limit": limit, "data": rooms}


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_room(
    payload: RoomCreate,
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    """Create a new room. Admin only."""
    from app.services.room import RoomService
    from app.services.audit import AuditService
    service = RoomService(db)
    room = await service.create_room(payload.model_dump())
    await AuditService(db).log(actor_id=current_user.id, action="room.created",
                               entity_type="room", entity_id=room.id)
    return room


@router.get("/availability")
async def get_availability(
    room_id: Optional[uuid.UUID] = None,
    date: date = Query(...),
    start_time: datetime = Query(...),
    end_time: datetime = Query(...),
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Check room availability for a time slot."""
    from app.services.room import RoomService
    service = RoomService(db)
    return await service.check_availability(room_id=room_id, start=start_time, end=end_time)


@router.get("/instant")
async def get_instant_rooms(
    duration_minutes: int = Query(30, ge=5, le=480),
    floor: Optional[int] = None,
    capacity_min: Optional[int] = None,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Find available rooms for an instant (walk-in) booking right now."""
    from app.services.room import RoomService
    service = RoomService(db)
    return await service.get_instant_available_rooms(
        duration_minutes=duration_minutes, floor=floor, capacity_min=capacity_min
    )


@router.post("/suggest")
async def suggest_rooms(
    request: dict,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """AI-powered room suggestion via Groq API with PG fallback."""
    from app.services.room import RoomService
    service = RoomService(db)
    return await service.suggest_rooms(user_id=current_user.id, criteria=request)


@router.get("/{room_id}")
async def get_room(
    room_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.repositories.room import RoomRepository
    repo = RoomRepository(db)
    room = await repo.get_by_id(room_id)
    if not room or room.status == "decommissioned":
        raise HTTPException(status_code=404, detail="Room not found.")
    return room


@router.put("/{room_id}")
async def update_room(
    room_id: uuid.UUID,
    payload: RoomUpdate,
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    from app.repositories.room import RoomRepository
    from app.services.audit import AuditService
    repo = RoomRepository(db)
    room = await repo.get_by_id(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found.")
    updated = await repo.update(room, **payload.model_dump(exclude_none=True))
    await AuditService(db).log(actor_id=current_user.id, action="room.modified",
                               entity_type="room", entity_id=room_id,
                               changes=payload.model_dump(exclude_none=True))
    return updated


@router.delete("/{room_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_room(
    room_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    from app.repositories.room import RoomRepository
    from app.services.audit import AuditService
    repo = RoomRepository(db)
    room = await repo.get_by_id(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found.")
    await repo.soft_delete(room)
    await AuditService(db).log(actor_id=current_user.id, action="room.deactivated",
                               entity_type="room", entity_id=room_id)


@router.get("/{room_id}/timeline")
async def get_room_timeline(
    room_id: uuid.UUID,
    view: str = Query("day", regex="^(day|week)$"),
    date: Optional[date] = None,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Room booking timeline for day or week view."""
    from app.services.room import RoomService
    service = RoomService(db)
    return await service.get_timeline(room_id=room_id, view=view, ref_date=date)


@router.put("/{room_id}/external-mapping")
async def update_external_mapping(
    room_id: uuid.UUID,
    payload: dict,
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    from app.repositories.room import RoomRepository
    repo = RoomRepository(db)
    room = await repo.get_by_id(room_id)
    if not room:
        raise HTTPException(status_code=404, detail="Room not found.")
    return await repo.update(room, calendar_resource_id=payload.get("calendar_resource_id"))


@router.post("/{room_id}/report-issue", status_code=status.HTTP_201_CREATED)
async def report_room_issue(
    room_id: uuid.UUID,
    payload: dict,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Report a room equipment issue. Optionally creates a blackout."""
    from app.services.room import RoomService
    service = RoomService(db)
    return await service.report_issue(
        room_id=room_id,
        reporter_id=current_user.id,
        payload=payload,
    )


# ── Admin: Floor Plan Upload ──────────────────────────────────────────────────

@router.post("/admin/{room_id}/floor-plan")
async def upload_floor_plan(
    room_id: uuid.UUID,
    floor_plan: UploadFile = File(...),
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    """Upload an SVG floor plan file. URL stored in floors.floor_plan_url."""
    from app.services.room import RoomService
    service = RoomService(db)
    url = await service.upload_floor_plan(room_id=room_id, file=floor_plan)
    return {"floor_plan_url": url}
