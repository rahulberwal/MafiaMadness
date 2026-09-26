from __future__ import annotations

from sqlalchemy.orm import Session

from app.engine.game_state import DayVoteState, RuntimeGameState, RuntimePlayerState
from app.engine.phase_transition import GamePhase
from app.engine.runtime_game_registry import RuntimeGameRegistry
from app.models.game import Game, GameStatus
from app.models.game_player import GamePlayer
from app.services.runtime_state_serialization import (
    deserialize_day_vote_state,
    deserialize_phase_state,
)

_TERMINAL_STATUSES = {
    GameStatus.GAME_OVER,
    GameStatus.CANCELLED,
}


def _rebuild_runtime_state(
    game: Game,
    players: list[GamePlayer],
) -> RuntimeGameState:
    """Rebuild one RuntimeGameState from its persisted rows.

    This deliberately mirrors the API-layer construction helpers but
    carries the full runtime snapshot back into memory. No private
    information is exposed here; the rebuilt state is the same
    in-memory object the engine already owned.
    """
    phase_state = deserialize_phase_state(
        phase=game.status.value,
        round_number=game.round_number,
        paused_from=game.paused_from,
    )

    runtime_players: dict[str, RuntimePlayerState] = {}

    for player in players:
        runtime_players[player.id] = RuntimePlayerState(
            player_id=player.id,
            display_name=player.display_name,
            seat=player.seat,
            alive=player.alive,
            in_game=player.in_game,
            original_role=player.original_role,
            current_role=player.current_role,
            original_alignment=player.original_alignment,
            current_alignment=player.current_alignment,
            team=player.team,
            statuses=player.statuses,
            powers=player.powers,
            role_history=player.role_history,
            death_info=player.death_info,
            connection_state=player.connection_state,
            participant_type=player.participant_type,
            metadata=dict(player.player_metadata or {}),
        )

    day_vote_state: DayVoteState = deserialize_day_vote_state(
        game.day_vote_state
    )

    return RuntimeGameState(
        game_id=game.id,
        room_code=game.room_code,
        phase_state=phase_state,
        mode=game.mode,
        ruleset_version=game.ruleset_version,
        role_config_version=game.role_config_version,
        mode_version=game.mode_version,
        max_players=game.max_players,
        starting_core_players=game.starting_core_players,
        players=runtime_players,
        day_vote_state=day_vote_state,
        god_player_id=game.god_player_id,
        metadata=dict(game.runtime_metadata or {}),
    )


class RuntimeGameRehydrator:
    """
    Rebuild in-memory runtime game state after a backend restart.

    The database, not the lost process, is the authoritative source.
    Every non-terminal game is re-registered so REST and Socket.IO
    endpoints can continue operating without losing the active
    day-vote stage, metadata, or starting core count.
    """

    def __init__(
        self,
        session: Session,
        registry: RuntimeGameRegistry,
    ) -> None:
        self.session = session
        self.registry = registry

    def rehydrate(self) -> tuple[RuntimeGameState, ...]:
        """Register every non-terminal game and return the rebuilt states."""

        games = (
            self.session.query(Game)
            .filter(Game.status.not_in(_TERMINAL_STATUSES))
            .order_by(Game.created_at.asc())
            .all()
        )

        if not games:
            return ()

        # Only rebuild states that are not already present in the in-memory
        # registry. This matters when an ASGI server is started inside an
        # already-running process (for example, the Socket.IO integration
        # tests): the API may already have registered these games. Rebuilding
        # every player snapshot again needlessly delays application startup.
        games = [game for game in games if not self.registry.contains(game.id)]
        if not games:
            return ()

        # Load every player row for all missing games in bulk to avoid one
        # query per game. Chunked to stay well within SQL parameter limits.
        players_by_game: dict[str, list[GamePlayer]] = {}
        game_ids = [game.id for game in games]
        for start in range(0, len(game_ids), 1000):
            chunk = game_ids[start : start + 1000]
            rows = (
                self.session.query(GamePlayer)
                .filter(GamePlayer.game_id.in_(chunk))
                .order_by(GamePlayer.game_id.asc(), GamePlayer.seat.asc())
                .all()
            )
            for row in rows:
                players_by_game.setdefault(row.game_id, []).append(row)

        rebuilt: list[RuntimeGameState] = []

        for game in games:
            players = players_by_game.get(game.id, [])
            state = _rebuild_runtime_state(game, players)
            rebuilt.append(state)

            if not self.registry.contains(state.game_id):
                self.registry.register(state)

        return tuple(rebuilt)

    def rehydrate_game(
        self,
        game_id: str,
    ) -> RuntimeGameState | None:
        """Register one specific game and return the rebuilt state."""

        game = self.session.get(Game, game_id)

        if game is None:
            return None

        if game.status in _TERMINAL_STATUSES:
            return None

        players = (
            self.session.query(GamePlayer)
            .filter(GamePlayer.game_id == game.id)
            .order_by(GamePlayer.seat.asc())
            .all()
        )
        state = _rebuild_runtime_state(game, players)

        if not self.registry.contains(state.game_id):
            self.registry.register(state)

        return state