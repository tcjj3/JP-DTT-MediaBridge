from __future__ import annotations

from dataclasses import dataclass
from difflib import SequenceMatcher
import hashlib
import re
import unicodedata
from typing import Callable

from app.language.models import MediaAssociationGroup, MediaTextUnit, TemporalAnchor


_DIALOGUE_ORIGINS = {"asr", "subtitle_track", "dom_subtitle"}
_SOURCE_PRIORITY = {
    "subtitle_track": 100,
    "dom_subtitle": 85,
    "asr": 70,
    "manual": 65,
    "unknown": 40,
}


def normalize_text(text: str) -> str:
    value = unicodedata.normalize("NFKC", str(text or "")).casefold()
    value = re.sub(r"\s+", "", value)
    value = re.sub(r"[\W_]+", "", value, flags=re.UNICODE)
    return value


def text_similarity(left: str, right: str) -> float:
    a = normalize_text(left)
    b = normalize_text(right)
    if not a or not b:
        return 0.0
    if a == b:
        return 1.0
    return float(SequenceMatcher(None, a, b).ratio())


def _language_compatible(left: MediaTextUnit, right: MediaTextUnit) -> bool:
    a = (left.source_language or "").lower()
    b = (right.source_language or "").lower()
    if not a or not b or a == "auto" or b == "auto":
        return True
    return a == b or a.split("-", 1)[0] == b.split("-", 1)[0]


def temporal_similarity(
    left: MediaTextUnit,
    right: MediaTextUnit,
    map_temporal: Callable[[TemporalAnchor, str], TemporalAnchor | None] | None = None,
) -> float:
    a = left.temporal
    b = right.temporal
    if a is None or b is None or a.start_ms is None or b.start_ms is None:
        return 0.0
    if a.domain != b.domain:
        if map_temporal is None:
            return 0.0
        mapped = map_temporal(a, b.domain)
        if mapped is not None:
            a = mapped
        else:
            mapped = map_temporal(b, a.domain)
            if mapped is None:
                return 0.0
            b = mapped

    a_start = int(a.start_ms)
    b_start = int(b.start_ms)
    a_end = int(a.end_ms if a.end_ms is not None else a_start + 1800)
    b_end = int(b.end_ms if b.end_ms is not None else b_start + 1800)
    overlap = max(0, min(a_end, b_end) - max(a_start, b_start))
    span = max(1, max(a_end, b_end) - min(a_start, b_start))
    if overlap > 0:
        return min(1.0, 0.55 + 0.45 * (overlap / span))

    distance = abs(a_start - b_start)
    if distance <= 450:
        return 0.75
    if distance <= 900:
        return 0.55
    if distance <= 1800:
        return 0.30
    if distance <= 3000:
        return 0.12
    return 0.0


def may_associate(left: MediaTextUnit, right: MediaTextUnit) -> bool:
    if left.unit_id == right.unit_id:
        return False
    if left.origin_kind not in _DIALOGUE_ORIGINS or right.origin_kind not in _DIALOGUE_ORIGINS:
        return False
    if left.modality not in {"audio", "subtitle"} or right.modality not in {"audio", "subtitle"}:
        return False
    if left.origin_kind == right.origin_kind and left.track_id == right.track_id:
        return False
    if not _language_compatible(left, right):
        return False
    return True


@dataclass(frozen=True)
class AssociationCandidate:
    other_unit_id: str
    text_score: float
    time_score: float
    confidence: float
    relation: str


def score_association(
    unit: MediaTextUnit,
    other: MediaTextUnit,
    map_temporal: Callable[[TemporalAnchor, str], TemporalAnchor | None] | None = None,
) -> AssociationCandidate | None:
    if not may_associate(unit, other):
        return None
    text_score = text_similarity(unit.text, other.text)
    time_score = temporal_similarity(unit, other, map_temporal=map_temporal)

    # Conservative gate: textual agreement is mandatory. A strong textual match
    # can tolerate weak timing (DOM subtitles often expose only capture-time),
    # while a weaker text match needs clear temporal overlap.
    compact_len = min(len(normalize_text(unit.text)), len(normalize_text(other.text)))
    if text_score >= 0.985 and time_score == 0.0 and compact_len >= 4:
        relation = "equivalent"
    elif text_score >= 0.965 and time_score >= 0.10:
        relation = "equivalent"
    elif text_score >= 0.88 and time_score >= 0.45:
        relation = "near_equivalent"
    elif text_score >= 0.82 and time_score >= 0.70:
        relation = "near_equivalent"
    else:
        return None

    confidence = (
        0.78 if text_score >= 0.985 and time_score == 0.0
        else min(1.0, 0.72 * text_score + 0.28 * time_score)
    )
    return AssociationCandidate(
        other_unit_id=other.unit_id,
        text_score=text_score,
        time_score=time_score,
        confidence=confidence,
        relation=relation,
    )


def preferred_member(units: list[MediaTextUnit], active_ids: set[str] | None = None) -> str | None:
    if not units:
        return None
    active_ids = active_ids or set()

    def rank(unit: MediaTextUnit):
        return (
            1 if unit.unit_id in active_ids else 0,
            _SOURCE_PRIORITY.get(unit.origin_kind, 50),
            1 if unit.stability == "final" else 0,
            float(unit.language_probability or 0.0),
            len(normalize_text(unit.text)),
        )

    return max(units, key=rank).unit_id


def association_id_for(member_ids: list[str] | tuple[str, ...]) -> str:
    stable = "\n".join(sorted(set(member_ids))).encode("utf-8")
    return "assoc-" + hashlib.sha1(stable).hexdigest()[:16]


def build_group(
    units: list[MediaTextUnit],
    *,
    relation: str,
    confidence: float,
    active_ids: set[str] | None = None,
) -> MediaAssociationGroup:
    member_ids = tuple(sorted({unit.unit_id for unit in units}))
    return MediaAssociationGroup(
        association_id=association_id_for(member_ids),
        relation=relation,
        confidence=float(confidence),
        member_unit_ids=member_ids,
        preferred_unit_id=preferred_member(units, active_ids),
        policy="preserve_evidence_prefer_best",
    )
