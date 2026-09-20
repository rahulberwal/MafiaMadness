from __future__ import annotations

from threading import RLock

from app.engine.game_state import RuntimeGameState, validate_runtime_game_state


class RuntimeGameRegistryError(Exception):
    """Raised when a runtime game registry operation cannot be completed."""


class RuntimeGameRegistry:
    """
    In-memory registry for active MafiaMadness runtime game states.

    The registry owns the mapping between a game ID and its active
    RuntimeGameState.

    This class does not:
    - access the database
    - authenticate users
    - modify game rules
    - resolve actions, votes, or deaths
    - commit or rollback transactions
    """

    def __init__(self) -> None:
        self._states: dict[str, RuntimeGameState] = {}
        self._lock = RLock()

    def register(
        self,
        state: RuntimeGameState,
    ) -> None:
        """
        Register one runtime game state.

        A game ID can only have one active runtime state in the registry.
        """

        validate_runtime_game_state(state)

        if not state.game_id:
            raise RuntimeGameRegistryError(
                "Runtime game state must contain a game ID."
            )

        with self._lock:
            if state.game_id in self._states:
                raise RuntimeGameRegistryError(
                    f"Runtime state for game '{state.game_id}' "
                    "is already registered."
                )

            self._states[state.game_id] = state

    def get(
        self,
        game_id: str,
    ) -> RuntimeGameState:
        """
        Return the registered runtime state for one game.
        """

        if not game_id:
            raise RuntimeGameRegistryError(
                "Game ID is required."
            )

        with self._lock:
            state = self._states.get(game_id)

        if state is None:
            raise RuntimeGameRegistryError(
                f"Runtime state for game '{game_id}' is not registered."
            )

        return state

    def remove(
        self,
        game_id: str,
    ) -> RuntimeGameState:
        """
        Remove and return one registered runtime game state.
        """

        if not game_id:
            raise RuntimeGameRegistryError(
                "Game ID is required."
            )

        with self._lock:
            state = self._states.pop(game_id, None)

        if state is None:
            raise RuntimeGameRegistryError(
                f"Runtime state for game '{game_id}' is not registered."
            )

        return state

    def contains(
        self,
        game_id: str,
    ) -> bool:
        """Return whether a runtime state is registered for the game."""

        if not game_id:
            return False

        with self._lock:
            return game_id in self._states

    def clear(self) -> None:
        """
        Remove all registered runtime game states.

        Intended for application shutdown and test isolation.
        """

        with self._lock:
            self._states.clear()