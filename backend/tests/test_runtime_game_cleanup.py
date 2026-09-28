from datetime import datetime, timedelta, timezone
from uuid import uuid4

from app.engine.game_state import RuntimeGameState
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.runtime_game_registry import RuntimeGameRegistry
from app.models.game import Game, GameStatus
from app.models.game_player import GamePlayer
from app.models.player_session import PlayerSession
from app.services.runtime_game_cleanup import RuntimeGameCleanupService
from tests.test_game_persistence import cleanup_game, create_database_game
from app.database import SessionLocal


def make_state(game_id: str, room_code: str) -> RuntimeGameState:
    return RuntimeGameState(
        game_id=game_id,
        room_code=room_code,
        phase_state=PhaseState(GamePhase.LOBBY, 0),
        mode="normal",
        ruleset_version="1.0",
        role_config_version="1.0",
        mode_version="1.0",
        max_players=40,
    )


def add_player(session, game_id: str, connected: bool, deadline: datetime | None):
    player = GamePlayer(
        game_id=game_id,
        display_name="Player",
        seat=1,
        participant_type="PLAYER",
        connection_state="CONNECTED" if connected else "DISCONNECTED",
    )
    session.add(player)
    session.flush()
    player_session = PlayerSession(
        game_player_id=player.id,
        reconnect_token_hash=f"hash-{uuid4().hex}",
        connected=connected,
        connected_at=datetime.now(timezone.utc),
        disconnected_at=None if connected else deadline - timedelta(minutes=5),
        reconnect_deadline=deadline,
    )
    session.add(player_session)
    session.flush()
    return player, player_session


def test_cleanup_keeps_connected_game():
    session = SessionLocal()
    game_id = f"game-{uuid4().hex[:10]}"
    code = f"ROOM{uuid4().hex[:6].upper()}"
    try:
        state = make_state(game_id, code)
        create_database_game(session, state, ())
        add_player(session, game_id, True, None)
        session.commit()
        registry = RuntimeGameRegistry()
        registry.register(state)

        cleaned = RuntimeGameCleanupService(session, registry, 10 * 60).cleanup()

        assert cleaned == ()
        assert registry.contains(game_id)
        assert session.get(Game, game_id).status == GameStatus.LOBBY
    finally:
        session.close()
        cleanup_game(game_id)


def test_cleanup_evicts_runtime_after_10_hours_disconnected():
    session = SessionLocal()
    game_id = f"game-{uuid4().hex[:10]}"
    code = f"ROOM{uuid4().hex[:6].upper()}"
    try:
        state = make_state(game_id, code)
        create_database_game(session, state, ())
        disconnected_at = datetime.now(timezone.utc) - timedelta(hours=10, minutes=1)
        _, session_row = add_player(session, game_id, False, disconnected_at + timedelta(minutes=10))
        session_row.disconnected_at = disconnected_at
        session.commit()
        registry = RuntimeGameRegistry()
        registry.register(state)

        cleaned = RuntimeGameCleanupService(session, registry, 10 * 60).cleanup(
            now=datetime.now(timezone.utc)
        )

        assert cleaned == (game_id,)
        assert not registry.contains(game_id)
        game = session.get(Game, game_id)
        assert game.status == GameStatus.LOBBY
        assert game.ended_at is None
    finally:
        session.close()
        cleanup_game(game_id)


def test_cleanup_does_not_evict_before_10_hours_disconnected():
    session = SessionLocal()
    game_id = f"game-{uuid4().hex[:10]}"
    code = f"ROOM{uuid4().hex[:6].upper()}"
    try:
        state = make_state(game_id, code)
        create_database_game(session, state, ())
        disconnected_at = datetime.now(timezone.utc) - timedelta(hours=9, minutes=59)
        _, session_row = add_player(session, game_id, False, disconnected_at + timedelta(minutes=10))
        session_row.disconnected_at = disconnected_at
        session.commit()
        registry = RuntimeGameRegistry()
        registry.register(state)

        cleaned = RuntimeGameCleanupService(session, registry, 10 * 60).cleanup(
            now=datetime.now(timezone.utc)
        )

        assert cleaned == ()
        assert registry.contains(game_id)
        assert session.get(Game, game_id).status == GameStatus.LOBBY
    finally:
        session.close()
        cleanup_game(game_id)
