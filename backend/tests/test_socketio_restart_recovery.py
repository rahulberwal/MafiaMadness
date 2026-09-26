import threading
import time

import socketio
import uvicorn

from fastapi.testclient import TestClient

from app.database import SessionLocal
from app.main import application, app
from app.models.game import Game
from app.runtime import runtime_game_registry


client = TestClient(app)


def _start_server(*, lifespan="on"):
    config = uvicorn.Config(
        application,
        host="127.0.0.1",
        port=0,
        log_level="error",
        lifespan=lifespan,
    )
    server = uvicorn.Server(config)
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()

    deadline = time.time() + 30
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


def _stop_server(server, thread):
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


def test_socketio_reconnects_after_restart_rehydration():
    created, joined = _create_player()
    game_id = created["id"]

    try:
        server_a, thread_a, url_a = _start_server(lifespan="off")
        try:
            sio = socketio.Client()
            sio.connect(
                url_a,
                auth={"reconnect_token": joined["reconnect_token"]},
                transports=["polling"],
            )
            assert sio.connected
            sio.disconnect()
        finally:
            _stop_server(server_a, thread_a)

        # Simulate process death: the in-memory registry is lost.
        runtime_game_registry.clear()
        assert not runtime_game_registry.contains(game_id)

        # A fresh boot must rehydrate every non-terminal game from the DB
        # so clients can reconnect and immediately receive game state.
        server_b, thread_b, url_b = _start_server()
        try:
            assert runtime_game_registry.contains(game_id)

            received = []
            received_event = threading.Event()

            @sio.on("game_state")
            def on_game_state(data):
                received.append(data)
                received_event.set()

            sio.connect(
                url_b,
                auth={"reconnect_token": joined["reconnect_token"]},
                transports=["polling"],
            )

            assert sio.connected
            assert received_event.wait(timeout=5)
            assert received
            assert received[0]["game_id"] == game_id
            assert received[0]["phase"] == "LOBBY"
            sio.disconnect()
        finally:
            _stop_server(server_b, thread_b)
    finally:
        session = SessionLocal()
        try:
            game = session.get(Game, game_id)
            if game is not None:
                session.delete(game)
                session.commit()
        finally:
            session.close()