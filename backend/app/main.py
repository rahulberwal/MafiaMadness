from fastapi import FastAPI

from app.api.games import router as games_router
from app.realtime.socket_server import sio
import socketio

app = FastAPI(
    title="Mafiamadness API",
    version="0.1.0",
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
