from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Literal


CaptionStability = Literal["partial", "final"]
LanguageMode = Literal["single", "mixed", "uncertain", "overlap"]
MediaModality = Literal["audio", "subtitle", "visual", "text"]
MediaOriginKind = Literal[
    "asr",
    "subtitle_track",
    "dom_subtitle",
    "ocr",
    "vlm",
    "manual",
    "unknown",
]
TemporalDomain = str


@dataclass(frozen=True)
class LanguageCandidate:
    code: str
    probability: float


@dataclass(frozen=True)
class AsrResult:
    text: str
    source_language: str
    language_probability: float
    candidates: tuple[LanguageCandidate, ...]
    language_mode: LanguageMode
    avg_logprob: float | None = None
    no_speech_probability: float | None = None
    compression_ratio: float | None = None


@dataclass(frozen=True)
class TranslationRequest:
    text: str
    source_language: str
    target_language: str = "zh-Hans"
    language_mode: LanguageMode = "single"
    previous_original_text: str | None = None
    source_label: str | None = None
    station_name: str | None = None  # legacy playback context
    programme_title: str | None = None
    client_id: str | None = None
    session_id: str | None = None
    cue_id: str | None = None
    revision: int = 0
    priority: int = 20


@dataclass(frozen=True)
class TranslationResult:
    text: str
    backend: str
    route: tuple[str, ...]
    fallback_used: bool = False
    degraded: bool = False
    latency_ms: int | None = None


@dataclass(frozen=True)
class TranslationVariant:
    target_language: str
    text: str
    backend: str
    route: tuple[str, ...]
    fallback_used: bool = False
    degraded: bool = False
    latency_ms: int | None = None

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["route"] = list(self.route)
        return payload


@dataclass(frozen=True)
class TemporalAnchor:
    domain: TemporalDomain
    start_ms: int | None = None
    end_ms: int | None = None


@dataclass(frozen=True)
class SpatialAnchor:
    coordinate_space: str = "normalized"
    x: float = 0.0
    y: float = 0.0
    width: float = 0.0
    height: float = 0.0


@dataclass(frozen=True)
class MediaSourceDescriptor:
    kind: str
    source_id: str
    label: str | None = None
    capabilities: dict[str, bool] = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return asdict(self)




@dataclass
class MediaAssociationGroup:
    association_id: str
    relation: str
    confidence: float
    member_unit_ids: tuple[str, ...]
    preferred_unit_id: str | None = None
    policy: str = "preserve_evidence_prefer_best"

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["member_unit_ids"] = list(self.member_unit_ids)
        return payload


@dataclass
class MediaTextUnit:
    unit_id: str
    revision: int
    stability: CaptionStability
    text: str
    source_language: str | None
    language_probability: float | None
    language_mode: LanguageMode = "single"
    modality: MediaModality = "text"
    origin_kind: MediaOriginKind = "unknown"
    temporal: TemporalAnchor | None = None
    spatial: SpatialAnchor | None = None
    track_id: str | None = None
    language_candidates: tuple[LanguageCandidate, ...] = ()
    translations: dict[str, TranslationVariant] = field(default_factory=dict)
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["language_candidates"] = [
            asdict(item) for item in self.language_candidates
        ]
        payload["translations"] = {
            key: value.to_dict() for key, value in self.translations.items()
        }
        return payload

    def remember_translation(self, result: TranslationResult, target_language: str) -> None:
        self.translations[target_language] = TranslationVariant(
            target_language=target_language,
            text=result.text,
            backend=result.backend,
            route=result.route,
            fallback_used=result.fallback_used,
            degraded=result.degraded,
            latency_ms=result.latency_ms,
        )


@dataclass
class CaptionCue:
    """Legacy audio-caption DTO retained for the v0.1.x web UI/API.

    New code should prefer MediaTextUnit. CaptionCue remains intentionally small
    so older audio-caption clients can coexist with the media-oriented API.
    """

    cue_id: str
    revision: int
    stability: CaptionStability
    original_text: str
    source_language: str
    language_probability: float
    language_mode: LanguageMode
    start_audio_ms: int
    end_audio_ms: int
    translated_text: str | None = None
    translation_backend: str | None = None
    translation_route: tuple[str, ...] = ()
    language_candidates: tuple[LanguageCandidate, ...] = ()
    metadata: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["language_candidates"] = [
            asdict(item) for item in self.language_candidates
        ]
        payload["translation_route"] = list(self.translation_route)
        return payload

    def to_media_text_unit(self) -> MediaTextUnit:
        unit = MediaTextUnit(
            unit_id=self.cue_id,
            revision=self.revision,
            stability=self.stability,
            text=self.original_text,
            source_language=self.source_language,
            language_probability=self.language_probability,
            language_mode=self.language_mode,
            modality="audio",
            origin_kind="asr",
            temporal=TemporalAnchor(
                domain="capture",
                start_ms=self.start_audio_ms,
                end_ms=self.end_audio_ms,
            ),
            language_candidates=self.language_candidates,
            metadata=dict(self.metadata),
        )
        if self.translated_text:
            target = (self.translation_route[-1] if self.translation_route else "unknown")
            unit.translations[target] = TranslationVariant(
                target_language=target,
                text=self.translated_text,
                backend=self.translation_backend or "unknown",
                route=self.translation_route,
            )
        return unit
