from __future__ import annotations

import asyncio
from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any

from app.speech.providers import OpenAICompatibleSpeechProvider, SpeechProvider, SpeechSynthesisRequest, SpeechSynthesisResult


@dataclass(frozen=True)
class CachedSpeechAsset:
    path: Path
    media_type: str
    provider_id: str
    model_id: str | None
    voice: str | None
    cache_key: str


class SpeechService:
    """Renderer-neutral text-to-speech service with provider/cache isolation."""

    def __init__(self, *, providers: list[SpeechProvider] | None = None, cache_dir: str | Path) -> None:
        self.providers = {provider.provider_id: provider for provider in (providers or [])}
        self.cache_dir = Path(cache_dir)
        self.cache_dir.mkdir(parents=True, exist_ok=True)
        self._lock = asyncio.Lock()

    def capabilities(self) -> dict[str, Any]:
        providers = [provider.capability() for provider in self.providers.values()]
        return {
            "server_speech_available": bool(providers),
            "providers": providers,
            "client_providers": [
                {
                    "provider_id": "browser-speech-synthesis",
                    "server_side": False,
                    "streaming": False,
                    "languages": "browser-defined",
                    "voices": "browser-defined",
                }
            ],
            "renderer_contract": "LanguageView -> SpeechRenderer -> provider",
        }

    def _provider(self, provider_id: str | None = None) -> SpeechProvider | None:
        if provider_id:
            return self.providers.get(provider_id)
        return next(iter(self.providers.values()), None)

    @staticmethod
    def _cache_key(provider: SpeechProvider, request: SpeechSynthesisRequest) -> str:
        payload = {
            "provider": provider.provider_id,
            "capability": provider.capability(),
            "text": request.text,
            "language": request.language,
            "voice": request.voice,
            "speed": round(float(request.speed or 1.0), 4),
            "response_format": request.response_format,
        }
        raw = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
        return hashlib.sha256(raw).hexdigest()

    @staticmethod
    def _extension(media_type: str, response_format: str) -> str:
        by_type = {
            "audio/mpeg": ".mp3",
            "audio/wav": ".wav",
            "audio/ogg": ".ogg",
            "audio/aac": ".aac",
            "audio/flac": ".flac",
        }
        return by_type.get(media_type) or f".{response_format or 'bin'}"

    async def synthesize_to_cache(
        self,
        request: SpeechSynthesisRequest,
        *,
        provider_id: str | None = None,
    ) -> CachedSpeechAsset:
        provider = self._provider(provider_id)
        if provider is None:
            raise RuntimeError("server speech provider is not configured")
        cache_key = self._cache_key(provider, request)
        meta_path = self.cache_dir / f"{cache_key}.json"
        async with self._lock:
            if meta_path.exists():
                try:
                    meta = json.loads(meta_path.read_text("utf-8"))
                    path = self.cache_dir / str(meta["filename"])
                    if path.exists():
                        return CachedSpeechAsset(
                            path=path,
                            media_type=str(meta["media_type"]),
                            provider_id=str(meta["provider_id"]),
                            model_id=meta.get("model_id"),
                            voice=meta.get("voice"),
                            cache_key=cache_key,
                        )
                except Exception:
                    pass
            result: SpeechSynthesisResult = await provider.synthesize(request)
            ext = self._extension(result.media_type, request.response_format)
            path = self.cache_dir / f"{cache_key}{ext}"
            path.write_bytes(result.audio)
            meta = {
                "filename": path.name,
                "media_type": result.media_type,
                "provider_id": result.provider_id,
                "model_id": result.model_id,
                "voice": result.voice,
            }
            meta_path.write_text(json.dumps(meta, ensure_ascii=False, indent=2), "utf-8")
            return CachedSpeechAsset(
                path=path,
                media_type=result.media_type,
                provider_id=result.provider_id,
                model_id=result.model_id,
                voice=result.voice,
                cache_key=cache_key,
            )

    async def aclose(self) -> None:
        for provider in self.providers.values():
            try:
                await provider.aclose()
            except Exception:
                pass


def build_speech_service(settings) -> SpeechService:
    providers: list[SpeechProvider] = []
    provider_mode = str(getattr(settings, "speech_provider", "auto") or "auto").strip().lower()
    base_url = getattr(settings, "speech_remote_base_url", None)
    model = getattr(settings, "speech_remote_model", None)
    if provider_mode in {"auto", "openai-compatible", "remote"} and base_url and model:
        providers.append(
            OpenAICompatibleSpeechProvider(
                base_url=base_url,
                model=model,
                api_key=getattr(settings, "speech_remote_api_key", None),
                default_voice=getattr(settings, "speech_default_voice", "alloy"),
                timeout_seconds=float(getattr(settings, "speech_timeout_seconds", 60.0)),
            )
        )
    return SpeechService(providers=providers, cache_dir=getattr(settings, "speech_cache_dir"))
