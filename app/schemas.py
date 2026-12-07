"""Request/response models (also the source of the generated OpenAPI document)."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.services.state_machine import NOTE_MIN_CHARS, NOTE_REQUIRED

Disposition = Literal["keep", "remove", "need_license"]
FlagType = Literal["personal_info", "third_party_brand", "copyright", "medical_claim", "financial_claim", "other"]
ProjectAction = Literal["ready", "publish"]


class SensitiveFlagCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fragment_text: Annotated[str, Field(min_length=1, max_length=2000, description="Text that must not leak to the public output")]
    flag_type: FlagType = Field(description="Category of the sensitive content")
    context_before: Annotated[str, Field(max_length=2000)] = ""
    context_after: Annotated[str, Field(max_length=2000)] = ""
    note: Annotated[str | None, Field(max_length=2000, description="Why the editor added the flag manually")] = None

    @field_validator("fragment_text")
    @classmethod
    def _not_blank(cls, v: str) -> str:
        if not v.strip():
            raise ValueError("fragment_text must not be blank")
        return v


class FlagDisposeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    disposition: Literal["keep", "remove", "need_license"] = Field(description="Target disposition")
    note: Annotated[str | None, Field(
        max_length=2000,
        description=f"Reason. Required for keep and need_license, stripped length >= {NOTE_MIN_CHARS}",
    )] = None

    @model_validator(mode="after")
    def _note_rule(self) -> "FlagDisposeRequest":
        if self.note is not None:
            self.note = self.note.strip()
        if self.disposition in NOTE_REQUIRED:
            if not self.note:
                raise ValueError(f"note is required when disposition is {self.disposition}")
            if len(self.note) < NOTE_MIN_CHARS:
                raise ValueError(f"note must contain at least {NOTE_MIN_CHARS} characters")
        return self


class FlagOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    fragment_text: str
    flag_type: str
    source: str
    context_before: str
    context_after: str
    disposition: str
    disposition_note: str | None
    disposed_by: str | None
    disposed_at: datetime | None
    version: int
    org_id: uuid.UUID
    site_id: uuid.UUID
    created_at: datetime
    created_by: str
    updated_at: datetime


class FlagListOut(BaseModel):
    items: list[FlagOut]
    total: int
    counts: dict[str, int]


class DisposeOut(BaseModel):
    flag: FlagOut
    previous_disposition: str
    stale_assets_marked: list[uuid.UUID]
    stale_assets_cleared: list[uuid.UUID]
    audit_log_id: uuid.UUID


class AuditLogOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    flag_id: uuid.UUID
    action: str
    actor_id: str
    actor_role: str
    status_before: str | None
    status_after: str | None
    note: str | None
    detail: dict | None
    occurred_at: datetime


class AuditListOut(BaseModel):
    items: list[AuditLogOut]
    total: int


class ProjectOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    title: str
    status: str
    ready_at: datetime | None
    org_id: uuid.UUID
    site_id: uuid.UUID
    created_at: datetime
    created_by: str
    updated_at: datetime


class ProjectPatchRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: Literal["draft", "ready", "published"] = Field(description="Requested lifecycle status")


class ReadinessOut(BaseModel):
    project_id: uuid.UUID
    ready: bool
    unresolved_count: int = Field(description="pending + need_license flags that block readiness")
    pending_count: int
    need_license_count: int
    status_counts: dict[str, int]
    blocking_statuses: list[str]
    stale_asset_count: int = Field(description="Output assets currently marked is_stale=true")


class NotReadyError(BaseModel):
    """409 body returned when a project is moved to ready/published while flags are unresolved."""

    detail: dict = Field(
        default_factory=lambda: {
            "code": "project_not_ready",
            "message": "project has unresolved sensitive flags",
            "unresolved_count": 0,
            "pending_count": 0,
            "need_license_count": 0,
            "status_counts": {"pending": 0, "need_license": 0},
        },
        description="Machine readable gate detail; unresolved_count is the field the UI shows",
    )


class AssetOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    project_id: uuid.UUID
    asset_type: str
    title: str
    content: str
    is_stale: bool
    stale_reason: str | None
    stale_hits: list[dict] | None
    stale_checked_at: datetime | None
