from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True)
class PracticeLanguageView:
    """One textual language rendering of the same practice evidence.

    A view may be the original source text or a translation. Renderers (text,
    speech, export, future modalities) consume views independently; there is
    no single global "target language" for a practice item.
    """

    view_id: str
    language: str
    text: str
    provenance: str  # source | translation
    evidence_unit_ids: tuple[str, ...] = ()
    backend: str | None = None
    route: tuple[str, ...] = ()
    degraded: bool = False
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["evidence_unit_ids"] = list(self.evidence_unit_ids)
        payload["route"] = list(self.route)
        return payload


@dataclass(frozen=True)
class OutputBinding:
    """Renderer-neutral output contract used by future practice recipes.

    language may be an explicit language code, "$source", or a runtime slot such
    as "$slot:prompt". Speech is only a renderer choice; it is not coupled to
    the session's translation language.
    """

    renderer: str  # text | speech | overlay | export
    language: str
    visibility: str = "always"  # always | peek | off
    channel: str = "default"
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass
class PracticeItem:
    practice_id: str
    created_at: str
    updated_at: str
    title: str | None
    source: dict[str, Any]
    source_session_id: str | None
    source_unit_ids: tuple[str, ...]
    association_id: str | None
    preferred_unit_id: str | None
    evidence_units: tuple[dict[str, Any], ...]
    context_before: tuple[dict[str, Any], ...]
    context_after: tuple[dict[str, Any], ...]
    language_views: tuple[PracticeLanguageView, ...]
    media_locator: dict[str, Any]
    assets: tuple[dict[str, Any], ...] = ()
    tags: tuple[str, ...] = ()
    note: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def touch(self) -> None:
        self.updated_at = utc_now_iso()

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["source_unit_ids"] = list(self.source_unit_ids)
        payload["evidence_units"] = list(self.evidence_units)
        payload["context_before"] = list(self.context_before)
        payload["context_after"] = list(self.context_after)
        payload["language_views"] = [view.to_dict() for view in self.language_views]
        payload["assets"] = list(self.assets)
        payload["tags"] = list(self.tags)
        return payload


@dataclass
class PracticeProgress:
    practice_id: str
    attempts: int = 0
    last_attempt_at: str | None = None
    by_mode: dict[str, dict[str, Any]] = field(default_factory=dict)
    history: list[dict[str, Any]] = field(default_factory=list)
    schedule: dict[str, Any] = field(default_factory=dict)

    @staticmethod
    def _quality(score: float | None, outcome: str | None) -> int:
        if score is not None:
            value = max(0.0, min(1.0, float(score))) if float(score) <= 1.0 else max(0.0, min(1.0, float(score) / 100.0))
            return max(0, min(5, round(value * 5)))
        label = str(outcome or "").strip().lower()
        if label in {"perfect", "easy", "excellent"}: return 5
        if label in {"correct", "pass", "good", "remembered"}: return 4
        if label in {"hard", "partial", "almost"}: return 3
        if label in {"wrong", "fail", "forgot", "incorrect"}: return 1
        return 3

    def _update_schedule(self, *, score: float | None, outcome: str | None, now: str) -> None:
        q = self._quality(score, outcome)
        repetitions = int(self.schedule.get("repetitions", 0))
        interval = float(self.schedule.get("interval_days", 0.0))
        ease = float(self.schedule.get("ease_factor", 2.5))
        lapses = int(self.schedule.get("lapses", 0))
        streak = int(self.schedule.get("streak", 0))
        if q < 3:
            repetitions = 0
            interval = 0.25 if q <= 1 else 1.0
            lapses += 1
            streak = 0
        else:
            repetitions += 1
            streak += 1
            if repetitions == 1:
                interval = 1.0
            elif repetitions == 2:
                interval = 3.0
            else:
                interval = max(1.0, interval * ease)
        ease = max(1.3, ease + (0.1 - (5 - q) * (0.08 + (5 - q) * 0.02)))
        due = datetime.fromisoformat(now).astimezone(timezone.utc) + timedelta(days=interval)
        self.schedule.update({
            "state": "learning" if repetitions < 2 else "review",
            "repetitions": repetitions,
            "interval_days": round(interval, 4),
            "ease_factor": round(ease, 4),
            "lapses": lapses,
            "streak": streak,
            "last_quality": q,
            "last_review_at": now,
            "due_at": due.isoformat(),
        })

    def record(
        self,
        *,
        mode: str,
        score: float | None = None,
        outcome: str | None = None,
        response_text: str | None = None,
        metadata: dict[str, Any] | None = None,
    ) -> None:
        now = utc_now_iso()
        self.attempts += 1
        self.last_attempt_at = now
        stats = self.by_mode.setdefault(mode, {"attempts": 0})
        stats["attempts"] = int(stats.get("attempts", 0)) + 1
        stats["last_attempt_at"] = now
        if score is not None:
            stats["last_score"] = float(score)
            total = float(stats.get("score_total", 0.0)) + float(score)
            stats["score_total"] = total
            stats["average_score"] = total / max(1, int(stats["attempts"]))
        if outcome is not None:
            stats["last_outcome"] = outcome
        record = {
            "at": now,
            "mode": mode,
            "score": score,
            "outcome": outcome,
            "response_text": response_text,
            "metadata": dict(metadata or {}),
        }
        self.history.append(record)
        if len(self.history) > 100:
            del self.history[:-100]
        self._update_schedule(score=score, outcome=outcome, now=now)

    def to_dict(self) -> dict:
        return asdict(self)
