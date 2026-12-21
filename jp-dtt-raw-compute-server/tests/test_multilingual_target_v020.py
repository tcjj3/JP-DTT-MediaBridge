from __future__ import annotations

import worker


def test_prompt_respects_non_chinese_target_language():
    prompt = worker.TranslatorBackend.prompt(
        {
            "text": "Hello world",
            "source_language": "en",
            "target_language": "ja",
            "language_mode": "single",
        },
        "abc123",
    )
    assert "target language: Japanese (ja)" in prompt
    assert "简体中文" not in prompt


def test_same_language_identity_is_target_aware():
    backend = worker.TranslatorBackend()
    result = backend.translate(
        {
            "text": "Hello",
            "source_language": "en",
            "target_language": "en",
        }
    )
    assert result is not None
    assert result["backend"] == "identity_same_language"
    assert result["route"] == ["en", "en"]


def test_translation_route_uses_requested_target_with_legacy_internal_signature():
    backend = worker.TranslatorBackend()
    backend.backend = "cli_persistent"
    backend.ensure_loaded = lambda: None
    backend._persistent_translate = lambda prompt, *, request_id, source_text, source_language: "こんにちは"

    result = backend.translate(
        {
            "text": "Hello",
            "source_language": "en",
            "target_language": "ja",
            "language_mode": "single",
        }
    )
    assert result is not None
    assert result["route"] == ["en", "ja"]
    assert result["text"] == "こんにちは"
