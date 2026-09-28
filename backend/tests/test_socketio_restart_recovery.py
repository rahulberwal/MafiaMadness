import socket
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


def _start_server():
    """Start the Socket.IO ASGI app without running FastAPI lifespan.

    The restart test invokes the exact startup rehydration steps explicitly
    between server A and server B. Keeping both Uvicorn instances in this
    pytest process avoids Windows subprocess/import/lifespan startup races.
    """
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


def _stop_server(server, thread):
    server.should_exit = True
    thread.join(timeout=10)
    if thread.is_alive():
        raise RuntimeError("Socket.IO test server did not stop cleanly.")


def _simulate_backend_restart_rehydration(game_id: str) -> None:
    """Run the same DB-backed startup recovery used by app.main.lifespan."""
    from app.services.player_session_service import PlayerSessionService
    from app.services.runtime_game_rehydration import RuntimeGameRehydrator

    session = SessionLocal()
    try:
        PlayerSessionService(session).mark_all_active_sessions_disconnected_for_restart()
        session.commit()
        RuntimeGameRehydrator(session, runtime_game_registry).rehydrate()
    finally:
        session.close()

    assert runtime_game_registry.contains(game_id)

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
        server_a, thread_a, url_a = _start_server()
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

        # Simulate process death: the in-memory registry is lost. Then run
        # the exact DB-backed startup recovery performed by app.main.lifespan.
        runtime_game_registry.clear()
        assert not runtime_game_registry.contains(game_id)
        _simulate_backend_restart_rehydration(game_id)

        # A fresh Socket.IO server now operates against the rehydrated state.
        server_b, thread_b, url_b = _start_server()
        try:
            received = []
            received_event = threading.Event()

            # Use a fresh Socket.IO client after the server process restart.
            # The previous client has already completed a Socket.IO session
            # against server A; reusing that client can retain stale Engine.IO
            # session state and causes the server to reject the new namespace
            # connection with "Session is disconnected". A real browser
            # reload/reconnect creates a fresh transport session as well.
            sio_b = socketio.Client()

            @sio_b.on("game_state")
            def on_game_state(data):
                received.append(data)
                received_event.set()

            sio_b.connect(
                url_b,
                auth={"reconnect_token": joined["reconnect_token"]},
                transports=["polling"],
            )

            assert sio_b.connected
            assert received_event.wait(timeout=5)
            assert received
            assert received[0]["game_id"] == game_id
            assert received[0]["phase"] == "LOBBY"
            sio_b.disconnect()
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