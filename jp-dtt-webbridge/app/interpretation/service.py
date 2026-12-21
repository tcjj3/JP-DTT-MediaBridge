from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass, field
from datetime import datetime, timezone
import hashlib
import math
import time
import uuid
from typing import Any

from app.language.models import MediaTextUnit, TranslationRequest
from app.interpretation.advisors import (
    BuiltinHeuristicSemanticCommitAdvisor,
    BuiltinTrajectorySemanticCommitAdvisor,
    SemanticCommitAdvisor,
    SemanticCommitContext,
    SemanticCommitObservation,
)


SOURCE_CLAUSE_DELIMITERS = "、，,；;：:。！？!?"
TARGET_CLAUSE_DELIMITERS = "、，,；;：:。！？!?"


@dataclass
class InterpretationConfig:
    enabled: bool = False
    target_language: str = "zh-Hans"
    commit_policy: str = "final_translation"  # final_translation | stable_phrase | semantic_phrase
    commit_delay_ms: int = 220
    max_lag_ms: int = 8000
    queue_max: int = 8
    overflow_policy: str = "drop_oldest"
    provider_id: str | None = None
    voice: str | None = None
    speed: float = 1.0
    response_format: str = "mp3"
    original_audio_mode: str = "duck"  # mix | duck | mute
    ducking_gain: float = 0.18
    phrase_min_source_chars: int = 6
    phrase_min_target_chars: int = 3
    phrase_queue_max: int = 4
    phrase_max_lag_ms: int = 3500
    divergence_policy: str = "restate_final"  # restate_final | skip_final
    semantic_agreement_rounds: int = 3
    semantic_source_lookahead_chars: int = 6
    semantic_min_agreement_ratio: float = 0.72
    semantic_min_source_chars: int = 10
    semantic_min_target_chars: int = 4
    semantic_advisor_id: str = "builtin-heuristic-v1"
    semantic_advisor_min_score: float = 0.72
    semantic_shadow_advisor_ids: tuple[str, ...] = ()
    semantic_shadow_min_score: float = 0.72
    semantic_shadow_max_records: int = 128

    def normalized(self) -> "InterpretationConfig":
        policy = str(self.commit_policy or "final_translation").strip().lower()
        if policy not in {"final_translation", "stable_phrase", "semantic_phrase"}:
            raise ValueError(f"unsupported interpretation commit_policy: {policy}")
        overflow = str(self.overflow_policy or "drop_oldest").strip().lower()
        if overflow not in {"drop_oldest", "drop_newest"}:
            raise ValueError(f"unsupported interpretation overflow_policy: {overflow}")
        audio_mode = str(self.original_audio_mode or "duck").strip().lower()
        if audio_mode not in {"mix", "duck", "mute"}:
            raise ValueError(f"unsupported original_audio_mode: {audio_mode}")
        divergence = str(self.divergence_policy or "restate_final").strip().lower()
        if divergence not in {"restate_final", "skip_final"}:
            raise ValueError(f"unsupported divergence_policy: {divergence}")
        return InterpretationConfig(
            enabled=bool(self.enabled),
            target_language=str(self.target_language or "").strip() or "zh-Hans",
            commit_policy=policy,
            commit_delay_ms=max(0, min(5000, int(self.commit_delay_ms))),
            max_lag_ms=max(500, min(60000, int(self.max_lag_ms))),
            queue_max=max(1, min(64, int(self.queue_max))),
            overflow_policy=overflow,
            provider_id=(str(self.provider_id).strip() if self.provider_id else None),
            voice=(str(self.voice).strip() if self.voice else None),
            speed=max(0.25, min(4.0, float(self.speed or 1.0))),
            response_format=str(self.response_format or "mp3").lower(),
            original_audio_mode=audio_mode,
            ducking_gain=max(0.0, min(1.0, float(self.ducking_gain))),
            phrase_min_source_chars=max(3, min(80, int(self.phrase_min_source_chars))),
            phrase_min_target_chars=max(1, min(80, int(self.phrase_min_target_chars))),
            phrase_queue_max=max(1, min(16, int(self.phrase_queue_max))),
            phrase_max_lag_ms=max(500, min(15000, int(self.phrase_max_lag_ms))),
            divergence_policy=divergence,
            semantic_agreement_rounds=max(2, min(6, int(self.semantic_agreement_rounds))),
            semantic_source_lookahead_chars=max(2, min(40, int(self.semantic_source_lookahead_chars))),
            semantic_min_agreement_ratio=max(0.50, min(1.0, float(self.semantic_min_agreement_ratio))),
            semantic_min_source_chars=max(4, min(120, int(self.semantic_min_source_chars))),
            semantic_min_target_chars=max(2, min(120, int(self.semantic_min_target_chars))),
            semantic_advisor_id=str(self.semantic_advisor_id or "builtin-heuristic-v1").strip() or "builtin-heuristic-v1",
            semantic_advisor_min_score=max(0.0, min(1.0, float(self.semantic_advisor_min_score))),
            semantic_shadow_advisor_ids=tuple(dict.fromkeys(str(x).strip() for x in (self.semantic_shadow_advisor_ids or ()) if str(x).strip())),
            semantic_shadow_min_score=max(0.0, min(1.0, float(self.semantic_shadow_min_score))),
            semantic_shadow_max_records=max(16, min(2048, int(self.semantic_shadow_max_records))),
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self.normalized())


@dataclass
class PendingCommit:
    generation: int
    epoch: int
    unit_id: str
    revision: int
    target_language: str
    text_hash: str
    enqueued_monotonic: float
    text_override: str | None = None
    source_text_override: str | None = None
    commit_kind: str = "final"
    correction: bool = False


@dataclass
class PartialCandidate:
    generation: int
    epoch: int
    cue_id: str
    revision: int
    source_text: str
    safe_source_prefix: str
    source_language: str
    language_mode: str
    enqueued_monotonic: float
    boundary_kind: str = "explicit_clause_delimiter"


@dataclass
class PartialTracker:
    cue_id: str
    last_revision: int = 0
    last_source_prefix: str = ""
    last_translation: str = ""
    committed_source_prefix: str = ""
    committed_target_prefix: str = ""
    divergence_reported: bool = False
    semantic_observations: list[SemanticCommitObservation] = field(default_factory=list)
    shadow_accepts: dict[str, dict[str, Any]] = field(default_factory=dict)
    active_semantic_accept_monotonic: float | None = None


@dataclass
class InterpretationState:
    config: InterpretationConfig
    generation: int = 0
    sequence: int = 0
    queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=8))
    worker: asyncio.Task | None = None
    partial_queue: asyncio.Queue = field(default_factory=lambda: asyncio.Queue(maxsize=4))
    partial_worker: asyncio.Task | None = None
    partial_trackers: dict[str, PartialTracker] = field(default_factory=dict)
    seen_signatures: set[str] = field(default_factory=set)
    committed: int = 0
    phrase_commits: int = 0
    semantic_commits: int = 0
    semantic_candidates: int = 0
    semantic_guard_rejections: int = 0
    advisor_decisions: int = 0
    advisor_accepts: int = 0
    advisor_rejections: int = 0
    partial_translations: int = 0
    divergences: int = 0
    dropped: int = 0
    stale: int = 0
    acknowledged_started: int = 0
    acknowledged_ended: int = 0
    acknowledged_failed: int = 0
    last_commit_id: str | None = None
    last_advisor_decision: dict[str, Any] | None = None
    shadow_records: list[dict[str, Any]] = field(default_factory=list)
    shadow_metrics: dict[str, dict[str, Any]] = field(default_factory=dict)
    shadow_evaluations: int = 0
    shadow_accepts: int = 0
    shadow_rejections: int = 0
    shadow_validated: int = 0
    shadow_would_diverge: int = 0
    last_error: str | None = None

    def status(self) -> dict[str, Any]:
        return {
            "config": self.config.to_dict(),
            "generation": self.generation,
            "queue_depth": self.queue.qsize(),
            "phrase_queue_depth": self.partial_queue.qsize(),
            "stats": {
                "committed": self.committed,
                "phrase_commits": self.phrase_commits,
                "semantic_commits": self.semantic_commits,
                "semantic_candidates": self.semantic_candidates,
                "semantic_guard_rejections": self.semantic_guard_rejections,
                "advisor_decisions": self.advisor_decisions,
                "advisor_accepts": self.advisor_accepts,
                "advisor_rejections": self.advisor_rejections,
                "shadow_evaluations": self.shadow_evaluations,
                "shadow_accepts": self.shadow_accepts,
                "shadow_rejections": self.shadow_rejections,
                "shadow_validated": self.shadow_validated,
                "shadow_would_diverge": self.shadow_would_diverge,
                "partial_translations": self.partial_translations,
                "divergences": self.divergences,
                "dropped": self.dropped,
                "stale": self.stale,
                "acknowledged_started": self.acknowledged_started,
                "acknowledged_ended": self.acknowledged_ended,
                "acknowledged_failed": self.acknowledged_failed,
            },
            "last_commit_id": self.last_commit_id,
            "last_advisor_decision": self.last_advisor_decision,
            "shadow_recent": self.shadow_records[-10:],
            "last_error": self.last_error,
        }


class InterpretationService:
    """Session-scoped irreversible speech scheduler.

    ``final_translation`` keeps alpha17 sentence-level behavior.
    ``stable_phrase`` is alpha18's conservative phrase path: only ASR text that
    has already survived the stable-prefix gate and reached an explicit clause
    boundary is translated. ``semantic_phrase`` is alpha19's lower-latency path.
    alpha20 moves the semantic irreversibility judgment behind a pluggable
    ``SemanticCommitAdvisor`` contract.  The advisor may score/select an observed
    source/target prefix, but the scheduler still owns translation, score gating,
    prefix provenance checks, queue/reset behavior and divergence handling.
    Final translation remains authoritative.
    """

    def __init__(self, *, speech_service=None, semantic_advisors: list[SemanticCommitAdvisor] | None = None) -> None:
        self.speech_service = speech_service
        self._states: dict[str, InterpretationState] = {}
        self._semantic_advisors: dict[str, SemanticCommitAdvisor] = {}
        self.register_semantic_advisor(BuiltinHeuristicSemanticCommitAdvisor())
        self.register_semantic_advisor(BuiltinTrajectorySemanticCommitAdvisor())
        for advisor in semantic_advisors or []:
            self.register_semantic_advisor(advisor)

    def register_semantic_advisor(self, advisor: SemanticCommitAdvisor) -> None:
        advisor_id = str(getattr(advisor, "advisor_id", "") or "").strip()
        if not advisor_id:
            raise ValueError("semantic commit advisor must define a non-empty advisor_id")
        if not hasattr(advisor, "evaluate"):
            raise ValueError(f"semantic commit advisor {advisor_id!r} has no evaluate()")
        self._semantic_advisors[advisor_id] = advisor

    def semantic_advisor(self, advisor_id: str) -> SemanticCommitAdvisor | None:
        return self._semantic_advisors.get(str(advisor_id or "").strip())

    def capabilities(self) -> dict[str, Any]:
        speech = self.speech_service.capabilities() if self.speech_service is not None else {
            "server_speech_available": False,
            "providers": [],
            "client_providers": [],
        }
        return {
            "available": True,
            "commit_policies": ["final_translation", "stable_phrase", "semantic_phrase"],
            "sentence_level_realtime": True,
            "phrase_level_commit": True,
            "semantic_commit": True,
            "phrase_commit_strategy": "stable_asr_prefix + explicit_clause_boundary + target_translation_agreement",
            "semantic_commit_strategy": "stable_asr_prefix + source_lookahead + pluggable_semantic_commit_advisor",
            "semantic_commit_is_experimental": True,
            "semantic_commit_advisor_contract": "advisor judges evidence only; scheduler owns translation, irreversible commit, queue, reset, and divergence",
            "semantic_shadow_evaluation": True,
            "semantic_shadow_contract": "shadow advisors observe the same context but can never publish speech; their first accepted prefix is scored against final translation",
            "semantic_advisors": [advisor.capabilities() for advisor in self._semantic_advisors.values()],
            "default_semantic_advisor_id": "builtin-heuristic-v1",
            "partial_translation_reversible": True,
            "irreversible_commit": True,
            "divergence_policies": ["restate_final", "skip_final"],
            "queue_overflow_policies": ["drop_oldest", "drop_newest"],
            "original_audio_modes": ["mix", "duck", "mute"],
            "speech": speech,
            "event_types": [
                "media.speech.commit",
                "media.speech.dropped",
                "media.speech.reset",
                "media.speech.divergence",
            ],
        }

    def state(self, session_id: str) -> InterpretationState | None:
        return self._states.get(session_id)

    async def configure(self, session, config: InterpretationConfig) -> dict[str, Any]:
        cfg = config.normalized()
        if cfg.target_language not in session.target_languages:
            raise ValueError(
                f"interpretation target_language={cfg.target_language!r} is not in MediaSession targets {list(session.target_languages)!r}"
            )
        if cfg.commit_policy == "semantic_phrase" and self.semantic_advisor(cfg.semantic_advisor_id) is None:
            raise ValueError(
                f"unknown semantic_advisor_id={cfg.semantic_advisor_id!r}; available={list(self._semantic_advisors)!r}"
            )
        missing_shadow = [advisor_id for advisor_id in cfg.semantic_shadow_advisor_ids if self.semantic_advisor(advisor_id) is None]
        if missing_shadow:
            raise ValueError(f"unknown semantic_shadow_advisor_ids={missing_shadow!r}; available={list(self._semantic_advisors)!r}")
        old = self._states.get(session.session_id)
        if old is not None:
            await self._stop_state(session, old, reason="reconfigured")
        state = InterpretationState(
            config=cfg,
            queue=asyncio.Queue(maxsize=cfg.queue_max),
            partial_queue=asyncio.Queue(maxsize=cfg.phrase_queue_max),
        )
        self._states[session.session_id] = state
        if cfg.enabled:
            state.worker = asyncio.create_task(self._worker(session, state))
            if cfg.commit_policy in {"stable_phrase", "semantic_phrase"}:
                state.partial_worker = asyncio.create_task(self._partial_worker(session, state))
            unit_id = session.latest_active_unit_id
            if unit_id:
                await self.consider_unit(session, unit_id)
        return state.status()

    async def disable(self, session, reason: str = "disabled") -> None:
        state = self._states.pop(session.session_id, None)
        if state is not None:
            await self._stop_state(session, state, reason=reason)

    async def close_session(self, session, reason: str = "session_closed") -> None:
        await self.disable(session, reason=reason)

    async def reset(self, session, reason: str) -> None:
        state = self._states.get(session.session_id)
        if state is None:
            return
        state.generation += 1
        self._drain(state.queue)
        self._drain(state.partial_queue)
        state.seen_signatures.clear()
        state.partial_trackers.clear()
        await session.events.publish({
            "type": "media.speech.reset",
            "reason": str(reason),
            "generation": state.generation,
        })

    async def acknowledge(self, session_id: str, commit_id: str, state_name: str, *, error: str | None = None) -> dict[str, Any] | None:
        state = self._states.get(session_id)
        if state is None:
            return None
        name = str(state_name or "").strip().lower()
        if name == "started":
            state.acknowledged_started += 1
        elif name == "ended":
            state.acknowledged_ended += 1
        elif name in {"failed", "dropped"}:
            state.acknowledged_failed += 1
            if error:
                state.last_error = str(error)
        else:
            raise ValueError(f"unsupported playback acknowledgement: {state_name}")
        return {"commit_id": commit_id, "state": name, **state.status()}

    async def consider_partial(
        self,
        session,
        *,
        cue_id: str,
        revision: int,
        text: str,
        source_language: str,
        language_mode: str = "single",
    ) -> bool:
        state = self._states.get(session.session_id)
        if state is None or not state.config.enabled or state.config.commit_policy not in {"stable_phrase", "semantic_phrase"}:
            return False
        cfg = state.config
        explicit_safe = self._safe_source_prefix(text)
        boundary_kind = "explicit_clause_delimiter"
        if explicit_safe:
            safe = explicit_safe
            min_source_chars = cfg.phrase_min_source_chars
        elif cfg.commit_policy == "semantic_phrase":
            safe = str(text or "").strip()
            boundary_kind = "semantic_lookahead"
            min_source_chars = cfg.semantic_min_source_chars
            state.semantic_candidates += 1
        else:
            return False
        if len("".join(safe.split())) < min_source_chars:
            return False
        tracker = state.partial_trackers.setdefault(cue_id, PartialTracker(cue_id=cue_id))
        if tracker.committed_source_prefix and not safe.startswith(tracker.committed_source_prefix):
            await self._publish_divergence(
                session, state, tracker,
                reason="source_prefix_revised_after_commit",
                final_text=None,
            )
            return False
        candidate = PartialCandidate(
            generation=state.generation,
            epoch=session.epoch,
            cue_id=cue_id,
            revision=int(revision),
            source_text=str(text),
            safe_source_prefix=safe,
            source_language=str(source_language or "auto"),
            language_mode=str(language_mode or "single"),
            enqueued_monotonic=time.monotonic(),
            boundary_kind=boundary_kind,
        )
        if state.partial_queue.full():
            try:
                state.partial_queue.get_nowait()
                state.partial_queue.task_done()
            except asyncio.QueueEmpty:
                pass
        state.partial_queue.put_nowait(candidate)
        return True

    async def consider_unit(self, session, unit_id: str, *, target_language: str | None = None) -> bool:
        state = self._states.get(session.session_id)
        if state is None or not state.config.enabled:
            return False
        cfg = state.config
        target = target_language or cfg.target_language
        if target != cfg.target_language:
            return False
        unit: MediaTextUnit | None = session.media_unit_store.get(unit_id)
        if unit is None or unit.stability != "final":
            return False
        if unit.metadata.get("active") is False or unit.unit_id not in session.active_unit_ids:
            return False
        association_id = session.association_by_unit.get(unit.unit_id)
        if association_id:
            group = session.association_groups.get(association_id)
            if group is not None and group.preferred_unit_id and group.preferred_unit_id != unit.unit_id:
                return False
        variant = unit.translations.get(target)
        if variant is None or not str(variant.text or "").strip():
            return False

        text = str(variant.text).strip()
        tracker_for_shadow = state.partial_trackers.get(unit.unit_id)
        if tracker_for_shadow is not None and tracker_for_shadow.shadow_accepts:
            self._finalize_shadow_outcomes(state, tracker_for_shadow, final_source=unit.text, final_target=text)
        commit_kind = "final"
        correction = False
        source_text = unit.text
        if cfg.commit_policy in {"stable_phrase", "semantic_phrase"}:
            tracker = state.partial_trackers.get(unit.unit_id)
            if tracker is not None and tracker.committed_target_prefix:
                committed = tracker.committed_target_prefix
                if text.startswith(committed):
                    remainder = text[len(committed):].lstrip(" \t、，,")
                    if not remainder:
                        return False
                    text = remainder
                    commit_kind = "final_remainder"
                else:
                    await self._publish_divergence(
                        session, state, tracker,
                        reason="final_translation_diverged_from_spoken_prefix",
                        final_text=str(variant.text).strip(),
                    )
                    if cfg.divergence_policy == "skip_final":
                        return False
                    commit_kind = "final_restate"
                    correction = True
                    text = str(variant.text).strip()

        return await self._enqueue_final_commit(
            session,
            state,
            unit=unit,
            target_language=target,
            text=text,
            source_text=source_text,
            commit_kind=commit_kind,
            correction=correction,
        )

    async def _enqueue_final_commit(
        self,
        session,
        state: InterpretationState,
        *,
        unit: MediaTextUnit,
        target_language: str,
        text: str,
        source_text: str,
        commit_kind: str,
        correction: bool,
    ) -> bool:
        cfg = state.config
        text_hash = hashlib.sha256(text.encode("utf-8")).hexdigest()
        signature = f"{session.epoch}:{unit.unit_id}:{unit.revision}:{target_language}:{commit_kind}:{text_hash}"
        if signature in state.seen_signatures:
            return False
        pending = PendingCommit(
            generation=state.generation,
            epoch=session.epoch,
            unit_id=unit.unit_id,
            revision=unit.revision,
            target_language=target_language,
            text_hash=text_hash,
            enqueued_monotonic=time.monotonic(),
            text_override=text,
            source_text_override=source_text,
            commit_kind=commit_kind,
            correction=correction,
        )
        if state.queue.full():
            if cfg.overflow_policy == "drop_newest":
                state.dropped += 1
                await self._publish_drop(session, state, pending, "queue_full_drop_newest")
                return False
            try:
                victim = state.queue.get_nowait()
                state.queue.task_done()
                state.dropped += 1
                await self._publish_drop(session, state, victim, "queue_full_drop_oldest")
            except asyncio.QueueEmpty:
                pass
        state.seen_signatures.add(signature)
        state.queue.put_nowait(pending)
        return True

    async def _partial_worker(self, session, state: InterpretationState) -> None:
        while True:
            candidate: PartialCandidate = await state.partial_queue.get()
            try:
                cfg = state.config
                if (
                    candidate.generation != state.generation
                    or candidate.epoch != session.epoch
                    or candidate.cue_id in session.finalized_cues
                    or (time.monotonic() - candidate.enqueued_monotonic) * 1000.0 > cfg.phrase_max_lag_ms
                ):
                    state.stale += 1
                    continue
                tracker = state.partial_trackers.setdefault(candidate.cue_id, PartialTracker(cue_id=candidate.cue_id))
                if tracker.committed_source_prefix and not candidate.safe_source_prefix.startswith(tracker.committed_source_prefix):
                    await self._publish_divergence(
                        session, state, tracker,
                        reason="source_prefix_revised_after_commit",
                        final_text=None,
                    )
                    continue
                request = TranslationRequest(
                    text=candidate.safe_source_prefix,
                    source_language=candidate.source_language,
                    target_language=cfg.target_language,
                    language_mode=candidate.language_mode,
                    previous_original_text=session.previous_original_text,
                    source_label=session.source.label,
                    station_name=session.station_name,
                    client_id=session.settings.compute_client_id,
                    session_id=session.session_id,
                    cue_id=candidate.cue_id,
                    revision=candidate.revision,
                    priority=12,
                )
                result = await session.translator.translate(request)
                if result is None or not str(result.text or "").strip():
                    continue
                if candidate.generation != state.generation or candidate.epoch != session.epoch:
                    state.stale += 1
                    continue
                state.partial_translations += 1
                translated = str(result.text).strip()

                if candidate.boundary_kind == "semantic_lookahead":
                    stability = await self._semantic_stability(state, tracker, candidate, translated)
                else:
                    stability = self._explicit_stability(tracker, candidate, translated)

                tracker.last_revision = candidate.revision
                tracker.last_source_prefix = candidate.safe_source_prefix
                tracker.last_translation = translated
                if stability is None:
                    continue
                stable_target, stable_source, stability_meta = stability
                min_target_chars = (
                    cfg.semantic_min_target_chars
                    if candidate.boundary_kind == "semantic_lookahead"
                    else cfg.phrase_min_target_chars
                )
                if len("".join(stable_target.split())) < min_target_chars:
                    continue
                already = tracker.committed_target_prefix
                if already and not stable_target.startswith(already):
                    await self._publish_divergence(
                        session, state, tracker,
                        reason="partial_translation_revised_after_commit",
                        final_text=translated,
                    )
                    continue
                delta = stable_target[len(already):].lstrip(" \t")
                if not delta:
                    continue
                tracker.committed_target_prefix = stable_target
                tracker.committed_source_prefix = stable_source
                if candidate.boundary_kind == "semantic_lookahead":
                    state.semantic_commits += 1
                tracker.semantic_observations.clear()
                await self._publish_phrase_commit(
                    session,
                    state,
                    tracker,
                    candidate,
                    delta=delta,
                    stable_target=stable_target,
                    stability_meta=stability_meta,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state.last_error = f"{type(exc).__name__}: {exc}"
            finally:
                state.partial_queue.task_done()

    def _explicit_stability(
        self,
        tracker: PartialTracker,
        candidate: PartialCandidate,
        translated: str,
    ) -> tuple[str, str, dict[str, Any]] | None:
        previous_source = tracker.last_source_prefix
        previous_translation = tracker.last_translation
        if not previous_translation:
            return None
        stable_target = ""
        stable_source = ""
        common = self._common_prefix(previous_translation, translated)
        if candidate.safe_source_prefix == previous_source and translated == previous_translation:
            stable_target = translated
            stable_source = candidate.safe_source_prefix
        elif candidate.safe_source_prefix.startswith(previous_source) and previous_source:
            if common == previous_translation:
                stable_target = previous_translation
                stable_source = previous_source
            else:
                stable_target = self._safe_target_prefix(common)
                if stable_target:
                    stable_source = previous_source
        if not stable_target:
            return None
        return stable_target, stable_source, {
            "agreement": "successive_translation_prefix",
            "source_boundary": "explicit_clause_delimiter",
            "agreement_rounds": 2,
        }

    async def _semantic_stability(
        self,
        state: InterpretationState,
        tracker: PartialTracker,
        candidate: PartialCandidate,
        translated: str,
    ) -> tuple[str, str, dict[str, Any]] | None:
        cfg = state.config
        observations = tracker.semantic_observations
        if observations and not candidate.safe_source_prefix.startswith(observations[-1].source_text):
            observations.clear()
        observations.append(SemanticCommitObservation(
            revision=candidate.revision,
            source_text=candidate.safe_source_prefix,
            translation=translated,
        ))
        max_keep = max(cfg.semantic_agreement_rounds + 2, 6)
        if len(observations) > max_keep:
            del observations[:-max_keep]

        advisor = self.semantic_advisor(cfg.semantic_advisor_id)
        if advisor is None:
            state.last_error = f"semantic advisor unavailable: {cfg.semantic_advisor_id}"
            return None
        context = SemanticCommitContext(
            source_language=candidate.source_language,
            target_language=cfg.target_language,
            observations=tuple(observations),
            committed_source_prefix=tracker.committed_source_prefix,
            committed_target_prefix=tracker.committed_target_prefix,
            agreement_rounds=cfg.semantic_agreement_rounds,
            source_lookahead_chars=cfg.semantic_source_lookahead_chars,
            min_agreement_ratio=cfg.semantic_min_agreement_ratio,
            min_source_chars=cfg.semantic_min_source_chars,
            min_target_chars=cfg.semantic_min_target_chars,
        )
        await self._evaluate_shadow_advisors(state, tracker, candidate, translated, context)
        decision = await advisor.evaluate(context)
        state.advisor_decisions += 1
        state.last_advisor_decision = decision.to_dict()
        if decision.advisor_id != cfg.semantic_advisor_id:
            state.advisor_rejections += 1
            state.last_advisor_decision = {
                **decision.to_dict(),
                "scheduler_rejection": "advisor_identity_mismatch",
                "expected_advisor_id": cfg.semantic_advisor_id,
            }
            return None
        if not math.isfinite(float(decision.score)) or not 0.0 <= float(decision.score) <= 1.0:
            state.advisor_rejections += 1
            state.last_advisor_decision = {
                **decision.to_dict(),
                "scheduler_rejection": "advisor_score_out_of_range",
            }
            return None
        if not decision.allow:
            state.advisor_rejections += 1
            if decision.risk_flags:
                state.semantic_guard_rejections += 1
            return None
        if decision.score < cfg.semantic_advisor_min_score:
            state.advisor_rejections += 1
            state.last_advisor_decision = {
                **decision.to_dict(),
                "scheduler_rejection": "advisor_score_below_threshold",
                "required_score": cfg.semantic_advisor_min_score,
            }
            return None
        if not decision.stable_target or not decision.stable_source:
            state.advisor_rejections += 1
            state.last_advisor_decision = {
                **decision.to_dict(),
                "scheduler_rejection": "advisor_missing_stable_prefix",
            }
            return None
        if not candidate.safe_source_prefix.startswith(decision.stable_source):
            state.advisor_rejections += 1
            state.last_advisor_decision = {
                **decision.to_dict(),
                "scheduler_rejection": "advisor_source_not_observed_prefix",
            }
            return None
        if not translated.startswith(decision.stable_target):
            state.advisor_rejections += 1
            state.last_advisor_decision = {
                **decision.to_dict(),
                "scheduler_rejection": "advisor_target_not_observed_prefix",
            }
            return None
        state.advisor_accepts += 1
        if tracker.active_semantic_accept_monotonic is None:
            tracker.active_semantic_accept_monotonic = time.monotonic()
        return decision.stable_target, decision.stable_source, {
            **decision.metadata,
            "advisor": {
                "advisor_id": decision.advisor_id,
                "score": round(float(decision.score), 4),
                "reason": decision.reason,
                "evidence": list(decision.evidence),
                "risk_flags": list(decision.risk_flags),
            },
        }

    async def _evaluate_shadow_advisors(
        self,
        state: InterpretationState,
        tracker: PartialTracker,
        candidate: PartialCandidate,
        translated: str,
        context: SemanticCommitContext,
    ) -> None:
        cfg = state.config
        for advisor_id in cfg.semantic_shadow_advisor_ids:
            if advisor_id == cfg.semantic_advisor_id:
                continue
            advisor = self.semantic_advisor(advisor_id)
            if advisor is None:
                continue
            decision = await advisor.evaluate(context)
            state.shadow_evaluations += 1
            metrics = state.shadow_metrics.setdefault(advisor_id, {
                "decisions": 0, "accepted": 0, "validated": 0, "would_diverge": 0,
                "lead_ms_to_final_sum": 0.0, "lead_ms_to_final_count": 0,
                "lead_ms_vs_active_sum": 0.0, "lead_ms_vs_active_count": 0,
            })
            metrics["decisions"] += 1
            rejection = None
            score = float(decision.score) if math.isfinite(float(decision.score)) else float("nan")
            if decision.advisor_id != advisor_id:
                rejection = "advisor_identity_mismatch"
            elif not math.isfinite(score) or not 0.0 <= score <= 1.0:
                rejection = "advisor_score_out_of_range"
            elif not decision.allow:
                rejection = decision.reason or "advisor_rejected"
            elif score < cfg.semantic_shadow_min_score:
                rejection = "advisor_score_below_shadow_threshold"
            elif not decision.stable_source or not decision.stable_target:
                rejection = "advisor_missing_stable_prefix"
            elif not candidate.safe_source_prefix.startswith(decision.stable_source):
                rejection = "advisor_source_not_observed_prefix"
            elif not translated.startswith(decision.stable_target):
                rejection = "advisor_target_not_observed_prefix"
            accepted = rejection is None
            if accepted:
                state.shadow_accepts += 1
                first_accept = advisor_id not in tracker.shadow_accepts
                if first_accept:
                    metrics["accepted"] += 1
                    tracker.shadow_accepts[advisor_id] = {
                        "advisor_id": advisor_id,
                        "revision": candidate.revision,
                        "stable_source": decision.stable_source,
                        "stable_target": decision.stable_target,
                        "score": round(score, 4),
                        "accepted_monotonic": time.monotonic(),
                        "finalized": False,
                    }
            else:
                state.shadow_rejections += 1
            record = {
                "kind": "shadow_decision",
                "cue_id": candidate.cue_id,
                "revision": candidate.revision,
                "advisor_id": advisor_id,
                "accepted": accepted,
                "scheduler_rejection": rejection,
                "decision": decision.to_dict(),
            }
            state.shadow_records.append(record)
            if len(state.shadow_records) > cfg.semantic_shadow_max_records:
                del state.shadow_records[:-cfg.semantic_shadow_max_records]

    def _finalize_shadow_outcomes(
        self,
        state: InterpretationState,
        tracker: PartialTracker,
        *,
        final_source: str,
        final_target: str,
    ) -> None:
        now = time.monotonic()
        for advisor_id, accepted in tracker.shadow_accepts.items():
            if accepted.get("finalized"):
                continue
            source_ok = str(final_source or "").startswith(str(accepted.get("stable_source") or ""))
            target_ok = str(final_target or "").startswith(str(accepted.get("stable_target") or ""))
            outcome = "validated" if source_ok and target_ok else "would_diverge"
            metrics = state.shadow_metrics.setdefault(advisor_id, {
                "decisions": 0, "accepted": 0, "validated": 0, "would_diverge": 0,
                "lead_ms_to_final_sum": 0.0, "lead_ms_to_final_count": 0,
                "lead_ms_vs_active_sum": 0.0, "lead_ms_vs_active_count": 0,
            })
            if outcome == "validated":
                state.shadow_validated += 1
                metrics["validated"] += 1
            else:
                state.shadow_would_diverge += 1
                metrics["would_diverge"] += 1
            accepted["finalized"] = True
            accepted_at = float(accepted.get("accepted_monotonic") or now)
            active_at = tracker.active_semantic_accept_monotonic
            lead_to_final = round(max(0.0, (now - accepted_at) * 1000.0), 1)
            lead_vs_active = (round((active_at - accepted_at) * 1000.0, 1) if active_at is not None else None)
            metrics["lead_ms_to_final_sum"] += lead_to_final
            metrics["lead_ms_to_final_count"] += 1
            if lead_vs_active is not None:
                metrics["lead_ms_vs_active_sum"] += lead_vs_active
                metrics["lead_ms_vs_active_count"] += 1
            record = {
                "kind": "shadow_final_outcome",
                "cue_id": tracker.cue_id,
                "advisor_id": advisor_id,
                "outcome": outcome,
                "revision": accepted.get("revision"),
                "score": accepted.get("score"),
                "stable_source": accepted.get("stable_source"),
                "stable_target": accepted.get("stable_target"),
                "lead_ms_to_final": lead_to_final,
                "lead_ms_vs_active": lead_vs_active,
                "final_source_prefix_ok": source_ok,
                "final_target_prefix_ok": target_ok,
            }
            state.shadow_records.append(record)
            if len(state.shadow_records) > state.config.semantic_shadow_max_records:
                del state.shadow_records[:-state.config.semantic_shadow_max_records]

    def shadow_report(self, session_id: str, *, limit: int = 50) -> dict[str, Any] | None:
        state = self._states.get(session_id)
        if state is None:
            return None
        limit = max(1, min(500, int(limit)))
        by_advisor: dict[str, dict[str, Any]] = {}
        for advisor_id, raw in state.shadow_metrics.items():
            completed = int(raw.get("validated", 0)) + int(raw.get("would_diverge", 0))
            final_count = int(raw.get("lead_ms_to_final_count", 0))
            active_count = int(raw.get("lead_ms_vs_active_count", 0))
            by_advisor[advisor_id] = {
                "decisions": int(raw.get("decisions", 0)),
                "accepted": int(raw.get("accepted", 0)),
                "validated": int(raw.get("validated", 0)),
                "would_diverge": int(raw.get("would_diverge", 0)),
                "validated_rate": round(int(raw.get("validated", 0)) / completed, 4) if completed else None,
                "avg_lead_ms_to_final": round(float(raw.get("lead_ms_to_final_sum", 0.0)) / final_count, 1) if final_count else None,
                "avg_lead_ms_vs_active": round(float(raw.get("lead_ms_vs_active_sum", 0.0)) / active_count, 1) if active_count else None,
            }
        return {
            "session_id": session_id,
            "active_advisor_id": state.config.semantic_advisor_id,
            "shadow_advisor_ids": list(state.config.semantic_shadow_advisor_ids),
            "summary": by_advisor,
            "recent": state.shadow_records[-limit:],
        }

    async def _worker(self, session, state: InterpretationState) -> None:
        while True:
            pending: PendingCommit = await state.queue.get()
            try:
                delay = state.config.commit_delay_ms / 1000.0
                if delay:
                    await asyncio.sleep(delay)
                if not self._still_valid(session, state, pending):
                    state.stale += 1
                    state.seen_signatures.discard(self._pending_signature(pending))
                    continue
                lag_ms = (time.monotonic() - pending.enqueued_monotonic) * 1000.0
                if lag_ms > state.config.max_lag_ms:
                    state.dropped += 1
                    await self._publish_drop(session, state, pending, "max_lag_exceeded")
                    continue
                unit = session.media_unit_store[pending.unit_id]
                await self._publish_commit(
                    session,
                    state,
                    unit_id=unit.unit_id,
                    revision=unit.revision,
                    source_text=pending.source_text_override or unit.text,
                    source_language=unit.source_language,
                    text=pending.text_override or unit.translations[pending.target_language].text,
                    target_language=pending.target_language,
                    origin_kind=unit.origin_kind,
                    temporal=(unit.temporal.__dict__ if unit.temporal else None),
                    commit_policy=state.config.commit_policy,
                    commit_kind=pending.commit_kind,
                    correction=pending.correction,
                    lag_ms=lag_ms,
                    extra=None,
                )
            except asyncio.CancelledError:
                raise
            except Exception as exc:
                state.last_error = f"{type(exc).__name__}: {exc}"
            finally:
                state.queue.task_done()

    async def _publish_phrase_commit(
        self,
        session,
        state: InterpretationState,
        tracker: PartialTracker,
        candidate: PartialCandidate,
        *,
        delta: str,
        stable_target: str,
        stability_meta: dict[str, Any],
    ) -> None:
        lag_ms = (time.monotonic() - candidate.enqueued_monotonic) * 1000.0
        if lag_ms > state.config.phrase_max_lag_ms:
            state.dropped += 1
            return
        state.phrase_commits += 1
        await self._publish_commit(
            session,
            state,
            unit_id=candidate.cue_id,
            revision=candidate.revision,
            source_text=tracker.committed_source_prefix,
            source_language=candidate.source_language,
            text=delta,
            target_language=state.config.target_language,
            origin_kind="asr_partial",
            temporal=None,
            commit_policy=state.config.commit_policy,
            commit_kind=("semantic_phrase" if candidate.boundary_kind == "semantic_lookahead" else "phrase"),
            correction=False,
            lag_ms=lag_ms,
            extra={
                "phrase": {
                    "stable_source_prefix": tracker.committed_source_prefix,
                    "stable_target_prefix": stable_target,
                    **stability_meta,
                }
            },
        )

    async def _publish_commit(
        self,
        session,
        state: InterpretationState,
        *,
        unit_id: str,
        revision: int,
        source_text: str,
        source_language: str | None,
        text: str,
        target_language: str,
        origin_kind: str,
        temporal: dict[str, Any] | None,
        commit_policy: str,
        commit_kind: str,
        correction: bool,
        lag_ms: float,
        extra: dict[str, Any] | None,
    ) -> None:
        state.sequence += 1
        commit_id = uuid.uuid4().hex
        state.last_commit_id = commit_id
        state.committed += 1
        speech_caps = self.speech_service.capabilities() if self.speech_service is not None else {
            "server_speech_available": False,
            "providers": [],
            "client_providers": [],
        }
        commit = {
            "commit_id": commit_id,
            "sequence": state.sequence,
            "session_id": session.session_id,
            "epoch": session.epoch,
            "unit_id": unit_id,
            "revision": revision,
            "source_text": source_text,
            "text": text,
            "source_language": source_language,
            "language": target_language,
            "origin_kind": origin_kind,
            "temporal": temporal,
            "committed_at": datetime.now(timezone.utc).isoformat(),
            "commit_policy": commit_policy,
            "commit_kind": commit_kind,
            "correction": bool(correction),
            "irreversible": True,
            "speech": {
                "provider_id": state.config.provider_id,
                "voice": state.config.voice,
                "speed": state.config.speed,
                "response_format": state.config.response_format,
                "synthesize_url": "/api/v1/speech/synthesize",
                "server_speech_available": bool(speech_caps.get("server_speech_available")),
                "client_fallback": "browser-speech-synthesis",
            },
            "audio_routing": {
                "original_audio_mode": state.config.original_audio_mode,
                "ducking_gain": state.config.ducking_gain,
            },
            "scheduler": {
                "queue_depth_after_commit": state.queue.qsize(),
                "phrase_queue_depth": state.partial_queue.qsize(),
                "lag_ms": round(lag_ms, 1),
                "generation": state.generation,
            },
        }
        if extra:
            commit.update(extra)
        await session.events.publish({"type": "media.speech.commit", "commit": commit})

    async def _publish_divergence(
        self,
        session,
        state: InterpretationState,
        tracker: PartialTracker,
        *,
        reason: str,
        final_text: str | None,
    ) -> None:
        if tracker.divergence_reported and final_text is None:
            return
        tracker.divergence_reported = True
        state.divergences += 1
        await session.events.publish({
            "type": "media.speech.divergence",
            "reason": reason,
            "unit_id": tracker.cue_id,
            "spoken_target_prefix": tracker.committed_target_prefix,
            "spoken_source_prefix": tracker.committed_source_prefix,
            "final_text": final_text,
            "divergence_policy": state.config.divergence_policy,
            "generation": state.generation,
        })

    @staticmethod
    def _safe_source_prefix(text: str) -> str:
        value = str(text or "").strip()
        last = -1
        for index, char in enumerate(value):
            if char in SOURCE_CLAUSE_DELIMITERS:
                last = index
        if last < 0:
            return ""
        return value[: last + 1].strip()

    @staticmethod
    def _common_prefix(left: str, right: str) -> str:
        limit = min(len(left), len(right))
        index = 0
        while index < limit and left[index] == right[index]:
            index += 1
        return left[:index].rstrip()

    @staticmethod
    def _safe_target_prefix(text: str) -> str:
        value = str(text or "").rstrip()
        last = -1
        for index, char in enumerate(value):
            if char in TARGET_CLAUSE_DELIMITERS:
                last = index
        if last >= 0:
            return value[: last + 1].strip()
        return ""

    @staticmethod
    def _pending_signature(pending: PendingCommit) -> str:
        return f"{pending.epoch}:{pending.unit_id}:{pending.revision}:{pending.target_language}:{pending.commit_kind}:{pending.text_hash}"

    def _still_valid(self, session, state: InterpretationState, pending: PendingCommit) -> bool:
        if session.closed or pending.generation != state.generation or pending.epoch != session.epoch:
            return False
        unit = session.media_unit_store.get(pending.unit_id)
        if unit is None or int(unit.revision) != int(pending.revision) or unit.stability != "final":
            return False
        if unit.metadata.get("active") is False or unit.unit_id not in session.active_unit_ids:
            return False
        association_id = session.association_by_unit.get(unit.unit_id)
        if association_id:
            group = session.association_groups.get(association_id)
            if group is not None and group.preferred_unit_id and group.preferred_unit_id != unit.unit_id:
                return False
        if pending.text_override is not None:
            return True
        variant = unit.translations.get(pending.target_language)
        if variant is None:
            return False
        return hashlib.sha256(str(variant.text).strip().encode("utf-8")).hexdigest() == pending.text_hash

    async def _publish_drop(self, session, state: InterpretationState, pending: PendingCommit, reason: str) -> None:
        await session.events.publish({
            "type": "media.speech.dropped",
            "reason": reason,
            "unit_id": pending.unit_id,
            "revision": pending.revision,
            "target_language": pending.target_language,
            "commit_kind": pending.commit_kind,
            "generation": state.generation,
        })

    async def _stop_state(self, session, state: InterpretationState, *, reason: str) -> None:
        state.generation += 1
        self._drain(state.queue)
        self._drain(state.partial_queue)
        for task in (state.worker, state.partial_worker):
            if task is not None:
                task.cancel()
        await asyncio.gather(*(task for task in (state.worker, state.partial_worker) if task is not None), return_exceptions=True)
        state.worker = None
        state.partial_worker = None
        state.partial_trackers.clear()
        await session.events.publish({
            "type": "media.speech.reset",
            "reason": str(reason),
            "generation": state.generation,
        })

    @staticmethod
    def _drain(queue: asyncio.Queue) -> None:
        while True:
            try:
                queue.get_nowait()
                queue.task_done()
            except asyncio.QueueEmpty:
                break
