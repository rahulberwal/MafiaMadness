from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.engine.types import ResolutionResult


def _safe_list(value: Any) -> list:
    return deepcopy(value) if isinstance(value, list) else []


def build_action_history_entry(
    *,
    actor_id: str,
    actor_display_name: str,
    round_number: int,
    phase: str,
    result: ResolutionResult,
    effects: tuple[Any, ...] = (),
    metadata: dict[str, Any] | None = None,
    confirmed_kill_target_ids: tuple[str, ...] = (),
) -> dict[str, Any]:
    """Build one immutable, player-owned record of a resolved action."""
    effect_rows = []
    for effect in effects:
        effect_rows.append(
            {
                "effect_type": getattr(effect, "effect_type", None),
                "target_ids": list(getattr(effect, "target_ids", ()) or ()),
                "data": deepcopy(getattr(effect, "data", {}) or {}),
            }
        )

    return {
        "round_number": int(round_number),
        "phase": str(phase),
        "actor_id": actor_id,
        "actor_display_name": actor_display_name,
        "action_kind": result.action_kind.value,
        "power_id": result.power_id,
        "target_ids": list(result.target_ids),
        "successful_targets": list(result.successful_targets),
        "blocked_targets": list(result.blocked_targets),
        "outcome": result.outcome.value,
        "message": result.message,
        "confirmed_kill_target_ids": list(confirmed_kill_target_ids),
        "metadata": deepcopy(metadata or {}),
        "effects": effect_rows,
    }


def append_action_history(
    player_state: dict[str, Any],
    entry: dict[str, Any],
) -> None:
    """Append an action record without sharing mutable nested structures."""
    if isinstance(player_state, dict):
        history = _safe_list(player_state.get("action_history"))
        history.append(deepcopy(entry))
        player_state["action_history"] = history
        return
    history = _safe_list(getattr(player_state, "action_history", None))
    history.append(deepcopy(entry))
    player_state.action_history = history


def merge_inherited_action_history(
    actor_state: dict[str, Any],
    target_state: dict[str, Any],
) -> None:
    """Preserve the actor's history and append the dead/copied player's history."""
    actor_history = _safe_list(actor_state.get("action_history"))
    inherited_history = _safe_list(target_state.get("action_history"))
    if inherited_history:
        actor_history.extend(deepcopy(inherited_history))
    actor_state["action_history"] = actor_history
