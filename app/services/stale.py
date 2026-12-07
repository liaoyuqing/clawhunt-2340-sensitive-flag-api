"""Stale-output sentinel.

Rule: when a flag is disposed as ``remove``, every output asset (chapter, show intro, golden
quote, clip subtitle) whose content still contains the removed fragment is marked
``is_stale = true`` with the matching positions recorded in ``stale_hits``.

When a flag is disposed to ``keep`` (including need_license -> keep after the licence is
confirmed) the sentinel re-runs over the project: an asset is cleared only when none of the
project's currently removed fragments appear in it any more, so one asset carrying two removed
fragments stays stale until both are handled.
"""
from __future__ import annotations

import uuid
from typing import Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import OutputAsset, SensitiveFlag, utcnow
from app.services.textmatch import find_fragment


def _removed_flags(db: Session, project_id: uuid.UUID) -> list[SensitiveFlag]:
    stmt = select(SensitiveFlag).where(
        SensitiveFlag.project_id == project_id,
        SensitiveFlag.deleted_at.is_(None),
        SensitiveFlag.disposition == "remove",
    )
    return list(db.scalars(stmt))


def scan_asset(asset: OutputAsset, removed: Iterable[SensitiveFlag]) -> list[dict]:
    hits: list[dict] = []
    for flag in removed:
        found = find_fragment(flag.fragment_text, asset.content)
        if found is None:
            continue
        start, end = found
        hits.append(
            {
                "flag_id": str(flag.id),
                "fragment": flag.fragment_text,
                "start": start,
                "end": end,
                "matched_text": asset.content[start:end],
            }
        )
    return hits


def _apply(asset: OutputAsset, removed: list[SensitiveFlag]) -> bool:
    hits = scan_asset(asset, removed)
    changed = bool(hits) != asset.is_stale or (hits and asset.stale_hits != hits)
    asset.is_stale = bool(hits)
    asset.stale_hits = hits or None
    asset.stale_reason = (
        "contains removed fragment(s): " + ", ".join(sorted({h["fragment"] for h in hits})) if hits else None
    )
    asset.stale_checked_at = utcnow()
    return bool(changed)


def recheck_project(db: Session, project_id: uuid.UUID) -> list[OutputAsset]:
    removed = _removed_flags(db, project_id)
    stmt = select(OutputAsset).where(
        OutputAsset.project_id == project_id,
        OutputAsset.deleted_at.is_(None),
    )
    assets = list(db.scalars(stmt.order_by(OutputAsset.created_at, OutputAsset.id)))
    for asset in assets:
        _apply(asset, removed)
    return assets