"""Analytics router — Unit 11 (Module 7)"""
from __future__ import annotations

import uuid
from datetime import date
from typing import Optional

from fastapi import APIRouter, Depends, Query, status
from pydantic import BaseModel

from app.core.auth import get_current_user, require_roles
from app.core.database import get_db

router = APIRouter()


@router.get("/utilization")
async def get_utilization(
    start_date: date = Query(...),
    end_date: date = Query(...),
    floor: Optional[int] = None,
    room_id: Optional[uuid.UUID] = None,
    granularity: str = Query("daily", regex="^(daily|weekly|monthly)$"),
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin", "manager"])),
):
    from app.services.analytics import AnalyticsService
    service = AnalyticsService(db)
    return await service.get_utilization(start=start_date, end=end_date, floor=floor, room_id=room_id, granularity=granularity)


@router.get("/departments")
async def get_department_breakdown(
    start_date: date = Query(...),
    end_date: date = Query(...),
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin", "manager"])),
):
    from app.services.analytics import AnalyticsService
    return await AnalyticsService(db).get_department_breakdown(start=start_date, end=end_date)


@router.get("/rooms/optimization")
async def get_room_optimization(
    start_date: date = Query(...),
    end_date: date = Query(...),
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    from app.services.analytics import AnalyticsService
    return await AnalyticsService(db).get_optimization_scores(start=start_date, end=end_date)


@router.get("/demand/predict")
async def get_demand_prediction(
    look_ahead_days: int = Query(7, ge=1, le=90),
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin", "manager"])),
):
    from app.services.analytics import AnalyticsService
    return await AnalyticsService(db).predict_demand(look_ahead_days=look_ahead_days)


@router.post("/export", status_code=status.HTTP_202_ACCEPTED)
async def export_analytics(
    payload: dict,
    db=Depends(get_db),
    current_user=Depends(require_roles(["admin"])),
):
    from app.services.analytics import AnalyticsService
    job = await AnalyticsService(db).create_export_job(requested_by=current_user.id, params=payload)
    return {"job_id": str(job.id), "status": "pending"}


@router.get("/export/{export_id}")
async def get_export_status(
    export_id: uuid.UUID,
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    from sqlalchemy import select
    from app.models import ExportJob
    result = await db.execute(select(ExportJob).where(ExportJob.id == export_id))
    job = result.scalar_one_or_none()
    if not job:
        from fastapi import HTTPException
        raise HTTPException(status_code=404, detail="Export job not found.")
    return job
