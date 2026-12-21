from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

RECIPE_MODALITIES = {
    "listening_comprehension": "listening",
    "dictation": "listening",
    "reverse_reconstruction": "production",
    "translation_recall": "translation",
    "multilingual_triangle": "multilingual",
}

def _parse(value: str | None):
    if not value: return None
    try: return datetime.fromisoformat(value).astimezone(timezone.utc)
    except Exception: return None

def is_due(progress: dict[str, Any], now: datetime | None = None) -> bool:
    now = now or datetime.now(timezone.utc)
    schedule = progress.get("schedule") or {}
    due = _parse(schedule.get("due_at"))
    return due is None or due <= now

def recipe_strength(progress: dict[str, Any], recipe_id: str) -> float:
    stats = (progress.get("by_mode") or {}).get(recipe_id) or {}
    attempts = int(stats.get("attempts", 0))
    avg = stats.get("average_score")
    if avg is None:
        return 0.35 if attempts == 0 else 0.5
    value = float(avg)
    if value > 1.0: value /= 100.0
    return max(0.0, min(1.0, value))

def recommend_recipe(progress: dict[str, Any], recipes: list[str], *, has_audio: bool = True) -> dict[str, Any]:
    candidates=[]
    for recipe in recipes:
        if not has_audio and recipe in {"listening_comprehension", "dictation"}:
            continue
        stats=(progress.get("by_mode") or {}).get(recipe) or {}
        attempts=int(stats.get("attempts",0))
        strength=recipe_strength(progress, recipe)
        # Practiced weak modes outrank mere exploration. Unseen modes still get
        # enough priority to surface once stronger known modes are stable.
        priority = (1.0 - strength + 0.25) if attempts > 0 else 0.65
        candidates.append((priority, attempts, recipe, strength))
    if not candidates:
        return {"recipe_id":"reverse_reconstruction","reason":"fallback","strength":0.0}
    candidates.sort(key=lambda x:(-x[0], x[1], x[2]))
    priority, attempts, recipe, strength=candidates[0]
    return {"recipe_id":recipe,"modality":RECIPE_MODALITIES.get(recipe,"other"),"strength":round(strength,4),"attempts":attempts,"priority":round(priority,4),"reason":"weakest_or_unseen_mode"}

def build_queue(items: list[dict[str, Any]], recipes: list[str], *, limit: int = 20, now: datetime | None = None) -> list[dict[str, Any]]:
    now=now or datetime.now(timezone.utc)
    rows=[]
    for item in items:
        progress=item.get("progress") or {}
        due=is_due(progress, now)
        attempts=int(progress.get("attempts",0))
        schedule=progress.get("schedule") or {}
        has_audio=any(a.get("kind")=="audio_clip" for a in item.get("assets") or [])
        rec=recommend_recipe(progress, recipes, has_audio=has_audio)
        due_at=_parse(schedule.get("due_at"))
        overdue=0.0 if due_at is None else max(0.0,(now-due_at).total_seconds()/3600.0)
        # Due reviews first, then unseen items. Non-due only appear after due/new if limit remains.
        bucket=0 if due and attempts>0 else (1 if attempts==0 else 2)
        rows.append((bucket,-overdue,rec["strength"],str(item.get("created_at") or ""),{
            "practice_id":item.get("practice_id"),"title":item.get("title"),"due":due,"new":attempts==0,
            "due_at":schedule.get("due_at"),"attempts":attempts,"schedule":schedule,"recommended":rec,
        }))
    rows.sort(key=lambda x:(x[0],x[1],x[2],x[3]))
    return [row[-1] for row in rows[:max(1,min(200,limit))]]
