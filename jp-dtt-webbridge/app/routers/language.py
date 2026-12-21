from __future__ import annotations

import json

from fastapi import APIRouter, HTTPException, Request, WebSocket, WebSocketDisconnect
from pydantic import BaseModel

from app.language.asr import LanguageDependencyError
from app.language.session import LanguageSessionManager


router = APIRouter(prefix="/api/v1/language", tags=["language"])


class CreateLanguageSessionRequest(BaseModel):
    playback_session_id: str
    station_name: str = "media-session"


def get_manager(request: Request) -> LanguageSessionManager:
    return request.app.state.language_manager


@router.get("/status")
async def language_status(request: Request):
    manager = get_manager(request)
    return manager.runtime_status()


@router.post("/sessions")
async def create_language_session(
    payload: CreateLanguageSessionRequest,
    request: Request,
):
    playback = await request.app.state.playback_manager.get(
        payload.playback_session_id
    )
    if playback is None:
        raise HTTPException(status_code=404, detail="Playback session not found")

    manager = get_manager(request)
    try:
        session = await manager.create(
            playback_session_id=payload.playback_session_id,
            station_name=payload.station_name,
            source_kind="generic_media",
            source_id=payload.playback_session_id,
            source_label=payload.station_name,
            source_capabilities={"audio": True, "video": True, "timeline": True},
            asr_initial_prompt=None,
            asr_hotwords=None,
        )
    except LanguageDependencyError as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc

    return {
        "status": "running",
        "session_id": session.session_id,
        "audio_websocket_url": (
            f"/api/v1/language/sessions/{session.session_id}/audio"
        ),
        "events_websocket_url": (
            f"/api/v1/language/sessions/{session.session_id}/events"
        ),
        "audio_format": {
            "encoding": "pcm_s16le",
            "sample_rate": 16000,
            "channels": 1,
        },
    }


@router.get("/sessions/{session_id}")
async def get_language_session(session_id: str, request: Request):
    session = await get_manager(request).get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Language session not found")
    return session.status()


@router.delete("/sessions/{session_id}")
async def delete_language_session(session_id: str, request: Request):
    await get_manager(request).close(session_id)
    return {"status": "closed"}


@router.websocket("/sessions/{session_id}/audio")
async def language_audio_websocket(websocket: WebSocket, session_id: str):
    manager: LanguageSessionManager = websocket.app.state.language_manager
    session = await manager.get(session_id)
    if session is None:
        await websocket.close(code=4404)
        return

    await websocket.accept()
    await websocket.send_json(
        {
            "type": "audio.ready",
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
                        {"type": "audio.backpressure", "dropped": True}
                    )
                continue

            text = message.get("text")
            if text:
                try:
                    payload = json.loads(text)
                except json.JSONDecodeError:
                    continue
                if payload.get("type") == "reset":
                    await manager.reset_timeline(
                        session_id,
                        str(payload.get("reason") or "client_reset"),
                    )
                elif payload.get("type") == "ping":
                    await websocket.send_json({"type": "pong"})
    except WebSocketDisconnect:
        pass


@router.websocket("/sessions/{session_id}/events")
async def language_events_websocket(websocket: WebSocket, session_id: str):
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
                "type": "language.ready",
                "session_id": session_id,
                "translation": manager.translator.status(),
            }
        )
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
