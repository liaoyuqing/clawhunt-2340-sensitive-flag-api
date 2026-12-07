from __future__ import annotations

import uuid
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.db import get_db
from app.iam import ActorDep, PolicyDep
from app.models import Project, SensitiveFlag
from app.schemas import (
    AuditListOut,
    DisposeOut,
    FlagDisposeRequest,
    FlagListOut,
    FlagOut,
    SensitiveFlagCreate,
)
from app.services import stale
from app.services.audit import write_audit
from app.services.readiness import status_counts
from app.services.state_machine import ActorContext, TransitionError, validate_transition
from app.services.textmatch import context_of, find_fragment

router = APIRouter(prefix="/api/ip", tags=["sensitive-flags"])


def _transition_http(err: TransitionError) -> HTTPException:
    detail: dict = {"code": err.code, "message": err.message, **err.extra}
    if err.code == "supervisor_role_required":
        return HTTPException(status.HTTP_403_FORBIDDEN, detail=detail)
    if err.code == "invalid_disposition_transition":
        return HTTPException(status.HTTP_409_CONFLICT, detail=detail)
    return HTTPException(status.HTTP_422_UNPROCESSABLE_ENTITY, detail=detail)


def get_flag_or_404(db: Session, flag_id: uuid.UUID) -> SensitiveFlag:
    flag = db.get(SensitiveFlag, flag_id)
    if flag is None or flag.deleted_at is not None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"code": "flag_not_found", "message": "sensitive flag not found"},
        )
    return flag


def get_project_or_404(db: Session, project_id: uuid.UUID) -> Project:
    project = db.get(Project, project_id)
    if project is None or project.deleted_at is not None:
        raise HTTPException(
            status.HTTP_404_NOT_FOUND,
            detail={"code": "project_not_found", "message": "project not found"},
        )
    return project


@router.get(
    "/projects/{project_id}/sensitive-flags",
    response_model=FlagListOut,
    summary="List sensitive flags of a project",
)
def list_flags(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    disposition: Annotated[str | None, Query(pattern="^(pending|keep|remove|need_license)$")] = None,
    flag_type: Annotated[
        str | None,
        Query(pattern="^(personal_info|third_party_brand|copyright|medical_claim|financial_claim|other)$"),
    ] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> FlagListOut:
    """List the flags of a project. Every item carries the original fragment plus the text
    immediately before and after it (``context_before`` / ``context_after``)."""
    get_project_or_404(db, project_id)
    conds = [SensitiveFlag.project_id == project_id, SensitiveFlag.deleted_at.is_(None)]
    if disposition:
        conds.append(SensitiveFlag.disposition == disposition)
    if flag_type:
        conds.append(SensitiveFlag.flag_type == flag_type)
    total = db.scalar(select(func.count()).select_from(SensitiveFlag).where(*conds)) or 0
    rows = db.scalars(
        select(SensitiveFlag)
        .where(*conds)
        .order_by(SensitiveFlag.created_at, SensitiveFlag.id)
        .offset(offset)
        .limit(limit)
    ).all()
    return FlagListOut(
        items=[FlagOut.model_validate(r) for r in rows],
        total=int(total),
        counts=status_counts(db, project_id),
    )


@router.post(
    "/projects/{project_id}/sensitive-flags",
    response_model=FlagOut,
    status_code=status.HTTP_201_CREATED,
    summary="Add a sensitive flag manually",
    responses={
        401: {"description": "X-Actor-Id header missing (IAM stub)"},
        403: {"description": "Caller lacks the content editor role"},
        404: {"description": "Project not found"},
        422: {"description": "Invalid flag payload"},
    },
)
def create_flag(
    project_id: uuid.UUID,
    body: SensitiveFlagCreate,
    actor: ActorDep,
    policy: PolicyDep,
    db: Session = Depends(get_db),
) -> FlagOut:
    """Manual flag entry for cases the automated detector missed."""
    if not policy.can_dispose_flag(actor):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"code": "role_forbidden", "message": "content editor role required"},
        )
    project = get_project_or_404(db, project_id)
    flag = SensitiveFlag(
        org_id=project.org_id,
        site_id=project.site_id,
        created_by=actor.actor_id,
        project_id=project.id,
        fragment_text=body.fragment_text,
        flag_type=body.flag_type,
        source="manual",
        context_before=body.context_before,
        context_after=body.context_after,
        disposition="pending",
    )
    db.add(flag)
    db.flush()
    log = write_audit(
        db,
        project_id=project.id,
        flag_id=flag.id,
        action="flag_created",
        actor=actor,
        status_before=None,
        status_after="pending",
        note=body.note,
        org_id=project.org_id,
        site_id=project.site_id,
        detail={"source": "manual", "flag_type": body.flag_type},
    )
    db.commit()
    db.refresh(flag)
    db.refresh(log)
    return FlagOut.model_validate(flag)


@router.post(
    "/sensitive-flags/{flag_id}/dispose",
    response_model=DisposeOut,
    summary="Dispose a sensitive flag (keep / remove / need_license)",
    responses={
        401: {"description": "X-Actor-Id header missing (IAM stub)"},
        403: {"description": "Supervisor role required for need_license -> keep (detail.code=supervisor_role_required)"},
        404: {"description": "Flag not found"},
        409: {"description": "Transition not allowed from the current disposition (detail.allowed lists valid targets)"},
        422: {"description": "Unknown disposition, or note missing / shorter than 5 characters for keep & need_license"},
    },
)
def dispose_flag(
    flag_id: uuid.UUID,
    body: FlagDisposeRequest,
    actor: ActorDep,
    policy: PolicyDep,
    db: Session = Depends(get_db),
) -> DisposeOut:
    """Move a flag through the state machine, write an audit row and re-run the stale sentinel.

    * ``pending -> keep | remove | need_license``  (content editor)
    * ``need_license -> keep``                     (supervisor only)
    """
    flag = get_flag_or_404(db, flag_id)
    if not policy.can_dispose_flag(actor):
        raise HTTPException(
            status.HTTP_403_FORBIDDEN,
            detail={"code": "role_forbidden", "message": "content editor role required"},
        )
    # A content editor may never take the licence confirmation edge, even if the state matches.
    if flag.disposition == "need_license" and body.disposition == "keep" and not policy.can_confirm_license(actor):
        raise _transition_http(
            TransitionError(
                "supervisor_role_required",
                "only a supervisor may confirm a licence and move a flag from need_license to keep",
                required_role="supervisor",
            )
        )
    before = flag.disposition
    before_stale = {a.id for a in stale.recheck_project(db, flag.project_id) if a.is_stale}
    try:
        validate_transition(before, body.disposition, body.note, ActorContext(is_supervisor=policy.can_confirm_license(actor)))
    except TransitionError as err:
        raise _transition_http(err) from err

    flag.disposition = body.disposition
    flag.disposition_note = body.note
    flag.disposed_by = actor.actor_id
    from app.models import utcnow

    flag.disposed_at = utcnow()
    flag.version = flag.version + 1
    db.flush()

    assets = stale.recheck_project(db, flag.project_id)
    after_stale = {a.id for a in assets if a.is_stale}
    marked = sorted(after_stale - before_stale)
    cleared = sorted(before_stale - after_stale)
    log = write_audit(
        db,
        project_id=flag.project_id,
        flag_id=flag.id,
        action="disposed",
        actor=actor,
        status_before=before,
        status_after=flag.disposition,
        note=body.note,
        org_id=flag.org_id,
        site_id=flag.site_id,
        detail={
            "fragment_text": flag.fragment_text,
            "flag_type": flag.flag_type,
            "stale_assets_marked": [str(x) for x in marked],
            "stale_assets_cleared": [str(x) for x in cleared],
        },
    )
    db.commit()
    db.refresh(flag)
    db.refresh(log)
    return DisposeOut(
        flag=FlagOut.model_validate(flag),
        previous_disposition=before,
        stale_assets_marked=marked,
        stale_assets_cleared=cleared,
        audit_log_id=log.id,
    )