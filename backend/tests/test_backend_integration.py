import threading
import time

import socketio
import uvicorn
from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import application, app
from app.models.game import Game
from app.models.game_player import GamePlayer
from app.models.player_session import PlayerSession
from app.runtime import runtime_game_registry


client = TestClient(app)


def _start_server():
    config = uvicorn.Config(
        application,
        host="127.0.0.1",
        port=0,
        log_level="error",
        lifespan="off",
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 10
    while not server.started:
        if not thread.is_alive():
            raise RuntimeError("Socket.IO test server failed to start.")
        if time.time() > deadline:
            server.should_exit = True
            thread.join(timeout=5)
            raise TimeoutError("Timed out waiting for Socket.IO test server.")

        time.sleep(0.05)

    port = server.servers[0].sockets[0].getsockname()[1]
    return server, thread, f"http://127.0.0.1:{port}"


def _create_eight_player_game():
    response = client.post("/games", json={"mode": "normal"})
    assert response.status_code == 201, response.text
    created = response.json()

    joins = []
    for name in (
        "Alice",
        "Bob",
        "Carol",
        "Dave",
        "Eve",
        "Frank",
        "Grace",
        "Heidi",
    ):
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201, response.text
        joins.append(response.json())

    return created, joins


def _setup_round_zero(created, joins):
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

    response = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200, response.text

    response = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={
            "god_token": created["god_token"],
            "assignments": assignments,
        },
    )
    assert response.status_code == 200, response.text
    assert response.json()["phase"] == "DAY"
    assert response.json()["round_number"] == 0


def _assert_runtime_database_sync(game_id):
    runtime = runtime_game_registry.get(game_id)

    db = SessionLocal()
    try:
        game = db.query(Game).filter(Game.id == game_id).first()
        assert game is not None

        assert game.status.value == runtime.status.value
        assert game.round_number == runtime.phase_state.round_number

        players = (
            db.query(GamePlayer)
            .filter(GamePlayer.game_id == game_id)
            .all()
        )
        persisted = {player.id: player for player in players}

        assert set(persisted) == set(runtime.players)

        for player_id, runtime_player in runtime.players.items():
            db_player = persisted[player_id]

            assert db_player.alive == runtime_player.alive
            assert db_player.in_game == runtime_player.in_game
            assert db_player.current_role == runtime_player.current_role
            assert db_player.current_alignment == runtime_player.current_alignment
            assert db_player.team == runtime_player.team
            assert db_player.connection_state == runtime_player.connection_state

    finally:
        db.close()


def test_full_backend_stack_database_api_runtime_socketio():
    """
    Exercise one realistic game path across:

    API -> services -> runtime -> persistence/database -> Socket.IO.

    The test also checks runtime/database synchronization after each
    meaningful state transition and verifies public Socket.IO sanitization.
    """
    created, joins = _create_eight_player_game()
    game_id = created["id"]
    room_code = created["room_code"]

    _assert_runtime_database_sync(game_id)

    _setup_round_zero(created, joins)
    _assert_runtime_database_sync(game_id)

    # Start the live Socket.IO layer before gameplay begins.
    server, thread, url = _start_server()
    sockets = []
    received = []
    killed_event = threading.Event()

    try:
        for index in (0, 1):
            sio = socketio.Client()

            @sio.on("game_state")
            def on_game_state(data):
                received.append(("game_state", data))

            @sio.on("game_event")
            def on_game_event(data):
                received.append(("game_event", data))
                if data.get("event_type") == "PLAYER_KILLED":
                    killed_event.set()

            sio.connect(
                url,
                auth={"reconnect_token": joins[index]["reconnect_token"]},
                transports=["polling"],
            )
            assert sio.connected
            sockets.append(sio)

        # Day 0 -> Night 0.
        response = client.post(
            f"/games/{room_code}/god/start-night",
            json={"god_token": created["god_token"]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["phase"] == "NIGHT"
        assert response.json()["round_number"] == 0
        _assert_runtime_database_sync(game_id)

        # Night 0 -> Morning -> Victory check -> Day 1.
        for endpoint in (
            "start-morning",
            "start-victory-check",
        ):
            response = client.post(
                f"/games/{room_code}/god/{endpoint}",
                json={"god_token": created["god_token"]},
            )
            assert response.status_code == 200, response.text
            _assert_runtime_database_sync(game_id)

        response = client.post(
            f"/games/{room_code}/god/resolve-victory-check",
            json={"god_token": created["god_token"]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["outcome"] == "CONTINUE"
        assert response.json()["phase"] == "DAY"
        assert response.json()["round_number"] == 1
        _assert_runtime_database_sync(game_id)

        # Day 1 -> Night 1.
        response = client.post(
            f"/games/{room_code}/god/start-night",
            json={"god_token": created["god_token"]},
        )
        assert response.status_code == 200, response.text
        assert response.json()["phase"] == "NIGHT"
        assert response.json()["round_number"] == 1
        _assert_runtime_database_sync(game_id)

        # Submit a real Mafia action through REST while Socket.IO clients
        # are connected.
        action = client.post(
            f"/games/{room_code}/action",
            json={
                "reconnect_token": joins[6]["reconnect_token"],
                "action_kind": "GROUP_MAFIA_KILL",
                "target_ids": [joins[1]["player_id"]],
            },
        )
        assert action.status_code == 200, action.text
        assert action.json()["outcome"] == "SUCCESS"
        assert action.json()["round_number"] == 1
        _assert_runtime_database_sync(game_id)

        # God resolves the persisted action. This must update runtime,
        # database, and connected Socket.IO clients.
        response = client.post(
            f"/games/{room_code}/god/resolve-night",
            json={"god_token": created["god_token"]},
        )
        assert response.status_code == 200, response.text
        assert joins[1]["player_id"] in response.json()["finalized_death_ids"]
        _assert_runtime_database_sync(game_id)

        assert killed_event.wait(timeout=5)

        # Public Socket.IO payload must identify the killed player and
        # death cause, but must not expose private action actor/target data.
        killed_events = [
            payload
            for event_type, payload in received
            if event_type == "game_event"
            and payload.get("event_type") == "PLAYER_KILLED"
        ]
        assert killed_events
        assert killed_events[-1]["target_id"] == joins[1]["player_id"]
        assert killed_events[-1]["data"] == {
            "death_cause": "NIGHT_KILL"
        }

        action_events = [
            payload
            for event_type, payload in received
            if event_type == "game_event"
            and payload.get("event_type") == "ACTION_SUBMITTED"
        ]
        assert action_events
        assert action_events[-1]["actor_id"] is None
        assert action_events[-1]["target_id"] is None
        assert action_events[-1]["data"] == {}

        # Player-facing REST state must agree with runtime/database.
        state_response = client.get(
            f"/games/{room_code}/state",
            params={"reconnect_token": joins[0]["reconnect_token"]},
        )
        assert state_response.status_code == 200, state_response.text
        player_state = state_response.json()

        # Batch 1 deliberately defers victory evaluation until the normal
        # Morning -> Victory Check boundary. Resolving Night therefore leaves
        # the game in NIGHT even if the death makes a faction eligible to win.
        assert player_state["phase"] == "NIGHT"
        assert player_state["round_number"] == 1
        assert player_state["night_resolved"] is True
        assert player_state["me"]["player_id"] == joins[0]["player_id"]
        assert player_state["me"]["alive"] is True
        assert player_state["me"]["in_game"] is True

        public_target = next(
            player
            for player in player_state["players"]
            if player["player_id"] == joins[1]["player_id"]
        )
        assert public_target["alive"] is False
        assert public_target["in_game"] is True

        # Verify the durable session itself still agrees with runtime.
        db = SessionLocal()
        try:
            session = (
                db.query(PlayerSession)
                .filter(PlayerSession.id == joins[0]["session_id"])
                .first()
            )
            assert session is not None
            assert session.connected is True
        finally:
            db.close()

    finally:
        for sio in sockets:
            if sio.connected:
                sio.disconnect()

        server.should_exit = True
        thread.join(timeout=10)


def test_disconnect_reconnect_during_live_game_keeps_database_runtime_socket_state_consistent():
    created, joins = _create_eight_player_game()
    game_id = created["id"]
    room_code = created["room_code"]

    _setup_round_zero(created, joins)

    server, thread, url = _start_server()
    first = socketio.Client()

    try:
        states = []
        reconnected = threading.Event()

        @first.on("game_state")
        def on_state(data):
            states.append(data)

        first.connect(
            url,
            auth={"reconnect_token": joins[0]["reconnect_token"]},
            transports=["polling"],
        )
        assert first.connected

        response = client.post(
            f"/games/{room_code}/god/start-night",
            json={"god_token": created["god_token"]},
        )
        assert response.status_code == 200
        _assert_runtime_database_sync(game_id)

        first.disconnect()

        deadline = time.time() + 5
        disconnected_state = None
        while time.time() < deadline:
            response = client.get(
                f"/games/{room_code}/state",
                params={"reconnect_token": joins[0]["reconnect_token"]},
            )
            assert response.status_code == 200
            disconnected_state = response.json()
            if disconnected_state["me"]["connection_state"] == "DISCONNECTED":
                break
            time.sleep(0.05)

        assert disconnected_state is not None
        assert disconnected_state["me"]["connection_state"] == "DISCONNECTED"
        assert disconnected_state["me"]["alive"] is True
        assert disconnected_state["me"]["in_game"] is True

        _assert_runtime_database_sync(game_id)

        second = socketio.Client()

        @second.on("game_state")
        def on_second_state(data):
            if data.get("me", {}).get("connection_state") == "CONNECTED":
                reconnected.set()

        try:
            second.connect(
                url,
                auth={"reconnect_token": joins[0]["reconnect_token"]},
                transports=["polling"],
            )
            assert second.connected
            assert reconnected.wait(timeout=5)

            response = client.get(
                f"/games/{room_code}/state",
                params={"reconnect_token": joins[0]["reconnect_token"]},
            )
            assert response.status_code == 200
            state = response.json()

            assert state["me"]["connection_state"] == "CONNECTED"
            assert state["me"]["alive"] is True
            assert state["me"]["in_game"] is True

            _assert_runtime_database_sync(game_id)

            db = SessionLocal()
            try:
                session = (
                    db.query(PlayerSession)
                    .filter(PlayerSession.id == joins[0]["session_id"])
                    .first()
                )
                player = (
                    db.query(GamePlayer)
                    .filter(GamePlayer.id == joins[0]["player_id"])
                    .first()
                )
                assert session is not None
                assert player is not None
                assert session.connected is True
                assert player.connection_state == "CONNECTED"
                assert player.alive is True
                assert player.in_game is True
            finally:
                db.close()
        finally:
            if second.connected:
                second.disconnect()

    finally:
        if first.connected:
            first.disconnect()
        server.should_exit = True
        thread.join(timeout=10)
