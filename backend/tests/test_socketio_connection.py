import threading
import time

import pytest
import socketio
import uvicorn

from fastapi.testclient import TestClient

from app.main import application, app


client = TestClient(app)


@pytest.fixture
def socket_server():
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

    yield f"http://127.0.0.1:{port}"

    server.should_exit = True
    thread.join(timeout=10)


def _create_player():
    create = client.post("/games", json={"mode": "normal"})
    assert create.status_code == 201

    room_code = create.json()["room_code"]

    join = client.post(
        f"/games/{room_code}/join",
        json={"display_name": "SocketPlayer"},
    )
    assert join.status_code == 201

    return create.json(), join.json()


def test_socketio_player_connects_and_receives_game_state(socket_server):
    created, joined = _create_player()

    sio = socketio.Client()
    received = []
    received_event = threading.Event()

    @sio.on("game_state")
    def on_game_state(data):
        received.append(data)
        received_event.set()

    sio.connect(
        socket_server,
        auth={"reconnect_token": joined["reconnect_token"]},
        transports=["polling"],
    )

    assert sio.connected
    assert received_event.wait(timeout=5)

    state = received[0]

    assert state["game_id"] == created["id"]
    assert state["room_code"] == created["room_code"]
    assert state["status"] == "LOBBY"
    assert state["phase"] == "LOBBY"
    assert state["me"]["player_id"] == joined["player_id"]
    assert state["me"]["display_name"] == "SocketPlayer"

    sio.disconnect()


def test_socketio_rejects_invalid_player_token(socket_server):
    sio = socketio.Client()

    with pytest.raises(socketio.exceptions.ConnectionError):
        sio.connect(
            socket_server,
            auth={"reconnect_token": "invalid-token"},
            transports=["polling"],
        )

    assert not sio.connected


def test_socketio_rejects_player_and_god_auth_together(socket_server):
    _, joined = _create_player()

    sio = socketio.Client()

    with pytest.raises(socketio.exceptions.ConnectionError):
        sio.connect(
            socket_server,
            auth={
                "reconnect_token": joined["reconnect_token"],
                "god_token": "invalid-god-token",
            },
            transports=["polling"],
        )

    assert not sio.connected


def test_socketio_god_connects_and_receives_god_state(socket_server):
    created, joined = _create_player()

    sio = socketio.Client()
    received = []
    received_event = threading.Event()

    @sio.on("god_state")
    def on_god_state(data):
        received.append(data)
        received_event.set()

    sio.connect(
        socket_server,
        auth={"god_token": created["god_token"]},
        transports=["polling"],
    )

    assert sio.connected
    assert received_event.wait(timeout=5)

    state = received[0]

    assert state["game_id"] == created["id"]
    assert state["room_code"] == created["room_code"]
    assert state["status"] == "LOBBY"
    assert state["phase"] == "LOBBY"
    assert state["starting_core_players"] is None
    assert state["player_count"] == 1
    assert len(state["players"]) == 1
    assert state["players"][0]["player_id"] == joined["player_id"]
    assert state["players"][0]["display_name"] == "SocketPlayer"
    assert "current_role" in state["players"][0]
    assert "team" in state["players"][0]
    assert "connection_state" in state["players"][0]

    sio.disconnect()


def test_socketio_player_receives_live_state_update_after_role_setup(socket_server):
    created, joined = _create_player()
    # Add enough players for the normal 8-player setup flow.
    joins = [joined]
    for name in ["B", "C", "D", "E", "F", "G", "H"]:
        response = client.post(
            f"/games/{created['room_code']}/join",
            json={"display_name": name},
        )
        assert response.status_code == 201
        joins.append(response.json())

    sio = socketio.Client()
    states = []
    received = threading.Event()

    @sio.on("game_state")
    def on_game_state(data):
        states.append(data)
        if data.get("phase") == "DAY" and data.get("me", {}).get("current_role"):
            received.set()

    sio.connect(
        socket_server,
        auth={"reconnect_token": joined["reconnect_token"]},
        transports=["polling"],
    )

    assignments = [
        {"player_id": joins[0]["player_id"], "role_id": "godfather"},
        *[{"player_id": item["player_id"], "role_id": "normal_villager"} for item in joins[1:6]],
        {"player_id": joins[6]["player_id"], "role_id": "assassin"},
        {"player_id": joins[7]["player_id"], "role_id": "normal_villager"},
    ]
    setup = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert setup.status_code == 200, setup.text
    setup = client.post(
        f"/games/{created['room_code']}/god/setup-roles",
        json={"god_token": created["god_token"], "assignments": assignments},
    )
    assert setup.status_code == 200, setup.text

    assert received.wait(timeout=5)
    latest = states[-1]
    assert latest["phase"] == "DAY"
    assert latest["round_number"] == 0
    assert latest["me"]["current_role"] == "godfather"
    assert latest["player_count"] == 8
    sio.disconnect()


def test_socketio_god_receives_live_state_update_after_phase_change(socket_server):
    created, _ = _create_player()
    sio = socketio.Client()
    states = []
    received = threading.Event()

    @sio.on("god_state")
    def on_god_state(data):
        states.append(data)
        if data.get("phase") == "ROLE_ASSIGNMENT":
            received.set()

    sio.connect(
        socket_server,
        auth={"god_token": created["god_token"]},
        transports=["polling"],
    )

    response = client.post(
        f"/games/{created['room_code']}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert response.status_code == 200, response.text
    assert received.wait(timeout=5)
    assert states[-1]["phase"] == "ROLE_ASSIGNMENT"
    assert states[-1]["round_number"] == 0
    assert states[-1]["player_count"] == 1
    sio.disconnect()


def test_socketio_transport_disconnect_then_reconnect_restores_player_state(socket_server):
    created, joined = _create_player()

    first = socketio.Client()
    connected = threading.Event()

    @first.on("game_state")
    def on_first_state(data):
        if data.get("me", {}).get("connection_state") == "CONNECTED":
            connected.set()

    first.connect(
        socket_server,
        auth={"reconnect_token": joined["reconnect_token"]},
        transports=["polling"],
    )
    assert connected.wait(timeout=5)
    first.disconnect()

    deadline = time.time() + 5
    disconnected_state = None
    while time.time() < deadline:
        response = client.get(
            f"/games/{created['room_code']}/state",
            params={"reconnect_token": joined["reconnect_token"]},
        )
        assert response.status_code == 200, response.text
        disconnected_state = response.json()
        if disconnected_state["me"]["connection_state"] == "DISCONNECTED":
            break
        time.sleep(0.05)

    assert disconnected_state is not None
    assert disconnected_state["me"]["connection_state"] == "DISCONNECTED"
    assert disconnected_state["me"]["in_game"] is True
    assert disconnected_state["me"]["alive"] is True

    second = socketio.Client()
    received = threading.Event()
    states = []

    @second.on("game_state")
    def on_second_state(data):
        states.append(data)
        if data.get("me", {}).get("connection_state") == "CONNECTED":
            received.set()

    try:
        second.connect(
            socket_server,
            auth={"reconnect_token": joined["reconnect_token"]},
            transports=["polling"],
        )
        assert received.wait(timeout=5)
        latest = states[-1]
        assert latest["me"]["player_id"] == joined["player_id"]
        assert latest["me"]["connection_state"] == "CONNECTED"
        assert latest["me"]["in_game"] is True
        assert latest["me"]["alive"] is True
    finally:
        if second.connected:
            second.disconnect()


def test_socketio_spectator_receives_waiting_state(socket_server):
    created = client.post("/games", json={"mode": "normal"}).json()
    room_code = created["room_code"]
    first = client.post(f"/games/{room_code}/join", json={"display_name": "Alice"}).json()
    started = client.post(
        f"/games/{room_code}/god/start-role-assignment",
        json={"god_token": created["god_token"]},
    )
    assert started.status_code == 200
    late = client.post(f"/games/{room_code}/join", json={"display_name": "Late"}).json()
    assert late["participant_type"] == "SPECTATOR"

    sio = socketio.Client()
    received = []
    event = threading.Event()

    @sio.on("game_state")
    def on_game_state(data):
        received.append(data)
        event.set()

    sio.connect(
        socket_server,
        auth={"reconnect_token": late["reconnect_token"]},
        transports=["polling"],
    )
    assert sio.connected
    assert event.wait(timeout=5)
    state = received[0]
    assert state["participant_type"] == "SPECTATOR"
    assert any(p["player_id"] == late["player_id"] for p in state["spectators"])
    assert any(p["player_id"] == first["player_id"] for p in state["active_players"])
    sio.disconnect()
