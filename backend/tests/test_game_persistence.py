from uuid import uuid4

import pytest

from app.database import SessionLocal
from app.engine.enums import ActionKind
from app.engine.game_state import RuntimeGameState, RuntimePlayerState, add_player
from app.engine.phase_transition import GamePhase, PhaseState
from app.engine.types import ActionIntent
from app.models.action import ActionStatus
from app.models.event import GameEvent
from app.models.event_types import (
    ACTION_BLOCKED,
    ACTION_SUBMITTED,
    PLAYER_JOINED,
    PLAYER_KILLED,
    PLAYER_LEFT,
    PLAYER_RESURRECTED,
    PLAYER_TRANSFORMED,
    ROLE_ASSIGNED,
    ROUND_STARTED,
    VICTORY_DECLARED,
)
from app.models.game import Game, GameStatus
from app.models.game_player import GamePlayer
from app.services.game_persistence import (
    GamePersistence,
    GamePersistenceError,
)


def make_ids() -> tuple[str, str]:
    suffix = uuid4().hex[:10]
    return f"game-{suffix}", f"ROOM{suffix[:6].upper()}"


def make_runtime_state(
    game_id: str,
    room_code: str,
    *,
    phase: GamePhase = GamePhase.DAY,
    round_number: int = 0,
) -> RuntimeGameState:
    return RuntimeGameState(
        game_id=game_id,
        room_code=room_code,
        phase_state=PhaseState(
            phase=phase,
            round_number=round_number,
        ),
        mode="normal",
        ruleset_version="1",
        role_config_version="1",
        mode_version="1",
    )


def add_runtime_player(
    state: RuntimeGameState,
    player_id: str,
    seat: int,
    *,
    display_name: str | None = None,
    alive: bool = True,
    in_game: bool = True,
    role: str | None = "normal_villager",
    alignment: str | None = "VILLAGER",
    team: str | None = "VILLAGER",
) -> None:
    add_player(
        state,
        RuntimePlayerState(
            player_id=player_id,
            display_name=display_name or f"Player {seat}",
            seat=seat,
            alive=alive,
            in_game=in_game,
            original_role=role,
            current_role=role,
            original_alignment=alignment,
            current_alignment=alignment,
            team=team,
            statuses=[],
            powers={},
            role_history=[],
        ),
    )


def create_database_game(
    session,
    state: RuntimeGameState,
    player_ids: tuple[str, ...],
) -> None:
    game = Game(
        id=state.game_id,
        room_code=state.room_code,
        status=GameStatus.LOBBY,
        round_number=0,
        mode=state.mode,
        ruleset_version=state.ruleset_version,
        role_config_version=state.role_config_version,
        mode_version=state.mode_version,
        max_players=state.max_players,
    )

    session.add(game)

    # Explicitly persist the parent row first because the current ORM
    # relationships do not guarantee the required insert ordering here.
    session.flush()

    for seat, player_id in enumerate(player_ids, start=1):
        session.add(
            GamePlayer(
                id=player_id,
                game_id=state.game_id,
                display_name=f"Player {seat}",
                seat=seat,
                alive=True,
                in_game=True,
                connection_state="CONNECTED",
            )
        )

    session.flush()


def cleanup_game(game_id: str) -> None:
    session = SessionLocal()

    try:
        game = session.get(Game, game_id)

        if game is not None:
            session.delete(game)
            session.commit()
    finally:
        session.close()


def test_synchronize_game():
    game_id, room_code = make_ids()

    state = make_runtime_state(
        game_id,
        room_code,
        phase=GamePhase.DAY,
        round_number=3,
    )

    session = SessionLocal()

    try:
        create_database_game(session, state, ())
        session.commit()

        persistence = GamePersistence(session)
        persistence.synchronize_game(state)
        session.commit()

        persisted = session.get(Game, game_id)

        assert persisted is not None
        assert persisted.room_code == room_code
        assert persisted.status == GameStatus.DAY
        assert persisted.round_number == 3
        assert persisted.mode == "normal"
        assert persisted.started_at is not None
        assert persisted.ended_at is None

    finally:
        session.close()
        cleanup_game(game_id)

    print("synchronize_game PASS")


def test_synchronize_game_game_over_sets_end_time():
    game_id, room_code = make_ids()

    state = make_runtime_state(
        game_id,
        room_code,
        phase=GamePhase.GAME_OVER,
        round_number=4,
    )

    session = SessionLocal()

    try:
        create_database_game(session, state, ())
        session.commit()

        persistence = GamePersistence(session)
        persistence.synchronize_game(state)
        session.commit()

        persisted = session.get(Game, game_id)

        assert persisted is not None
        assert persisted.status == GameStatus.GAME_OVER
        assert persisted.round_number == 4
        assert persisted.started_at is not None
        assert persisted.ended_at is not None

    finally:
        session.close()
        cleanup_game(game_id)

    print("synchronize_game_game_over_sets_end_time PASS")


def test_synchronize_player_copies_runtime_state():
    game_id, room_code = make_ids()
    player_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(game_id, room_code)

    add_runtime_player(
        state,
        player_id,
        1,
        display_name="Updated Player",
        role="cop",
        alignment="VILLAGER",
        team="VILLAGER",
    )

    state.players[player_id].statuses = ["corrupted"]
    state.players[player_id].powers = {
        "check": {
            "enabled": True,
            "uses_remaining": None,
        }
    }
    state.players[player_id].role_history = [
        {
            "role": "cop",
            "reason": "INITIAL_ASSIGNMENT",
        }
    ]

    session = SessionLocal()

    try:
        create_database_game(session, state, (player_id,))

        persistence = GamePersistence(session)
        persistence.synchronize_player(
            state,
            state.players[player_id],
        )
        session.commit()

        persisted = session.get(GamePlayer, player_id)

        assert persisted is not None
        assert persisted.display_name == "Updated Player"
        assert persisted.current_role == "cop"
        assert persisted.original_role == "cop"
        assert persisted.current_alignment == "VILLAGER"
        assert persisted.team == "VILLAGER"
        assert persisted.statuses == ["corrupted"]
        assert persisted.powers == {
            "check": {
                "enabled": True,
                "uses_remaining": None,
            }
        }
        assert persisted.role_history == [
            {
                "role": "cop",
                "reason": "INITIAL_ASSIGNMENT",
            }
        ]
        assert persisted.alive is True
        assert persisted.in_game is True
        assert persisted.left_at is None

    finally:
        session.close()
        cleanup_game(game_id)

    print("synchronize_player_copies_runtime_state PASS")


def test_logical_leave_sets_left_at_without_death_info():
    game_id, room_code = make_ids()
    player_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(game_id, room_code)

    add_runtime_player(
        state,
        player_id,
        1,
        display_name="Leaving Player",
    )

    state.players[player_id].in_game = False
    state.players[player_id].alive = False
    state.players[player_id].death_info = None

    session = SessionLocal()

    try:
        create_database_game(session, state, (player_id,))

        persistence = GamePersistence(session)
        persistence.synchronize_player(
            state,
            state.players[player_id],
        )
        session.commit()

        persisted = session.get(GamePlayer, player_id)

        assert persisted is not None
        assert persisted.in_game is False
        assert persisted.alive is False
        assert persisted.left_at is not None
        assert persisted.death_info is None

    finally:
        session.close()
        cleanup_game(game_id)

    print("logical_leave_sets_left_at_without_death_info PASS")


def test_create_action_persists_submission_data():
    game_id, room_code = make_ids()
    player_id = f"player-{uuid4().hex[:10]}"
    target_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(game_id, room_code)

    add_runtime_player(state, player_id, 1)
    add_runtime_player(state, target_id, 2)

    intent = ActionIntent(
        actor_id=player_id,
        action_kind=ActionKind.DAY_VOTE,
        target_ids=(target_id,),
    )

    session = SessionLocal()

    try:
        create_database_game(
            session,
            state,
            (player_id, target_id),
        )

        persistence = GamePersistence(session)

        action = persistence.create_action(
            state=state,
            intent=intent,
        )

        session.flush()

        assert action.id is not None
        assert action.game_id == game_id
        assert action.actor_id == player_id
        assert action.power_id == "DAY_VOTE"
        assert action.target_ids == [target_id]
        assert action.status == ActionStatus.SUBMITTED
        assert action.submitted_at is not None
        assert action.modified_at is not None

        session.rollback()

    finally:
        session.close()
        cleanup_game(game_id)

    print("create_action_persists_submission_data PASS")


def test_record_action_submitted_creates_action_and_event():
    game_id, room_code = make_ids()
    player_id = f"player-{uuid4().hex[:10]}"
    target_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(game_id, room_code)

    add_runtime_player(state, player_id, 1)
    add_runtime_player(state, target_id, 2)

    intent = ActionIntent(
        actor_id=player_id,
        action_kind=ActionKind.DAY_VOTE,
        target_ids=(target_id,),
    )

    session = SessionLocal()

    try:
        create_database_game(
            session,
            state,
            (player_id, target_id),
        )

        persistence = GamePersistence(session)

        action = persistence.record_action_submitted(
            state=state,
            intent=intent,
        )

        session.flush()

        events = (
            session.query(GameEvent)
            .filter(GameEvent.game_id == game_id)
            .all()
        )

        assert action.status == ActionStatus.SUBMITTED
        assert len(events) == 1
        assert events[0].event_type == ACTION_SUBMITTED
        assert events[0].actor_id == player_id
        assert events[0].target_id == target_id
        assert events[0].data["action_id"] == action.id
        assert events[0].data["action_kind"] == "DAY_VOTE"
        assert events[0].data["target_ids"] == [target_id]

        session.rollback()

    finally:
        session.close()
        cleanup_game(game_id)

    print("record_action_submitted_creates_action_and_event PASS")


def test_record_action_blocked_creates_invalid_action_and_event():
    game_id, room_code = make_ids()
    player_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(game_id, room_code)

    add_runtime_player(state, player_id, 1)

    intent = ActionIntent(
        actor_id=player_id,
        action_kind=ActionKind.NIGHT_POWER,
        power_id="unknown_power",
    )

    session = SessionLocal()

    try:
        create_database_game(
            session,
            state,
            (player_id,),
        )

        persistence = GamePersistence(session)

        action = persistence.record_action_blocked(
            state=state,
            intent=intent,
            reason="Unknown power.",
        )

        session.flush()

        events = (
            session.query(GameEvent)
            .filter(GameEvent.game_id == game_id)
            .all()
        )

        assert action.status == ActionStatus.INVALID
        assert action.result == {
            "reason": "Unknown power.",
        }

        assert len(events) == 1
        assert events[0].event_type == ACTION_BLOCKED
        assert events[0].actor_id == player_id
        assert events[0].data["reason"] == "Unknown power."
        assert events[0].data["action_id"] == action.id

        session.rollback()

    finally:
        session.close()
        cleanup_game(game_id)

    print("record_action_blocked_creates_invalid_action_and_event PASS")


def test_update_action_result_changes_status_and_result():
    game_id, room_code = make_ids()
    player_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(game_id, room_code)

    add_runtime_player(state, player_id, 1)

    intent = ActionIntent(
        actor_id=player_id,
        action_kind=ActionKind.DAY_VOTE,
    )

    session = SessionLocal()

    try:
        create_database_game(
            session,
            state,
            (player_id,),
        )

        persistence = GamePersistence(session)

        action = persistence.create_action(
            state=state,
            intent=intent,
        )

        session.flush()

        resolution_id = str(uuid4())

        persistence.update_action_result(
            action=action,
            status=ActionStatus.RESOLVED,
            result={
                "outcome": "SUCCESS",
            },
            resolution_id=resolution_id,
        )

        session.flush()

        assert action.status == ActionStatus.RESOLVED
        assert action.result == {
            "outcome": "SUCCESS",
        }
        assert action.resolution_id == resolution_id
        assert action.modified_at is not None

        session.rollback()

    finally:
        session.close()
        cleanup_game(game_id)

    print("update_action_result_changes_status_and_result PASS")


@pytest.mark.parametrize(
    ("method_name", "event_type"),
    [
        ("record_player_joined", PLAYER_JOINED),
        ("record_player_left", PLAYER_LEFT),
        ("record_role_assigned", ROLE_ASSIGNED),
        ("record_player_resurrected", PLAYER_RESURRECTED),
    ],
)
def test_basic_player_events(method_name, event_type):
    game_id, room_code = make_ids()
    player_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(game_id, room_code)

    add_runtime_player(state, player_id, 1)

    session = SessionLocal()

    try:
        create_database_game(
            session,
            state,
            (player_id,),
        )

        persistence = GamePersistence(session)

        if method_name == "record_role_assigned":
            event = getattr(persistence, method_name)(
                state,
                player_id,
                "cop",
            )
        else:
            event = getattr(persistence, method_name)(
                state,
                player_id,
            )

        session.flush()

        assert event.id is not None
        assert event.game_id == game_id
        assert event.event_type == event_type
        assert event.target_id == player_id
        assert event.round_number == 0
        assert event.phase == "DAY"

        if method_name == "record_role_assigned":
            assert event.data == {
                "role_id": "cop",
            }

        session.rollback()

    finally:
        session.close()
        cleanup_game(game_id)


def test_death_resurrection_and_transformation_events():
    game_id, room_code = make_ids()
    player_id = f"player-{uuid4().hex[:10]}"
    actor_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(game_id, room_code)

    add_runtime_player(state, actor_id, 1)
    add_runtime_player(state, player_id, 2)

    session = SessionLocal()

    try:
        create_database_game(
            session,
            state,
            (actor_id, player_id),
        )

        persistence = GamePersistence(session)

        death_info = {
            "cause": "NIGHT_KILL",
            "successful_kill": True,
        }

        killed_event = persistence.record_player_killed(
            state=state,
            player_id=player_id,
            death_info=death_info,
            actor_id=actor_id,
        )

        resurrected_event = persistence.record_player_resurrected(
            state=state,
            player_id=player_id,
            actor_id=actor_id,
        )

        transformed_event = persistence.record_player_transformed(
            state=state,
            player_id=player_id,
            data={
                "from_role": "normal_villager",
                "to_role": "normal_mafia",
            },
            actor_id=actor_id,
        )

        session.flush()

        assert killed_event.event_type == PLAYER_KILLED
        assert killed_event.actor_id == actor_id
        assert killed_event.target_id == player_id
        assert killed_event.data["death_info"] == death_info

        assert resurrected_event.event_type == PLAYER_RESURRECTED
        assert resurrected_event.actor_id == actor_id
        assert resurrected_event.target_id == player_id

        assert transformed_event.event_type == PLAYER_TRANSFORMED
        assert transformed_event.actor_id == actor_id
        assert transformed_event.target_id == player_id
        assert transformed_event.data["to_role"] == "normal_mafia"

        session.rollback()

    finally:
        session.close()
        cleanup_game(game_id)

    print("death_resurrection_and_transformation_events PASS")


def test_round_and_victory_events():
    game_id, room_code = make_ids()

    state = make_runtime_state(
        game_id,
        room_code,
        phase=GamePhase.VICTORY_CHECK,
        round_number=5,
    )

    session = SessionLocal()

    try:
        create_database_game(session, state, ())

        persistence = GamePersistence(session)

        round_event = persistence.record_round_started(state)

        victory_event = persistence.record_victory_declared(
            state=state,
            outcome="VILLAGER_WIN",
            data={
                "living_mafia": 0,
                "living_villagers": 4,
            },
        )

        session.flush()

        assert round_event.event_type == ROUND_STARTED
        assert round_event.round_number == 5
        assert round_event.phase == "VICTORY_CHECK"
        assert round_event.data == {
            "round_number": 5,
            "phase": "VICTORY_CHECK",
        }

        assert victory_event.event_type == VICTORY_DECLARED
        assert victory_event.data == {
            "outcome": "VILLAGER_WIN",
            "living_mafia": 0,
            "living_villagers": 4,
        }

        session.rollback()

    finally:
        session.close()
        cleanup_game(game_id)

    print("round_and_victory_events PASS")


def test_cross_game_player_is_rejected():
    game_id_1, room_code_1 = make_ids()
    game_id_2, room_code_2 = make_ids()

    player_id_1 = f"player-{uuid4().hex[:10]}"
    player_id_2 = f"player-{uuid4().hex[:10]}"

    state_1 = make_runtime_state(game_id_1, room_code_1)

    session = SessionLocal()

    try:
        create_database_game(
            session,
            state_1,
            (),
        )

        session.commit()

        session.add(
            Game(
                id=game_id_2,
                room_code=room_code_2,
                status=GameStatus.LOBBY,
                round_number=0,
                mode="normal",
                ruleset_version="1",
                role_config_version="1",
                mode_version="1",
                max_players=40,
            )
        )
        
        session.flush()

        session.add(
            GamePlayer(
                id=player_id_1,
                game_id=game_id_1,
                display_name="Game 1 Player",
                seat=1,
                alive=True,
                in_game=True,
                connection_state="CONNECTED",
            )
        )

        session.add(
            GamePlayer(
                id=player_id_2,
                game_id=game_id_2,
                display_name="Game 2 Player",
                seat=1,
                alive=True,
                in_game=True,
                connection_state="CONNECTED",
            )
        )

        session.flush()

        persistence = GamePersistence(session)

        with pytest.raises(GamePersistenceError):
            persistence._get_game_player(
                game_id=game_id_1,
                player_id=player_id_2,
            )

        session.rollback()

    finally:
        session.close()
        cleanup_game(game_id_1)
        cleanup_game(game_id_2)

    print("cross_game_player_is_rejected PASS")


def test_persistence_does_not_commit_automatically():
    game_id, room_code = make_ids()

    state = make_runtime_state(game_id, room_code)

    session = SessionLocal()

    try:
        create_database_game(session, state, ())
        session.commit()

        persistence = GamePersistence(session)

        state.phase_state = PhaseState(
            phase=GamePhase.NIGHT,
            round_number=1,
        )

        persistence.synchronize_game(state)

        session.rollback()

        persisted = session.get(Game, game_id)

        assert persisted is not None
        assert persisted.status == GameStatus.LOBBY
        assert persisted.round_number == 0

    finally:
        session.close()
        cleanup_game(game_id)

    print("persistence_does_not_commit_automatically PASS")


def test_synchronize_state_updates_game_and_all_players():
    game_id, room_code = make_ids()
    player_id_1 = f"player-{uuid4().hex[:10]}"
    player_id_2 = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(
        game_id,
        room_code,
        phase=GamePhase.MORNING,
        round_number=2,
    )

    add_runtime_player(
        state,
        player_id_1,
        1,
        display_name="Alice",
        role="cop",
    )

    add_runtime_player(
        state,
        player_id_2,
        2,
        display_name="Bob",
        role="doctor",
    )

    state.players[player_id_2].alive = False
    state.players[player_id_2].death_info = {
        "cause": "NIGHT_KILL",
    }

    session = SessionLocal()

    try:
        create_database_game(
            session,
            state,
            (player_id_1, player_id_2),
        )

        persistence = GamePersistence(session)

        game, players = persistence.synchronize_state(state)

        session.commit()

        assert game.status == GameStatus.MORNING
        assert game.round_number == 2
        assert game.started_at is not None

        assert len(players) == 2

        persisted_1 = session.get(GamePlayer, player_id_1)
        persisted_2 = session.get(GamePlayer, player_id_2)

        assert persisted_1 is not None
        assert persisted_2 is not None

        assert persisted_1.current_role == "cop"
        assert persisted_1.alive is True

        assert persisted_2.current_role == "doctor"
        assert persisted_2.alive is False
        assert persisted_2.death_info == {
            "cause": "NIGHT_KILL",
        }

    finally:
        session.close()
        cleanup_game(game_id)

    print("synchronize_state_updates_game_and_all_players PASS")