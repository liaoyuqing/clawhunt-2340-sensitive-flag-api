from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.config import Settings, get_settings
from app.db import get_db
from app.iam import ActorDep
from app.models import OutputAsset, Project, utcnow
from app.schemas import AssetOut, NotReadyError, ProjectOut, ProjectPatchRequest, ReadinessOut
from app.services import stale
from app.services.readiness import readiness, unresolved_counts
from app.routers.sensitive_flags import get_project_or_404

router = APIRouter(prefix="/api/ip", tags=["projects"])


def _stale_count(db: Session, project_id: uuid.UUID) -> int:
    return db.scalar(
        select(func.count())
        .select_from(OutputAsset)
        .where(
            OutputAsset.project_id == project_id,
            OutputAsset.deleted_at.is_(None),
            OutputAsset.is_stale.is_(True),
        )
    ) or 0


@router.get("/projects/{project_id}", response_model=ProjectOut, summary="Get one project")
def get_project(project_id: uuid.UUID, db: Session = Depends(get_db)) -> ProjectOut:
    return ProjectOut.model_validate(get_project_or_404(db, project_id))


@router.get("/projects/{project_id}/readiness", response_model=ReadinessOut, summary="Release readiness")
def get_readiness(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ReadinessOut:
    """Same numbers the PATCH gate uses; lets the workbench show the blocker list."""
    get_project_or_404(db, project_id)
    info = readiness(db, project_id, settings.blocking_statuses())
    assets = stale.recheck_project(db, project_id)
    info["stale_asset_count"] = sum(1 for a in assets if a.is_stale)
    db.commit()
    return ReadinessOut(project_id=project_id, **info)


@router.patch(
    "/projects/{project_id}",
    response_model=ProjectOut,
    responses={
        403: {"description": "Identity unknown to IAM (detail.code=iam_unknown_role)"},
        404: {"description": "Project not found"},
        409: {
            "model": NotReadyError,
            "description": "Unresolved sensitive flags (pending / need_license) block the transition",
        },
    },
    summary="Change project status (release gate on ready/published)",
)
def patch_project(
    project_id: uuid.UUID,
    body: ProjectPatchRequest,
    actor: ActorDep,
    db: Session = Depends(get_db),
    settings: Settings = Depends(get_settings),
) -> ProjectOut:
    """Moving a project to ``ready`` (or ``published``) is rejected with **409** while the project
    still has ``pending`` or ``need_license`` flags. The 409 detail carries ``unresolved_count``,
    ``pending_count`` and ``need_license_count``."""
    project = get_project_or_404(db, project_id)
    if body.status in {"ready", "published"}:
        info = unresolved_counts(db, project_id, settings.blocking_statuses())
        if info["unresolved_count"] > 0:
            raise HTTPException(
                status.HTTP_409_CONFLICT,
                detail={
                    "code": "project_not_ready",
                    "message": "project has unresolved sensitive flags",
                    **info,
                },
            )
    project.status = body.status
    if body.status == "ready":
        project.ready_at = utcnow()
    db.commit()
    db.refresh(project)
    return ProjectOut.model_validate(project)


@router.get("/projects/{project_id}/assets", response_model=list[AssetOut], summary="Output assets with is_stale")
def list_assets(
    project_id: uuid.UUID,
    db: Session = Depends(get_db),
    is_stale_filter: bool | None = None,
) -> list[AssetOut]:
    get_project_or_404(db, project_id)
    stmt = select(OutputAsset).where(OutputAsset.project_id == project_id, OutputAsset.deleted_at.is_(None))
    if is_stale_filter is not None:
        stmt = stmt.where(OutputAsset.is_stale.is_(is_stale_filter))
    return [AssetOut.model_validate(a) for a in db.scalars(stmt.order_by(OutputAsset.created_at)).all()]