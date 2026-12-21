from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Protocol

import httpx


@dataclass(frozen=True)
class SpeechSynthesisRequest:
    text: str
    language: str
    voice: str | None = None
    speed: float = 1.0
    response_format: str = "mp3"
    metadata: dict[str, Any] | None = None


@dataclass(frozen=True)
class SpeechSynthesisResult:
    audio: bytes
    media_type: str
    provider_id: str
    model_id: str | None = None
    voice: str | None = None
    metadata: dict[str, Any] | None = None


class SpeechProvider(Protocol):
    provider_id: str

    def capability(self) -> dict[str, Any]: ...
    async def synthesize(self, request: SpeechSynthesisRequest) -> SpeechSynthesisResult: ...
    async def aclose(self) -> None: ...


_FORMAT_MEDIA_TYPES = {
    "mp3": "audio/mpeg",
    "wav": "audio/wav",
    "opus": "audio/ogg",
    "aac": "audio/aac",
    "flac": "audio/flac",
    "pcm": "application/octet-stream",
}


class OpenAICompatibleSpeechProvider:
    """OpenAI-compatible POST /audio/speech provider.

    This adapter intentionally depends only on the widely implemented HTTP
    contract. It can point at a local or remote compatible service; MediaBridge
    does not assume a particular TTS model family.
    """

    provider_id = "openai-compatible"

    def __init__(
        self,
        *,
        base_url: str,
        model: str,
        api_key: str | None = None,
        default_voice: str = "alloy",
        timeout_seconds: float = 60.0,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.model = model
        self.api_key = api_key
        self.default_voice = default_voice
        self.client = httpx.AsyncClient(timeout=timeout_seconds)

    def capability(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "model": self.model,
            "server_side": True,
            "streaming": False,
            "languages": "provider-defined",
            "voices": "provider-defined",
            "formats": sorted(_FORMAT_MEDIA_TYPES),
        }

    async def synthesize(self, request: SpeechSynthesisRequest) -> SpeechSynthesisResult:
        text = str(request.text or "").strip()
        if not text:
            raise ValueError("speech text must not be empty")
        voice = str(request.voice or self.default_voice or "alloy")
        fmt = str(request.response_format or "mp3").lower()
        payload: dict[str, Any] = {
            "model": self.model,
            "input": text,
            "voice": voice,
            "response_format": fmt,
            "speed": max(0.25, min(4.0, float(request.speed or 1.0))),
        }
        # Language is deliberately sent only as optional metadata-compatible
        # extension. Strict OpenAI-compatible servers may ignore unknown fields,
        # so don't require it in the wire contract.
        headers = {"Accept": _FORMAT_MEDIA_TYPES.get(fmt, "application/octet-stream")}
        if self.api_key:
            headers["Authorization"] = f"Bearer {self.api_key}"
        response = await self.client.post(f"{self.base_url}/audio/speech", json=payload, headers=headers)
        response.raise_for_status()
        media_type = (response.headers.get("content-type") or _FORMAT_MEDIA_TYPES.get(fmt) or "application/octet-stream").split(";", 1)[0]
        return SpeechSynthesisResult(
            audio=response.content,
            media_type=media_type,
            provider_id=self.provider_id,
            model_id=self.model,
            voice=voice,
            metadata={"language": request.language, "format": fmt},
        )

    async def aclose(self) -> None:
        await self.client.aclose()
