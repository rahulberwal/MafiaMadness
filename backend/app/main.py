import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.games import router as games_router
from app.database import SessionLocal
from app.realtime.socket_server import sio
from app.runtime import runtime_game_registry
from app.services.player_session_service import PlayerSessionService
from app.services.runtime_game_cleanup import RuntimeGameCleanupService
from app.services.runtime_game_rehydration import RuntimeGameRehydrator
import socketio


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Restore active games and periodically evict genuinely abandoned ones."""
    db = SessionLocal()
    try:
        PlayerSessionService(db).mark_all_active_sessions_disconnected_for_restart()
        db.commit()
        RuntimeGameRehydrator(db, runtime_game_registry).rehydrate()
    finally:
        db.close()

    stop_event = asyncio.Event()

    async def cleanup_loop() -> None:
        while not stop_event.is_set():
            try:
                db = SessionLocal()
                try:
                    RuntimeGameCleanupService(
                        db,
                        runtime_game_registry,
                    ).cleanup()
                finally:
                    db.close()
            except Exception:
                # Cleanup is housekeeping; it must never bring down the API.
                pass

            try:
                await asyncio.wait_for(
                    stop_event.wait(),
                    timeout=RuntimeGameCleanupService.SWEEP_INTERVAL_SECONDS,
                )
            except asyncio.TimeoutError:
                continue

    cleanup_task = asyncio.create_task(cleanup_loop())
    try:
        yield
    finally:
        stop_event.set()
        cleanup_task.cancel()
        try:
            await cleanup_task
        except asyncio.CancelledError:
            pass


app = FastAPI(
    title="Mafiamadness API",
    version="0.1.0",
    lifespan=lifespan,
)

app.include_router(games_router)


@app.get("/")
def root():
    return {
        "name": "Mafiamadness",
        "status": "online",
    }


@app.get("/health")
def health():
    return {
        "status": "healthy",
    }


# Production ASGI entrypoint. Existing REST tests continue to use `app`;
# Uvicorn should serve `application` so Socket.IO handles /socket.io/*.
application = socketio.ASGIApp(sio, app)
