from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.corpus.store import CorpusStore
from app.language.models import MediaTextUnit, SpatialAnchor, TemporalAnchor, TranslationResult
from app.language.session import LanguageSessionManager
from app.practice.store import PracticeStore


ROOT = Path(__file__).resolve().parents[1]


def test_corpus_indexes_subtitle_visual_and_cross_language_search(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.json")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_id="local:lesson.mkv:123:456",
                source_label="lesson.mkv",
                source_metadata={"file_name": "lesson.mkv", "size_bytes": 123},
                corpus_index_mode="library",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=True,
            )
            subtitle = MediaTextUnit(
                unit_id="sub-1", revision=1, stability="final",
                text="思ったより簡単でした", source_language="ja", language_probability=1.0,
                modality="subtitle", origin_kind="subtitle_track",
                temporal=TemporalAnchor("media", 1000, 3000),
            )
            subtitle.remember_translation(
                TranslationResult("比想象中简单", "test", ("ja", "zh-Hans")), "zh-Hans"
            )
            visual = MediaTextUnit(
                unit_id="ocr-1", revision=1, stability="final",
                text="東京駅", source_language="ja", language_probability=0.99,
                modality="visual", origin_kind="ocr",
                temporal=TemporalAnchor("media", 5000, 9000),
                spatial=SpatialAnchor("viewport_normalized", 0.7, 0.1, 0.2, 0.08),
            )
            visual.remember_translation(
                TranslationResult("东京站", "test", ("ja", "zh-Hans")), "zh-Hans"
            )
            assert await manager.ingest_media_text(session.session_id, subtitle, translate=False)
            assert await manager.ingest_media_text(session.session_id, visual, translate=False)

            media = await corpus.list_media()
            assert len(media) == 1
            assert media[0]["record_count"] == 2
            assert media[0]["source"]["metadata"]["file_name"] == "lesson.mkv"

            ja = await corpus.search("思ったより")
            assert ja["total_records"] == 1
            assert ja["total_media"] == 1
            zh = await corpus.search("东京站")
            assert zh["total_records"] == 1
            assert zh["records"][0]["media_locator"]["spatial"]["x"] == 0.7
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_corpus_fusion_replaces_duplicate_standalone_records(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.json")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="same-video", source_label="same.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            native = MediaTextUnit(
                unit_id="native", revision=1, stability="final", text="今日は寒いですね",
                source_language="ja", language_probability=1.0, modality="subtitle",
                origin_kind="subtitle_track", temporal=TemporalAnchor("media", 1000, 2500),
            )
            dom = MediaTextUnit(
                unit_id="dom", revision=1, stability="final", text="今日は寒いですね",
                source_language="ja", language_probability=1.0, modality="subtitle",
                origin_kind="dom_subtitle", temporal=TemporalAnchor("media", 1000, 2500),
            )
            assert await manager.ingest_media_text(session.session_id, native, translate=False)
            assert await manager.ingest_media_text(session.session_id, dom, translate=False)
            detail = (await corpus.list_media())[0]
            media = await corpus.get_media(detail["media_id"])
            assert len(media["records"]) == 1
            record = media["records"][0]
            assert set(record["source_unit_ids"]) == {"native", "dom"}
            assert record["association_id"] is not None
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_corpus_record_can_be_promoted_to_practice_without_mutating_corpus(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.json")
        practice = PracticeStore(tmp_path / "practice.json")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="video-1", source_label="episode.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            unit = MediaTextUnit(
                unit_id="sub", revision=1, stability="final", text="分かりました",
                source_language="ja", language_probability=1.0, modality="subtitle",
                origin_kind="subtitle_track", temporal=TemporalAnchor("media", 2000, 3500),
            )
            unit.remember_translation(
                TranslationResult("明白了", "test", ("ja", "zh-Hans")), "zh-Hans"
            )
            assert await manager.ingest_media_text(session.session_id, unit, translate=False)
            media_summary = (await corpus.list_media())[0]
            record = (await corpus.get_media(media_summary["media_id"]))["records"][0]
            item = await practice.create_from_corpus_record(record, media_asset=media_summary)
            assert item.metadata["corpus_record_id"] == record["record_id"]
            assert item.media_locator["temporal"]["start_ms"] == 2000
            assert {v.language for v in item.language_views} == {"ja", "zh-Hans"}
            # corpus stays factual and has no practice progress fields
            stored_record = await corpus.get_record(record["record_id"])
            assert "progress" not in stored_record
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_session_index_mode_is_not_persisted_and_library_mode_is(tmp_path):
    async def run():
        path = tmp_path / "corpus.json"
        corpus = CorpusStore(path)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="browser_tab", source_id="https://example.test/video", source_label="Example",
                corpus_index_mode="session", source_language_mode="fixed", source_language="en",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            unit = MediaTextUnit(
                unit_id="web", revision=1, stability="final", text="Hello world",
                source_language="en", language_probability=1.0, modality="subtitle",
                origin_kind="dom_subtitle", temporal=TemporalAnchor("media", 0, 1000),
            )
            assert await manager.ingest_media_text(session.session_id, unit, translate=False)
            assert len(await corpus.list_media()) == 1
            await manager.close(session.session_id)
            assert len(await corpus.list_media()) == 0
            reloaded = CorpusStore(path)
            assert await reloaded.list_media() == []
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_alpha10_frontend_exposes_cross_video_corpus_search_and_stable_local_identity():
    app_js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    assert 'id="corpus-search"' in html
    assert 'id="corpus-media-list"' in html
    assert "/api/v1/corpus/search" in app_js
    assert "进入现场" in app_js
    assert "加入练习" in app_js
    assert "立即练习" in app_js
    assert "file.lastModified" in app_js
    assert "currentSourceId" in app_js


def test_alpha10_browser_extension_can_opt_into_durable_corpus_index():
    ext = ROOT.parent / "browser-extension"
    popup = (ext / "popup.html").read_text(encoding="utf-8")
    popup_js = (ext / "popup.js").read_text(encoding="utf-8")
    offscreen = (ext / "offscreen.js").read_text(encoding="utf-8")
    assert 'id="corpus-index-mode"' in popup
    assert 'corpusIndexMode: "session"' in popup_js
    assert 'index_mode: cfg.corpusIndexMode || "session"' in offscreen
    assert 'metadata: { url: sourceUrl || null, tab_id: tabId }' in offscreen


def test_library_corpus_persists_across_restart_and_translation_view_can_update(tmp_path):
    async def run():
        path = tmp_path / "corpus.json"
        corpus = CorpusStore(path)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="persist-video", source_label="persist.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            unit = MediaTextUnit(
                unit_id="persist-sub", revision=1, stability="final", text="思ったより早い",
                source_language="ja", language_probability=1.0, modality="subtitle",
                origin_kind="subtitle_track", temporal=TemporalAnchor("media", 1000, 2000),
            )
            assert await manager.ingest_media_text(session.session_id, unit, translate=False)
            session.remember_unit_translation(
                unit.unit_id, unit.revision,
                text="比想象中早", backend="test", route=("ja", "zh-Hans"), target_language="zh-Hans"
            )
            await corpus.upsert_from_session(session, unit.unit_id)
            assert (await corpus.search("比想象中早"))["total_records"] == 1
            reloaded = CorpusStore(path)
            assert (await reloaded.search("思ったより"))["total_records"] == 1
            assert (await reloaded.search("比想象中早"))["total_records"] == 1
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_selected_mode_does_not_auto_index_whole_media(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.json")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="browser_tab", source_id="https://example.test/selective", source_label="Selective",
                corpus_index_mode="selected", source_language_mode="fixed", source_language="en",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            unit = MediaTextUnit(
                unit_id="selected-1", revision=1, stability="final", text="Do not auto archive me",
                source_language="en", language_probability=1.0, modality="subtitle",
                origin_kind="dom_subtitle", temporal=TemporalAnchor("media", 0, 1000),
            )
            assert await manager.ingest_media_text(session.session_id, unit, translate=False)
            assert await corpus.list_media() == []
        finally:
            await manager.close_all()

    asyncio.run(run())


def test_asr_and_translation_workers_have_corpus_hooks():
    session_py = (ROOT / "app" / "language" / "session.py").read_text(encoding="utf-8")
    assert "if not job.partial:" in session_py
    assert "await self._corpus_upsert(session, unit.unit_id)" in session_py
    assert "corpus_index_mode in {\"off\", \"selected\"}" in session_py
