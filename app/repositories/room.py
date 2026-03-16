from __future__ import annotations

from app.models import Room
from app.repositories.base import BaseRepository


class RoomRepository(BaseRepository[Room]):
    def __init__(self, session):
        super().__init__(Room, session)
