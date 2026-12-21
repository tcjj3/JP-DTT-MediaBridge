from __future__ import annotations

from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
from typing import Any


def utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass
class MediaAsset:
    media_id: str
    created_at: str
    updated_at: str
    source: dict[str, Any]
    title: str | None = None
    duration_ms: int | None = None
    index_mode: str = "library"  # off | session | library | selected
    collections: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def touch(self) -> None:
        self.updated_at = utc_now_iso()

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["collections"] = list(self.collections)
        return payload


@dataclass(frozen=True)
class CorpusLanguageView:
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


@dataclass
class CorpusRecord:
    record_id: str
    media_id: str
    created_at: str
    updated_at: str
    source_session_id: str | None
    source_unit_ids: tuple[str, ...]
    association_id: str | None
    preferred_unit_id: str | None
    evidence_units: tuple[dict[str, Any], ...]
    language_views: tuple[CorpusLanguageView, ...]
    media_locator: dict[str, Any]
    active: bool = True
    tags: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def touch(self) -> None:
        self.updated_at = utc_now_iso()

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["source_unit_ids"] = list(self.source_unit_ids)
        payload["evidence_units"] = list(self.evidence_units)
        payload["language_views"] = [view.to_dict() for view in self.language_views]
        payload["tags"] = list(self.tags)
        return payload
