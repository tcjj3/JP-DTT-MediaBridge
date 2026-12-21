from __future__ import annotations

import asyncio
import json
import wave
from pathlib import Path

from app.config import Settings
from app.language.models import MediaTextUnit, SpatialAnchor, TemporalAnchor, TranslationResult
from app.language.session import LanguageSessionManager
from app.practice.store import PracticeStore


ROOT = Path(__file__).resolve().parents[1]


def test_practice_library_accepts_subtitle_and_visual_evidence_and_language_views(tmp_path):
    async def run():
        manager = LanguageSessionManager(Settings())
        store = PracticeStore(tmp_path / "practice.json")
        try:
            session = await manager.create(
                source_kind="local_media",
                source_label="lesson.mkv",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans", "en"),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=True,
            )
            subtitle = MediaTextUnit(
                unit_id="sub-1",
                revision=1,
                stability="final",
                text="明日は東京へ行きます",
                source_language="ja",
                language_probability=1.0,
                modality="subtitle",
                origin_kind="subtitle_track",
                temporal=TemporalAnchor("media", 1000, 3000),
                track_id="jpn",
            )
            subtitle.remember_translation(
                TranslationResult("明天去东京", "test", ("ja", "zh-Hans")), "zh-Hans"
            )
            visual = MediaTextUnit(
                unit_id="ocr-1",
                revision=1,
                stability="final",
                text="東京駅",
                source_language="ja",
                language_probability=0.99,
                modality="visual",
                origin_kind="ocr",
                temporal=TemporalAnchor("media", 1200, 5000),
                spatial=SpatialAnchor("viewport_normalized", 0.7, 0.1, 0.2, 0.08),
            )
            visual.remember_translation(
                TranslationResult("东京站", "test", ("ja", "zh-Hans")), "zh-Hans"
            )
            assert await manager.ingest_media_text(session.session_id, subtitle, translate=False)
            assert await manager.ingest_media_text(session.session_id, visual, translate=False)

            item = await store.create_from_session(session, unit_id="ocr-1", context_before=1)
            payload = item.to_dict()
            assert payload["evidence_units"][0]["origin_kind"] == "ocr"
            assert payload["evidence_units"][0]["spatial"]["x"] == 0.7
            views = {(v["language"], v["text"], v["provenance"]) for v in payload["language_views"]}
            assert ("ja", "東京駅", "source") in views
            assert ("zh-Hans", "东京站", "translation") in views
            assert payload["context_before"][0]["unit_id"] == "sub-1"
            assert payload["media_locator"]["spatial"]["coordinate_space"] == "viewport_normalized"
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_practice_association_preserves_multiple_observations_instead_of_collapsing(tmp_path):
    async def run():
        manager = LanguageSessionManager(Settings())
        store = PracticeStore(tmp_path / "practice.json")
        try:
            session = await manager.create(
                source_kind="browser_tab",
                source_label="lesson",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            native = MediaTextUnit(
                unit_id="native",
                revision=1,
                stability="final",
                text="今日は寒いですね",
                source_language="ja",
                language_probability=1.0,
                modality="subtitle",
                origin_kind="subtitle_track",
                temporal=TemporalAnchor("media", 1000, 2500),
            )
            dom = MediaTextUnit(
                unit_id="dom",
                revision=1,
                stability="final",
                text="今日は寒いですね",
                source_language="ja",
                language_probability=1.0,
                modality="subtitle",
                origin_kind="dom_subtitle",
                temporal=TemporalAnchor("media", 1000, 2500),
            )
            assert await manager.ingest_media_text(session.session_id, native, translate=False)
            assert await manager.ingest_media_text(session.session_id, dom, translate=False)
            group_id = session.association_by_unit["dom"]
            item = await store.create_from_session(session, association_id=group_id)
            payload = item.to_dict()
            assert set(payload["source_unit_ids"]) == {"native", "dom"}
            assert len(payload["evidence_units"]) == 2
            assert {u["origin_kind"] for u in payload["evidence_units"]} == {"subtitle_track", "dom_subtitle"}
            assert payload["metadata"]["association"]["policy"] == "preserve_evidence_prefer_best"
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_practice_save_materializes_recent_asr_pcm_as_wav_and_survives_restart(tmp_path):
    async def run():
        manager = LanguageSessionManager(Settings(practice_audio_cache_bytes=1024 * 1024))
        library_path = tmp_path / "practice.json"
        store = PracticeStore(library_path)
        try:
            session = await manager.create(
                source_kind="external_audio",
                source_label="mic",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=True,
                subtitle_text_enabled=False,
                visual_text_enabled=False,
            )
            unit = MediaTextUnit(
                unit_id="asr-1",
                revision=1,
                stability="final",
                text="こんにちは",
                source_language="ja",
                language_probability=0.99,
                modality="audio",
                origin_kind="asr",
                temporal=TemporalAnchor("capture", 0, 1000),
            )
            session.remember_media_unit(unit, active=True)
            session.remember_audio_clip("asr-1", b"\x00\x00" * 16000)
            item = await store.create_from_session(session, unit_id="asr-1")
            assert len(item.assets) == 1
            relative = item.assets[0]["relative_path"]
            wav_path = tmp_path / relative
            assert wav_path.exists()
            with wave.open(str(wav_path), "rb") as handle:
                assert handle.getframerate() == 16000
                assert handle.getnchannels() == 1
                assert handle.getnframes() == 16000

            reloaded = PracticeStore(library_path)
            restored = await reloaded.get_item(item.practice_id)
            assert restored is not None
            assert restored["assets"][0]["kind"] == "audio_clip"
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_practice_progress_is_separate_from_media_evidence(tmp_path):
    async def run():
        manager = LanguageSessionManager(Settings())
        store = PracticeStore(tmp_path / "practice.json")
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
                text="分かりました",
                source_language="ja",
                language_probability=1.0,
                modality="subtitle",
                origin_kind="subtitle_track",
            )
            assert await manager.ingest_media_text(session.session_id, unit, translate=False)
            item = await store.create_from_session(session, unit_id="sub-2")
            progress = await store.record_attempt(
                item.practice_id,
                mode="reverse_reconstruction",
                score=0.8,
                outcome="partial",
                response_text="わかる",
            )
            assert progress is not None
            assert progress.attempts == 1
            stored = await store.get_item(item.practice_id)
            assert stored["progress"]["by_mode"]["reverse_reconstruction"]["last_score"] == 0.8
            assert "attempts" not in stored["evidence_units"][0]
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_practice_router_exposes_language_view_output_binding_contract():
    router = (ROOT / "app" / "routers" / "practice.py").read_text(encoding="utf-8")
    models = (ROOT / "app" / "practice" / "models.py").read_text(encoding="utf-8")
    assert '@router.get("/render-contract")' in router
    assert 'renderer="speech", language="ja"' in router
    assert 'language="$source"' in router
    assert "class PracticeLanguageView" in models
    assert "class OutputBinding" in models
    assert "no single global \"target language\"" in models


def test_practice_locator_uses_stable_capture_to_media_mapping_for_asr(tmp_path):
    from app.language.timeline import TimelineSample

    async def run():
        manager = LanguageSessionManager(Settings())
        store = PracticeStore(tmp_path / "practice.json")
        try:
            session = await manager.create(
                source_kind="local_media",
                source_label="mapped.mp4",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=True,
                subtitle_text_enabled=False,
                visual_text_enabled=False,
            )
            for capture_ms, media_ms in ((0, 10000), (1000, 11000), (2000, 12000)):
                session.timeline_calibration.add(
                    TimelineSample(
                        source_domain="capture",
                        source_ms=capture_ms,
                        target_domain="media",
                        target_ms=media_ms,
                    )
                )
            unit = MediaTextUnit(
                unit_id="asr-map",
                revision=1,
                stability="final",
                text="テストです",
                source_language="ja",
                language_probability=0.99,
                modality="audio",
                origin_kind="asr",
                temporal=TemporalAnchor("capture", 2000, 3000),
            )
            session.remember_media_unit(unit, active=True)
            item = await store.create_from_session(session, unit_id="asr-map")
            assert item.media_locator["temporal"]["domain"] == "capture"
            assert item.media_locator["media_temporal"]["domain"] == "media"
            assert item.media_locator["media_temporal"]["start_ms"] == 12000
            assert item.media_locator["media_temporal"]["end_ms"] == 13000
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_web_and_extension_can_save_current_practice_without_collapsing_fusion():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    extension_root = ROOT.parent / "browser-extension"
    popup = (extension_root / "popup.html").read_text(encoding="utf-8")
    popup_js = (extension_root / "popup.js").read_text(encoding="utf-8")
    offscreen = (extension_root / "offscreen.js").read_text(encoding="utf-8")
    worker = (extension_root / "service-worker.js").read_text(encoding="utf-8")

    assert 'id="save-practice"' in html
    assert 'id="practice-workspace"' in html
    assert 'association_id = candidate.associationId' in js
    assert 'item.language_views' in js
    assert 'id="save-practice"' in popup
    assert 'mediabridge.ui.save-practice' in popup_js
    assert 'mediabridge.practice.save-current' in worker
    assert 'practiceAssociations' in offscreen
    assert '/api/v1/practice/items' in offscreen
