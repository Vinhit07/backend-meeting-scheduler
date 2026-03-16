"""Microsoft Graph API service."""
from __future__ import annotations

import json
from datetime import datetime, timedelta, timezone
from typing import Any

import httpx
import structlog
from tenacity import retry, stop_after_attempt, wait_exponential

from app.core.config import settings

logger = structlog.get_logger()

GRAPH_BASE = "https://graph.microsoft.com/v1.0"


class GraphAPIUnavailableError(Exception):
    """Raised when Graph API is unreachable after all retries."""


class GraphService:
    """Microsoft Graph API client with Redis token caching and retry logic."""

    async def _get_access_token(self) -> str:
        from app.core.redis import get_redis_client, CacheHelper
        redis = await get_redis_client()
        cache = CacheHelper(redis)

        cached = await cache.get("graph:access_token")
        if cached:
            return cached

        token_data = await self._fetch_token()
        # Cache with TTL = expiry - 60s buffer
        ttl = max(int(token_data["expires_in"]) - 60, 30)
        await cache.set("graph:access_token", token_data["access_token"], ttl_seconds=ttl)
        return token_data["access_token"]

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    async def _fetch_token(self) -> dict:
        url = f"https://login.microsoftonline.com/{settings.graph_tenant_id}/oauth2/v2.0/token"
        data = {
            "grant_type": "client_credentials",
            "client_id": settings.graph_client_id,
            "client_secret": settings.graph_client_secret,
            "scope": "https://graph.microsoft.com/.default",
        }
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.post(url, data=data)
            resp.raise_for_status()
            return resp.json()

    @retry(stop=stop_after_attempt(3), wait=wait_exponential(multiplier=1, min=1, max=10))
    async def _request(self, method: str, url: str, **kwargs) -> Any:
        token = await self._get_access_token()
        headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json"}
        async with httpx.AsyncClient(timeout=30) as client:
            resp = await client.request(method, url, headers=headers, **kwargs)
            if resp.status_code == 429:
                raise httpx.HTTPStatusError("Rate limited", request=resp.request, response=resp)
            resp.raise_for_status()
            return resp.json() if resp.content else {}

    async def get_user_identity(self, ms_access_token: str) -> dict:
        """Get user profile from Graph using their access token."""
        async with httpx.AsyncClient(timeout=15) as client:
            resp = await client.get(
                f"{GRAPH_BASE}/me",
                headers={"Authorization": f"Bearer {ms_access_token}"},
            )
            resp.raise_for_status()
            data = resp.json()
        return {
            "azure_oid": data["id"],
            "email": data.get("mail") or data.get("userPrincipalName", ""),
            "display_name": data.get("displayName", ""),
            "department": data.get("department"),
            "job_title": data.get("jobTitle"),
        }

    async def get_user_groups(self, azure_oid: str) -> list[dict]:
        """Get security group memberships for a user."""
        try:
            result = await self._request(
                "GET",
                f"{GRAPH_BASE}/users/{azure_oid}/memberOf?$select=id,displayName",
            )
            return result.get("value", [])
        except Exception as exc:
            logger.warning("graph.get_user_groups.failed", error=str(exc))
            return []

    async def create_calendar_event(self, room_email: str, booking) -> str | None:
        """Creates Outlook calendar event for a booking. Returns event_id."""
        try:
            payload = {
                "subject": booking.title,
                "start": {"dateTime": booking.start_time.isoformat(), "timeZone": "UTC"},
                "end": {"dateTime": booking.end_time.isoformat(), "timeZone": "UTC"},
                "location": {"displayName": room_email},
                "attendees": [
                    {"emailAddress": {"address": room_email}, "type": "resource"}
                ],
            }
            result = await self._request(
                "POST",
                f"{GRAPH_BASE}/users/{settings.graph_calendar_from_email}/events",
                json=payload,
            )
            return result.get("id")
        except Exception as exc:
            logger.error("graph.create_calendar_event.failed", error=str(exc))
            return None

    async def delete_calendar_event(self, event_id: str) -> bool:
        """Deletes an Outlook calendar event. Returns True on success."""
        try:
            async with httpx.AsyncClient(timeout=30) as client:
                token = await self._get_access_token()
                resp = await client.delete(
                    f"{GRAPH_BASE}/users/{settings.graph_calendar_from_email}/events/{event_id}",
                    headers={"Authorization": f"Bearer {token}"},
                )
                return resp.status_code in (204, 200)
        except Exception as exc:
            logger.error("graph.delete_calendar_event.failed", error=str(exc))
            return False

    async def create_teams_meeting(self, organizer_email: str) -> dict:
        """Creates a Teams online meeting. Returns {join_url, meeting_id}."""
        try:
            result = await self._request(
                "POST",
                f"{GRAPH_BASE}/users/{organizer_email}/onlineMeetings",
                json={"startDateTime": datetime.now(timezone.utc).isoformat()},
            )
            return {
                "join_url": result.get("joinWebUrl"),
                "meeting_id": result.get("id"),
            }
        except Exception as exc:
            logger.warning("graph.create_teams_meeting.failed", error=str(exc))
            return {}

    async def send_email(self, to_email: str, subject: str, body: str) -> bool:
        """Send email via Graph API sendMail."""
        try:
            payload = {
                "message": {
                    "subject": subject,
                    "body": {"contentType": "HTML", "content": body},
                    "toRecipients": [{"emailAddress": {"address": to_email}}],
                },
                "saveToSentItems": False,
            }
            await self._request(
                "POST",
                f"{GRAPH_BASE}/users/{settings.graph_calendar_from_email}/sendMail",
                json=payload,
            )
            return True
        except Exception as exc:
            logger.error("graph.send_email.failed", to=to_email, error=str(exc))
            return False

    async def sync_users(self) -> int:
        """Incremental user sync from Graph API. Returns count of synced users."""
        # Full implementation done in Celery task — returns count
        return 0
