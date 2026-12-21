from __future__ import annotations

import asyncio
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.corpus.semantic import SemanticSearchUnavailable
from app.corpus.store import CorpusStore
from app.language.models import MediaTextUnit, TemporalAnchor
from app.language.session import LanguageSessionManager


ROOT = Path(__file__).resolve().parents[1]


class FakeMultilingualSemanticProvider:
    provider_id = "fake-multilingual"
    model_id = "fake-semantic-v1"

    def __init__(self) -> None:
        self.calls: list[list[str]] = []

    def status(self) -> dict:
        return {
            "available": True,
            "provider": self.provider_id,
            "model": self.model_id,
            "remote": False,
            "multilingual": True,
        }

    async def embed(self, texts: list[str]) -> np.ndarray:
        self.calls.append(list(texts))
        rows = []
        for raw in texts:
            text = raw.casefold()
            if any(key in text for key in ("比想象中", "比预想中", "思ったより", "予想以上", "unexpectedly", "more than expected")):
                rows.append([1.0, 0.0, 0.0])
            elif any(key in text for key in ("车站", "駅", "station")):
                rows.append([0.0, 1.0, 0.0])
            else:
                rows.append([0.0, 0.0, 1.0])
        return np.asarray(rows, dtype=np.float32)


def _unit(unit_id: str, text: str, start_ms: int) -> MediaTextUnit:
    return MediaTextUnit(
        unit_id=unit_id,
        revision=1,
        stability="final",
        text=text,
        source_language="ja",
        language_probability=1.0,
        modality="subtitle",
        origin_kind="subtitle_track",
        temporal=TemporalAnchor("media", start_ms, start_ms + 1200),
    )


def test_semantic_search_finds_different_surface_expressions_and_returns_expression_groups(tmp_path):
    async def run():
        provider = FakeMultilingualSemanticProvider()
        corpus = CorpusStore(tmp_path / "corpus.sqlite3", semantic_provider=provider, semantic_min_score=0.60)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="semantic-video", source_label="semantic.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            for unit in (
                _unit("exp-1", "思ったより難しかった", 1000),
                _unit("exp-2", "予想以上に時間がかかった", 3000),
                _unit("other", "東京駅に着きました", 5000),
            ):
                assert await manager.ingest_media_text(session.session_id, unit, translate=False)

            result = await corpus.search("比想象中", mode="semantic")
            assert result["total_records"] == 2
            assert all(r["matched_views"][0]["match_kind"] == "semantic" for r in result["records"])
            expressions = {item["text"] for item in result["expressions"]}
            assert "思ったより難しかった" in expressions
            assert "予想以上に時間がかかった" in expressions
            assert result["search_plan"]["provider"] == provider.provider_id
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_semantic_embedding_cache_is_persisted_and_reused(tmp_path):
    async def run():
        provider = FakeMultilingualSemanticProvider()
        path = tmp_path / "corpus.sqlite3"
        corpus = CorpusStore(path, semantic_provider=provider)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="cache-video", source_label="cache.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            assert await manager.ingest_media_text(session.session_id, _unit("one", "思ったより早い", 1000), translate=False)
            first = await corpus.search("比预想中", mode="semantic")
            assert first["total_records"] == 1
            first_call_count = len(provider.calls)
            # First semantic search embeds corpus views and the query.
            assert first_call_count >= 2
            second = await corpus.search("比预想中", mode="semantic")
            assert second["total_records"] == 1
            # Second search should only embed the new query; corpus vectors come from SQLite.
            assert len(provider.calls) == first_call_count + 1
            stats = await corpus.stats()
            assert stats["semantic_embeddings"] >= 1
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_hybrid_search_keeps_precision_and_adds_semantic_matches(tmp_path):
    async def run():
        provider = FakeMultilingualSemanticProvider()
        corpus = CorpusStore(tmp_path / "corpus.sqlite3", semantic_provider=provider, semantic_min_score=0.60)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="hybrid-video", source_label="hybrid.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            assert await manager.ingest_media_text(session.session_id, _unit("literal", "思ったより寒い", 1000), translate=False)
            assert await manager.ingest_media_text(session.session_id, _unit("semantic", "予想以上に寒かった", 3000), translate=False)
            result = await corpus.search("思ったより", mode="hybrid")
            assert result["total_records"] == 2
            by_text = {r["language_views"][0]["text"]: r for r in result["records"]}
            assert "precision" in by_text["思ったより寒い"]["match_sources"]
            assert "semantic" in by_text["予想以上に寒かった"]["match_sources"]
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_semantic_mode_is_explicitly_unavailable_without_provider(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.sqlite3")
        try:
            capabilities = await corpus.search_capabilities()
            assert capabilities["semantic_search"] is False
            assert "semantic" in capabilities["modes"]
            with pytest.raises(SemanticSearchUnavailable):
                await corpus.search("concept", mode="semantic")
            # Hybrid remains useful and degrades to alpha11 precision search.
            hybrid = await corpus.search("concept", mode="hybrid")
            assert hybrid["semantic_degraded"] is True
        finally:
            corpus.close()

    asyncio.run(run())


def test_semantic_reindex_and_alpha12_frontend_contract(tmp_path):
    async def run():
        provider = FakeMultilingualSemanticProvider()
        corpus = CorpusStore(tmp_path / "corpus.sqlite3", semantic_provider=provider)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="reindex-video", source_label="reindex.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            assert await manager.ingest_media_text(session.session_id, _unit("r1", "東京駅", 1000), translate=False)
            result = await corpus.semantic_reindex(force=True)
            assert result["view_count"] >= 1
            assert result["generated"] >= 1
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())

    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    assert 'value="semantic"' in html
    assert 'value="hybrid"' in html
    assert "semantic_score" in js
    assert "body.expressions" in js
    assert "/api/v1/corpus/search/capabilities" in js
