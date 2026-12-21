from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Any

import numpy as np

from app.corpus.search import normalize_search_text


@dataclass(frozen=True)
class ExpressionNode:
    expression_id: str
    language: str
    text: str
    normalized_text: str
    record_ids: tuple[str, ...]
    media_ids: tuple[str, ...]
    view_keys: tuple[tuple[str, str], ...]
    evidence_count: int
    media_count: int
    vector: np.ndarray

    def to_dict(self) -> dict[str, Any]:
        return {
            "expression_id": self.expression_id,
            "language": self.language,
            "text": self.text,
            "normalized_text": self.normalized_text,
            "record_ids": list(self.record_ids),
            "media_ids": list(self.media_ids),
            "view_keys": [[record_id, view_id] for record_id, view_id in self.view_keys],
            "evidence_count": self.evidence_count,
            "media_count": self.media_count,
        }


def expression_id(language: str, normalized_text: str) -> str:
    payload = f"{language}\n{normalized_text}".encode("utf-8", errors="replace")
    return "expr-" + hashlib.sha256(payload).hexdigest()[:24]


def cluster_id(scope_id: str, provider_id: str, model_id: str, member_ids: list[str]) -> str:
    payload = "\n".join([scope_id, provider_id, model_id, *sorted(member_ids)]).encode("utf-8", errors="replace")
    return "concept-" + hashlib.sha256(payload).hexdigest()[:24]


def scope_id(*, language: str | None = None, media_id: str | None = None) -> str:
    language_key = str(language or "*")
    media_key = str(media_id or "*")
    payload = f"language={language_key}\nmedia={media_key}".encode("utf-8", errors="replace")
    return "scope-" + hashlib.sha256(payload).hexdigest()[:16]


def build_expression_nodes(
    rows: list[dict[str, Any]],
    embeddings: dict[tuple[str, str], np.ndarray],
) -> list[ExpressionNode]:
    grouped: dict[tuple[str, str], dict[str, Any]] = {}
    for row in rows:
        if str(row.get("provenance") or "") != "source":
            continue
        text = str(row.get("text") or "").strip()
        language = str(row.get("language") or "und")
        normalized = normalize_search_text(text)
        if not normalized:
            continue
        vector = embeddings.get((str(row.get("record_id") or ""), str(row.get("view_id") or "")))
        if vector is None or np.asarray(vector).size == 0:
            continue
        key = (language, normalized)
        item = grouped.setdefault(
            key,
            {
                "texts": [],
                "record_ids": set(),
                "media_ids": set(),
                "view_keys": [],
                "vectors": [],
            },
        )
        item["texts"].append(text)
        item["record_ids"].add(str(row.get("record_id") or ""))
        item["media_ids"].add(str(row.get("media_id") or ""))
        item["view_keys"].append((str(row.get("record_id") or ""), str(row.get("view_id") or "")))
        item["vectors"].append(np.asarray(vector, dtype=np.float32).reshape(-1))

    result: list[ExpressionNode] = []
    for (language, normalized), item in grouped.items():
        vectors = [v for v in item["vectors"] if v.size]
        if not vectors:
            continue
        dims = {int(v.size) for v in vectors}
        if len(dims) != 1:
            continue
        avg = np.mean(np.stack(vectors, axis=0), axis=0).astype(np.float32, copy=False)
        norm = float(np.linalg.norm(avg))
        if norm <= 1e-12:
            continue
        avg = avg / norm
        # Prefer the most frequent surface form; tie-break by shortest text then lexical order.
        counts: dict[str, int] = {}
        for text in item["texts"]:
            counts[text] = counts.get(text, 0) + 1
        display = sorted(counts, key=lambda text: (-counts[text], len(text), text))[0]
        record_ids = tuple(sorted(rid for rid in item["record_ids"] if rid))
        media_ids = tuple(sorted(mid for mid in item["media_ids"] if mid))
        result.append(
            ExpressionNode(
                expression_id=expression_id(language, normalized),
                language=language,
                text=display,
                normalized_text=normalized,
                record_ids=record_ids,
                media_ids=media_ids,
                view_keys=tuple(sorted(item["view_keys"])),
                evidence_count=len(record_ids),
                media_count=len(media_ids),
                vector=avg,
            )
        )
    result.sort(key=lambda node: (-node.evidence_count, node.language, node.text))
    return result


def pairwise_similarity(nodes: list[ExpressionNode]) -> dict[tuple[str, str], float]:
    result: dict[tuple[str, str], float] = {}
    for i, left in enumerate(nodes):
        for right in nodes[i + 1:]:
            if left.vector.size != right.vector.size:
                continue
            score = float(np.dot(left.vector, right.vector))
            key = tuple(sorted((left.expression_id, right.expression_id)))
            result[key] = score
    return result


def build_edges(
    nodes: list[ExpressionNode],
    similarities: dict[tuple[str, str], float],
    *,
    min_score: float,
    max_neighbors: int,
) -> list[dict[str, Any]]:
    by_node: dict[str, list[tuple[float, str]]] = {node.expression_id: [] for node in nodes}
    for (left_id, right_id), score in similarities.items():
        if score < min_score:
            continue
        by_node.setdefault(left_id, []).append((score, right_id))
        by_node.setdefault(right_id, []).append((score, left_id))
    allowed: set[tuple[str, str]] = set()
    for node_id, neighbors in by_node.items():
        neighbors.sort(key=lambda item: (-item[0], item[1]))
        for score, other in neighbors[: max(1, int(max_neighbors))]:
            allowed.add(tuple(sorted((node_id, other))))
    edges = [
        {"left_expression_id": left, "right_expression_id": right, "score": round(float(similarities[(left, right)]), 6)}
        for left, right in sorted(allowed)
    ]
    edges.sort(key=lambda item: (-float(item["score"]), item["left_expression_id"], item["right_expression_id"]))
    return edges


def _similarity(similarities: dict[tuple[str, str], float], left_id: str, right_id: str) -> float:
    if left_id == right_id:
        return 1.0
    return float(similarities.get(tuple(sorted((left_id, right_id))), -1.0))


def build_complete_link_clusters(
    nodes: list[ExpressionNode],
    similarities: dict[tuple[str, str], float],
    *,
    min_score: float,
    min_size: int = 2,
) -> list[list[ExpressionNode]]:
    """Greedy complete-link clustering.

    A node may join a cluster only when it clears the threshold against every
    existing member. This deliberately prevents A~B, B~C from automatically
    collapsing A/B/C when A~C is weak.
    """
    clusters: list[list[ExpressionNode]] = []
    ordered = sorted(nodes, key=lambda node: (-node.evidence_count, -node.media_count, node.language, node.text))
    for node in ordered:
        candidates: list[tuple[float, int]] = []
        for index, cluster in enumerate(clusters):
            scores = [_similarity(similarities, node.expression_id, member.expression_id) for member in cluster]
            if scores and min(scores) >= min_score:
                candidates.append((sum(scores) / len(scores), index))
        if candidates:
            _, index = max(candidates, key=lambda item: (item[0], -item[1]))
            clusters[index].append(node)
        else:
            clusters.append([node])
    return [cluster for cluster in clusters if len(cluster) >= max(2, int(min_size))]


def representative_node(cluster: list[ExpressionNode], similarities: dict[tuple[str, str], float]) -> ExpressionNode:
    if len(cluster) == 1:
        return cluster[0]
    best: tuple[float, int, int, str, ExpressionNode] | None = None
    for node in cluster:
        scores = [_similarity(similarities, node.expression_id, other.expression_id) for other in cluster if other.expression_id != node.expression_id]
        centrality = sum(scores) / max(1, len(scores))
        candidate = (centrality, node.evidence_count, node.media_count, node.text, node)
        if best is None or candidate[:4] > best[:4]:
            best = candidate
    assert best is not None
    return best[4]


def cluster_payload(
    cluster: list[ExpressionNode],
    similarities: dict[tuple[str, str], float],
    *,
    scope_id_value: str,
    provider_id: str,
    model_id: str,
    min_score: float,
) -> dict[str, Any]:
    representative = representative_node(cluster, similarities)
    member_ids = sorted(node.expression_id for node in cluster)
    pair_scores: list[float] = []
    for i, left in enumerate(cluster):
        for right in cluster[i + 1:]:
            pair_scores.append(_similarity(similarities, left.expression_id, right.expression_id))
    return {
        "cluster_id": cluster_id(scope_id_value, provider_id, model_id, member_ids),
        "scope_id": scope_id_value,
        "provider_id": provider_id,
        "model_id": model_id,
        "relation": "semantic_neighborhood",
        "label_strategy": "representative_expression",
        "representative_expression_id": representative.expression_id,
        "representative_text": representative.text,
        "representative_language": representative.language,
        "member_expression_ids": member_ids,
        "member_count": len(cluster),
        "evidence_count": sum(node.evidence_count for node in cluster),
        "media_count": len({media_id for node in cluster for media_id in node.media_ids}),
        "languages": sorted({node.language for node in cluster}),
        "min_pair_score": round(min(pair_scores) if pair_scores else 1.0, 6),
        "avg_pair_score": round(sum(pair_scores) / len(pair_scores) if pair_scores else 1.0, 6),
        "threshold": float(min_score),
    }
