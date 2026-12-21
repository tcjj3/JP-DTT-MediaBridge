from __future__ import annotations

import asyncio
import math
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.corpus.phrase_graph import PhraseSemanticNode, build_phrase_complete_link_clusters, pairwise_phrase_similarity
from app.corpus.semantic import SemanticSearchUnavailable
from app.corpus.store import CorpusStore
from app.language.models import MediaTextUnit, TemporalAnchor
from app.language.session import LanguageSessionManager


ROOT = Path(__file__).resolve().parents[1]


class FakePhraseGraphProvider:
    provider_id = "fake-phrase-graph"
    model_id = "phrase-graph-v1"

    def __init__(self):
        self.calls: list[list[str]] = []

    def status(self) -> dict:
        return {"available": True, "provider": self.provider_id, "model": self.model_id, "multilingual": True}

    @staticmethod
    def _vec(degrees: float) -> list[float]:
        r = math.radians(degrees)
        return [math.cos(r), math.sin(r), 0.0]

    async def embed(self, texts: list[str]) -> np.ndarray:
        self.calls.append(list(texts))
        rows = []
        for text in texts:
            folded = text.casefold()
            if "思ったより" in text:
                rows.append(self._vec(0.0))
            elif "than expected" in folded:
                rows.append(self._vec(10.0))
            elif "予想以上" in text:
                rows.append(self._vec(20.0))
            elif "東京" in text or "station" in folded:
                rows.append([0.0, 0.0, 1.0])
            else:
                rows.append([0.0, 1.0, 0.0])
        return np.asarray(rows, dtype=np.float32)


def _unit(unit_id: str, text: str, start_ms: int, language: str) -> MediaTextUnit:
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


def test_phrase_graph_clusters_cross_language_phrase_nodes_and_preserves_real_evidence(tmp_path):
    async def run():
        provider = FakePhraseGraphProvider()
        corpus = CorpusStore(
            tmp_path / "corpus.sqlite3",
            semantic_provider=provider,
            phrase_graph_edge_min_score=0.70,
            phrase_graph_cluster_min_score=0.82,
        )
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="phrase-graph-video", source_label="graph.mp4",
                corpus_index_mode="library", source_language_mode="auto", source_language=None,
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            rows = (
                ("ja1", "今日は思ったより寒い", 1000, "ja"),
                ("ja2", "試験は思ったより簡単だ", 3000, "ja"),
                ("ja3", "予想以上に難しい", 5000, "ja"),
                ("en1", "It was more difficult than expected", 7000, "en"),
                ("en2", "It finished faster than expected", 9000, "en"),
                ("other", "東京駅に着いた", 11000, "ja"),
            )
            for row in rows:
                assert await manager.ingest_media_text(session.session_id, _unit(*row), translate=False)
            phrase_build = await corpus.phrase_rebuild(repeat_max_chars=24)
            assert phrase_build["phrase_count"] >= 3
            graph_build = await corpus.phrase_graph_rebuild()
            assert graph_build["cluster_count"] >= 1
            listing = await corpus.phrase_graph_clusters()
            target = next(cluster for cluster in listing["clusters"] if cluster["member_count"] >= 3 and set(cluster["languages"]) >= {"ja", "en"})
            detail = await corpus.phrase_graph_cluster(target["cluster_id"])
            assert detail is not None
            texts = {item["text"].casefold() for item in detail["phrases"]}
            assert any("思ったより" in text for text in texts)
            assert any("予想以上" in text for text in texts)
            assert any("than expected" in text for text in texts)
            phrase = next(item for item in detail["phrases"] if "思ったより" in item["text"])
            node = await corpus.phrase_graph_node(phrase["phrase_id"], scope_id=detail["scope_id"])
            assert node is not None
            assert node["phrase"]["records"]
            # Phrase semantic graph is navigation only; the underlying corpus remains intact.
            stats = await corpus.stats()
            assert stats["record_count"] == len(rows)
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_phrase_graph_complete_link_blocks_transitive_drift():
    def node(phrase_id: str, degrees: float) -> PhraseSemanticNode:
        r = math.radians(degrees)
        return PhraseSemanticNode(
            phrase_id=phrase_id,
            language="ja",
            text=phrase_id,
            normalized_text=phrase_id,
            occurrence_count=2,
            evidence_count=2,
            media_count=1,
            record_ids=(phrase_id + "-r",),
            media_ids=("m",),
            extractor_ids=("test",),
            kinds=("expression",),
            score=1.0,
            metadata={},
            vector=np.asarray([math.cos(r), math.sin(r), 0.0], dtype=np.float32),
        )

    nodes = [node("a", 0.0), node("b", 25.84), node("c", 51.68)]
    similarities = pairwise_phrase_similarity(nodes)
    clusters = build_phrase_complete_link_clusters(nodes, similarities, min_score=0.82)
    assert not any(len(cluster) == 3 for cluster in clusters)
    assert any(len(cluster) == 2 for cluster in clusters)


def test_phrase_graph_becomes_stale_when_phrase_index_or_corpus_changes(tmp_path):
    async def run():
        provider = FakePhraseGraphProvider()
        corpus = CorpusStore(tmp_path / "corpus.sqlite3", semantic_provider=provider)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="stale-phrase-graph", source_label="stale.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            assert await manager.ingest_media_text(session.session_id, _unit("a", "思ったより寒い", 1000, "ja"), translate=False)
            assert await manager.ingest_media_text(session.session_id, _unit("b", "思ったより難しい", 3000, "ja"), translate=False)
            await corpus.phrase_rebuild()
            await corpus.phrase_graph_rebuild()
            status = await corpus.phrase_graph_status()
            assert status["built"] is True and status["stale"] is False
            await asyncio.sleep(0.01)
            assert await manager.ingest_media_text(session.session_id, _unit("c", "予想以上に難しい", 5000, "ja"), translate=False)
            status = await corpus.phrase_graph_status()
            assert status["stale"] is True
            await corpus.phrase_rebuild()
            status = await corpus.phrase_graph_status()
            assert status["stale"] is True
            await corpus.phrase_graph_rebuild()
            status = await corpus.phrase_graph_status()
            assert status["stale"] is False
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_phrase_graph_requires_semantic_provider_and_current_phrase_index(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "no-provider.sqlite3")
        try:
            caps = await corpus.phrase_graph_capabilities()
            assert caps["available"] is False
            assert caps["automatic_concept_naming"] is False
            with pytest.raises(SemanticSearchUnavailable):
                await corpus.phrase_graph_rebuild()
        finally:
            corpus.close()

        provider = FakePhraseGraphProvider()
        corpus = CorpusStore(tmp_path / "missing-index.sqlite3", semantic_provider=provider)
        try:
            with pytest.raises(ValueError, match="phrase index"):
                await corpus.phrase_graph_rebuild()
        finally:
            corpus.close()

    asyncio.run(run())


def test_phrase_embedding_cache_reused_between_graph_rebuilds(tmp_path):
    async def run():
        provider = FakePhraseGraphProvider()
        corpus = CorpusStore(tmp_path / "corpus.sqlite3", semantic_provider=provider)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="cache-phrases", source_label="cache.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            for idx, text in enumerate(("思ったより寒い", "思ったより難しい", "予想以上に難しい")):
                assert await manager.ingest_media_text(session.session_id, _unit(str(idx), text, idx * 2000, "ja"), translate=False)
            await corpus.phrase_rebuild()
            first = await corpus.phrase_graph_rebuild()
            first_calls = len(provider.calls)
            assert first["generated_embeddings"] > 0 and first_calls > 0
            second = await corpus.phrase_graph_rebuild()
            assert second["generated_embeddings"] == 0
            assert len(provider.calls) == first_calls
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_alpha15_frontend_and_router_contract():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    router = (ROOT / "app" / "routers" / "corpus.py").read_text(encoding="utf-8")
    assert "corpus-phrase-graph-build" in html
    assert "Phrase Semantic Graph" in html
    assert "/api/v1/corpus/phrases/graph/rebuild" in js
    assert "/api/v1/corpus/phrases/graph/clusters/" in js
    assert '@router.post("/phrases/graph/rebuild")' in router
    assert '@router.get("/phrases/graph/nodes/{phrase_id}")' in router
