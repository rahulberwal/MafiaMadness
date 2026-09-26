import threading
import time
from types import SimpleNamespace

import socketio
import uvicorn

from fastapi.testclient import TestClient

from app.main import application, app
from app.realtime.events import publish_game_event


client = TestClient(app)


class _FakeEvent:
    id = "event-123"
    game_id = "game-123"
    event_type = "PLAYER_JOINED"
    round_number = 0
    phase = "LOBBY"
    actor_id = None
    target_id = "player-123"
    data = {
        "display_name": "Alice",
        "seat": 1,
        "role_id": "secret-role",
        "alignment": "VILLAGER",
    }


class _FakeRoleEvent:
    id = "event-456"
    game_id = "game-456"
    event_type = "ROLE_ASSIGNED"
    round_number = 0
    phase = "DAY"
    actor_id = None
    target_id = "player-456"
    data = {
        "role_id": "godfather",
        "alignment": "MAFIA",
    }


class _FakeRoundEvent:
    id = "event-789"
    game_id = "game-789"
    event_type = "ROUND_STARTED"
    round_number = 2
    phase = "DAY"
    actor_id = "secret-actor"
    target_id = "secret-target"
    data = {"round_number": 2, "phase": "DAY", "private": "hidden"}


class _FakeVictoryEvent:
    id = "event-790"
    game_id = "game-790"
    event_type = "VICTORY_DECLARED"
    round_number = 3
    phase = "VICTORY_CHECK"
    actor_id = None
    target_id = None
    data = {"outcome": "MAFIA", "starting_core_players": 8}


class _FakeActionEvent:
    id = "event-791"
    game_id = "game-791"
    event_type = "ACTION_SUBMITTED"
    round_number = 1
    phase = "NIGHT"
    actor_id = "player-a"
    target_id = "player-b"
    data = {"action_kind": "GROUP_MAFIA_KILL", "target_ids": ["player-b"]}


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


def _create_game_with_player():
    created = client.post("/games", json={"mode": "normal"}).json()
    joined = client.post(
        f"/games/{created['room_code']}/join",
        json={"display_name": "Alice"},
    ).json()
    return created, joined


def test_public_event_payload_filters_private_role_data():
    from app.realtime.events import public_event_payload

    payload = public_event_payload(_FakeEvent())

    assert payload["event_type"] == "PLAYER_JOINED"
    assert payload["target_id"] == "player-123"
    assert payload["data"] == {
        "display_name": "Alice",
        "seat": 1,
    }
    assert "role_id" not in payload["data"]
    assert "alignment" not in payload["data"]


def test_role_assignment_is_not_exposed_as_public_role_data():
    from app.realtime.events import public_event_payload

    payload = public_event_payload(_FakeRoleEvent())

    assert payload["event_type"] == "ROLE_ASSIGNED"
    assert payload["data"] == {}
    assert "role_id" not in payload["data"]
    assert "alignment" not in payload["data"]


def test_round_started_public_payload_excludes_private_ids_and_data():
    from app.realtime.events import public_event_payload

    payload = public_event_payload(_FakeRoundEvent())

    assert payload["event_type"] == "ROUND_STARTED"
    assert payload["actor_id"] is None
    assert payload["target_id"] is None
    assert payload["data"] == {"round_number": 2, "phase": "DAY"}


def test_victory_declared_public_payload_contains_only_public_outcome():
    from app.realtime.events import public_event_payload

    payload = public_event_payload(_FakeVictoryEvent())

    assert payload["event_type"] == "VICTORY_DECLARED"
    assert payload["data"] == {"winner": "MAFIA"}


def test_action_events_never_expose_actor_target_or_private_action_data():
    from app.realtime.events import public_event_payload

    payload = public_event_payload(_FakeActionEvent())

    assert payload["event_type"] == "ACTION_SUBMITTED"
    assert payload["actor_id"] is None
    assert payload["target_id"] is None
    assert payload["data"] == {}


def test_connected_player_receives_public_game_event():
    created, joined = _create_game_with_player()
    server, thread, url = _start_server()

    sio = socketio.Client()
    received = []
    received_event = threading.Event()

    @sio.on("game_event")
    def on_game_event(data):
        received.append(data)
        received_event.set()

    try:
        sio.connect(
            url,
            auth={"reconnect_token": joined["reconnect_token"]},
            transports=["polling"],
        )

        event = SimpleNamespace(
            id="event-live-1",
            game_id=created["id"],
            event_type="PLAYER_JOINED",
            round_number=0,
            phase="LOBBY",
            actor_id=None,
            target_id=joined["player_id"],
            data={
                "display_name": "Alice",
                "seat": 1,
                "role_id": "godfather",
            },
        )

        import asyncio
        asyncio.run(publish_game_event(event))

        assert received_event.wait(timeout=5)
        assert received[0]["event_type"] == "PLAYER_JOINED"
        assert received[0]["target_id"] == joined["player_id"]
        assert received[0]["data"] == {
            "display_name": "Alice",
            "seat": 1,
        }
        assert "role_id" not in received[0]["data"]
    finally:
        if sio is not None and sio.connected:
            sio.disconnect()
        if server is not None:
            server.should_exit = True
        if thread is not None:
            thread.join(timeout=10)


def test_player_receives_real_persisted_player_left_event():
    created, first_joined = _create_game_with_player()
    server, thread, url = _start_server()

    sio = socketio.Client()
    received = []
    received_event = threading.Event()

    @sio.on("game_event")
    def on_game_event(data):
        received.append(data)
        if data.get("event_type") == "PLAYER_LEFT":
            received_event.set()

    try:
        sio.connect(
            url,
            auth={"reconnect_token": first_joined["reconnect_token"]},
            transports=["polling"],
        )

        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": "Bob"},
        )
        assert response.status_code == 201
        second_joined = response.json()

        leave = client.post(
            f"/games/{created['room_code']}/leave",
            json={"reconnect_token": second_joined["reconnect_token"]},
        )
        assert leave.status_code == 200

        assert received_event.wait(timeout=5)
        left_events = [
            event for event in received
            if event.get("event_type") == "PLAYER_LEFT"
        ]
        assert left_events
        assert left_events[-1]["target_id"] == second_joined["player_id"]
        assert left_events[-1]["data"] == {}
    finally:
        if sio.connected:
            sio.disconnect()
        server.should_exit = True
        thread.join(timeout=10)


def test_player_receives_real_persisted_player_killed_event():
    created = client.post("/games", json={"mode": "normal"}).json()
    joins = []
    for name in ["Alice", "Bob", "C", "D", "E", "F", "G", "Heidi"]:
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

    server = None
    thread = None
    sio = None

    try:
        start_assignment = client.post(
            f"/games/{created['room_code']}/god/start-role-assignment",
            json={"god_token": created["god_token"]},
        )
        assert start_assignment.status_code == 200, start_assignment.text

        setup = client.post(
            f"/games/{created['room_code']}/god/setup-roles",
            json={"god_token": created["god_token"], "assignments": assignments},
        )
        assert setup.status_code == 200, setup.text

        start_night = client.post(
            f"/games/{created['room_code']}/god/start-night",
            json={"god_token": created["god_token"]},
        )
        assert start_night.status_code == 200, start_night.text

        start_morning = client.post(
            f"/games/{created['room_code']}/god/start-morning",
            json={"god_token": created["god_token"]},
        )
        assert start_morning.status_code == 200, start_morning.text

        start_victory = client.post(
            f"/games/{created['room_code']}/god/start-victory-check",
            json={"god_token": created["god_token"]},
        )
        assert start_victory.status_code == 200, start_victory.text

        resolve_victory = client.post(
            f"/games/{created['room_code']}/god/resolve-victory-check",
            json={"god_token": created["god_token"]},
        )
        assert resolve_victory.status_code == 200, resolve_victory.text
        assert resolve_victory.json()["phase"] == "DAY"
        assert resolve_victory.json()["round_number"] == 1

        start_night_round_one = client.post(
            f"/games/{created['room_code']}/god/start-night",
            json={"god_token": created["god_token"]},
        )
        assert start_night_round_one.status_code == 200, start_night_round_one.text
        assert start_night_round_one.json()["round_number"] == 1

        server, thread, url = _start_server()
        sio = socketio.Client()
        received = []
        received_event = threading.Event()

        @sio.on("game_event")
        def on_game_event(data):
            received.append(data)
            if data.get("event_type") == "PLAYER_KILLED":
                received_event.set()

        sio.connect(
            url,
            auth={"reconnect_token": joins[0]["reconnect_token"]},
            transports=["polling"],
        )

        action = client.post(
            f"/games/{created['room_code']}/action",
            json={
                "reconnect_token": joins[0]["reconnect_token"],
                "action_kind": "GROUP_MAFIA_KILL",
                "target_ids": [joins[1]["player_id"]],
            },
        )
        assert action.status_code == 200, action.text
        assert action.json()["outcome"] == "SUCCESS"
        assert action.json()["round_number"] == 1

        resolve = client.post(
            f"/games/{created['room_code']}/god/resolve-night",
            json={"god_token": created["god_token"]},
        )
        assert resolve.status_code == 200, resolve.text
        assert joins[1]["player_id"] in resolve.json()["finalized_death_ids"]

        assert received_event.wait(timeout=5)
        submitted = [
            event for event in received
            if event.get("event_type") == "ACTION_SUBMITTED"
        ]
        assert submitted
        assert submitted[-1]["actor_id"] is None
        assert submitted[-1]["target_id"] is None
        assert submitted[-1]["data"] == {}

        killed = [
            event for event in received
            if event.get("event_type") == "PLAYER_KILLED"
        ]
        assert killed
        assert killed[-1]["target_id"] == joins[1]["player_id"]
        assert killed[-1]["data"] == {"death_cause": "NIGHT_KILL"}
    finally:
        if sio.connected:
            sio.disconnect()
        server.should_exit = True
        thread.join(timeout=10)


def test_player_receives_role_setup_and_round_started_events():
    created = client.post("/games", json={"mode": "normal"}).json()
    joins = []
    for name in ["Alice", "Bob", "C", "D", "E", "F", "G", "Heidi"]:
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

    start = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert start.status_code == 200, start.text

    server, thread, url = _start_server()
    sio = socketio.Client()
    received = []
    setup_complete = threading.Event()

    @sio.on("game_event")
    def on_game_event(data):
        received.append(data)
        event_types = {event.get("event_type") for event in received}
        if "ROUND_STARTED" in event_types and "ROLE_ASSIGNED" in event_types:
            setup_complete.set()

    try:
        sio.connect(
            url,
            auth={"reconnect_token": joins[0]["reconnect_token"]},
            transports=["polling"],
        )

        setup = client.post(
            f"/games/{created['room_code']}/god/setup-roles",
            json={"god_token": created["god_token"], "assignments": assignments},
        )
        assert setup.status_code == 200, setup.text
        assert setup_complete.wait(timeout=5)

        role_events = [
            event for event in received
            if event.get("event_type") == "ROLE_ASSIGNED"
        ]
        round_events = [
            event for event in received
            if event.get("event_type") == "ROUND_STARTED"
        ]
        assert len(role_events) == 8
        assert role_events[0]["data"] == {}
        assert "role_id" not in role_events[0]["data"]
        assert len(round_events) == 1
        assert round_events[0]["data"] == {"round_number": 0, "phase": "DAY"}
    finally:
        if sio.connected:
            sio.disconnect()
        server.should_exit = True
        thread.join(timeout=10)


def test_vote_event_payload_contains_public_stage_and_result_only():
    from app.realtime.events import public_event_payload

    started = SimpleNamespace(
        id="vote-started", game_id="game-vote", event_type="VOTE_STARTED",
        round_number=1, phase="DAY", actor_id="secret", target_id="secret",
        data={"stage": "TOP_GROUP", "private": "hidden"},
    )
    resolved = SimpleNamespace(
        id="vote-resolved", game_id="game-vote", event_type="VOTE_RESOLVED",
        round_number=1, phase="DAY", actor_id="secret", target_id=None,
        data={
            "stage": "FINAL", "candidate_ids": ["p1", "p2"],
            "vote_counts": {"p1": 4, "p2": 2}, "tied_ids": [],
            "elimination_ids": ["p1"], "requires_tie_break": False,
            "complete": True, "private": "hidden",
        },
    )

    a = public_event_payload(started)
    b = public_event_payload(resolved)

    assert a["actor_id"] is None and a["target_id"] is None
    assert a["data"] == {"stage": "TOP_GROUP"}
    assert b["actor_id"] is None and b["target_id"] is None
    assert b["data"] == {
        "stage": "FINAL",
        "candidate_ids": ["p1", "p2"],
        "vote_counts": {"p1": 4, "p2": 2},
        "tied_ids": [],
        "elimination_ids": ["p1"],
        "requires_tie_break": False,
        "complete": True,
    }
