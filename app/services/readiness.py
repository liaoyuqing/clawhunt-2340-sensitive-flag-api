"""Release-readiness gate.

A project can only move to ``ready`` while no blocking flag exists. Blocking statuses come from
``RELEASE_GATE_BLOCKING`` (default: pending + need_license). The 409 body reports the counts:

    {"code": "project_not_ready", ...
     "unresolved_count": 3, "pending_count": 2, "need_license_count": 1,
     "status_counts": {"pending": 2, "need_license": 1}}
"""
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import SensitiveFlag


def status_counts(db: Session, project_id: uuid.UUID) -> dict[str, int]:
    stmt = (
        select(SensitiveFlag.disposition, func.count())
        .where(SensitiveFlag.project_id == project_id, SensitiveFlag.deleted_at.is_(None))
        .group_by(SensitiveFlag.disposition)
    )
    counts = {"pending": 0, "keep": 0, "remove": 0, "need_license": 0}
    for disposition, n in db.execute(stmt).all():
        counts[str(disposition)] = int(n)
    return counts


def unresolved_counts(db: Session, project_id: uuid.UUID, blocking: tuple[str, ...]) -> dict:
    counts = status_counts(db, project_id)
    per_status = {s: counts.get(s, 0) for s in blocking}
    return {
        "unresolved_count": sum(per_status.values()),
        "pending_count": counts.get("pending", 0),
        "need_license_count": counts.get("need_license", 0),
        "status_counts": per_status,
        "blocking_statuses": list(blocking),
    }


def readiness(db: Session, project_id: uuid.UUID, blocking: tuple[str, ...]) -> dict:
    info = unresolved_counts(db, project_id, blocking)
    info["ready"] = info["unresolved_count"] == 0
    return info