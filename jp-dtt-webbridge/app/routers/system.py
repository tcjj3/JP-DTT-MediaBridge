from __future__ import annotations

from fastapi import APIRouter, Request

from app.config import settings
from app.capabilities import current_capabilities


router = APIRouter(tags=["system"])


@router.get("/api/v1/health")
async def health(request: Request):
    playback_sessions = await request.app.state.playback_manager.list_status()
    language_sessions = await request.app.state.language_manager.list_status()
    language_runtime = request.app.state.language_manager.runtime_status()
    return {
        "status": "ok",
        "app": settings.app_name,
        "version": settings.version,
        "port": settings.port,
        "active_playback_sessions": len(playback_sessions),
        "active_language_sessions": len(language_sessions),
        "timeshift": {
            "mode": "browser_memory_buffer",
            "application_time_limit": None,
            "retention_authority": "browser_mse_memory_and_network",
        },
        "language_assistance": {
            "enabled": language_runtime["enabled"],
            "asr_available": language_runtime["asr"]["available"],
            "asr_model": language_runtime["asr"]["model"],
            "translation_backends": language_runtime["translation"]["configured"],
        },
    }


@router.get("/api/v1/system/capabilities")
async def capabilities(request: Request):
    return current_capabilities(request.app)
