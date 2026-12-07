"""Audit trail writer. One row per disposition / stale re-evaluation, append only."""
from __future__ import annotations

import uuid
from typing import Any

from sqlalchemy.orm import Session

from app.iam import Actor
from app.models import FlagAuditLog, utcnow


def write_audit(
    db: Session,
    *,
    project_id: uuid.UUID,
    flag_id: uuid.UUID,
    action: str,
    actor: Actor | None,
    status_before: str | None,
    status_after: str | None,
    note: str | None,
    org_id: uuid.UUID,
    site_id: uuid.UUID,
    detail: dict[str, Any] | None = None,
) -> FlagAuditLog:
    row = FlagAuditLog(
        org_id=org_id,
        site_id=site_id,
        created_by=actor.actor_id if actor else "system",
        project_id=project_id,
        flag_id=flag_id,
        action=action,
        actor_id=actor.actor_id if actor else "system",
        actor_role=actor.primary_role if actor else "system",
        status_before=status_before,
        status_after=status_after,
        note=note,
        detail=detail,
        occurred_at=utcnow(),
    )
    db.add(row)
    return row