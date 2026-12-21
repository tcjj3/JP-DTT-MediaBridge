from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.language.models import MediaTextUnit, TemporalAnchor, TranslationVariant
from app.language.session import LanguageSessionManager
from app.practice.models import OutputBinding
from app.practice.runner import PracticeRunner
from app.practice.store import PracticeStore


ROOT = Path(__file__).resolve().parents[1]


def _add_translation(unit: MediaTextUnit, language: str, text: str) -> None:
    unit.translations[language] = TranslationVariant(
        target_language=language,
        text=text,
        backend="test",
        route=(unit.source_language or "und", language),
    )


def test_runner_language_slots_are_independent_and_not_bound_to_session_target(tmp_path):
    async def run():
        manager = LanguageSessionManager(Settings())
        store = PracticeStore(tmp_path / "practice.json")
        runner = PracticeRunner(store)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_label="lesson.mp4",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            unit = MediaTextUnit(
                unit_id="sub-1",
                revision=1,
                stability="final",
                text="It is colder than I expected today.",
                source_language="en",
                language_probability=1.0,
                modality="subtitle",
                origin_kind="subtitle_track",
                temporal=TemporalAnchor("media", 1000, 3000),
            )
            _add_translation(unit, "ja", "今日は思ったより寒いですね。")
            _add_translation(unit, "zh-Hans", "今天比想象中冷。")
            session.remember_media_unit(unit, active=True)
            item = await store.create_from_session(session, unit_id=unit.unit_id)

            practice_run = await runner.create_run(
                item.practice_id,
                recipe_id="multilingual_triangle",
                language_slots={
                    "prompt": "ja",
                    "answer": "en",
                    "calibration": "zh-Hans",
                },
            )
            assert practice_run is not None
            bindings = {entry["channel"]: entry for entry in practice_run.resolved_bindings}
            assert bindings["prompt"]["language"] == "ja"
            assert bindings["prompt"]["view"]["text"] == "今日は思ったより寒いですね。"
            assert bindings["answer"]["language"] == "en"
            assert bindings["answer"]["view"]["text"] == unit.text
            assert bindings["calibration"]["language"] == "zh-Hans"
            assert bindings["calibration"]["view"]["text"] == "今天比想象中冷。"
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_runner_can_resolve_future_speech_renderer_without_locking_language(tmp_path):
    async def run():
        manager = LanguageSessionManager(Settings())
        store = PracticeStore(tmp_path / "practice.json")
        runner = PracticeRunner(store)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_label="lesson.mp4",
                source_language_mode="fixed",
                source_language="en",
                target_languages=("ja",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            unit = MediaTextUnit(
                unit_id="sub-speech",
                revision=1,
                stability="final",
                text="Good morning.",
                source_language="en",
                language_probability=1.0,
                modality="subtitle",
                origin_kind="subtitle_track",
            )
            _add_translation(unit, "ja", "おはようございます。")
            session.remember_media_unit(unit, active=True)
            item = await store.create_from_session(session, unit_id=unit.unit_id)

            practice_run = await runner.create_run(
                item.practice_id,
                recipe_id="reverse_reconstruction",
                language_slots={"prompt": "ja"},
                renderer_overrides={"prompt": "speech"},
            )
            prompt = next(entry for entry in practice_run.resolved_bindings if entry["channel"] == "prompt")
            assert prompt["renderer"] == "speech"
            assert prompt["language"] == "ja"
            assert prompt["view"]["text"] == "おはようございます。"
            assert prompt["available"] is True
            assert prompt["reason"] is None
            assert prompt["speech"]["endpoint"] == "/api/v1/speech/synthesize"
            assert prompt["speech"]["client_fallback"] == "browser-speech-synthesis"
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_runner_reveal_and_complete_records_recipe_slots_without_mutating_evidence(tmp_path):
    async def run():
        manager = LanguageSessionManager(Settings())
        store = PracticeStore(tmp_path / "practice.json")
        runner = PracticeRunner(store)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_label="lesson.mp4",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            unit = MediaTextUnit(
                unit_id="sub-2",
                revision=1,
                stability="final",
                text="分かりました。",
                source_language="ja",
                language_probability=1.0,
                modality="subtitle",
                origin_kind="subtitle_track",
            )
            _add_translation(unit, "zh-Hans", "明白了。")
            session.remember_media_unit(unit, active=True)
            item = await store.create_from_session(session, unit_id=unit.unit_id)
            original_evidence = item.evidence_units

            practice_run = await runner.create_run(
                item.practice_id,
                recipe_id="reverse_reconstruction",
                language_slots={"prompt": "zh-Hans", "calibration": "zh-Hans"},
            )
            assert practice_run is not None
            assert practice_run.revealed_channels == set()
            revealed = await runner.reveal(practice_run.run_id, "source_answer")
            assert revealed is not None
            assert "source_answer" in revealed.revealed_channels

            completed = await runner.complete(
                practice_run.run_id,
                score=0.5,
                outcome="partial",
                response_text="わかる",
            )
            assert completed is not None
            _, progress = completed
            assert progress.by_mode["reverse_reconstruction"]["last_score"] == 0.5
            last = progress.history[-1]
            assert last["metadata"]["language_slots"]["prompt"] == "zh-Hans"
            assert "source_answer" in last["metadata"]["revealed_channels"]
            stored = await store.get_item(item.practice_id)
            assert tuple(stored["evidence_units"]) == original_evidence
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_custom_bindings_keep_recipe_engine_open_ended(tmp_path):
    async def run():
        manager = LanguageSessionManager(Settings())
        store = PracticeStore(tmp_path / "practice.json")
        runner = PracticeRunner(store)
        try:
            session = await manager.create(
                source_kind="visual_external",
                source_label="frame",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("en",),
                audio_speech_enabled=False,
                subtitle_text_enabled=False,
                visual_text_enabled=True,
            )
            unit = MediaTextUnit(
                unit_id="ocr-1",
                revision=1,
                stability="final",
                text="東京駅",
                source_language="ja",
                language_probability=1.0,
                modality="visual",
                origin_kind="ocr",
            )
            _add_translation(unit, "en", "Tokyo Station")
            session.remember_media_unit(unit, active=True)
            item = await store.create_from_session(session, unit_id=unit.unit_id)
            custom = (
                OutputBinding("text", "en", "always", "prompt"),
                OutputBinding("text", "$source", "peek", "answer"),
            )
            practice_run = await runner.create_run(
                item.practice_id,
                recipe_id="my_visual_recipe",
                custom_bindings=custom,
            )
            assert practice_run is not None
            assert practice_run.recipe_id == "my_visual_recipe"
            assert practice_run.metadata["custom"] is True
            assert practice_run.resolved_bindings[0]["view"]["text"] == "Tokyo Station"
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_practice_ui_contains_runner_recipe_language_slots_and_attempt_controls():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    router = (ROOT / "app" / "routers" / "practice.py").read_text(encoding="utf-8")
    assert 'id="practice-runner"' in html
    assert 'id="practice-prompt-language"' in html
    assert 'id="practice-answer-language"' in html
    assert 'id="practice-calibration-language"' in html
    assert 'data-practice-score="0.5"' in html
    assert '/api/v1/practice/recipes' in js
    assert '/runs`' in js or '/runs"' in js
    assert 'renderer_overrides' in router
    assert '$slot:prompt' in router
