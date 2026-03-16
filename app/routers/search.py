"""Search router — Module 13 (new endpoint GET /search)"""
from __future__ import annotations

from typing import Optional
from fastapi import APIRouter, Depends, Query
from app.core.auth import get_current_user
from app.core.database import get_db

router = APIRouter()


@router.get("")
async def search(
    q: str = Query(..., min_length=2),
    types: Optional[list[str]] = Query(None),  # rooms|bookings|users
    page: int = Query(1, ge=1),
    limit: int = Query(20, ge=1, le=50),
    db=Depends(get_db),
    current_user=Depends(get_current_user),
):
    """Full-text search across rooms, bookings, and users.
    Routes to OpenSearch if enabled, falls back to PostgreSQL ILIKE.
    """
    from app.core.config import settings
    results = {}

    if settings.opensearch_enabled:
        # OpenSearch multi-index search
        try:
            from opensearchpy import AsyncOpenSearch
            client = AsyncOpenSearch([settings.opensearch_url])
            body = {
                "query": {
                    "multi_match": {
                        "query": q,
                        "fields": ["name^2", "title^2", "display_name", "email", "description"],
                    }
                }
            }
            indices = ",".join(types) if types else "rooms,bookings"
            response = await client.search(body=body, index=indices, size=limit)
            results["hits"] = [hit["_source"] for hit in response["hits"]["hits"]]
            return results
        except Exception:
            pass  # Fall through to PG fallback

    # PostgreSQL ILIKE fallback
    from sqlalchemy import select, or_
    from app.models import Room, Booking, User

    all_results = []

    if not types or "rooms" in types:
        r = await db.execute(
            select(Room).where(Room.name.ilike(f"%{q}%")).limit(10)
        )
        all_results.extend([{"type": "room", "id": str(row.id), "name": row.name} for row in r.scalars()])

    if not types or "bookings" in types:
        r = await db.execute(
            select(Booking).where(Booking.title.ilike(f"%{q}%")).limit(10)
        )
        all_results.extend([{"type": "booking", "id": str(row.id), "title": row.title} for row in r.scalars()])

    if (not types or "users" in types) and current_user.role and current_user.role.name == "admin":
        r = await db.execute(
            select(User).where(
                User.display_name.ilike(f"%{q}%") | User.email.ilike(f"%{q}%")
            ).limit(10)
        )
        all_results.extend([{"type": "user", "id": str(row.id), "name": row.display_name} for row in r.scalars()])

    return {"total": len(all_results), "data": all_results}
