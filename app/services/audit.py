"""Audit logging service."""
from __future__ import annotations

import uuid
from typing import Optional

from app.models import AuditLog


class AuditService:
    def __init__(self, session) -> None:
        self.session = session

    async def log(
        self,
        actor_id: Optional[uuid.UUID],
        action: str,
        entity_type: Optional[str] = None,
        entity_id: Optional[uuid.UUID] = None,
        changes: Optional[dict] = None,
        ip_address: Optional[str] = None,
    ) -> AuditLog:
        entry = AuditLog(
            actor_user_id=actor_id,
            action=action,
            entity_type=entity_type,
            entity_id=entity_id,
            changes=changes,
            ip_address=ip_address,
        )
        self.session.add(entry)
        await self.session.flush()
        return entry
