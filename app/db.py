"""Engine/session helpers. No connection is opened at import time."""
from __future__ import annotations

from collections.abc import Iterator

from fastapi import Request
from sqlalchemy import create_engine
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker


def make_engine(url: str, **kwargs) -> Engine:
    if not url:
        raise RuntimeError("DATABASE_URL is not set; configuration is read from environment variables only")
    opts: dict = {"pool_pre_ping": True}
    opts.update(kwargs)
    return create_engine(url, **opts)


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def get_db(request: Request) -> Iterator[Session]:
    factory = getattr(request.app.state, "session_factory", None)
    if factory is None:
        raise RuntimeError("database is not configured (DATABASE_URL is empty)")
    db: Session = factory()
    try:
        yield db
    finally:
        db.close()