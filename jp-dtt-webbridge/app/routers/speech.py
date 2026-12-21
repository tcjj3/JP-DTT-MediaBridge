from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field

from app.speech.providers import SpeechSynthesisRequest


router = APIRouter(prefix="/api/v1/speech", tags=["speech"])


class SpeechSynthesizeRequest(BaseModel):
    text: str
    language: str
    provider_id: str | None = None
    voice: str | None = None
    speed: float = 1.0
    response_format: str = "mp3"
    metadata: dict[str, Any] = Field(default_factory=dict)


def get_service(request: Request):
    return request.app.state.speech_service


@router.get("/capabilities")
async def speech_capabilities(request: Request):
    return get_service(request).capabilities()


@router.post("/synthesize")
async def synthesize_speech(payload: SpeechSynthesizeRequest, request: Request):
    if not str(payload.text or "").strip():
        raise HTTPException(status_code=422, detail="text must not be empty")
    if not str(payload.language or "").strip():
        raise HTTPException(status_code=422, detail="language must not be empty")
    try:
        asset = await get_service(request).synthesize_to_cache(
            SpeechSynthesisRequest(
                text=payload.text,
                language=payload.language,
                voice=payload.voice,
                speed=payload.speed,
                response_format=payload.response_format,
                metadata=dict(payload.metadata),
            ),
            provider_id=payload.provider_id,
        )
    except RuntimeError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=502, detail=f"speech synthesis failed: {exc}") from exc
    return FileResponse(
        asset.path,
        media_type=asset.media_type,
        filename=asset.path.name,
        headers={
            "X-JP-DTT-Speech-Provider": asset.provider_id,
            "X-JP-DTT-Speech-Cache-Key": asset.cache_key,
        },
    )
