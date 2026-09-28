from datetime import datetime, timedelta, timezone

from fastapi.testclient import TestClient

from app.main import app
from app.runtime import runtime_game_registry


client = TestClient(app)


def test_create_game_normal_mode():
    response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert response.status_code == 201

    data = response.json()

    assert data["status"] == "LOBBY"
    assert data["mode"] == "normal"
    assert data["ruleset_version"] == "1.0.0"
    assert data["role_config_version"] == "1.0.0"
    assert data["mode_version"] == "1.0.0"
    assert data["max_players"] == 40

    assert len(data["id"]) == 36
    assert len(data["room_code"]) == 6
    assert data["room_code"].isalnum()
    assert data["room_code"].isupper()


def test_create_game_registers_runtime_state():
    response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert response.status_code == 201

    data = response.json()
    state = runtime_game_registry.get(data["id"])

    assert state.game_id == data["id"]
    assert state.room_code == data["room_code"]
    assert state.phase_state.phase.value == "LOBBY"
    assert state.phase_state.round_number == 0
    assert state.mode == "normal"
    assert state.ruleset_version == "1.0.0"
    assert state.role_config_version == "1.0.0"
    assert state.mode_version == "1.0.0"
    assert state.max_players == 40
    assert state.players == {}


def test_create_game_extended_mode():
    response = client.post(
        "/games",
        json={"mode": "extended"},
    )

    assert response.status_code == 201

    data = response.json()

    assert data["status"] == "LOBBY"
    assert data["mode"] == "extended"


def test_create_game_turbo_mode():
    response = client.post(
        "/games",
        json={"mode": "turbo"},
    )

    assert response.status_code == 201

    data = response.json()

    assert data["status"] == "LOBBY"
    assert data["mode"] == "turbo"


def test_create_game_rejects_invalid_mode():
    response = client.post(
        "/games",
        json={"mode": "invalid"},
    )

    assert response.status_code == 422

    data = response.json()

    assert "Unsupported mode" in data["detail"]


def test_create_game_rejects_empty_mode():
    response = client.post(
        "/games",
        json={"mode": ""},
    )

    assert response.status_code == 422


def test_create_game_normalizes_mode_case():
    response = client.post(
        "/games",
        json={"mode": "NORMAL"},
    )

    assert response.status_code == 201
    assert response.json()["mode"] == "normal"


def test_create_game_normalizes_mode_whitespace():
    response = client.post(
        "/games",
        json={"mode": "  turbo  "},
    )

    assert response.status_code == 201
    assert response.json()["mode"] == "turbo"


def test_create_game_requires_mode():
    response = client.post(
        "/games",
        json={},
    )

    assert response.status_code == 422


def test_create_game_room_codes_are_unique():
    first = client.post(
        "/games",
        json={"mode": "normal"},
    )
    second = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert first.status_code == 201
    assert second.status_code == 201

    first_data = first.json()
    second_data = second.json()

    assert first_data["room_code"] != second_data["room_code"]
    assert first_data["id"] != second_data["id"]


def test_get_game_returns_public_game_information():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    created = create_response.json()
    room_code = created["room_code"]

    response = client.get(f"/games/{room_code}")

    assert response.status_code == 200

    data = response.json()

    assert data["id"] == created["id"]
    assert data["room_code"] == room_code
    assert data["status"] == "LOBBY"
    assert data["round_number"] == 0
    assert data["mode"] == "normal"
    assert data["ruleset_version"] == "1.0.0"
    assert data["role_config_version"] == "1.0.0"
    assert data["mode_version"] == "1.0.0"
    assert data["max_players"] == 40
    assert data["player_count"] == 0

    assert "players" not in data
    assert "roles" not in data
    assert "powers" not in data


def test_get_game_normalizes_room_code_case():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.get(
        f"/games/{room_code.lower()}",
    )

    assert response.status_code == 200
    assert response.json()["room_code"] == room_code


def test_get_game_normalizes_room_code_whitespace():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.get(
        f"/games/%20{room_code}%20",
    )

    assert response.status_code == 200
    assert response.json()["room_code"] == room_code


def test_get_game_returns_404_for_unknown_room():
    response = client.get("/games/ZZZZZZ")

    assert response.status_code == 404

    data = response.json()

    assert data["detail"] == "Game not found."


def test_join_game_successfully_creates_player_and_session():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert response.status_code == 201

    data = response.json()

    assert data["game_id"] == create_response.json()["id"]
    assert data["room_code"] == room_code
    assert len(data["player_id"]) == 36
    assert len(data["session_id"]) == 36
    assert data["display_name"] == "Alice"
    assert data["seat"] == 1
    assert data["status"] == "LOBBY"
    assert isinstance(data["reconnect_token"], str)
    assert len(data["reconnect_token"]) > 20


def test_join_game_registers_runtime_player_state():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    created = create_response.json()
    room_code = created["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    joined = join_response.json()
    state = runtime_game_registry.get(created["id"])
    player = state.players[joined["player_id"]]

    assert player.player_id == joined["player_id"]
    assert player.display_name == "Alice"
    assert player.seat == 1
    assert player.alive is True
    assert player.in_game is True
    assert player.original_role is None
    assert player.current_role is None
    assert player.original_alignment is None
    assert player.current_alignment is None
    assert player.team is None
    assert player.statuses is None
    assert player.powers is None
    assert player.role_history is None
    assert player.death_info is None
    assert player.connection_state == "CONNECTED"


def test_join_game_assigns_next_available_seat():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    first = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )
    second = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Bob"},
    )

    assert first.status_code == 201
    assert second.status_code == 201

    assert first.json()["seat"] == 1
    assert second.json()["seat"] == 2
    assert first.json()["player_id"] != second.json()["player_id"]
    assert first.json()["session_id"] != second.json()["session_id"]
    assert first.json()["reconnect_token"] != second.json()["reconnect_token"]


def test_join_game_rejects_duplicate_display_name():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    first = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )
    second = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "alice"},
    )

    assert first.status_code == 201
    assert second.status_code == 409
    assert second.json()["detail"] == (
        "Display name is already in use in this game."
    )


def test_join_game_returns_404_for_unknown_room():
    response = client.post(
        "/games/ZZZZZZ/join",
        json={"display_name": "Alice"},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found."


def test_join_game_rejects_non_lobby_game():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert response.status_code == 201

    from app.database import SessionLocal
    from app.models.game import Game, GameStatus

    db = SessionLocal()

    try:
        game = (
            db.query(Game)
            .filter(Game.room_code == room_code)
            .first()
        )

        assert game is not None

        game.status = GameStatus.GAME_OVER
        db.commit()
    finally:
        db.close()

    second_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Bob"},
    )

    assert second_response.status_code == 409
    assert second_response.json()["detail"] == (
        "Game is no longer accepting new players."
    )


def test_join_game_rejects_empty_display_name():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": ""},
    )

    assert response.status_code == 422


def test_join_game_rejects_whitespace_only_display_name():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "   "},
    )

    assert response.status_code == 422


def test_join_game_trims_display_name():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "  Alice  "},
    )

    assert response.status_code == 201
    assert response.json()["display_name"] == "Alice"


def test_join_game_rejects_display_name_over_64_characters():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "A" * 65},
    )

    assert response.status_code == 422


def test_disconnect_game_successfully_disconnects_player():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    joined = join_response.json()

    response = client.post(
        f"/games/{room_code}/disconnect",
        json={
            "reconnect_token": joined["reconnect_token"],
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["game_id"] == joined["game_id"]
    assert data["room_code"] == room_code
    assert data["player_id"] == joined["player_id"]
    assert data["session_id"] == joined["session_id"]
    assert data["display_name"] == "Alice"
    assert data["seat"] == 1
    assert data["connected"] is False
    assert data["game_status"] == "LOBBY"


    state = runtime_game_registry.get(joined["game_id"])
    assert state.players[joined["player_id"]].connection_state == "DISCONNECTED"


def test_disconnect_does_not_remove_player_from_game():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    joined = join_response.json()

    disconnect_response = client.post(
        f"/games/{room_code}/disconnect",
        json={
            "reconnect_token": joined["reconnect_token"],
        },
    )

    assert disconnect_response.status_code == 200

    game_response = client.get(
        f"/games/{room_code}",
    )

    assert game_response.status_code == 200
    assert game_response.json()["player_count"] == 1

    from app.database import SessionLocal
    from app.models.game_player import GamePlayer

    db = SessionLocal()

    try:
        player = (
            db.query(GamePlayer)
            .filter(GamePlayer.id == joined["player_id"])
            .first()
        )

        assert player is not None
        assert player.in_game is True
        assert player.alive is True
        assert player.connection_state == "DISCONNECTED"
    finally:
        db.close()


def test_reconnect_game_restores_same_player_session_and_seat():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    joined = join_response.json()

    disconnect_response = client.post(
        f"/games/{room_code}/disconnect",
        json={
            "reconnect_token": joined["reconnect_token"],
        },
    )

    assert disconnect_response.status_code == 200

    reconnect_response = client.post(
        f"/games/{room_code}/reconnect",
        json={
            "reconnect_token": joined["reconnect_token"],
        },
    )

    assert reconnect_response.status_code == 200

    reconnected = reconnect_response.json()

    assert reconnected["game_id"] == joined["game_id"]
    assert reconnected["room_code"] == room_code
    assert reconnected["player_id"] == joined["player_id"]
    assert reconnected["session_id"] == joined["session_id"]
    assert reconnected["display_name"] == joined["display_name"]
    assert reconnected["seat"] == joined["seat"]
    assert reconnected["status"] == "LOBBY"


    state = runtime_game_registry.get(joined["game_id"])
    assert state.players[joined["player_id"]].connection_state == "CONNECTED"


def test_reconnect_game_invalid_token_returns_conflict():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.post(
        f"/games/{room_code}/reconnect",
        json={
            "reconnect_token": "invalid-reconnect-token",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid reconnect token."


def test_disconnect_game_invalid_token_returns_conflict():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    response = client.post(
        f"/games/{room_code}/disconnect",
        json={
            "reconnect_token": "invalid-reconnect-token",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid reconnect token."


def test_reconnect_game_rejects_already_connected_session():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    token = join_response.json()["reconnect_token"]

    response = client.post(
        f"/games/{room_code}/reconnect",
        json={
            "reconnect_token": token,
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Player session is already connected."
    )


def test_reconnect_game_wrong_room_does_not_mutate_session():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    joined = join_response.json()
    token = joined["reconnect_token"]

    disconnect_response = client.post(
        f"/games/{room_code}/disconnect",
        json={"reconnect_token": token},
    )

    assert disconnect_response.status_code == 200

    state = runtime_game_registry.get(joined["game_id"])
    assert state.players[joined["player_id"]].connection_state == "DISCONNECTED"

    response = client.post(
        "/games/ZZZZZZ/reconnect",
        json={"reconnect_token": token},
    )

    assert response.status_code == 404

    state = runtime_game_registry.get(joined["game_id"])
    assert state.players[joined["player_id"]].connection_state == "DISCONNECTED"


def test_reconnect_game_returns_404_for_wrong_room():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    token = join_response.json()["reconnect_token"]

    client.post(
        f"/games/{room_code}/disconnect",
        json={
            "reconnect_token": token,
        },
    )

    response = client.post(
        "/games/ZZZZZZ/reconnect",
        json={
            "reconnect_token": token,
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found."


def test_disconnect_game_wrong_room_does_not_mutate_session():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    joined = join_response.json()
    token = joined["reconnect_token"]

    response = client.post(
        "/games/ZZZZZZ/disconnect",
        json={"reconnect_token": token},
    )

    assert response.status_code == 404

    state = runtime_game_registry.get(joined["game_id"])
    assert state.players[joined["player_id"]].connection_state == "CONNECTED"

    from app.database import SessionLocal
    from app.models.player_session import PlayerSession

    db = SessionLocal()

    try:
        session = (
            db.query(PlayerSession)
            .filter(PlayerSession.id == joined["session_id"])
            .first()
        )

        assert session is not None
        assert session.connected is True
    finally:
        db.close()


def test_disconnect_game_returns_404_for_wrong_room():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    token = join_response.json()["reconnect_token"]

    response = client.post(
        "/games/ZZZZZZ/disconnect",
        json={
            "reconnect_token": token,
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found."


def test_reconnect_game_rejects_expired_window():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    joined = join_response.json()

    disconnect_response = client.post(
        f"/games/{room_code}/disconnect",
        json={
            "reconnect_token": joined["reconnect_token"],
        },
    )

    assert disconnect_response.status_code == 200

    from app.database import SessionLocal
    from app.models.player_session import PlayerSession

    db = SessionLocal()

    try:
        session = (
            db.query(PlayerSession)
            .filter(PlayerSession.id == joined["session_id"])
            .first()
        )

        assert session is not None

        session.reconnect_deadline = (
            datetime.now(timezone.utc) - timedelta(seconds=1)
        )

        db.commit()
    finally:
        db.close()

    response = client.post(
        f"/games/{room_code}/reconnect",
        json={
            "reconnect_token": joined["reconnect_token"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Reconnect window has expired."
    )


def test_reconnect_game_rejects_player_removed_from_game():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]

    join_response = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "Alice"},
    )

    assert join_response.status_code == 201

    joined = join_response.json()

    disconnect_response = client.post(
        f"/games/{room_code}/disconnect",
        json={
            "reconnect_token": joined["reconnect_token"],
        },
    )

    assert disconnect_response.status_code == 200

    from app.database import SessionLocal
    from app.models.game_player import GamePlayer

    db = SessionLocal()

    try:
        player = (
            db.query(GamePlayer)
            .filter(GamePlayer.id == joined["player_id"])
            .first()
        )

        assert player is not None

        player.in_game = False
        player.alive = False
        player.left_at = datetime.now(timezone.utc)
        db.commit()
    finally:
        db.close()

    response = client.post(
        f"/games/{room_code}/reconnect",
        json={
            "reconnect_token": joined["reconnect_token"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Player is no longer in the game."
    )

def test_god_start_role_assignment_successfully_transitions_game():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    created = create_response.json()

    response = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={
            "god_token": created["god_token"],
        },
    )

    assert response.status_code == 200

    data = response.json()

    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["status"] == "ROLE_ASSIGNMENT"
    assert data["phase"] == "ROLE_ASSIGNMENT"
    assert data["round_number"] == 0

    runtime_state = runtime_game_registry.get(created["id"])

    assert runtime_state.phase_state.phase.value == "ROLE_ASSIGNMENT"
    assert runtime_state.phase_state.round_number == 0

    game_response = client.get(
        f"/games/{created['room_code']}",
    )

    assert game_response.status_code == 200
    assert game_response.json()["status"] == "ROLE_ASSIGNMENT"


def test_god_start_role_assignment_rejects_invalid_token():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    created = create_response.json()

    response = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={
            "god_token": "invalid-god-token",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."

    runtime_state = runtime_game_registry.get(created["id"])

    assert runtime_state.phase_state.phase.value == "LOBBY"


def test_god_start_role_assignment_rejects_god_token_from_another_game():
    first_response = client.post(
        "/games",
        json={"mode": "normal"},
    )
    second_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.post(
        f"/games/{second['room_code']}/god/start-role-assignment",
        json={
            "god_token": first["god_token"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "God session is not authorized for this game."
    )

    first_state = runtime_game_registry.get(first["id"])
    second_state = runtime_game_registry.get(second["id"])

    assert first_state.phase_state.phase.value == "LOBBY"
    assert second_state.phase_state.phase.value == "LOBBY"


def test_god_start_role_assignment_returns_404_for_wrong_room():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    created = create_response.json()

    response = client.post(
        "/games/ZZZZZZ/god/start-role-assignment",
        json={
            "god_token": created["god_token"],
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found."

    runtime_state = runtime_game_registry.get(created["id"])

    assert runtime_state.phase_state.phase.value == "LOBBY"


def test_god_start_role_assignment_rejects_second_transition():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )

    assert create_response.status_code == 201

    created = create_response.json()
    endpoint = (
        f"/games/{created['room_code']}/god/start-role-assignment"
    )
    payload = {
        "god_token": created["god_token"],
    }

    first_response = client.post(
        endpoint,
        json=payload,
    )

    assert first_response.status_code == 200
    assert first_response.json()["phase"] == "ROLE_ASSIGNMENT"

    second_response = client.post(
        endpoint,
        json=payload,
    )

    assert second_response.status_code == 409
    assert second_response.json()["detail"] == (
    "Operation requires phase 'LOBBY', but current phase is 'ROLE_ASSIGNMENT'."
    )

    runtime_state = runtime_game_registry.get(created["id"])

    assert runtime_state.phase_state.phase.value == "ROLE_ASSIGNMENT"

def test_god_setup_roles_successfully_starts_round_zero():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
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

    start_response = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert start_response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": assignments,
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["status"] == "DAY"
    assert data["phase"] == "DAY"
    assert data["round_number"] == 0

    state = runtime_game_registry.get(created["id"])
    assert state.phase_state.phase.value == "DAY"
    assert state.phase_state.round_number == 0
    assert state.starting_core_players == 8

    assert state.players[joins[0]["player_id"]].current_role == "normal_villager"
    assert state.players[joins[6]["player_id"]].current_role == "godfather"
    assert state.players[joins[7]["player_id"]].current_role == "assassin"


def test_god_update_round_zero_roles_successfully_swaps_roles():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])

    response = client.post(
        f"/games/{created['room_code']}/god/update-round-zero-roles",
        json={
            "god_token": created["god_token"],
            "assignments": [
                {"player_id": joins[0]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[1]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[2]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[5]["player_id"], "role_id": "godfather"},
                {"player_id": joins[6]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[7]["player_id"], "role_id": "assassin"},
            ],
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["phase"] == "DAY"
    assert data["round_number"] == 0
    assert data["starting_core_players"] == 8
    assert data["assignment_count"] == 8
    assert state.players[joins[5]["player_id"]].current_role == "godfather"
    assert state.players[joins[6]["player_id"]].current_role == "normal_villager"


def test_god_update_round_zero_roles_rejects_after_voting_starts():
    created, joins = _create_game_in_round_zero_day_with_joins()
    start = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )
    assert start.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/update-round-zero-roles",
        json={
            "god_token": created["god_token"],
            "assignments": [
                {"player_id": joins[0]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[1]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[2]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[4]["player_id"], "role_id": "godfather"},
                {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[6]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[7]["player_id"], "role_id": "assassin"},
            ],
        },
    )

    assert response.status_code == 409
    assert "daytime voting has started" in response.json()["detail"]


def test_god_setup_roles_rejects_incomplete_assignments():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201
        joins.append(response.json())

    client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )

    response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": [
                {"player_id": joins[0]["player_id"], "role_id": "normal_villager"},
            ],
        },
    )

    assert response.status_code == 422
    assert "Manual role assignment is missing player(s):" in response.json()["detail"]

    state = runtime_game_registry.get(created["id"])
    assert state.phase_state.phase.value == "ROLE_ASSIGNMENT"


def test_god_setup_roles_rejects_invalid_god_token():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": "invalid-god-token",
            "assignments": [
                {"player_id": "unused-player", "role_id": "normal_villager"},
            ],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_setup_roles_rejects_when_not_in_role_assignment_phase():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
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

    client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )

    first_response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": assignments,
        },
    )
    assert first_response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": assignments,
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Operation requires phase 'ROLE_ASSIGNMENT', but current phase is 'DAY'."
    )


def test_god_setup_roles_rejects_god_token_from_another_game():
    first_response = client.post("/games", json={"mode": "normal"})
    second_response = client.post("/games", json={"mode": "normal"})

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.post(
        f"/games/{second['room_code']}/god/setup-roles",
        json={
            "god_token": first["god_token"],
            "assignments": [
                {"player_id": "unused-player", "role_id": "normal_villager"},
            ],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "God session is not authorized for this game."
    )



def _create_game_in_round_zero_day():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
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
    assert setup_response.json()["round_number"] == 0

    return created


def test_god_start_night_successfully_transitions_round_zero_day():
    created = _create_game_in_round_zero_day()

    response = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["status"] == "NIGHT"
    assert data["phase"] == "NIGHT"
    assert data["round_number"] == 0

    state = runtime_game_registry.get(created["id"])
    assert state.phase_state.phase.value == "NIGHT"
    assert state.phase_state.round_number == 0

    game_response = client.get(f"/games/{created['room_code']}")
    assert game_response.status_code == 200
    game_data = game_response.json()
    assert game_data["status"] == "NIGHT"
    assert game_data["round_number"] == 0


def test_god_start_night_rejects_invalid_god_token():
    created = _create_game_in_round_zero_day()

    response = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_start_night_rejects_god_token_from_another_game():
    first_response = client.post("/games", json={"mode": "normal"})
    second_response = client.post("/games", json={"mode": "normal"})

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.post(
        f"/games/{second['room_code']}/god/start-night",
        json={"god_token": first["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "God session is not authorized for this game."
    )


def test_god_start_night_rejects_when_not_in_day_phase():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    response = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Operation requires phase 'DAY', but current phase is 'LOBBY'."
    )


def _create_game_in_round_zero_night():
    created = _create_game_in_round_zero_day()

    response = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    assert response.json()["phase"] == "NIGHT"
    assert response.json()["round_number"] == 0

    return created


def test_god_start_morning_successfully_transitions_round_zero_night():
    created = _create_game_in_round_zero_night()

    response = client.post(
        f"/games/{created['room_code']}/god/start-morning",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["status"] == "MORNING"
    assert data["phase"] == "MORNING"
    assert data["round_number"] == 0

    state = runtime_game_registry.get(created["id"])
    assert state.phase_state.phase.value == "MORNING"
    assert state.phase_state.round_number == 0

    game_response = client.get(f"/games/{created['room_code']}")
    assert game_response.status_code == 200
    game_data = game_response.json()
    assert game_data["status"] == "MORNING"
    assert game_data["round_number"] == 0


def test_god_start_morning_rejects_invalid_god_token():
    created = _create_game_in_round_zero_night()

    response = client.post(
        f"/games/{created['room_code']}/god/start-morning",
        json={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_start_morning_rejects_god_token_from_another_game():
    first_response = client.post("/games", json={"mode": "normal"})
    second_response = client.post("/games", json={"mode": "normal"})

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.post(
        f"/games/{second['room_code']}/god/start-morning",
        json={"god_token": first["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "God session is not authorized for this game."
    )


def test_god_start_morning_rejects_when_not_in_night_phase():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    response = client.post(
        f"/games/{created['room_code']}/god/start-morning",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Operation requires phase 'NIGHT', but current phase is 'LOBBY'."
    )


def _create_game_in_round_zero_morning():
    created = _create_game_in_round_zero_night()

    response = client.post(
        f"/games/{created['room_code']}/god/start-morning",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    assert response.json()["phase"] == "MORNING"
    assert response.json()["round_number"] == 0

    return created


def test_god_start_victory_check_successfully_transitions_round_zero_morning():
    created = _create_game_in_round_zero_morning()

    response = client.post(
        f"/games/{created['room_code']}/god/start-victory-check",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["status"] == "VICTORY_CHECK"
    assert data["phase"] == "VICTORY_CHECK"
    assert data["round_number"] == 0

    state = runtime_game_registry.get(created["id"])
    assert state.phase_state.phase.value == "VICTORY_CHECK"
    assert state.phase_state.round_number == 0

    game_response = client.get(f"/games/{created['room_code']}")
    assert game_response.status_code == 200
    game_data = game_response.json()
    assert game_data["status"] == "VICTORY_CHECK"
    assert game_data["round_number"] == 0


def test_god_start_victory_check_rejects_invalid_god_token():
    created = _create_game_in_round_zero_morning()

    response = client.post(
        f"/games/{created['room_code']}/god/start-victory-check",
        json={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_start_victory_check_rejects_god_token_from_another_game():
    first_response = client.post("/games", json={"mode": "normal"})
    second_response = client.post("/games", json={"mode": "normal"})

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.post(
        f"/games/{second['room_code']}/god/start-victory-check",
        json={"god_token": first["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "God session is not authorized for this game."
    )


def _create_game_in_round_zero_victory_check():
    created = _create_game_in_round_zero_morning()

    response = client.post(
        f"/games/{created['room_code']}/god/start-victory-check",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    assert response.json()["phase"] == "VICTORY_CHECK"

    return created


def test_god_resolve_victory_check_continues_to_next_day():
    created = _create_game_in_round_zero_victory_check()

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-victory-check",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()

    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["status"] == "DAY"
    assert data["phase"] == "DAY"
    assert data["round_number"] == 1
    assert data["outcome"] == "CONTINUE"
    assert data["living_mafia"] == 2
    assert data["living_villagers"] == 6
    assert data["living_core_players"] == 8
    assert data["check_activated"] is True
    assert data["activation_threshold"] == 7
    assert data["mafia_ratio_met"] is False
    assert data["all_mafia_eliminated"] is False

    state = runtime_game_registry.get(created["id"])
    assert state.phase_state.phase.value == "DAY"
    assert state.phase_state.round_number == 1


def test_god_resolve_victory_check_declares_villager_win():
    created = _create_game_in_round_zero_victory_check()
    state = runtime_game_registry.get(created["id"])

    mafia_player_ids = [
        player_id
        for player_id, player in state.players.items()
        if player.current_alignment == "MAFIA"
    ]
    assert len(mafia_player_ids) == 2

    for player_id in mafia_player_ids:
        state.players[player_id].alive = False

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-victory-check",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()

    assert data["status"] == "GAME_OVER"
    assert data["phase"] == "GAME_OVER"
    assert data["round_number"] == 0
    assert data["outcome"] == "VILLAGER_WIN"
    assert data["living_mafia"] == 0
    assert data["living_villagers"] == 6
    assert data["living_core_players"] == 6
    assert data["check_activated"] is True
    assert data["activation_threshold"] == 7
    assert data["mafia_ratio_met"] is False
    assert data["all_mafia_eliminated"] is True

    state = runtime_game_registry.get(created["id"])
    assert state.phase_state.phase.value == "GAME_OVER"
    assert state.phase_state.round_number == 0


def test_god_resolve_victory_check_declares_mafia_win_when_mafia_equal_villagers():
    created = _create_game_in_round_zero_victory_check()
    state = runtime_game_registry.get(created["id"])

    villager_player_ids = [
        player_id
        for player_id, player in state.players.items()
        if player.current_alignment == "VILLAGER"
    ]
    assert len(villager_player_ids) == 6

    for player_id in villager_player_ids[:4]:
        state.players[player_id].alive = False

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-victory-check",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()

    assert data["status"] == "GAME_OVER"
    assert data["phase"] == "GAME_OVER"
    assert data["round_number"] == 0
    assert data["outcome"] == "MAFIA_WIN"
    assert data["living_mafia"] == 2
    assert data["living_villagers"] == 2
    assert data["living_core_players"] == 4
    assert data["check_activated"] is True
    assert data["activation_threshold"] == 7
    assert data["mafia_ratio_met"] is True
    assert data["all_mafia_eliminated"] is False

    state = runtime_game_registry.get(created["id"])
    assert state.phase_state.phase.value == "GAME_OVER"
    assert state.phase_state.round_number == 0


def test_god_resolve_victory_check_rejects_when_not_in_victory_check_phase():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-victory-check",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Operation requires phase 'VICTORY_CHECK', "
        "but current phase is 'LOBBY'."
    )


def test_god_start_victory_check_rejects_when_not_in_morning_phase():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    response = client.post(
        f"/games/{created['room_code']}/god/start-victory-check",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Operation requires phase 'MORNING', but current phase is 'LOBBY'."
    )


# ---------------------------------------------------------------------------
# Day vote API
# ---------------------------------------------------------------------------


def _create_game_in_round_zero_day_with_joins():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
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
    assert setup_response.json()["round_number"] == 0

    return created, joins


def test_god_start_day_vote_top_group_successfully_starts_voting():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 0
    assert data["stage"] == "TOP_GROUP"

    state = runtime_game_registry.get(created["id"])
    assert state.day_vote_state.round_number == 0
    assert state.day_vote_state.active_stage == "TOP_GROUP"


def test_god_start_day_vote_top_group_rejects_invalid_god_token():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_start_day_vote_top_group_rejects_god_token_from_another_game():
    first_response = client.post("/games", json={"mode": "normal"})
    second_response = client.post("/games", json={"mode": "normal"})

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.post(
        f"/games/{second['room_code']}/god/day-vote/start-top-group",
        json={"god_token": first["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "God session is not authorized for this game."
    )


def test_god_start_day_vote_top_group_rejects_non_day_phase():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Daytime voting is only available during the day phase."
    )


def test_god_resolve_day_vote_top_group_successfully_resolves_votes():
    created, joins = _create_game_in_round_zero_day_with_joins()

    start_response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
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

    for voter, target_id in zip(joins, vote_targets):
        response = client.post(
            f"/games/{created['room_code']}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "TOP_GROUP",
                "target_id": target_id,
            },
        )
        assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/resolve-top-group",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()

    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 0
    assert data["stage"] == "TOP_GROUP"
    assert data["complete"] is True
    assert set(data["legal_candidate_ids"]) == {
        join["player_id"] for join in joins
    }
    assert data["vote_counts"][joins[0]["player_id"]] == 4
    assert data["vote_counts"][joins[1]["player_id"]] == 3
    assert data["vote_counts"][joins[2]["player_id"]] == 1
    assert data["top_group_ids"] == [joins[0]["player_id"], joins[1]["player_id"]]

    state = runtime_game_registry.get(created["id"])
    assert state.day_vote_state.active_stage is None
    assert state.day_vote_state.top_group_ids == (joins[0]["player_id"], joins[1]["player_id"])


def test_god_resolve_day_vote_top_group_rejects_invalid_god_token():
    created, _ = _create_game_in_round_zero_day_with_joins()

    start_response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )
    assert start_response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/resolve-top-group",
        json={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_resolve_day_vote_top_group_rejects_god_token_from_another_game():
    first_response = client.post("/games", json={"mode": "normal"})
    second_response = client.post("/games", json={"mode": "normal"})

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.post(
        f"/games/{second['room_code']}/god/day-vote/resolve-top-group",
        json={"god_token": first["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "God session is not authorized for this game."
    )


def test_god_resolve_day_vote_top_group_rejects_inactive_voting_stage():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/resolve-top-group",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Top Group voting is not the active voting stage."
    )


def test_submit_day_vote_successfully_stores_top_group_vote():
    created, joins = _create_game_in_round_zero_day_with_joins()

    start_response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )
    assert start_response.status_code == 200

    voter = joins[0]
    target = joins[1]

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": voter["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": target["player_id"],
        },
    )

    assert response.status_code == 200

    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 0
    assert data["stage"] == "TOP_GROUP"
    assert data["voter_id"] == voter["player_id"]
    assert data["target_id"] == target["player_id"]
    assert data["updated"] is False
    assert isinstance(data["submitted_at"], str)
    assert isinstance(data["vote_id"], str)
    assert len(data["vote_id"]) == 36


def test_submit_day_vote_updates_existing_vote():
    created, joins = _create_game_in_round_zero_day_with_joins()

    start_response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )
    assert start_response.status_code == 200

    voter = joins[0]
    target_one = joins[1]
    target_two = joins[2]

    first = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": voter["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": target_one["player_id"],
        },
    )

    assert first.status_code == 200
    first_data = first.json()

    second = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": voter["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": target_two["player_id"],
        },
    )

    assert second.status_code == 200
    second_data = second.json()

    # A resubmission replaces the voter's checkbox selection for the stage.
    # The underlying GameVote row is therefore recreated for the new target.
    assert second_data["vote_id"] != first_data["vote_id"]
    assert second_data["voter_id"] == voter["player_id"]
    assert second_data["target_id"] == target_two["player_id"]
    assert second_data["target_ids"] == [target_two["player_id"]]
    assert second_data["updated"] is True


def test_submit_day_vote_accepts_final_stage():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.final_candidate_ids = (
        joins[1]["player_id"],
        joins[2]["player_id"],
    )
    state.day_vote_state.active_stage = "FINAL"

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "stage": "FINAL",
            "target_id": joins[1]["player_id"],
        },
    )

    assert response.status_code == 200
    assert response.json()["stage"] == "FINAL"
    assert response.json()["updated"] is False


def test_submit_day_vote_rejects_invalid_reconnect_token():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": "invalid-reconnect-token",
            "stage": "TOP_GROUP",
            "target_id": "unused-player",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid reconnect token."


def test_submit_day_vote_rejects_wrong_room():
    created, joins = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        "/games/ZZZZZZ/vote",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": joins[1]["player_id"],
        },
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found."


def test_submit_day_vote_rejects_non_day_phase():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    join_response = client.post(
        f"/games/{created['room_code']}/join",
        json={"display_name": "VoteA"},
    )
    assert join_response.status_code == 201
    joined = join_response.json()

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": joined["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": joined["player_id"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Daytime voting is only available during the day phase."
    )


def test_submit_day_vote_rejects_when_no_stage_is_open():
    created, joins = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": joins[1]["player_id"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Daytime voting is not open right now."


def test_submit_day_vote_rejects_wrong_stage():
    created, joins = _create_game_in_round_zero_day_with_joins()

    start_response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )
    assert start_response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "stage": "FINAL",
            "target_id": joins[1]["player_id"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Final voting is not the active voting stage."
    )


def test_submit_day_vote_rejects_non_candidate_target():
    created, joins = _create_game_in_round_zero_day_with_joins()

    start_response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )
    assert start_response.status_code == 200

    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.lawyer_protected_id = joins[3]["player_id"]

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": joins[3]["player_id"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Selected target(s) are not legal candidates for this voting stage: "
        + joins[3]["player_id"]
    )


def test_submit_day_vote_publishes_game_state(monkeypatch):
    created, joins = _create_game_in_round_zero_day_with_joins()

    start_response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )
    assert start_response.status_code == 200

    published: list[str] = []

    async def fake_publish(runtime_state):
        published.append(runtime_state.game_id)

    monkeypatch.setattr("app.api.games.publish_game_state", fake_publish)

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": joins[1]["player_id"],
        },
    )

    assert response.status_code == 200
    assert published == [created["id"]]


def test_complete_day_vote_publishes_game_state_after_night_transition(monkeypatch):
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.final_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "FINAL"

    for voter in joins[:4]:
        response = client.post(
            f"/games/{created['room_code']}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "FINAL",
                "target_id": joins[0]["player_id"],
            },
        )
        assert response.status_code == 200

    published: list[str] = []

    async def fake_publish(runtime_state):
        published.append(runtime_state.phase_state.phase.value)

    monkeypatch.setattr("app.api.games.publish_game_state", fake_publish)

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/complete",
        json={"god_token": created["god_token"], "stage": "FINAL"},
    )

    assert response.status_code == 200
    assert published == ["NIGHT"]


def test_complete_day_vote_publishes_state_on_tie_break_rejection(monkeypatch):
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.final_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "FINAL"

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
            f"/games/{created['room_code']}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "FINAL",
                "target_id": target_id,
            },
        )
        assert response.status_code == 200

    published: list[str] = []

    async def fake_publish(runtime_state):
        published.append(runtime_state.phase_state.phase.value)

    monkeypatch.setattr("app.api.games.publish_game_state", fake_publish)

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/complete",
        json={"god_token": created["god_token"], "stage": "FINAL"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Final voting requires a Tie-Break before the day can be completed."
    )
    assert published == ["DAY"]
    assert state.day_vote_state.active_stage == "TIE_BREAK"


def test_god_start_day_vote_final_successfully_starts_voting():
    created, _ = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.top_group_ids = ("top-player-1", "top-player-2")
    state.day_vote_state.active_stage = None

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-final",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 0
    assert data["stage"] == "FINAL"

    assert state.day_vote_state.active_stage == "FINAL"
    assert state.day_vote_state.final_candidate_ids == (
        "top-player-1",
        "top-player-2",
    )


def test_god_start_day_vote_final_rejects_invalid_god_token():
    created, _ = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.top_group_ids = ("top-player-1",)

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-final",
        json={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_start_day_vote_final_rejects_god_token_from_another_game():
    first_response = client.post("/games", json={"mode": "normal"})
    second_response = client.post("/games", json={"mode": "normal"})

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.post(
        f"/games/{second['room_code']}/god/day-vote/start-final",
        json={"god_token": first["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "God session is not authorized for this game."
    )


def test_god_start_day_vote_final_rejects_without_resolved_top_group():
    created, _ = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.top_group_ids = ()
    state.day_vote_state.active_stage = None

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-final",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Final voting requires a resolved Top Group."
    )

def test_god_resolve_day_vote_final_successfully_resolves_votes():
    created, joins = _create_game_in_round_zero_day_with_joins()

    start_top_group = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )
    assert start_top_group.status_code == 200

    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.top_group_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = None

    start_final = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-final",
        json={"god_token": created["god_token"]},
    )
    assert start_final.status_code == 200

    vote_targets = [
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[1]["player_id"],
    ]

    for voter, target_id in zip(joins, vote_targets):
        response = client.post(
            f"/games/{created['room_code']}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "FINAL",
                "target_id": target_id,
            },
        )
        assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/resolve-final",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 0
    assert data["stage"] == "FINAL"
    assert data["candidate_ids"] == [
        joins[0]["player_id"],
        joins[1]["player_id"],
    ]
    assert data["vote_counts"][joins[0]["player_id"]] == 3
    assert data["vote_counts"][joins[1]["player_id"]] == 1
    assert data["tied_ids"] == []
    assert data["elimination_ids"] == [joins[0]["player_id"]]
    assert data["requires_tie_break"] is False
    assert data["complete"] is True

    assert state.day_vote_state.active_stage is None
    assert state.day_vote_state.tie_break_candidate_ids == ()


def test_god_resolve_day_vote_final_rejects_invalid_god_token():
    created, _ = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.top_group_ids = ("top-player-1", "top-player-2")

    start_response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-final",
        json={"god_token": created["god_token"]},
    )
    assert start_response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/resolve-final",
        json={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_resolve_day_vote_final_rejects_god_token_from_another_game():
    first_response = client.post("/games", json={"mode": "normal"})
    second_response = client.post("/games", json={"mode": "normal"})

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.post(
        f"/games/{second['room_code']}/god/day-vote/resolve-final",
        json={"god_token": first["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "God session is not authorized for this game."
    )


def test_god_resolve_day_vote_final_rejects_inactive_voting_stage():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/resolve-final",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Final voting is not the active voting stage."
    )



def test_god_start_day_vote_tie_break_successfully_starts_voting():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.tie_break_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "TIE_BREAK"

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-tie-break",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 0
    assert data["stage"] == "TIE_BREAK"
    assert state.day_vote_state.active_stage == "TIE_BREAK"


def test_god_start_day_vote_tie_break_rejects_invalid_god_token():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.tie_break_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "TIE_BREAK"

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-tie-break",
        json={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_resolve_day_vote_tie_break_successfully_resolves_votes():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.tie_break_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "TIE_BREAK"

    vote_targets = [
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[1]["player_id"],
        joins[1]["player_id"],
        joins[1]["player_id"],
    ]

    for voter, target_id in zip(joins, vote_targets):
        response = client.post(
            f"/games/{created['room_code']}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "TIE_BREAK",
                "target_id": target_id,
            },
        )
        assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/resolve-tie-break",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 0
    assert data["stage"] == "TIE_BREAK"
    assert data["candidate_ids"] == [
        joins[0]["player_id"],
        joins[1]["player_id"],
    ]
    assert data["vote_counts"][joins[0]["player_id"]] == 5
    assert data["vote_counts"][joins[1]["player_id"]] == 3
    assert data["tied_ids"] == []
    assert data["elimination_ids"] == [joins[0]["player_id"]]
    assert data["complete"] is True
    assert state.day_vote_state.active_stage is None


def test_god_complete_day_vote_final_eliminates_player_and_starts_night():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.final_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "FINAL"

    vote_targets = [
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[1]["player_id"],
    ]

    for voter, target_id in zip(joins[:4], vote_targets):
        response = client.post(
            f"/games/{created['room_code']}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "FINAL",
                "target_id": target_id,
            },
        )
        assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/complete",
        json={
            "god_token": created["god_token"],
            "stage": "FINAL",
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 0
    assert data["stage"] == "FINAL"
    assert data["elimination_ids"] == [joins[0]["player_id"]]
    assert data["status"] == "NIGHT"
    assert data["phase"] == "NIGHT"

    assert state.players[joins[0]["player_id"]].alive is False
    assert state.players[joins[1]["player_id"]].alive is True
    assert state.day_vote_state.round_number is None
    assert state.day_vote_state.active_stage is None


def test_god_complete_day_vote_tie_break_eliminates_player_and_starts_night():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.tie_break_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "TIE_BREAK"

    vote_targets = [
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[0]["player_id"],
        joins[1]["player_id"],
    ]

    for voter, target_id in zip(joins[:4], vote_targets):
        response = client.post(
            f"/games/{created['room_code']}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "TIE_BREAK",
                "target_id": target_id,
            },
        )
        assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/complete",
        json={
            "god_token": created["god_token"],
            "stage": "TIE_BREAK",
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["stage"] == "TIE_BREAK"
    assert data["elimination_ids"] == [joins[0]["player_id"]]
    assert data["status"] == "NIGHT"
    assert data["phase"] == "NIGHT"

    assert state.players[joins[0]["player_id"]].alive is False
    assert state.players[joins[1]["player_id"]].alive is True
    assert state.day_vote_state.round_number is None
    assert state.day_vote_state.active_stage is None


def test_god_complete_day_vote_elimination_pauses_in_day_and_publishes_history_event():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    # Keep one Mafia alive after the vote so the game must continue.
    state.players[joins[7]["player_id"]].current_alignment = "VILLAGER"
    state.players[joins[7]["player_id"]].team = "VILLAGER"
    state.day_vote_state.round_number = 0
    state.day_vote_state.final_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "FINAL"

    for voter in joins[:4]:
        response = client.post(
            f"/games/{created['room_code']}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "FINAL",
                "target_id": joins[0]["player_id"],
            },
        )
        assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/complete",
        json={"god_token": created["god_token"], "stage": "FINAL"},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["elimination_ids"] == [joins[0]["player_id"]]
    assert data["status"] == "NIGHT"
    assert data["phase"] == "NIGHT"

    refreshed = client.get(
        f"/games/{created['room_code']}/god/state",
        params={"god_token": created["god_token"]},
    )
    assert refreshed.status_code == 200
    assert refreshed.json()["day_result_pending"] is False
    assert refreshed.json()["phase"] == "NIGHT"

    history = client.get(
        f"/games/{created['room_code']}/history",
        params={"god_token": created["god_token"]},
    )
    assert history.status_code == 200
    events = history.json()["rounds"][0]["events"]
    assert any(
        event["event_type"] == "PLAYER_ELIMINATED"
        and event["target_id"] == joins[0]["player_id"]
        and event["phase"] == "DAY"
        for event in events
    )


def test_god_complete_day_vote_tie_break_zero_votes_completes_without_elimination():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.tie_break_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "TIE_BREAK"

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/complete",
        json={
            "god_token": created["god_token"],
            "stage": "TIE_BREAK",
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["stage"] == "TIE_BREAK"
    assert data["elimination_ids"] == []
    assert data["status"] == "NIGHT"
    assert data["phase"] == "NIGHT"

    assert state.players[joins[0]["player_id"]].alive is True
    assert state.players[joins[1]["player_id"]].alive is True
    assert state.day_vote_state.round_number is None
    assert state.day_vote_state.active_stage is None


def test_god_complete_day_vote_final_rejects_tie_without_completing_day():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.final_candidate_ids = (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    state.day_vote_state.active_stage = "FINAL"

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
            f"/games/{created['room_code']}/vote",
            json={
                "reconnect_token": voter["reconnect_token"],
                "stage": "FINAL",
                "target_id": target_id,
            },
        )
        assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/complete",
        json={
            "god_token": created["god_token"],
            "stage": "FINAL",
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Final voting requires a Tie-Break before the day can be completed."
    )
    assert state.phase_state.phase.value == "DAY"
    assert state.day_vote_state.active_stage == "TIE_BREAK"
    assert state.day_vote_state.tie_break_candidate_ids == (
        joins[0]["player_id"],
        joins[1]["player_id"],
    )
    assert state.players[joins[0]["player_id"]].alive is True
    assert state.players[joins[1]["player_id"]].alive is True


def test_god_resolve_day_vote_tie_break_rejects_inactive_voting_stage():
    created, _ = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.day_vote_state.round_number = 0
    state.day_vote_state.active_stage = None

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/resolve-tie-break",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Tie-Break voting is not the active voting stage."
    )


def _create_game_in_round_one_night_with_players():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201
        joins.append(response.json())

    assignments = [
        {"player_id": joins[0]["player_id"], "role_id": "godfather"},
        {"player_id": joins[1]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[2]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[6]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[7]["player_id"], "role_id": "assassin"},
    ]

    response = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": assignments,
        },
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/start-morning",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/start-victory-check",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-victory-check",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    assert response.json()["phase"] == "DAY"
    assert response.json()["round_number"] == 1

    response = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    assert response.json()["phase"] == "NIGHT"
    assert response.json()["round_number"] == 1

    return created, joins


def test_god_resolve_night_applies_submitted_kill():
    created, joins = _create_game_in_round_one_night_with_players()

    action_response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[1]["player_id"]],
        },
    )
    assert action_response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-night",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 1
    assert data["phase"] == "NIGHT"
    assert data["processed_action_count"] == 1
    assert data["finalized_death_ids"] == [joins[1]["player_id"]]

    state = runtime_game_registry.get(created["id"])
    assert state.players[joins[0]["player_id"]].alive is True
    assert state.players[joins[1]["player_id"]].alive is False


def test_god_resolve_night_rejects_duplicate_resolution():
    created, joins = _create_game_in_round_one_night_with_players()

    action_response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[1]["player_id"]],
        },
    )
    assert action_response.status_code == 200

    first = client.post(
        f"/games/{created['room_code']}/god/resolve-night",
        json={"god_token": created["god_token"]},
    )
    assert first.status_code == 200

    second = client.post(
        f"/games/{created['room_code']}/god/resolve-night",
        json={"god_token": created["god_token"]},
    )

    assert second.status_code == 409
    assert second.json()["detail"] == "Night has already been resolved for this round."


def test_god_resolve_night_rejects_non_night_phase():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-night",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Night resolution is only available during phase 'NIGHT'."
    )


def _create_game_in_round_one_night_with_doctor():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201
        joins.append(response.json())

    assignments = [
        {"player_id": joins[0]["player_id"], "role_id": "godfather"},
        {"player_id": joins[1]["player_id"], "role_id": "doctor"},
        {"player_id": joins[2]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[6]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[7]["player_id"], "role_id": "assassin"},
    ]

    response = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": assignments,
        },
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/start-morning",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/start-victory-check",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-victory-check",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    assert response.json()["phase"] == "DAY"
    assert response.json()["round_number"] == 1

    response = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    assert response.json()["phase"] == "NIGHT"
    assert response.json()["round_number"] == 1

    return created, joins


def test_god_resolve_night_applies_only_latest_resubmitted_protect():
    created, joins = _create_game_in_round_one_night_with_doctor()
    state = runtime_game_registry.get(created["id"])

    first_protect = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[1]["reconnect_token"],
            "action_kind": "NIGHT_POWER",
            "power_id": "protect",
            "target_ids": [joins[2]["player_id"]],
        },
    )
    assert first_protect.status_code == 200

    resubmitted_protect = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[1]["reconnect_token"],
            "action_kind": "NIGHT_POWER",
            "power_id": "protect",
            "target_ids": [joins[3]["player_id"]],
        },
    )
    assert resubmitted_protect.status_code == 200

    assassin_kill = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[7]["reconnect_token"],
            "action_kind": "NIGHT_POWER",
            "power_id": "assassin_kill",
            "target_ids": [joins[2]["player_id"]],
        },
    )
    assert assassin_kill.status_code == 200

    group_kill = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[4]["player_id"]],
        },
    )
    assert group_kill.status_code == 200

    resolve_response = client.post(
        f"/games/{created['room_code']}/god/resolve-night",
        json={"god_token": created["god_token"]},
    )
    assert resolve_response.status_code == 200

    data = resolve_response.json()
    assert set(data["finalized_death_ids"]) == {
        joins[2]["player_id"],
        joins[4]["player_id"],
    }

    assert state.players[joins[2]["player_id"]].alive is False
    assert state.players[joins[3]["player_id"]].alive is True
    assert state.players[joins[4]["player_id"]].alive is False


def test_submit_player_action_rejects_after_night_is_resolved():
    created, joins = _create_game_in_round_one_night_with_players()

    action_response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[1]["player_id"]],
        },
    )
    assert action_response.status_code == 200

    resolve_response = client.post(
        f"/games/{created['room_code']}/god/resolve-night",
        json={"god_token": created["god_token"]},
    )
    assert resolve_response.status_code == 200

    late_response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[2]["player_id"]],
        },
    )

    assert late_response.status_code == 409
    assert late_response.json()["detail"] == "Night has already been resolved for this round."


def test_submit_night_power_after_resolution_is_rejected_without_consuming_power():
    created, joins = _create_game_in_round_one_night_with_players()
    state = runtime_game_registry.get(created["id"])

    action_response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[2]["player_id"]],
        },
    )
    assert action_response.status_code == 200

    resolve_response = client.post(
        f"/games/{created['room_code']}/god/resolve-night",
        json={"god_token": created["god_token"]},
    )
    assert resolve_response.status_code == 200

    assassin_id = joins[7]["player_id"]
    assassin_power = state.players[assassin_id].powers["assassin_kill"]
    assassin_power["usage"] = "ONCE"
    assassin_power["uses_remaining"] = 1

    response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[7]["reconnect_token"],
            "action_kind": "NIGHT_POWER",
            "power_id": "assassin_kill",
            "target_ids": [joins[1]["player_id"]],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Night has already been resolved for this round."
    )
    assert (
        state.players[assassin_id].powers["assassin_kill"]["uses_remaining"] == 1
    )
    assert state.players[joins[1]["player_id"]].alive is True
    assert state.players[joins[2]["player_id"]].alive is False


def test_submit_night_power_rejects_during_morning_without_consuming_power():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])

    start_night = client.post(
        f"/games/{created['room_code']}/god/start-night",
        json={"god_token": created["god_token"]},
    )
    assert start_night.status_code == 200

    start_morning = client.post(
        f"/games/{created['room_code']}/god/start-morning",
        json={"god_token": created["god_token"]},
    )
    assert start_morning.status_code == 200

    assassin_id = joins[7]["player_id"]
    assassin_power = state.players[assassin_id].powers["assassin_kill"]
    assassin_power["usage"] = "ONCE"
    assassin_power["uses_remaining"] = 1

    response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[7]["reconnect_token"],
            "action_kind": "NIGHT_POWER",
            "power_id": "assassin_kill",
            "target_ids": [joins[1]["player_id"]],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Night powers can only be submitted during the night phase."
    )
    assert (
        state.players[assassin_id].powers["assassin_kill"]["uses_remaining"] == 1
    )
    assert state.phase_state.phase.value == "MORNING"


def test_player_leave_removes_player_without_creating_death():
    created, joins = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/leave",
        json={"reconnect_token": joins[0]["reconnect_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["player_id"] == joins[0]["player_id"]
    assert data["in_game"] is False
    assert data["alive"] is False

    state = runtime_game_registry.get(created["id"])
    player = state.players[joins[0]["player_id"]]
    assert player.in_game is False
    assert player.alive is False
    assert player.death_info is None


def test_player_leave_rejects_second_leave():
    created, joins = _create_game_in_round_zero_day_with_joins()

    first = client.post(
        f"/games/{created['room_code']}/leave",
        json={"reconnect_token": joins[0]["reconnect_token"]},
    )
    assert first.status_code == 200

    second = client.post(
        f"/games/{created['room_code']}/leave",
        json={"reconnect_token": joins[0]["reconnect_token"]},
    )

    assert second.status_code == 409
    assert second.json()["detail"] == (
        f"Player '{joins[0]['player_id']}' has already left the game."
    )



def test_player_leave_succeeds_while_disconnected():
    created, joins = _create_game_in_round_zero_day_with_joins()
    token = joins[0]["reconnect_token"]
    player_id = joins[0]["player_id"]

    response = client.post(
        f"/games/{created['room_code']}/disconnect",
        json={"reconnect_token": token},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/leave",
        json={"reconnect_token": token},
    )
    assert response.status_code == 200
    assert response.json()["player_id"] == player_id
    assert response.json()["in_game"] is False
    assert response.json()["alive"] is False

    state = runtime_game_registry.get(created["id"])
    assert state.players[player_id].in_game is False
    assert state.players[player_id].alive is False
    assert state.players[player_id].death_info is None


def test_player_leave_rejects_invalid_reconnect_token():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/leave",
        json={"reconnect_token": "invalid-reconnect-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid reconnect token."


def test_player_leave_wrong_room_does_not_mutate_player():
    created, joins = _create_game_in_round_zero_day_with_joins()
    token = joins[0]["reconnect_token"]
    player_id = joins[0]["player_id"]

    response = client.post(
        "/games/ZZZZZZ/leave",
        json={"reconnect_token": token},
    )

    assert response.status_code == 404

    state = runtime_game_registry.get(created["id"])
    assert state.players[player_id].in_game is True
    assert state.players[player_id].alive is True


def test_player_action_submits_authenticated_group_mafia_kill():
    created, joins = _create_game_in_round_one_night_with_players()

    response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[1]["player_id"]],
        },
    )

    assert response.status_code == 200
    data = response.json()
    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["round_number"] == 1
    assert data["phase"] == "NIGHT"
    assert data["outcome"] == "SUCCESS"
    assert data["actor_id"] == joins[0]["player_id"]
    assert data["action_kind"] == "GROUP_MAFIA_KILL"
    assert data["power_id"] is None
    assert data["target_ids"] == [joins[1]["player_id"]]
    # Night actions are now submission-only. The target is not reported as
    # successfully affected until God resolves Night.
    assert data["successful_targets"] == []
    assert data["blocked_targets"] == []
    assert isinstance(data["action_id"], str)


def test_player_action_rejects_disconnected_player():
    created, joins = _create_game_in_round_one_night_with_players()

    response = client.post(
        f"/games/{created['room_code']}/disconnect",
        json={"reconnect_token": joins[0]["reconnect_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[1]["player_id"]],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Disconnected players cannot submit actions."


def test_reconnect_restores_player_action_submission():
    created, joins = _create_game_in_round_one_night_with_players()

    response = client.post(
        f"/games/{created['room_code']}/disconnect",
        json={"reconnect_token": joins[0]["reconnect_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/reconnect",
        json={"reconnect_token": joins[0]["reconnect_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[1]["player_id"]],
        },
    )

    assert response.status_code == 200


def test_player_action_rejects_dead_player():
    created, joins = _create_game_in_round_one_night_with_players()
    state = runtime_game_registry.get(created["id"])
    player = state.players[joins[0]["player_id"]]
    player.alive = False

    response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[1]["player_id"]],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Dead players cannot submit actions."


def test_player_action_rejects_invalid_reconnect_token():
    created, _ = _create_game_in_round_one_night_with_players()

    response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": "invalid-reconnect-token",
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": ["unknown-player"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid reconnect token."


def test_player_action_rejects_action_during_lobby():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    join_response = client.post(
        f"/games/{created['room_code']}/join",
        json={"display_name": "Alice"},
    )
    assert join_response.status_code == 201
    joined = join_response.json()

    response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joined["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joined["player_id"]],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Player actions are not available during phase 'LOBBY'."
    )

def test_submit_day_vote_rejects_disconnected_player():
    created, joins = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/disconnect",
        json={"reconnect_token": joins[0]["reconnect_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": joins[1]["player_id"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == (
        "Disconnected players cannot submit votes."
    )


def test_submit_day_vote_rejects_dead_player():
    created, joins = _create_game_in_round_zero_day_with_joins()
    state = runtime_game_registry.get(created["id"])
    state.players[joins[0]["player_id"]].alive = False

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": joins[1]["player_id"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Dead players cannot submit votes."


def test_submit_day_vote_rejects_player_who_left_game():
    created, joins = _create_game_in_round_zero_day_with_joins()

    leave_response = client.post(
        f"/games/{created['room_code']}/leave",
        json={"reconnect_token": joins[0]["reconnect_token"]},
    )
    assert leave_response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/vote",
        json={
            "reconnect_token": joins[0]["reconnect_token"],
            "stage": "TOP_GROUP",
            "target_id": joins[1]["player_id"],
        },
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Player is no longer in the game."




def test_get_player_game_state_returns_public_roster_and_private_self_state():
    created, joins = _create_game_in_round_zero_day_with_joins()
    alice = joins[0]
    response = client.get(
        f"/games/{created['room_code']}/state",
        params={"reconnect_token": alice["reconnect_token"]},
    )

    assert response.status_code == 200
    data = response.json()

    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["status"] == "DAY"
    assert data["round_number"] == 0
    assert data["phase"] == "DAY"
    assert data["mode"] == "normal"
    assert data["player_count"] == 8
    assert len(data["players"]) == 8

    me = data["me"]
    assert me["player_id"] == alice["player_id"]
    assert me["display_name"] == "Alice"
    assert me["seat"] == 1
    assert me["alive"] is True
    assert me["in_game"] is True
    assert me["current_role"] == "normal_villager"
    assert me["current_alignment"] == "VILLAGER"

    bob = next(
        player
        for player in data["players"]
        if player["player_id"] == joins[1]["player_id"]
    )
    assert bob == {
        "player_id": joins[1]["player_id"],
        "display_name": "Bob",
        "seat": 2,
        "alive": True,
        "in_game": True,
    }


def test_get_player_game_state_does_not_leak_other_players_private_role_data():
    created, joins = _create_game_in_round_zero_day_with_joins()
    alice = joins[0]
    response = client.get(
        f"/games/{created['room_code']}/state",
        params={"reconnect_token": alice["reconnect_token"]},
    )

    assert response.status_code == 200
    data = response.json()

    for player in data["players"]:
        assert set(player) == {
            "player_id",
            "display_name",
            "seat",
            "alive",
            "in_game",
        }

    assert data["me"]["current_role"] == "normal_villager"
    assert data["me"]["current_alignment"] == "VILLAGER"


def test_get_player_game_state_rejects_invalid_reconnect_token():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )
    assert create_response.status_code == 201

    room_code = create_response.json()["room_code"]
    response = client.get(
        f"/games/{room_code}/state",
        params={"reconnect_token": "invalid-reconnect-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid reconnect token."


def test_get_player_game_state_rejects_wrong_room_without_mutating_session():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )
    assert create_response.status_code == 201

    created = create_response.json()
    join_response = client.post(
        f"/games/{created['room_code']}/join",
        json={"display_name": "Alice"},
    )
    assert join_response.status_code == 201

    joined = join_response.json()
    response = client.get(
        "/games/ZZZZZZ/state",
        params={"reconnect_token": joined["reconnect_token"]},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found."

    state = runtime_game_registry.get(created["id"])
    assert state.players[joined["player_id"]].in_game is True


def test_get_player_game_state_rejects_player_who_left_game():
    create_response = client.post(
        "/games",
        json={"mode": "normal"},
    )
    assert create_response.status_code == 201

    created = create_response.json()
    join_response = client.post(
        f"/games/{created['room_code']}/join",
        json={"display_name": "Alice"},
    )
    assert join_response.status_code == 201

    token = join_response.json()["reconnect_token"]

    leave_response = client.post(
        f"/games/{created['room_code']}/leave",
        json={"reconnect_token": token},
    )
    assert leave_response.status_code == 200

    response = client.get(
        f"/games/{created['room_code']}/state",
        params={"reconnect_token": token},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Player is no longer in the game."


def test_get_god_game_state_returns_full_private_player_state():
    created, joins = _create_game_in_round_zero_day_with_joins()

    response = client.get(
        f"/games/{created['room_code']}/god/state",
        params={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()

    assert data["game_id"] == created["id"]
    assert data["room_code"] == created["room_code"]
    assert data["status"] == "DAY"
    assert data["round_number"] == 0
    assert data["phase"] == "DAY"
    assert data["player_count"] == 8
    assert len(data["players"]) == 8

    alice = next(player for player in data["players"] if player["player_id"] == joins[0]["player_id"])
    godfather = next(player for player in data["players"] if player["player_id"] == joins[6]["player_id"])

    assert alice["current_role"] == "normal_villager"
    assert alice["current_alignment"] == "VILLAGER"
    assert godfather["current_role"] == "godfather"
    assert godfather["current_alignment"] == "MAFIA"


def test_get_god_game_state_rejects_invalid_god_token():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.get(
        f"/games/{created['room_code']}/god/state",
        params={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_get_god_game_state_rejects_token_from_another_game():
    first_response = client.post("/games", json={"mode": "normal"})
    second_response = client.post("/games", json={"mode": "normal"})

    assert first_response.status_code == 201
    assert second_response.status_code == 201

    first = first_response.json()
    second = second_response.json()

    response = client.get(
        f"/games/{second['room_code']}/god/state",
        params={"god_token": first["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "God session is not authorized for this game."


def test_get_god_game_state_rejects_wrong_room():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.get(
        "/games/ZZZZZZ/god/state",
        params={"god_token": created["god_token"]},
    )

    assert response.status_code == 404
    assert response.json()["detail"] == "Game not found."


def test_full_game_lifecycle_round_zero_to_round_one_via_api():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    joins = []
    for name in ("Alice", "Bob", "Carol", "Dave", "Eve", "Frank", "Grace", "Heidi"):
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201
        joins.append(response.json())

    assignments = [
        {"player_id": joins[0]["player_id"], "role_id": "assassin"},
        {"player_id": joins[1]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[2]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[6]["player_id"], "role_id": "normal_villager"},
        {"player_id": joins[7]["player_id"], "role_id": "godfather"},
    ]

    response = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={"god_token": created["god_token"], "assignments": assignments},
    )
    assert response.status_code == 200
    assert response.json()["phase"] == "DAY"
    assert response.json()["round_number"] == 0

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-top-group",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    top_group_targets = [
        joins[0]["player_id"], joins[0]["player_id"], joins[0]["player_id"],
        joins[0]["player_id"], joins[1]["player_id"], joins[1]["player_id"],
        joins[1]["player_id"], joins[2]["player_id"],
    ]
    for voter, target_id in zip(joins, top_group_targets):
        response = client.post(
            f"/games/{created['room_code']}/vote",
            json={"reconnect_token": voter["reconnect_token"], "stage": "TOP_GROUP", "target_id": target_id},
        )
        assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/resolve-top-group",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    assert response.json()["top_group_ids"] == [joins[0]["player_id"], joins[1]["player_id"]]

    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/start-final",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    for voter in joins:
        response = client.post(
            f"/games/{created['room_code']}/vote",
            json={"reconnect_token": voter["reconnect_token"], "stage": "FINAL", "target_id": joins[0]["player_id"]},
        )
        assert response.status_code == 200

    # The completion endpoint performs the Final resolution itself and then starts Night.
    response = client.post(
        f"/games/{created['room_code']}/god/day-vote/complete",
        json={"god_token": created["god_token"], "stage": "FINAL"},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["elimination_ids"] == [joins[0]["player_id"]]
    assert data["status"] == "NIGHT"
    assert data["phase"] == "NIGHT"

    state = runtime_game_registry.get(created["id"])
    assert state.players[joins[0]["player_id"]].alive is False

    response = client.post(
        f"/games/{created['room_code']}/action",
        json={
            "reconnect_token": joins[7]["reconnect_token"],
            "action_kind": "GROUP_MAFIA_KILL",
            "target_ids": [joins[1]["player_id"]],
        },
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-night",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    assert joins[1]["player_id"] in response.json()["finalized_death_ids"]

    response = client.post(
        f"/games/{created['room_code']}/god/start-morning",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/start-victory-check",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200

    response = client.post(
        f"/games/{created['room_code']}/god/resolve-victory-check",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200
    data = response.json()
    assert data["outcome"] == "CONTINUE"
    assert data["round_number"] == 1
    assert data["phase"] == "DAY"
    assert data["living_mafia"] == 1
    assert data["living_villagers"] == 5
    assert data["living_core_players"] == 6

    assert state.players[joins[0]["player_id"]].alive is False
    assert state.players[joins[1]["player_id"]].alive is False


def test_god_can_pause_and_resume_game():
    created, _ = _create_game_in_round_zero_day_with_joins()

    paused = client.post(
        f"/games/{created['room_code']}/god/pause",
        json={"god_token": created["god_token"]},
    )
    assert paused.status_code == 200
    paused_data = paused.json()
    assert paused_data["phase"] == "PAUSED"
    assert paused_data["status"] == "PAUSED"

    resumed = client.post(
        f"/games/{created['room_code']}/god/resume",
        json={"god_token": created["god_token"]},
    )
    assert resumed.status_code == 200
    resumed_data = resumed.json()
    assert resumed_data["phase"] == "DAY"
    assert resumed_data["status"] == "DAY"



def test_god_pause_rejects_already_paused_game_without_state_change():
    created, _ = _create_game_in_round_zero_day_with_joins()

    first = client.post(
        f"/games/{created['room_code']}/god/pause",
        json={"god_token": created["god_token"]},
    )
    assert first.status_code == 200

    second = client.post(
        f"/games/{created['room_code']}/god/pause",
        json={"god_token": created["god_token"]},
    )
    assert second.status_code == 409

    state = client.get(
        f"/games/{created['room_code']}/god/state",
        params={"god_token": created["god_token"]},
    )
    assert state.status_code == 200
    assert state.json()["phase"] == "PAUSED"


def test_god_end_rejects_second_end_without_state_change():
    created, _ = _create_game_in_round_zero_day_with_joins()

    first = client.post(
        f"/games/{created['room_code']}/god/end",
        json={"god_token": created["god_token"]},
    )
    assert first.status_code == 200

    second = client.post(
        f"/games/{created['room_code']}/god/end",
        json={"god_token": created["god_token"]},
    )
    assert second.status_code == 409

    state = client.get(
        f"/games/{created['room_code']}/god/state",
        params={"god_token": created["god_token"]},
    )
    assert state.status_code == 200
    assert state.json()["phase"] == "GAME_OVER"


def test_god_cancel_rejects_second_cancel_without_state_change():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    first = client.post(
        f"/games/{created['room_code']}/god/cancel",
        json={"god_token": created["god_token"]},
    )
    assert first.status_code == 200

    second = client.post(
        f"/games/{created['room_code']}/god/cancel",
        json={"god_token": created["god_token"]},
    )
    assert second.status_code == 409

    state = client.get(
        f"/games/{created['room_code']}/god/state",
        params={"god_token": created["god_token"]},
    )
    assert state.status_code == 200
    assert state.json()["phase"] == "CANCELLED"

def test_god_pause_rejects_unauthorized_token():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/god/pause",
        json={"god_token": "invalid-god-token"},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Invalid God token."


def test_god_resume_rejects_non_paused_game():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/god/resume",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 409
    assert response.json()["detail"] == "Game is not currently paused."


def test_god_can_end_game():
    created, _ = _create_game_in_round_zero_day_with_joins()

    response = client.post(
        f"/games/{created['room_code']}/god/end",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["phase"] == "GAME_OVER"
    assert data["status"] == "GAME_OVER"


def test_god_can_cancel_game_from_lobby():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()

    response = client.post(
        f"/games/{created['room_code']}/god/cancel",
        json={"god_token": created["god_token"]},
    )

    assert response.status_code == 200
    data = response.json()
    assert data["phase"] == "CANCELLED"
    assert data["status"] == "CANCELLED"


def test_spectator_state_is_available_to_late_joiner_and_late_role_assignment_promotes_player():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()
    room_code = created["room_code"]

    first = client.post(f"/games/{room_code}/join", json={"display_name": "Alice"})
    assert first.status_code == 201

    start = client.post(
        f"/games/{room_code}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert start.status_code == 200

    late = client.post(f"/games/{room_code}/join", json={"display_name": "Late"})
    assert late.status_code == 201
    assert late.json()["participant_type"] == "SPECTATOR"

    spectator_state = client.get(
        f"/games/{room_code}/state",
        params={"reconnect_token": late.json()["reconnect_token"]},
    )
    assert spectator_state.status_code == 200
    spectator_data = spectator_state.json()
    assert spectator_data["participant_type"] == "SPECTATOR"
    assert any(p["player_id"] == late.json()["player_id"] for p in spectator_data["spectators"])
    assert spectator_data["active_players"][0]["player_id"] == first.json()["player_id"]

    assigned = client.post(
        f"/games/{room_code}/god/assign-late-role",
        json={
            "god_token": created["god_token"],
            "player_id": late.json()["player_id"],
            "role_id": "jester",
        },
    )
    assert assigned.status_code == 200
    assert assigned.json()["participant_type"] == "PLAYER"

    player_state = client.get(
        f"/games/{room_code}/state",
        params={"reconnect_token": late.json()["reconnect_token"]},
    )
    assert player_state.status_code == 200
    player_data = player_state.json()
    assert player_data["me"]["player_id"] == late.json()["player_id"]
    assert player_data["me"]["current_role"] == "jester"


def test_late_join_after_round_zero_and_ban_does_not_reuse_historical_seat():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()
    room_code = created["room_code"]

    joins = []
    for name in ["Alice", "Bob", "Charlie", "Diana", "Eve", "Frank", "Grace", "Henry"]:
        response = client.post(f"/games/{room_code}/join", json={"display_name": name})
        assert response.status_code == 201
        joins.append(response.json())
    first = type("JoinResponse", (), {"json": lambda self: joins[0]})()
    second = type("JoinResponse", (), {"json": lambda self: joins[1]})()

    start = client.post(
        f"/games/{room_code}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert start.status_code == 200

    setup = client.post(
        f"/games/{room_code}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": [
                {"player_id": joins[0]["player_id"], "role_id": "godfather"},
                {"player_id": joins[1]["player_id"], "role_id": "diva"},
                {"player_id": joins[2]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[6]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[7]["player_id"], "role_id": "normal_villager"},
            ],
        },
    )
    assert setup.status_code == 200

    removed = client.post(
        f"/games/{room_code}/god/remove-player",
        json={"god_token": created["god_token"], "player_id": first.json()["player_id"]},
    )
    assert removed.status_code == 200
    removed_seat = removed.json()["seat"]

    late = client.post(f"/games/{room_code}/join", json={"display_name": "Late"})
    assert late.status_code == 201
    assert late.json()["participant_type"] == "SPECTATOR"
    assert late.json()["seat"] != removed_seat

    god_state = client.get(
        f"/games/{room_code}/god/state",
        params={"god_token": created["god_token"]},
    )
    assert god_state.status_code == 200
    assert any(
        p["player_id"] == late.json()["player_id"]
        for p in god_state.json()["players"]
        if p["participant_type"] == "SPECTATOR"
    )


def test_late_join_replacement_inherits_removed_player_history_and_becomes_active():
    create_response = client.post("/games", json={"mode": "normal"})
    assert create_response.status_code == 201
    created = create_response.json()
    room_code = created["room_code"]

    joins = []
    for name in ["Alice", "Bob", "Charlie", "Diana", "Eve", "Frank", "Grace", "Henry"]:
        response = client.post(f"/games/{room_code}/join", json={"display_name": name})
        assert response.status_code == 201
        joins.append(response.json())
    first = type("JoinResponse", (), {"json": lambda self: joins[0]})()
    second = type("JoinResponse", (), {"json": lambda self: joins[1]})()

    start = client.post(
        f"/games/{room_code}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert start.status_code == 200

    setup = client.post(
        f"/games/{room_code}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": [
                {"player_id": joins[0]["player_id"], "role_id": "godfather"},
                {"player_id": joins[1]["player_id"], "role_id": "diva"},
                {"player_id": joins[2]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[3]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[4]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[5]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[6]["player_id"], "role_id": "normal_villager"},
                {"player_id": joins[7]["player_id"], "role_id": "normal_villager"},
            ],
        },
    )
    assert setup.status_code == 200

    state = runtime_game_registry.get(created["id"])
    old_player = state.players[first.json()["player_id"]]
    old_player.action_history = [{"round": 0, "action": "OLD_HISTORY"}]
    old_player.role_history = [{"role": "normal_villager", "source": "INITIAL"}]

    from app.database import SessionLocal
    from app.services.game_persistence import GamePersistence

    with SessionLocal() as db:
        GamePersistence(db).synchronize_player(state, old_player)
        db.commit()

    removed = client.post(
        f"/games/{room_code}/god/remove-player",
        json={"god_token": created["god_token"], "player_id": first.json()["player_id"]},
    )
    assert removed.status_code == 200
    removed_seat = removed.json()["seat"]

    late = client.post(f"/games/{room_code}/join", json={"display_name": "Late"})
    assert late.status_code == 201

    assigned = client.post(
        f"/games/{room_code}/god/assign-late-role",
        json={
            "god_token": created["god_token"],
            "player_id": late.json()["player_id"],
            "role_id": "normal_villager",
            "use_last_removed_history": True,
        },
    )
    assert assigned.status_code == 200

    promoted = runtime_game_registry.get(created["id"]).players[late.json()["player_id"]]
    assert promoted.participant_type == "PLAYER"
    assert promoted.in_game is True
    assert promoted.alive is True
    assert promoted.seat == removed_seat
    assert promoted.metadata.get("late_joiner") is None
    assert promoted.metadata.get("replacement_of") == first.json()["player_id"]
    assert promoted.action_history == [{"round": 0, "action": "OLD_HISTORY"}]
    assert promoted.role_history[-1]["source"] == "GOD_REPLACEMENT"
    assert promoted.role_history[-1]["replaced_player_id"] == first.json()["player_id"]
