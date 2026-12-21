from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from app.language.models import CaptionCue
from app.language.session import LanguageSession


ROOT = Path(__file__).resolve().parents[1]


def cue(index: int, *, stability="final") -> CaptionCue:
    return CaptionCue(
        cue_id=f"cue-{index}",
        revision=index,
        stability=stability,
        original_text=f"original-{index}",
        source_language="ja",
        language_probability=0.99,
        language_mode="single",
        start_audio_ms=index * 1000,
        end_audio_ms=index * 1000 + 800,
    )


def make_session() -> LanguageSession:
    return LanguageSession(
        session_id="language-session",
        playback_session_id="playback-session",
        station_name="sample-media",
        settings=SimpleNamespace(),
        asr=None,
        translator=None,
    )


def test_default_transport_is_raw_http_and_shared_folder_is_fallback_only():
    config = (ROOT / "app" / "config.py").read_text(encoding="utf-8")
    env = (ROOT / ".env.example").read_text(encoding="utf-8")
    assert 'JP_DTT_COMPUTE_TRANSPORT", "http"' in config
    assert '"http://127.0.0.1:5233"' in config
    assert "JP_DTT_COMPUTE_TRANSPORT=http" in env
    assert "JP_DTT_COMPUTE_HTTP_FALLBACK_SHARED_FOLDER=false" in env
    assert "JP_DTT_COMPUTE_BRIDGE_ENABLED=false" in env


def test_subtitle_checkbox_hides_ui_without_stopping_language_session():
    script = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    toggle = script.split(
        'languageEnabled.addEventListener("change", async () => {', 1
    )[1].split('captionModeSelect.addEventListener("change"', 1)[0]
    assert "stopLanguageSession()" not in toggle
    assert "captionOverlay.hidden = true" in toggle
    assert "音频捕获、ASR 与翻译继续运行" in toggle
    start = script.split("async function startLanguageSession()", 1)[1].split(
        "function sendLanguageReset", 1
    )[0]
    assert "!languageEnabled.checked" not in start
    assert "caption.snapshot" in script
    assert "showCurrentCaptionImmediately" in script


def test_caption_ring_buffer_keeps_last_300_and_active_cue():
    session = make_session()
    for index in range(305):
        session.remember_cue(cue(index))
    snapshot = session.caption_snapshot()
    assert len(snapshot["final_cues"]) == 300
    assert snapshot["final_cues"][0]["cue_id"] == "cue-5"
    assert snapshot["active_cue"]["cue_id"] == "cue-304"


def test_translation_is_attached_only_to_matching_cue_revision():
    session = make_session()
    session.remember_cue(cue(1))
    session.remember_translation(
        "cue-1", 1, text="正确译文", backend="test", route=("ja", "zh-Hans")
    )
    session.remember_translation(
        "cue-1", 999, text="错误 revision", backend="test", route=("ja", "zh-Hans")
    )
    snapshot = session.caption_snapshot()
    assert snapshot["active_cue"]["translated_text"] == "正确译文"


def test_new_partial_replaces_old_active_partial_without_leaking_memory():
    session = make_session()
    session.remember_cue(cue(1, stability="partial"))
    session.remember_cue(cue(2, stability="partial"))
    assert "cue-1" not in session.cue_store
    assert session.active_cue_id == "cue-2"


def test_translation_cache_key_isolated_by_client_and_session():
    from app.language.models import TranslationRequest
    from app.language.translation import AdaptiveTranslator

    common = dict(
        text="同じ字幕",
        source_language="ja",
        station_name="station",
    )
    first = TranslationRequest(
        **common, client_id="client-a", session_id="session-a"
    )
    second = TranslationRequest(
        **common, client_id="client-b", session_id="session-b"
    )
    assert AdaptiveTranslator._cache_key(first) != AdaptiveTranslator._cache_key(second)
