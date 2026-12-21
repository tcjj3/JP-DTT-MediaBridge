from __future__ import annotations

import asyncio
import hashlib
import json
from pathlib import Path
import sqlite3
import unicodedata
from typing import Any

import numpy as np

from app.corpus.models import CorpusLanguageView, CorpusRecord, MediaAsset, utc_now_iso
from app.corpus.search import (
    build_query_plan, kana_fold, normalize_search_text, reading_aliases_from_metadata, search_capabilities,
)
from app.corpus.semantic import SemanticEmbeddingProvider, SemanticSearchUnavailable
from app.corpus.graph import (
    build_complete_link_clusters, build_edges, build_expression_nodes, cluster_payload, pairwise_similarity, scope_id as graph_scope_id,
)
from app.corpus.phrases import (
    build_phrase_nodes, list_phrase_extractors, phrase_scope_id,
)
from app.corpus.phrase_graph import (
    build_phrase_complete_link_clusters, build_phrase_edges, build_phrase_semantic_nodes,
    pairwise_phrase_similarity, phrase_cluster_payload,
)
from app.language.models import MediaTextUnit


CORPUS_FORMAT_VERSION = 7


def _json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"))


def _loads(value: str | None, default):
    if not value:
        return default
    try:
        return json.loads(value)
    except Exception:
        return default


def _normalized_search_text(value: str) -> str:
    return normalize_search_text(value)


class CorpusStore:
    """SQLite-backed per-media language corpus.

    Corpus is intentionally separate from Practice Library. It can hold every
    final media observation from long videos without turning the user's practice
    queue into thousands of cards. FTS5 trigram indexes text views so CJK and
    mixed-language substring search remains useful without whitespace tokens.
    """

    def __init__(
        self,
        path: str | Path,
        *,
        semantic_provider: SemanticEmbeddingProvider | None = None,
        semantic_min_score: float = 0.50,
        graph_edge_min_score: float = 0.68,
        graph_cluster_min_score: float = 0.82,
        graph_max_neighbors: int = 8,
        graph_max_expressions: int = 2000,
        phrase_repeat_min_occurrences: int = 2,
        phrase_repeat_min_chars: int = 3,
        phrase_repeat_max_chars: int = 18,
        phrase_max_phrases: int = 2000,
        phrase_max_source_views: int = 1000,
        phrase_graph_edge_min_score: float = 0.68,
        phrase_graph_cluster_min_score: float = 0.82,
        phrase_graph_max_neighbors: int = 8,
        phrase_graph_max_phrases: int = 2000,
    ) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.lock = asyncio.Lock()
        self.semantic_provider = semantic_provider
        self.semantic_min_score = float(semantic_min_score)
        self.graph_edge_min_score = float(graph_edge_min_score)
        self.graph_cluster_min_score = float(graph_cluster_min_score)
        self.graph_max_neighbors = max(1, int(graph_max_neighbors))
        self.graph_max_expressions = max(10, int(graph_max_expressions))
        self.phrase_repeat_min_occurrences = max(2, int(phrase_repeat_min_occurrences))
        self.phrase_repeat_min_chars = max(2, int(phrase_repeat_min_chars))
        self.phrase_repeat_max_chars = max(self.phrase_repeat_min_chars, int(phrase_repeat_max_chars))
        self.phrase_max_phrases = max(10, int(phrase_max_phrases))
        self.phrase_max_source_views = max(50, int(phrase_max_source_views))
        self.phrase_graph_edge_min_score = float(phrase_graph_edge_min_score)
        self.phrase_graph_cluster_min_score = float(phrase_graph_cluster_min_score)
        self.phrase_graph_max_neighbors = max(1, int(phrase_graph_max_neighbors))
        self.phrase_graph_max_phrases = max(10, int(phrase_graph_max_phrases))
        self.db = sqlite3.connect(self.path, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        self.db.execute("PRAGMA journal_mode=WAL")
        self.db.execute("PRAGMA synchronous=NORMAL")
        self.db.execute("PRAGMA foreign_keys=ON")
        self._init_schema()
        self._backfill_search_terms()
        self._purge_stale_session_rows()

    def close(self) -> None:
        try:
            self.db.close()
        except Exception:
            pass

    def _init_schema(self) -> None:
        self.db.executescript(
            """
            CREATE TABLE IF NOT EXISTS corpus_meta (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS media_assets (
                media_id TEXT PRIMARY KEY,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                source_json TEXT NOT NULL,
                title TEXT,
                duration_ms INTEGER,
                index_mode TEXT NOT NULL,
                collections_json TEXT NOT NULL,
                metadata_json TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS corpus_records (
                record_id TEXT PRIMARY KEY,
                media_id TEXT NOT NULL REFERENCES media_assets(media_id) ON DELETE CASCADE,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                source_session_id TEXT,
                source_unit_ids_json TEXT NOT NULL,
                association_id TEXT,
                preferred_unit_id TEXT,
                evidence_units_json TEXT NOT NULL,
                media_locator_json TEXT NOT NULL,
                active INTEGER NOT NULL,
                tags_json TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                retention TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_records_media ON corpus_records(media_id);
            CREATE INDEX IF NOT EXISTS idx_corpus_records_session ON corpus_records(source_session_id);
            CREATE TABLE IF NOT EXISTS corpus_views (
                record_id TEXT NOT NULL REFERENCES corpus_records(record_id) ON DELETE CASCADE,
                view_id TEXT NOT NULL,
                language TEXT NOT NULL,
                text TEXT NOT NULL,
                normalized_text TEXT NOT NULL,
                provenance TEXT NOT NULL,
                evidence_unit_ids_json TEXT NOT NULL,
                backend TEXT,
                route_json TEXT NOT NULL,
                degraded INTEGER NOT NULL,
                metadata_json TEXT NOT NULL,
                PRIMARY KEY(record_id, view_id)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_views_language ON corpus_views(language);
            CREATE TABLE IF NOT EXISTS corpus_search_terms (
                record_id TEXT NOT NULL REFERENCES corpus_records(record_id) ON DELETE CASCADE,
                view_id TEXT NOT NULL,
                language TEXT NOT NULL,
                kind TEXT NOT NULL,
                term TEXT NOT NULL,
                normalized_term TEXT NOT NULL,
                metadata_json TEXT NOT NULL,
                PRIMARY KEY(record_id, view_id, kind, normalized_term)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_search_terms_lookup ON corpus_search_terms(kind, normalized_term);
            CREATE INDEX IF NOT EXISTS idx_corpus_search_terms_language ON corpus_search_terms(language);
            CREATE TABLE IF NOT EXISTS corpus_embeddings (
                record_id TEXT NOT NULL REFERENCES corpus_records(record_id) ON DELETE CASCADE,
                view_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                text_hash TEXT NOT NULL,
                dimension INTEGER NOT NULL,
                vector_blob BLOB NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(record_id, view_id, provider_id, model_id)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_embeddings_provider ON corpus_embeddings(provider_id, model_id);
            CREATE TABLE IF NOT EXISTS corpus_graph_runs (
                scope_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                scope_json TEXT NOT NULL,
                parameters_json TEXT NOT NULL,
                expression_count INTEGER NOT NULL,
                edge_count INTEGER NOT NULL,
                cluster_count INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_id, provider_id, model_id)
            );
            CREATE TABLE IF NOT EXISTS corpus_graph_expressions (
                scope_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                expression_id TEXT NOT NULL,
                language TEXT NOT NULL,
                text TEXT NOT NULL,
                normalized_text TEXT NOT NULL,
                evidence_count INTEGER NOT NULL,
                media_count INTEGER NOT NULL,
                record_ids_json TEXT NOT NULL,
                media_ids_json TEXT NOT NULL,
                view_keys_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_id, provider_id, model_id, expression_id)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_graph_expr_scope ON corpus_graph_expressions(scope_id, provider_id, model_id);
            CREATE TABLE IF NOT EXISTS corpus_graph_edges (
                scope_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                left_expression_id TEXT NOT NULL,
                right_expression_id TEXT NOT NULL,
                score REAL NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_id, provider_id, model_id, left_expression_id, right_expression_id)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_graph_edges_scope ON corpus_graph_edges(scope_id, provider_id, model_id, score DESC);
            CREATE TABLE IF NOT EXISTS corpus_graph_clusters (
                cluster_id TEXT PRIMARY KEY,
                scope_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_graph_clusters_scope ON corpus_graph_clusters(scope_id, provider_id, model_id);
            CREATE TABLE IF NOT EXISTS corpus_phrase_runs (
                scope_id TEXT PRIMARY KEY,
                scope_json TEXT NOT NULL,
                parameters_json TEXT NOT NULL,
                phrase_count INTEGER NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS corpus_phrases (
                scope_id TEXT NOT NULL,
                phrase_id TEXT NOT NULL,
                language TEXT NOT NULL,
                text TEXT NOT NULL,
                normalized_text TEXT NOT NULL,
                occurrence_count INTEGER NOT NULL,
                evidence_count INTEGER NOT NULL,
                media_count INTEGER NOT NULL,
                extractor_ids_json TEXT NOT NULL,
                kinds_json TEXT NOT NULL,
                record_ids_json TEXT NOT NULL,
                media_ids_json TEXT NOT NULL,
                score REAL NOT NULL,
                metadata_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_id, phrase_id)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_phrases_scope ON corpus_phrases(scope_id, score DESC);
            CREATE INDEX IF NOT EXISTS idx_corpus_phrases_language ON corpus_phrases(language, normalized_text);
            CREATE TABLE IF NOT EXISTS corpus_phrase_occurrences (
                scope_id TEXT NOT NULL,
                phrase_id TEXT NOT NULL,
                record_id TEXT NOT NULL REFERENCES corpus_records(record_id) ON DELETE CASCADE,
                view_id TEXT NOT NULL,
                media_id TEXT NOT NULL,
                language TEXT NOT NULL,
                surface_text TEXT NOT NULL,
                start_char INTEGER NOT NULL,
                end_char INTEGER NOT NULL,
                extractor_id TEXT NOT NULL,
                kind TEXT NOT NULL,
                score REAL NOT NULL,
                metadata_json TEXT NOT NULL,
                PRIMARY KEY(scope_id, phrase_id, record_id, view_id, start_char, end_char, extractor_id)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_phrase_occ_phrase ON corpus_phrase_occurrences(scope_id, phrase_id);
            CREATE INDEX IF NOT EXISTS idx_corpus_phrase_occ_record ON corpus_phrase_occurrences(record_id);
            CREATE TABLE IF NOT EXISTS corpus_phrase_embeddings (
                scope_id TEXT NOT NULL,
                phrase_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                text_hash TEXT NOT NULL,
                dimension INTEGER NOT NULL,
                vector_blob BLOB NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_id, phrase_id, provider_id, model_id)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_phrase_embeddings_provider
                ON corpus_phrase_embeddings(scope_id, provider_id, model_id);
            CREATE TABLE IF NOT EXISTS corpus_phrase_graph_runs (
                scope_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                phrase_run_updated_at TEXT NOT NULL,
                parameters_json TEXT NOT NULL,
                node_count INTEGER NOT NULL,
                edge_count INTEGER NOT NULL,
                cluster_count INTEGER NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_id, provider_id, model_id)
            );
            CREATE TABLE IF NOT EXISTS corpus_phrase_graph_nodes (
                scope_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                phrase_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_id, provider_id, model_id, phrase_id)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_phrase_graph_nodes_scope
                ON corpus_phrase_graph_nodes(scope_id, provider_id, model_id);
            CREATE TABLE IF NOT EXISTS corpus_phrase_graph_edges (
                scope_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                left_phrase_id TEXT NOT NULL,
                right_phrase_id TEXT NOT NULL,
                score REAL NOT NULL,
                updated_at TEXT NOT NULL,
                PRIMARY KEY(scope_id, provider_id, model_id, left_phrase_id, right_phrase_id)
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_phrase_graph_edges_scope
                ON corpus_phrase_graph_edges(scope_id, provider_id, model_id, score DESC);
            CREATE TABLE IF NOT EXISTS corpus_phrase_graph_clusters (
                cluster_id TEXT PRIMARY KEY,
                scope_id TEXT NOT NULL,
                provider_id TEXT NOT NULL,
                model_id TEXT NOT NULL,
                payload_json TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_corpus_phrase_graph_clusters_scope
                ON corpus_phrase_graph_clusters(scope_id, provider_id, model_id);
            """
        )
        try:
            self.db.execute(
                "CREATE VIRTUAL TABLE IF NOT EXISTS corpus_fts USING fts5(record_id UNINDEXED, view_id UNINDEXED, language UNINDEXED, text, tokenize='trigram')"
            )
        except sqlite3.OperationalError:
            # Very old/custom SQLite builds may lack trigram; search falls back
            # to normalized LIKE below. The target Python build supports it.
            pass
        self.db.execute(
            "INSERT OR REPLACE INTO corpus_meta(key,value) VALUES('format_version',?)",
            (str(CORPUS_FORMAT_VERSION),),
        )
        self.db.commit()

    def _backfill_search_terms(self) -> None:
        """Populate alpha11 search aliases for corpus rows created by alpha10.

        The migration is idempotent and deliberately cheap relative to model
        work: it only scans existing language views once per store open and
        INSERT OR IGNORE keeps already-indexed rows untouched.
        """
        rows = self.db.execute(
            "SELECT record_id,view_id,language,text,metadata_json FROM corpus_views"
        ).fetchall()
        for row in rows:
            metadata = _loads(row["metadata_json"], {})
            for alias in reading_aliases_from_metadata(row["text"], metadata):
                folded = _normalized_search_text(kana_fold(alias))
                if not folded:
                    continue
                self.db.execute(
                    """INSERT OR IGNORE INTO corpus_search_terms(record_id,view_id,language,kind,term,normalized_term,metadata_json)
                       VALUES(?,?,?,?,?,?,?)""",
                    (row["record_id"], row["view_id"], row["language"], "reading", alias, folded, _json({"source": "alpha11-backfill"})),
                )
        self.db.commit()

    def _fts_available(self) -> bool:
        row = self.db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='corpus_fts'"
        ).fetchone()
        return row is not None

    def _purge_stale_session_rows(self) -> None:
        rows = self.db.execute(
            "SELECT record_id FROM corpus_records WHERE retention='session'"
        ).fetchall()
        ids = [row[0] for row in rows]
        if ids and self._fts_available():
            self.db.executemany("DELETE FROM corpus_fts WHERE record_id=?", [(rid,) for rid in ids])
        self.db.execute("DELETE FROM corpus_records WHERE retention='session'")
        self.db.execute(
            "DELETE FROM media_assets WHERE index_mode='session' AND media_id NOT IN (SELECT DISTINCT media_id FROM corpus_records)"
        )
        self.db.commit()

    @staticmethod
    def media_id_for_source(source: dict[str, Any]) -> str:
        kind = str(source.get("kind") or "unknown")
        source_id = str(source.get("source_id") or source.get("id") or "")
        label = str(source.get("label") or "")
        identity = f"{kind}\n{source_id or label}"
        digest = hashlib.sha256(identity.encode("utf-8", errors="replace")).hexdigest()[:24]
        return f"media-{digest}"

    @staticmethod
    def _language_views(units: list[MediaTextUnit]) -> tuple[CorpusLanguageView, ...]:
        grouped: dict[tuple[str, str, str, str | None, tuple[str, ...]], set[str]] = {}
        meta: dict[tuple, dict[str, Any]] = {}
        degraded: dict[tuple, bool] = {}
        for unit in units:
            if unit.text:
                key = (unit.source_language or "und", unit.text, "source", None, ())
                grouped.setdefault(key, set()).add(unit.unit_id)
                meta[key] = {"modality": unit.modality, "origin_kind": unit.origin_kind, "track_id": unit.track_id}
                for field_name in ("reading", "readings", "lemma", "lemmas", "search_aliases"):
                    if field_name in unit.metadata:
                        meta[key][field_name] = unit.metadata[field_name]
            for target, variant in unit.translations.items():
                if not variant.text:
                    continue
                key = (target, variant.text, "translation", variant.backend, tuple(variant.route))
                grouped.setdefault(key, set()).add(unit.unit_id)
                meta[key] = {"modality": unit.modality, "origin_kind": unit.origin_kind, "track_id": unit.track_id}
                for field_name in ("reading", "readings", "lemma", "lemmas", "search_aliases"):
                    if field_name in unit.metadata:
                        meta[key][field_name] = unit.metadata[field_name]
                degraded[key] = bool(variant.degraded)
        result: list[CorpusLanguageView] = []
        for index, (key, evidence_ids) in enumerate(grouped.items(), start=1):
            language, text, provenance, backend, route = key
            stable = hashlib.sha1((language + "\n" + text + "\n" + provenance).encode("utf-8", errors="replace")).hexdigest()[:10]
            result.append(CorpusLanguageView(
                view_id=f"view-{index}-{stable}",
                language=language,
                text=text,
                provenance=provenance,
                evidence_unit_ids=tuple(sorted(evidence_ids)),
                backend=backend,
                route=route,
                degraded=degraded.get(key, False),
                metadata=meta.get(key, {}),
            ))
        return tuple(result)

    @staticmethod
    def _media_locator(session, preferred: MediaTextUnit | None) -> dict[str, Any]:
        locator: dict[str, Any] = {"source": session.source.to_dict()}
        if preferred is not None and preferred.temporal is not None:
            locator["temporal"] = {
                "domain": preferred.temporal.domain,
                "start_ms": preferred.temporal.start_ms,
                "end_ms": preferred.temporal.end_ms,
            }
            mapped = session.timeline_calibration.map_anchor(preferred.temporal, "media")
            if mapped is not None:
                locator["media_temporal"] = {"domain": mapped.domain, "start_ms": mapped.start_ms, "end_ms": mapped.end_ms}
        if preferred is not None and preferred.spatial is not None:
            locator["spatial"] = {
                "coordinate_space": preferred.spatial.coordinate_space,
                "x": preferred.spatial.x,
                "y": preferred.spatial.y,
                "width": preferred.spatial.width,
                "height": preferred.spatial.height,
            }
        return locator

    @staticmethod
    def _record_id(media_id: str, association_id: str | None, unit_ids: list[str], *, retention: str, session_id: str) -> str:
        identity = association_id or ",".join(sorted(unit_ids))
        # Session-only observations must never overwrite a durable record for
        # the same media/event when the user explicitly chose transient mode.
        if retention == "session":
            identity = f"session:{session_id}:{identity}"
        digest = hashlib.sha256(f"{media_id}\n{identity}".encode("utf-8")).hexdigest()[:28]
        return f"record-{digest}"

    def _row_to_media(self, row: sqlite3.Row) -> MediaAsset:
        return MediaAsset(
            media_id=row["media_id"], created_at=row["created_at"], updated_at=row["updated_at"],
            source=_loads(row["source_json"], {}), title=row["title"], duration_ms=row["duration_ms"],
            index_mode=row["index_mode"], collections=tuple(_loads(row["collections_json"], [])),
            metadata=_loads(row["metadata_json"], {}),
        )

    def _views_for_record(self, record_id: str) -> tuple[CorpusLanguageView, ...]:
        rows = self.db.execute(
            "SELECT * FROM corpus_views WHERE record_id=? ORDER BY rowid", (record_id,)
        ).fetchall()
        return tuple(CorpusLanguageView(
            view_id=row["view_id"], language=row["language"], text=row["text"], provenance=row["provenance"],
            evidence_unit_ids=tuple(_loads(row["evidence_unit_ids_json"], [])), backend=row["backend"],
            route=tuple(_loads(row["route_json"], [])), degraded=bool(row["degraded"]),
            metadata=_loads(row["metadata_json"], {}),
        ) for row in rows)

    def _row_to_record(self, row: sqlite3.Row) -> CorpusRecord:
        return CorpusRecord(
            record_id=row["record_id"], media_id=row["media_id"], created_at=row["created_at"], updated_at=row["updated_at"],
            source_session_id=row["source_session_id"], source_unit_ids=tuple(_loads(row["source_unit_ids_json"], [])),
            association_id=row["association_id"], preferred_unit_id=row["preferred_unit_id"],
            evidence_units=tuple(_loads(row["evidence_units_json"], [])), language_views=self._views_for_record(row["record_id"]),
            media_locator=_loads(row["media_locator_json"], {}), active=bool(row["active"]),
            tags=tuple(_loads(row["tags_json"], [])), metadata=_loads(row["metadata_json"], {}),
        )

    def _ensure_media(self, session, *, mode_override: str | None = None) -> MediaAsset | None:
        mode = str(mode_override or getattr(session, "corpus_index_mode", "off") or "off")
        if mode in {"off", "selected"}:
            return None
        source = session.source.to_dict()
        media_id = self.media_id_for_source(source)
        now = utc_now_iso()
        row = self.db.execute("SELECT * FROM media_assets WHERE media_id=?", (media_id,)).fetchone()
        if row is None:
            asset = MediaAsset(
                media_id=media_id, created_at=now, updated_at=now, source=source,
                title=session.source.label, index_mode=mode, metadata={"last_session_id": session.session_id},
            )
        else:
            asset = self._row_to_media(row)
            asset.source = source
            asset.title = session.source.label or asset.title
            # Never downgrade durable media because of a later session-only open.
            if mode == "library":
                asset.index_mode = "library"
            asset.metadata["last_session_id"] = session.session_id
            asset.touch()
        self.db.execute(
            """INSERT INTO media_assets(media_id,created_at,updated_at,source_json,title,duration_ms,index_mode,collections_json,metadata_json)
               VALUES(?,?,?,?,?,?,?,?,?)
               ON CONFLICT(media_id) DO UPDATE SET updated_at=excluded.updated_at,source_json=excluded.source_json,title=excluded.title,
               duration_ms=excluded.duration_ms,index_mode=excluded.index_mode,collections_json=excluded.collections_json,metadata_json=excluded.metadata_json""",
            (asset.media_id, asset.created_at, asset.updated_at, _json(asset.source), asset.title, asset.duration_ms,
             asset.index_mode, _json(list(asset.collections)), _json(asset.metadata)),
        )
        return asset

    def _replace_views(self, record_id: str, views: tuple[CorpusLanguageView, ...]) -> None:
        if self._fts_available():
            self.db.execute("DELETE FROM corpus_fts WHERE record_id=?", (record_id,))
        self.db.execute("DELETE FROM corpus_views WHERE record_id=?", (record_id,))
        self.db.execute("DELETE FROM corpus_search_terms WHERE record_id=?", (record_id,))
        for view in views:
            normalized = _normalized_search_text(view.text)
            self.db.execute(
                """INSERT INTO corpus_views(record_id,view_id,language,text,normalized_text,provenance,evidence_unit_ids_json,backend,route_json,degraded,metadata_json)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                (record_id, view.view_id, view.language, view.text, normalized, view.provenance,
                 _json(list(view.evidence_unit_ids)), view.backend, _json(list(view.route)), int(view.degraded), _json(view.metadata)),
            )
            if self._fts_available() and len(normalized) >= 3:
                self.db.execute(
                    "INSERT INTO corpus_fts(record_id,view_id,language,text) VALUES(?,?,?,?)",
                    (record_id, view.view_id, view.language, view.text),
                )
            for alias in reading_aliases_from_metadata(view.text, view.metadata):
                folded = _normalized_search_text(kana_fold(alias))
                if not folded:
                    continue
                self.db.execute(
                    """INSERT OR IGNORE INTO corpus_search_terms(record_id,view_id,language,kind,term,normalized_term,metadata_json)
                       VALUES(?,?,?,?,?,?,?)""",
                    (record_id, view.view_id, view.language, "reading", alias, folded, _json({"source": "view_metadata_or_kana"})),
                )
        # Preserve valid semantic vectors across harmless record refreshes. A
        # changed text is rejected later by text_hash; removed views are pruned.
        view_ids = [view.view_id for view in views]
        if view_ids:
            placeholders = ",".join("?" for _ in view_ids)
            self.db.execute(
                f"DELETE FROM corpus_embeddings WHERE record_id=? AND view_id NOT IN ({placeholders})",
                [record_id, *view_ids],
            )
        else:
            self.db.execute("DELETE FROM corpus_embeddings WHERE record_id=?", (record_id,))

    def _delete_record(self, record_id: str) -> None:
        if self._fts_available():
            self.db.execute("DELETE FROM corpus_fts WHERE record_id=?", (record_id,))
        self.db.execute("DELETE FROM corpus_embeddings WHERE record_id=?", (record_id,))
        self.db.execute("DELETE FROM corpus_records WHERE record_id=?", (record_id,))

    async def upsert_from_session(
        self,
        session,
        unit_id: str,
        *,
        mode_override: str | None = None,
    ) -> CorpusRecord | None:
        unit = session.media_unit_store.get(unit_id)
        mode = str(mode_override or getattr(session, "corpus_index_mode", "off") or "off")
        if unit is None or unit.stability != "final" or mode in {"off", "selected"}:
            return None
        async with self.lock:
            asset = self._ensure_media(session, mode_override=mode)
            if asset is None:
                return None
            assoc_id = session.association_by_unit.get(unit_id)
            association = session.association_groups.get(assoc_id) if assoc_id else None
            if association is not None:
                unit_ids = [uid for uid in association.member_unit_ids if uid in session.media_unit_store]
                preferred_id = association.preferred_unit_id or unit_id
            else:
                unit_ids = [unit_id]
                preferred_id = unit_id
            units = [session.media_unit_store[uid] for uid in unit_ids if session.media_unit_store[uid].stability == "final"]
            if not units:
                return None
            preferred = session.media_unit_store.get(preferred_id) or units[0]
            retention = "library" if mode == "library" else "session"
            record_id = self._record_id(asset.media_id, association.association_id if association else None, [u.unit_id for u in units], retention=retention, session_id=session.session_id)
            old = self.db.execute("SELECT created_at,tags_json FROM corpus_records WHERE record_id=?", (record_id,)).fetchone()
            now = utc_now_iso()
            created_at = old["created_at"] if old else now
            tags = _loads(old["tags_json"], []) if old else []
            metadata = {
                "evidence_modalities": sorted({u.modality for u in units}),
                "evidence_origins": sorted({u.origin_kind for u in units}),
                "association": association.to_dict() if association else None,
                "retention": retention,
            }
            record = CorpusRecord(
                record_id=record_id, media_id=asset.media_id, created_at=created_at, updated_at=now,
                source_session_id=session.session_id, source_unit_ids=tuple(u.unit_id for u in units),
                association_id=(association.association_id if association else None), preferred_unit_id=preferred.unit_id,
                evidence_units=tuple(u.to_dict() for u in units), language_views=self._language_views(units),
                media_locator=self._media_locator(session, preferred), active=any(bool(u.metadata.get("active", True)) for u in units),
                tags=tuple(tags), metadata=metadata,
            )
            # Collapse earlier standalone records from this same retention class
            # once Association/Fusion has enough evidence to group them.
            if association is not None:
                rows = self.db.execute(
                    "SELECT record_id,source_unit_ids_json,retention FROM corpus_records WHERE media_id=? AND record_id<>?",
                    (asset.media_id, record_id),
                ).fetchall()
                member_set = set(record.source_unit_ids)
                for row in rows:
                    if row["retention"] != retention:
                        continue
                    old_units = set(_loads(row["source_unit_ids_json"], []))
                    if old_units and old_units.issubset(member_set):
                        self._delete_record(row["record_id"])
            self.db.execute(
                """INSERT INTO corpus_records(record_id,media_id,created_at,updated_at,source_session_id,source_unit_ids_json,association_id,preferred_unit_id,
                   evidence_units_json,media_locator_json,active,tags_json,metadata_json,retention)
                   VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(record_id) DO UPDATE SET updated_at=excluded.updated_at,source_session_id=excluded.source_session_id,
                   source_unit_ids_json=excluded.source_unit_ids_json,association_id=excluded.association_id,preferred_unit_id=excluded.preferred_unit_id,
                   evidence_units_json=excluded.evidence_units_json,media_locator_json=excluded.media_locator_json,active=excluded.active,
                   tags_json=excluded.tags_json,metadata_json=excluded.metadata_json,retention=excluded.retention""",
                (record.record_id, record.media_id, record.created_at, record.updated_at, record.source_session_id,
                 _json(list(record.source_unit_ids)), record.association_id, record.preferred_unit_id, _json(list(record.evidence_units)),
                 _json(record.media_locator), int(record.active), _json(list(record.tags)), _json(record.metadata), retention),
            )
            self._replace_views(record.record_id, record.language_views)
            self.db.commit()
            return record

    async def promote_from_session(self, session, unit_id: str) -> CorpusRecord | None:
        """Persist one selected live observation as durable library evidence.

        This is the missing second half of ``corpus_index_mode=selected``: the
        session does not auto-index every final unit, but the user can promote a
        chosen unit (or its current AssociationGroup) into the durable Media
        Corpus without changing the session-wide indexing policy.
        """
        mode = str(getattr(session, "corpus_index_mode", "off") or "off")
        if mode == "off":
            raise ValueError("corpus_index_mode=off does not allow manual promotion")
        unit = session.media_unit_store.get(unit_id)
        if unit is None:
            raise KeyError("MediaTextUnit not found")
        if unit.stability != "final":
            raise ValueError("Only final MediaTextUnit evidence can be promoted")
        return await self.upsert_from_session(session, unit_id, mode_override="library")

    async def remove_session_records(self, session_id: str) -> None:
        async with self.lock:
            rows = self.db.execute(
                "SELECT record_id,media_id FROM corpus_records WHERE source_session_id=? AND retention='session'",
                (session_id,),
            ).fetchall()
            media_ids = {row["media_id"] for row in rows}
            for row in rows:
                self._delete_record(row["record_id"])
            for media_id in media_ids:
                remain = self.db.execute("SELECT 1 FROM corpus_records WHERE media_id=? LIMIT 1", (media_id,)).fetchone()
                if remain is None:
                    asset = self.db.execute("SELECT index_mode FROM media_assets WHERE media_id=?", (media_id,)).fetchone()
                    if asset and asset["index_mode"] == "session":
                        self.db.execute("DELETE FROM media_assets WHERE media_id=?", (media_id,))
            self.db.commit()

    async def list_media(self) -> list[dict]:
        async with self.lock:
            rows = self.db.execute(
                """SELECT m.*, COUNT(r.record_id) AS record_count
                   FROM media_assets m LEFT JOIN corpus_records r ON r.media_id=m.media_id
                   GROUP BY m.media_id ORDER BY m.updated_at DESC"""
            ).fetchall()
            result = []
            for row in rows:
                asset = self._row_to_media(row)
                result.append({**asset.to_dict(), "record_count": int(row["record_count"] or 0)})
            return result

    @staticmethod
    def _record_sort_key_dict(record: dict) -> tuple[int, str]:
        locator = record.get("media_locator") or {}
        temporal = locator.get("media_temporal") or locator.get("temporal") or {}
        value = temporal.get("start_ms")
        return (int(value) if value is not None else 2**62, record.get("created_at") or "")

    async def get_media(self, media_id: str) -> dict | None:
        async with self.lock:
            row = self.db.execute("SELECT * FROM media_assets WHERE media_id=?", (media_id,)).fetchone()
            if row is None:
                return None
            asset = self._row_to_media(row)
            record_rows = self.db.execute("SELECT * FROM corpus_records WHERE media_id=?", (media_id,)).fetchall()
            records = [self._row_to_record(item).to_dict() for item in record_rows]
            records.sort(key=self._record_sort_key_dict)
            return {**asset.to_dict(), "records": records}

    async def get_record(self, record_id: str) -> dict | None:
        async with self.lock:
            row = self.db.execute("SELECT * FROM corpus_records WHERE record_id=?", (record_id,)).fetchone()
            return self._row_to_record(row).to_dict() if row else None

    async def get_record_context(self, record_id: str, *, before: int = 1, after: int = 1) -> dict | None:
        async with self.lock:
            row = self.db.execute("SELECT * FROM corpus_records WHERE record_id=?", (record_id,)).fetchone()
            if row is None:
                return None
            target = self._row_to_record(row).to_dict()
            rows = self.db.execute("SELECT * FROM corpus_records WHERE media_id=?", (row["media_id"],)).fetchall()
            records = [self._row_to_record(item).to_dict() for item in rows]
            records.sort(key=self._record_sort_key_dict)
            index = next((i for i, item in enumerate(records) if item["record_id"] == record_id), -1)
            if index < 0:
                return None
            return {
                "record": target,
                "context_before": records[max(0, index - max(0, before)):index],
                "context_after": records[index + 1:index + 1 + max(0, after)],
            }

    async def stats(self) -> dict:
        async with self.lock:
            media_count = int(self.db.execute("SELECT COUNT(*) FROM media_assets").fetchone()[0])
            record_count = int(self.db.execute("SELECT COUNT(*) FROM corpus_records").fetchone()[0])
            languages = [row[0] for row in self.db.execute("SELECT DISTINCT language FROM corpus_views ORDER BY language")]
            modalities: set[str] = set()
            origins: set[str] = set()
            for row in self.db.execute("SELECT metadata_json FROM corpus_records"):
                metadata = _loads(row[0], {})
                modalities.update(metadata.get("evidence_modalities") or [])
                origins.update(metadata.get("evidence_origins") or [])
            return {"media_count": media_count, "record_count": record_count, "languages": languages,
                    "modalities": sorted(modalities), "origins": sorted(origins),
                    "storage": "sqlite", "fts5_trigram": self._fts_available(),
                    "semantic_embeddings": int(self.db.execute("SELECT COUNT(*) FROM corpus_embeddings").fetchone()[0]),
                    "search": {**search_capabilities(), "semantic_search": self.semantic_provider is not None, "semantic": self._semantic_status()}}


    @staticmethod
    def _embedding_text_hash(text: str) -> str:
        return hashlib.sha256(str(text or "").encode("utf-8", errors="replace")).hexdigest()

    def _semantic_status(self) -> dict:
        if self.semantic_provider is None:
            return {
                "available": False,
                "configured": False,
                "provider": None,
                "model": None,
                "reason": "no semantic embedding provider configured",
            }
        status = dict(self.semantic_provider.status())
        status.setdefault("available", True)
        status["configured"] = True
        status["min_score"] = self.semantic_min_score
        return status

    def _semantic_view_rows(self, *, language: str | None = None, media_id: str | None = None) -> list[dict[str, Any]]:
        sql = """SELECT v.record_id,v.view_id,v.language,v.text,v.provenance,v.metadata_json,r.media_id
                 FROM corpus_views v JOIN corpus_records r ON r.record_id=v.record_id WHERE 1=1"""
        params: list[Any] = []
        if language:
            sql += " AND v.language=?"
            params.append(language)
        if media_id:
            sql += " AND r.media_id=?"
            params.append(media_id)
        rows = self.db.execute(sql, params).fetchall()
        return [
            {
                "record_id": row["record_id"],
                "view_id": row["view_id"],
                "language": row["language"],
                "text": row["text"],
                "provenance": row["provenance"],
                "metadata": _loads(row["metadata_json"], {}),
                "media_id": row["media_id"],
            }
            for row in rows
            if str(row["text"] or "").strip()
        ]

    def _cached_embedding(self, row: dict[str, Any]) -> np.ndarray | None:
        provider = self.semantic_provider
        if provider is None:
            return None
        text_hash = self._embedding_text_hash(row["text"])
        cached = self.db.execute(
            """SELECT dimension,vector_blob,text_hash FROM corpus_embeddings
               WHERE record_id=? AND view_id=? AND provider_id=? AND model_id=?""",
            (row["record_id"], row["view_id"], provider.provider_id, provider.model_id),
        ).fetchone()
        if cached is None or cached["text_hash"] != text_hash:
            return None
        vector = np.frombuffer(cached["vector_blob"], dtype=np.float32)
        if int(cached["dimension"]) != int(vector.size) or vector.size == 0:
            return None
        return vector.copy()

    def _store_embedding(self, row: dict[str, Any], vector: np.ndarray) -> None:
        provider = self.semantic_provider
        if provider is None:
            return
        arr = np.asarray(vector, dtype=np.float32).reshape(-1)
        self.db.execute(
            """INSERT INTO corpus_embeddings(record_id,view_id,provider_id,model_id,text_hash,dimension,vector_blob,updated_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(record_id,view_id,provider_id,model_id) DO UPDATE SET
               text_hash=excluded.text_hash,dimension=excluded.dimension,vector_blob=excluded.vector_blob,updated_at=excluded.updated_at""",
            (
                row["record_id"], row["view_id"], provider.provider_id, provider.model_id,
                self._embedding_text_hash(row["text"]), int(arr.size), sqlite3.Binary(arr.tobytes()), utc_now_iso(),
            ),
        )

    async def _ensure_semantic_embeddings(
        self,
        *,
        language: str | None = None,
        media_id: str | None = None,
        force: bool = False,
    ) -> tuple[list[dict[str, Any]], dict[tuple[str, str], np.ndarray], int]:
        provider = self.semantic_provider
        if provider is None:
            raise SemanticSearchUnavailable("semantic search requires a configured embedding provider")
        async with self.lock:
            rows = self._semantic_view_rows(language=language, media_id=media_id)
            cached: dict[tuple[str, str], np.ndarray] = {}
            missing: list[dict[str, Any]] = []
            for row in rows:
                vector = None if force else self._cached_embedding(row)
                if vector is None:
                    missing.append(row)
                else:
                    cached[(row["record_id"], row["view_id"])] = vector
        if missing:
            vectors = await provider.embed([row["text"] for row in missing])
            if vectors.shape[0] != len(missing):
                raise SemanticSearchUnavailable("semantic provider returned a mismatched embedding count")
            async with self.lock:
                for row, vector in zip(missing, vectors):
                    arr = np.asarray(vector, dtype=np.float32).reshape(-1)
                    if arr.size == 0:
                        continue
                    norm = float(np.linalg.norm(arr))
                    if norm > 1e-12:
                        arr = arr / norm
                    cached[(row["record_id"], row["view_id"])] = arr.astype(np.float32, copy=False)
                    self._store_embedding(row, arr)
                self.db.commit()
        return rows, cached, len(missing)

    @staticmethod
    def _expression_groups(records: list[dict], *, limit: int = 60) -> list[dict]:
        groups: dict[tuple[str, str], dict[str, Any]] = {}
        for record in records:
            record_id = str(record.get("record_id") or "")
            for view in record.get("language_views") or []:
                if view.get("provenance") != "source":
                    continue
                language = str(view.get("language") or "und")
                text = str(view.get("text") or "").strip()
                if not text:
                    continue
                key = (language, normalize_search_text(text))
                item = groups.setdefault(key, {
                    "language": language, "text": text, "count": 0, "record_ids": [], "media_ids": [],
                })
                item["count"] += 1
                if record_id and record_id not in item["record_ids"]:
                    item["record_ids"].append(record_id)
                media_id = str(record.get("media_id") or "")
                if media_id and media_id not in item["media_ids"]:
                    item["media_ids"].append(media_id)
        items = list(groups.values())
        items.sort(key=lambda item: (-int(item["count"]), item["language"], item["text"]))
        return items[: max(1, int(limit))]

    async def semantic_reindex(
        self,
        *,
        language: str | None = None,
        media_id: str | None = None,
        force: bool = False,
    ) -> dict:
        rows, embeddings, generated = await self._ensure_semantic_embeddings(
            language=language, media_id=media_id, force=force,
        )
        return {
            "status": "indexed",
            "provider": self._semantic_status(),
            "view_count": len(rows),
            "embedding_count": len(embeddings),
            "generated": generated,
            "media_id": media_id,
            "language": language,
        }

    async def _semantic_search(
        self,
        query: str,
        *,
        language: str | None = None,
        media_id: str | None = None,
        modality: str | None = None,
        origin_kind: str | None = None,
        limit: int = 100,
        min_score: float | None = None,
    ) -> dict:
        provider = self.semantic_provider
        if provider is None:
            raise SemanticSearchUnavailable("semantic search requires a configured embedding provider")
        query_text = str(query or "").strip()
        if not query_text:
            return {"query": query, "search_plan": {"mode": "semantic"}, "records": [], "media": [], "variants": [], "expressions": [], "total_records": 0, "total_media": 0}
        rows, embeddings, generated = await self._ensure_semantic_embeddings(language=language, media_id=media_id)
        query_vector = (await provider.embed([query_text]))[0].astype(np.float32, copy=False)
        qnorm = float(np.linalg.norm(query_vector))
        if qnorm > 1e-12:
            query_vector = query_vector / qnorm
        threshold = self.semantic_min_score if min_score is None else float(min_score)

        best_by_record: dict[str, list[dict[str, Any]]] = {}
        for row in rows:
            vector = embeddings.get((row["record_id"], row["view_id"]))
            if vector is None or vector.size != query_vector.size:
                continue
            score = float(np.dot(query_vector, vector))
            if score < threshold:
                continue
            best_by_record.setdefault(row["record_id"], []).append({
                "view_id": row["view_id"],
                "language": row["language"],
                "text": row["text"],
                "provenance": row["provenance"],
                "metadata": row["metadata"],
                "match_kind": "semantic",
                "matched_term": query_text,
                "match_note": f"cosine similarity via {provider.provider_id}",
                "match_score": round(score, 6),
                "semantic_score": round(score, 6),
            })

        async with self.lock:
            matches: list[tuple[dict, list[dict[str, Any]], float]] = []
            media_counts: dict[str, int] = {}
            for record_id, views in best_by_record.items():
                row = self.db.execute("SELECT * FROM corpus_records WHERE record_id=?", (record_id,)).fetchone()
                if row is None:
                    continue
                record = self._row_to_record(row).to_dict()
                meta = record.get("metadata") or {}
                if modality and modality not in set(meta.get("evidence_modalities") or []):
                    continue
                if origin_kind and origin_kind not in set(meta.get("evidence_origins") or []):
                    continue
                views.sort(key=lambda item: float(item.get("semantic_score") or 0.0), reverse=True)
                score = float(views[0]["semantic_score"])
                matches.append((record, views, score))
                media_counts[record["media_id"]] = media_counts.get(record["media_id"], 0) + 1
            matches.sort(key=lambda item: (item[2], item[0].get("updated_at") or ""), reverse=True)
            total_records = len(matches)
            selected = matches[: max(1, min(500, int(limit)))]
            summaries = []
            for mid, count in sorted(media_counts.items(), key=lambda item: (-item[1], item[0])):
                row = self.db.execute("SELECT * FROM media_assets WHERE media_id=?", (mid,)).fetchone()
                if row:
                    asset = self._row_to_media(row)
                    summaries.append({"media_id": mid, "title": asset.title, "source": asset.source, "match_count": count})

        selected_records = [{**record, "matched_views": views, "search_score": score} for record, views, score in selected]
        return {
            "query": query_text,
            "search_plan": {
                "query": query_text,
                "mode": "semantic",
                "provider": provider.provider_id,
                "model": provider.model_id,
                "min_score": threshold,
                "generated_embeddings": generated,
            },
            "records": selected_records,
            "media": summaries,
            "variants": [],
            "expressions": self._expression_groups(selected_records),
            "total_records": total_records,
            "total_media": len(media_counts),
        }

    @staticmethod
    def _merge_search_results(precision: dict, semantic: dict, *, limit: int) -> dict:
        by_id: dict[str, dict] = {}
        for source, kind in ((precision, "precision"), (semantic, "semantic")):
            for record in source.get("records") or []:
                rid = record["record_id"]
                current = by_id.get(rid)
                if current is None:
                    current = {**record, "matched_views": list(record.get("matched_views") or []), "match_sources": [kind]}
                    by_id[rid] = current
                else:
                    current["match_sources"].append(kind)
                    known = {view.get("view_id") for view in current.get("matched_views") or []}
                    for view in record.get("matched_views") or []:
                        if view.get("view_id") not in known:
                            current.setdefault("matched_views", []).append(view)
                exact_score = float(current.get("search_score") or 0.0)
                incoming = float(record.get("search_score") or 0.0)
                if kind == "precision":
                    exact_score = max(exact_score, min(1.0, incoming / 100.0))
                else:
                    exact_score = max(exact_score, incoming)
                current["search_score"] = exact_score + (0.04 if len(set(current["match_sources"])) > 1 else 0.0)
        records = list(by_id.values())
        records.sort(key=lambda item: (float(item.get("search_score") or 0.0), item.get("updated_at") or ""), reverse=True)
        records = records[: max(1, min(500, int(limit)))]
        media_counts: dict[str, int] = {}
        for record in records:
            mid = record.get("media_id")
            if mid:
                media_counts[mid] = media_counts.get(mid, 0) + 1
        semantic_media = {item["media_id"]: item for item in semantic.get("media") or []}
        precision_media = {item["media_id"]: item for item in precision.get("media") or []}
        media = []
        for mid, count in sorted(media_counts.items(), key=lambda item: (-item[1], item[0])):
            base = precision_media.get(mid) or semantic_media.get(mid) or {"media_id": mid}
            media.append({**base, "match_count": count})
        return {
            "query": precision.get("query") or semantic.get("query"),
            "search_plan": {
                "mode": "hybrid",
                "precision": precision.get("search_plan"),
                "semantic": semantic.get("search_plan"),
            },
            "records": records,
            "media": media,
            "variants": precision.get("variants") or [],
            "expressions": CorpusStore._expression_groups(records),
            "total_records": len(records),
            "total_media": len(media_counts),
        }

    def _phrase_scope(self, *, language: str | None = None, media_id: str | None = None) -> tuple[str, dict[str, Any]]:
        scope = {"language": language, "media_id": media_id}
        return phrase_scope_id(language=language, media_id=media_id), scope

    def _phrase_is_stale(self, run: sqlite3.Row | None, *, language: str | None = None, media_id: str | None = None) -> bool:
        if run is None:
            return True
        sql = """SELECT MAX(r.updated_at) FROM corpus_records r
                 WHERE EXISTS (SELECT 1 FROM corpus_views v WHERE v.record_id=r.record_id AND v.provenance='source')"""
        params: list[Any] = []
        if media_id:
            sql += " AND r.media_id=?"
            params.append(media_id)
        if language:
            sql += " AND EXISTS (SELECT 1 FROM corpus_views v2 WHERE v2.record_id=r.record_id AND v2.provenance='source' AND v2.language=?)"
            params.append(language)
        latest = self.db.execute(sql, params).fetchone()[0]
        return bool(latest and str(latest) > str(run["updated_at"]))

    async def phrase_capabilities(self) -> dict:
        return {
            "available": True,
            "preserve_evidence": True,
            "automatic_grammar_truth": False,
            "extractors": list_phrase_extractors(),
            "defaults": {
                "repeat_min_occurrences": self.phrase_repeat_min_occurrences,
                "repeat_min_chars": self.phrase_repeat_min_chars,
                "repeat_max_chars": self.phrase_repeat_max_chars,
                "max_phrases": self.phrase_max_phrases,
                "max_source_views": self.phrase_max_source_views,
            },
            "notes": [
                "repeated fragments are evidence-driven candidates, not linguistic parses",
                "builtin Japanese construction matches are conservative learning hints",
                "every phrase occurrence retains record/view/character-range evidence",
            ],
        }

    async def phrase_status(self, *, language: str | None = None, media_id: str | None = None) -> dict:
        async with self.lock:
            scope_id, scope = self._phrase_scope(language=language, media_id=media_id)
            run = self.db.execute("SELECT * FROM corpus_phrase_runs WHERE scope_id=?", (scope_id,)).fetchone()
            if run is None:
                return {"available": True, "built": False, "stale": True, "scope_id": scope_id, "scope": scope}
            return {
                "available": True,
                "built": True,
                "stale": self._phrase_is_stale(run, language=language, media_id=media_id),
                "scope_id": scope_id,
                "scope": _loads(run["scope_json"], scope),
                "parameters": _loads(run["parameters_json"], {}),
                "phrase_count": int(run["phrase_count"]),
                "updated_at": run["updated_at"],
            }

    async def phrase_rebuild(
        self,
        *,
        language: str | None = None,
        media_id: str | None = None,
        extractor_ids: list[str] | None = None,
        repeat_min_occurrences: int | None = None,
        repeat_min_chars: int | None = None,
        repeat_max_chars: int | None = None,
        max_phrases: int | None = None,
    ) -> dict:
        min_occ = self.phrase_repeat_min_occurrences if repeat_min_occurrences is None else max(2, int(repeat_min_occurrences))
        min_chars = self.phrase_repeat_min_chars if repeat_min_chars is None else max(2, int(repeat_min_chars))
        max_chars = self.phrase_repeat_max_chars if repeat_max_chars is None else max(min_chars, int(repeat_max_chars))
        limit = self.phrase_max_phrases if max_phrases is None else max(10, int(max_phrases))
        async with self.lock:
            rows = self._semantic_view_rows(language=language, media_id=media_id)
        source_rows = [row for row in rows if str(row.get("provenance") or "") == "source"]
        total_source_views = len(source_rows)
        source_views_truncated = total_source_views > self.phrase_max_source_views
        if source_views_truncated:
            source_rows = source_rows[: self.phrase_max_source_views]
        nodes, occurrences_by_phrase, build_stats = build_phrase_nodes(
            source_rows,
            extractor_ids=extractor_ids,
            repeat_min_occurrences=min_occ,
            repeat_min_chars=min_chars,
            repeat_max_chars=max_chars,
            max_phrases=limit,
        )
        scope_id, scope = self._phrase_scope(language=language, media_id=media_id)
        now = utc_now_iso()
        params = {
            "extractor_ids": extractor_ids or [item["extractor_id"] for item in list_phrase_extractors()],
            "repeat_min_occurrences": min_occ,
            "repeat_min_chars": min_chars,
            "repeat_max_chars": max_chars,
            "max_phrases": limit,
            "max_source_views": self.phrase_max_source_views,
            "total_source_views": total_source_views,
            "source_views_truncated": source_views_truncated,
            **build_stats,
        }
        async with self.lock:
            self.db.execute("DELETE FROM corpus_phrase_occurrences WHERE scope_id=?", (scope_id,))
            self.db.execute("DELETE FROM corpus_phrases WHERE scope_id=?", (scope_id,))
            for node in nodes:
                self.db.execute(
                    """INSERT INTO corpus_phrases(scope_id,phrase_id,language,text,normalized_text,occurrence_count,evidence_count,media_count,
                       extractor_ids_json,kinds_json,record_ids_json,media_ids_json,score,metadata_json,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        scope_id, node.phrase_id, node.language, node.text, node.normalized_text, node.occurrence_count,
                        node.evidence_count, node.media_count, _json(list(node.extractor_ids)), _json(list(node.kinds)),
                        _json(list(node.record_ids)), _json(list(node.media_ids)), float(node.score), _json(node.metadata), now,
                    ),
                )
                for occ in occurrences_by_phrase.get(node.phrase_id, []):
                    self.db.execute(
                        """INSERT OR REPLACE INTO corpus_phrase_occurrences(scope_id,phrase_id,record_id,view_id,media_id,language,
                           surface_text,start_char,end_char,extractor_id,kind,score,metadata_json)
                           VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                        (
                            scope_id, node.phrase_id, occ.record_id, occ.view_id, occ.media_id, occ.language, occ.surface_text,
                            occ.start_char, occ.end_char, occ.extractor_id, occ.kind, float(occ.score), _json(occ.metadata),
                        ),
                    )
            self.db.execute(
                """INSERT INTO corpus_phrase_runs(scope_id,scope_json,parameters_json,phrase_count,updated_at)
                   VALUES(?,?,?,?,?) ON CONFLICT(scope_id) DO UPDATE SET scope_json=excluded.scope_json,
                   parameters_json=excluded.parameters_json,phrase_count=excluded.phrase_count,updated_at=excluded.updated_at""",
                (scope_id, _json(scope), _json(params), len(nodes), now),
            )
            self.db.commit()
        return {
            "status": "rebuilt",
            "scope_id": scope_id,
            "scope": scope,
            "phrase_count": len(nodes),
            "parameters": params,
        }

    def _phrase_row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "phrase_id": row["phrase_id"],
            "language": row["language"],
            "text": row["text"],
            "normalized_text": row["normalized_text"],
            "occurrence_count": int(row["occurrence_count"]),
            "evidence_count": int(row["evidence_count"]),
            "media_count": int(row["media_count"]),
            "extractor_ids": _loads(row["extractor_ids_json"], []),
            "kinds": _loads(row["kinds_json"], []),
            "record_ids": _loads(row["record_ids_json"], []),
            "media_ids": _loads(row["media_ids_json"], []),
            "score": float(row["score"]),
            "metadata": _loads(row["metadata_json"], {}),
        }

    async def phrases(
        self,
        *,
        language: str | None = None,
        media_id: str | None = None,
        q: str | None = None,
        kind: str | None = None,
        limit: int = 100,
    ) -> dict:
        async with self.lock:
            scope_id, scope = self._phrase_scope(language=language, media_id=media_id)
            run = self.db.execute("SELECT * FROM corpus_phrase_runs WHERE scope_id=?", (scope_id,)).fetchone()
            sql = "SELECT * FROM corpus_phrases WHERE scope_id=?"
            params: list[Any] = [scope_id]
            if q:
                sql += " AND normalized_text LIKE ?"
                params.append(f"%{normalize_search_text(q)}%")
            if kind:
                sql += " AND kinds_json LIKE ?"
                params.append(f'%"{kind}"%')
            sql += " ORDER BY score DESC,evidence_count DESC,LENGTH(normalized_text) DESC LIMIT ?"
            params.append(max(1, min(1000, int(limit))))
            rows = self.db.execute(sql, params).fetchall()
            return {
                "scope_id": scope_id,
                "scope": scope,
                "built": run is not None,
                "stale": self._phrase_is_stale(run, language=language, media_id=media_id) if run is not None else True,
                "phrases": [self._phrase_row_to_dict(row) for row in rows],
                "total": int(self.db.execute("SELECT COUNT(*) FROM corpus_phrases WHERE scope_id=?", (scope_id,)).fetchone()[0]),
                "updated_at": run["updated_at"] if run is not None else None,
            }

    async def phrase(self, phrase_id_value: str, *, scope_id: str | None = None) -> dict | None:
        async with self.lock:
            if scope_id:
                row = self.db.execute("SELECT * FROM corpus_phrases WHERE scope_id=? AND phrase_id=?", (scope_id, phrase_id_value)).fetchone()
            else:
                row = self.db.execute(
                    "SELECT * FROM corpus_phrases WHERE phrase_id=? ORDER BY updated_at DESC LIMIT 1", (phrase_id_value,)
                ).fetchone()
            if row is None:
                return None
            phrase = self._phrase_row_to_dict(row)
            occ_rows = self.db.execute(
                """SELECT * FROM corpus_phrase_occurrences WHERE scope_id=? AND phrase_id=?
                   ORDER BY media_id,record_id,start_char""",
                (row["scope_id"], phrase_id_value),
            ).fetchall()
            occurrence_map: dict[tuple[str, str, int, int], dict[str, Any]] = {}
            record_ids: list[str] = []
            for occ in occ_rows:
                record_ids.append(occ["record_id"])
                key = (occ["record_id"], occ["view_id"], int(occ["start_char"]), int(occ["end_char"]))
                item = occurrence_map.setdefault(key, {
                    "record_id": occ["record_id"], "view_id": occ["view_id"], "media_id": occ["media_id"],
                    "language": occ["language"], "surface_text": occ["surface_text"],
                    "start_char": int(occ["start_char"]), "end_char": int(occ["end_char"]),
                    "extractor_ids": [], "kinds": [], "score": float(occ["score"]), "metadata": {},
                })
                if occ["extractor_id"] not in item["extractor_ids"]:
                    item["extractor_ids"].append(occ["extractor_id"])
                if occ["kind"] not in item["kinds"]:
                    item["kinds"].append(occ["kind"])
                item["score"] = max(float(item["score"]), float(occ["score"]))
                item["metadata"].update(_loads(occ["metadata_json"], {}))
            occurrences = list(occurrence_map.values())
            records = []
            for record_id in dict.fromkeys(record_ids):
                record_row = self.db.execute("SELECT * FROM corpus_records WHERE record_id=?", (record_id,)).fetchone()
                if record_row is not None:
                    records.append(self._row_to_record(record_row).to_dict())
            return {**phrase, "scope_id": row["scope_id"], "occurrences": occurrences, "records": records}

    def _phrase_graph_provider(self) -> SemanticEmbeddingProvider:
        provider = self.semantic_provider
        if provider is None:
            raise SemanticSearchUnavailable("phrase semantic graph requires a configured semantic embedding provider")
        return provider

    def _cached_phrase_embedding(self, scope_id: str, phrase: dict[str, Any]) -> np.ndarray | None:
        provider = self.semantic_provider
        if provider is None:
            return None
        text_hash = self._embedding_text_hash(phrase.get("text") or "")
        row = self.db.execute(
            """SELECT dimension,vector_blob,text_hash FROM corpus_phrase_embeddings
               WHERE scope_id=? AND phrase_id=? AND provider_id=? AND model_id=?""",
            (scope_id, phrase["phrase_id"], provider.provider_id, provider.model_id),
        ).fetchone()
        if row is None or row["text_hash"] != text_hash:
            return None
        vector = np.frombuffer(row["vector_blob"], dtype=np.float32)
        if int(row["dimension"]) != int(vector.size) or vector.size == 0:
            return None
        return vector.copy()

    def _store_phrase_embedding(self, scope_id: str, phrase: dict[str, Any], vector: np.ndarray) -> None:
        provider = self.semantic_provider
        if provider is None:
            return
        arr = np.asarray(vector, dtype=np.float32).reshape(-1)
        self.db.execute(
            """INSERT INTO corpus_phrase_embeddings(scope_id,phrase_id,provider_id,model_id,text_hash,dimension,vector_blob,updated_at)
               VALUES(?,?,?,?,?,?,?,?)
               ON CONFLICT(scope_id,phrase_id,provider_id,model_id) DO UPDATE SET
               text_hash=excluded.text_hash,dimension=excluded.dimension,vector_blob=excluded.vector_blob,updated_at=excluded.updated_at""",
            (
                scope_id,
                phrase["phrase_id"],
                provider.provider_id,
                provider.model_id,
                self._embedding_text_hash(phrase.get("text") or ""),
                int(arr.size),
                sqlite3.Binary(arr.tobytes()),
                utc_now_iso(),
            ),
        )

    async def _ensure_phrase_embeddings(
        self,
        scope_id: str,
        phrases: list[dict[str, Any]],
        *,
        force: bool = False,
    ) -> tuple[dict[str, np.ndarray], int]:
        provider = self._phrase_graph_provider()
        async with self.lock:
            cached: dict[str, np.ndarray] = {}
            missing: list[dict[str, Any]] = []
            for phrase in phrases:
                vector = None if force else self._cached_phrase_embedding(scope_id, phrase)
                if vector is None:
                    missing.append(phrase)
                else:
                    cached[phrase["phrase_id"]] = vector
        if missing:
            vectors = await provider.embed([str(phrase.get("text") or "") for phrase in missing])
            if vectors.shape[0] != len(missing):
                raise SemanticSearchUnavailable("semantic provider returned a mismatched phrase embedding count")
            async with self.lock:
                for phrase, vector in zip(missing, vectors):
                    arr = np.asarray(vector, dtype=np.float32).reshape(-1)
                    if arr.size == 0:
                        continue
                    norm = float(np.linalg.norm(arr))
                    if norm > 1e-12:
                        arr = arr / norm
                    arr = arr.astype(np.float32, copy=False)
                    cached[phrase["phrase_id"]] = arr
                    self._store_phrase_embedding(scope_id, phrase, arr)
                self.db.commit()
        return cached, len(missing)

    def _phrase_graph_is_stale(
        self,
        graph_run: sqlite3.Row | None,
        phrase_run: sqlite3.Row | None,
        *,
        language: str | None = None,
        media_id: str | None = None,
    ) -> bool:
        if graph_run is None or phrase_run is None:
            return True
        if self._phrase_is_stale(phrase_run, language=language, media_id=media_id):
            return True
        return str(phrase_run["updated_at"]) > str(graph_run["phrase_run_updated_at"])

    async def phrase_graph_capabilities(self) -> dict:
        provider = self.semantic_provider
        return {
            "available": provider is not None,
            "semantic_provider": self._semantic_status(),
            "preserve_evidence": True,
            "source_layer": "PhraseNode",
            "relation": "phrase_semantic_neighborhood",
            "cluster_policy": "complete-link",
            "automatic_concept_naming": False,
            "label_strategy": "representative_phrase",
            "defaults": {
                "edge_min_score": self.phrase_graph_edge_min_score,
                "cluster_min_score": self.phrase_graph_cluster_min_score,
                "max_neighbors": self.phrase_graph_max_neighbors,
                "max_phrases": self.phrase_graph_max_phrases,
            },
            "notes": [
                "phrase semantic adjacency never rewrites PhraseNode or Corpus evidence",
                "clusters require all-pairs threshold support to prevent transitive semantic drift",
                "phrase mining must be built and current before graph rebuild",
            ],
        }

    async def phrase_graph_status(self, *, language: str | None = None, media_id: str | None = None) -> dict:
        provider = self._phrase_graph_provider()
        async with self.lock:
            scope_id, scope = self._phrase_scope(language=language, media_id=media_id)
            phrase_run = self.db.execute("SELECT * FROM corpus_phrase_runs WHERE scope_id=?", (scope_id,)).fetchone()
            graph_run = self.db.execute(
                """SELECT * FROM corpus_phrase_graph_runs
                   WHERE scope_id=? AND provider_id=? AND model_id=?""",
                (scope_id, provider.provider_id, provider.model_id),
            ).fetchone()
            if graph_run is None:
                return {
                    "available": True,
                    "built": False,
                    "stale": True,
                    "phrase_index_built": phrase_run is not None,
                    "phrase_index_stale": self._phrase_is_stale(phrase_run, language=language, media_id=media_id),
                    "scope_id": scope_id,
                    "scope": scope,
                    "provider": provider.provider_id,
                    "model": provider.model_id,
                }
            return {
                "available": True,
                "built": True,
                "stale": self._phrase_graph_is_stale(
                    graph_run, phrase_run, language=language, media_id=media_id
                ),
                "phrase_index_built": phrase_run is not None,
                "phrase_index_stale": self._phrase_is_stale(phrase_run, language=language, media_id=media_id),
                "scope_id": scope_id,
                "scope": scope,
                "provider": provider.provider_id,
                "model": provider.model_id,
                "parameters": _loads(graph_run["parameters_json"], {}),
                "node_count": int(graph_run["node_count"]),
                "edge_count": int(graph_run["edge_count"]),
                "cluster_count": int(graph_run["cluster_count"]),
                "phrase_run_updated_at": graph_run["phrase_run_updated_at"],
                "updated_at": graph_run["updated_at"],
            }

    async def phrase_graph_rebuild(
        self,
        *,
        language: str | None = None,
        media_id: str | None = None,
        edge_min_score: float | None = None,
        cluster_min_score: float | None = None,
        max_neighbors: int | None = None,
        max_phrases: int | None = None,
        force_embeddings: bool = False,
    ) -> dict:
        provider = self._phrase_graph_provider()
        edge_threshold = self.phrase_graph_edge_min_score if edge_min_score is None else float(edge_min_score)
        cluster_threshold = self.phrase_graph_cluster_min_score if cluster_min_score is None else float(cluster_min_score)
        neighbor_limit = self.phrase_graph_max_neighbors if max_neighbors is None else max(1, int(max_neighbors))
        node_limit = self.phrase_graph_max_phrases if max_phrases is None else max(10, int(max_phrases))
        async with self.lock:
            scope_id, scope = self._phrase_scope(language=language, media_id=media_id)
            phrase_run = self.db.execute("SELECT * FROM corpus_phrase_runs WHERE scope_id=?", (scope_id,)).fetchone()
            if phrase_run is None:
                raise ValueError("phrase index is not built for this scope; rebuild /phrases first")
            if self._phrase_is_stale(phrase_run, language=language, media_id=media_id):
                raise ValueError("phrase index is stale; rebuild /phrases before phrase semantic graph")
            total = int(self.db.execute("SELECT COUNT(*) FROM corpus_phrases WHERE scope_id=?", (scope_id,)).fetchone()[0])
            rows = self.db.execute(
                """SELECT * FROM corpus_phrases WHERE scope_id=?
                   ORDER BY score DESC,evidence_count DESC,occurrence_count DESC,LENGTH(normalized_text) DESC LIMIT ?""",
                (scope_id, node_limit),
            ).fetchall()
            phrase_rows = [self._phrase_row_to_dict(row) for row in rows]
            phrase_run_updated_at = str(phrase_run["updated_at"])
        embeddings, generated = await self._ensure_phrase_embeddings(
            scope_id, phrase_rows, force=force_embeddings
        )
        nodes = build_phrase_semantic_nodes(phrase_rows, embeddings)
        similarities = pairwise_phrase_similarity(nodes)
        edges = build_phrase_edges(
            nodes, similarities, min_score=edge_threshold, max_neighbors=neighbor_limit
        )
        cluster_nodes = build_phrase_complete_link_clusters(
            nodes, similarities, min_score=cluster_threshold
        )
        clusters = [
            phrase_cluster_payload(
                cluster,
                similarities,
                scope_id=scope_id,
                provider_id=provider.provider_id,
                model_id=provider.model_id,
                min_score=cluster_threshold,
            )
            for cluster in cluster_nodes
        ]
        params = {
            "edge_min_score": edge_threshold,
            "cluster_min_score": cluster_threshold,
            "max_neighbors": neighbor_limit,
            "max_phrases": node_limit,
            "bounded": True,
            "cluster_policy": "complete-link",
        }
        now = utc_now_iso()
        async with self.lock:
            self.db.execute(
                "DELETE FROM corpus_phrase_graph_nodes WHERE scope_id=? AND provider_id=? AND model_id=?",
                (scope_id, provider.provider_id, provider.model_id),
            )
            self.db.execute(
                "DELETE FROM corpus_phrase_graph_edges WHERE scope_id=? AND provider_id=? AND model_id=?",
                (scope_id, provider.provider_id, provider.model_id),
            )
            self.db.execute(
                "DELETE FROM corpus_phrase_graph_clusters WHERE scope_id=? AND provider_id=? AND model_id=?",
                (scope_id, provider.provider_id, provider.model_id),
            )
            for node in nodes:
                self.db.execute(
                    """INSERT INTO corpus_phrase_graph_nodes(scope_id,provider_id,model_id,phrase_id,payload_json,updated_at)
                       VALUES(?,?,?,?,?,?)""",
                    (scope_id, provider.provider_id, provider.model_id, node.phrase_id, _json(node.to_dict()), now),
                )
            for edge in edges:
                self.db.execute(
                    """INSERT INTO corpus_phrase_graph_edges(scope_id,provider_id,model_id,left_phrase_id,right_phrase_id,score,updated_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    (
                        scope_id,
                        provider.provider_id,
                        provider.model_id,
                        edge["left_phrase_id"],
                        edge["right_phrase_id"],
                        float(edge["score"]),
                        now,
                    ),
                )
            for cluster in clusters:
                self.db.execute(
                    """INSERT INTO corpus_phrase_graph_clusters(cluster_id,scope_id,provider_id,model_id,payload_json,updated_at)
                       VALUES(?,?,?,?,?,?)""",
                    (cluster["cluster_id"], scope_id, provider.provider_id, provider.model_id, _json(cluster), now),
                )
            self.db.execute(
                """INSERT INTO corpus_phrase_graph_runs(scope_id,provider_id,model_id,phrase_run_updated_at,parameters_json,node_count,edge_count,cluster_count,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(scope_id,provider_id,model_id) DO UPDATE SET
                   phrase_run_updated_at=excluded.phrase_run_updated_at,parameters_json=excluded.parameters_json,
                   node_count=excluded.node_count,edge_count=excluded.edge_count,cluster_count=excluded.cluster_count,updated_at=excluded.updated_at""",
                (
                    scope_id,
                    provider.provider_id,
                    provider.model_id,
                    phrase_run_updated_at,
                    _json(params),
                    len(nodes),
                    len(edges),
                    len(clusters),
                    now,
                ),
            )
            self.db.commit()
        return {
            "status": "rebuilt",
            "scope_id": scope_id,
            "scope": scope,
            "provider": provider.provider_id,
            "model": provider.model_id,
            "node_count": len(nodes),
            "total_phrases": total,
            "truncated": total > node_limit,
            "edge_count": len(edges),
            "cluster_count": len(clusters),
            "generated_embeddings": generated,
            "parameters": params,
        }

    async def phrase_graph_clusters(
        self,
        *,
        language: str | None = None,
        media_id: str | None = None,
        limit: int = 100,
    ) -> dict:
        provider = self._phrase_graph_provider()
        async with self.lock:
            scope_id, scope = self._phrase_scope(language=language, media_id=media_id)
            phrase_run = self.db.execute("SELECT * FROM corpus_phrase_runs WHERE scope_id=?", (scope_id,)).fetchone()
            graph_run = self.db.execute(
                """SELECT * FROM corpus_phrase_graph_runs
                   WHERE scope_id=? AND provider_id=? AND model_id=?""",
                (scope_id, provider.provider_id, provider.model_id),
            ).fetchone()
            if graph_run is None:
                return {
                    "scope_id": scope_id,
                    "scope": scope,
                    "clusters": [],
                    "total": 0,
                    "built": False,
                    "stale": True,
                }
            rows = self.db.execute(
                """SELECT payload_json FROM corpus_phrase_graph_clusters
                   WHERE scope_id=? AND provider_id=? AND model_id=?""",
                (scope_id, provider.provider_id, provider.model_id),
            ).fetchall()
            clusters = [_loads(row["payload_json"], {}) for row in rows]
            clusters.sort(
                key=lambda item: (
                    -int(item.get("evidence_count") or 0),
                    -int(item.get("occurrence_count") or 0),
                    -int(item.get("member_count") or 0),
                    str(item.get("representative_text") or ""),
                )
            )
            return {
                "scope_id": scope_id,
                "scope": scope,
                "clusters": clusters[: max(1, min(500, int(limit)))],
                "total": len(clusters),
                "built": True,
                "stale": self._phrase_graph_is_stale(
                    graph_run, phrase_run, language=language, media_id=media_id
                ),
                "updated_at": graph_run["updated_at"],
            }

    async def phrase_graph_cluster(self, cluster_id: str) -> dict | None:
        async with self.lock:
            row = self.db.execute(
                "SELECT * FROM corpus_phrase_graph_clusters WHERE cluster_id=?", (cluster_id,)
            ).fetchone()
            if row is None:
                return None
            payload = _loads(row["payload_json"], {})
            member_ids = payload.get("member_phrase_ids") or []
            nodes: list[dict[str, Any]] = []
            if member_ids:
                placeholders = ",".join("?" for _ in member_ids)
                node_rows = self.db.execute(
                    f"""SELECT payload_json FROM corpus_phrase_graph_nodes
                        WHERE scope_id=? AND provider_id=? AND model_id=? AND phrase_id IN ({placeholders})""",
                    [row["scope_id"], row["provider_id"], row["model_id"], *member_ids],
                ).fetchall()
                nodes = [_loads(item["payload_json"], {}) for item in node_rows]
                nodes.sort(
                    key=lambda item: (
                        -int(item.get("evidence_count") or 0),
                        -int(item.get("occurrence_count") or 0),
                        str(item.get("language") or ""),
                        str(item.get("text") or ""),
                    )
                )
            edge_rows = self.db.execute(
                """SELECT left_phrase_id,right_phrase_id,score FROM corpus_phrase_graph_edges
                   WHERE scope_id=? AND provider_id=? AND model_id=?""",
                (row["scope_id"], row["provider_id"], row["model_id"]),
            ).fetchall()
            member_set = set(member_ids)
            edges = [
                {
                    "left_phrase_id": edge["left_phrase_id"],
                    "right_phrase_id": edge["right_phrase_id"],
                    "score": float(edge["score"]),
                }
                for edge in edge_rows
                if edge["left_phrase_id"] in member_set and edge["right_phrase_id"] in member_set
            ]
            return {**payload, "phrases": nodes, "edges": edges}

    async def phrase_graph_node(self, phrase_id_value: str, *, scope_id: str | None = None) -> dict | None:
        provider = self._phrase_graph_provider()
        async with self.lock:
            if scope_id:
                row = self.db.execute(
                    """SELECT * FROM corpus_phrase_graph_nodes
                       WHERE scope_id=? AND provider_id=? AND model_id=? AND phrase_id=?""",
                    (scope_id, provider.provider_id, provider.model_id, phrase_id_value),
                ).fetchone()
            else:
                row = self.db.execute(
                    """SELECT * FROM corpus_phrase_graph_nodes
                       WHERE provider_id=? AND model_id=? AND phrase_id=? ORDER BY updated_at DESC LIMIT 1""",
                    (provider.provider_id, provider.model_id, phrase_id_value),
                ).fetchone()
            if row is None:
                return None
            node = _loads(row["payload_json"], {})
            edge_rows = self.db.execute(
                """SELECT left_phrase_id,right_phrase_id,score FROM corpus_phrase_graph_edges
                   WHERE scope_id=? AND provider_id=? AND model_id=? AND (left_phrase_id=? OR right_phrase_id=?)
                   ORDER BY score DESC""",
                (row["scope_id"], row["provider_id"], row["model_id"], phrase_id_value, phrase_id_value),
            ).fetchall()
            neighbors: list[dict[str, Any]] = []
            for edge in edge_rows:
                neighbor_id = edge["right_phrase_id"] if edge["left_phrase_id"] == phrase_id_value else edge["left_phrase_id"]
                neighbor_row = self.db.execute(
                    """SELECT payload_json FROM corpus_phrase_graph_nodes
                       WHERE scope_id=? AND provider_id=? AND model_id=? AND phrase_id=?""",
                    (row["scope_id"], row["provider_id"], row["model_id"], neighbor_id),
                ).fetchone()
                if neighbor_row is not None:
                    neighbors.append({**_loads(neighbor_row["payload_json"], {}), "semantic_score": float(edge["score"])})
            node_scope_id = str(row["scope_id"])
        phrase_detail = await self.phrase(phrase_id_value, scope_id=node_scope_id)
        return {
            **node,
            "scope_id": node_scope_id,
            "phrase": phrase_detail,
            "neighbors": neighbors,
        }

    def _graph_scope(self, *, language: str | None = None, media_id: str | None = None) -> tuple[str, dict[str, Any]]:
        scope = {"language": language, "media_id": media_id}
        return graph_scope_id(language=language, media_id=media_id), scope

    def _graph_key_rows(self, *, language: str | None = None, media_id: str | None = None):
        provider = self.semantic_provider
        if provider is None:
            raise SemanticSearchUnavailable("concept graph requires a configured semantic embedding provider")
        scope_id, scope = self._graph_scope(language=language, media_id=media_id)
        run = self.db.execute(
            "SELECT * FROM corpus_graph_runs WHERE scope_id=? AND provider_id=? AND model_id=?",
            (scope_id, provider.provider_id, provider.model_id),
        ).fetchone()
        return provider, scope_id, scope, run

    def _graph_is_stale(self, run: sqlite3.Row | None, *, language: str | None = None, media_id: str | None = None) -> bool:
        if run is None:
            return True
        sql = """SELECT MAX(r.updated_at) FROM corpus_records r
                 WHERE EXISTS (SELECT 1 FROM corpus_views v WHERE v.record_id=r.record_id AND v.provenance='source')"""
        params: list[Any] = []
        if media_id:
            sql += " AND r.media_id=?"
            params.append(media_id)
        if language:
            sql += " AND EXISTS (SELECT 1 FROM corpus_views v2 WHERE v2.record_id=r.record_id AND v2.provenance='source' AND v2.language=?)"
            params.append(language)
        latest = self.db.execute(sql, params).fetchone()[0]
        return bool(latest and str(latest) > str(run["updated_at"]))

    async def graph_capabilities(self) -> dict:
        status = self._semantic_status()
        return {
            "available": self.semantic_provider is not None,
            "semantic": status,
            "clustering": "greedy-complete-link",
            "edge_policy": "top-k semantic neighbors",
            "preserve_evidence": True,
            "auto_concept_naming": False,
            "phrase_mining": False,
            "defaults": {
                "edge_min_score": self.graph_edge_min_score,
                "cluster_min_score": self.graph_cluster_min_score,
                "max_neighbors": self.graph_max_neighbors,
                "max_expressions": self.graph_max_expressions,
            },
        }

    async def graph_rebuild(
        self,
        *,
        language: str | None = None,
        media_id: str | None = None,
        edge_min_score: float | None = None,
        cluster_min_score: float | None = None,
        max_neighbors: int | None = None,
        max_expressions: int | None = None,
        force_embeddings: bool = False,
    ) -> dict:
        provider = self.semantic_provider
        if provider is None:
            raise SemanticSearchUnavailable("concept graph requires a configured semantic embedding provider")
        edge_threshold = self.graph_edge_min_score if edge_min_score is None else float(edge_min_score)
        cluster_threshold = self.graph_cluster_min_score if cluster_min_score is None else float(cluster_min_score)
        neighbor_limit = self.graph_max_neighbors if max_neighbors is None else max(1, int(max_neighbors))
        expression_limit = self.graph_max_expressions if max_expressions is None else max(10, int(max_expressions))
        if cluster_threshold < edge_threshold:
            cluster_threshold = edge_threshold

        rows, embeddings, generated = await self._ensure_semantic_embeddings(
            language=language, media_id=media_id, force=force_embeddings,
        )
        nodes = build_expression_nodes(rows, embeddings)
        total_expressions = len(nodes)
        truncated = total_expressions > expression_limit
        if truncated:
            nodes = nodes[:expression_limit]
        similarities = pairwise_similarity(nodes)
        edges = build_edges(nodes, similarities, min_score=edge_threshold, max_neighbors=neighbor_limit)
        clusters_raw = build_complete_link_clusters(nodes, similarities, min_score=cluster_threshold, min_size=2)
        scope_id, scope = self._graph_scope(language=language, media_id=media_id)
        now = utc_now_iso()
        clusters = [
            cluster_payload(
                cluster,
                similarities,
                scope_id_value=scope_id,
                provider_id=provider.provider_id,
                model_id=provider.model_id,
                min_score=cluster_threshold,
            )
            for cluster in clusters_raw
        ]
        node_by_id = {node.expression_id: node for node in nodes}

        async with self.lock:
            params = {
                "edge_min_score": edge_threshold,
                "cluster_min_score": cluster_threshold,
                "max_neighbors": neighbor_limit,
                "max_expressions": expression_limit,
                "truncated": truncated,
                "total_source_expressions": total_expressions,
            }
            self.db.execute(
                "DELETE FROM corpus_graph_expressions WHERE scope_id=? AND provider_id=? AND model_id=?",
                (scope_id, provider.provider_id, provider.model_id),
            )
            self.db.execute(
                "DELETE FROM corpus_graph_edges WHERE scope_id=? AND provider_id=? AND model_id=?",
                (scope_id, provider.provider_id, provider.model_id),
            )
            self.db.execute(
                "DELETE FROM corpus_graph_clusters WHERE scope_id=? AND provider_id=? AND model_id=?",
                (scope_id, provider.provider_id, provider.model_id),
            )
            for node in nodes:
                self.db.execute(
                    """INSERT INTO corpus_graph_expressions(scope_id,provider_id,model_id,expression_id,language,text,normalized_text,
                       evidence_count,media_count,record_ids_json,media_ids_json,view_keys_json,updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                    (
                        scope_id, provider.provider_id, provider.model_id, node.expression_id, node.language, node.text,
                        node.normalized_text, node.evidence_count, node.media_count, _json(list(node.record_ids)),
                        _json(list(node.media_ids)), _json([[a, b] for a, b in node.view_keys]), now,
                    ),
                )
            for edge in edges:
                self.db.execute(
                    """INSERT INTO corpus_graph_edges(scope_id,provider_id,model_id,left_expression_id,right_expression_id,score,updated_at)
                       VALUES(?,?,?,?,?,?,?)""",
                    (scope_id, provider.provider_id, provider.model_id, edge["left_expression_id"], edge["right_expression_id"], float(edge["score"]), now),
                )
            for cluster in clusters:
                self.db.execute(
                    "INSERT INTO corpus_graph_clusters(cluster_id,scope_id,provider_id,model_id,payload_json,updated_at) VALUES(?,?,?,?,?,?)",
                    (cluster["cluster_id"], scope_id, provider.provider_id, provider.model_id, _json(cluster), now),
                )
            self.db.execute(
                """INSERT INTO corpus_graph_runs(scope_id,provider_id,model_id,scope_json,parameters_json,expression_count,edge_count,cluster_count,updated_at)
                   VALUES(?,?,?,?,?,?,?,?,?)
                   ON CONFLICT(scope_id,provider_id,model_id) DO UPDATE SET scope_json=excluded.scope_json,parameters_json=excluded.parameters_json,
                   expression_count=excluded.expression_count,edge_count=excluded.edge_count,cluster_count=excluded.cluster_count,updated_at=excluded.updated_at""",
                (scope_id, provider.provider_id, provider.model_id, _json(scope), _json(params), len(nodes), len(edges), len(clusters), now),
            )
            self.db.commit()

        return {
            "status": "rebuilt",
            "scope_id": scope_id,
            "scope": scope,
            "provider": provider.provider_id,
            "model": provider.model_id,
            "expression_count": len(nodes),
            "total_source_expressions": total_expressions,
            "truncated": truncated,
            "edge_count": len(edges),
            "cluster_count": len(clusters),
            "generated_embeddings": generated,
            "parameters": params,
        }

    def _graph_expression_row_to_dict(self, row: sqlite3.Row) -> dict[str, Any]:
        return {
            "expression_id": row["expression_id"],
            "language": row["language"],
            "text": row["text"],
            "normalized_text": row["normalized_text"],
            "evidence_count": int(row["evidence_count"]),
            "media_count": int(row["media_count"]),
            "record_ids": _loads(row["record_ids_json"], []),
            "media_ids": _loads(row["media_ids_json"], []),
            "view_keys": _loads(row["view_keys_json"], []),
        }

    async def graph_status(self, *, language: str | None = None, media_id: str | None = None) -> dict:
        async with self.lock:
            provider, scope_id, scope, run = self._graph_key_rows(language=language, media_id=media_id)
            if run is None:
                return {"available": True, "built": False, "stale": True, "scope_id": scope_id, "scope": scope,
                        "provider": provider.provider_id, "model": provider.model_id}
            return {
                "available": True,
                "built": True,
                "stale": self._graph_is_stale(run, language=language, media_id=media_id),
                "scope_id": scope_id,
                "scope": _loads(run["scope_json"], scope),
                "provider": provider.provider_id,
                "model": provider.model_id,
                "parameters": _loads(run["parameters_json"], {}),
                "expression_count": int(run["expression_count"]),
                "edge_count": int(run["edge_count"]),
                "cluster_count": int(run["cluster_count"]),
                "updated_at": run["updated_at"],
            }

    async def graph_clusters(
        self,
        *,
        language: str | None = None,
        media_id: str | None = None,
        limit: int = 100,
    ) -> dict:
        async with self.lock:
            provider, scope_id, scope, run = self._graph_key_rows(language=language, media_id=media_id)
            if run is None:
                return {"scope_id": scope_id, "scope": scope, "clusters": [], "total": 0, "built": False, "stale": True}
            rows = self.db.execute(
                "SELECT payload_json FROM corpus_graph_clusters WHERE scope_id=? AND provider_id=? AND model_id=?",
                (scope_id, provider.provider_id, provider.model_id),
            ).fetchall()
            clusters = [_loads(row["payload_json"], {}) for row in rows]
            clusters.sort(key=lambda item: (-int(item.get("evidence_count") or 0), -int(item.get("member_count") or 0), str(item.get("representative_text") or "")))
            return {
                "scope_id": scope_id,
                "scope": _loads(run["scope_json"], scope),
                "clusters": clusters[: max(1, min(500, int(limit)))],
                "total": len(clusters),
                "built": True,
                "stale": self._graph_is_stale(run, language=language, media_id=media_id),
                "updated_at": run["updated_at"],
            }

    async def graph_cluster(self, cluster_id: str) -> dict | None:
        async with self.lock:
            row = self.db.execute("SELECT * FROM corpus_graph_clusters WHERE cluster_id=?", (cluster_id,)).fetchone()
            if row is None:
                return None
            payload = _loads(row["payload_json"], {})
            member_ids = payload.get("member_expression_ids") or []
            expressions: list[dict[str, Any]] = []
            if member_ids:
                placeholders = ",".join("?" for _ in member_ids)
                rows = self.db.execute(
                    f"""SELECT * FROM corpus_graph_expressions WHERE scope_id=? AND provider_id=? AND model_id=?
                        AND expression_id IN ({placeholders})""",
                    [row["scope_id"], row["provider_id"], row["model_id"], *member_ids],
                ).fetchall()
                expressions = [self._graph_expression_row_to_dict(item) for item in rows]
                expressions.sort(key=lambda item: (-item["evidence_count"], item["language"], item["text"]))
            edges = self.db.execute(
                """SELECT left_expression_id,right_expression_id,score FROM corpus_graph_edges
                   WHERE scope_id=? AND provider_id=? AND model_id=?""",
                (row["scope_id"], row["provider_id"], row["model_id"]),
            ).fetchall()
            member_set = set(member_ids)
            cluster_edges = [
                {"left_expression_id": item["left_expression_id"], "right_expression_id": item["right_expression_id"], "score": float(item["score"])}
                for item in edges
                if item["left_expression_id"] in member_set and item["right_expression_id"] in member_set
            ]
            return {**payload, "expressions": expressions, "edges": cluster_edges}

    async def graph_expression(self, expression_id: str, *, scope_id: str | None = None) -> dict | None:
        async with self.lock:
            provider = self.semantic_provider
            if provider is None:
                raise SemanticSearchUnavailable("concept graph requires a configured semantic embedding provider")
            if scope_id:
                row = self.db.execute(
                    "SELECT * FROM corpus_graph_expressions WHERE scope_id=? AND provider_id=? AND model_id=? AND expression_id=?",
                    (scope_id, provider.provider_id, provider.model_id, expression_id),
                ).fetchone()
            else:
                row = self.db.execute(
                    """SELECT * FROM corpus_graph_expressions WHERE provider_id=? AND model_id=? AND expression_id=?
                       ORDER BY updated_at DESC LIMIT 1""",
                    (provider.provider_id, provider.model_id, expression_id),
                ).fetchone()
            if row is None:
                return None
            expression = self._graph_expression_row_to_dict(row)
            records = []
            for record_id in expression["record_ids"]:
                record_row = self.db.execute("SELECT * FROM corpus_records WHERE record_id=?", (record_id,)).fetchone()
                if record_row is not None:
                    records.append(self._row_to_record(record_row).to_dict())
            edge_rows = self.db.execute(
                """SELECT left_expression_id,right_expression_id,score FROM corpus_graph_edges
                   WHERE scope_id=? AND provider_id=? AND model_id=? AND (left_expression_id=? OR right_expression_id=?)
                   ORDER BY score DESC""",
                (row["scope_id"], row["provider_id"], row["model_id"], expression_id, expression_id),
            ).fetchall()
            neighbors = []
            for edge in edge_rows:
                neighbor_id = edge["right_expression_id"] if edge["left_expression_id"] == expression_id else edge["left_expression_id"]
                neighbor_row = self.db.execute(
                    """SELECT * FROM corpus_graph_expressions WHERE scope_id=? AND provider_id=? AND model_id=? AND expression_id=?""",
                    (row["scope_id"], row["provider_id"], row["model_id"], neighbor_id),
                ).fetchone()
                if neighbor_row is not None:
                    neighbors.append({**self._graph_expression_row_to_dict(neighbor_row), "score": float(edge["score"])})
            return {**expression, "scope_id": row["scope_id"], "records": records, "neighbors": neighbors}

    def _literal_candidate_record_ids(self, needle: str, language: str | None, media_id: str | None) -> set[str]:
        params: list[Any] = []
        if self._fts_available() and len(needle) >= 3:
            escaped = needle.replace('"', '""')
            sql = "SELECT DISTINCT f.record_id FROM corpus_fts f JOIN corpus_records r ON r.record_id=f.record_id WHERE corpus_fts MATCH ?"
            params.append(f'"{escaped}"')
            if language:
                sql += " AND f.language=?"
                params.append(language)
            if media_id:
                sql += " AND r.media_id=?"
                params.append(media_id)
            try:
                return {row[0] for row in self.db.execute(sql, params)}
            except sqlite3.OperationalError:
                pass
        sql = "SELECT DISTINCT v.record_id FROM corpus_views v JOIN corpus_records r ON r.record_id=v.record_id WHERE v.normalized_text LIKE ?"
        params = [f"%{needle}%"]
        if language:
            sql += " AND v.language=?"
            params.append(language)
        if media_id:
            sql += " AND r.media_id=?"
            params.append(media_id)
        return {row[0] for row in self.db.execute(sql, params)}

    def _reading_candidate_record_ids(self, needle: str, language: str | None, media_id: str | None) -> set[str]:
        sql = """SELECT DISTINCT t.record_id FROM corpus_search_terms t
                 JOIN corpus_records r ON r.record_id=t.record_id
                 WHERE t.kind='reading' AND t.normalized_term LIKE ?"""
        params: list[Any] = [f"%{needle}%"]
        if language:
            sql += " AND t.language=?"
            params.append(language)
        if media_id:
            sql += " AND r.media_id=?"
            params.append(media_id)
        return {row[0] for row in self.db.execute(sql, params)}

    def _match_view_against_plan(self, view: dict[str, Any], plan) -> dict[str, Any] | None:
        text = str(view.get("text") or "")
        normalized = _normalized_search_text(text)
        reading_values = reading_aliases_from_metadata(text, view.get("metadata") or {})
        folded_readings = [(alias, _normalized_search_text(kana_fold(alias))) for alias in reading_values]
        best: dict[str, Any] | None = None
        for term in plan.terms:
            matched_surface = None
            if term.kind in {"literal", "morphology"}:
                if term.normalized in normalized:
                    matched_surface = term.text
            elif term.kind == "reading":
                for alias, folded in folded_readings:
                    if term.normalized in folded:
                        matched_surface = alias
                        break
            if matched_surface is None:
                continue
            item = {**view, "match_kind": term.kind, "matched_term": matched_surface, "match_note": term.note, "match_score": term.weight}
            if (
                best is None
                or item["match_score"] > best["match_score"]
                or (item["match_score"] == best["match_score"] and len(str(item["matched_term"])) > len(str(best.get("matched_term") or "")))
            ):
                best = item
        return best

    async def search(
        self,
        query: str,
        *,
        language: str | None = None,
        media_id: str | None = None,
        modality: str | None = None,
        origin_kind: str | None = None,
        mode: str = "auto",
        analyzer: str | None = None,
        limit: int = 100,
        min_score: float | None = None,
    ) -> dict:
        normalized_mode = str(mode or "auto").strip().lower()
        if normalized_mode == "semantic":
            return await self._semantic_search(
                query,
                language=language,
                media_id=media_id,
                modality=modality,
                origin_kind=origin_kind,
                limit=limit,
                min_score=min_score,
            )
        if normalized_mode == "hybrid":
            precision = await self.search(
                query,
                language=language,
                media_id=media_id,
                modality=modality,
                origin_kind=origin_kind,
                mode="auto",
                analyzer=analyzer,
                limit=max(limit, 200),
            )
            try:
                semantic = await self._semantic_search(
                    query,
                    language=language,
                    media_id=media_id,
                    modality=modality,
                    origin_kind=origin_kind,
                    limit=max(limit, 200),
                    min_score=min_score,
                )
            except SemanticSearchUnavailable as exc:
                precision["search_plan"] = {
                    "mode": "hybrid",
                    "precision": precision.get("search_plan"),
                    "semantic": {"available": False, "reason": str(exc)},
                }
                precision["semantic_degraded"] = True
                precision["expressions"] = self._expression_groups(precision.get("records") or [])
                return precision
            return self._merge_search_results(precision, semantic, limit=limit)
        plan = build_query_plan(query, mode=normalized_mode, language=language, analyzer_name=analyzer)
        if not plan.terms:
            return {"query": query, "search_plan": plan.to_dict(), "records": [], "media": [], "variants": [], "total_records": 0, "total_media": 0}
        async with self.lock:
            ids: set[str] = set()
            for term in plan.terms:
                if term.kind == "reading":
                    ids.update(self._reading_candidate_record_ids(term.normalized, language, media_id))
                else:
                    ids.update(self._literal_candidate_record_ids(term.normalized, language, media_id))
            matches: list[tuple[dict, list[dict[str, Any]], int]] = []
            variant_counts: dict[tuple[str, str], int] = {}
            for record_id in ids:
                row = self.db.execute("SELECT * FROM corpus_records WHERE record_id=?", (record_id,)).fetchone()
                if row is None:
                    continue
                record = self._row_to_record(row).to_dict()
                meta = record.get("metadata") or {}
                if modality and modality not in set(meta.get("evidence_modalities") or []):
                    continue
                if origin_kind and origin_kind not in set(meta.get("evidence_origins") or []):
                    continue
                matched_views: list[dict[str, Any]] = []
                for view in record.get("language_views") or []:
                    if language and view.get("language") != language:
                        continue
                    matched = self._match_view_against_plan(view, plan)
                    if matched:
                        matched_views.append(matched)
                        key = (str(matched.get("matched_term") or ""), str(matched.get("match_kind") or "literal"))
                        variant_counts[key] = variant_counts.get(key, 0) + 1
                if matched_views:
                    matched_views.sort(key=lambda item: (-int(item.get("match_score") or 0), item.get("language") or ""))
                    matches.append((record, matched_views, int(matched_views[0].get("match_score") or 0)))
            matches.sort(key=lambda item: (item[2], item[0].get("updated_at") or ""), reverse=True)
            total_records = len(matches)
            selected = matches[: max(1, min(500, int(limit)))]
            media_counts: dict[str, int] = {}
            for record, _, _ in matches:
                mid = record["media_id"]
                media_counts[mid] = media_counts.get(mid, 0) + 1
            summaries = []
            for mid, count in sorted(media_counts.items(), key=lambda item: (-item[1], item[0])):
                row = self.db.execute("SELECT * FROM media_assets WHERE media_id=?", (mid,)).fetchone()
                if row:
                    asset = self._row_to_media(row)
                    summaries.append({"media_id": mid, "title": asset.title, "source": asset.source, "match_count": count})
            variants = [
                {"surface": surface, "match_kind": kind, "count": count}
                for (surface, kind), count in sorted(variant_counts.items(), key=lambda item: (-item[1], item[0][0]))
            ]
            return {
                "query": query,
                "search_plan": plan.to_dict(),
                "records": [{**record, "matched_views": views, "search_score": score} for record, views, score in selected],
                "media": summaries,
                "variants": variants,
                "expressions": self._expression_groups([{**record, "matched_views": views, "search_score": score} for record, views, score in selected]),
                "total_records": total_records,
                "total_media": len(media_counts),
            }

    async def search_capabilities(self) -> dict:
        payload = search_capabilities()
        payload["modes"] = list(dict.fromkeys([*payload.get("modes", []), "semantic", "hybrid"]))
        payload["semantic_search"] = self.semantic_provider is not None
        payload["semantic"] = self._semantic_status()
        return payload

    async def set_collections(self, media_id: str, collections: tuple[str, ...]) -> MediaAsset | None:
        async with self.lock:
            row = self.db.execute("SELECT * FROM media_assets WHERE media_id=?", (media_id,)).fetchone()
            if row is None:
                return None
            asset = self._row_to_media(row)
            asset.collections = tuple(dict.fromkeys(item.strip() for item in collections if item.strip()))
            asset.touch()
            self.db.execute("UPDATE media_assets SET updated_at=?, collections_json=? WHERE media_id=?",
                            (asset.updated_at, _json(list(asset.collections)), media_id))
            self.db.commit()
            return asset
