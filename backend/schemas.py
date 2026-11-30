from typing import List, Optional

from pydantic import BaseModel, Field


class Location(BaseModel):
    lat: float
    lng: float

    class Config:
        extra = "forbid"


class TurnRequest(BaseModel):
    session_id: str
    transcript: str
    stress_score: int = Field(ge=0, le=100)
    location: Optional[Location] = None
    location_consented: bool

    class Config:
        extra = "forbid"


class TurnResponse(BaseModel):
    session_id: str
    dadi_reply_text: str
    audio_base64: Optional[str] = None
    recipe_steps: List[str]

    class Config:
        extra = "forbid"


class AudioTurnResponse(TurnResponse):
    transcript: str
    stress_score: int = Field(ge=0, le=100)
    transcription_provider: str
    transcription_confidence: Optional[float] = None
    needs_reprompt: bool = False


class NgoAlertPayload(BaseModel):
    session_id: str
    timestamp: str
    state: str
    spoken_text: str
    decoded_meaning: Optional[str] = None
    matched_code: Optional[str] = None
    stress_score: int = Field(ge=0, le=100)
    confidence: int = Field(ge=0, le=100)
    location: Optional[Location] = None

    class Config:
        extra = "forbid"
