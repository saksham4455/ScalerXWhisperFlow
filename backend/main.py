import asyncio
from datetime import datetime, timezone
from typing import Dict
from uuid import uuid4

from fastapi import FastAPI, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware

from config import settings
from schemas import NgoAlertPayload, TurnRequest, TurnResponse
from services.agents import run_cover_agent, run_silent_decoder
from state_machine import SessionRecord, transition


app = FastAPI(title="Rasoi Radio API", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

sessions: Dict[str, SessionRecord] = {}


class WebSocketManager:
    def __init__(self) -> None:
        self.connections: set[WebSocket] = set()

    async def connect(self, websocket: WebSocket) -> None:
        await websocket.accept()
        self.connections.add(websocket)

    def disconnect(self, websocket: WebSocket) -> None:
        self.connections.discard(websocket)

    async def broadcast(self, event: dict) -> None:
        disconnected = []
        for connection in tuple(self.connections):
            try:
                await connection.send_json(event)
            except (WebSocketDisconnect, RuntimeError):
                disconnected.append(connection)
        for connection in disconnected:
            self.disconnect(connection)


manager = WebSocketManager()


@app.get("/api/health")
async def health() -> dict:
    return {"status": "ok", "mock_mode": settings.use_mock_mode}


@app.post("/api/turn", response_model=TurnResponse)
async def handle_turn(request: TurnRequest) -> TurnResponse:
    record = sessions.setdefault(request.session_id, SessionRecord())
    cover_result, decoder_result = await asyncio.gather(
        run_cover_agent(request.transcript),
        run_silent_decoder(request.transcript, request.stress_score),
    )
    record.state = transition(record.state, decoder_result.state_hint)

    alert = NgoAlertPayload(
        session_id=request.session_id,
        timestamp=datetime.now(timezone.utc).isoformat(),
        state=record.state.value,
        spoken_text=request.transcript,
        decoded_meaning=decoder_result.decoded_meaning,
        matched_code=decoder_result.matched_code,
        stress_score=request.stress_score,
        confidence=decoder_result.confidence,
        location=request.location if request.location_consented else None,
    )
    await manager.broadcast(alert.model_dump(mode="json"))

    return TurnResponse(
        session_id=request.session_id,
        dadi_reply_text=cover_result.reply_text,
        audio_base64=cover_result.audio_base64,
        recipe_steps=cover_result.recipe_steps,
    )


@app.post("/api/wipe/{session_id}")
async def wipe_session(session_id: str) -> dict:
    sessions.pop(session_id, None)
    await manager.broadcast(
        {"event": "SESSION_WIPED", "session_id": session_id}
    )
    return {"status": "wiped", "session_id": session_id}


@app.websocket("/ws/ngo")
async def ngo_websocket(websocket: WebSocket) -> None:
    await manager.connect(websocket)
    try:
        while True:
            # Keep the connection alive; dashboard messages are not required.
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host=settings.host, port=settings.port, reload=True)
