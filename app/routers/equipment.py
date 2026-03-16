"""Equipment types router — Module 15"""
from __future__ import annotations

import uuid
from fastapi import APIRouter, Depends, status
from app.core.auth import get_current_user, require_roles
from app.core.database import get_db

router = APIRouter()


@router.get("")
async def list_equipment_types(db=Depends(get_db), current_user=Depends(get_current_user)):
    from sqlalchemy import select
    from app.models import EquipmentType
    result = await db.execute(select(EquipmentType))
    return result.scalars().all()


@router.post("", status_code=status.HTTP_201_CREATED)
async def create_equipment_type(
    payload: dict,
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    from app.models import EquipmentType
    et = EquipmentType(name=payload["name"])
    db.add(et)
    await db.flush()
    return et
