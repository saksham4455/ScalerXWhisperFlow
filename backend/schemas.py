from typing import List, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field


class LocationPoint(BaseModel):
    model_config = ConfigDict(extra="forbid")

    lat: float
    lng: float


Location = LocationPoint


class AcousticMetrics(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stress_score: int = Field(ge=0, le=100)
    rms_jitter: float = Field(default=0.0, ge=0.0)
    pause_ratio: float = Field(default=0.0, ge=0.0, le=1.0)
    words_per_sec: float = Field(default=0.0, ge=0.0)


class StageTelemetry(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stt_ms: int = 0
    llm_ms: int = 0
    tts_ms: int = 0
    total_ms: int = 0
    stt_logprob: Optional[float] = None
    guardrail_note: str = ""


class TurnRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    transcript: str
    stress_score: int = Field(default=0, ge=0, le=100)
    acoustic: Optional[AcousticMetrics] = None
    location: Optional[LocationPoint] = None
    location_consented: bool = False


class TurnResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    session_id: str
    dadi_reply_text: str
    audio_base64: Optional[str] = None
    recipe_title: str = "Today's recipe"
    recipe_steps: List[str]
    is_noisy_reprompt: bool = False
    is_new_recipe: bool = False


class AudioTurnResponse(TurnResponse):
    pass


class SpeakRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    text: str = Field(min_length=1, max_length=2000)
    session_id: Optional[str] = None
    current_step_index: Optional[int] = Field(default=None, ge=0)


class SpeakResponse(BaseModel):
    model_config = ConfigDict(extra="forbid")

    audio_base64: str


class NgoAlertPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")

    event_type: Literal[
        "TURN_UPDATE",
        "RED_ALERT",
        "SESSION_WIPED",
        "ESCALATED_181",
    ] = "TURN_UPDATE"
    session_id: str
    timestamp: str
    prev_state: str
    current_state: str
    spoken_text: str
    dadi_reply: str
    matched_code: Optional[str] = None
    decoded_meaning: Optional[str] = None
    acoustic: AcousticMetrics
    alert_confidence: int = Field(ge=0, le=100)
    location: Optional[LocationPoint] = None
    location_status: Literal["OPTED_IN", "LOCATION_UNAVAILABLE"]
    telemetry: StageTelemetry
    state: str
    stress_score: int = Field(ge=0, le=100)
    confidence: int = Field(ge=0, le=100)
