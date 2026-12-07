"""Test fixtures.

DB contract (deliberate): the suite talks to a real PostgreSQL 16 database and ONLY through
the ``TEST_DATABASE_URL`` environment variable. There is no SQLite fallback: when the variable
is absent the whole module tree is skipped with a printed reason, so a green run always means
the tests really executed against PostgreSQL.

Isolation: every run works inside its own freshly created schema (``ip_test_<hex>``) and the
schema is dropped at the end, so a shared test database is left untouched.
"""
from __future__ import annotations

import os
import uuid

import pytest

TEST_URL = (os.environ.get("TEST_DATABASE_URL") or "").strip()

if not TEST_URL:
    pytest.skip(
        "TEST_DATABASE_URL is not set: refusing to fall back to SQLite; export a PostgreSQL 16 URL to run",
        allow_module_level=True,
    )
if not TEST_URL.startswith("postgresql+psycopg://"):
    pytest.skip(
        "TEST_DATABASE_URL must use the psycopg v3 driver (postgresql+psycopg://...)",
        allow_module_level=True,
    )

from alembic import command  # noqa: E402
from alembic.config import Config  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import create_engine, text  # noqa: E402
from sqlalchemy.orm import Session, sessionmaker  # noqa: E402

from app.config import Settings  # noqa: E402
from app.db import make_session_factory  # noqa: E402
from app.iam import StubIamPolicy, configure_policy  # noqa: E402
from app.main import create_app  # noqa: E402
from app.models import OutputAsset, Project  # noqa: E402

SCHEMA = f"ip_test_{uuid.uuid4().hex[:10]}"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def _schema_url(base: str, schema: str) -> str:
    sep = "&" if "?" in base else "?"
    return f"{base}{sep}options=-csearch_path%3D{schema}"


@pytest.fixture(scope="session")
def admin_engine():
    engine = create_engine(TEST_URL, isolation_level="AUTOCOMMIT")
    with engine.connect() as conn:
        conn.execute(text(f"CREATE SCHEMA {SCHEMA}"))
    yield engine
    with engine.connect() as conn:
        conn.execute(text(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE"))
    engine.dispose()


@pytest.fixture(scope="session")
def migrated(admin_engine):
    """Run the project migrations (alembic upgrade head) inside the throw-away schema."""
    cfg = Config(os.path.join(ROOT, "alembic.ini"))
    cfg.set_main_option("script_location", os.path.join(ROOT, "alembic"))
    old = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = _schema_url(TEST_URL, SCHEMA)
    try:
        command.upgrade(cfg, "head")
    finally:
        if old is None:
            os.environ.pop("DATABASE_URL", None)
        else:
            os.environ["DATABASE_URL"] = old
    engine = create_engine(_schema_url(TEST_URL, SCHEMA), pool_pre_ping=True)
    yield engine
    engine.dispose()


@pytest.fixture()
def db_engine(migrated, admin_engine):
    # each test starts from an empty data set (tables themselves are kept)
    with admin_engine.connect() as conn:
        for table in ("ip_flag_audit_logs", "ip_output_assets", "ip_sensitive_flags", "ip_sensitivity_rules", "ip_projects"):
            conn.execute(text(f"TRUNCATE {SCHEMA}.{table} CASCADE"))
    yield migrated


@pytest.fixture()
def session_factory(db_engine) -> sessionmaker[Session]:
    return make_session_factory(db_engine)


@pytest.fixture()
def settings() -> Settings:
    return Settings(database_url=_schema_url(TEST_URL, SCHEMA), iam_mode="stub", release_gate_blocking="both")


@pytest.fixture()
def client(settings) -> TestClient:
    configure_policy(StubIamPolicy(()))
    app = create_app(settings)
    with TestClient(app) as c:
        yield c


EDITOR = {"X-Actor-Id": "u-editor-01", "X-Actor-Role": "content_editor"}
SUPERVISOR = {"X-Actor-Id": "u-sup-01", "X-Actor-Role": "supervisor"}


@pytest.fixture()
def seed(session_factory):
    """Factory: seed(flags=[...], assets=[...]) -> (project_id, [flag_ids], [asset_ids])."""

    def _seed(flags=None, assets=None, status="draft") -> tuple[uuid.UUID, list, list]:
        org = uuid.uuid4()
        site = uuid.uuid4()
        session = session_factory()
        try:
            project = Project(
                org_id=org,
                site_id=site,
                created_by="u-seed",
                title="会员空间播客第 12 期",
                status=status,
            )
            session.add(project)
            session.flush()
            flag_ids = []
            for spec in flags or []:
                from app.models import SensitiveFlag

                f = SensitiveFlag(
                    org_id=org,
                    site_id=site,
                    created_by="u-detector",
                    project_id=project.id,
                    fragment_text=spec["fragment_text"],
                    flag_type=spec.get("flag_type", "personal_info"),
                    source=spec.get("source", "auto"),
                    context_before=spec.get("context_before", ""),
                    context_after=spec.get("context_after", ""),
                )
                session.add(f)
                session.flush()
                flag_ids.append(f.id)
            asset_ids = []
            for spec in assets or []:
                a = OutputAsset(
                    org_id=org,
                    site_id=site,
                    created_by="u-producer",
                    project_id=project.id,
                    asset_type=spec.get("asset_type", "golden_quote"),
                    title=spec.get("title", "golden quote"),
                    content=spec["content"],
                )
                session.add(a)
                session.flush()
                asset_ids.append(a.id)
            session.commit()
            return project.id, flag_ids, asset_ids
        finally:
            session.close()

    return _seed