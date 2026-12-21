from __future__ import annotations

import json
import uuid
from typing import Any

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel, Field

from app.language.asr import LanguageDependencyError
from app.language.models import MediaTextUnit, SpatialAnchor, TemporalAnchor
from app.language.session import LanguageSessionManager
from app.language.timeline import TimelineSample
from app.media_sources import default_capabilities, list_media_source_types


router = APIRouter(prefix="/api/v1/media", tags=["media"])


class MediaSourceRequest(BaseModel):
    kind: str = "external_audio"
    id: str | None = None
    label: str | None = None
    capabilities: dict[str, bool] | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    index_mode: str | None = None  # off | session | library | selected


class MediaLanguageRequest(BaseModel):
    source_mode: str = "auto"
    source_language: str | None = None
    targets: list[str] = Field(default_factory=lambda: ["zh-Hans"])


class MediaPipelineRequest(BaseModel):
    audio_speech: bool = True
    subtitle_tracks: bool = False
    visual_text: bool = False


class CreateMediaSessionRequest(BaseModel):
    source: MediaSourceRequest = Field(default_factory=MediaSourceRequest)
    languages: MediaLanguageRequest = Field(default_factory=MediaLanguageRequest)
    pipelines: MediaPipelineRequest = Field(default_factory=MediaPipelineRequest)


class TemporalAnchorRequest(BaseModel):
    domain: str = "media"
    start_ms: int | None = None
    end_ms: int | None = None


class SpatialAnchorRequest(BaseModel):
    coordinate_space: str = "normalized"
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0


class TimelineCalibrationSampleRequest(BaseModel):
    source_domain: str = "capture"
    source_ms: float
    target_domain: str = "media"
    target_ms: float
    observed_wall_ms: float | None = None
    playback_rate: float | None = None
    discontinuity_hint: bool = False
    metadata: dict[str, Any] = Field(default_factory=dict)


def _validate_clock_domain(value: str) -> str:
    domain = str(value or "").strip()
    if not domain or len(domain) > 64:
        raise ValueError("clock domain must be 1..64 characters")
    allowed = set("abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_.:-")
    if any(char not in allowed for char in domain):
        raise ValueError("clock domain contains unsupported characters")
    return domain


class MediaTextIngestRequest(BaseModel):
    unit_id: str | None = None
    revision: int = 1
    stability: str = "final"
    text: str
    source_language: str | None = None
    language_probability: float | None = None
    language_mode: str = "single"
    modality: str = "subtitle"
    origin_kind: str = "subtitle_track"
    temporal: TemporalAnchorRequest | None = None
    spatial: SpatialAnchorRequest | None = None
    track_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)
    translate: bool = True
    active: bool = True


def get_manager(request: Request) -> LanguageSessionManager:
    return request.app.state.language_manager


def _model_validate(model, payload: dict):
    validator = getattr(model, "model_validate", None)
    if callable(validator):
        return validator(payload)
    return model.parse_obj(payload)


def _to_media_unit(payload: MediaTextIngestRequest) -> MediaTextUnit:
    text = str(payload.text or "").strip()
    if not text:
        raise ValueError("text must not be empty")
    if payload.stability not in {"partial", "final"}:
        raise ValueError("stability must be partial or final")
    if payload.language_mode not in {"single", "mixed", "uncertain", "overlap"}:
        raise ValueError("unsupported language_mode")
    if payload.modality not in {"audio", "subtitle", "visual", "text"}:
        raise ValueError("unsupported modality")
    if payload.origin_kind not in {
        "asr", "subtitle_track", "dom_subtitle", "ocr", "vlm", "manual", "unknown"
    }:
        raise ValueError("unsupported origin_kind")

    temporal = None
    if payload.temporal is not None:
        temporal = TemporalAnchor(
            domain=_validate_clock_domain(payload.temporal.domain),
            start_ms=payload.temporal.start_ms,
            end_ms=payload.temporal.end_ms,
        )

    spatial = None
    if payload.spatial is not None:
        spatial = SpatialAnchor(
            coordinate_space=payload.spatial.coordinate_space,
            x=payload.spatial.x,
            y=payload.spatial.y,
            width=payload.spatial.width,
            height=payload.spatial.height,
        )

    return MediaTextUnit(
        unit_id=payload.unit_id or uuid.uuid4().hex,
        revision=max(0, int(payload.revision)),
        stability=payload.stability,
        text=text,
        source_language=payload.source_language,
        language_probability=payload.language_probability,
        language_mode=payload.language_mode,
        modality=payload.modality,
        origin_kind=payload.origin_kind,
        temporal=temporal,
        spatial=spatial,
        track_id=payload.track_id,
        metadata=dict(payload.metadata),
    )


@router.get("/source-types")
async def media_source_types():
    return {"sources": [item.to_dict() for item in list_media_source_types()]}


@router.post("/sessions")
async def create_media_session(payload: CreateMediaSessionRequest, request: Request):
    if not (
        payload.pipelines.audio_speech
        or payload.pipelines.subtitle_tracks
        or payload.pipelines.visual_text
    ):
        raise HTTPException(
            status_code=422,
            detail="Enable at least one pipeline: audio_speech, subtitle_tracks, or visual_text.",
        )
    if not payload.languages.targets:
        raise HTTPException(status_code=422, detail="At least one target language is required")

    manager = get_manager(request)
    try:
        default_index_mode = (
            "library" if payload.source.kind in {"local_media", "mpv"}
            else "session" if payload.source.kind == "browser_tab"
            else "off"
        )
        session = await manager.create(
            playback_session_id=None,
            station_name=payload.source.label,
            source_kind=payload.source.kind,
            source_id=payload.source.id,
            source_label=payload.source.label,
            source_capabilities=(payload.source.capabilities or default_capabilities(payload.source.kind)),
            source_metadata=payload.source.metadata,
            corpus_index_mode=(payload.source.index_mode or default_index_mode),
            source_language_mode=payload.languages.source_mode,
            source_language=payload.languages.source_language,
            target_languages=tuple(payload.languages.targets),
            audio_speech_enabled=payload.pipelines.audio_speech,
            subtitle_text_enabled=payload.pipelines.subtitle_tracks,
            visual_text_enabled=payload.pipelines.visual_text,
            asr_initial_prompt=None,
            asr_hotwords=None,
        )
    except LanguageDependencyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc

    response = {
        "status": "running",
        "session_id": session.session_id,
        "source": session.source.to_dict(),
        "corpus": {
            "index_mode": session.corpus_index_mode,
            "search_url": "/api/v1/corpus/search",
            "media_url": "/api/v1/corpus/media",
            "promote_url": "/api/v1/corpus/promote",
        },
        "languages": {
            "source_mode": session.source_language_mode,
            "source_language": session.source_language,
            "targets": list(session.target_languages),
        },
        "pipelines": {
            "audio_speech": session.audio_speech_enabled,
            "subtitle_tracks": session.subtitle_text_enabled,
            "visual_text": session.visual_text_enabled,
        },
        "events_websocket_url": f"/api/v1/media/sessions/{session.session_id}/events",
        "text_ingest_url": f"/api/v1/media/sessions/{session.session_id}/ingest/text",
        "text_websocket_url": f"/api/v1/media/sessions/{session.session_id}/ingest/text/ws",
        "timeline_ingest_url": f"/api/v1/media/sessions/{session.session_id}/timeline/samples",
        "interpretation_config_url": f"/api/v1/interpretation/sessions/{session.session_id}",
        "interpretation_ack_url": f"/api/v1/interpretation/sessions/{session.session_id}/ack",
    }
    if session.audio_speech_enabled:
        response["audio_websocket_url"] = f"/api/v1/media/sessions/{session.session_id}/ingest/audio"
        response["audio_format"] = {
            "encoding": "pcm_s16le",
            "sample_rate": 16000,
            "channels": 1,
        }
    return response


@router.get("/sessions/{session_id}")
async def get_media_session(session_id: str, request: Request):
    session = await get_manager(request).get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Media session not found")
    return session.status()


@router.delete("/sessions/{session_id}")
async def delete_media_session(session_id: str, request: Request):
    await get_manager(request).close(session_id)
    return {"status": "closed"}


@router.post("/sessions/{session_id}/reset")
async def reset_media_session(session_id: str, request: Request):
    reason = request.query_params.get("reason") or "client_reset"
    reset = await get_manager(request).reset_timeline(session_id, reason)
    if not reset:
        raise HTTPException(status_code=404, detail="Media session not found")
    return {"status": "reset", "reason": reason}


@router.post("/sessions/{session_id}/timeline/samples")
async def media_timeline_sample(
    session_id: str,
    payload: TimelineCalibrationSampleRequest,
    request: Request,
):
    try:
        sample = TimelineSample(
            source_domain=_validate_clock_domain(payload.source_domain),
            source_ms=float(payload.source_ms),
            target_domain=_validate_clock_domain(payload.target_domain),
            target_ms=float(payload.target_ms),
            observed_wall_ms=(None if payload.observed_wall_ms is None else float(payload.observed_wall_ms)),
            playback_rate=(None if payload.playback_rate is None else float(payload.playback_rate)),
            discontinuity_hint=bool(payload.discontinuity_hint),
            metadata=dict(payload.metadata),
        )
    except (TypeError, ValueError) as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    if sample.source_domain == sample.target_domain:
        raise HTTPException(status_code=422, detail="source_domain and target_domain must differ")
    calibration = await get_manager(request).ingest_timeline_sample(session_id, sample)
    if calibration is None:
        raise HTTPException(status_code=404, detail="Media session not found")
    return {"status": "accepted", "calibration": calibration}


@router.post("/sessions/{session_id}/ingest/text")
async def media_text_ingest(
    session_id: str,
    payload: MediaTextIngestRequest,
    request: Request,
):
    manager = get_manager(request)
    try:
        unit = _to_media_unit(payload)
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    accepted = await manager.ingest_media_text(
        session_id,
        unit,
        translate=payload.translate,
        active=payload.active,
    )
    if not accepted:
        session = await manager.get(session_id)
        if session is None:
            raise HTTPException(status_code=404, detail="Media session not found")
        raise HTTPException(
            status_code=409,
            detail="Text unit was rejected by the current pipeline or revision state.",
        )
    stored = (await manager.get(session_id)).media_unit_store.get(unit.unit_id)
    return {"status": "accepted", "unit": stored.to_dict() if stored else unit.to_dict()}


@router.delete("/sessions/{session_id}/ingest/text/{unit_id}")
async def media_text_remove(session_id: str, unit_id: str, request: Request):
    removed = await get_manager(request).remove_media_text(session_id, unit_id)
    if not removed:
        raise HTTPException(status_code=404, detail="Media text unit not found")
    return {"status": "removed", "unit_id": unit_id}


@router.websocket("/sessions/{session_id}/ingest/audio")
async def media_audio_websocket(websocket: WebSocket, session_id: str):
    manager: LanguageSessionManager = websocket.app.state.language_manager
    session = await manager.get(session_id)
    if session is None or not session.audio_speech_enabled:
        await websocket.close(code=4404)
        return

    await websocket.accept()
    await websocket.send_json(
        {
            "type": "media.audio.ready",
            "sample_rate": 16000,
            "channels": 1,
            "encoding": "pcm_s16le",
        }
    )

    try:
        while True:
            message = await websocket.receive()
            if message.get("type") == "websocket.disconnect":
                break

            data = message.get("bytes")
            if data:
                accepted = await manager.feed_audio(session_id, data)
                if not accepted:
                    await websocket.send_json(
                        {"type": "media.audio.backpressure", "dropped": True, "dropped_bytes": len(data)}
                    )
                continue

            text = message.get("text")
            if text:
                try:
                    control = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if control.get("type") == "reset":
                    await manager.reset_timeline(
                        session_id,
                        str(control.get("reason") or "client_reset"),
                    )
                elif control.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass


@router.websocket("/sessions/{session_id}/ingest/text/ws")
async def media_text_websocket(websocket: WebSocket, session_id: str):
    manager: LanguageSessionManager = websocket.app.state.language_manager
    session = await manager.get(session_id)
    if session is None or not (session.subtitle_text_enabled or session.visual_text_enabled):
        await websocket.close(code=4404)
        return

    await websocket.accept()
    await websocket.send_json(
        {
            "type": "media.text.ready",
            "modalities": [
                item
                for item, enabled in (
                    ("subtitle", session.subtitle_text_enabled),
                    ("visual", session.visual_text_enabled),
                )
                if enabled
            ],
        }
    )
    try:
        while True:
            raw = await websocket.receive_text()
            try:
                message = json.loads(raw)
            except json.JSONDecodeError:
                await websocket.send_json({"type": "media.text.error", "detail": "invalid_json"})
                continue
            kind = message.get("type", "upsert")
            if kind == "ping":
                await websocket.send_json({"type": "pong"})
                continue
            if kind == "reset":
                await manager.reset_timeline(session_id, str(message.get("reason") or "text_reset"))
                continue
            if kind == "remove":
                unit_id = str(message.get("unit_id") or "")
                removed = await manager.remove_media_text(session_id, unit_id)
                await websocket.send_json({"type": "media.text.removed", "unit_id": unit_id, "removed": removed})
                continue
            if kind != "upsert":
                await websocket.send_json({"type": "media.text.error", "detail": "unsupported_message_type"})
                continue
            try:
                payload = _model_validate(MediaTextIngestRequest, message.get("unit") or message)
                unit = _to_media_unit(payload)
            except Exception as exc:
                await websocket.send_json({"type": "media.text.error", "detail": str(exc)})
                continue
            accepted = await manager.ingest_media_text(
                session_id,
                unit,
                translate=payload.translate,
                active=payload.active,
            )
            await websocket.send_json(
                {
                    "type": "media.text.ack",
                    "unit_id": unit.unit_id,
                    "revision": unit.revision,
                    "accepted": accepted,
                }
            )
    except WebSocketDisconnect:
        pass


@router.websocket("/sessions/{session_id}/events")
async def media_events_websocket(websocket: WebSocket, session_id: str):
    manager: LanguageSessionManager = websocket.app.state.language_manager
    session = await manager.get(session_id)
    if session is None:
        await websocket.close(code=4404)
        return

    await websocket.accept()
    queue = session.events.subscribe()
    try:
        await websocket.send_json(
            {
                "type": "media.ready",
                "session_id": session_id,
                "source": session.source.to_dict(),
                "languages": {
                    "source_mode": session.source_language_mode,
                    "source_language": session.source_language,
                    "targets": list(session.target_languages),
                },
                "pipelines": {
                    "audio_speech": session.audio_speech_enabled,
                    "subtitle_tracks": session.subtitle_text_enabled,
                    "visual_text": session.visual_text_enabled,
                },
                "translation": manager.translator.status(),
            }
        )
        await websocket.send_json(
            {
                "type": "media.snapshot",
                **session.media_snapshot(),
            }
        )
        # Compatibility snapshot/events let the current v0.1.x caption UI drive
        # a generic MediaSession while the frontend migrates to MediaTextUnit.
        await websocket.send_json(
            {
                "type": "caption.snapshot",
                **session.caption_snapshot(),
            }
        )
        while True:
            event = await queue.get()
            try:
                await websocket.send_json(event)
            finally:
                queue.task_done()
    except WebSocketDisconnect:
        pass
    finally:
        session.events.unsubscribe(queue)
