"""Application factory. Configuration is read from environment variables at create_app() time."""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI

from app import __version__
from app.config import Settings
from app.db import make_engine, make_session_factory
from app.iam import StubIamPolicy, configure_policy
from app.routers import audit, projects, sensitive_flags

DESCRIPTION = """
Sensitive-flag disposition API for the member-space IP content assistant.

* Flags carry the original fragment and its surrounding context.
* Disposition state machine: ``pending -> keep | remove | need_license``; ``need_license -> keep`` is supervisor-only.
* Removing a fragment marks every output asset that still contains it as ``is_stale=true``.
* ``PATCH /api/ip/projects/{id}`` refuses ``ready``/``published`` with 409 + ``unresolved_count``
  while ``pending`` or ``need_license`` flags remain.
* Every disposal is written to an append-only audit log.
"""


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()

    engine = make_engine(settings.database_url, pool_size=5, max_overflow=5) if settings.database_url else None

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        yield
        if engine is not None:
            engine.dispose()

    app = FastAPI(
        title="IP Sensitive Flag Disposition API",
        version=__version__,
        description=DESCRIPTION,
        lifespan=lifespan,
        openapi_tags=[
            {"name": "sensitive-flags", "description": "List, create and dispose sensitive flags"},
            {"name": "projects", "description": "Project status and release gate"},
            {"name": "audit", "description": "Disposal audit trail"},
            {"name": "ops", "description": "Health"},
        ],
    )
    app.state.settings = settings

    if settings.iam_mode == "stub":
        configure_policy(StubIamPolicy(settings.iam_stub_roles))

    if engine is not None:
        app.state.engine = engine
        app.state.session_factory = make_session_factory(engine)

    app.include_router(sensitive_flags.router)
    app.include_router(projects.router)
    app.include_router(audit.router)

    @app.get("/healthz", tags=["ops"], summary="Liveness")
    def healthz() -> dict:
        return {"status": "ok", "version": __version__}

    return app


app = create_app()