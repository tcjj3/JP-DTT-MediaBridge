from __future__ import annotations

from dataclasses import dataclass
import hashlib
from typing import Any

import numpy as np


@dataclass(frozen=True)
class PhraseSemanticNode:
    phrase_id: str
    language: str
    text: str
    normalized_text: str
    occurrence_count: int
    evidence_count: int
    media_count: int
    record_ids: tuple[str, ...]
    media_ids: tuple[str, ...]
    extractor_ids: tuple[str, ...]
    kinds: tuple[str, ...]
    score: float
    metadata: dict[str, Any]
    vector: np.ndarray

    def to_dict(self) -> dict[str, Any]:
        return {
            "phrase_id": self.phrase_id,
            "language": self.language,
            "text": self.text,
            "normalized_text": self.normalized_text,
            "occurrence_count": self.occurrence_count,
            "evidence_count": self.evidence_count,
            "media_count": self.media_count,
            "record_ids": list(self.record_ids),
            "media_ids": list(self.media_ids),
            "extractor_ids": list(self.extractor_ids),
            "kinds": list(self.kinds),
            "score": round(float(self.score), 6),
            "metadata": dict(self.metadata),
        }


def phrase_cluster_id(scope_id: str, provider_id: str, model_id: str, member_ids: list[str]) -> str:
    payload = "\n".join(["phrase-graph", scope_id, provider_id, model_id, *sorted(member_ids)]).encode(
        "utf-8", errors="replace"
    )
    return "phrase-concept-" + hashlib.sha256(payload).hexdigest()[:24]


def build_phrase_semantic_nodes(
    rows: list[dict[str, Any]],
    embeddings: dict[str, np.ndarray],
) -> list[PhraseSemanticNode]:
    nodes: list[PhraseSemanticNode] = []
    for row in rows:
        phrase_id = str(row.get("phrase_id") or "")
        vector = embeddings.get(phrase_id)
        if not phrase_id or vector is None:
            continue
        arr = np.asarray(vector, dtype=np.float32).reshape(-1)
        if not arr.size:
            continue
        norm = float(np.linalg.norm(arr))
        if norm <= 1e-12:
            continue
        arr = arr / norm
        nodes.append(
            PhraseSemanticNode(
                phrase_id=phrase_id,
                language=str(row.get("language") or "und"),
                text=str(row.get("text") or ""),
                normalized_text=str(row.get("normalized_text") or ""),
                occurrence_count=int(row.get("occurrence_count") or 0),
                evidence_count=int(row.get("evidence_count") or 0),
                media_count=int(row.get("media_count") or 0),
                record_ids=tuple(row.get("record_ids") or ()),
                media_ids=tuple(row.get("media_ids") or ()),
                extractor_ids=tuple(row.get("extractor_ids") or ()),
                kinds=tuple(row.get("kinds") or ()),
                score=float(row.get("score") or 0.0),
                metadata=dict(row.get("metadata") or {}),
                vector=arr.astype(np.float32, copy=False),
            )
        )
    nodes.sort(
        key=lambda node: (
            -node.evidence_count,
            -node.occurrence_count,
            -node.media_count,
            node.language,
            node.text,
        )
    )
    return nodes


def pairwise_phrase_similarity(nodes: list[PhraseSemanticNode]) -> dict[tuple[str, str], float]:
    result: dict[tuple[str, str], float] = {}
    for index, left in enumerate(nodes):
        for right in nodes[index + 1 :]:
            if left.vector.size != right.vector.size:
                continue
            key = tuple(sorted((left.phrase_id, right.phrase_id)))
            result[key] = float(np.dot(left.vector, right.vector))
    return result


def build_phrase_edges(
    nodes: list[PhraseSemanticNode],
    similarities: dict[tuple[str, str], float],
    *,
    min_score: float,
    max_neighbors: int,
) -> list[dict[str, Any]]:
    by_node: dict[str, list[tuple[float, str]]] = {node.phrase_id: [] for node in nodes}
    for (left_id, right_id), score in similarities.items():
        if score < min_score:
            continue
        by_node.setdefault(left_id, []).append((score, right_id))
        by_node.setdefault(right_id, []).append((score, left_id))
    allowed: set[tuple[str, str]] = set()
    for phrase_id, neighbors in by_node.items():
        neighbors.sort(key=lambda item: (-item[0], item[1]))
        for _, other_id in neighbors[: max(1, int(max_neighbors))]:
            allowed.add(tuple(sorted((phrase_id, other_id))))
    edges = [
        {
            "left_phrase_id": left,
            "right_phrase_id": right,
            "score": round(float(similarities[(left, right)]), 6),
        }
        for left, right in sorted(allowed)
    ]
    edges.sort(key=lambda item: (-float(item["score"]), item["left_phrase_id"], item["right_phrase_id"]))
    return edges


def _similarity(similarities: dict[tuple[str, str], float], left_id: str, right_id: str) -> float:
    if left_id == right_id:
        return 1.0
    return float(similarities.get(tuple(sorted((left_id, right_id))), -1.0))


def build_phrase_complete_link_clusters(
    nodes: list[PhraseSemanticNode],
    similarities: dict[tuple[str, str], float],
    *,
    min_score: float,
    min_size: int = 2,
) -> list[list[PhraseSemanticNode]]:
    """Greedy complete-link clusters for phrase semantics.

    Semantic adjacency may be transitive; concept membership is deliberately not.
    A phrase can join a cluster only when it clears the threshold against every
    existing member, preventing A~B, B~C from silently becoming A~B~C when A~C
    is weak.
    """

    clusters: list[list[PhraseSemanticNode]] = []
    ordered = sorted(
        nodes,
        key=lambda node: (
            -node.evidence_count,
            -node.occurrence_count,
            -node.media_count,
            node.language,
            node.text,
        ),
    )
    for node in ordered:
        candidates: list[tuple[float, int]] = []
        for index, cluster in enumerate(clusters):
            scores = [_similarity(similarities, node.phrase_id, member.phrase_id) for member in cluster]
            if scores and min(scores) >= min_score:
                candidates.append((sum(scores) / len(scores), index))
        if candidates:
            _, selected_index = max(candidates, key=lambda item: (item[0], -item[1]))
            clusters[selected_index].append(node)
        else:
            clusters.append([node])
    return [cluster for cluster in clusters if len(cluster) >= max(2, int(min_size))]


def representative_phrase(
    cluster: list[PhraseSemanticNode], similarities: dict[tuple[str, str], float]
) -> PhraseSemanticNode:
    if len(cluster) == 1:
        return cluster[0]
    best: tuple[float, int, int, int, str, PhraseSemanticNode] | None = None
    for node in cluster:
        scores = [
            _similarity(similarities, node.phrase_id, other.phrase_id)
            for other in cluster
            if other.phrase_id != node.phrase_id
        ]
        centrality = sum(scores) / max(1, len(scores))
        candidate = (
            centrality,
            node.evidence_count,
            node.occurrence_count,
            node.media_count,
            node.text,
            node,
        )
        if best is None or candidate[:5] > best[:5]:
            best = candidate
    assert best is not None
    return best[5]


def phrase_cluster_payload(
    cluster: list[PhraseSemanticNode],
    similarities: dict[tuple[str, str], float],
    *,
    scope_id: str,
    provider_id: str,
    model_id: str,
    min_score: float,
) -> dict[str, Any]:
    representative = representative_phrase(cluster, similarities)
    member_ids = sorted(node.phrase_id for node in cluster)
    pair_scores: list[float] = []
    for index, left in enumerate(cluster):
        for right in cluster[index + 1 :]:
            pair_scores.append(_similarity(similarities, left.phrase_id, right.phrase_id))
    return {
        "cluster_id": phrase_cluster_id(scope_id, provider_id, model_id, member_ids),
        "scope_id": scope_id,
        "provider_id": provider_id,
        "model_id": model_id,
        "relation": "phrase_semantic_neighborhood",
        "label_strategy": "representative_phrase",
        "automatic_concept_naming": False,
        "representative_phrase_id": representative.phrase_id,
        "representative_text": representative.text,
        "representative_language": representative.language,
        "member_phrase_ids": member_ids,
        "member_count": len(cluster),
        "occurrence_count": sum(node.occurrence_count for node in cluster),
        "evidence_count": sum(node.evidence_count for node in cluster),
        "media_count": len({media_id for node in cluster for media_id in node.media_ids}),
        "languages": sorted({node.language for node in cluster}),
        "kinds": sorted({kind for node in cluster for kind in node.kinds}),
        "min_pair_score": round(min(pair_scores) if pair_scores else 1.0, 6),
        "avg_pair_score": round(sum(pair_scores) / len(pair_scores) if pair_scores else 1.0, 6),
        "threshold": float(min_score),
    }
