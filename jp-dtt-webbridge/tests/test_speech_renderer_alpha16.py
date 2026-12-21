from __future__ import annotations

import asyncio
from pathlib import Path

import httpx

from app.practice.models import OutputBinding
from app.practice.runner import PracticeRunner
from app.speech.providers import OpenAICompatibleSpeechProvider, SpeechSynthesisRequest, SpeechSynthesisResult
from app.speech.service import SpeechService


class FakeProvider:
    provider_id = "fake-tts"

    def __init__(self):
        self.calls = 0

    def capability(self):
        return {
            "provider_id": self.provider_id,
            "model": "fake-v1",
            "server_side": True,
            "streaming": False,
        }

    async def synthesize(self, request: SpeechSynthesisRequest):
        self.calls += 1
        return SpeechSynthesisResult(
            audio=(f"WAV:{request.language}:{request.text}").encode("utf-8"),
            media_type="audio/wav",
            provider_id=self.provider_id,
            model_id="fake-v1",
            voice=request.voice or "test",
        )

    async def aclose(self):
        return None


def test_speech_service_caches_same_language_view_render(tmp_path):
    async def run():
        provider = FakeProvider()
        service = SpeechService(providers=[provider], cache_dir=tmp_path / "speech")
        request = SpeechSynthesisRequest(text="おはようございます。", language="ja", voice="ja-test", response_format="wav")
        first = await service.synthesize_to_cache(request)
        second = await service.synthesize_to_cache(request)
        assert provider.calls == 1
        assert first.cache_key == second.cache_key
        assert first.path == second.path
        assert first.path.read_bytes().startswith(b"WAV:ja:")
        await service.aclose()

    asyncio.run(run())


def test_speech_cache_key_keeps_language_voice_and_speed_independent(tmp_path):
    async def run():
        provider = FakeProvider()
        service = SpeechService(providers=[provider], cache_dir=tmp_path / "speech")
        a = await service.synthesize_to_cache(SpeechSynthesisRequest(text="same", language="ja", voice="A", speed=1.0, response_format="wav"))
        b = await service.synthesize_to_cache(SpeechSynthesisRequest(text="same", language="zh-Hans", voice="A", speed=1.0, response_format="wav"))
        c = await service.synthesize_to_cache(SpeechSynthesisRequest(text="same", language="ja", voice="B", speed=1.0, response_format="wav"))
        d = await service.synthesize_to_cache(SpeechSynthesisRequest(text="same", language="ja", voice="A", speed=0.8, response_format="wav"))
        assert len({a.cache_key, b.cache_key, c.cache_key, d.cache_key}) == 4
        assert provider.calls == 4
        await service.aclose()

    asyncio.run(run())


def test_openai_compatible_provider_posts_audio_speech_contract():
    async def run():
        seen = {}

        async def handler(request: httpx.Request):
            seen["url"] = str(request.url)
            seen["json"] = __import__("json").loads(request.content.decode("utf-8"))
            seen["authorization"] = request.headers.get("authorization")
            return httpx.Response(200, content=b"fake-mp3", headers={"content-type": "audio/mpeg"})

        provider = OpenAICompatibleSpeechProvider(
            base_url="http://tts.local/v1",
            model="tts-model",
            api_key="secret",
            default_voice="voice-a",
        )
        await provider.client.aclose()
        provider.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        result = await provider.synthesize(SpeechSynthesisRequest(text="hello", language="en", speed=1.2, response_format="mp3"))
        assert seen["url"] == "http://tts.local/v1/audio/speech"
        assert seen["json"]["model"] == "tts-model"
        assert seen["json"]["input"] == "hello"
        assert seen["json"]["voice"] == "voice-a"
        assert seen["json"]["speed"] == 1.2
        assert seen["authorization"] == "Bearer secret"
        assert result.audio == b"fake-mp3"
        assert result.media_type == "audio/mpeg"
        await provider.aclose()

    asyncio.run(run())


def test_runner_speech_binding_is_language_view_driven():
    item = {
        "preferred_unit_id": "u1",
        "evidence_units": [{"unit_id": "u1", "source_language": "en"}],
        "language_views": [
            {"view_id": "source:en", "language": "en", "text": "Good morning.", "provenance": "source"},
            {"view_id": "translation:ja", "language": "ja", "text": "おはようございます。", "provenance": "translation", "degraded": False},
            {"view_id": "translation:zh-Hans", "language": "zh-Hans", "text": "早上好。", "provenance": "translation", "degraded": False},
        ],
        "assets": [],
    }
    ja = PracticeRunner._resolve_binding(
        item=item,
        binding=OutputBinding("speech", "$slot:prompt", "always", "prompt"),
        source_language="en",
        slots={"prompt": "ja"},
        renderer_overrides={},
    )
    zh = PracticeRunner._resolve_binding(
        item=item,
        binding=OutputBinding("speech", "$slot:prompt", "always", "prompt"),
        source_language="en",
        slots={"prompt": "zh-Hans"},
        renderer_overrides={},
    )
    assert ja["available"] is True and ja["language"] == "ja" and ja["view"]["text"].startswith("おはよう")
    assert zh["available"] is True and zh["language"] == "zh-Hans" and zh["view"]["text"] == "早上好。"


def test_web_ui_exposes_independent_speech_renderers():
    html = Path("app/static/index.html").read_text("utf-8")
    js = Path("app/static/app.js").read_text("utf-8")
    assert 'id="practice-prompt-renderer"' in html
    assert 'id="practice-answer-renderer"' in html
    assert 'id="practice-calibration-renderer"' in html
    assert 'value="speech"' in html
    assert 'fetch("/api/v1/speech/synthesize"' in js
    assert "speechSynthesis" in js
    assert "renderer_overrides" in js


def test_speech_router_serves_cached_audio_from_provider(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers.speech import router as speech_router

    provider = FakeProvider()
    service = SpeechService(providers=[provider], cache_dir=tmp_path / "speech")
    app = FastAPI()
    app.state.speech_service = service
    app.include_router(speech_router)
    with TestClient(app) as client:
        caps = client.get("/api/v1/speech/capabilities")
        assert caps.status_code == 200
        assert caps.json()["server_speech_available"] is True
        first = client.post("/api/v1/speech/synthesize", json={"text": "早上好。", "language": "zh-Hans", "response_format": "wav"})
        second = client.post("/api/v1/speech/synthesize", json={"text": "早上好。", "language": "zh-Hans", "response_format": "wav"})
        assert first.status_code == 200
        assert first.content.startswith(b"WAV:zh-Hans:")
        assert first.headers["x-jp-dtt-speech-provider"] == "fake-tts"
        assert second.status_code == 200
        assert provider.calls == 1


def test_speech_router_reports_no_server_provider_but_client_fallback(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from app.routers.speech import router as speech_router

    service = SpeechService(providers=[], cache_dir=tmp_path / "speech")
    app = FastAPI()
    app.state.speech_service = service
    app.include_router(speech_router)
    with TestClient(app) as client:
        caps = client.get("/api/v1/speech/capabilities").json()
        assert caps["server_speech_available"] is False
        assert caps["client_providers"][0]["provider_id"] == "browser-speech-synthesis"
        response = client.post("/api/v1/speech/synthesize", json={"text": "hello", "language": "en"})
        assert response.status_code == 503
