"""Room service — availability engine, timeline, suggest, upload."""
from __future__ import annotations

import uuid
from datetime import date, datetime, timedelta, timezone
from typing import Optional

import aiofiles
import structlog
from fastapi import HTTPException, UploadFile

from app.core.config import settings

logger = structlog.get_logger()


class RoomService:
    def __init__(self, session) -> None:
        self.session = session

    async def list_rooms(
        self,
        page: int = 1,
        limit: int = 20,
        floor: Optional[int] = None,
        capacity_min: Optional[int] = None,
        category: Optional[str] = None,
        amenities: Optional[list] = None,
        q: Optional[str] = None,
    ):
        from sqlalchemy import select
        from app.models import Room, Floor
        from app.core.config import settings

        query = (
            select(Room)
            .join(Room.floor)
            .where(Room.status != "decommissioned")
        )

        if floor is not None:
            query = query.where(Floor.floor_number == floor)
        if capacity_min is not None:
            query = query.where(Room.capacity >= capacity_min)
        if category:
            query = query.where(Room.room_category == category)
        if q:
            query = query.where(Room.name.ilike(f"%{q}%"))

        # If OpenSearch is enabled and q is provided, do full-text there
        if q and settings.opensearch_enabled:
            try:
                from opensearchpy import AsyncOpenSearch
                client = AsyncOpenSearch([settings.opensearch_url])
                body = {"query": {"match": {"name": q}}}
                result = await client.search(body=body, index="rooms", size=limit)
                rooms_os = [hit["_source"] for hit in result["hits"]["hits"]]
                return len(rooms_os), rooms_os
            except Exception:
                pass

        from sqlalchemy import func
        count_q = select(func.count()).select_from(Room).join(Room.floor).where(Room.status != "decommissioned")
        total_r = await self.session.execute(count_q)
        total = total_r.scalar_one()

        result = await self.session.execute(query.offset((page - 1) * limit).limit(limit))
        return total, list(result.scalars().all())

    async def create_room(self, data: dict):
        from app.models import Room
        room = Room(**data)
        self.session.add(room)
        await self.session.flush()
        return room

    async def check_availability(
        self,
        room_id: Optional[uuid.UUID],
        start: datetime,
        end: datetime,
    ) -> list[dict]:
        """Returns availability info for the given room(s) and time range."""
        from sqlalchemy import select, and_
        from app.models import Room, Booking, RoomBlackout

        rooms_query = select(Room).where(Room.status == "active")
        if room_id:
            rooms_query = rooms_query.where(Room.id == room_id)
        rooms_result = await self.session.execute(rooms_query)
        rooms = rooms_result.scalars().all()

        availability = []
        for room in rooms:
            # Check for conflicting bookings (also uses PG GIST exclusion; this is the API check)
            conflict_q = select(Booking).where(
                and_(
                    Booking.room_id == room.id,
                    Booking.status == "confirmed",
                    Booking.start_time < end,
                    Booking.end_time > start,
                )
            )
            conflicts = (await self.session.execute(conflict_q)).scalars().all()

            # Check for blackouts
            blackout_q = select(RoomBlackout).where(
                and_(
                    RoomBlackout.room_id == room.id,
                    RoomBlackout.start_time < end,
                    RoomBlackout.end_time > start,
                )
            )
            blackouts = (await self.session.execute(blackout_q)).scalars().all()

            available = not conflicts and not blackouts
            availability.append({
                "room_id": str(room.id),
                "room_name": room.name,
                "available": available,
                "blocked_by": "booking" if conflicts else ("blackout" if blackouts else None),
            })

        return availability

    async def get_instant_available_rooms(
        self,
        duration_minutes: int,
        floor: Optional[int] = None,
        capacity_min: Optional[int] = None,
    ) -> list[dict]:
        """Rooms available right now for at least duration_minutes."""
        now = datetime.now(timezone.utc)
        end = now + timedelta(minutes=duration_minutes)
        availability = await self.check_availability(
            room_id=None, start=now, end=end
        )
        available_rooms = [r for r in availability if r["available"]]
        return available_rooms

    async def get_timeline(self, room_id: uuid.UUID, view: str, ref_date: Optional[date]) -> dict:
        """Returns ordered booking list for a room over day or week."""
        from sqlalchemy import select, and_
        from app.models import Booking

        if ref_date is None:
            ref_date = date.today()

        if view == "day":
            start = datetime.combine(ref_date, datetime.min.time()).replace(tzinfo=timezone.utc)
            end = start + timedelta(days=1)
        else:
            # Week: Monday to Sunday
            start = datetime.combine(ref_date - timedelta(days=ref_date.weekday()), datetime.min.time()).replace(tzinfo=timezone.utc)
            end = start + timedelta(days=7)

        result = await self.session.execute(
            select(Booking)
            .where(and_(
                Booking.room_id == room_id,
                Booking.status == "confirmed",
                Booking.start_time >= start,
                Booking.start_time < end,
            ))
            .order_by(Booking.start_time)
        )
        bookings = result.scalars().all()
        return {"room_id": str(room_id), "view": view, "ref_date": str(ref_date), "bookings": bookings}

    async def get_calendar_grid(self, ref_date: date, view: str = "week", floor: Optional[int] = None) -> dict:
        """Bulk timeline: fetch bookings for all rooms for a date range in one query."""
        from sqlalchemy import select, and_
        from app.models import Room, Floor, Booking

        if view == "day":
            start = datetime.combine(ref_date, datetime.min.time()).replace(tzinfo=timezone.utc)
            end = start + timedelta(days=1)
        elif view == "week":
            start = datetime.combine(ref_date - timedelta(days=ref_date.weekday()), datetime.min.time()).replace(tzinfo=timezone.utc)
            end = start + timedelta(days=7)
        else:  # month
            start = datetime(ref_date.year, ref_date.month, 1, tzinfo=timezone.utc)
            end = datetime(ref_date.year + (1 if ref_date.month == 12 else 0), (ref_date.month % 12) + 1, 1, tzinfo=timezone.utc)

        rooms_q = select(Room).join(Room.floor).where(Room.status == "active")
        if floor is not None:
            rooms_q = rooms_q.where(Floor.floor_number == floor)
        rooms_r = await self.session.execute(rooms_q)
        rooms = rooms_r.scalars().all()
        room_ids = [r.id for r in rooms]

        bookings_r = await self.session.execute(
            select(Booking).where(and_(
                Booking.room_id.in_(room_ids),
                Booking.status == "confirmed",
                Booking.start_time < end,
                Booking.end_time > start,
            )).order_by(Booking.start_time)
        )
        bookings = bookings_r.scalars().all()

        # Group bookings by room
        room_map: dict[str, list] = {str(r.id): [] for r in rooms}
        for b in bookings:
            key = str(b.room_id)
            if key in room_map:
                room_map[key].append(b)

        return {
            "view": view,
            "ref_date": str(ref_date),
            "rooms": [
                {
                    "room_id": str(r.id),
                    "room_name": r.name,
                    "floor": r.floor.floor_number if r.floor else None,
                    "capacity": r.capacity,
                    "bookings": room_map[str(r.id)],
                }
                for r in rooms
            ],
        }

    async def suggest_rooms(self, user_id: uuid.UUID, criteria: dict) -> dict:
        """AI room suggestion using Groq API with PG fallback."""
        from app.core.config import settings
        try:
            if settings.groq_api_key:
                from groq import AsyncGroq
                client = AsyncGroq(api_key=settings.groq_api_key)
                prompt = (
                    f"Suggest meeting room configurations for: {criteria}. "
                    "Consider capacity, amenities, floor convenience. "
                    "Return structured JSON with room criteria."
                )
                completion = await client.chat.completions.create(
                    model=settings.groq_model,
                    messages=[{"role": "user", "content": prompt}],
                    max_tokens=500,
                )
                return {"source": "ai", "suggestion": completion.choices[0].message.content}
        except Exception as exc:
            logger.warning("room.suggest.groq_failed", error=str(exc))

        # PG fallback: suggest by capacity match
        from sqlalchemy import select
        from app.models import Room
        capacity_needed = criteria.get("capacity", 2)
        result = await self.session.execute(
            select(Room).where(
                Room.status == "active",
                Room.capacity >= capacity_needed,
            ).order_by(Room.capacity).limit(3)
        )
        rooms = result.scalars().all()
        return {"source": "fallback", "rooms": [{"id": str(r.id), "name": r.name, "capacity": r.capacity} for r in rooms]}

    async def upload_floor_plan(self, room_id: uuid.UUID, file: UploadFile) -> str:
        """Save uploaded SVG and return its URL. Update floors.floor_plan_url."""
        import os
        import uuid as _uuid
        from sqlalchemy import select
        from app.models import Room, Floor

        if file.content_type not in ("image/svg+xml", "text/html", "text/plain"):
            raise HTTPException(status_code=400, detail="Only SVG files are accepted for floor plans.")

        os.makedirs(settings.floor_plan_upload_dir, exist_ok=True)
        filename = f"{_uuid.uuid4()}.svg"
        file_path = os.path.join(settings.floor_plan_upload_dir, filename)

        async with aiofiles.open(file_path, "wb") as f:
            content = await file.read()
            await f.write(content)

        url = f"/uploads/floor-plans/{filename}"

        # Update the floor's plan URL
        room_result = await self.session.execute(select(Room).where(Room.id == room_id))
        room = room_result.scalar_one_or_none()
        if room:
            floor_result = await self.session.execute(select(Floor).where(Floor.id == room.floor_id))
            floor = floor_result.scalar_one_or_none()
            if floor:
                floor.floor_plan_url = url
                self.session.add(floor)

        return url

    async def report_issue(self, room_id: uuid.UUID, reporter_id: uuid.UUID, payload: dict):
        from app.models import RoomBlackout
        from datetime import datetime
        blackout = None
        if payload.get("create_blackout"):
            blackout = RoomBlackout(
                room_id=room_id,
                start_time=payload.get("blackout_start", datetime.now(timezone.utc)),
                end_time=payload.get("blackout_end"),
                reason=payload.get("issue_description"),
                created_by=reporter_id,
            )
            self.session.add(blackout)
            await self.session.flush()
        return {"room_id": str(room_id), "issue_reported": True, "blackout_id": str(blackout.id) if blackout else None}
