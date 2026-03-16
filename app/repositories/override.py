from __future__ import annotations

from app.models import OverrideRequest
from app.repositories.base import BaseRepository


class OverrideRepository(BaseRepository[OverrideRequest]):
    def __init__(self, session):
        super().__init__(OverrideRequest, session)
