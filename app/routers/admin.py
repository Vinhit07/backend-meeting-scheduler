"""Admin router — Unit 12 (Modules 8, 9, 13, 14, 17)"""
from __future__ import annotations

import hashlib
import secrets
import uuid
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel

from app.core.auth import get_current_user, require_roles
from app.core.database import get_db

router = APIRouter()

require_admin = require_roles(["admin"])


# ── Policies ──────────────────────────────────────────────────────────────────

@router.get("/policies")
async def get_policies(db=Depends(get_db), current_user=Depends(require_admin)):
    from sqlalchemy import select
    from app.models import BookingPolicy
    result = await db.execute(select(BookingPolicy).order_by(BookingPolicy.effective_from.desc()))
    return result.scalars().all()


@router.put("/policies")
async def update_policies(payload: dict, db=Depends(get_db), current_user=Depends(require_admin)):
    from sqlalchemy import select
    from app.models import BookingPolicy
    result = await db.execute(select(BookingPolicy).limit(1))
    policy = result.scalar_one_or_none()
    if policy:
        for k, v in payload.items():
            if hasattr(policy, k):
                setattr(policy, k, v)
        db.add(policy)
    return policy


# ── Blackouts ─────────────────────────────────────────────────────────────────

@router.get("/blackouts")
async def list_blackouts(db=Depends(get_db), current_user=Depends(require_admin)):
    from sqlalchemy import select
    from app.models import RoomBlackout
    result = await db.execute(select(RoomBlackout))
    return result.scalars().all()


@router.post("/blackouts", status_code=status.HTTP_201_CREATED)
async def create_blackout(payload: dict, db=Depends(get_db), current_user=Depends(require_admin)):
    from app.models import RoomBlackout
    blackout = RoomBlackout(
        room_id=payload["room_id"],
        start_time=payload["start_time"],
        end_time=payload["end_time"],
        reason=payload.get("reason"),
        created_by=current_user.id,
    )
    db.add(blackout)
    await db.flush()
    return blackout


@router.delete("/blackouts/{blackout_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_blackout(blackout_id: uuid.UUID, db=Depends(get_db), current_user=Depends(require_admin)):
    from sqlalchemy import select
    from app.models import RoomBlackout
    result = await db.execute(select(RoomBlackout).where(RoomBlackout.id == blackout_id))
    b = result.scalar_one_or_none()
    if not b:
        raise HTTPException(status_code=404, detail="Blackout not found.")
    await db.delete(b)


# ── Escalation Config ─────────────────────────────────────────────────────────

@router.get("/escalation-config")
async def get_escalation_config(db=Depends(get_db), current_user=Depends(require_admin)):
    from sqlalchemy import select
    from app.models import EscalationConfig
    result = await db.execute(select(EscalationConfig))
    return result.scalar_one_or_none() or {"sla_response_minutes": 60, "levels": []}


@router.put("/escalation-config")
async def update_escalation_config(payload: dict, db=Depends(get_db), current_user=Depends(require_admin)):
    from sqlalchemy import select
    from app.models import EscalationConfig
    result = await db.execute(select(EscalationConfig))
    config = result.scalar_one_or_none()
    if config:
        for k, v in payload.items():
            if hasattr(config, k):
                setattr(config, k, v)
        db.add(config)
    else:
        config = EscalationConfig(**payload)
        db.add(config)
    await db.flush()
    return config


# ── User Management ───────────────────────────────────────────────────────────

@router.get("/users")
async def list_users(
    page: int = 1, limit: int = 20,
    search: Optional[str] = None,
    db=Depends(get_db), current_user=Depends(require_admin),
):
    from app.repositories.user import UserRepository
    repo = UserRepository(db)
    total, users = await repo.list_users(page=page, limit=limit, search=search)
    return {"total": total, "page": page, "limit": limit, "data": users}


@router.patch("/users/{user_id}/role")
async def update_user_role(
    user_id: uuid.UUID, payload: dict,
    db=Depends(get_db), current_user=Depends(require_admin),
):
    if str(user_id) == str(current_user.id):
        raise HTTPException(status_code=403, detail="Admins cannot modify their own role.")
    from app.repositories.user import UserRepository
    from sqlalchemy import select
    from app.models import Role
    repo = UserRepository(db)
    user = await repo.get_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    role_result = await db.execute(select(Role).where(Role.name == payload.get("role")))
    role = role_result.scalar_one_or_none()
    if not role:
        raise HTTPException(status_code=404, detail="Role not found.")
    user.role_id = role.id
    db.add(user)
    return {"user_id": str(user_id), "new_role": role.name}


@router.post("/users/sync", status_code=status.HTTP_202_ACCEPTED)
async def sync_users(db=Depends(get_db), current_user=Depends(require_admin)):
    """Trigger an incremental Azure AD user sync via Celery."""
    from app.worker.tasks import sync_users_task
    task = sync_users_task.delay()
    return {"task_id": task.id, "status": "queued"}


# ── Service Accounts ──────────────────────────────────────────────────────────

@router.get("/service-accounts")
async def list_service_accounts(db=Depends(get_db), current_user=Depends(require_admin)):
    from sqlalchemy import select
    from app.models import ServiceAccount
    result = await db.execute(select(ServiceAccount).where(ServiceAccount.deactivated_at.is_(None)))
    accounts = result.scalars().all()
    # Never return token_hash
    return [{"id": str(a.id), "name": a.name, "scopes": a.scopes, "last_used_at": a.last_used_at} for a in accounts]


@router.post("/service-accounts", status_code=status.HTTP_201_CREATED)
async def create_service_account(payload: dict, db=Depends(get_db), current_user=Depends(require_admin)):
    from app.models import ServiceAccount
    raw_token = secrets.token_urlsafe(48)
    token_hash = hashlib.sha256(raw_token.encode()).hexdigest()
    account = ServiceAccount(
        name=payload["name"],
        token_hash=token_hash,
        scopes=payload.get("scopes", []),
        created_by=current_user.id,
    )
    db.add(account)
    await db.flush()
    # Raw token returned ONCE only — never stored
    return {"id": str(account.id), "name": account.name, "token": raw_token, "scopes": account.scopes}


@router.delete("/service-accounts/{account_id}", status_code=status.HTTP_204_NO_CONTENT)
async def deactivate_service_account(account_id: uuid.UUID, db=Depends(get_db), current_user=Depends(require_admin)):
    from sqlalchemy import select
    from app.models import ServiceAccount
    from datetime import datetime, timezone
    result = await db.execute(select(ServiceAccount).where(ServiceAccount.id == account_id))
    account = result.scalar_one_or_none()
    if not account:
        raise HTTPException(status_code=404, detail="Service account not found.")
    account.deactivated_at = datetime.now(timezone.utc)
    db.add(account)


# ── Integrations ──────────────────────────────────────────────────────────────

@router.get("/integrations")
async def list_integrations(db=Depends(get_db), current_user=Depends(require_admin)):
    from sqlalchemy import select
    from app.models import Integration
    result = await db.execute(select(Integration))
    integrations = result.scalars().all()
    # Never return encrypted_credentials
    return [{"id": str(i.id), "provider": i.provider, "type": i.type, "enabled": i.enabled} for i in integrations]


@router.post("/integrations")
async def upsert_integration(payload: dict, db=Depends(get_db), current_user=Depends(require_admin)):
    from app.models import Integration
    from cryptography.fernet import Fernet
    from app.core.config import settings
    fernet = Fernet(settings.fernet_key.encode() if settings.fernet_key else Fernet.generate_key())
    creds = payload.get("credentials", {})
    import json
    encrypted = fernet.encrypt(json.dumps(creds).encode()).decode()
    integration = Integration(
        provider=payload["provider"],
        type=payload["type"],
        enabled=payload.get("enabled", True),
        encrypted_credentials=encrypted,
    )
    db.add(integration)
    await db.flush()
    return {"id": str(integration.id), "provider": integration.provider}


# ── Audit Log ─────────────────────────────────────────────────────────────────

@router.get("/audit")
async def get_audit_log(
    page: int = Query(1, ge=1),
    limit: int = Query(50, ge=1, le=200),
    action: Optional[str] = None,
    start_date: Optional[str] = None,
    end_date: Optional[str] = None,
    db=Depends(get_db), current_user=Depends(require_admin),
):
    from sqlalchemy import select
    from app.models import AuditLog
    from datetime import datetime, timezone, timedelta

    query = select(AuditLog).order_by(AuditLog.created_at.desc())
    if action:
        query = query.where(AuditLog.action == action)
    # Enforce max 90-day window
    if start_date and end_date:
        s = datetime.fromisoformat(start_date)
        e = datetime.fromisoformat(end_date)
        if (e - s).days > 90:
            raise HTTPException(status_code=422, detail="Date range cannot exceed 90 days.")
        query = query.where(AuditLog.created_at >= s).where(AuditLog.created_at <= e)

    result = await db.execute(query.offset((page - 1) * limit).limit(limit))
    return {"page": page, "limit": limit, "data": result.scalars().all()}


# ── System Health (Admin Extended) ────────────────────────────────────────────

@router.get("/system/health")
async def admin_system_health(current_user=Depends(require_admin)):
    """Extended health status for Admin dashboard."""
    from app.routers.health import _check_health
    return await _check_health(extended=True)


# ── Privacy / DSAR ────────────────────────────────────────────────────────────

@router.post("/privacy/export/{user_id}", status_code=status.HTTP_202_ACCEPTED)
async def dsar_export(user_id: uuid.UUID, db=Depends(get_db), current_user=Depends(require_admin)):
    from app.models import ExportJob
    job = ExportJob(type="privacy", status="pending", format="csv", requested_by=current_user.id)
    db.add(job)
    await db.flush()
    return {"job_id": str(job.id), "status": "pending"}


@router.delete("/privacy/purge/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
async def dsar_purge(
    user_id: uuid.UUID,
    payload: dict,
    db=Depends(get_db), current_user=Depends(require_admin),
):
    if not payload.get("confirm"):
        raise HTTPException(status_code=400, detail="Set confirm=true to proceed with purge.")
    from app.repositories.user import UserRepository
    from sqlalchemy import update
    from app.models import AuditLog
    repo = UserRepository(db)
    user = await repo.get_by_id(user_id)
    if not user:
        raise HTTPException(status_code=404, detail="User not found.")
    user.is_active = False
    user.email = f"DELETED_{user_id}@purged.invalid"
    user.display_name = "[DELETED USER]"
    db.add(user)
    # Anonymise audit log entries — do NOT delete them
    await db.execute(
        update(AuditLog).where(AuditLog.actor_user_id == user_id).values(actor_user_id=None)
    )
