"""Notifications router — Unit 9 (Module 6)"""
from __future__ import annotations

import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from app.core.auth import get_current_user
from app.core.database import get_db

router = APIRouter()


class PreferencePatch(BaseModel):
    event_type: str
    in_app: bool
    email: bool


@router.get("")
async def list_notifications(
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=100),
    unread_only: bool = False,
    type_filter: Optional[str] = Query(None, alias="type"),
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from app.models import Notification
    query = select(Notification).where(Notification.recipient_user_id == current_user.id)
    if unread_only:
        query = query.where(Notification.read == False)
    if type_filter:
        query = query.where(Notification.type == type_filter)
    query = query.order_by(Notification.created_at.desc())
    result = await db.execute(query.offset((page - 1) * limit).limit(limit))
    items = result.scalars().all()
    return {"total": len(items), "page": page, "limit": limit, "data": items}


@router.get("/unread-count")
async def get_unread_count(
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """HTTP fallback for unread badge count (WebSocket delivers live updates)."""
    from sqlalchemy import select, func
    from app.models import Notification
    result = await db.execute(
        select(func.count())
        .where(Notification.recipient_user_id == current_user.id)
        .where(Notification.read == False)
    )
    return {"unread_count": result.scalar_one()}


@router.patch("/{notification_id}/read")
async def mark_read(
    notification_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from app.models import Notification
    result = await db.execute(
        select(Notification).where(Notification.id == notification_id)
    )
    n = result.scalar_one_or_none()
    if not n:
        raise HTTPException(status_code=404, detail="Notification not found.")
    if str(n.recipient_user_id) != str(current_user.id):
        raise HTTPException(status_code=403, detail="Not your notification.")
    n.read = True
    db.add(n)
    return {"id": str(n.id), "read": True}


@router.post("/read-all")
async def mark_all_read(
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import update
    from app.models import Notification
    result = await db.execute(
        update(Notification)
        .where(Notification.recipient_user_id == current_user.id)
        .where(Notification.read == False)
        .values(read=True)
    )
    return {"updated_count": result.rowcount}


@router.get("/preferences")
async def get_preferences(
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from app.models import NotificationPreference
    result = await db.execute(
        select(NotificationPreference).where(NotificationPreference.user_id == current_user.id)
    )
    prefs = result.scalars().all()
    return {"preferences": prefs}


@router.put("/preferences")
async def update_preferences(
    payload: list[PreferencePatch],
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from app.models import NotificationPreference
    for pref_data in payload:
        result = await db.execute(
            select(NotificationPreference)
            .where(NotificationPreference.user_id == current_user.id)
            .where(NotificationPreference.event_type == pref_data.event_type)
        )
        existing = result.scalar_one_or_none()
        if existing:
            existing.in_app = pref_data.in_app
            existing.email = pref_data.email
            db.add(existing)
        else:
            db.add(NotificationPreference(
                user_id=current_user.id,
                event_type=pref_data.event_type,
                in_app=pref_data.in_app,
                email=pref_data.email,
            ))
    return {"updated": len(payload)}
