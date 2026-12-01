import base64
import json
import logging
import time
from contextlib import asynccontextmanager
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Dict, Optional

from fastapi import FastAPI, File, Form, HTTPException, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.middleware.cors import CORSMiddleware
from pydantic import ValidationError
from requests import RequestException
from starlette.requests import Request
from config import settings
from schemas import (
    AcousticMetrics,
    AudioTurnResponse,
    LocationPoint,
    NgoAlertPayload,
    SpeakRequest,
    SpeakResponse,
    StageTelemetry,
    TurnRequest,
    TurnResponse,
)
from services.agents import run_dual_agents
from services.stt_tts import (
    NOISY_KITCHEN_REPROMPT,
    SpeechSynthesisError,
    TranscriptionProviderError,
    build_filler_cache,
    calculate_stress_score,
    synthesize_speech,
    transcribe_audio,
)
from state_machine import (
    STRESS_CONFIRMED_THRESHOLD,
    SessionRecord,
    SessionState,
    calculate_alert_confidence,
    guardrail_note,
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

    @staticmethod
    def telemetry(
        note: str,
        stt_logprob: Optional[float] = None,
    ) -> StageTelemetry:
        timings = timing_context.get() or {}
        started_at = timings.get("started_at", time.perf_counter())
        return StageTelemetry(
            stt_ms=round(timings.get("stt_ms", 0.0)),
            llm_ms=round(timings.get("llm_ms", 0.0)),
            tts_ms=round(timings.get("tts_ms", 0.0)),
            total_ms=round((time.perf_counter() - started_at) * 1000.0),
            stt_logprob=stt_logprob,
            guardrail_note=note,
        )


@dataclass(frozen=True)
class ProcessedTurn:
    response: TurnResponse
    alert: NgoAlertPayload


@asynccontextmanager
async def app_lifespan(_app: FastAPI):
    await load_filler_cache()
    yield


app = FastAPI(title="Rasoi Radio API", version="0.2.0", lifespan=app_lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origins,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def request_timing_middleware(request: Request, call_next):
    timings = {
        "stt_ms": 0.0,
        "llm_ms": 0.0,
        "tts_ms": 0.0,
        "started_at": time.perf_counter(),
    }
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
filler_cache = {"filler_tadka": "", "noisy_cooker": ""}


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
            except (OSError, WebSocketDisconnect, RuntimeError):
                disconnected.append(connection)
        for connection in disconnected:
            self.disconnect(connection)


manager = WebSocketManager()


async def load_filler_cache() -> None:
    audio_dir = Path(__file__).resolve().parent.parent / "frontend" / "public" / "audio"
    for key, filename in (
        ("filler_tadka", "filler_tadka.mp3"),
        ("noisy_cooker", "noisy_cooker.mp3"),
    ):
        asset = audio_dir / filename
        if asset.is_file():
            filler_cache[key] = base64.b64encode(asset.read_bytes()).decode("ascii")

    if not all(filler_cache.values()) and not settings.use_mock_mode:
        try:
            generated = await build_filler_cache()
            for key, value in generated.items():
                if value:
                    filler_cache[key] = value
        except SpeechSynthesisError:
            logger.exception("Could not pre-generate cached speech assets.")


async def _process_turn(
    session_id: str,
    transcript: str,
    stress_score: int,
    location: Optional[LocationPoint],
    acoustic: Optional[AcousticMetrics] = None,
    stt_logprob: Optional[float] = None,
) -> ProcessedTurn:
    record = sessions.setdefault(session_id, SessionRecord())
    current_state = record.state
    high_stress_streak = (
        record.consecutive_high_stress + 1
        if stress_score >= STRESS_CONFIRMED_THRESHOLD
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
            active_recipe_title=record.active_recipe_title,
            active_recipe_steps=record.recipe_steps,
            conversation_history=record.conversation_history,
        )
    finally:
        TimingHelper.record("llm_ms", (time.perf_counter() - llm_started) * 1000.0)

    alert_confidence = calculate_alert_confidence(
        decoder_result.code_probability,
        stress_score,
    )
    record.state = transition(
        current_state,
        decoder_result,
        stress_score,
        high_stress_streak,
        alert_confidence,
    )
    record.consecutive_high_stress = (
        high_stress_streak if record.state == SessionState.CHECK_IN else 0
    )
    if record.state == SessionState.CHECK_IN:
        record.verification_injected = True
    elif record.state in {SessionState.NORMAL, SessionState.SAFE_ABORT}:
        record.verification_injected = False
    record.alert_active = record.state == SessionState.CONFIRMED
    if cover_result.recipe_steps and (
        cover_result.is_new_recipe or not record.active_recipe_title
    ):
        record.active_recipe_title = cover_result.recipe_title
        record.recipe_steps = list(cover_result.recipe_steps)
        record.current_step_index = 0
    elif cover_result.recipe_steps:
        record.recipe_steps = list(cover_result.recipe_steps)
    record.conversation_history.append(
        {"user": transcript, "dadi": cover_result.reply_text}
    )
    record.conversation_history = record.conversation_history[-6:]

    metrics = acoustic or AcousticMetrics(stress_score=stress_score)
    note = guardrail_note(current_state, record.state, decoder_result)
    alert = NgoAlertPayload(
        event_type=(
            "RED_ALERT"
            if record.state == SessionState.CONFIRMED
            else "TURN_UPDATE"
        ),
        session_id=session_id,
        timestamp=datetime.now(timezone.utc).isoformat(),
        prev_state=current_state.value,
        current_state=record.state.value,
        spoken_text=transcript,
        dadi_reply=cover_result.reply_text,
        matched_code=decoder_result.matched_code,
        decoded_meaning=decoder_result.decoded_meaning,
        acoustic=metrics,
        alert_confidence=alert_confidence,
        location=location,
        location_status="OPTED_IN" if location else "LOCATION_UNAVAILABLE",
        telemetry=TimingHelper.telemetry(note, stt_logprob),
        state=record.state.value,
        stress_score=stress_score,
        confidence=decoder_result.confidence,
    )
    print(
        f"[TURN] transcript={json.dumps(transcript, ensure_ascii=True)} | "
        f"matched_code={json.dumps(decoder_result.matched_code or 'none', ensure_ascii=True)} | "
        f"stress={stress_score} | state: {current_state.value} -> {record.state.value} | "
        f"recipe={json.dumps(record.active_recipe_title, ensure_ascii=True)} "
        f"(steps={len(record.recipe_steps)})"
    )

    return ProcessedTurn(
        response=TurnResponse(
            session_id=session_id,
            dadi_reply_text=cover_result.reply_text,
            audio_base64=cover_result.audio_base64,
            recipe_title=record.active_recipe_title or cover_result.recipe_title,
            recipe_steps=cover_result.recipe_steps,
            is_new_recipe=cover_result.is_new_recipe,
        ),
        alert=alert,
    )


@app.get("/api/health")
@app.get("/health")
async def health() -> dict:
    return {
        "status": "ok",
        "active_ram_sessions": len(sessions),
        "mock_mode": settings.use_mock_mode,
    }


@app.get("/api/cached-fillers")
async def cached_fillers() -> dict[str, str]:
    return filler_cache


@app.post("/api/turn", response_model=TurnResponse)
async def handle_turn(request: TurnRequest) -> TurnResponse:
    location = request.location if request.location_consented else None
    metrics = request.acoustic or AcousticMetrics(stress_score=request.stress_score)
    stress_score = request.acoustic.stress_score if request.acoustic else request.stress_score
    try:
        processed = await _process_turn(
            request.session_id,
            request.transcript,
            stress_score,
            location,
            metrics,
        )
        await manager.broadcast(processed.alert.model_dump(mode="json"))
        return processed.response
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
    location_consented: bool = Form(False),
    lat: Optional[float] = Form(None),
    lng: Optional[float] = Form(None),
    duration_seconds: Optional[float] = Form(None, gt=0, le=MAX_AUDIO_SECONDS),
    rms_jitter: float = Form(0.0, ge=0.0, le=1.0),
    pause_ratio: float = Form(0.0, ge=0.0, le=1.0),
    acoustic_json: Optional[str] = Form(None),
) -> AudioTurnResponse:
    if (lat is None) != (lng is None):
        raise HTTPException(
            status_code=422,
            detail="Provide both lat and lng, or neither.",
        )

    try:
        supplied_metrics = (
            AcousticMetrics.model_validate_json(acoustic_json)
            if isinstance(acoustic_json, str) and acoustic_json.strip()
            else None
        )
    except ValidationError as error:
        raise HTTPException(status_code=422, detail="Invalid acoustic metrics.") from error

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
    word_count = len(transcription.transcript.split())
    words_per_sec = word_count / duration if duration > 0 else 0.0
    final_stress_score = calculate_stress_score(
        rms_jitter,
        pause_ratio,
        duration,
        word_count,
        supplied_metrics.stress_score if supplied_metrics else stress_score,
    )
    acoustic = AcousticMetrics(
        stress_score=final_stress_score,
        rms_jitter=supplied_metrics.rms_jitter if supplied_metrics else rms_jitter,
        pause_ratio=supplied_metrics.pause_ratio if supplied_metrics else pause_ratio,
        words_per_sec=words_per_sec,
    )
    location = (
        LocationPoint(lat=lat, lng=lng)
        if location_consented and lat is not None and lng is not None
        else None
    )
    processed: Optional[ProcessedTurn] = None
    noisy_alert: Optional[NgoAlertPayload] = None

    try:
        if transcription.needs_reprompt:
            reply_text = NOISY_KITCHEN_REPROMPT
            recipe_steps = []
            session_id_for_response = session_id
            recipe_title = "A quick repeat"
            record = sessions.get(session_id, SessionRecord())
            note = "Low STT confidence (noisy kitchen) — in-character reprompt sent."
            noisy_alert = NgoAlertPayload(
                event_type="TURN_UPDATE",
                session_id=session_id,
                timestamp=datetime.now(timezone.utc).isoformat(),
                prev_state=record.state.value,
                current_state=record.state.value,
                spoken_text=transcription.transcript,
                dadi_reply=reply_text,
                matched_code=None,
                decoded_meaning=None,
                acoustic=acoustic,
                alert_confidence=calculate_alert_confidence(0.0, final_stress_score),
                location=location,
                location_status="OPTED_IN" if location else "LOCATION_UNAVAILABLE",
                telemetry=TimingHelper.telemetry(note, transcription.confidence),
                state=record.state.value,
                stress_score=final_stress_score,
                confidence=0,
            )
        else:
            processed = await _process_turn(
                session_id,
                transcription.transcript,
                final_stress_score,
                location,
                acoustic,
                transcription.confidence,
            )
            reply_text = processed.response.dadi_reply_text
            recipe_steps = processed.response.recipe_steps
            session_id_for_response = processed.response.session_id
            recipe_title = processed.response.recipe_title

        tts_started = time.perf_counter()
        try:
            audio_base64 = await synthesize_speech(reply_text)
        except SpeechSynthesisError:
            logger.exception("Returning text response because speech synthesis failed.")
            audio_base64 = None
        finally:
            TimingHelper.record("tts_ms", (time.perf_counter() - tts_started) * 1000.0)
    except (RequestException, RuntimeError, ValueError) as error:
        logger.exception("Audio turn generation failed.")
        raise HTTPException(
            status_code=502,
            detail="Audio response generation failed. Check the configured model provider.",
        ) from error

    if processed:
        processed.alert.telemetry = TimingHelper.telemetry(
            processed.alert.telemetry.guardrail_note,
            transcription.confidence,
        )
        await manager.broadcast(processed.alert.model_dump(mode="json"))
    elif noisy_alert is not None:
        noisy_alert.telemetry = TimingHelper.telemetry(
            noisy_alert.telemetry.guardrail_note,
            transcription.confidence,
        )
        await manager.broadcast(noisy_alert.model_dump(mode="json"))
    else:
        raise RuntimeError("Audio turn completed without a response.")

    return AudioTurnResponse(
        session_id=session_id_for_response,
        dadi_reply_text=reply_text,
        audio_base64=audio_base64,
        recipe_title=recipe_title,
        recipe_steps=recipe_steps,
        is_noisy_reprompt=transcription.needs_reprompt,
        is_new_recipe=processed.response.is_new_recipe if processed else False,
    )


@app.post("/api/speak", response_model=SpeakResponse)
async def speak(request: SpeakRequest) -> SpeakResponse:
    if request.session_id and request.current_step_index is not None:
        record = sessions.get(request.session_id)
        if record and request.current_step_index < len(record.recipe_steps):
            record.current_step_index = request.current_step_index
    try:
        audio_base64 = await synthesize_speech(request.text, force=True)
    except SpeechSynthesisError as error:
        logger.exception("Step narration synthesis failed.")
        raise HTTPException(
            status_code=502,
            detail="Step narration is temporarily unavailable.",
        ) from error
    if not audio_base64:
        raise HTTPException(
            status_code=502,
            detail="Step narration returned no audio.",
        )
    return SpeakResponse(audio_base64=audio_base64)


@app.post("/api/wipe/{session_id}")
async def wipe_session(session_id: str) -> dict:
    sessions.pop(session_id, None)
    await manager.broadcast(
        {
            "event": "SESSION_WIPED",
            "event_type": "SESSION_WIPED",
            "session_id": session_id,
            "timestamp": datetime.now(timezone.utc).isoformat(),
        }
    )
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
