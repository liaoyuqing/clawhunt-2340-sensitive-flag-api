"""IAM port with a swappable implementation.

Real integration point (S2-IAM ticket): replace ``StubIamPolicy`` with an adapter that calls
the IAM service described by ``IAM_BASE_URL`` and returns an ``Actor``. Nothing else in the
codebase needs to change: routers depend on ``get_iam_policy`` (FastAPI dependency) and the
policy object is the only place that knows how an identity is authenticated.

Stub wire format (development / tests only):
    X-Actor-Id   : stable identity id, e.g. "u-editor-1"
    X-Actor-Role : "content_editor" (default) or "supervisor"
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Annotated, Protocol

from fastapi import Depends, Header, HTTPException, status

ROLE_CONTENT_EDITOR = "content_editor"
ROLE_SUPERVISOR = "supervisor"
KNOWN_ROLES = (ROLE_CONTENT_EDITOR, ROLE_SUPERVISOR)


@dataclass(frozen=True)
class Actor:
    actor_id: str
    roles: frozenset[str]
    org_id: str | None = None

    @property
    def is_supervisor(self) -> bool:
        return ROLE_SUPERVISOR in self.roles

    @property
    def is_content_editor(self) -> bool:
        return ROLE_CONTENT_EDITOR in self.roles or self.is_supervisor

    @property
    def primary_role(self) -> str:
        return ROLE_SUPERVISOR if self.is_supervisor else ROLE_CONTENT_EDITOR


class IamPolicy(Protocol):
    def resolve(self, headers: dict[str, str]) -> Actor: ...

    def can_dispose_flag(self, actor: Actor) -> bool: ...

    def can_confirm_license(self, actor: Actor) -> bool: ...


class StubIamPolicy:
    """Header driven stub. ``role_overrides`` maps actor id -> role, e.g. from IAM_STUB_ROLES."""

    def __init__(self, role_overrides: tuple[str, ...] = ()) -> None:
        self._overrides: dict[str, str] = {}
        for item in role_overrides:
            if ":" in item:
                key, _, value = item.partition(":")
                self._overrides[key.strip()] = value.strip()

    def resolve(self, headers: dict[str, str]) -> Actor:
        actor_id = headers.get("x-actor-id", "").strip()
        if not actor_id:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail={"code": "iam_missing_identity", "message": "X-Actor-Id header is required"},
            )
        role = self._overrides.get(actor_id, headers.get("x-actor-role", ROLE_CONTENT_EDITOR).strip())
        if role not in KNOWN_ROLES:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={"code": "iam_unknown_role", "message": f"role {role!r} is not known to the platform"},
            )
        return Actor(actor_id=actor_id, roles=frozenset({role}), org_id=headers.get("x-org-id"))

    def can_dispose_flag(self, actor: Actor) -> bool:
        return actor.is_content_editor

    def can_confirm_license(self, actor: Actor) -> bool:
        return actor.is_supervisor


_POLICY: IamPolicy = StubIamPolicy()


def configure_policy(policy: IamPolicy) -> None:
    """Injection point used by tests and by the real IAM adapter at start-up."""
    global _POLICY
    _POLICY = policy


def get_iam_policy() -> IamPolicy:
    return _POLICY


def get_actor(
    x_actor_id: Annotated[str | None, Header(alias="X-Actor-Id")] = None,
    x_actor_role: Annotated[str | None, Header(alias="X-Actor-Role")] = None,
) -> Actor:
    """FastAPI dependency: turn the transport identity into an ``Actor`` via the active policy."""
    headers = {}
    if x_actor_id is not None:
        headers["x-actor-id"] = x_actor_id
    if x_actor_role is not None:
        headers["x-actor-role"] = x_actor_role
    return _POLICY.resolve(headers)


def policy_dependency() -> IamPolicy:
    """Use as ``Annotated[Any, Depends(policy_dependency)]`` in routers."""
    return _POLICY


ActorDep = Annotated[Actor, Depends(get_actor)]
PolicyDep = Annotated[IamPolicy, Depends(policy_dependency)]
