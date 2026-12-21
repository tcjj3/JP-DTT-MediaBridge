from __future__ import annotations

import asyncio
import math
from pathlib import Path

import numpy as np
import pytest

from app.config import Settings
from app.corpus.semantic import SemanticSearchUnavailable
from app.corpus.store import CorpusStore
from app.language.models import MediaTextUnit, TemporalAnchor
from app.language.session import LanguageSessionManager


ROOT = Path(__file__).resolve().parents[1]


class FakeGraphProvider:
    provider_id = "fake-graph"
    model_id = "graph-v1"

    def status(self) -> dict:
        return {"available": True, "provider": self.provider_id, "model": self.model_id, "multilingual": True}

    @staticmethod
    def _vec(degrees: float) -> list[float]:
        r = math.radians(degrees)
        return [math.cos(r), math.sin(r), 0.0]

    async def embed(self, texts: list[str]) -> np.ndarray:
        rows = []
        for text in texts:
            if "思ったより" in text:
                rows.append(self._vec(0.0))
            elif "than expected" in text:
                rows.append(self._vec(10.0))
            elif "予想以上" in text:
                rows.append(self._vec(20.0))
            elif "bridge-b" in text:
                rows.append(self._vec(25.84))
            elif "bridge-c" in text:
                rows.append(self._vec(51.68))
            elif "東京駅" in text or "station" in text.casefold():
                rows.append([0.0, 0.0, 1.0])
            else:
                rows.append([0.0, 1.0, 0.0])
        return np.asarray(rows, dtype=np.float32)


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


def test_expression_graph_builds_cross_language_cluster_and_preserves_records(tmp_path):
    async def run():
        provider = FakeGraphProvider()
        corpus = CorpusStore(
            tmp_path / "corpus.sqlite3",
            semantic_provider=provider,
            graph_edge_min_score=0.70,
            graph_cluster_min_score=0.82,
        )
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="graph-video", source_label="graph.mp4",
                corpus_index_mode="library", source_language_mode="auto", source_language=None,
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            for unit in (
                _unit("ja-a", "思ったより難しい", 1000, "ja"),
                _unit("en-a", "more difficult than expected", 3000, "en"),
                _unit("ja-b", "予想以上に難しい", 5000, "ja"),
                _unit("other", "東京駅に着いた", 7000, "ja"),
            ):
                assert await manager.ingest_media_text(session.session_id, unit, translate=False)

            built = await corpus.graph_rebuild()
            assert built["cluster_count"] >= 1
            clusters = await corpus.graph_clusters()
            target = next(c for c in clusters["clusters"] if c["member_count"] == 3)
            assert set(target["languages"]) == {"en", "ja"}
            detail = await corpus.graph_cluster(target["cluster_id"])
            assert detail is not None
            texts = {item["text"] for item in detail["expressions"]}
            assert {"思ったより難しい", "more difficult than expected", "予想以上に難しい"}.issubset(texts)
            expression = detail["expressions"][0]
            exp_detail = await corpus.graph_expression(expression["expression_id"], scope_id=detail["scope_id"])
            assert exp_detail is not None
            assert exp_detail["records"]
            # Graph browsing must never rewrite/delete the underlying Corpus evidence.
            stats = await corpus.stats()
            assert stats["record_count"] == 4
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_complete_link_cluster_blocks_transitive_semantic_drift(tmp_path):
    async def run():
        provider = FakeGraphProvider()
        corpus = CorpusStore(
            tmp_path / "corpus.sqlite3",
            semantic_provider=provider,
            graph_edge_min_score=0.60,
            graph_cluster_min_score=0.82,
        )
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="drift-video", source_label="drift.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="en",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            # A=0°, B=25.84° (~0.90), C=51.68°; B~C (~0.90) but A~C (~0.62).
            for unit in (
                _unit("a", "思ったより bridge-a", 1000, "en"),
                _unit("b", "bridge-b", 3000, "en"),
                _unit("c", "bridge-c", 5000, "en"),
            ):
                assert await manager.ingest_media_text(session.session_id, unit, translate=False)
            built = await corpus.graph_rebuild(edge_min_score=0.60, cluster_min_score=0.82)
            assert built["edge_count"] >= 2
            clusters = await corpus.graph_clusters()
            assert not any(cluster["member_count"] == 3 for cluster in clusters["clusters"])
            assert any(cluster["member_count"] == 2 for cluster in clusters["clusters"])
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_graph_marks_itself_stale_after_new_corpus_evidence(tmp_path):
    async def run():
        provider = FakeGraphProvider()
        corpus = CorpusStore(tmp_path / "corpus.sqlite3", semantic_provider=provider)
        manager = LanguageSessionManager(Settings(), corpus_store=corpus)
        try:
            session = await manager.create(
                source_kind="local_media", source_id="stale-video", source_label="stale.mp4",
                corpus_index_mode="library", source_language_mode="fixed", source_language="ja",
                target_languages=("zh-Hans",), audio_speech_enabled=False,
                subtitle_text_enabled=True, visual_text_enabled=False,
            )
            assert await manager.ingest_media_text(session.session_id, _unit("one", "思ったより難しい", 1000), translate=False)
            await corpus.graph_rebuild()
            status = await corpus.graph_status()
            assert status["built"] is True and status["stale"] is False
            await asyncio.sleep(0.01)
            assert await manager.ingest_media_text(session.session_id, _unit("two", "予想以上に難しい", 3000), translate=False)
            status = await corpus.graph_status()
            assert status["stale"] is True
        finally:
            await manager.close_all()
            corpus.close()

    asyncio.run(run())


def test_graph_is_explicitly_unavailable_without_semantic_provider(tmp_path):
    async def run():
        corpus = CorpusStore(tmp_path / "corpus.sqlite3")
        try:
            capabilities = await corpus.graph_capabilities()
            assert capabilities["available"] is False
            assert capabilities["auto_concept_naming"] is False
            with pytest.raises(SemanticSearchUnavailable):
                await corpus.graph_rebuild()
        finally:
            corpus.close()

    asyncio.run(run())


def test_alpha13_frontend_and_router_contract():
    html = (ROOT / "app" / "static" / "index.html").read_text(encoding="utf-8")
    js = (ROOT / "app" / "static" / "app.js").read_text(encoding="utf-8")
    router = (ROOT / "app" / "routers" / "corpus.py").read_text(encoding="utf-8")
    assert "corpus-graph-build" in html
    assert "Expression Graph" in html
    assert "/api/v1/corpus/graph/rebuild" in js
    assert "/api/v1/corpus/graph/clusters/" in js
    assert '@router.post("/graph/rebuild")' in router
    assert '@router.get("/graph/expressions/{expression_id}")' in router
