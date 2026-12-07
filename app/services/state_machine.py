"""Disposition state machine.

    pending  -> keep | remove | need_license     (content editor, note >= 5 chars for keep/need_license)
    need_license -> keep                          (supervisor only: the licence has been obtained)
    keep / remove                                 terminal for this version

Every other transition is a 409 ``invalid_disposition_transition``. The supervisor-only edge is a
403 ``supervisor_role_required`` - the request is well formed and the state allows it, the caller
does not have the role.
"""
from __future__ import annotations

from dataclasses import dataclass

DISPOSITIONS = ("keep", "remove", "need_license")

TRANSITIONS: dict[str, frozenset[str]] = {
    "pending": frozenset(DISPOSITIONS),
    "keep": frozenset(),
    "remove": frozenset(),
    "need_license": frozenset({"keep"}),
}

NOTE_REQUIRED = frozenset({"keep", "need_license"})
NOTE_MIN_CHARS = 5


class TransitionError(Exception):
    def __init__(self, code: str, message: str, **extra) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.extra = extra


@dataclass(frozen=True)
class ActorContext:
    is_supervisor: bool


def note_length_ok(note: str | None) -> bool:
    return bool(note) and len(note.strip()) >= NOTE_MIN_CHARS


def validate_transition(current: str, target: str, note: str | None, actor: ActorContext) -> None:
    if target not in DISPOSITIONS:
        raise TransitionError("invalid_disposition", f"disposition must be one of {DISPOSITIONS}")
    if current == target and current != "pending":
        raise TransitionError("invalid_disposition_transition", f"flag is already {target}")
    if target not in TRANSITIONS.get(current, frozenset()):
        raise TransitionError(
            "invalid_disposition_transition",
            f"cannot move a flag from {current} to {target}",
            allowed=sorted(TRANSITIONS.get(current, frozenset())),
        )
    if current == "need_license" and target == "keep" and not actor.is_supervisor:
        raise TransitionError(
            "supervisor_role_required",
            "only a supervisor may confirm a licence and move a flag from need_license to keep",
            required_role="supervisor",
        )
    # note rule (validated in the request model as well; repeated here for service reuse)
    if target in NOTE_REQUIRED and not note_length_ok(note):
        raise TransitionError(
            "note_too_short",
            f"note is required for disposition {target} and must be at least {NOTE_MIN_CHARS} characters",
            min_length=NOTE_MIN_CHARS,
        )