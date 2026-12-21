from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.corpus.store import CorpusStore
from app.language.models import MediaTextUnit, TemporalAnchor
from app.language.session import LanguageSessionManager


ROOT = Path(__file__).resolve().parents[1]


def _unit(unit_id: str, text: str, start_ms: int, language: str = "ja") -> MediaTextUnit:
    return MediaTextUnit(
        unit_id=unit_id,
        revision=1,
        stability="final",
        text=text,
        source_language=language,
        language_probability=1.0,
        modality="subtitle",
        origin_kind="subtitle_track",
        temporal=TemporalAnchor("media", start_ms, start_ms + 1000),
    )


def test_phrase_mining_finds_repeated_expression_and_singleton_constructions(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.sqlite3")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="phrases-ja", source_label="phrases.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            texts = (
                "今日は思ったより寒かったですね",
                "試験は思ったより簡単でした",
                "成功するとは限らない",
                "全部が悪いわけではない",
            )
            for index, text in enumerate(texts):
                assert await manager.ingest_media_text(session.session_id, _unit(f"ja-{index}", text, index * 2000), translate=False)

            built = await corpus.phrase_rebuild(language="ja")
            assert built["phrase_count"] >= 3
            result = await corpus.phrases(language="ja", limit=100)
            by_text = {item["text"]: item for item in result["phrases"]}
            assert "思ったより" in by_text
            assert by_text["思ったより"]["evidence_count"] == 2
            assert "repeated_fragment" in by_text["思ったより"]["kinds"]
            assert "expression" in by_text["思ったより"]["kinds"]
            assert "とは限らない" in by_text
            assert by_text["とは限らない"]["kinds"] == ["grammar"]
            assert "わけではない" in by_text
            # Character-ngram noise carrying exactly the same evidence must be pruned.
            assert "ったより" not in by_text
            assert "思ったよ" not in by_text
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_generic_phrase_miner_is_not_bound_to_japanese(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.sqlite3")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="phrases-en", source_label="phrases-en.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="en",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            for index, text in enumerate((
                "Please reply as soon as possible tomorrow.",
                "We should leave as soon as possible today.",
            )):
                assert await manager.ingest_media_text(session.session_id, _unit(f"en-{index}", text, index * 2000, "en"), translate=False)
            await corpus.phrase_rebuild(language="en", repeat_min_chars=4, repeat_max_chars=24)
            result = await corpus.phrases(language="en", limit=200)
            texts = [item["text"].casefold() for item in result["phrases"]]
            assert any("as soon as possible" in text for text in texts)
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_phrase_detail_preserves_occurrence_ranges_and_real_corpus_records(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.sqlite3")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="phrases-detail", source_label="detail.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            source = "今日は思ったより寒い"
            assert await manager.ingest_media_text(session.session_id, _unit("d1", source, 1000), translate=False)
            assert await manager.ingest_media_text(session.session_id, _unit("d2", "昨日も思ったより寒かった", 3000), translate=False)
            await corpus.phrase_rebuild(language="ja")
            listing = await corpus.phrases(language="ja", q="思ったより", limit=20)
            phrase = next(item for item in listing["phrases"] if item["text"] == "思ったより")
            detail = await corpus.phrase(phrase["phrase_id"], scope_id=listing["scope_id"])
            assert detail is not None
            assert len(detail["records"]) == 2
            assert len(detail["occurrences"]) >= 2
            first = next(item for item in detail["occurrences"] if item["record_id"] == detail["record_ids"][0])
            record = next(item for item in detail["records"] if item["record_id"] == first["record_id"])
            view_text = next(view["text"] for view in record["language_views"] if view["provenance"] == "source")
            assert view_text[first["start_char"]:first["end_char"]] == first["surface_text"]
            # Mining is an index/learning layer and must not alter Corpus evidence count.
            stats = await corpus.stats()
            assert stats["record_count"] == 2
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_phrase_index_marks_itself_stale_after_new_source_evidence(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.sqlite3")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="phrase-stale", source_label="stale.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            assert await manager.ingest_media_text(session.session_id, _unit("s1", "思ったより寒い", 1000), translate=False)
            await corpus.phrase_rebuild(language="ja")
            status = await corpus.phrase_status(language="ja")
            assert status["built"] is True and status["stale"] is False
            await asyncio.sleep(0.01)
            assert await manager.ingest_media_text(session.session_id, _unit("s2", "思ったより難しい", 3000), translate=False)
            status = await corpus.phrase_status(language="ja")
            assert status["stale"] is True
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_phrase_capabilities_are_explicit_about_hint_status(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.sqlite3")
        try:
            caps = await corpus.phrase_capabilities()
            assert caps["available"] is True
            assert caps["automatic_grammar_truth"] is False
            ids = {item["extractor_id"] for item in caps["extractors"]}
            assert "generic-repeat-v1" in ids
            assert "builtin-ja-construction-lite" in ids
        finally:
            corpus.close()

    asyncio.run(run())


def test_alpha14_frontend_and_router_contract():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    router = (ROOT / "app" / "routers" / "corpus.py").read_text(encoding="utf-8")
    assert "corpus-phrase-build" in html
    assert "Phrase / Construction" in html
    assert "/api/v1/corpus/phrases/rebuild" in js
    assert "/api/v1/corpus/phrases/" in js
    assert '@router.post("/phrases/rebuild")' in router
    assert '@router.get("/phrases/{phrase_id}")' in router
