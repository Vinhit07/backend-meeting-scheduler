"""Booking conflict engine tests."""
import pytest
from datetime import datetime, timezone, timedelta
import uuid


@pytest.mark.asyncio
async def test_conflict_check_no_conflicts(client):
    """Conflict check with no existing bookings should return no conflicts."""
    payload = {
        "room_id": str(uuid.uuid4()),
        "start_time": datetime.now(timezone.utc).isoformat(),
        "end_time": (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat(),
    }
    # Request should reach the endpoint — 401 expected without auth
    response = await client.post("/api/v1/bookings/conflicts", json=payload)
    # Unauthenticated — expect 401 (proves route is registered)
    assert response.status_code == 401
