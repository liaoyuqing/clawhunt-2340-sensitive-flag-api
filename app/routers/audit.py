from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.models import FlagAuditLog
from app.schemas import AuditListOut, AuditLogOut

router = APIRouter(prefix="/api/ip", tags=["audit"])


@router.get(
    "/projects/{project_id}/flag-audit-logs",
    response_model=AuditListOut,
    summary="Audit trail of sensitive flag disposals",
)
def list_audit_logs(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    flag_id: uuid.UUID | None = None,
    action: Annotated[str | None, Query(pattern="^(disposed|flag_created)$")] = None,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> AuditListOut:
    """Who changed which flag, from which status to which status and when (append only)."""
    conds = [FlagAuditLog.project_id == project_id]
    if flag_id:
        conds.append(FlagAuditLog.flag_id == flag_id)
    if action:
        conds.append(FlagAuditLog.action == action)
    total = db.scalar(select(func.count()).select_from(FlagAuditLog).where(*conds)) or 0
    rows = db.scalars(
        select(FlagAuditLog)
        .where(*conds)
        .order_by(FlagAuditLog.occurred_at.desc(), FlagAuditLog.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return AuditListOut(items=[AuditLogOut.model_validate(r) for r in rows], total=int(total))