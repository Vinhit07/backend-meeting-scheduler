"""
WebSocket infrastructure — Unit 5
POST /api/v1/ws/token — issue OTT
WS /ws/v1/user — authenticated persistent connection
"""
from __future__ import annotations

import asyncio
import secrets
import structlog
from fastapi import APIRouter, WebSocket, WebSocketDisconnect, Depends

from app.core.auth import get_current_user
from app.core.redis import TokenStore, get_redis_client

router = APIRouter()
logger = structlog.get_logger()

# In-process connection registry: {user_id: [WebSocket, ...]}
_connections: dict[str, list[WebSocket]] = {}

HEARTBEAT_INTERVAL = 30   # seconds
PONG_TIMEOUT = 10         # seconds


@router.post("/token")
async def issue_ws_ott(current_user=Depends(get_current_user)):
    """Issue a one-time token (OTT) for WebSocket authentication.
    OTT is stored in Redis with 60s TTL and consumed atomically (GETDEL) on use.
    """
    redis = await get_redis_client()
    token_store = TokenStore(redis)

    ott = f"ott_{secrets.token_urlsafe(32)}"
    await token_store.store_ott(ott, str(current_user.id), ttl_seconds=60)

    logger.info("ws.ott.issued", user_id=str(current_user.id))
    return {"token": ott}


@router.websocket("/user")
async def ws_user(websocket: WebSocket):
    """Authenticated WebSocket endpoint with Redis Pub/Sub fan-out.

    Protocol:
    1. Client connects.
    2. Client sends: {"type": "auth", "token": "<ott>"}
    3. Server validates OTT atomically (GETDEL). On failure → close 4001.
    4. Server subscribes to Redis channel ws:user:{user_id}.
    5. Heartbeat: server sends {type:ping} every 30s; expects {type:pong} within 10s.
    6. On disconnect: unsubscribe, remove from registry.
    """
    await websocket.accept()
    redis = await get_redis_client()
    token_store = TokenStore(redis)

    # ── Step 1: wait for auth frame ───────────────────────────────────
    try:
        auth_msg = await asyncio.wait_for(websocket.receive_json(), timeout=15.0)
    except asyncio.TimeoutError:
        await websocket.close(code=4001)
        return

    if auth_msg.get("type") != "auth":
        await websocket.close(code=4001)
        return

    ott = auth_msg.get("token", "")
    user_id = await token_store.consume_ott(ott)

    if not user_id:
        logger.warning("ws.auth.invalid_ott", ott_prefix=ott[:8])
        await websocket.close(code=4001)
        return

    # ── Step 2: register connection ───────────────────────────────────
    if user_id not in _connections:
        _connections[user_id] = []
    _connections[user_id].append(websocket)
    logger.info("ws.connected", user_id=user_id, connections=len(_connections[user_id]))

    # ── Step 3: subscribe to Redis Pub/Sub and run heartbeat ──────────
    pubsub = redis.pubsub()
    await pubsub.subscribe(f"ws:user:{user_id}")

    async def _listen_pubsub():
        async for message in pubsub.listen():
            if message["type"] == "message":
                try:
                    import json
                    data = json.loads(message["data"])
                    await websocket.send_json(data)
                except Exception:
                    pass

    async def _heartbeat():
        while True:
            await asyncio.sleep(HEARTBEAT_INTERVAL)
            try:
                await websocket.send_json({"type": "ping"})
                pong = await asyncio.wait_for(websocket.receive_json(), timeout=PONG_TIMEOUT)
                if pong.get("type") != "pong":
                    raise ValueError("Invalid pong")
            except (asyncio.TimeoutError, ValueError):
                await websocket.close(code=1001)
                return

    try:
        await asyncio.gather(
            _listen_pubsub(),
            _heartbeat(),
        )
    except WebSocketDisconnect:
        logger.info("ws.disconnected", user_id=user_id)
    except Exception as exc:
        logger.error("ws.error", user_id=user_id, error=str(exc))
    finally:
        # ── Cleanup ───────────────────────────────────────────────────
        await pubsub.unsubscribe(f"ws:user:{user_id}")
        await pubsub.close()
        if user_id in _connections:
            _connections[user_id] = [
                ws for ws in _connections[user_id] if ws is not websocket
            ]
            if not _connections[user_id]:
                del _connections[user_id]


async def publish_event(user_id: str, event: str, data: dict) -> None:
    """Publish a WebSocket event to a user's Redis channel."""
    import json
    redis = await get_redis_client()
    payload = json.dumps({"event": event, "data": data})
    await redis.publish(f"ws:user:{user_id}", payload)
