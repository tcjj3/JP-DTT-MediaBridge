from __future__ import annotations

from typing import Any

from fastapi import APIRouter, HTTPException, Query, Request
from pydantic import BaseModel, Field

from app.corpus.semantic import SemanticSearchUnavailable


router = APIRouter(prefix="/api/v1/corpus", tags=["corpus"])


class UpdateMediaAssetRequest(BaseModel):
    collections: list[str] | None = None


class CreatePracticeFromCorpusRequest(BaseModel):
    title: str | None = None
    tags: list[str] = Field(default_factory=list)
    note: str | None = None


class PromoteCorpusSelectionRequest(BaseModel):
    session_id: str
    unit_id: str | None = None
    association_id: str | None = None


class SemanticReindexRequest(BaseModel):
    media_id: str | None = None
    language: str | None = None
    force: bool = False


class GraphRebuildRequest(BaseModel):
    language: str | None = None
    media_id: str | None = None
    edge_min_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    cluster_min_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    max_neighbors: int | None = Field(default=None, ge=1, le=100)
    max_expressions: int | None = Field(default=None, ge=10, le=20000)
    force_embeddings: bool = False


class PhraseRebuildRequest(BaseModel):
    language: str | None = None
    media_id: str | None = None
    extractor_ids: list[str] | None = None
    repeat_min_occurrences: int | None = Field(default=None, ge=2, le=100)
    repeat_min_chars: int | None = Field(default=None, ge=2, le=32)
    repeat_max_chars: int | None = Field(default=None, ge=2, le=64)
    max_phrases: int | None = Field(default=None, ge=10, le=20000)


class PhraseGraphRebuildRequest(BaseModel):
    language: str | None = None
    media_id: str | None = None
    edge_min_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    cluster_min_score: float | None = Field(default=None, ge=-1.0, le=1.0)
    max_neighbors: int | None = Field(default=None, ge=1, le=100)
    max_phrases: int | None = Field(default=None, ge=10, le=20000)
    force_embeddings: bool = False


def get_store(request: Request):
    return request.app.state.corpus_store


def get_language_manager(request: Request):
    return request.app.state.language_manager


@router.post("/promote")
async def promote_corpus_selection(payload: PromoteCorpusSelectionRequest, request: Request):
    """Promote one live selected/session observation into durable Corpus storage.

    ``selected`` sessions intentionally do not auto-index. This endpoint closes
    that loop by persisting only the unit/association the user explicitly chose.
    """
    session = await get_language_manager(request).get(payload.session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Media session not found")

    unit_id = str(payload.unit_id or "").strip() or None
    if payload.association_id:
        group = session.association_groups.get(str(payload.association_id))
        if group is None:
            raise HTTPException(status_code=404, detail="AssociationGroup not found")
        unit_id = group.preferred_unit_id or next(iter(group.member_unit_ids), None)
    if unit_id is None:
        # Use the latest final active evidence as a convenience for UI/extension
        # callers. Association preference is respected if one exists.
        for candidate_id in reversed(session.media_final_order):
            unit = session.media_unit_store.get(candidate_id)
            if unit is None or unit.stability != "final" or unit.metadata.get("active") is False:
                continue
            assoc_id = session.association_by_unit.get(candidate_id)
            group = session.association_groups.get(assoc_id) if assoc_id else None
            unit_id = (group.preferred_unit_id if group else None) or candidate_id
            break
    if unit_id is None:
        raise HTTPException(status_code=422, detail="No final media evidence is available to promote")

    try:
        record = await get_store(request).promote_from_session(session, unit_id)
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    if record is None:
        raise HTTPException(status_code=409, detail="Selected evidence could not be promoted")
    media = await get_store(request).get_media(record.media_id)
    return {
        "status": "promoted",
        "record": record.to_dict(),
        "media": None if media is None else {key: value for key, value in media.items() if key != "records"},
        "session_index_mode": session.corpus_index_mode,
        "retention": "library",
    }


@router.get("/media")
async def list_corpus_media(request: Request):
    return {"media": await get_store(request).list_media()}


@router.get("/stats")
async def corpus_stats(request: Request):
    return await get_store(request).stats()


@router.get("/search/capabilities")
async def corpus_search_capabilities(request: Request):
    return await get_store(request).search_capabilities()


@router.get("/media/{media_id}")
async def get_corpus_media(media_id: str, request: Request):
    asset = await get_store(request).get_media(media_id)
    if asset is None:
        raise HTTPException(status_code=404, detail="Media asset not found")
    return asset


@router.patch("/media/{media_id}")
async def patch_corpus_media(media_id: str, payload: UpdateMediaAssetRequest, request: Request):
    if payload.collections is None:
        asset = await get_store(request).get_media(media_id)
        if asset is None:
            raise HTTPException(status_code=404, detail="Media asset not found")
        return {"status": "unchanged", "media": asset}
    updated = await get_store(request).set_collections(media_id, tuple(payload.collections))
    if updated is None:
        raise HTTPException(status_code=404, detail="Media asset not found")
    return {"status": "updated", "media": updated.to_dict()}


@router.get("/records/{record_id}")
async def get_corpus_record(record_id: str, request: Request):
    record = await get_store(request).get_record(record_id)
    if record is None:
        raise HTTPException(status_code=404, detail="Corpus record not found")
    return record


@router.get("/search")
async def search_corpus(
    request: Request,
    q: str = Query(min_length=1),
    language: str | None = None,
    media_id: str | None = None,
    modality: str | None = None,
    origin_kind: str | None = None,
    mode: str = Query(default="auto", pattern="^(auto|literal|morphology|reading|semantic|hybrid)$"),
    analyzer: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    min_score: float | None = Query(default=None, ge=-1.0, le=1.0),
):
    try:
        return await get_store(request).search(
        q,
        language=language,
        media_id=media_id,
        modality=modality,
        origin_kind=origin_kind,
        mode=mode,
        analyzer=analyzer,
        limit=limit,
        min_score=min_score,
        )
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/phrases/capabilities")
async def phrase_capabilities(request: Request):
    return await get_store(request).phrase_capabilities()


@router.get("/phrases/status")
async def phrase_status(request: Request, language: str | None = None, media_id: str | None = None):
    return await get_store(request).phrase_status(language=language, media_id=media_id)


@router.post("/phrases/rebuild")
async def phrase_rebuild(payload: PhraseRebuildRequest, request: Request):
    if payload.repeat_min_chars is not None and payload.repeat_max_chars is not None and payload.repeat_max_chars < payload.repeat_min_chars:
        raise HTTPException(status_code=422, detail="repeat_max_chars must be >= repeat_min_chars")
    return await get_store(request).phrase_rebuild(
        language=payload.language,
        media_id=payload.media_id,
        extractor_ids=payload.extractor_ids,
        repeat_min_occurrences=payload.repeat_min_occurrences,
        repeat_min_chars=payload.repeat_min_chars,
        repeat_max_chars=payload.repeat_max_chars,
        max_phrases=payload.max_phrases,
    )


@router.get("/phrases")
async def list_phrases(
    request: Request,
    language: str | None = None,
    media_id: str | None = None,
    q: str | None = None,
    kind: str | None = None,
    limit: int = Query(default=100, ge=1, le=1000),
):
    return await get_store(request).phrases(language=language, media_id=media_id, q=q, kind=kind, limit=limit)


@router.get("/phrases/{phrase_id}")
async def get_phrase(phrase_id: str, request: Request, scope_id: str | None = None):
    payload = await get_store(request).phrase(phrase_id, scope_id=scope_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Phrase node not found")
    return payload


@router.get("/phrases/graph/capabilities")
async def phrase_graph_capabilities(request: Request):
    return await get_store(request).phrase_graph_capabilities()


@router.get("/phrases/graph/status")
async def phrase_graph_status(request: Request, language: str | None = None, media_id: str | None = None):
    try:
        return await get_store(request).phrase_graph_status(language=language, media_id=media_id)
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/phrases/graph/rebuild")
async def phrase_graph_rebuild(payload: PhraseGraphRebuildRequest, request: Request):
    try:
        return await get_store(request).phrase_graph_rebuild(
            language=payload.language,
            media_id=payload.media_id,
            edge_min_score=payload.edge_min_score,
            cluster_min_score=payload.cluster_min_score,
            max_neighbors=payload.max_neighbors,
            max_phrases=payload.max_phrases,
            force_embeddings=payload.force_embeddings,
        )
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc


@router.get("/phrases/graph/clusters")
async def phrase_graph_clusters(
    request: Request,
    language: str | None = None,
    media_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
):
    try:
        return await get_store(request).phrase_graph_clusters(language=language, media_id=media_id, limit=limit)
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/phrases/graph/clusters/{cluster_id}")
async def phrase_graph_cluster(cluster_id: str, request: Request):
    payload = await get_store(request).phrase_graph_cluster(cluster_id)
    if payload is None:
        raise HTTPException(status_code=404, detail="Phrase concept cluster not found")
    return payload


@router.get("/phrases/graph/nodes/{phrase_id}")
async def phrase_graph_node(phrase_id: str, request: Request, scope_id: str | None = None):
    try:
        payload = await get_store(request).phrase_graph_node(phrase_id, scope_id=scope_id)
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if payload is None:
        raise HTTPException(status_code=404, detail="Phrase semantic node not found")
    return payload


@router.get("/graph/capabilities")
async def graph_capabilities(request: Request):
    return await get_store(request).graph_capabilities()


@router.get("/graph/status")
async def graph_status(request: Request, language: str | None = None, media_id: str | None = None):
    try:
        return await get_store(request).graph_status(language=language, media_id=media_id)
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/graph/rebuild")
async def graph_rebuild(payload: GraphRebuildRequest, request: Request):
    try:
        return await get_store(request).graph_rebuild(
            language=payload.language,
            media_id=payload.media_id,
            edge_min_score=payload.edge_min_score,
            cluster_min_score=payload.cluster_min_score,
            max_neighbors=payload.max_neighbors,
            max_expressions=payload.max_expressions,
            force_embeddings=payload.force_embeddings,
        )
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/graph/clusters")
async def graph_clusters(
    request: Request,
    language: str | None = None,
    media_id: str | None = None,
    limit: int = Query(default=100, ge=1, le=500),
):
    try:
        return await get_store(request).graph_clusters(language=language, media_id=media_id, limit=limit)
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.get("/graph/clusters/{cluster_id}")
async def graph_cluster(cluster_id: str, request: Request):
    try:
        payload = await get_store(request).graph_cluster(cluster_id)
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if payload is None:
        raise HTTPException(status_code=404, detail="Concept cluster not found")
    return payload


@router.get("/graph/expressions/{expression_id}")
async def graph_expression(expression_id: str, request: Request, scope_id: str | None = None):
    try:
        payload = await get_store(request).graph_expression(expression_id, scope_id=scope_id)
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc
    if payload is None:
        raise HTTPException(status_code=404, detail="Expression node not found")
    return payload


@router.post("/semantic/reindex")
async def semantic_reindex(payload: SemanticReindexRequest, request: Request):
    try:
        return await get_store(request).semantic_reindex(
            media_id=payload.media_id,
            language=payload.language,
            force=payload.force,
        )
    except SemanticSearchUnavailable as exc:
        raise HTTPException(status_code=503, detail=str(exc)) from exc


@router.post("/records/{record_id}/practice")
async def create_practice_from_corpus(
    record_id: str,
    payload: CreatePracticeFromCorpusRequest,
    request: Request,
):
    context = await get_store(request).get_record_context(record_id, before=1, after=1)
    if context is None:
        raise HTTPException(status_code=404, detail="Corpus record not found")
    record = context["record"]
    asset = await get_store(request).get_media(record["media_id"])
    before_units = tuple(
        unit
        for neighbor in context.get("context_before") or []
        for unit in (neighbor.get("evidence_units") or [])[:1]
    )
    after_units = tuple(
        unit
        for neighbor in context.get("context_after") or []
        for unit in (neighbor.get("evidence_units") or [])[:1]
    )
    item = await request.app.state.practice_store.create_from_corpus_record(
        record,
        media_asset=asset,
        title=payload.title,
        tags=tuple(payload.tags),
        note=payload.note,
        context_before=before_units,
        context_after=after_units,
    )
    return {"status": "saved", "item": item.to_dict()}
