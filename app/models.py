"""SQLAlchemy 2.0 models.

Every business table carries the platform-wide columns:
id (UUID), org_id, site_id, created_at, created_by, updated_at, deleted_at (soft delete).
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Enum,
    ForeignKey,
    Index,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID as PGUUID
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


def new_uuid() -> uuid.UUID:
    return uuid.uuid4()


class Base(DeclarativeBase):
    pass


class TimestampMixin:
    org_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    site_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)
    created_by: Mapped[str] = mapped_column(String(64), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow, onupdate=utcnow)
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)


# native enums with safe string values (no PG type creation, portable across fresh resets)
PROJECT_STATUS = Enum(
    "draft", "ready", "published", "archived",
    name="ip_project_status", native_enum=False, validate_strings=True, length=16,
)
FLAG_TYPE = Enum(
    "personal_info", "third_party_brand", "copyright", "medical_claim", "financial_claim", "other",
    name="ip_sensitive_flag_type", native_enum=False, validate_strings=True, length=24,
)
FLAG_STATUS = Enum(
    "pending", "keep", "remove", "need_license",
    name="ip_sensitive_flag_status", native_enum=False, validate_strings=True, length=16,
)
ASSET_TYPE = Enum(
    "chapter", "show_intro", "golden_quote", "clip_subtitle",
    name="ip_output_asset_type", native_enum=False, validate_strings=True, length=16,
)


class Project(Base, TimestampMixin):
    __tablename__ = "ip_projects"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_uuid)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    status: Mapped[str] = mapped_column(PROJECT_STATUS, nullable=False, default="draft")
    ready_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    flags: Mapped[list["SensitiveFlag"]] = relationship(back_populates="project")
    assets: Mapped[list["OutputAsset"]] = relationship(back_populates="project")

    __table_args__ = (Index("ix_ip_projects_org_status", "org_id", "status"),)


class SensitivityRule(Base, TimestampMixin):
    """Configurable disposition requirement per flag type (look-up table, org scoped)."""

    __tablename__ = "ip_sensitivity_rules"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_uuid)
    flag_type: Mapped[str] = mapped_column(FLAG_TYPE, nullable=False)
    require_disposition: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    description: Mapped[str | None] = mapped_column(String(200), nullable=True)

    __table_args__ = (UniqueConstraint("org_id", "flag_type", "site_id", name="uq_rule_org_type_site"),)


class SensitiveFlag(Base, TimestampMixin):
    __tablename__ = "ip_sensitive_flags"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("ip_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fragment_text: Mapped[str] = mapped_column(Text, nullable=False)
    flag_type: Mapped[str] = mapped_column(FLAG_TYPE, nullable=False)
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="auto")
    context_before: Mapped[str] = mapped_column(Text, nullable=False, default="")
    context_after: Mapped[str] = mapped_column(Text, nullable=False, default="")
    disposition: Mapped[str] = mapped_column(FLAG_STATUS, nullable=False, default="pending")
    disposition_note: Mapped[str | None] = mapped_column(Text, nullable=True)
    disposed_by: Mapped[str | None] = mapped_column(String(64), nullable=True)
    disposed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)
    version: Mapped[int] = mapped_column(nullable=False, default=1)

    project: Mapped[Project] = relationship(back_populates="flags")

    __table_args__ = (Index("ix_ip_flags_project_disposition", "project_id", "disposition"),)


class OutputAsset(Base, TimestampMixin):
    """Chapter / show intro / golden quote / clip subtitle produced from a project."""

    __tablename__ = "ip_output_assets"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(
        PGUUID(as_uuid=True), ForeignKey("ip_projects.id", ondelete="CASCADE"), nullable=False, index=True
    )
    asset_type: Mapped[str] = mapped_column(ASSET_TYPE, nullable=False)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    content: Mapped[str] = mapped_column(Text, nullable=False)
    is_stale: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    stale_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    stale_hits: Mapped[list[dict[str, Any]] | None] = mapped_column(JSONB, nullable=True)
    stale_checked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True), nullable=True)

    project: Mapped[Project] = relationship(back_populates="assets")

    __table_args__ = (Index("ix_ip_assets_project_stale", "project_id", "is_stale"),)


class FlagAuditLog(Base, TimestampMixin):
    """Append-only audit trail. Deliberately has no relationship to the flag row so that
    history survives even if the flag itself is soft-deleted."""

    __tablename__ = "ip_flag_audit_logs"

    id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), primary_key=True, default=new_uuid)
    project_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    flag_id: Mapped[uuid.UUID] = mapped_column(PGUUID(as_uuid=True), nullable=False, index=True)
    action: Mapped[str] = mapped_column(String(32), nullable=False)
    actor_id: Mapped[str] = mapped_column(String(64), nullable=False)
    actor_role: Mapped[str] = mapped_column(String(32), nullable=False)
    status_before: Mapped[str | None] = mapped_column(String(16), nullable=True)
    status_after: Mapped[str | None] = mapped_column(String(16), nullable=True)
    note: Mapped[str | None] = mapped_column(Text, nullable=True)
    detail: Mapped[dict[str, Any] | None] = mapped_column(JSONB, nullable=True)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False, default=utcnow)

    __table_args__ = (Index("ix_ip_audit_flag_time", "flag_id", "occurred_at"),)