from __future__ import annotations

import uuid
from datetime import datetime
from typing import Optional

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    func,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.core.database import Base


# ─────────────────────────────────────────────────────────────────────────────
# Roles & Permissions
# ─────────────────────────────────────────────────────────────────────────────

class Role(Base):
    __tablename__ = "roles"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    hierarchy_level: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    users: Mapped[list["User"]] = relationship("User", back_populates="role")
    permissions: Mapped[list["RolePermission"]] = relationship("RolePermission", back_populates="role")
    cost_bands: Mapped[list["CostBand"]] = relationship("CostBand", back_populates="role")


class RolePermission(Base):
    __tablename__ = "role_permissions"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)
    permission: Mapped[str] = mapped_column(String(100), nullable=False)

    role: Mapped["Role"] = relationship("Role", back_populates="permissions")


# ─────────────────────────────────────────────────────────────────────────────
# Users
# ─────────────────────────────────────────────────────────────────────────────

class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    azure_oid: Mapped[str] = mapped_column(String(36), unique=True, nullable=False)
    email: Mapped[str] = mapped_column(String(255), unique=True, nullable=False)
    display_name: Mapped[str] = mapped_column(String(255), nullable=False)
    department: Mapped[Optional[str]] = mapped_column(String(100))
    job_title: Mapped[Optional[str]] = mapped_column(String(100))
    role_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("roles.id", ondelete="SET NULL"))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    last_login_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    role: Mapped[Optional["Role"]] = relationship("Role", back_populates="users")
    preferences: Mapped[Optional["UserPreference"]] = relationship("UserPreference", back_populates="user", uselist=False)
    delegates_granted: Mapped[list["Delegation"]] = relationship("Delegation", foreign_keys="Delegation.delegator_id", back_populates="delegator")
    delegates_received: Mapped[list["Delegation"]] = relationship("Delegation", foreign_keys="Delegation.delegate_id", back_populates="delegate")
    notification_preferences: Mapped[list["NotificationPreference"]] = relationship("NotificationPreference", back_populates="user")


class UserPreference(Base):
    __tablename__ = "user_preferences"

    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), primary_key=True)
    default_floor: Mapped[Optional[int]] = mapped_column(Integer)
    preferred_capacity: Mapped[Optional[int]] = mapped_column(Integer)
    preferred_amenities: Mapped[Optional[list]] = mapped_column(JSONB, default=list)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    user: Mapped["User"] = relationship("User", back_populates="preferences")


class Delegation(Base):
    __tablename__ = "delegations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    delegator_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    delegate_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    permissions: Mapped[list] = mapped_column(JSONB, default=list)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    delegator: Mapped["User"] = relationship("User", foreign_keys=[delegator_id], back_populates="delegates_granted")
    delegate: Mapped["User"] = relationship("User", foreign_keys=[delegate_id], back_populates="delegates_received")


# ─────────────────────────────────────────────────────────────────────────────
# Buildings & Floors
# ─────────────────────────────────────────────────────────────────────────────

class Building(Base):
    __tablename__ = "buildings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    address: Mapped[Optional[str]] = mapped_column(Text)
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    floors: Mapped[list["Floor"]] = relationship("Floor", back_populates="building")


class Floor(Base):
    __tablename__ = "floors"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    building_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("buildings.id", ondelete="CASCADE"), nullable=False)
    floor_number: Mapped[int] = mapped_column(Integer, nullable=False)
    name: Mapped[Optional[str]] = mapped_column(String(50))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)
    # Floor plan SVG stored externally; URL referenced here
    floor_plan_url: Mapped[Optional[str]] = mapped_column(Text)
    floor_plan_metadata: Mapped[Optional[dict]] = mapped_column(JSONB)

    building: Mapped["Building"] = relationship("Building", back_populates="floors")
    rooms: Mapped[list["Room"]] = relationship("Room", back_populates="floor")


# ─────────────────────────────────────────────────────────────────────────────
# Rooms & Equipment
# ─────────────────────────────────────────────────────────────────────────────

class Room(Base):
    __tablename__ = "rooms"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    floor_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("floors.id", ondelete="RESTRICT"), nullable=False)
    name: Mapped[str] = mapped_column(String(100), nullable=False)
    room_number: Mapped[Optional[str]] = mapped_column(String(20))
    capacity: Mapped[int] = mapped_column(Integer, nullable=False)
    room_category: Mapped[str] = mapped_column(String(50), nullable=False, default="standard")
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="active")  # active|maintenance|decommissioned
    calendar_resource_id: Mapped[Optional[str]] = mapped_column(String(255))  # Was teams_resource_email
    description: Mapped[Optional[str]] = mapped_column(Text)
    photo_url: Mapped[Optional[str]] = mapped_column(Text)
    amenities: Mapped[Optional[list]] = mapped_column(JSONB, default=list)
    # SVG zone mapping for floor plan renderer
    svg_zone_id: Mapped[Optional[str]] = mapped_column(String(64))
    deactivated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    floor: Mapped["Floor"] = relationship("Floor", back_populates="rooms")
    equipment: Mapped[list["RoomEquipment"]] = relationship("RoomEquipment", back_populates="room")
    blackouts: Mapped[list["RoomBlackout"]] = relationship("RoomBlackout", back_populates="room")
    bookings: Mapped[list["Booking"]] = relationship("Booking", back_populates="room")


class EquipmentType(Base):
    __tablename__ = "equipment_types"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    instances: Mapped[list["RoomEquipment"]] = relationship("RoomEquipment", back_populates="equipment_type")


class RoomEquipment(Base):
    __tablename__ = "room_equipment"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    equipment_type_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("equipment_types.id", ondelete="SET NULL"))
    name: Mapped[str] = mapped_column(String(100), nullable=False)  # Keep for backward compat
    is_functional: Mapped[bool] = mapped_column(Boolean, default=True)
    last_checked_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    notes: Mapped[Optional[str]] = mapped_column(Text)

    room: Mapped["Room"] = relationship("Room", back_populates="equipment")
    equipment_type: Mapped[Optional["EquipmentType"]] = relationship("EquipmentType", back_populates="instances")


class RoomBlackout(Base):
    __tablename__ = "room_blackouts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text)
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    room: Mapped["Room"] = relationship("Room", back_populates="blackouts")


# ─────────────────────────────────────────────────────────────────────────────
# Booking Policies
# ─────────────────────────────────────────────────────────────────────────────

class BookingPolicy(Base):
    __tablename__ = "booking_policies"
    __table_args__ = (UniqueConstraint("policy_name"),)

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    policy_name: Mapped[str] = mapped_column(String(100), nullable=False)
    max_duration_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=480)
    max_advance_days: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    max_recurring_occurrences: Mapped[int] = mapped_column(Integer, nullable=False, default=52)
    auto_release_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    checkin_window_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=15)
    effective_from: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


# ─────────────────────────────────────────────────────────────────────────────
# Recurrence Groups
# ─────────────────────────────────────────────────────────────────────────────

class RecurrenceGroup(Base):
    __tablename__ = "recurrence_groups"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    recurrence_rule: Mapped[str] = mapped_column(Text, nullable=False)  # iCal RRULE
    frequency: Mapped[Optional[str]] = mapped_column(String(20))
    interval: Mapped[int] = mapped_column(Integer, default=1)
    until: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    total_count: Mapped[Optional[int]] = mapped_column(Integer)
    # Track partial cancellations across the series
    cancellation_status: Mapped[str] = mapped_column(String(20), default="none", nullable=False)  # none|partial|complete
    last_cancelled_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    bookings: Mapped[list["Booking"]] = relationship("Booking", back_populates="recurrence_group")


# ─────────────────────────────────────────────────────────────────────────────
# Bookings
# ─────────────────────────────────────────────────────────────────────────────

class Booking(Base):
    __tablename__ = "bookings"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="RESTRICT"), nullable=False)
    organizer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    recurrence_group_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("recurrence_groups.id", ondelete="SET NULL"))
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[Optional[str]] = mapped_column(Text)
    start_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    end_time: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="confirmed")  # confirmed|cancelled|pending
    meeting_type: Mapped[Optional[str]] = mapped_column(String(50))
    importance: Mapped[Optional[str]] = mapped_column(String(20))
    attendee_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    vc_platform: Mapped[Optional[str]] = mapped_column(String(30))
    vc_link: Mapped[Optional[str]] = mapped_column(Text)
    outlook_event_id: Mapped[Optional[str]] = mapped_column(String(255))
    teams_meeting_id: Mapped[Optional[str]] = mapped_column(String(255))
    checked_in_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    auto_released_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    recurrence_metadata: Mapped[Optional[dict]] = mapped_column(JSONB)  # {frequency, interval, until, days}
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    room: Mapped["Room"] = relationship("Room", back_populates="bookings")
    organizer: Mapped["User"] = relationship("User", foreign_keys=[organizer_id])
    recurrence_group: Mapped[Optional["RecurrenceGroup"]] = relationship("RecurrenceGroup", back_populates="bookings")
    participants: Mapped[list["BookingParticipant"]] = relationship("BookingParticipant", back_populates="booking", cascade="all, delete-orphan")
    guests: Mapped[list["Guest"]] = relationship("Guest", back_populates="booking")
    feedback: Mapped[list["MeetingFeedback"]] = relationship("MeetingFeedback", back_populates="booking")


class BookingParticipant(Base):
    __tablename__ = "booking_participants"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    booking_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    role: Mapped[str] = mapped_column(String(20), default="attendee")  # organizer|attendee|optional
    attendance_status: Mapped[str] = mapped_column(String(20), default="invited")  # invited|accepted|declined|no_show|attended
    added_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    booking: Mapped["Booking"] = relationship("Booking", back_populates="participants")
    user: Mapped["User"] = relationship("User")


# ─────────────────────────────────────────────────────────────────────────────
# Guests
# ─────────────────────────────────────────────────────────────────────────────

class Guest(Base):
    __tablename__ = "guests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    booking_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False)
    name: Mapped[str] = mapped_column(String(255), nullable=False)
    email: Mapped[str] = mapped_column(String(255), nullable=False)
    company: Mapped[Optional[str]] = mapped_column(String(255))
    nda_required: Mapped[bool] = mapped_column(Boolean, default=False)
    nda_sent_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    nda_signed_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    nda_document_url: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    booking: Mapped["Booking"] = relationship("Booking", back_populates="guests")


class VisitorBadge(Base):
    __tablename__ = "visitor_badges"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    guest_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("guests.id", ondelete="CASCADE"), nullable=False)
    badge_number: Mapped[str] = mapped_column(String(50), unique=True, nullable=False)
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    returned_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))

    guest: Mapped["Guest"] = relationship("Guest")


class VisitorCheckin(Base):
    __tablename__ = "visitor_checkins"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    guest_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("guests.id", ondelete="CASCADE"), nullable=False)
    checked_in_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    checked_in_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))

    guest: Mapped["Guest"] = relationship("Guest")


# ─────────────────────────────────────────────────────────────────────────────
# Override Requests
# ─────────────────────────────────────────────────────────────────────────────

class OverrideRequest(Base):
    __tablename__ = "override_requests"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    requester_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="RESTRICT"), nullable=False)
    target_booking_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bookings.id", ondelete="RESTRICT"), nullable=False)
    requested_start: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    requested_end: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    reason: Mapped[Optional[str]] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(30), nullable=False, default="pending")
    # Changed to JSONB array to support multiple escalation targets
    escalated_to: Mapped[Optional[list]] = mapped_column(JSONB)  # [uuid, ...]
    escalation_level: Mapped[int] = mapped_column(Integer, default=0)
    sla_deadline: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    original_organizer_hierarchy_level: Mapped[Optional[int]] = mapped_column(Integer)
    resolved_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    requester: Mapped["User"] = relationship("User", foreign_keys=[requester_id])
    target_booking: Mapped["Booking"] = relationship("Booking", foreign_keys=[target_booking_id])


# ─────────────────────────────────────────────────────────────────────────────
# Notifications
# ─────────────────────────────────────────────────────────────────────────────

class Notification(Base):
    __tablename__ = "notifications"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    recipient_user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    body: Mapped[Optional[str]] = mapped_column(Text)
    payload: Mapped[Optional[dict]] = mapped_column(JSONB)
    read: Mapped[bool] = mapped_column(Boolean, default=False, nullable=False)
    email_status: Mapped[str] = mapped_column(String(20), default="pending")  # pending|sent|failed|skipped
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    recipient: Mapped["User"] = relationship("User")


class NotificationPreference(Base):
    __tablename__ = "notification_preferences"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="CASCADE"), nullable=False)
    event_type: Mapped[str] = mapped_column(String(50), nullable=False)
    in_app: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)
    email: Mapped[bool] = mapped_column(Boolean, default=True, nullable=False)

    __table_args__ = (UniqueConstraint("user_id", "event_type", name="uq_notif_pref_user_event"),)

    user: Mapped["User"] = relationship("User", back_populates="notification_preferences")


# ─────────────────────────────────────────────────────────────────────────────
# Meeting Feedback
# ─────────────────────────────────────────────────────────────────────────────

class MeetingFeedback(Base):
    __tablename__ = "meeting_feedback"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    booking_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("bookings.id", ondelete="CASCADE"), nullable=False)
    reviewer_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    room_rating: Mapped[Optional[int]] = mapped_column(Integer)
    equipment_rating: Mapped[Optional[int]] = mapped_column(Integer)
    comments: Mapped[Optional[str]] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    booking: Mapped["Booking"] = relationship("Booking", back_populates="feedback")
    reviewer: Mapped[Optional["User"]] = relationship("User")


# ─────────────────────────────────────────────────────────────────────────────
# Audit Log
# ─────────────────────────────────────────────────────────────────────────────

class AuditLog(Base):
    __tablename__ = "audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    # ON DELETE SET NULL — audit records survive user deletion (DSAR anonymisation)
    actor_user_id: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    action: Mapped[str] = mapped_column(String(100), nullable=False)
    entity_type: Mapped[Optional[str]] = mapped_column(String(50))
    entity_id: Mapped[Optional[uuid.UUID]] = mapped_column(UUID(as_uuid=True))
    changes: Mapped[Optional[dict]] = mapped_column(JSONB)
    ip_address: Mapped[Optional[str]] = mapped_column(String(45))  # IPv6 max len
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    actor: Mapped[Optional["User"]] = relationship("User", foreign_keys=[actor_user_id])


# ─────────────────────────────────────────────────────────────────────────────
# Admin / System tables
# ─────────────────────────────────────────────────────────────────────────────

class EscalationConfig(Base):
    """Singleton table — only one row should exist."""
    __tablename__ = "escalation_config"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, default=1)
    sla_response_minutes: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    levels: Mapped[list] = mapped_column(JSONB, default=list)  # [{level, notify_roles, auto_resolve}]
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())


class SensorEvent(Base):
    __tablename__ = "sensor_events"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    room_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("rooms.id", ondelete="CASCADE"), nullable=False)
    occupied: Mapped[bool] = mapped_column(Boolean, nullable=False)
    idempotency_key: Mapped[Optional[str]] = mapped_column(String(255), unique=True)
    ts: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())

    room: Mapped["Room"] = relationship("Room")


class ServiceAccount(Base):
    __tablename__ = "service_accounts"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(100), unique=True, nullable=False)
    token_hash: Mapped[str] = mapped_column(String(64), nullable=False)  # SHA-256 hex
    scopes: Mapped[list] = mapped_column(JSONB, default=list)
    last_used_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[Optional[uuid.UUID]] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"))
    deactivated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class Integration(Base):
    __tablename__ = "integrations"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    provider: Mapped[str] = mapped_column(String(50), nullable=False)  # zoom|teams|slack|etc
    type: Mapped[str] = mapped_column(String(50), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, default=True)
    encrypted_credentials: Mapped[Optional[str]] = mapped_column(Text)  # Fernet encrypted JSON
    deactivated_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())

    __table_args__ = (UniqueConstraint("provider", "type", name="uq_integration_provider_type"),)


class CostBand(Base):
    __tablename__ = "cost_bands"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    role_id: Mapped[uuid.UUID] = mapped_column(ForeignKey("roles.id", ondelete="CASCADE"), nullable=False)
    band_label: Mapped[str] = mapped_column(String(50), nullable=False)
    cost_per_hour: Mapped[Numeric] = mapped_column(Numeric(10, 2), nullable=False)

    role: Mapped["Role"] = relationship("Role", back_populates="cost_bands")


class ExportJob(Base):
    __tablename__ = "export_jobs"

    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    type: Mapped[str] = mapped_column(String(50), nullable=False)  # analytics|privacy
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="pending")  # pending|processing|ready|failed
    format: Mapped[str] = mapped_column(String(10), nullable=False, default="csv")  # csv|xlsx
    requested_by: Mapped[uuid.UUID] = mapped_column(ForeignKey("users.id", ondelete="SET NULL"), nullable=True)
    download_url: Mapped[Optional[str]] = mapped_column(Text)
    expires_at: Mapped[Optional[datetime]] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now(), onupdate=func.now())
