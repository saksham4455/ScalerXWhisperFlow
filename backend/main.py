import logging
import time
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Dict, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from requests import RequestException
from starlette.requests import Request
from config import settings
from schemas import AudioTurnResponse, Location, NgoAlertPayload, TurnRequest, TurnResponse
from services.agents import run_dual_agents
from services.stt_tts import (
    TranscriptionProviderError,
    calculate_stress_score,
    synthesize_speech,
    transcribe_audio,
)
from state_machine import (
    STRESS_CONFIRMED_THRESHOLD,
    SessionRecord,
    SessionState,
    transition,
)

logger = logging.getLogger(__name__)
timing_context: ContextVar[Optional[dict]] = ContextVar("timing_context", default=None)
MAX_AUDIO_BYTES = 25 * 1024 * 1024
MAX_AUDIO_SECONDS = 30


class TimingHelper:
    @staticmethod
    def record(stage: str, duration_ms: float) -> None:
        timings = timing_context.get()
        if timings is not None:
            timings[stage] = duration_ms


app = FastAPI(title="Rasoi Radio API", version="0.2.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_timing_middleware(request: Request, call_next):
    timings = {"stt_ms": 0.0, "llm_ms": 0.0, "tts_ms": 0.0}
    token = timing_context.set(timings)
    start = time.perf_counter()
    try:
        return await call_next(request)
    finally:
        total_ms = (time.perf_counter() - start) * 1000.0
        print(
            f"STT {timings['stt_ms']:.1f} ms | "
            f"LLM {timings['llm_ms']:.1f} ms | "
            f"TTS {timings['tts_ms']:.1f} ms | Total {total_ms:.1f} ms"
        )
        timing_context.reset(token)


@app.get("/")
async def root() -> dict:
    return {
        "service": "Rasoi Radio API",
        "status": "ok",
        "frontend_url": "http://127.0.0.1:5173",
        "api_docs": "/docs",
    }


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


async def _process_turn(
    session_id: str,
    transcript: str,
    stress_score: int,
    location: Optional[Location],
) -> TurnResponse:
    record = sessions.setdefault(session_id, SessionRecord())
    current_state = record.state
    high_stress_streak = (
        record.consecutive_high_stress + 1
        if stress_score > STRESS_CONFIRMED_THRESHOLD
        else 0
    )

    llm_started = time.perf_counter()
    try:
        cover_result, decoder_result = await run_dual_agents(
            transcript,
            stress_score=stress_score,
            current_state=current_state.value,
            inject_verification=(
                current_state == SessionState.CHECK_IN
                and not record.verification_injected
            ),
        )
    finally:
        TimingHelper.record("llm_ms", (time.perf_counter() - llm_started) * 1000.0)

    record.state = transition(
        current_state,
        decoder_result,
        stress_score,
        high_stress_streak,
    )
    record.consecutive_high_stress = (
        high_stress_streak if record.state == SessionState.CHECK_IN else 0
    )
    if record.state == SessionState.CHECK_IN:
        record.verification_injected = True
    elif record.state in {SessionState.NORMAL, SessionState.SAFE_ABORT}:
        record.verification_injected = False

    alert = NgoAlertPayload(
        session_id=session_id,
        timestamp=datetime.now(timezone.utc).isoformat(),
        state=record.state.value,
        spoken_text=transcript,
        decoded_meaning=decoder_result.decoded_meaning,
        matched_code=decoder_result.matched_code,
        stress_score=stress_score,
        confidence=decoder_result.confidence,
        location=location,
    )
    await manager.broadcast(alert.model_dump(mode="json"))

    return TurnResponse(
        session_id=session_id,
        dadi_reply_text=cover_result.reply_text,
        audio_base64=cover_result.audio_base64,
        recipe_steps=cover_result.recipe_steps,
    )


@app.get("/api/health")
@app.get("/health")
async def health() -> dict:
    return {"status": "ok", "mock_mode": settings.use_mock_mode}


@app.post("/api/turn", response_model=TurnResponse)
async def handle_turn(request: TurnRequest) -> TurnResponse:
    location = request.location if request.location_consented else None
    try:
        return await _process_turn(
            request.session_id,
            request.transcript,
            request.stress_score,
            location,
        )
    except (RequestException, RuntimeError, ValueError) as error:
        logger.exception("Text turn processing failed.")
        raise HTTPException(
            status_code=502,
            detail="Turn processing failed. Check the configured model provider.",
        ) from error


@app.post("/api/audio-turn", response_model=AudioTurnResponse)
async def handle_audio_turn(
    audio: UploadFile = File(...),
    session_id: str = Form(..., min_length=1),
    stress_score: int = Form(..., ge=0, le=100),
    lat: Optional[float] = Form(None),
    lng: Optional[float] = Form(None),
    duration_seconds: Optional[float] = Form(None, gt=0, le=MAX_AUDIO_SECONDS),
    rms_jitter: float = Form(0.0, ge=0.0, le=1.0),
    pause_ratio: float = Form(0.0, ge=0.0, le=1.0),
) -> AudioTurnResponse:
    if (lat is None) != (lng is None):
        raise HTTPException(
            status_code=422,
            detail="Provide both lat and lng, or neither.",
        )

    try:
        audio_bytes = await audio.read(MAX_AUDIO_BYTES + 1)
    finally:
        await audio.close()
    if not audio_bytes:
        raise HTTPException(status_code=400, detail="The uploaded audio file is empty.")
    if len(audio_bytes) > MAX_AUDIO_BYTES:
        raise HTTPException(status_code=413, detail="Audio upload exceeds 25 MB.")

    stt_started = time.perf_counter()
    try:
        transcription = await transcribe_audio(
            audio_bytes,
            audio.filename or "turn.webm",
            audio.content_type or "audio/webm",
        )
    except (TranscriptionProviderError, RequestException, ValueError) as error:
        logger.exception("Audio transcription failed.")
        raise HTTPException(
            status_code=502,
            detail=str(error),
        ) from error
    finally:
        TimingHelper.record("stt_ms", (time.perf_counter() - stt_started) * 1000.0)

    duration = duration_seconds or 0.0
    final_stress_score = calculate_stress_score(
        rms_jitter,
        pause_ratio,
        duration,
        len(transcription.transcript.split()),
        stress_score,
    )
    location = Location(lat=lat, lng=lng) if lat is not None and lng is not None else None

    try:
        if transcription.needs_reprompt:
            reply_text = (
                "The pressure cooker is loud today beta, tell me that ingredient once more."
            )
            recipe_steps = []
            session_id_for_response = session_id
        else:
            turn = await _process_turn(
                session_id,
                transcription.transcript,
                final_stress_score,
                location,
            )
            reply_text = turn.dadi_reply_text
            recipe_steps = turn.recipe_steps
            session_id_for_response = turn.session_id

        tts_started = time.perf_counter()
        try:
            audio_base64 = await synthesize_speech(reply_text)
        finally:
            TimingHelper.record("tts_ms", (time.perf_counter() - tts_started) * 1000.0)
    except (RequestException, RuntimeError, ValueError) as error:
        logger.exception("Audio turn generation failed.")
        raise HTTPException(
            status_code=502,
            detail="Audio response generation failed. Check the configured model provider.",
        ) from error

    return AudioTurnResponse(
        session_id=session_id_for_response,
        dadi_reply_text=reply_text,
        audio_base64=audio_base64,
        recipe_steps=recipe_steps,
        transcript=transcription.transcript,
        stress_score=final_stress_score,
        transcription_provider=transcription.provider,
        transcription_confidence=transcription.confidence,
        needs_reprompt=transcription.needs_reprompt,
    )


@app.post("/api/wipe/{session_id}")
async def wipe_session(session_id: str) -> dict:
    sessions.pop(session_id, None)
    await manager.broadcast({"event": "SESSION_WIPED", "session_id": session_id})
    return {"status": "wiped", "session_id": session_id}


@app.websocket("/ws/ngo")
async def ngo_websocket(websocket: WebSocket) -> None:
    await manager.connect(websocket)
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(websocket)


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host=settings.host, port=settings.port, reload=True)
