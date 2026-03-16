from __future__ import annotations

import uuid
from datetime import datetime, timezone

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.models import User, Role
from app.repositories.base import BaseRepository


class UserRepository(BaseRepository[User]):
    def __init__(self, session):
        super().__init__(User, session)

    async def get_by_email(self, email: str) -> User | None:
        result = await self.session.execute(
            select(User)
            .options(selectinload(User.role))
            .where(User.email == email)
        )
        return result.scalar_one_or_none()

    async def get_by_azure_oid(self, azure_oid: str) -> User | None:
        result = await self.session.execute(
            select(User)
            .options(selectinload(User.role))
            .where(User.azure_oid == azure_oid)
        )
        return result.scalar_one_or_none()

    async def get_by_id(self, id: uuid.UUID) -> User | None:
        result = await self.session.execute(
            select(User)
            .options(selectinload(User.role))
            .where(User.id == id)
        )
        return result.scalar_one_or_none()

    async def upsert_from_azure(self, identity: dict, role_name: str) -> User:
        """Create or update a user from Azure AD identity, resolving role."""
        # Resolve role
        role_result = await self.session.execute(
            select(Role).where(Role.name == role_name)
        )
        role = role_result.scalar_one_or_none()

        existing = await self.get_by_azure_oid(identity["azure_oid"])
        if existing:
            # Update profile fields
            existing.email = identity.get("email", existing.email)
            existing.display_name = identity.get("display_name", existing.display_name)
            existing.department = identity.get("department")
            existing.job_title = identity.get("job_title")
            existing.last_login_at = datetime.now(timezone.utc)
            if role and not existing.role_id:
                # Only auto-assign role if no manual override exists
                existing.role_id = role.id
            self.session.add(existing)
            await self.session.flush()
            await self.session.refresh(existing, ["role"])
            return existing

        # Create new user
        user = User(
            azure_oid=identity["azure_oid"],
            email=identity["email"],
            display_name=identity["display_name"],
            department=identity.get("department"),
            job_title=identity.get("job_title"),
            role_id=role.id if role else None,
            last_login_at=datetime.now(timezone.utc),
        )
        self.session.add(user)
        await self.session.flush()
        await self.session.refresh(user, ["role"])
        return user

    async def list_users(
        self,
        page: int = 1,
        limit: int = 20,
        search: str | None = None,
        is_active: bool | None = None,
    ):
        from sqlalchemy import or_, ilike_op
        clauses = []
        if is_active is not None:
            clauses.append(User.is_active == is_active)
        if search:
            clauses.append(
                User.email.ilike(f"%{search}%") | User.display_name.ilike(f"%{search}%")
            )
        return await self.list_paginated(page=page, limit=limit, where_clauses=clauses)
