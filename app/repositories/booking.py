from __future__ import annotations

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models import Booking
from app.repositories.base import BaseRepository


class BookingRepository(BaseRepository[Booking]):
    def __init__(self, session):
        super().__init__(Booking, session)

    async def get_by_id(self, id) -> Booking | None:
        result = await self.session.execute(
            select(Booking)
            .options(
                selectinload(Booking.room),
                selectinload(Booking.organizer),
                selectinload(Booking.participants),
                selectinload(Booking.guests),
            )
            .where(Booking.id == id)
        )
        return result.scalar_one_or_none()
