from __future__ import annotations

import json
from typing import Any

from fastapi import APIRouter, HTTPException, Request
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field

from app.practice.models import OutputBinding
from app.practice.scheduler import build_queue, recommend_recipe


router = APIRouter(prefix="/api/v1/practice", tags=["practice"])


class CreatePracticeItemRequest(BaseModel):
    session_id: str
    unit_id: str | None = None
    association_id: str | None = None
    context_before: int = 1
    context_after: int = 1
    title: str | None = None
    tags: list[str] = Field(default_factory=list)
    note: str | None = None


class UpdatePracticeItemRequest(BaseModel):
    title: str | None = None
    tags: list[str] | None = None
    note: str | None = None




class OutputBindingRequest(BaseModel):
    renderer: str
    language: str
    visibility: str = "always"
    channel: str = "default"
    metadata: dict[str, Any] = Field(default_factory=dict)


class CreatePracticeRunRequest(BaseModel):
    recipe_id: str = "reverse_reconstruction"
    language_slots: dict[str, str] = Field(default_factory=dict)
    renderer_overrides: dict[str, str] = Field(default_factory=dict)
    custom_bindings: list[OutputBindingRequest] | None = None


class RevealPracticeRunRequest(BaseModel):
    channel: str


class CompletePracticeRunRequest(BaseModel):
    score: float | None = None
    outcome: str | None = None
    response_text: str | None = None
    assessment_id: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)

class PracticeAttemptRequest(BaseModel):
    mode: str
    score: float | None = None
    outcome: str | None = None
    response_text: str | None = None
    metadata: dict[str, Any] = Field(default_factory=dict)


def get_store(request: Request):
    return request.app.state.practice_store


def get_language_manager(request: Request):
    return request.app.state.language_manager


def get_runner(request: Request):
    return request.app.state.practice_runner


def get_assessment_service(request: Request):
    return request.app.state.practice_assessment_service


@router.get("/items")
async def list_practice_items(request: Request):
    return {"items": await get_store(request).list_items()}


@router.post("/items")
async def create_practice_item(payload: CreatePracticeItemRequest, request: Request):
    session = await get_language_manager(request).get(payload.session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="Media session not found")
    try:
        item = await get_store(request).create_from_session(
            session,
            unit_id=payload.unit_id,
            association_id=payload.association_id,
            context_before=max(0, min(10, payload.context_before)),
            context_after=max(0, min(10, payload.context_after)),
            title=payload.title,
            tags=tuple(payload.tags),
            note=payload.note,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    return {"status": "saved", "item": item.to_dict()}


@router.get("/items/{practice_id}")
async def get_practice_item(practice_id: str, request: Request):
    item = await get_store(request).get_item(practice_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Practice item not found")
    return item


@router.patch("/items/{practice_id}")
async def update_practice_item(practice_id: str, payload: UpdatePracticeItemRequest, request: Request):
    item = await get_store(request).update_item(
        practice_id,
        title=payload.title,
        note=payload.note,
        tags=(None if payload.tags is None else tuple(payload.tags)),
    )
    if item is None:
        raise HTTPException(status_code=404, detail="Practice item not found")
    return {"status": "updated", "item": item.to_dict()}


@router.delete("/items/{practice_id}")
async def delete_practice_item(practice_id: str, request: Request):
    if not await get_store(request).delete_item(practice_id):
        raise HTTPException(status_code=404, detail="Practice item not found")
    return {"status": "deleted", "practice_id": practice_id}


@router.post("/items/{practice_id}/attempts")
async def record_practice_attempt(practice_id: str, payload: PracticeAttemptRequest, request: Request):
    mode = str(payload.mode or "").strip()
    if not mode:
        raise HTTPException(status_code=422, detail="mode must not be empty")
    progress = await get_store(request).record_attempt(
        practice_id,
        mode=mode,
        score=payload.score,
        outcome=payload.outcome,
        response_text=payload.response_text,
        metadata=payload.metadata,
    )
    if progress is None:
        raise HTTPException(status_code=404, detail="Practice item not found")
    return {"status": "recorded", "progress": progress.to_dict()}


@router.get("/items/{practice_id}/export")
async def export_practice_item(
    practice_id: str,
    request: Request,
    language: str | None = None,
    format: str = "txt",
):
    item = await get_store(request).get_item(practice_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Practice item not found")
    views = [view for view in (item.get("language_views") or []) if str(view.get("text") or "").strip()]
    if language:
        candidates = [view for view in views if str(view.get("language") or "") == language]
    else:
        candidates = views
    if not candidates:
        raise HTTPException(status_code=404, detail="Requested LanguageView is not available")
    view = next((v for v in candidates if not bool(v.get("degraded", False))), candidates[0])
    fmt = str(format or "txt").strip().lower()
    safe_id = "".join(ch for ch in practice_id if ch.isalnum() or ch in "-_" )[:80] or "practice"
    lang = str(view.get("language") or "und").replace("/", "-")
    if fmt == "txt":
        body = str(view.get("text") or "") + "\n"
        return Response(
            content=body.encode("utf-8"),
            media_type="text/plain; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_id}-{lang}.txt"'},
        )
    if fmt == "json":
        payload = {
            "format_version": 1,
            "practice_id": practice_id,
            "title": item.get("title"),
            "selected_view": view,
            "source": item.get("source"),
            "association_id": item.get("association_id"),
            "preferred_unit_id": item.get("preferred_unit_id"),
            "evidence_units": item.get("evidence_units") or [],
            "media_locator": item.get("media_locator"),
            "context_before": item.get("context_before") or [],
            "context_after": item.get("context_after") or [],
            "assets": item.get("assets") or [],
            "tags": item.get("tags") or [],
            "note": item.get("note"),
        }
        body = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
        return Response(
            content=body.encode("utf-8"),
            media_type="application/json; charset=utf-8",
            headers={"Content-Disposition": f'attachment; filename="{safe_id}-{lang}.json"'},
        )
    raise HTTPException(status_code=422, detail="format must be txt or json")


@router.get("/items/{practice_id}/assets/{asset_id}")
async def get_practice_asset(practice_id: str, asset_id: str, request: Request):
    item = await get_store(request).get_item(practice_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Practice item not found")
    for asset in item.get("assets") or []:
        if str(asset.get("asset_id")) != asset_id:
            continue
        relative = asset.get("relative_path")
        if not relative:
            break
        path = get_store(request).path.parent / relative
        if not path.exists():
            break
        return FileResponse(path, media_type="audio/wav")
    raise HTTPException(status_code=404, detail="Practice asset not found")



@router.get("/review/queue")
async def practice_review_queue(request: Request, limit: int = 20):
    items = await get_store(request).list_items()
    recipe_ids = [str(recipe.get("recipe_id")) for recipe in get_runner(request).list_recipes()]
    queue = build_queue(items, recipe_ids, limit=limit)
    return {"generated_at": __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat(), "count": len(queue), "items": queue}


@router.get("/items/{practice_id}/recommendation")
async def practice_item_recommendation(practice_id: str, request: Request):
    item = await get_store(request).get_item(practice_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Practice item not found")
    recipes = [str(recipe.get("recipe_id")) for recipe in get_runner(request).list_recipes()]
    has_audio = any(asset.get("kind") == "audio_clip" for asset in item.get("assets") or [])
    return {"practice_id": practice_id, "recommended": recommend_recipe(item.get("progress") or {}, recipes, has_audio=has_audio), "schedule": (item.get("progress") or {}).get("schedule") or {}}


class EnrichPracticeViewRequest(BaseModel):
    language: str

@router.post("/items/{practice_id}/language-views")
async def enrich_practice_language_view(practice_id: str, payload: EnrichPracticeViewRequest, request: Request):
    language = str(payload.language or "").strip()
    if not language:
        raise HTTPException(status_code=422, detail="language must not be empty")
    try:
        view = await get_store(request).ensure_language_view(practice_id, language, get_language_manager(request).translator)
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"translation enrichment failed: {exc}") from exc
    if view is None:
        item = await get_store(request).get_item(practice_id)
        if item is None:
            raise HTTPException(status_code=404, detail="Practice item not found")
        raise HTTPException(status_code=503, detail="translation enrichment unavailable")
    return {"status":"ready", "view":view, "item": await get_store(request).get_item(practice_id)}


@router.get("/recipes")
async def list_practice_recipes(request: Request):
    return {
        "recipes": get_runner(request).list_recipes(),
        "language_selectors": ["$source", "$slot:<name>", "<explicit-language-code>"],
        "renderer_overrides": "renderer may be overridden per channel without changing the recipe",
    }


@router.post("/items/{practice_id}/runs")
async def create_practice_run(practice_id: str, payload: CreatePracticeRunRequest, request: Request):
    custom_bindings = None
    if payload.custom_bindings is not None:
        custom_bindings = tuple(
            OutputBinding(
                renderer=item.renderer,
                language=item.language,
                visibility=item.visibility,
                channel=item.channel,
                metadata=dict(item.metadata),
            )
            for item in payload.custom_bindings
        )
    try:
        run = await get_runner(request).create_run(
            practice_id,
            recipe_id=str(payload.recipe_id or "custom"),
            language_slots=payload.language_slots,
            renderer_overrides=payload.renderer_overrides,
            custom_bindings=custom_bindings,
        )
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if run is None:
        raise HTTPException(status_code=404, detail="Practice item not found")
    item = await get_store(request).get_item(practice_id)
    return {
        "status": "started",
        "run": run.to_dict(),
        "item": item,
    }


@router.get("/assessment/capabilities")
async def practice_assessment_capabilities(request: Request):
    return get_assessment_service(request).capabilities()


@router.post("/runs/{run_id}/learner-audio")
async def assess_learner_audio(
    run_id: str,
    request: Request,
    sample_rate: int = 16000,
    channels: int = 1,
    format: str = "pcm_s16le",
    scorer_id: str | None = None,
):
    if str(format).lower() != "pcm_s16le":
        raise HTTPException(status_code=422, detail="format must be pcm_s16le")
    body = await request.body()
    try:
        assessment = await get_assessment_service(request).assess_pcm(
            run_id,
            body,
            sample_rate=sample_rate,
            channels=channels,
            scorer_id=scorer_id,
        )
    except KeyError as exc:
        message = str(exc).strip("'")
        status = 404 if "run" in message.lower() else 422
        raise HTTPException(status_code=status, detail=message) from exc
    except ValueError as exc:
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        raise HTTPException(status_code=503, detail=f"learner answer ASR/assessment failed: {exc}") from exc
    return {"status": "assessed", "assessment": assessment}


@router.get("/items/{practice_id}/assessments")
async def list_practice_assessments(practice_id: str, request: Request):
    item = await get_store(request).get_item(practice_id)
    if item is None:
        raise HTTPException(status_code=404, detail="Practice item not found")
    values = await get_store(request).list_assessments(practice_id)
    return {"practice_id": practice_id, "count": len(values), "assessments": values}


@router.get("/assessments/{assessment_id}/audio")
async def get_learner_assessment_audio(assessment_id: str, request: Request):
    assessment = await get_store(request).get_assessment(assessment_id)
    if assessment is None:
        raise HTTPException(status_code=404, detail="Assessment not found")
    relative = ((assessment.get("audio") or {}).get("relative_path"))
    if not relative:
        raise HTTPException(status_code=404, detail="Learner audio asset not found")
    path = get_store(request).path.parent / relative
    if not path.exists():
        raise HTTPException(status_code=404, detail="Learner audio asset not found")
    return FileResponse(path, media_type="audio/wav", filename=path.name)


@router.get("/runs/{run_id}")
async def get_practice_run(run_id: str, request: Request):
    run = await get_runner(request).get_run(run_id)
    if run is None:
        raise HTTPException(status_code=404, detail="Practice run not found")
    return {"run": run.to_dict()}


@router.post("/runs/{run_id}/reveal")
async def reveal_practice_run(run_id: str, payload: RevealPracticeRunRequest, request: Request):
    try:
        run = await get_runner(request).reveal(run_id, str(payload.channel or "").strip())
    except KeyError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    if run is None:
        raise HTTPException(status_code=404, detail="Practice run not found")
    return {"status": "revealed", "run": run.to_dict()}


@router.post("/runs/{run_id}/complete")
async def complete_practice_run(run_id: str, payload: CompletePracticeRunRequest, request: Request):
    score = payload.score
    outcome = payload.outcome
    response_text = payload.response_text
    metadata = dict(payload.metadata)
    assessment = None
    if payload.assessment_id:
        assessment = await get_store(request).get_assessment(payload.assessment_id)
        if assessment is None:
            raise HTTPException(status_code=404, detail="Assessment not found")
        if str(assessment.get("run_id")) != run_id:
            raise HTTPException(status_code=422, detail="Assessment belongs to a different Practice run")
        auto = assessment.get("score") or {}
        if score is None:
            score = auto.get("score")
        if outcome is None:
            outcome = auto.get("outcome")
        if response_text is None:
            response_text = assessment.get("transcript")
        metadata["learner_assessment"] = {
            "assessment_id": assessment.get("assessment_id"),
            "provider_id": auto.get("provider_id"),
            "automatic_score": auto.get("score"),
            "automatic_outcome": auto.get("outcome"),
            "dimensions": auto.get("dimensions") or {},
            "asr_language": (assessment.get("asr") or {}).get("source_language"),
        }
    result = await get_runner(request).complete(
        run_id,
        score=score,
        outcome=outcome,
        response_text=response_text,
        metadata=metadata,
    )
    if result is None:
        raise HTTPException(status_code=404, detail="Practice run not found")
    run, progress = result
    if assessment is not None:
        assessment = dict(assessment)
        assessment["status"] = "completed"
        assessment["completion"] = {
            "score": score,
            "outcome": outcome,
            "manual_override": payload.score is not None or payload.outcome is not None,
        }
        await get_store(request).save_assessment(assessment)
    return {
        "status": "completed",
        "run": run.to_dict(),
        "progress": progress.to_dict() if progress is not None else None,
        "assessment": assessment,
    }


@router.delete("/runs/{run_id}")
async def abandon_practice_run(run_id: str, request: Request):
    if not await get_runner(request).abandon(run_id):
        raise HTTPException(status_code=404, detail="Practice run not found")
    return {"status": "abandoned", "run_id": run_id}


@router.get("/render-contract")
async def practice_render_contract():
    """Describe the decoupled LanguageView -> Recipe -> Renderer contract.

    Alpha16 implements the speech renderer over arbitrary LanguageViews.
    Delivery is provider-neutral: configured server TTS is preferred by the
    Web UI, with browser speechSynthesis available as a zero-config fallback.
    """
    examples = [
        OutputBinding(renderer="original_audio", language="$source", visibility="off", channel="source_audio"),
        # Backward-compatible explicit-language example plus the new runtime slot form.
        OutputBinding(renderer="speech", language="ja", visibility="always", channel="explicit_japanese_speech"),
        OutputBinding(renderer="speech", language="$slot:prompt", visibility="always", channel="prompt"),
        OutputBinding(renderer="text", language="$slot:calibration", visibility="peek", channel="calibration"),
        OutputBinding(renderer="text", language="$source", visibility="peek", channel="source_answer"),
    ]
    return {
        "language_views": "source and translation views are first-class and may be rendered independently",
        "recipe_language_slots": "runtime language slots select views independently for each output channel",
        "bindings": [item.to_dict() for item in examples],
        "example_runtime_slots": {
            "english_source_japanese_prompt_chinese_calibration": {
                "prompt": "ja",
                "calibration": "zh-Hans",
            },
            "japanese_source_chinese_prompt": {
                "prompt": "zh-Hans",
                "calibration": "ja",
            },
        },
        "supported_renderers": ["text", "original_audio", "speech", "export"],
        "reserved_renderers": ["overlay"],
        "export_formats": ["txt", "json"],
        "speech_capabilities_url": "/api/v1/speech/capabilities",
        "speech_synthesize_url": "/api/v1/speech/synthesize",
        "visibility_modes": ["always", "peek", "off"],
    }
