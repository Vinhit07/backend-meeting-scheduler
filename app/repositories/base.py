from __future__ import annotations

from typing import Any, Generic, Type, TypeVar
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.database import Base

ModelType = TypeVar("ModelType", bound=Base)


class BaseRepository(Generic[ModelType]):
    """Generic async repository providing common CRUD operations."""

    def __init__(self, model: Type[ModelType], session: AsyncSession) -> None:
        self.model = model
        self.session = session

    async def get_by_id(self, id: UUID) -> ModelType | None:
        result = await self.session.execute(
            select(self.model).where(self.model.id == id)  # type: ignore[attr-defined]
        )
        return result.scalar_one_or_none()

    async def create(self, **kwargs: Any) -> ModelType:
        instance = self.model(**kwargs)
        self.session.add(instance)
        await self.session.flush()
        await self.session.refresh(instance)
        return instance

    async def update(self, instance: ModelType, **kwargs: Any) -> ModelType:
        for key, value in kwargs.items():
            setattr(instance, key, value)
        self.session.add(instance)
        await self.session.flush()
        await self.session.refresh(instance)
        return instance

    async def delete(self, instance: ModelType) -> None:
        """Hard delete — use only for non-audited entities."""
        await self.session.delete(instance)
        await self.session.flush()

    async def soft_delete(self, instance: ModelType) -> ModelType:
        """Sets is_active=False or status=decommissioned where applicable."""
        if hasattr(instance, "is_active"):
            setattr(instance, "is_active", False)
        elif hasattr(instance, "status"):
            setattr(instance, "status", "decommissioned")
        self.session.add(instance)
        await self.session.flush()
        await self.session.refresh(instance)
        return instance

    async def list_paginated(
        self,
        page: int = 1,
        limit: int = 20,
        *,
        where_clauses: list | None = None,
        order_by=None,
    ) -> tuple[int, list[ModelType]]:
        """Returns (total_count, items) for the given page."""
        query = select(self.model)
        count_query = select(func.count()).select_from(self.model)

        if where_clauses:
            for clause in where_clauses:
                query = query.where(clause)
                count_query = count_query.where(clause)

        if order_by is not None:
            query = query.order_by(order_by)

        total_result = await self.session.execute(count_query)
        total = total_result.scalar_one()

        offset = (page - 1) * limit
        result = await self.session.execute(query.offset(offset).limit(limit))
        items = list(result.scalars().all())

        return total, items
