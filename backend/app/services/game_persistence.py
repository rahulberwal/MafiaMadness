from __future__ import annotations

from copy import deepcopy
from datetime import datetime, timezone
from uuid import uuid4
from typing import Any

from sqlalchemy.orm import Session

from app.engine.game_state import RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase
from app.engine.types import ActionIntent
from app.models.action import ActionStatus, GameAction
from app.models.event import GameEvent
from app.models.event_types import (
    ACTION_BLOCKED,
    ACTION_SUBMITTED,
    PLAYER_JOINED,
    PLAYER_LEFT,
    PLAYER_BANNED,
    PLAYER_KILLED,
    PLAYER_ELIMINATED,
    PLAYER_RESURRECTED,
    PLAYER_TRANSFORMED,
    ROLE_ASSIGNED,
    ROUND_STARTED,
    VICTORY_DECLARED,
    VOTE_STARTED,
    VOTE_RESOLVED,
)
from app.models.game import Game, GameStatus
from app.models.game_player import GamePlayer
from app.services.runtime_state_serialization import (
    serialize_day_vote_state,
    serialize_paused_from,
)


class GamePersistenceError(Exception):
    """Raised when runtime state cannot be persisted safely."""


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


def _phase_to_game_status(phase: GamePhase) -> GameStatus:
    """Convert the engine phase into the persisted game status."""

    try:
        return GameStatus(phase.value)
    except ValueError as exc:
        raise GamePersistenceError(
            f"Unsupported game phase for persistence: '{phase.value}'."
        ) from exc


def _copy_json(value: Any) -> Any:
    """Return an isolated copy of JSON-compatible runtime data."""

    if value is None:
        return None

    return deepcopy(value)


class GamePersistence:
    """
    Transactional persistence boundary for one runtime game.

    The engine remains independent from SQLAlchemy. This service receives
    already-resolved runtime state and persists it using the supplied
    SQLAlchemy session.

    The caller controls transaction boundaries. This class does not commit
    or rollback automatically, allowing a complete application operation
    to update runtime state, actions, events, and players atomically.
    """

    def __init__(self, session: Session) -> None:
        self.session = session

    def _get_game(self, game_id: str) -> Game:
        game = self.session.get(Game, game_id)

        if game is None:
            raise GamePersistenceError(
                f"Game '{game_id}' does not exist."
            )

        return game

    def _get_game_player(
        self,
        game_id: str,
        player_id: str,
    ) -> GamePlayer:
        player = self.session.get(GamePlayer, player_id)

        if player is None:
            raise GamePersistenceError(
                f"Game player '{player_id}' does not exist."
            )

        if player.game_id != game_id:
            raise GamePersistenceError(
                f"Game player '{player_id}' does not belong to "
                f"game '{game_id}'."
            )

        return player

    def synchronize_game(
        self,
        state: RuntimeGameState,
    ) -> Game:
        """
        Synchronize persisted game metadata with runtime game state.

        This method does not commit the transaction.
        """

        game = self._get_game(state.game_id)

        game.room_code = state.room_code
        game.status = _phase_to_game_status(state.phase_state.phase)
        game.round_number = state.phase_state.round_number
        game.mode = state.mode
        game.ruleset_version = state.ruleset_version
        game.role_config_version = state.role_config_version
        game.mode_version = state.mode_version
        game.max_players = state.max_players
        game.god_player_id = state.god_player_id
        game.starting_core_players = state.starting_core_players
        game.paused_from = serialize_paused_from(state.phase_state)
        game.day_vote_state = serialize_day_vote_state(state.day_vote_state)
        game.runtime_metadata = _copy_json(state.metadata)

        if state.phase_state.phase != GamePhase.LOBBY:
            if game.started_at is None:
                game.started_at = _utc_now()

        if state.phase_state.phase in {
            GamePhase.GAME_OVER,
            GamePhase.CANCELLED,
        }:
            if game.ended_at is None:
                game.ended_at = _utc_now()

        return game

    def synchronize_player(
        self,
        state: RuntimeGameState,
        player: RuntimePlayerState,
    ) -> GamePlayer:
        """
        Synchronize one runtime player with its persisted GamePlayer row.

        The existing database row is updated rather than replaced so its
        identity remains stable for historical actions, votes, and events.
        """

        persisted = self._get_game_player(
            game_id=state.game_id,
            player_id=player.player_id,
        )

        persisted.display_name = player.display_name
        persisted.seat = player.seat
        persisted.alive = player.alive
        persisted.in_game = player.in_game
        persisted.original_role = player.original_role
        persisted.current_role = player.current_role
        persisted.original_alignment = player.original_alignment
        persisted.current_alignment = player.current_alignment
        persisted.team = player.team
        persisted.statuses = _copy_json(player.statuses)
        persisted.powers = _copy_json(player.powers)
        persisted.role_history = _copy_json(player.role_history)
        persisted.action_history = _copy_json(player.action_history)
        persisted.death_info = _copy_json(player.death_info)
        persisted.connection_state = player.connection_state
        persisted.participant_type = player.participant_type
        persisted.player_metadata = _copy_json(player.metadata)

        if not player.in_game and persisted.left_at is None:
            persisted.left_at = _utc_now()

        return persisted

    def synchronize_players(
        self,
        state: RuntimeGameState,
    ) -> tuple[GamePlayer, ...]:
        """Synchronize every runtime player with the database."""

        persisted_players: list[GamePlayer] = []

        for player in state.players.values():
            persisted_players.append(
                self.synchronize_player(
                    state=state,
                    player=player,
                )
            )

        return tuple(persisted_players)

    def synchronize_state(
        self,
        state: RuntimeGameState,
    ) -> tuple[Game, tuple[GamePlayer, ...]]:
        """
        Synchronize the complete runtime game state.

        No commit is performed.
        """

        game = self.synchronize_game(state)
        players = self.synchronize_players(state)

        return game, players

    def create_action(
        self,
        state: RuntimeGameState,
        intent: ActionIntent,
        status: ActionStatus = ActionStatus.SUBMITTED,
        result: dict[str, Any] | None = None,
        resolution_id: str | None = None,
    ) -> GameAction:
        """
        Create a persisted action record.

        This records the submitted action but does not resolve it.
        """

        self._get_game(state.game_id)
        self._get_game_player(
            game_id=state.game_id,
            player_id=intent.actor_id,
        )

        now = _utc_now()

        action = GameAction(
            id=str(uuid4()),
            game_id=state.game_id,
            actor_id=intent.actor_id,
            power_id=(
                intent.power_id
                if intent.power_id is not None
                else intent.action_kind.value
            ),
            target_ids=list(intent.target_ids),
            submitted_at=now,
            modified_at=now,
            status=status,
            resolution_id=resolution_id,
            result=_copy_json(result),
        )

        self.session.add(action)
        return action

    def update_action_result(
        self,
        action: GameAction,
        status: ActionStatus,
        result: dict[str, Any] | None = None,
        resolution_id: str | None = None,
    ) -> GameAction:
        """Update an existing action with its resolution outcome."""

        action.status = status
        action.modified_at = _utc_now()
        action.result = _copy_json(result)

        if resolution_id is not None:
            action.resolution_id = resolution_id

        return action

    def append_event(
        self,
        state: RuntimeGameState,
        event_type: str,
        actor_id: str | None = None,
        target_id: str | None = None,
        data: dict[str, Any] | None = None,
    ) -> GameEvent:
        """
        Append one immutable event record.

        Event creation is intentionally explicit. The persistence layer
        does not infer hidden game events from arbitrary state changes.
        """

        if actor_id is not None:
            self._get_game_player(
                game_id=state.game_id,
                player_id=actor_id,
            )

        if target_id is not None:
            self._get_game_player(
                game_id=state.game_id,
                player_id=target_id,
            )

        event = GameEvent(
            game_id=state.game_id,
            event_type=event_type,
            round_number=state.phase_state.round_number,
            phase=state.phase_state.phase.value,
            actor_id=actor_id,
            target_id=target_id,
            data=_copy_json(data),
        )

        self.session.add(event)
        return event

    def record_action_submitted(
        self,
        state: RuntimeGameState,
        intent: ActionIntent,
        action: GameAction | None = None,
    ) -> GameAction:
        """
        Persist an action submission and its corresponding event.

        No commit is performed.
        """

        if action is None:
            action = self.create_action(
                state=state,
                intent=intent,
                status=ActionStatus.SUBMITTED,
            )

        self.append_event(
            state=state,
            event_type=ACTION_SUBMITTED,
            actor_id=intent.actor_id,
            target_id=(
                intent.target_ids[0]
                if len(intent.target_ids) == 1
                else None
            ),
            data={
                "action_id": action.id,
                "action_kind": intent.action_kind.value,
                "power_id": intent.power_id,
                "target_ids": list(intent.target_ids),
            },
        )

        return action

    def record_action_blocked(
        self,
        state: RuntimeGameState,
        intent: ActionIntent,
        reason: str,
        action: GameAction | None = None,
    ) -> GameAction:
        """Persist a blocked/invalid action and its event."""

        if action is None:
            action = self.create_action(
                state=state,
                intent=intent,
                status=ActionStatus.INVALID,
                result={"reason": reason},
            )
        else:
            self.update_action_result(
                action=action,
                status=ActionStatus.INVALID,
                result={"reason": reason},
            )

        self.append_event(
            state=state,
            event_type=ACTION_BLOCKED,
            actor_id=intent.actor_id,
            target_id=(
                intent.target_ids[0]
                if len(intent.target_ids) == 1
                else None
            ),
            data={
                "action_id": action.id,
                "action_kind": intent.action_kind.value,
                "power_id": intent.power_id,
                "target_ids": list(intent.target_ids),
                "reason": reason,
            },
        )

        return action

    def record_vote_started(
        self,
        state: RuntimeGameState,
        stage: str,
    ) -> GameEvent:
        """Record the start of a public daytime voting stage."""
        return self.append_event(
            state=state,
            event_type=VOTE_STARTED,
            data={"stage": stage},
        )

    def record_vote_resolved(
        self,
        state: RuntimeGameState,
        *,
        stage: str,
        data: dict[str, Any],
    ) -> GameEvent:
        """Record the public outcome of a daytime voting stage."""
        return self.append_event(
            state=state,
            event_type=VOTE_RESOLVED,
            data={"stage": stage, **_copy_json(data)},
        )

    def record_player_joined(
        self,
        state: RuntimeGameState,
        player_id: str,
    ) -> GameEvent:
        """Record a player joining the game."""

        self._get_game_player(
            game_id=state.game_id,
            player_id=player_id,
        )

        player = self._get_game_player(
            game_id=state.game_id,
            player_id=player_id,
        )

        return self.append_event(
            state=state,
            event_type=PLAYER_JOINED,
            target_id=player_id,
            data={
                "display_name": player.display_name,
                "seat": player.seat,
            },
        )

    def record_player_left(
        self,
        state: RuntimeGameState,
        player_id: str,
    ) -> GameEvent:
        """Record logical player removal, not death."""

        self._get_game_player(
            game_id=state.game_id,
            player_id=player_id,
        )

        return self.append_event(
            state=state,
            event_type=PLAYER_LEFT,
            target_id=player_id,
        )

    def record_player_banned(
        self,
        state: RuntimeGameState,
        player_id: str,
    ) -> GameEvent:
        """Record a God-enforced ban separately from a voluntary leave."""
        self._get_game_player(
            game_id=state.game_id,
            player_id=player_id,
        )
        return self.append_event(
            state=state,
            event_type=PLAYER_BANNED,
            target_id=player_id,
        )

    def record_role_assigned(
        self,
        state: RuntimeGameState,
        player_id: str,
        role_id: str,
    ) -> GameEvent:
        """Record an initial or explicit role assignment event."""

        self._get_game_player(
            game_id=state.game_id,
            player_id=player_id,
        )

        return self.append_event(
            state=state,
            event_type=ROLE_ASSIGNED,
            target_id=player_id,
            data={"role_id": role_id},
        )

    def record_player_eliminated(
        self,
        state: RuntimeGameState,
        player_id: str,
        elimination_reason: str = "DAY_VOTE",
        actor_id: str | None = None,
    ) -> GameEvent:
        """Record a completed daytime elimination separately from night kills."""

        return self.append_event(
            state=state,
            event_type=PLAYER_ELIMINATED,
            actor_id=actor_id,
            target_id=player_id,
            data={"elimination_reason": elimination_reason},
        )

    def record_player_killed(
        self,
        state: RuntimeGameState,
        player_id: str,
        death_info: dict[str, Any],
        actor_id: str | None = None,
    ) -> GameEvent:
        """Record a completed player death."""

        return self.append_event(
            state=state,
            event_type=PLAYER_KILLED,
            actor_id=actor_id,
            target_id=player_id,
            data={"death_info": _copy_json(death_info)},
        )

    def record_player_resurrected(
        self,
        state: RuntimeGameState,
        player_id: str,
        actor_id: str | None = None,
    ) -> GameEvent:
        """Record a completed resurrection."""

        return self.append_event(
            state=state,
            event_type=PLAYER_RESURRECTED,
            actor_id=actor_id,
            target_id=player_id,
        )

    def record_player_transformed(
        self,
        state: RuntimeGameState,
        player_id: str,
        data: dict[str, Any],
        actor_id: str | None = None,
    ) -> GameEvent:
        """Record a role/alignment transformation."""

        return self.append_event(
            state=state,
            event_type=PLAYER_TRANSFORMED,
            actor_id=actor_id,
            target_id=player_id,
            data=data,
        )

    def record_round_started(
        self,
        state: RuntimeGameState,
    ) -> GameEvent:
        """Record the start of the current round."""

        return self.append_event(
            state=state,
            event_type=ROUND_STARTED,
            data={
                "round_number": state.phase_state.round_number,
                "phase": state.phase_state.phase.value,
            },
        )

    def record_victory_declared(
        self,
        state: RuntimeGameState,
        outcome: str,
        data: dict[str, Any] | None = None,
    ) -> GameEvent:
        """Record a completed victory declaration."""

        event_data = {
            "outcome": outcome,
        }

        if data:
            event_data.update(_copy_json(data))

        return self.append_event(
            state=state,
            event_type=VICTORY_DECLARED,
            data=event_data,
        )