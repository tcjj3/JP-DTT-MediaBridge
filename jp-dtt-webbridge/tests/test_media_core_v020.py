from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.language.models import CaptionCue, TranslationResult
from app.language.session import LanguageSessionManager
from app.language.translation import OpenAICompatibleTranslator


ROOT = Path(__file__).resolve().parents[1]


def test_generic_media_session_is_not_bound_to_n24_or_japanese():
    async def run():
        manager = LanguageSessionManager(Settings())
        try:
            session = await manager.create(
                source_kind="local_media",
                source_label="lesson.mp4",
                source_capabilities={"audio": True, "video": True, "timeline": True},
                source_language_mode="auto",
                target_languages=("zh-Hans", "en"),
            )
            assert session.playback_session_id is None
            assert session.source.kind == "local_media"
            assert session.source.label == "lesson.mp4"
            assert session.source_language_mode == "auto"
            assert session.source_language is None
            assert session.rolling_language is None
            assert session.target_languages == ("zh-Hans", "en")
            assert session.asr_initial_prompt == ""
            assert session.asr_hotwords == ""
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_caption_compatibility_adapter_produces_media_text_unit_with_multi_translation():
    cue = CaptionCue(
        cue_id="cue-1",
        revision=2,
        stability="final",
        original_text="こんにちは",
        source_language="ja",
        language_probability=0.99,
        language_mode="single",
        start_audio_ms=1000,
        end_audio_ms=1800,
    )
    unit = cue.to_media_text_unit()
    assert unit.modality == "audio"
    assert unit.origin_kind == "asr"
    assert unit.temporal is not None
    assert unit.temporal.domain == "capture"

    unit.remember_translation(
        TranslationResult("你好", "test", ("ja", "zh-Hans")), "zh-Hans"
    )
    unit.remember_translation(
        TranslationResult("Hello", "test", ("ja", "en")), "en"
    )
    payload = unit.to_dict()
    assert payload["translations"]["zh-Hans"]["text"] == "你好"
    assert payload["translations"]["en"]["text"] == "Hello"


def test_translation_prompt_uses_requested_target_language_not_fixed_chinese():
    from app.language.models import TranslationRequest

    prompt = OpenAICompatibleTranslator._prompt(
        TranslationRequest(
            text="Hello",
            source_language="en",
            target_language="ja",
        )
    )
    assert "Target language: Japanese (ja)" in prompt
    assert "简体中文" not in prompt


def test_frontend_exposes_local_media_and_independent_caption_visibility():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="local-file"' in html
    assert 'id="source-language"' in html
    assert 'id="target-language"' in html
    assert 'id="original-visibility"' in html
    assert 'id="translation-visibility"' in html
    assert 'value="peek"' in html
    assert 'languageSessionApiBase = "/api/v1/media"' in js


def test_public_asr_profile_is_source_neutral():
    config = (ROOT / "app" / "config.py").read_text(encoding="utf-8")
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert 'asr_initial_prompt: str = os.getenv("JP_DTT_ASR_INITIAL_PROMPT", "")' in config
    assert "JP_DTT_ASR_INITIAL_PROMPT=" in env


def test_media_source_registry_is_open_and_browser_tab_is_registered():
    from app.media_sources import default_capabilities, get_media_source_type, list_media_source_types

    kinds = {item.kind for item in list_media_source_types()}
    assert {"local_media", "browser_tab", "external_audio", "system_audio"} <= kinds
    browser = get_media_source_type("browser_tab")
    assert browser is not None
    assert browser.capabilities["audio"] is True
    assert browser.capabilities["visual_frames"] is True
    assert default_capabilities("future_custom_source") == {"audio": True}


def test_media_router_exposes_source_types_and_uses_registry_defaults():
    router = (ROOT / "app" / "routers" / "media.py").read_text(encoding="utf-8")
    assert '@router.get("/source-types")' in router
    assert "default_capabilities(payload.source.kind)" in router


def test_browser_extension_uses_mv3_offscreen_tab_capture_and_media_text_events():
    import json

    extension = ROOT.parent / "browser-extension"
    manifest = json.loads((extension / "manifest.json").read_text(encoding="utf-8"))
    worker = (extension / "service-worker.js").read_text(encoding="utf-8")
    offscreen = (extension / "offscreen.js").read_text(encoding="utf-8")
    overlay = (extension / "content-overlay.js").read_text(encoding="utf-8")
    worklet = (extension / "pcm-worklet.js").read_text(encoding="utf-8")

    assert manifest["manifest_version"] == 3
    assert int(manifest["minimum_chrome_version"]) >= 116
    assert "tabCapture" in manifest["permissions"]
    assert "offscreen" in manifest["permissions"]
    assert "optional_host_permissions" in manifest
    assert "chrome.tabCapture.getMediaStreamId" in worker
    assert 'reasons: ["USER_MEDIA"]' in worker
    assert 'kind: "browser_tab"' in offscreen
    assert 'source.connect(originalGain)' in offscreen
    assert 'originalGain.connect(audioContext.destination)' in offscreen
    assert 'payload.type === "media.text.upsert"' in offscreen
    assert 'event.type === "media.text.upsert"' in overlay
    assert 'registerProcessor("mediabridge-pcm"' in worklet
