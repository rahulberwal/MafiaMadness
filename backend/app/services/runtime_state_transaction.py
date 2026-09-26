from __future__ import annotations

from copy import deepcopy
from typing import Any

from app.engine.game_state import RuntimeGameState


def snapshot_runtime_state(state: RuntimeGameState) -> RuntimeGameState:
    """Return a detached snapshot suitable for restoring an in-memory game."""
    return deepcopy(state)


def restore_runtime_state(state: RuntimeGameState, snapshot: RuntimeGameState) -> None:
    """Restore a runtime state in-place so registry references remain valid."""
    restored = deepcopy(snapshot)
    state.__dict__.clear()
    state.__dict__.update(restored.__dict__)
