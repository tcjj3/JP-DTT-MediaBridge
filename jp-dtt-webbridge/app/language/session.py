from __future__ import annotations

import asyncio
from collections import deque
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
import itertools
import re
import time
import uuid

from app.config import Settings
from app.language.asr import LanguageDependencyError, MultilingualWhisperEngine
from app.language.compute_bridge import (
    ComputeAccessDeniedError,
    ComputeAuthenticationError,
    ComputeStaleResult,
    ComputeTransportUnavailable,
    ComputeWhisperEngine,
    build_compute_bridge,
)
from app.language.events import EventBus
from app.language.models import (
    CaptionCue,
    MediaAssociationGroup,
    MediaSourceDescriptor,
    MediaTextUnit,
    TranslationRequest,
)
from app.language.association import (
    association_id_for,
    normalize_text,
    preferred_member,
    score_association,
)
from app.language.translation import AdaptiveTranslator
from app.language.timeline import TimelineCalibrationStore, TimelineSample
from app.language.vad import AdaptiveEnergyVad, FRAME_SAMPLES, SpeechUtterance


@dataclass(frozen=True)
class AsrJob:
    priority: int
    sequence: int
    epoch: int
    cue_id: str
    revision: int
    partial: bool
    utterance: SpeechUtterance


@dataclass(frozen=True)
class MediaTranslationJob:
    unit_id: str
    revision: int
    legacy_caption: bool = False


@dataclass
class LanguageStats:
    audio_bytes: int = 0
    audio_frames: int = 0
    utterances: int = 0
    partial_jobs: int = 0
    stable_partial_captions: int = 0
    dropped_partial_jobs: int = 0
    final_jobs: int = 0
    captions: int = 0
    media_text_units: int = 0
    subtitle_text_units: int = 0
    visual_text_units: int = 0
    translations: int = 0
    association_groups: int = 0
    association_updates: int = 0
    exact_translation_reuses: int = 0
    dropped_translations: int = 0
    rejected_asr_results: int = 0
    timeline_resets: int = 0
    timeline_samples: int = 0
    timeline_calibration_updates: int = 0
    timeline_discontinuities: int = 0
    timeline_reassociations: int = 0
    last_language: str | None = None
    last_error: str | None = None


@dataclass
class LanguageSession:
    session_id: str
    playback_session_id: str | None
    station_name: str | None
    settings: Settings
    asr: MultilingualWhisperEngine | ComputeWhisperEngine
    translator: AdaptiveTranslator
    source: MediaSourceDescriptor = field(
        default_factory=lambda: MediaSourceDescriptor(
            kind="legacy_playback",
            source_id="unknown",
            capabilities={"audio": True},
        )
    )
    source_language_mode: str = "auto"
    source_language: str | None = None
    target_languages: tuple[str, ...] = ("zh-Hans",)
    audio_speech_enabled: bool = True
    subtitle_text_enabled: bool = False
    visual_text_enabled: bool = False
    corpus_index_mode: str = "off"
    asr_initial_prompt: str | None = None
    asr_hotwords: str | None = None
    events: EventBus = field(default_factory=EventBus)
    created_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    last_access_at: datetime = field(
        default_factory=lambda: datetime.now(timezone.utc)
    )
    audio_queue: asyncio.Queue = field(
        default_factory=lambda: asyncio.Queue(maxsize=256)
    )
    asr_queue: asyncio.PriorityQueue = field(
        default_factory=lambda: asyncio.PriorityQueue(maxsize=16)
    )
    translation_queue: asyncio.Queue = field(
        default_factory=lambda: asyncio.Queue(maxsize=64)
    )
    tasks: list[asyncio.Task] = field(default_factory=list)
    stats: LanguageStats = field(default_factory=LanguageStats)
    epoch: int = 0
    latest_revision: dict[str, int] = field(default_factory=dict)
    finalized_cues: set[str] = field(default_factory=set)
    partial_raw_text: dict[str, str] = field(default_factory=dict)
    partial_stable_text: dict[str, str] = field(default_factory=dict)
    rolling_language: str | None = None
    previous_original_text: str | None = None
    previous_text_by_context: dict[str, str] = field(default_factory=dict)
    closed: bool = False
    cue_store: dict[str, CaptionCue] = field(default_factory=dict)
    media_unit_store: dict[str, MediaTextUnit] = field(default_factory=dict)
    association_groups: dict[str, MediaAssociationGroup] = field(default_factory=dict)
    association_by_unit: dict[str, str] = field(default_factory=dict)
    final_cue_order: deque[str] = field(default_factory=deque)
    cue_seen_monotonic: dict[str, float] = field(default_factory=dict)
    active_cue_id: str | None = None
    media_final_order: deque[str] = field(default_factory=deque)
    media_seen_monotonic: dict[str, float] = field(default_factory=dict)
    active_unit_ids: set[str] = field(default_factory=set)
    latest_active_unit_id: str | None = None
    last_error_event_monotonic: dict[str, float] = field(default_factory=dict)
    timeline_calibration: TimelineCalibrationStore = field(default_factory=TimelineCalibrationStore)
    # Recent finalized ASR audio, keyed by MediaTextUnit id. This is only a
    # bounded staging cache; durable audio is written by PracticeStore on save.
    audio_clip_store: dict[str, bytes] = field(default_factory=dict)
    audio_clip_order: deque[str] = field(default_factory=deque)
    audio_clip_bytes: int = 0

    def remember_audio_clip(self, unit_id: str, pcm_s16le: bytes) -> None:
        if not pcm_s16le:
            return
        previous = self.audio_clip_store.get(unit_id)
        if previous is not None:
            self.audio_clip_bytes -= len(previous)
        else:
            self.audio_clip_order.append(unit_id)
        payload = bytes(pcm_s16le)
        self.audio_clip_store[unit_id] = payload
        self.audio_clip_bytes += len(payload)
        limit = max(1024 * 1024, int(self.settings.practice_audio_cache_bytes))
        while self.audio_clip_order and self.audio_clip_bytes > limit:
            victim = self.audio_clip_order.popleft()
            data = self.audio_clip_store.pop(victim, None)
            if data is not None:
                self.audio_clip_bytes -= len(data)

    def forget_audio_clip(self, unit_id: str) -> None:
        payload = self.audio_clip_store.pop(unit_id, None)
        if payload is not None:
            self.audio_clip_bytes -= len(payload)
        try:
            self.audio_clip_order.remove(unit_id)
        except ValueError:
            pass

    @staticmethod
    def _translation_context_key(unit: MediaTextUnit) -> str:
        return ":".join(
            (
                unit.modality or "text",
                unit.origin_kind or "unknown",
                unit.track_id or "default",
            )
        )

    def _association_candidate_pool(self, unit_id: str) -> list[MediaTextUnit]:
        now = time.monotonic()
        result: list[MediaTextUnit] = []
        for candidate_id, candidate in self.media_unit_store.items():
            if candidate_id == unit_id:
                continue
            seen = self.media_seen_monotonic.get(candidate_id, 0.0)
            if candidate_id in self.active_unit_ids or now - seen <= 20.0:
                result.append(candidate)
        return result[-80:]

    def _refresh_association_group(self, association_id: str) -> MediaAssociationGroup | None:
        group = self.association_groups.get(association_id)
        if group is None:
            return None
        units = [
            self.media_unit_store[unit_id]
            for unit_id in group.member_unit_ids
            if unit_id in self.media_unit_store
        ]
        if len(units) < 2:
            self.association_groups.pop(association_id, None)
            for unit_id in group.member_unit_ids:
                self.association_by_unit.pop(unit_id, None)
            self.stats.association_groups = len(self.association_groups)
            return None
        group.member_unit_ids = tuple(sorted(unit.unit_id for unit in units))
        group.preferred_unit_id = preferred_member(units, self.active_unit_ids)
        self.stats.association_groups = len(self.association_groups)
        return group

    def associate_media_unit(self, unit_id: str) -> MediaAssociationGroup | None:
        unit = self.media_unit_store.get(unit_id)
        if unit is None:
            return None

        current_id = self.association_by_unit.get(unit_id)
        if current_id:
            return self._refresh_association_group(current_id)

        best = None
        best_other = None
        for other in self._association_candidate_pool(unit_id):
            scored = score_association(unit, other, map_temporal=self.timeline_calibration.map_anchor)
            if scored is None:
                continue
            if best is None or scored.confidence > best.confidence:
                best = scored
                best_other = other
        if best is None or best_other is None:
            return None

        existing_group_id = self.association_by_unit.get(best_other.unit_id)
        if existing_group_id and existing_group_id in self.association_groups:
            group = self.association_groups[existing_group_id]
            member_scores = []
            for member_id in group.member_unit_ids:
                member = self.media_unit_store.get(member_id)
                if member is None:
                    continue
                scored = score_association(unit, member, map_temporal=self.timeline_calibration.map_anchor)
                if scored is None:
                    # Do not allow transitive drift (A~B, B~C, but A !~ C).
                    # A unit joins an established group only when it agrees with
                    # every surviving member under the same conservative gate.
                    return None
                member_scores.append(scored)
            members = set(group.member_unit_ids)
            members.add(unit.unit_id)
            group.member_unit_ids = tuple(sorted(members))
            confidences = [float(group.confidence), float(best.confidence)] + [
                float(item.confidence) for item in member_scores
            ]
            group.confidence = min(confidences)
            if group.relation == "equivalent" and any(
                item.relation != "equivalent" for item in [best, *member_scores]
            ):
                group.relation = "near_equivalent"
        else:
            group_id = association_id_for([unit.unit_id, best_other.unit_id])
            group = MediaAssociationGroup(
                association_id=group_id,
                relation=best.relation,
                confidence=float(best.confidence),
                member_unit_ids=tuple(sorted((unit.unit_id, best_other.unit_id))),
                policy="preserve_evidence_prefer_best",
            )
            self.association_groups[group_id] = group
            self.association_by_unit[best_other.unit_id] = group_id

        self.association_by_unit[unit.unit_id] = group.association_id
        for member_id in group.member_unit_ids:
            self.association_by_unit[member_id] = group.association_id
        group.preferred_unit_id = preferred_member(
            [self.media_unit_store[mid] for mid in group.member_unit_ids if mid in self.media_unit_store],
            self.active_unit_ids,
        )

        # Exact textual duplicates may safely reuse completed translations.
        # Near-equivalent text is deliberately NOT copied: the source evidence
        # remains independent and can be translated on its own.
        if normalize_text(unit.text) == normalize_text(best_other.text):
            for target, variant in best_other.translations.items():
                if target not in unit.translations:
                    unit.translations[target] = variant
                    self.stats.exact_translation_reuses += 1
            for target, variant in unit.translations.items():
                if target not in best_other.translations:
                    best_other.translations[target] = variant
                    self.stats.exact_translation_reuses += 1

        self.stats.association_updates += 1
        self.stats.association_groups = len(self.association_groups)
        return group

    def detach_media_association(self, unit_id: str) -> tuple[str | None, MediaAssociationGroup | None]:
        association_id = self.association_by_unit.pop(unit_id, None)
        if not association_id:
            return None, None
        group = self.association_groups.get(association_id)
        if group is None:
            return association_id, None
        group.member_unit_ids = tuple(mid for mid in group.member_unit_ids if mid != unit_id)
        updated = self._refresh_association_group(association_id)
        return association_id, updated

    def association_snapshot(self) -> list[dict]:
        groups = []
        for association_id in list(self.association_groups):
            group = self._refresh_association_group(association_id)
            if group is not None:
                groups.append(group.to_dict())
        return groups

    def reassociate_recent_media_units(self) -> list[MediaAssociationGroup]:
        updated: dict[str, MediaAssociationGroup] = {}
        recent_ids = [
            unit_id for unit_id in self.media_final_order
            if unit_id in self.media_unit_store
        ][-100:]
        recent_ids.extend(
            unit_id for unit_id in self.active_unit_ids
            if unit_id in self.media_unit_store and unit_id not in recent_ids
        )
        for unit_id in recent_ids:
            if unit_id in self.association_by_unit:
                continue
            group = self.associate_media_unit(unit_id)
            if group is not None:
                updated[group.association_id] = group
        if updated:
            self.stats.timeline_reassociations += len(updated)
        return list(updated.values())

    def remember_media_unit(self, unit: MediaTextUnit, *, active: bool = True) -> bool:
        existing = self.media_unit_store.get(unit.unit_id)
        if existing is not None and int(existing.revision) > int(unit.revision):
            return False
        if existing is not None and int(existing.revision) == int(unit.revision):
            unit.translations = {**existing.translations, **unit.translations}

        unit.metadata = {**unit.metadata, "active": bool(active)}
        self.media_unit_store[unit.unit_id] = unit
        self.media_seen_monotonic[unit.unit_id] = time.monotonic()
        if unit.stability == "final" and unit.unit_id not in self.media_final_order:
            self.media_final_order.append(unit.unit_id)
        if active:
            self.active_unit_ids.add(unit.unit_id)
            self.latest_active_unit_id = unit.unit_id
        self._prune_media_units()
        return True

    def remove_media_unit(self, unit_id: str) -> bool:
        existed = unit_id in self.media_unit_store
        unit = self.media_unit_store.get(unit_id)
        if unit is not None:
            unit.metadata = {**unit.metadata, "active": False}
        self.active_unit_ids.discard(unit_id)
        if self.latest_active_unit_id == unit_id:
            self.latest_active_unit_id = next(
                (candidate for candidate in reversed(self.media_final_order) if candidate in self.active_unit_ids),
                None,
            )
        association_id = self.association_by_unit.get(unit_id)
        if association_id:
            self._refresh_association_group(association_id)
        return existed

    def remember_cue(self, cue: CaptionCue) -> None:
        existing = self.cue_store.get(cue.cue_id)
        if existing is not None and existing.revision > cue.revision:
            return
        previous_active = self.active_cue_id
        if previous_active and previous_active != cue.cue_id:
            self.active_unit_ids.discard(previous_active)
            previous = self.cue_store.get(previous_active)
            if previous is not None and previous.stability != "final":
                self.cue_store.pop(previous_active, None)
                self.cue_seen_monotonic.pop(previous_active, None)
                self.remove_media_unit(previous_active)
                self.detach_media_association(previous_active)
                self.media_unit_store.pop(previous_active, None)
                self.media_seen_monotonic.pop(previous_active, None)
        self.cue_store[cue.cue_id] = cue
        unit = cue.to_media_text_unit()
        self.remember_media_unit(unit, active=True)
        self.cue_seen_monotonic[cue.cue_id] = time.monotonic()
        self.active_cue_id = cue.cue_id
        if cue.stability == "final" and cue.cue_id not in self.final_cue_order:
            self.final_cue_order.append(cue.cue_id)
        self._prune_cues()

    def remember_unit_translation(
        self,
        unit_id: str,
        revision: int,
        *,
        text: str,
        backend: str,
        route: tuple[str, ...],
        target_language: str | None = None,
        fallback_used: bool = False,
        degraded: bool = False,
        latency_ms: int | None = None,
    ) -> bool:
        unit = self.media_unit_store.get(unit_id)
        if unit is None or int(unit.revision) != int(revision):
            return False
        resolved_target = target_language or (route[-1] if route else self.target_languages[0])
        from app.language.models import TranslationResult

        unit.remember_translation(
            TranslationResult(
                text=text,
                backend=backend,
                route=route,
                fallback_used=fallback_used,
                degraded=degraded,
                latency_ms=latency_ms,
            ),
            resolved_target,
        )
        self.media_seen_monotonic[unit_id] = time.monotonic()
        return True

    def remember_translation(
        self,
        cue_id: str,
        revision: int,
        *,
        text: str,
        backend: str,
        route: tuple[str, ...],
        target_language: str | None = None,
        update_legacy: bool = True,
        fallback_used: bool = False,
        degraded: bool = False,
        latency_ms: int | None = None,
    ) -> None:
        cue = self.cue_store.get(cue_id)
        if cue is None or int(cue.revision) != int(revision):
            return
        resolved_target = target_language or (route[-1] if route else self.target_languages[0])
        if update_legacy:
            cue.translated_text = text
            cue.translation_backend = backend
            cue.translation_route = route
        self.remember_unit_translation(
            cue_id,
            revision,
            text=text,
            backend=backend,
            route=route,
            target_language=resolved_target,
            fallback_used=fallback_used,
            degraded=degraded,
            latency_ms=latency_ms,
        )
        self.cue_seen_monotonic[cue_id] = time.monotonic()

    def _prune_cues(self) -> None:
        cutoff = time.monotonic() - 300.0
        while self.final_cue_order:
            cue_id = self.final_cue_order[0]
            too_many = len(self.final_cue_order) > 300
            too_old = self.cue_seen_monotonic.get(cue_id, cutoff) < cutoff
            if not too_many and not too_old:
                break
            self.final_cue_order.popleft()
            if cue_id != self.active_cue_id:
                self.cue_store.pop(cue_id, None)
                self.cue_seen_monotonic.pop(cue_id, None)

    def _prune_media_units(self) -> None:
        cutoff = time.monotonic() - 300.0
        while self.media_final_order:
            unit_id = self.media_final_order[0]
            too_many = len(self.media_final_order) > 500
            too_old = self.media_seen_monotonic.get(unit_id, cutoff) < cutoff
            if not too_many and not too_old:
                break
            self.media_final_order.popleft()
            if unit_id not in self.active_unit_ids:
                self.detach_media_association(unit_id)
                self.media_unit_store.pop(unit_id, None)
                self.media_seen_monotonic.pop(unit_id, None)
                self.forget_audio_clip(unit_id)

    def clear_caption_buffer(self) -> None:
        self.cue_store.clear()
        self.final_cue_order.clear()
        self.cue_seen_monotonic.clear()
        self.active_cue_id = None

    def clear_media_buffer(self) -> None:
        self.media_unit_store.clear()
        self.media_final_order.clear()
        self.media_seen_monotonic.clear()
        self.active_unit_ids.clear()
        self.latest_active_unit_id = None
        self.association_groups.clear()
        self.association_by_unit.clear()
        self.audio_clip_store.clear()
        self.audio_clip_order.clear()
        self.audio_clip_bytes = 0
        self.stats.association_groups = 0

    def caption_snapshot(self) -> dict:
        self._prune_cues()
        active = self.cue_store.get(self.active_cue_id or "")
        finals = [
            self.cue_store[cue_id].to_dict()
            for cue_id in self.final_cue_order
            if cue_id in self.cue_store
        ]
        return {
            "active_cue": active.to_dict() if active is not None else None,
            "final_cues": finals,
            "limit": 300,
            "window_seconds": 300,
        }

    def media_snapshot(self) -> dict:
        self._prune_media_units()
        active_units = [
            self.media_unit_store[unit_id].to_dict()
            for unit_id in self.active_unit_ids
            if unit_id in self.media_unit_store
        ]
        active = self.media_unit_store.get(self.latest_active_unit_id or "")
        finals = [
            self.media_unit_store[unit_id].to_dict()
            for unit_id in self.media_final_order
            if unit_id in self.media_unit_store
        ]
        return {
            "active_unit": active.to_dict() if active is not None else None,
            "active_units": active_units,
            "final_units": finals,
            "associations": self.association_snapshot(),
            "timeline_calibrations": self.timeline_calibration.snapshot(),
            "limit": 500,
            "window_seconds": 300,
        }

    def touch(self) -> None:
        self.last_access_at = datetime.now(timezone.utc)

    def status(self) -> dict:
        return {
            "session_id": self.session_id,
            "playback_session_id": self.playback_session_id,
            "station_name": self.station_name,
            "source": self.source.to_dict(),
            "corpus_index_mode": self.corpus_index_mode,
            "source_language_mode": self.source_language_mode,
            "source_language": self.source_language,
            "target_languages": list(self.target_languages),
            "pipelines": {
                "audio_speech": self.audio_speech_enabled,
                "subtitle_tracks": self.subtitle_text_enabled,
                "visual_text": self.visual_text_enabled,
            },
            "asr_profile": {
                "has_initial_prompt": bool(self.asr_initial_prompt),
                "hotword_count": len([x for x in (self.asr_hotwords or "").split("、") if x]),
            },
            "created_at": self.created_at.isoformat(),
            "last_access_at": self.last_access_at.isoformat(),
            "rolling_language": self.rolling_language,
            "queues": {
                "audio": self.audio_queue.qsize(),
                "asr": self.asr_queue.qsize(),
                "translation": self.translation_queue.qsize(),
            },
            "stats": self.stats.__dict__.copy(),
            "caption_buffer": {
                "active_cue_id": self.active_cue_id,
                "final_count": len(self.final_cue_order),
                "stored_count": len(self.cue_store),
                "max_final_cues": 300,
                "window_seconds": 300,
            },
            "media_text_buffer": {
                "latest_active_unit_id": self.latest_active_unit_id,
                "active_unit_count": len(self.active_unit_ids),
                "final_count": len(self.media_final_order),
                "stored_count": len(self.media_unit_store),
                "max_final_units": 500,
                "window_seconds": 300,
            },
            "practice_audio_cache": {
                "clip_count": len(self.audio_clip_store),
                "bytes": self.audio_clip_bytes,
                "max_bytes": int(self.settings.practice_audio_cache_bytes),
            },
            "associations": {
                "group_count": len(self.association_groups),
                "member_count": len(self.association_by_unit),
                "policy": "preserve_evidence_prefer_best",
            },
            "timeline_calibrations": self.timeline_calibration.snapshot(),
        }


class LanguageSessionManager:
    def __init__(self, settings: Settings, corpus_store=None, interpretation_service=None) -> None:
        self.settings = settings
        self.corpus_store = corpus_store
        self.interpretation_service = interpretation_service
        self.compute_bridge = build_compute_bridge(settings)
        self.asr = (
            ComputeWhisperEngine(settings, self.compute_bridge)
            if self.compute_bridge is not None
            else MultilingualWhisperEngine(settings)
        )
        self.translator = AdaptiveTranslator(settings, self.compute_bridge)
        self.sessions: dict[str, LanguageSession] = {}
        self.lock = asyncio.Lock()
        self.sequence = itertools.count()

    @staticmethod
    def _raw_compute_server_status(compute_status: dict) -> dict:
        if isinstance(compute_status.get("server"), dict):
            return compute_status["server"]
        primary = compute_status.get("primary")
        if isinstance(primary, dict) and isinstance(primary.get("server"), dict):
            return primary["server"]
        return {}

    @classmethod
    def _compute_asr_loaded(cls, compute_status: dict) -> bool:
        server = cls._raw_compute_server_status(compute_status)
        if server:
            return bool((server.get("asr") or {}).get("loaded", False))
        heartbeat = compute_status.get("heartbeat")
        if isinstance(heartbeat, dict):
            return bool(heartbeat.get("asr_loaded", False))
        fallback = compute_status.get("fallback")
        if isinstance(fallback, dict) and isinstance(fallback.get("heartbeat"), dict):
            return bool(fallback["heartbeat"].get("asr_loaded", False))
        return False

    async def _publish_language_error(
        self,
        session: LanguageSession,
        *,
        stage: str,
        exc: Exception,
    ) -> None:
        offline = isinstance(exc, ComputeTransportUnavailable)
        auth_error = isinstance(exc, ComputeAuthenticationError)
        access_denied = isinstance(exc, ComputeAccessDeniedError)
        if auth_error:
            event_type = "language.compute_auth_error"
            category = "authentication_error"
            repeat_after = 60.0
        elif access_denied:
            event_type = "language.compute_access_denied"
            category = "source_not_allowed"
            repeat_after = 60.0
        elif offline:
            event_type = "language.compute_offline"
            category = "offline"
            repeat_after = 30.0
        else:
            event_type = "language.error"
            category = type(exc).__name__
            repeat_after = 10.0
        key = f"{stage}:{category}"
        now = time.monotonic()
        previous = session.last_error_event_monotonic.get(key, 0.0)
        session.stats.last_error = str(exc) if (auth_error or access_denied) else f"{type(exc).__name__}: {exc}"
        if now - previous < repeat_after:
            return
        session.last_error_event_monotonic[key] = now
        await session.events.publish(
            {
                "type": event_type,
                "stage": stage,
                "message": session.stats.last_error,
                "retrying": offline,
            }
        )

    def runtime_status(self) -> dict:
        asr_available, asr_error = self.asr.dependency_status()
        compute_status = (
            self.compute_bridge.status()
            if self.compute_bridge is not None
            else {"enabled": False, "online": False}
        )
        nllb_available = None
        nllb_error = None
        if self.settings.nllb_enabled:
            try:
                from app.language.translation import NllbTranslator

                nllb_available, nllb_error = NllbTranslator.dependency_status()
            except Exception as exc:
                nllb_available = False
                nllb_error = str(exc)

        return {
            "enabled": self.settings.language_enabled,
            "audio_input": "browser_web_audio_pcm16_16khz",
            "compute_bridge": compute_status,
            "asr": {
                "available": asr_available,
                "dependency_error": asr_error,
                "model": self.settings.asr_model,
                "device": self.settings.asr_device,
                "compute_type": self.settings.asr_compute_type,
                "model_loaded": (
                    self._compute_asr_loaded(compute_status)
                    if self.compute_bridge is not None
                    else self.asr.model is not None
                ),
                "loaded_device": self.asr.loaded_device,
                "loaded_compute_type": self.asr.loaded_compute_type,
                "load_error": self.asr.model_error,
                "adaptive_multilingual": True,
            },
            "translation": {
                **self.translator.status(),
                "target": self.settings.translation_target,
                "nllb_dependencies_available": nllb_available,
                "nllb_dependency_error": nllb_error,
            },
            "install_hint": (
                "Start JP-DTT Raw Compute Server on the Windows 11 host and verify "
                f"{self.settings.compute_url}/health from the VM. Video remains "
                "available while language compute is offline; later cues resume automatically."
            ),
        }

    async def create(
        self,
        *,
        playback_session_id: str | None = None,
        station_name: str | None = None,
        source_kind: str = "legacy_playback",
        source_id: str | None = None,
        source_label: str | None = None,
        source_capabilities: dict[str, bool] | None = None,
        source_metadata: dict | None = None,
        source_language_mode: str = "auto",
        source_language: str | None = None,
        target_languages: tuple[str, ...] | None = None,
        audio_speech_enabled: bool = True,
        subtitle_text_enabled: bool = False,
        visual_text_enabled: bool = False,
        corpus_index_mode: str = "off",
        asr_initial_prompt: str | None = None,
        asr_hotwords: str | None = None,
    ) -> LanguageSession:
        if not self.settings.language_enabled:
            raise LanguageDependencyError("Language assistance is disabled")
        # A network compute outage must not prevent creation of the in-VM
        # language session. Audio/VAD stay alive and later cues resume
        # automatically when the host compute server returns. Local-only mode
        # still validates its dependencies before creating a session.
        if audio_speech_enabled and self.compute_bridge is None:
            available, error = self.asr.dependency_status()
            if not available:
                raise LanguageDependencyError(
                    "Language compute backend is unavailable. " + (error or "")
                )

        resolved_source_id = source_id or playback_session_id or uuid.uuid4().hex
        resolved_label = source_label or station_name
        resolved_targets = tuple(
            item for item in (target_languages or (self.settings.translation_target,)) if item
        ) or (self.settings.translation_target,)
        normalized_mode = str(source_language_mode or "auto").lower()
        if normalized_mode not in {"auto", "auto_lock", "fixed"}:
            raise ValueError(f"unsupported source_language_mode: {source_language_mode}")
        if normalized_mode == "fixed" and not source_language:
            raise ValueError("source_language is required when source_language_mode=fixed")
        normalized_corpus_mode = str(corpus_index_mode or "off").lower()
        if normalized_corpus_mode not in {"off", "session", "library", "selected"}:
            raise ValueError(f"unsupported corpus_index_mode: {corpus_index_mode}")

        session = LanguageSession(
            session_id=uuid.uuid4().hex,
            playback_session_id=playback_session_id,
            station_name=station_name,
            source=MediaSourceDescriptor(
                kind=source_kind,
                source_id=resolved_source_id,
                label=resolved_label,
                capabilities=dict(source_capabilities or {"audio": True}),
                metadata=dict(source_metadata or {}),
            ),
            source_language_mode=normalized_mode,
            source_language=source_language,
            target_languages=resolved_targets,
            audio_speech_enabled=bool(audio_speech_enabled),
            subtitle_text_enabled=bool(subtitle_text_enabled),
            visual_text_enabled=bool(visual_text_enabled),
            corpus_index_mode=normalized_corpus_mode,
            asr_initial_prompt=(asr_initial_prompt if asr_initial_prompt is not None else self.settings.asr_initial_prompt),
            asr_hotwords=(asr_hotwords if asr_hotwords is not None else self.settings.asr_hotwords),
            settings=self.settings,
            asr=self.asr,
            translator=self.translator,
            rolling_language=(source_language if normalized_mode == "fixed" else None),
        )
        if session.audio_speech_enabled:
            session.tasks.extend(
                [
                    asyncio.create_task(self._audio_worker(session)),
                    asyncio.create_task(self._asr_worker(session)),
                ]
            )
        session.tasks.append(asyncio.create_task(self._translation_worker(session)))
        async with self.lock:
            self.sessions[session.session_id] = session
        return session

    async def get(self, session_id: str) -> LanguageSession | None:
        async with self.lock:
            session = self.sessions.get(session_id)
        if session is not None:
            session.touch()
        return session

    async def feed_audio(self, session_id: str, data: bytes) -> bool:
        session = await self.get(session_id)
        if session is None or session.closed or not session.audio_speech_enabled:
            return False
        session.stats.audio_bytes += len(data)
        try:
            session.audio_queue.put_nowait(("audio", data))
        except asyncio.QueueFull:
            session.stats.last_error = "audio_queue_full"
            return False
        return True

    async def reset_timeline(self, session_id: str, reason: str) -> bool:
        session = await self.get(session_id)
        if session is None or session.closed:
            return False
        if session.audio_speech_enabled:
            await session.audio_queue.put(("reset", reason))
        else:
            session.epoch += 1
            session.stats.timeline_resets += 1
            session.previous_original_text = None
            session.previous_text_by_context.clear()
            session.clear_media_buffer()
            session.timeline_calibration.clear()
            await session.events.publish(
                {
                    "type": "language.timeline_reset",
                    "reason": str(reason),
                    "epoch": session.epoch,
                }
            )
        if self.interpretation_service is not None:
            await self.interpretation_service.reset(session, reason)
        return True

    async def ingest_media_text(
        self,
        session_id: str,
        unit: MediaTextUnit,
        *,
        translate: bool = True,
        active: bool = True,
    ) -> bool:
        session = await self.get(session_id)
        if session is None or session.closed:
            return False
        if unit.modality == "subtitle" and not session.subtitle_text_enabled:
            return False
        if unit.modality == "visual" and not session.visual_text_enabled:
            return False

        source_language = unit.source_language
        if session.source_language_mode == "fixed" and session.source_language:
            source_language = session.source_language
        elif source_language and source_language != "auto":
            session.stats.last_language = source_language
            if session.source_language_mode == "auto_lock" and session.source_language is None:
                session.source_language = source_language
        if not source_language:
            source_language = session.source_language or "auto"

        normalized = MediaTextUnit(
            unit_id=unit.unit_id,
            revision=unit.revision,
            stability=unit.stability,
            text=unit.text,
            source_language=source_language,
            language_probability=unit.language_probability,
            language_mode=unit.language_mode,
            modality=unit.modality,
            origin_kind=unit.origin_kind,
            temporal=unit.temporal,
            spatial=unit.spatial,
            track_id=unit.track_id,
            language_candidates=unit.language_candidates,
            translations=dict(unit.translations),
            metadata={**unit.metadata, "epoch": session.epoch},
        )
        if not session.remember_media_unit(normalized, active=active):
            return False

        session.stats.media_text_units += 1
        if normalized.modality == "subtitle":
            session.stats.subtitle_text_units += 1
        elif normalized.modality == "visual":
            session.stats.visual_text_units += 1
        association = session.associate_media_unit(normalized.unit_id)
        await session.events.publish(
            {"type": "media.text.upsert", "unit": normalized.to_dict()}
        )
        if association is not None:
            await session.events.publish(
                {"type": "media.association.upsert", "association": association.to_dict()}
            )
        await self._corpus_upsert(session, normalized.unit_id)
        if self.interpretation_service is not None:
            await self.interpretation_service.consider_unit(session, normalized.unit_id)
        missing_targets = [
            target for target in session.target_languages
            if target not in normalized.translations
        ]
        if translate and normalized.stability == "final" and missing_targets:
            try:
                session.translation_queue.put_nowait(
                    MediaTranslationJob(normalized.unit_id, normalized.revision, False)
                )
            except asyncio.QueueFull:
                try:
                    session.translation_queue.get_nowait()
                    session.translation_queue.task_done()
                    session.stats.dropped_translations += 1
                    session.translation_queue.put_nowait(
                        MediaTranslationJob(normalized.unit_id, normalized.revision, False)
                    )
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    session.stats.last_error = "translation_queue_full"
        return True

    async def ingest_timeline_sample(
        self,
        session_id: str,
        sample: TimelineSample,
    ) -> dict | None:
        session = await self.get(session_id)
        if session is None or session.closed:
            return None
        state, discontinuity = session.timeline_calibration.add(sample)
        session.stats.timeline_samples += 1
        session.stats.timeline_calibration_updates += 1
        if discontinuity:
            session.stats.timeline_discontinuities += 1
        payload = state.to_dict()
        await session.events.publish({
            "type": "media.timeline.calibration",
            "calibration": payload,
            "discontinuity": discontinuity,
        })
        if state.stable:
            for group in session.reassociate_recent_media_units():
                await session.events.publish({
                    "type": "media.association.upsert",
                    "association": group.to_dict(),
                })
                for member_unit_id in group.member_unit_ids:
                    await self._corpus_upsert(session, member_unit_id)
        return payload

    async def _corpus_upsert(self, session: LanguageSession, unit_id: str) -> None:
        if self.corpus_store is None or session.corpus_index_mode in {"off", "selected"}:
            return
        try:
            await self.corpus_store.upsert_from_session(session, unit_id)
        except Exception as exc:
            session.stats.last_error = f"corpus_index:{type(exc).__name__}: {exc}"

    async def remove_media_text(self, session_id: str, unit_id: str) -> bool:
        session = await self.get(session_id)
        if session is None or session.closed:
            return False
        association_id = session.association_by_unit.get(unit_id)
        if not session.remove_media_unit(unit_id):
            return False
        await session.events.publish({"type": "media.text.remove", "unit_id": unit_id})
        if association_id:
            association = session._refresh_association_group(association_id)
            if association is not None:
                await session.events.publish(
                    {"type": "media.association.upsert", "association": association.to_dict()}
                )
        return True

    async def close(self, session_id: str) -> None:
        async with self.lock:
            session = self.sessions.pop(session_id, None)
        if session is None:
            return
        if self.interpretation_service is not None:
            await self.interpretation_service.close_session(session)
        session.closed = True
        for task in session.tasks:
            task.cancel()
        await asyncio.gather(*session.tasks, return_exceptions=True)
        if self.corpus_store is not None:
            await self.corpus_store.remove_session_records(session_id)

    async def cleanup_idle_sessions(self) -> int:
        cutoff = datetime.now(timezone.utc) - timedelta(
            seconds=self.settings.language_idle_seconds
        )
        async with self.lock:
            expired = [
                sid
                for sid, session in self.sessions.items()
                if session.last_access_at < cutoff
            ]
        for sid in expired:
            await self.close(sid)
        return len(expired)

    async def close_all(self) -> None:
        async with self.lock:
            ids = list(self.sessions)
        for sid in ids:
            await self.close(sid)

    async def list_status(self) -> list[dict]:
        async with self.lock:
            sessions = list(self.sessions.values())
        return [session.status() for session in sessions]

    async def _audio_worker(self, session: LanguageSession) -> None:
        vad = AdaptiveEnergyVad(
            min_silence_ms=self.settings.asr_vad_min_silence_ms,
            max_utterance_seconds=self.settings.asr_max_utterance_seconds,
        )
        pcm_buffer = bytearray()
        cue_id: str | None = None
        revision = 0
        last_partial_sample = 0
        partial_interval_samples = round(
            self.settings.asr_partial_interval_ms * 16_000 / 1000
        )
        min_partial_samples = round(
            self.settings.asr_min_partial_ms * 16_000 / 1000
        )

        while True:
            kind, payload = await session.audio_queue.get()
            try:
                if kind == "reset":
                    session.epoch += 1
                    session.stats.timeline_resets += 1
                    vad.reset()
                    pcm_buffer.clear()
                    cue_id = None
                    revision = 0
                    last_partial_sample = 0
                    session.partial_raw_text.clear()
                    session.partial_stable_text.clear()
                    session.latest_revision.clear()
                    session.finalized_cues.clear()
                    session.previous_original_text = None
                    session.previous_text_by_context.clear()
                    session.clear_caption_buffer()
                    session.clear_media_buffer()
                    session.timeline_calibration.clear()
                    await session.events.publish(
                        {
                            "type": "language.timeline_reset",
                            "reason": str(payload),
                            "epoch": session.epoch,
                        }
                    )
                    continue

                pcm_buffer.extend(payload)
                frame_bytes = FRAME_SAMPLES * 2
                while len(pcm_buffer) >= frame_bytes:
                    frame = bytes(pcm_buffer[:frame_bytes])
                    del pcm_buffer[:frame_bytes]
                    session.stats.audio_frames += 1

                    was_speaking = vad.speaking
                    completed = vad.feed(frame)
                    if not was_speaking and vad.speaking:
                        cue_id = uuid.uuid4().hex
                        revision = 0
                        last_partial_sample = vad.total_samples

                    if self.settings.asr_partial_enabled and vad.speaking and cue_id:
                        snapshot = vad.snapshot()
                        if (
                            snapshot is not None
                            and snapshot.end_sample - snapshot.start_sample
                            >= min_partial_samples
                            and vad.total_samples - last_partial_sample
                            >= partial_interval_samples
                        ):
                            revision += 1
                            submitted = self._submit_partial(
                                session,
                                cue_id=cue_id,
                                revision=revision,
                                utterance=snapshot,
                            )
                            if submitted:
                                last_partial_sample = vad.total_samples

                    for utterance in completed:
                        session.stats.utterances += 1
                        final_cue_id = cue_id or uuid.uuid4().hex
                        revision += 1
                        await self._submit_final(
                            session,
                            cue_id=final_cue_id,
                            revision=revision,
                            utterance=utterance,
                        )
                        cue_id = None
                        revision = 0
                        last_partial_sample = 0
            finally:
                session.audio_queue.task_done()

    def _submit_partial(
        self,
        session: LanguageSession,
        *,
        cue_id: str,
        revision: int,
        utterance: SpeechUtterance,
    ) -> bool:
        session.latest_revision[cue_id] = revision
        job = AsrJob(
            priority=10,
            sequence=next(self.sequence),
            epoch=session.epoch,
            cue_id=cue_id,
            revision=revision,
            partial=True,
            utterance=utterance,
        )
        try:
            session.asr_queue.put_nowait((job.priority, job.sequence, job))
            session.stats.partial_jobs += 1
            return True
        except asyncio.QueueFull:
            session.stats.dropped_partial_jobs += 1
            return False

    async def _submit_final(
        self,
        session: LanguageSession,
        *,
        cue_id: str,
        revision: int,
        utterance: SpeechUtterance,
    ) -> None:
        session.latest_revision[cue_id] = revision
        job = AsrJob(
            priority=0,
            sequence=next(self.sequence),
            epoch=session.epoch,
            cue_id=cue_id,
            revision=revision,
            partial=False,
            utterance=utterance,
        )
        await session.asr_queue.put((job.priority, job.sequence, job))
        session.stats.final_jobs += 1

    @staticmethod
    def _job_stale(session: LanguageSession, job: AsrJob) -> bool:
        if job.epoch != session.epoch:
            return True
        if job.partial and job.cue_id in session.finalized_cues:
            return True
        return job.revision < session.latest_revision.get(job.cue_id, job.revision)

    @staticmethod
    def _stable_partial_prefix(previous: str, current: str) -> str:
        left = previous.strip()
        right = current.strip()
        if not left or not right:
            return ""
        limit = min(len(left), len(right))
        index = 0
        while index < limit and left[index] == right[index]:
            index += 1
        value = left[:index].rstrip()
        value = re.sub(r"[、。，．！？!?：:；;…\-—\s]+$", "", value).rstrip()
        compact = "".join(value.split())
        if len(compact) < 6:
            return ""
        # Avoid exposing half of an English word at the end of a Japanese cue.
        if value and value[-1].isascii() and value[-1].isalnum():
            value = re.sub(r"[A-Za-z0-9_]+$", "", value).rstrip()
        return value

    def _accept_asr_result(
        self,
        session: LanguageSession,
        job: AsrJob,
        result,
    ) -> bool:
        text = str(result.text or "").strip()
        if not text:
            return False
        normalized = "".join(text.split())
        hallucinations = {
            "ご視聴ありがとうございました",
            "ありがとうございました",
            "チャンネル登録をお願いします",
        }
        if normalized in {"".join(item.split()) for item in hallucinations}:
            return False
        if result.compression_ratio is not None and float(result.compression_ratio) > 2.8:
            return False
        if job.partial:
            if result.avg_logprob is not None and float(result.avg_logprob) < -0.70:
                return False
            if result.no_speech_probability is not None and float(result.no_speech_probability) > 0.55:
                return False
            return job.utterance.duration_ms >= 1400 and len(normalized) >= 3
        if result.avg_logprob is not None and float(result.avg_logprob) < self.settings.asr_final_min_avg_logprob:
            return False
        if result.no_speech_probability is not None and float(result.no_speech_probability) > self.settings.asr_final_max_no_speech:
            return False
        if job.utterance.duration_ms < 520 and len(normalized) > 16:
            return False
        return True

    async def _asr_worker(self, session: LanguageSession) -> None:
        while True:
            _, _, job = await session.asr_queue.get()
            try:
                if self._job_stale(session, job):
                    continue
                forced_language = (
                    session.source_language
                    if session.source_language_mode == "fixed"
                    else None
                )
                if job.partial:
                    result = await session.asr.transcribe(
                        job.utterance,
                        partial=True,
                        rolling_language=session.rolling_language,
                        forced_language=forced_language,
                        initial_prompt=session.asr_initial_prompt,
                        hotwords=session.asr_hotwords,
                        client_id=self.settings.compute_client_id,
                        session_id=session.session_id,
                        cue_id=job.cue_id,
                        revision=job.revision,
                    )
                elif forced_language:
                    result = await session.asr.transcribe(
                        job.utterance,
                        partial=False,
                        rolling_language=session.rolling_language,
                        forced_language=forced_language,
                        initial_prompt=session.asr_initial_prompt,
                        hotwords=session.asr_hotwords,
                        client_id=self.settings.compute_client_id,
                        session_id=session.session_id,
                        cue_id=job.cue_id,
                        revision=job.revision,
                    )
                else:
                    result = await session.asr.transcribe_final_with_review(
                        job.utterance,
                        rolling_language=session.rolling_language,
                        initial_prompt=session.asr_initial_prompt,
                        hotwords=session.asr_hotwords,
                        client_id=self.settings.compute_client_id,
                        session_id=session.session_id,
                        cue_id=job.cue_id,
                        revision=job.revision,
                    )
                if result is None or self._job_stale(session, job):
                    continue
                if not self._accept_asr_result(session, job, result):
                    session.stats.rejected_asr_results += 1
                    continue

                display_text = result.text
                if job.partial:
                    previous_raw = session.partial_raw_text.get(job.cue_id)
                    session.partial_raw_text[job.cue_id] = result.text
                    if previous_raw is None:
                        continue
                    stable = self._stable_partial_prefix(previous_raw, result.text)
                    previous_stable = session.partial_stable_text.get(job.cue_id, "")
                    if not stable or len(stable) <= len(previous_stable) + 1:
                        continue
                    session.partial_stable_text[job.cue_id] = stable
                    display_text = stable
                    session.stats.stable_partial_captions += 1
                else:
                    session.finalized_cues.add(job.cue_id)
                    session.partial_raw_text.pop(job.cue_id, None)
                    session.partial_stable_text.pop(job.cue_id, None)
                    if (
                        session.source_language_mode != "fixed"
                        and result.language_probability >= 0.78
                        and job.utterance.duration_ms >= 1200
                    ):
                        session.rolling_language = result.source_language
                        if session.source_language_mode == "auto_lock":
                            session.source_language = result.source_language
                    session.stats.last_language = result.source_language

                cue = CaptionCue(
                    cue_id=job.cue_id,
                    revision=job.revision,
                    stability="partial" if job.partial else "final",
                    original_text=display_text,
                    source_language=result.source_language,
                    language_probability=result.language_probability,
                    language_mode=result.language_mode,
                    start_audio_ms=job.utterance.start_ms,
                    end_audio_ms=job.utterance.end_ms,
                    language_candidates=result.candidates,
                    metadata={
                        "avg_logprob": result.avg_logprob,
                        "no_speech_probability": result.no_speech_probability,
                        "compression_ratio": result.compression_ratio,
                        "epoch": job.epoch,
                    },
                )
                session.remember_cue(cue)
                if not job.partial:
                    session.remember_audio_clip(cue.cue_id, job.utterance.pcm_s16le)
                await session.events.publish(
                    {"type": "caption.upsert", "cue": cue.to_dict()}
                )
                unit = session.media_unit_store.get(cue.cue_id)
                if unit is not None:
                    association = session.associate_media_unit(cue.cue_id) if not job.partial else None
                    await session.events.publish(
                        {"type": "media.text.upsert", "unit": unit.to_dict()}
                    )
                    if association is not None:
                        await session.events.publish(
                            {"type": "media.association.upsert", "association": association.to_dict()}
                        )
                    if not job.partial:
                        await self._corpus_upsert(session, unit.unit_id)
                    elif self.interpretation_service is not None:
                        await self.interpretation_service.consider_partial(
                            session,
                            cue_id=job.cue_id,
                            revision=job.revision,
                            text=display_text,
                            source_language=result.source_language,
                            language_mode=result.language_mode,
                        )
                session.stats.captions += 1

                if not job.partial:
                    # Translation is allowed to lag behind the original subtitle.
                    # Do not discard every cue merely because a 1-2 second LLM
                    # translation completes after the next ASR cue appears.
                    job_to_translate = MediaTranslationJob(cue.cue_id, cue.revision, True)
                    try:
                        session.translation_queue.put_nowait(job_to_translate)
                    except asyncio.QueueFull:
                        try:
                            session.translation_queue.get_nowait()
                            session.translation_queue.task_done()
                            session.stats.dropped_translations += 1
                            session.translation_queue.put_nowait(job_to_translate)
                        except (asyncio.QueueEmpty, asyncio.QueueFull):
                            session.stats.last_error = "translation_queue_full"
            except asyncio.CancelledError:
                raise
            except ComputeStaleResult:
                session.stats.dropped_partial_jobs += 1
            except Exception as exc:
                await self._publish_language_error(session, stage="asr", exc=exc)
            finally:
                session.asr_queue.task_done()

    async def _translation_worker(self, session: LanguageSession) -> None:
        while True:
            job: MediaTranslationJob = await session.translation_queue.get()
            try:
                unit = session.media_unit_store.get(job.unit_id)
                if unit is None or int(unit.revision) != int(job.revision):
                    continue
                primary_target = session.target_languages[0]
                context_key = session._translation_context_key(unit)
                previous_text = session.previous_text_by_context.get(context_key)
                legacy_cue = session.cue_store.get(unit.unit_id) if job.legacy_caption else None

                for target_language in session.target_languages:
                    request = TranslationRequest(
                        text=unit.text,
                        source_language=unit.source_language or "auto",
                        target_language=target_language,
                        language_mode=unit.language_mode,
                        previous_original_text=previous_text,
                        source_label=session.source.label,
                        station_name=session.station_name,
                        client_id=self.settings.compute_client_id,
                        session_id=session.session_id,
                        cue_id=unit.unit_id,
                        revision=unit.revision,
                        priority=20,
                    )
                    result = await session.translator.translate(request)
                    if result is None:
                        if legacy_cue is not None and target_language == primary_target:
                            await session.events.publish(
                                {
                                    "type": "caption.translation_unavailable",
                                    "cue_id": unit.unit_id,
                                    "revision": unit.revision,
                                }
                            )
                        await session.events.publish(
                            {
                                "type": "media.translation_unavailable",
                                "unit_id": unit.unit_id,
                                "revision": unit.revision,
                                "target_language": target_language,
                            }
                        )
                        continue

                    session.stats.translations += 1
                    is_primary = target_language == primary_target
                    if legacy_cue is not None:
                        session.remember_translation(
                            unit.unit_id,
                            unit.revision,
                            text=result.text,
                            backend=result.backend,
                            route=result.route,
                            target_language=target_language,
                            update_legacy=is_primary,
                            fallback_used=result.fallback_used,
                            degraded=result.degraded,
                            latency_ms=result.latency_ms,
                        )
                    else:
                        session.remember_unit_translation(
                            unit.unit_id,
                            unit.revision,
                            text=result.text,
                            backend=result.backend,
                            route=result.route,
                            target_language=target_language,
                            fallback_used=result.fallback_used,
                            degraded=result.degraded,
                            latency_ms=result.latency_ms,
                        )

                    if is_primary and legacy_cue is not None:
                        await session.events.publish(
                            {
                                "type": "caption.translation",
                                "cue_id": unit.unit_id,
                                "revision": unit.revision,
                                "translated_text": result.text,
                                "source_original_text": legacy_cue.original_text,
                                "source_start_audio_ms": legacy_cue.start_audio_ms,
                                "source_end_audio_ms": legacy_cue.end_audio_ms,
                                "translation_backend": result.backend,
                                "translation_route": list(result.route),
                                "fallback_used": result.fallback_used,
                                "degraded": result.degraded,
                                "latency_ms": result.latency_ms,
                            }
                        )

                    await session.events.publish(
                        {
                            "type": "media.translation",
                            "unit_id": unit.unit_id,
                            "revision": unit.revision,
                            "target_language": target_language,
                            "translation": {
                                "text": result.text,
                                "backend": result.backend,
                                "route": list(result.route),
                                "fallback_used": result.fallback_used,
                                "degraded": result.degraded,
                                "latency_ms": result.latency_ms,
                            },
                        }
                    )
                    await self._corpus_upsert(session, unit.unit_id)
                    if self.interpretation_service is not None:
                        await self.interpretation_service.consider_unit(
                            session, unit.unit_id, target_language=target_language
                        )
                session.previous_text_by_context[context_key] = unit.text
                if legacy_cue is not None:
                    session.previous_original_text = unit.text
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                await self._publish_language_error(
                    session, stage="translation", exc=exc
                )
            finally:
                session.translation_queue.task_done()
