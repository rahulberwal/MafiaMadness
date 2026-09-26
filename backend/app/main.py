from contextlib import asynccontextmanager

from fastapi import FastAPI

from app.api.games import router as games_router
from app.database import SessionLocal
from app.realtime.socket_server import sio
from app.runtime import runtime_game_registry
from app.services.runtime_game_rehydration import RuntimeGameRehydrator
import socketio


@asynccontextmanager
async def lifespan(app: FastAPI):
    """Rehydrate in-memory runtime state for every active game on startup."""
    db = SessionLocal()
    try:
        RuntimeGameRehydrator(db, runtime_game_registry).rehydrate()
    finally:
        db.close()
    yield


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
