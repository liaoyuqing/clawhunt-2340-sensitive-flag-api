"""Runtime configuration. Every value comes from environment variables only."""
from __future__ import annotations

import os
from dataclasses import dataclass

from fastapi import Request


@dataclass(frozen=True)
class Settings:
    database_url: str = ""
    iam_mode: str = "stub"
    iam_base_url: str = ""
    iam_stub_roles: tuple[str, ...] = ()
    release_gate_blocking: str = "both"
    flag_context_chars: int = 30

    @classmethod
    def from_env(cls, env: dict | None = None) -> "Settings":
        e = os.environ if env is None else env
        raw_roles = e.get("IAM_STUB_ROLES", "")
        roles = tuple(p.strip() for p in raw_roles.split(",") if p.strip())
        gate = e.get("RELEASE_GATE_BLOCKING", "both").strip().lower()
        if gate not in {"both", "pending_only"}:
            gate = "both"
        try:
            ctx = max(0, int(e.get("FLAG_CONTEXT_CHARS", "30")))
        except ValueError:
            ctx = 30
        return cls(
            database_url=e.get("DATABASE_URL", ""),
            iam_mode=e.get("IAM_MODE", "stub").strip().lower(),
            iam_base_url=e.get("IAM_BASE_URL", ""),
            iam_stub_roles=roles,
            release_gate_blocking=gate,
            flag_context_chars=ctx,
        )

    def blocking_statuses(self) -> tuple[str, ...]:
        if self.release_gate_blocking == "pending_only":
            return ("pending",)
        return ("pending", "need_license")


def get_settings(request: Request) -> Settings:
    return getattr(request.app.state, "settings", None) or Settings.from_env()