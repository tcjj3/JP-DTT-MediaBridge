from __future__ import annotations

from pydantic import BaseModel, Field
from fastapi import APIRouter, HTTPException, Request

from app.interpretation.service import InterpretationConfig


router = APIRouter(prefix="/api/v1/interpretation", tags=["interpretation"])


class InterpretationConfigRequest(BaseModel):
    enabled: bool = True
    target_language: str
    commit_policy: str = "final_translation"
    commit_delay_ms: int = Field(default=220, ge=0, le=5000)
    phrase_min_source_chars: int = Field(default=6, ge=3, le=80)
    phrase_min_target_chars: int = Field(default=3, ge=1, le=80)
    phrase_queue_max: int = Field(default=4, ge=1, le=16)
    phrase_max_lag_ms: int = Field(default=3500, ge=500, le=15000)
    divergence_policy: str = "restate_final"
    semantic_agreement_rounds: int = Field(default=3, ge=2, le=6)
    semantic_source_lookahead_chars: int = Field(default=6, ge=2, le=40)
    semantic_min_agreement_ratio: float = Field(default=0.72, ge=0.50, le=1.0)
    semantic_min_source_chars: int = Field(default=10, ge=4, le=120)
    semantic_min_target_chars: int = Field(default=4, ge=2, le=120)
    semantic_advisor_id: str = "builtin-heuristic-v1"
    semantic_advisor_min_score: float = Field(default=0.72, ge=0.0, le=1.0)
    semantic_shadow_advisor_ids: list[str] = Field(default_factory=list)
    semantic_shadow_min_score: float = Field(default=0.72, ge=0.0, le=1.0)
    semantic_shadow_max_records: int = Field(default=128, ge=16, le=2048)
    max_lag_ms: int = Field(default=8000, ge=500, le=60000)
    queue_max: int = Field(default=8, ge=1, le=64)
    overflow_policy: str = "drop_oldest"
    provider_id: str | None = None
    voice: str | None = None
    speed: float = Field(default=1.0, ge=0.25, le=4.0)
    response_format: str = "mp3"
    original_audio_mode: str = "duck"
    ducking_gain: float = Field(default=0.18, ge=0.0, le=1.0)


class PlaybackAckRequest(BaseModel):
    commit_id: str
    state: str
    error: str | None = None


def _service(request: Request):
    return request.app.state.interpretation_service


def _manager(request: Request):
    return request.app.state.language_manager


@router.get("/capabilities")
async def capabilities(request: Request):
    return _service(request).capabilities()


@router.get("/sessions/{session_id}")
async def status(session_id: str, request: Request):
    session = await _manager(request).get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Media session not found")
    state = _service(request).state(session_id)
    return state.status() if state is not None else {"config": {"enabled": False}, "queue_depth": 0}


@router.put("/sessions/{session_id}")
async def configure(session_id: str, payload: InterpretationConfigRequest, request: Request):
    session = await _manager(request).get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Media session not found")
    try:
        status = await _service(request).configure(session, InterpretationConfig(**payload.model_dump()))
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "configured", **status}


@router.delete("/sessions/{session_id}")
async def disable(session_id: str, request: Request):
    session = await _manager(request).get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Media session not found")
    await _service(request).disable(session)
    return {"status": "disabled"}


@router.post("/sessions/{session_id}/ack")
async def acknowledge(session_id: str, payload: PlaybackAckRequest, request: Request):
    session = await _manager(request).get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Media session not found")
    try:
        result = await _service(request).acknowledge(session_id, payload.commit_id, payload.state, error=payload.error)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if result is None:
        raise HTTPException(status_code=409, detail="Realtime interpretation is not configured for this session")
    return result


@router.get("/sessions/{session_id}/shadow")
async def shadow_report(session_id: str, request: Request, limit: int = 50):
    session = await _manager(request).get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Media session not found")
    result = _service(request).shadow_report(session_id, limit=limit)
    if result is None:
        raise HTTPException(status_code=409, detail="Realtime interpretation is not configured for this session")
    return result
