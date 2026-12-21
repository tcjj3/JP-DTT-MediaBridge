from __future__ import annotations

import asyncio
from pathlib import Path

from app.config import Settings
from app.corpus.search import build_query_plan, kana_fold
from app.corpus.store import CorpusStore
from app.language.models import MediaTextUnit, TemporalAnchor
from app.language.session import LanguageSessionManager


ROOT = Path(__file__).resolve().parents[1]


def _unit(unit_id: str, text: str, start: int, *, metadata=None) -> MediaTextUnit:
    return MediaTextUnit(
        unit_id=unit_id,
        revision=1,
        stability="final",
        text=text,
        source_language="ja",
        language_probability=1.0,
        modality="subtitle",
        origin_kind="subtitle_track",
        temporal=TemporalAnchor("media", start, start + 1200),
        metadata=metadata or {},
    )


def test_builtin_query_plan_expands_common_japanese_inflections():
    plan = build_query_plan("寒い", mode="auto", language="ja")
    pairs = {(term.text, term.kind) for term in plan.terms}
    assert ("寒い", "literal") in pairs
    assert ("寒かった", "morphology") in pairs
    assert ("寒くて", "morphology") in pairs
    assert ("寒そう", "morphology") in pairs

    reverse = build_query_plan("寒かった", mode="morphology", language="ja")
    reverse_terms = {term.text for term in reverse.terms}
    assert "寒い" in reverse_terms
    assert "寒くて" in reverse_terms


def test_kana_fold_unifies_hiragana_and_katakana_without_faking_kanji_readings():
    assert kana_fold("コンピューター") == "こんぴゅーたー"
    assert kana_fold("東京駅") == "東京駅"


def test_corpus_auto_search_finds_inflected_surfaces_and_reports_match_kind(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.sqlite3")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_id="lesson-ja",
                source_label="lesson-ja.mp4",
                corpus_index_mode="library",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            for unit in (
                _unit("cold-past", "昨日はとても寒かったです", 1000),
                _unit("cold-te", "寒くて外に出たくない", 3000),
                _unit("cold-sou", "今日は寒そうですね", 5000),
                _unit("other", "今日は暖かいですね", 7000),
            ):
                assert await manager.ingest_media_text(session.session_id, unit, translate=False)

            result = await corpus.search("寒い", language="ja", mode="auto")
            assert result["total_records"] == 3
            assert result["search_plan"]["analyzer"] == "builtin-ja-lite"
            surfaces = {item["surface"] for item in result["variants"]}
            assert {"寒かった", "寒くて", "寒そう"}.issubset(surfaces)
            kinds = {view["match_kind"] for record in result["records"] for view in record["matched_views"]}
            assert "morphology" in kinds

            literal = await corpus.search("寒い", language="ja", mode="literal")
            assert literal["total_records"] == 0
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_reading_mode_matches_kana_fold_and_upstream_reading_alias(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.sqlite3")
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media",
                source_id="reading-video",
                source_label="reading.mp4",
                corpus_index_mode="library",
                source_language_mode="fixed",
                source_language="ja",
                target_languages=("zh-Hans",),
                audio_speech_enabled=False,
                subtitle_text_enabled=True,
                visual_text_enabled=False,
            )
            kana = _unit("kana", "こんぴゅーたー", 1000)
            kanji = _unit("station", "東京駅", 3000, metadata={"reading": "とうきょうえき"})
            assert await manager.ingest_media_text(session.session_id, kana, translate=False)
            assert await manager.ingest_media_text(session.session_id, kanji, translate=False)

            folded = await corpus.search("コンピューター", language="ja", mode="reading")
            assert folded["total_records"] == 1
            assert folded["records"][0]["matched_views"][0]["match_kind"] == "reading"

            station = await corpus.search("とうきょうえき", language="ja", mode="reading")
            assert station["total_records"] == 1
            assert station["records"][0]["matched_views"][0]["matched_term"] == "とうきょうえき"
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_alpha11_frontend_exposes_search_mode_and_match_surface():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'id="corpus-search-mode"' in html
    assert 'value="morphology"' in html
    assert 'value="reading"' in html
    assert "matched_term" in js
    assert "body.variants" in js
    assert "mode=${encodeURIComponent(mode)}" in js


def test_alpha11_backfills_reading_terms_for_existing_alpha10_rows(tmp_path):
    async def run():
        path = tmp_path / "corpus.sqlite3"
        corpus = CorpusStore(path)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        session = await manager.create(
            source_kind="local_media", source_id="old-video", source_label="old.mp4",
            corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
            target_languages=("zh-Hans",), audio_speech_enabled=False,
            subtitle_text_enabled=True, visual_text_enabled=False,
        )
        assert await manager.ingest_media_text(session.session_id, _unit("old-kana", "こんぴゅーたー", 1000), translate=False)
        await manager.close_all()
        corpus.db.execute("DELETE FROM corpus_search_terms")
        corpus.db.commit()
        corpus.close()

        reopened = CorpusStore(path)
        try:
            result = await reopened.search("コンピューター", language="ja", mode="reading")
            assert result["total_records"] == 1
        finally:
            reopened.close()

    asyncio.run(run())
