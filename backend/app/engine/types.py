from dataclasses import dataclass, field
from typing import Any

from app.engine.enums import ActionKind, DeathCause, ResolutionOutcome


@dataclass(frozen=True)
class ActionIntent:
    actor_id: str
    action_kind: ActionKind
    power_id: str | None = None
    target_ids: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class ResolutionResult:
    outcome: ResolutionOutcome
    actor_id: str
    action_kind: ActionKind
    power_id: str | None = None
    target_ids: tuple[str, ...] = ()
    successful_targets: tuple[str, ...] = ()
    blocked_targets: tuple[str, ...] = ()
    message: str | None = None


@dataclass(frozen=True)
class DeathEvent:
    victim_id: str
    cause: DeathCause
    primary_source_id: str | None = None
    contributing_source_ids: tuple[str, ...] = ()
    successful_kill: bool = False
    prevented: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)