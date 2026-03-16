"""Override & Escalation router — Unit 8 (Module 5)"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from app.core.auth import get_current_user, require_roles
from app.core.database import get_db

router = APIRouter()


class OverrideCreate(BaseModel):
    target_booking_id: uuid.UUID
    requested_start: str
    requested_end: str
    reason: Optional[str] = None


class OverrideRespond(BaseModel):
    action: str  # accept|reject|suggest_alternate
    alternate_start: Optional[str] = None
    alternate_end: Optional[str] = None
    message: Optional[str] = None


@router.get("")
async def list_overrides(
    direction: str = Query("incoming", regex="^(incoming|outgoing)$"),
    status_filter: Optional[str] = Query(None, alias="status"),
    page: int = 1,
    limit: int = 20,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.services.override import OverrideService
    service = OverrideService(db)
    return await service.list_overrides(
        user_id=current_user.id, direction=direction,
        status_filter=status_filter, page=page, limit=limit,
    )


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_override(
    payload: OverrideCreate,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.services.override import OverrideService
    service = OverrideService(db)
    return await service.create_override(requester=current_user, payload=payload)


@router.get("/{request_id}")
async def get_override(
    request_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.repositories.override import OverrideRepository
    repo = OverrideRepository(db)
    override = await repo.get_by_id(request_id)
    if not override:
        raise HTTPException(status_code=404, detail="Override request not found.")
    return override


@router.post("/{request_id}/respond")
async def respond_to_override(
    request_id: uuid.UUID,
    payload: OverrideRespond,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.services.override import OverrideService
    service = OverrideService(db)
    return await service.respond(request_id=request_id, responder=current_user, payload=payload)


@router.post("/{request_id}/escalate")
async def escalate_override(
    request_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.services.override import OverrideService
    service = OverrideService(db)
    return await service.escalate(request_id=request_id, actor=current_user)


@router.post("/{request_id}/approve")
async def approve_override(
    request_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin", "manager"])),
):
    from app.services.override import OverrideService
    service = OverrideService(db)
    return await service.approve(request_id=request_id, approver=current_user)


@router.post("/{request_id}/auto-reschedule")
async def auto_reschedule(
    request_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from app.services.override import OverrideService
    service = OverrideService(db)
    return await service.auto_reschedule(request_id=request_id)
