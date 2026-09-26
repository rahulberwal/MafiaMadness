import os
import subprocess
import sys
from pathlib import Path
from uuid import uuid4

from fastapi.testclient import TestClient
from sqlalchemy import URL, create_engine, text

from app.database import DATABASE_URL, SessionLocal
from app.engine.game_state import DayVoteState
from app.engine.phase_transition import GamePhase, PhaseState
from app.main import app
from app.models.game import Game, GameStatus
from app.models.game_player import GamePlayer
from app.runtime import runtime_game_registry
from app.services.game_persistence import GamePersistence
from app.services.runtime_game_rehydration import RuntimeGameRehydrator
from app.services.runtime_state_serialization import (
    deserialize_day_vote_state,
    deserialize_phase_state,
    serialize_day_vote_state,
    serialize_paused_from,
)

from tests.test_game_persistence import (
    add_runtime_player,
    cleanup_game,
    create_database_game,
    make_runtime_state,
)

client = TestClient(app)


# ---------------------------------------------------------------------------
# Serialization round-trip (pure unit, no DB)
# ---------------------------------------------------------------------------


def test_serialize_deserialize_day_vote_state_full_round_trip():
    state = DayVoteState(
        round_number=4,
        active_stage="TIE_BREAK",
        top_group_ids=("p1", "p2"),
        final_candidate_ids=("p1",),
        tie_break_candidate_ids=("p1", "p2"),
        lawyer_protected_id="p7",
        pollster_selected_ids=("p2", "p3"),
        survivor_id="p5",
        survivor_replacement_used=True,
    )

    restored = deserialize_day_vote_state(serialize_day_vote_state(state))

    assert restored == state


def test_serialize_day_vote_state_empty_defaults_round_trip():
    restored = deserialize_day_vote_state(serialize_day_vote_state(DayVoteState()))
    assert restored == DayVoteState()


def test_deserialize_day_vote_state_with_null_returns_default():
    assert deserialize_day_vote_state(None) == DayVoteState()


def test_serialize_paused_from_only_when_paused():
    day_state = PhaseState(phase=GamePhase.DAY, round_number=2)
    assert serialize_paused_from(day_state) is None

    night_state = PhaseState(phase=GamePhase.NIGHT, round_number=2)
    assert serialize_paused_from(night_state) is None

    paused_state = PhaseState(
        phase=GamePhase.PAUSED,
        round_number=3,
        paused_from=GamePhase.DAY,
    )
    assert serialize_paused_from(paused_state) == "DAY"

    paused_without_source = PhaseState(
        phase=GamePhase.PAUSED,
        round_number=3,
        paused_from=None,
    )
    assert serialize_paused_from(paused_without_source) is None


def test_deserialize_phase_state_restores_paused_from():
    phase_state = deserialize_phase_state("PAUSED", 8, "NIGHT")
    assert phase_state.phase == GamePhase.PAUSED
    assert phase_state.round_number == 8
    assert phase_state.paused_from == GamePhase.NIGHT

    plain = deserialize_phase_state("DAY", 1, None)
    assert plain.phase == GamePhase.DAY
    assert plain.round_number == 1
    assert plain.paused_from is None


# ---------------------------------------------------------------------------
# Persistence round-trip of the runtime snapshot (real DB)
# ---------------------------------------------------------------------------


def test_snapshot_fields_persist_through_synchronize_state():
    game_id, room_code = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"
    player_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(
        game_id,
        room_code,
        phase=GamePhase.DAY,
        round_number=3,
    )
    state.starting_core_players = 8
    add_runtime_player(state, player_id, 1, role="cop")
    state.players[player_id].metadata = {"scene_order": 7}

    state.day_vote_state = DayVoteState(
        round_number=3,
        active_stage="FINAL",
        top_group_ids=("p1", "p2"),
        final_candidate_ids=(player_id,),
        lawyer_protected_id="p1",
    )
    state.metadata = {
        "round_deaths": {"3": [{"player_id": "p9", "cause": "NIGHT_KILL"}]},
        "day_interruption_pending": True,
    }

    session = SessionLocal()
    try:
        create_database_game(session, state, (player_id,))
        session.commit()

        GamePersistence(session).synchronize_state(state)
        session.commit()

        persisted = session.get(Game, game_id)
        assert persisted is not None
        assert persisted.starting_core_players == 8
        assert persisted.day_vote_state == serialize_day_vote_state(state.day_vote_state)
        assert persisted.runtime_metadata == state.metadata

        player = session.get(GamePlayer, player_id)
        assert player is not None
        assert player.player_metadata == {"scene_order": 7}
    finally:
        session.close()
        cleanup_game(game_id)


def test_paused_from_and_player_metadata_persist_through_synchronize_state():
    game_id, room_code = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"
    player_id = f"player-{uuid4().hex[:10]}"

    state = make_runtime_state(
        game_id,
        room_code,
        phase=GamePhase.PAUSED,
        round_number=5,
    )
    state.phase_state = PhaseState(
        phase=GamePhase.PAUSED,
        round_number=5,
        paused_from=GamePhase.NIGHT,
    )
    add_runtime_player(state, player_id, 1)
    state.players[player_id].metadata = {"voted_order": 2}

    session = SessionLocal()
    try:
        create_database_game(session, state, (player_id,))
        session.commit()

        GamePersistence(session).synchronize_state(state)
        session.commit()

        persisted = session.get(Game, game_id)
        assert persisted is not None
        assert persisted.status == GameStatus.PAUSED
        assert persisted.round_number == 5
        assert persisted.paused_from == "NIGHT"

        player = session.get(GamePlayer, player_id)
        assert player is not None
        assert player.player_metadata == {"voted_order": 2}
    finally:
        session.close()
        cleanup_game(game_id)


# ---------------------------------------------------------------------------
# Rehydrator unit tests (real DB)
# ---------------------------------------------------------------------------


def test_rehydrate_restores_full_runtime_state():
    game_id, room_code = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"
    player_ids = tuple(f"player-{uuid4().hex[:10]}" for _ in range(2))

    original = make_runtime_state(
        game_id,
        room_code,
        phase=GamePhase.DAY,
        round_number=2,
    )
    original.starting_core_players = 8

    for seat, player_id in enumerate(player_ids, start=1):
        add_runtime_player(original, player_id, seat, role="normal_villager")
        original.players[player_id].metadata = {"seat_scene": seat}

    original.god_player_id = player_ids[0]

    original.day_vote_state = DayVoteState(
        round_number=2,
        active_stage="TOP_GROUP",
        top_group_ids=(player_ids[0], player_ids[1]),
        survivor_id=player_ids[1],
    )
    original.metadata = {
        "day_interruption_pending": True,
        "speaker_morning_announcement": {"announced": True},
    }

    session = SessionLocal()
    try:
        create_database_game(session, original, player_ids)
        session.commit()
        GamePersistence(session).synchronize_state(original)
        session.commit()

        registry = type(runtime_game_registry)()
        rebuilt = RuntimeGameRehydrator(session, registry).rehydrate()

        rebuilt_state = registry.get(game_id)
        assert rebuilt_state.phase_state.phase == GamePhase.DAY
        assert rebuilt_state.phase_state.round_number == 2
        assert rebuilt_state.starting_core_players == 8
        assert rebuilt_state.god_player_id == player_ids[0]
        assert rebuilt_state.day_vote_state == original.day_vote_state
        assert rebuilt_state.metadata == original.metadata
        assert set(rebuilt_state.players) == set(player_ids)
        assert rebuilt_state.players[player_ids[0]].metadata == {"seat_scene": 1}
        assert rebuilt_state.players[player_ids[1]].metadata == {"seat_scene": 2}

        assert len(rebuilt) >= 1
        assert any(s.game_id == game_id for s in rebuilt)
    finally:
        session.close()
        _cleanup_game(game_id)


def test_rehydrate_skips_terminal_games():
    active_id, active_code = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"
    over_id, over_code = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"
    cancelled_id, cancelled_code = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"

    active = make_runtime_state(active_id, active_code, phase=GamePhase.DAY)
    over = make_runtime_state(over_id, over_code, phase=GamePhase.GAME_OVER)
    cancelled = make_runtime_state(cancelled_id, cancelled_code, phase=GamePhase.CANCELLED)

    session = SessionLocal()
    try:
        create_database_game(session, active, ())
        create_database_game(session, over, ())
        create_database_game(session, cancelled, ())
        session.commit()

        GamePersistence(session).synchronize_game(active)
        GamePersistence(session).synchronize_game(over)
        GamePersistence(session).synchronize_game(cancelled)
        session.commit()

        registry = type(runtime_game_registry)()
        RuntimeGameRehydrator(session, registry).rehydrate()

        assert registry.contains(active_id)
        assert not registry.contains(over_id)
        assert not registry.contains(cancelled_id)

        assert registry.get(active_id).room_code == active_code
    finally:
        session.close()
        cleanup_game(active_id)
        cleanup_game(over_id)
        cleanup_game(cancelled_id)


def test_rehydrate_game_by_id():
    game_id, room_code = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"

    state = make_runtime_state(game_id, room_code, phase=GamePhase.NIGHT, round_number=1)

    session = SessionLocal()
    try:
        create_database_game(session, state, ())
        session.commit()
        GamePersistence(session).synchronize_state(state)
        session.commit()

        registry = type(runtime_game_registry)()
        rebuilt = RuntimeGameRehydrator(session, registry).rehydrate_game(game_id)

        assert rebuilt is not None
        assert rebuilt.phase_state.phase == GamePhase.NIGHT
        assert registry.contains(game_id)

        session.query(Game).filter(Game.id == game_id).update(
            {Game.status: GameStatus.GAME_OVER}
        )
        session.commit()
        session.expire_all()

        assert RuntimeGameRehydrator(session, registry).rehydrate_game(game_id) is None
    finally:
        session.close()
        cleanup_game(game_id)


def test_rehydrate_is_idempotent():
    game_id, room_code = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"

    state = make_runtime_state(game_id, room_code, phase=GamePhase.LOBBY)

    session = SessionLocal()
    try:
        create_database_game(session, state, ())
        session.commit()

        registry = type(runtime_game_registry)()
        rehydrator = RuntimeGameRehydrator(session, registry)
        rehydrator.rehydrate()
        rehydrator.rehydrate()

        assert registry.contains(game_id)
    finally:
        session.close()
        cleanup_game(game_id)


def test_rehydrate_from_null_columns_restores_default_empty_state():
    game_id, room_code = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"

    session = SessionLocal()
    try:
        # A game row that never received a runtime snapshot (pre-migration).
        session.add(
            Game(
                id=game_id,
                room_code=room_code,
                status=GameStatus.DAY,
                round_number=0,
                mode="normal",
                ruleset_version="1.0.0",
                role_config_version="1.0.0",
                mode_version="1.0.0",
                max_players=40,
            )
        )
        session.commit()

        registry = type(runtime_game_registry)()
        RuntimeGameRehydrator(session, registry).rehydrate()

        rebuilt = registry.get(game_id)
        assert rebuilt.day_vote_state == DayVoteState()
        assert rebuilt.metadata == {}
        assert rebuilt.starting_core_players is None
    finally:
        session.close()
        cleanup_game(game_id)


def test_rehydrate_multi_game_isolation():
    game_id_a, code_a = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"
    game_id_b, code_b = f"game-{uuid4().hex[:10]}", f"ROOM{uuid4().hex[:6].upper()}"

    state_a = make_runtime_state(game_id_a, code_a, phase=GamePhase.DAY, round_number=1)
    state_a.day_vote_state = DayVoteState(
        round_number=1,
        active_stage="TOP_GROUP",
        top_group_ids=("pa", "pb"),
    )
    state_a.metadata = {"day_interruption_pending": True}

    state_b = make_runtime_state(game_id_b, code_b, phase=GamePhase.NIGHT, round_number=2)
    state_b.metadata = {}

    session = SessionLocal()
    try:
        create_database_game(session, state_a, ())
        create_database_game(session, state_b, ())
        session.commit()
        GamePersistence(session).synchronize_state(state_a)
        GamePersistence(session).synchronize_state(state_b)
        session.commit()

        registry = type(runtime_game_registry)()
        RuntimeGameRehydrator(session, registry).rehydrate()

        rebuilt_a = registry.get(game_id_a)
        rebuilt_b = registry.get(game_id_b)

        assert rebuilt_a.phase_state.phase == GamePhase.DAY
        assert rebuilt_a.day_vote_state.active_stage == "TOP_GROUP"
        assert rebuilt_a.metadata == {"day_interruption_pending": True}

        assert rebuilt_b.phase_state.phase == GamePhase.NIGHT
        assert rebuilt_b.day_vote_state == DayVoteState()
        assert rebuilt_b.metadata == {}

        assert rebuilt_a.room_code != rebuilt_b.room_code
    finally:
        session.close()
        cleanup_game(game_id_a)
        cleanup_game(game_id_b)


# ---------------------------------------------------------------------------
# Restart recovery via the real API (registry clear + rehydrate)
# ---------------------------------------------------------------------------


def _create_game_in_round_zero_day_with_joins(extra_villager: bool = False):
    create_response = client.post("/games", json={"mode": "extended" if extra_villager else "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    names = ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi")
    if extra_villager:
        names += ("Ivan", "Judy", "Karl", "Liam")

    for name in names:
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201
        joins.append(response.json())

    assignments = [
        {"player_id": joins[0]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[1]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[2]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[6]["player_id"], "role_id": "godfather"},
        {"player_id": joins[7]["player_id"], "role_id": "assassin"},
    ]
    if extra_villager:
        assignments.extend([
            {"player_id": joins[8]["player_id"], "role_id": "normal_villager"},
            {"player_id": joins[9]["player_id"], "role_id": "normal_villager"},
            {"player_id": joins[10]["player_id"], "role_id": "normal_villager"},
            {"player_id": joins[11]["player_id"], "role_id": "diva"},
        ])

    start_response = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert start_response.status_code == 200

    setup_response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": assignments,
        },
    )
    assert setup_response.status_code == 200
    assert setup_response.json()["phase"] == "DAY"

    return created, joins


def _cleanup_game(game_id: str) -> None:
    """Clean up a game that may carry a god_player_id reference."""
    session = SessionLocal()
    try:
        game = session.get(Game, game_id)
        if game is not None:
            game.god_player_id = None
            session.commit()
    finally:
        session.close()
    cleanup_game(game_id)


def _simulate_restart() -> None:
    """Clear the in-memory registry and rehydrate from the database."""
    session = SessionLocal()
    try:
        runtime_game_registry.clear()
        RuntimeGameRehydrator(session, runtime_game_registry).rehydrate()
    finally:
        session.close()


def _cast_votes(room_code, joins, targets):
    for voter, target_id in zip(joins, targets):
        response = client.post(
            f"/games/{room_code}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "TOP_GROUP",
                "target_id": target_id,
            },
        )
        assert response.status_code == 200


def test_restart_during_active_top_group_resumes_and_finishes_day():
    # This test verifies restart recovery into Night. Use 9 Villagers + 3 Mafia
    # so that after one Villager is eliminated the core is still above the
    # small-game victory-check activation threshold (7 or fewer core players).
    # This keeps the fixture in DAY -> NIGHT without changing production victory
    # rules or role-mode availability.
    created, joins = _create_game_in_round_zero_day_with_joins(extra_villager=True)
    room_code = created["room_code"]
    game_id = created["id"]

    try:
        start_response = client.post(
            f"/games/{room_code}/god/day-vote/start-top-group",
            json={"god_token": created["god_token"]},
        )
        assert start_response.status_code == 200

        # Restart while TOP_GROUP voting is still active.
        _simulate_restart()

        state = runtime_game_registry.get(game_id)
        assert state.phase_state.phase == GamePhase.DAY
        assert state.day_vote_state.round_number == 0
        assert state.day_vote_state.active_stage == "TOP_GROUP"
        assert state.starting_core_players == 12

        session = SessionLocal()
        try:
            persisted = session.get(Game, game_id)
            assert persisted is not None
            assert persisted.day_vote_state["active_stage"] == "TOP_GROUP"
            assert persisted.starting_core_players == 12
        finally:
            session.close()

        vote_targets = [
            joins[0]["player_id"],
            joins[0]["player_id"],
            joins[0]["player_id"],
            joins[0]["player_id"],
            joins[1]["player_id"],
            joins[1]["player_id"],
            joins[1]["player_id"],
            joins[2]["player_id"],
        ]
        _cast_votes(room_code, joins, vote_targets)

        resolve_response = client.post(
            f"/games/{room_code}/god/day-vote/resolve-top-group",
            json={"god_token": created["god_token"]},
        )
        assert resolve_response.status_code == 200
        assert resolve_response.json()["complete"] is True
        assert resolve_response.json()["top_group_ids"] == [
            joins[0]["player_id"],
            joins[1]["player_id"],
        ]

        # Restart again inside the resolved-top-group window.
        _simulate_restart()

        state = runtime_game_registry.get(game_id)
        assert state.day_vote_state.active_stage is None
        assert state.day_vote_state.top_group_ids == (
            joins[0]["player_id"],
            joins[1]["player_id"],
        )

        start_final = client.post(
            f"/games/{room_code}/god/day-vote/start-final",
            json={"god_token": created["god_token"]},
        )
        assert start_final.status_code == 200
        assert start_final.json()["stage"] == "FINAL"

        for voter in joins[:4]:
            response = client.post(
                f"/games/{room_code}/vote",
                json={
                    "reconnect_token": voter["reconnect_token"],
                    "stage": "FINAL",
                    "target_id": joins[0]["player_id"],
                },
            )
            assert response.status_code == 200

        # Restart while the Final votes are in progress but not yet resolved.
        _simulate_restart()

        state = runtime_game_registry.get(game_id)
        assert state.day_vote_state.active_stage == "FINAL"
        assert state.day_vote_state.final_candidate_ids == (
            joins[0]["player_id"],
            joins[1]["player_id"],
        )

        complete_response = client.post(
            f"/games/{room_code}/god/day-vote/complete",
            json={"god_token": created["god_token"], "stage": "FINAL"},
        )
        assert complete_response.status_code == 200
        assert complete_response.json()["elimination_ids"] == [
            joins[0]["player_id"]
        ]

        state = runtime_game_registry.get(game_id)
        # Batch 1 keeps the interruption result in NIGHT; victory is checked
        # at the normal Morning -> Victory Check boundary.
        assert state.phase_state.phase == GamePhase.NIGHT
    finally:
        cleanup_game(game_id)


def test_restart_after_resolved_final_restores_uncompleted_state():
    created, joins = _create_game_in_round_zero_day_with_joins()
    room_code = created["room_code"]
    game_id = created["id"]

    try:
        start_response = client.post(
            f"/games/{room_code}/god/day-vote/start-top-group",
            json={"god_token": created["god_token"]},
        )
        assert start_response.status_code == 200

        vote_targets = [
            joins[0]["player_id"],
            joins[0]["player_id"],
            joins[0]["player_id"],
            joins[0]["player_id"],
            joins[1]["player_id"],
            joins[1]["player_id"],
            joins[1]["player_id"],
            joins[2]["player_id"],
        ]
        _cast_votes(room_code, joins, vote_targets)

        resolve_response = client.post(
            f"/games/{room_code}/god/day-vote/resolve-top-group",
            json={"god_token": created["god_token"]},
        )
        assert resolve_response.status_code == 200

        start_final = client.post(
            f"/games/{room_code}/god/day-vote/start-final",
            json={"god_token": created["god_token"]},
        )
        assert start_final.status_code == 200

        for voter in joins[:4]:
            response = client.post(
                f"/games/{room_code}/vote",
                json={
                    "reconnect_token": voter["reconnect_token"],
                    "stage": "FINAL",
                    "target_id": joins[0]["player_id"],
                },
            )
            assert response.status_code == 200

        resolve_final = client.post(
            f"/games/{room_code}/god/day-vote/resolve-final",
            json={"god_token": created["god_token"]},
        )
        assert resolve_final.status_code == 200
        assert resolve_final.json()["complete"] is True
        assert resolve_final.json()["requires_tie_break"] is False

        # Restart inside the resolved-final-but-not-yet-completed window.
        _simulate_restart()

        state = runtime_game_registry.get(game_id)
        assert state.phase_state.phase == GamePhase.DAY
        assert state.phase_state.round_number == 0
        assert state.day_vote_state.active_stage is None
        assert state.day_vote_state.final_candidate_ids == (
            joins[0]["player_id"],
            joins[1]["player_id"],
        )
        assert state.day_vote_state.tie_break_candidate_ids == ()

        # The elimination has been resolved but not applied yet.
        restored_target = state.players[joins[0]["player_id"]]
        assert restored_target.alive is True

        session = SessionLocal()
        try:
            persisted = session.get(Game, game_id)
            assert persisted is not None
            assert persisted.day_vote_state["active_stage"] is None
            assert persisted.day_vote_state["final_candidate_ids"] == [
                joins[0]["player_id"],
                joins[1]["player_id"],
            ]
        finally:
            session.close()
    finally:
        cleanup_game(game_id)


def test_restart_during_active_tie_break_resumes_voting():
    created, joins = _create_game_in_round_zero_day_with_joins()
    room_code = created["room_code"]
    game_id = created["id"]

    try:
        start_response = client.post(
            f"/games/{room_code}/god/day-vote/start-top-group",
            json={"god_token": created["god_token"]},
        )
        assert start_response.status_code == 200

        vote_targets = [
            joins[0]["player_id"],
            joins[0]["player_id"],
            joins[0]["player_id"],
            joins[0]["player_id"],
            joins[1]["player_id"],
            joins[1]["player_id"],
            joins[1]["player_id"],
            joins[2]["player_id"],
        ]
        _cast_votes(room_code, joins, vote_targets)

        resolve_response = client.post(
            f"/games/{room_code}/god/day-vote/resolve-top-group",
            json={"god_token": created["god_token"]},
        )
        assert resolve_response.status_code == 200

        start_final = client.post(
            f"/games/{room_code}/god/day-vote/start-final",
            json={"god_token": created["god_token"]},
        )
        assert start_final.status_code == 200

        for voter, target_id in zip(
            joins[:4],
            (
                joins[0]["player_id"],
                joins[0]["player_id"],
                joins[1]["player_id"],
                joins[1]["player_id"],
            ),
        ):
            response = client.post(
                f"/games/{room_code}/vote",
                json={
                    "reconnect_token": voter["reconnect_token"],
                    "stage": "FINAL",
                    "target_id": target_id,
                },
            )
            assert response.status_code == 200

        resolve_final = client.post(
            f"/games/{room_code}/god/day-vote/resolve-final",
            json={"god_token": created["god_token"]},
        )
        assert resolve_final.status_code == 200
        assert resolve_final.json()["requires_tie_break"] is True

        state = runtime_game_registry.get(game_id)
        assert state.day_vote_state.active_stage == "TIE_BREAK"
        assert state.day_vote_state.tie_break_candidate_ids == (
            joins[0]["player_id"],
            joins[1]["player_id"],
        )

        # Restart while the Tie-Break stage is pending God's start confirmation.
        _simulate_restart()

        state = runtime_game_registry.get(game_id)
        assert state.phase_state.phase == GamePhase.DAY
        assert state.day_vote_state.active_stage == "TIE_BREAK"
        assert state.day_vote_state.tie_break_candidate_ids == (
            joins[0]["player_id"],
            joins[1]["player_id"],
        )

        start_tie_break = client.post(
            f"/games/{room_code}/god/day-vote/start-tie-break",
            json={"god_token": created["god_token"]},
        )
        assert start_tie_break.status_code == 200
        assert start_tie_break.json()["stage"] == "TIE_BREAK"

        for voter, target_id in zip(
            joins[:4],
            (
                joins[0]["player_id"],
                joins[0]["player_id"],
                joins[0]["player_id"],
                joins[1]["player_id"],
            ),
        ):
            response = client.post(
                f"/games/{room_code}/vote",
                json={
                    "reconnect_token": voter["reconnect_token"],
                    "stage": "TIE_BREAK",
                    "target_id": target_id,
                },
            )
            assert response.status_code == 200

        # Restart again after the Tie-Break submissions are recorded but
        # before God completes the day. Both the active stage and the
        # submitted votes must survive.
        _simulate_restart()

        state = runtime_game_registry.get(game_id)
        assert state.day_vote_state.active_stage == "TIE_BREAK"
        assert state.day_vote_state.tie_break_candidate_ids == (
            joins[0]["player_id"],
            joins[1]["player_id"],
        )

        complete_response = client.post(
            f"/games/{room_code}/god/day-vote/complete",
            json={"god_token": created["god_token"], "stage": "TIE_BREAK"},
        )
        assert complete_response.status_code == 200
        assert complete_response.json()["elimination_ids"] == [
            joins[0]["player_id"]
        ]

        state = runtime_game_registry.get(game_id)
        assert state.phase_state.phase == GamePhase.NIGHT
    finally:
        cleanup_game(game_id)


def test_restart_with_pending_interruption_restores_god_decision():
    created, joins = _create_game_in_round_zero_day_with_joins()
    room_code = created["room_code"]
    game_id = created["id"]

    request_id = f"req-{uuid4().hex[:8]}"
    actor_id = joins[0]["player_id"]
    target_id = joins[1]["player_id"]

    try:
        session = SessionLocal()
        try:
            state = runtime_game_registry.get(game_id)
            state.metadata["day_interruption_requests"] = [
                {
                    "request_id": request_id,
                    "actor_id": actor_id,
                    "kind": "KING",
                    "target_id": target_id,
                    "accepted_at": 1234.5,
                },
                {
                    "request_id": f"req-{uuid4().hex[:8]}",
                    "actor_id": joins[1]["player_id"],
                    "kind": "SUICIDE_BOMBER",
                    "target_id": joins[2]["player_id"],
                    "accepted_at": 1234.5,
                },
            ]
            state.metadata["day_interruption_pending"] = True
            GamePersistence(session).synchronize_state(state)
            session.commit()
        finally:
            session.close()

        # Restart while the daytime interruption is awaiting God's decision.
        _simulate_restart()

        state = runtime_game_registry.get(game_id)
        assert state.metadata.get("day_interruption_pending") is True
        assert state.metadata["day_interruption_requests"][0]["request_id"] == request_id
        assert len(state.metadata["day_interruption_requests"]) == 2
        assert {
            request["kind"] for request in state.metadata["day_interruption_requests"]
        } == {"KING", "SUICIDE_BOMBER"}
        assert all(
            request["accepted_at"] == 1234.5
            for request in state.metadata["day_interruption_requests"]
        )
        assert state.phase_state.phase == GamePhase.DAY

        resolve_response = client.post(
            f"/games/{room_code}/god/day-interruption/resolve",
            json={
                "god_token": created["god_token"],
                "winning_request_id": request_id,
            },
        )
        assert resolve_response.status_code == 200
        data = resolve_response.json()
        assert data["outcome"] == "KING_WINS"
        assert data["winning_request_id"] == request_id

        state = runtime_game_registry.get(game_id)
        # Batch 1 keeps the interruption result in NIGHT; victory is checked
        # at the normal Morning -> Victory Check boundary.
        assert state.phase_state.phase == GamePhase.NIGHT
    finally:
        cleanup_game(game_id)


# ---------------------------------------------------------------------------
# Migration upgrade + downgrade against an isolated scratch database
# ---------------------------------------------------------------------------

BACKEND_DIR = Path(__file__).resolve().parent.parent


def _scratch_database_url() -> tuple[URL, str]:
    """Return (admin maintenance URL, scratch DB name)."""
    db_name = f"mm_migration_test_{uuid4().hex[:8]}"

    admin_url = URL.create(
        drivername="postgresql+psycopg",
        username=DATABASE_URL.username,
        password=DATABASE_URL.password,
        host=DATABASE_URL.host,
        port=DATABASE_URL.port,
        database="postgres",
    )

    return admin_url, db_name


def test_migration_upgrade_and_downgrade():
    admin_url, db_name = _scratch_database_url()
    scratch_url = admin_url.set(database=db_name)

    admin_engine = create_engine(admin_url, isolation_level="AUTOCOMMIT")
    with admin_engine.connect() as conn:
        conn.execute(text(f'CREATE DATABASE "{db_name}"'))

    scratch_engine = create_engine(scratch_url)
    env = dict(os.environ)
    env["DB_NAME"] = db_name
    python = sys.executable

    try:
        upgrade_to_head = subprocess.run(
            [python, "-m", "alembic", "upgrade", "head"],
            cwd=str(BACKEND_DIR),
            env=env,
            capture_output=True,
            text=True,
        )
        assert upgrade_to_head.returncode == 0, upgrade_to_head.stderr

        with scratch_engine.connect() as conn:
            columns = [
                row[0]
                for row in conn.execute(
                    text(
                        "select column_name from information_schema.columns "
                        "where table_name in ('games','game_players') "
                        "and column_name in "
                        "('starting_core_players','paused_from','day_vote_state','runtime_metadata','player_metadata')"
                    )
                )
            ]

        assert {
            "starting_core_players",
            "paused_from",
            "day_vote_state",
            "runtime_metadata",
            "player_metadata",
        }.issubset(set(columns))

        downgrade_to_base = subprocess.run(
            [python, "-m", "alembic", "downgrade", "base"],
            cwd=str(BACKEND_DIR),
            env=env,
            capture_output=True,
            text=True,
        )
        assert downgrade_to_base.returncode == 0, downgrade_to_base.stderr

        with scratch_engine.connect() as conn:
            remaining = conn.execute(
                text(
                    "select count(*) from information_schema.columns "
                    "where table_name in ('games','game_players') "
                    "and column_name in "
                    "('starting_core_players','paused_from','day_vote_state','runtime_metadata','player_metadata')"
                )
            ).scalar()

        assert remaining == 0

        re_upgrade = subprocess.run(
            [python, "-m", "alembic", "upgrade", "head"],
            cwd=str(BACKEND_DIR),
            env=env,
            capture_output=True,
            text=True,
        )
        assert re_upgrade.returncode == 0, re_upgrade.stderr
    finally:
        scratch_engine.dispose()
        admin_engine.dispose()
        with admin_engine.connect() as conn:
            conn.execute(text(f'DROP DATABASE IF EXISTS "{db_name}"'))
        admin_engine.dispose()