"""Analytics service — utilization, departments, optimization, demand prediction."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import structlog

logger = structlog.get_logger()


class AnalyticsService:
    def __init__(self, session) -> None:
        self.session = session

    async def get_utilization(self, start: date, end: date, floor=None, room_id=None, granularity="daily") -> dict:
        from sqlalchemy import select, func, and_
        from app.models import Booking, Room, Floor

        start_dt = datetime.combine(start, datetime.min.time()).replace(tzinfo=timezone.utc)
        end_dt = datetime.combine(end, datetime.max.time()).replace(tzinfo=timezone.utc)

        query = select(
            Booking.room_id,
            func.count().label("booking_count"),
            func.sum(
                func.extract("epoch", Booking.end_time) - func.extract("epoch", Booking.start_time)
            ).label("total_seconds"),
        ).where(
            and_(
                Booking.status == "confirmed",
                Booking.start_time >= start_dt,
                Booking.end_time <= end_dt,
            )
        ).group_by(Booking.room_id)

        if room_id:
            query = query.where(Booking.room_id == room_id)

        result = await self.session.execute(query)
        rows = result.mappings().all()

        return {
            "period": {"start": str(start), "end": str(end)},
            "granularity": granularity,
            "rooms": [
                {
                    "room_id": str(row["room_id"]),
                    "booking_count": row["booking_count"],
                    "total_hours_booked": round((row["total_seconds"] or 0) / 3600, 2),
                }
                for row in rows
            ],
        }

    async def get_department_breakdown(self, start: date, end: date) -> dict:
        from sqlalchemy import select, func, and_
        from app.models import Booking, User

        start_dt = datetime.combine(start, datetime.min.time()).replace(tzinfo=timezone.utc)
        end_dt = datetime.combine(end, datetime.max.time()).replace(tzinfo=timezone.utc)

        query = (
            select(
                User.department,
                func.count(Booking.id).label("booking_count"),
            )
            .join(User, Booking.organizer_id == User.id)
            .where(and_(Booking.status == "confirmed", Booking.start_time >= start_dt, Booking.end_time <= end_dt))
            .group_by(User.department)
            .order_by(func.count(Booking.id).desc())
        )
        result = await self.session.execute(query)
        rows = result.mappings().all()
        return {"departments": [dict(row) for row in rows]}

    async def get_optimization_scores(self, start: date, end: date) -> dict:
        """Rooms with < 30% utilization flagged for potential consolidation."""
        data = await self.get_utilization(start, end)
        business_hours = (end - start).days * 8  # 8h/day working hours
        for room in data["rooms"]:
            room["utilization_pct"] = round(room["total_hours_booked"] / max(business_hours, 1) * 100, 1)
            room["underutilized"] = room["utilization_pct"] < 30
        return data

    async def get_demand_prediction(self, look_ahead_days: int) -> dict:
        """Groq AI-based demand prediction for next N days."""
        from app.core.config import settings
        try:
            from groq import AsyncGroq
            client = AsyncGroq(api_key=settings.groq_api_key)
            prompt = (
                f"Predict meeting room demand for the next {look_ahead_days} days based on typical "
                "enterprise patterns. Return JSON with {date, predicted_bookings, confidence} per day."
            )
            completion = await client.chat.completions.create(
                model=settings.groq_model,
                messages=[{"role": "user", "content": prompt}],
                max_tokens=500,
            )
            return {"source": "ai", "prediction": completion.choices[0].message.content}
        except Exception:
            from datetime import timedelta
            today = date.today()
            prediction = [
                {"date": str(today + timedelta(days=i)), "predicted_bookings": 5, "confidence": 0.6}
                for i in range(look_ahead_days)
            ]
            return {"source": "fallback", "prediction": prediction}

    async def predict_demand(self, look_ahead_days: int) -> dict:
        return await self.get_demand_prediction(look_ahead_days)

    async def create_export_job(self, requested_by: uuid.UUID, params: dict) -> object:
        from app.models import ExportJob
        from app.worker.tasks import run_analytics_export
        job = ExportJob(
            type="analytics",
            status="pending",
            format=params.get("format", "csv"),
            requested_by=requested_by,
        )
        self.session.add(job)
        await self.session.flush()
        # Dispatch to Celery
        run_analytics_export.delay(str(job.id))
        return job
