from __future__ import annotations

import math
import re
import unicodedata
from dataclasses import asdict, dataclass, field
from difflib import SequenceMatcher
from typing import Any, Protocol
import uuid

from app.language.vad import SpeechUtterance
from app.practice.models import utc_now_iso


_PUNCT_OR_SPACE = re.compile(r"[\s\W_]+", re.UNICODE)


def _normalize_text(text: str) -> str:
    value = unicodedata.normalize("NFKC", str(text or "")).casefold().strip()
    return _PUNCT_OR_SPACE.sub("", value)


def _levenshtein(a: str, b: str) -> int:
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if len(a) > len(b):
        a, b = b, a
    previous = list(range(len(a) + 1))
    for row, ch_b in enumerate(b, start=1):
        current = [row]
        for col, ch_a in enumerate(a, start=1):
            current.append(min(
                current[-1] + 1,
                previous[col] + 1,
                previous[col - 1] + (ch_a != ch_b),
            ))
        previous = current
    return previous[-1]


@dataclass(frozen=True)
class AnswerScoringContext:
    practice_id: str
    run_id: str
    recipe_id: str
    language: str
    reference_text: str
    transcript: str
    asr: dict[str, Any] = field(default_factory=dict)


@dataclass(frozen=True)
class AnswerScoreResult:
    provider_id: str
    score: float
    outcome: str
    dimensions: dict[str, float | None]
    evidence: tuple[str, ...] = ()
    limitations: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        payload = asdict(self)
        payload["evidence"] = list(self.evidence)
        payload["limitations"] = list(self.limitations)
        return payload


class AnswerScoringProvider(Protocol):
    provider_id: str

    def capability(self) -> dict[str, Any]: ...

    async def score(self, context: AnswerScoringContext) -> AnswerScoreResult: ...


class TranscriptSimilarityScorer:
    """Deterministic transcript/reference agreement scorer.

    This deliberately does NOT claim pronunciation, accent, phoneme or prosody
    quality. It only scores how closely the ASR transcript matches the chosen
    answer LanguageView after conservative text normalization.
    """

    provider_id = "builtin-transcript-similarity-v1"

    def capability(self) -> dict[str, Any]:
        return {
            "provider_id": self.provider_id,
            "assessment_kind": "transcript_similarity",
            "automatic": True,
            "pronunciation": False,
            "semantic_equivalence": False,
            "requires_asr_transcript": True,
        }

    async def score(self, context: AnswerScoringContext) -> AnswerScoreResult:
        reference = _normalize_text(context.reference_text)
        transcript = _normalize_text(context.transcript)
        if not reference or not transcript:
            score = 0.0
            edit_similarity = 0.0
            sequence_ratio = 0.0
        else:
            distance = _levenshtein(reference, transcript)
            edit_similarity = max(0.0, 1.0 - distance / max(len(reference), len(transcript), 1))
            sequence_ratio = SequenceMatcher(None, reference, transcript, autojunk=False).ratio()
            score = max(0.0, min(1.0, edit_similarity * 0.7 + sequence_ratio * 0.3))
        if score >= 0.90:
            outcome = "correct"
        elif score >= 0.58:
            outcome = "partial"
        else:
            outcome = "incorrect"
        return AnswerScoreResult(
            provider_id=self.provider_id,
            score=round(score, 4),
            outcome=outcome,
            dimensions={
                "transcript_accuracy": round(score, 4),
                "pronunciation": None,
                "prosody": None,
                "semantic_equivalence": None,
            },
            evidence=(
                f"normalized_reference_chars={len(reference)}",
                f"normalized_transcript_chars={len(transcript)}",
                f"edit_similarity={edit_similarity:.4f}",
                f"sequence_ratio={sequence_ratio:.4f}",
            ),
            limitations=(
                "ASR transcript agreement is not a pronunciation score.",
                "Accent, phoneme realization, stress, pitch and prosody are not evaluated by this provider.",
                "Paraphrases may score poorly because semantic equivalence is not inferred.",
            ),
            metadata={"normalization": "NFKC+casefold+punctuation/whitespace removal"},
        )


class PracticeAssessmentService:
    def __init__(
        self,
        *,
        store,
        runner,
        asr,
        max_audio_seconds: float = 45.0,
        scorers: list[AnswerScoringProvider] | None = None,
    ) -> None:
        self.store = store
        self.runner = runner
        self.asr = asr
        self.max_audio_seconds = max(1.0, float(max_audio_seconds))
        self.scorers: dict[str, AnswerScoringProvider] = {}
        for scorer in scorers or [TranscriptSimilarityScorer()]:
            self.register_scorer(scorer)

    def register_scorer(self, scorer: AnswerScoringProvider) -> None:
        provider_id = str(getattr(scorer, "provider_id", "") or "").strip()
        if not provider_id:
            raise ValueError("scorer provider_id must not be empty")
        self.scorers[provider_id] = scorer

    def capabilities(self) -> dict[str, Any]:
        try:
            asr_available, asr_error = self.asr.dependency_status()
        except Exception as exc:
            asr_available, asr_error = False, f"{type(exc).__name__}: {exc}"
        return {
            "learner_audio": {
                "implemented": True,
                "browser_microphone_validation": "needs_real_environment",
                "upload_format": "pcm_s16le",
                "sample_rate": 16000,
                "channels": 1,
                "max_audio_seconds": self.max_audio_seconds,
            },
            "answer_asr": {
                "available": bool(asr_available),
                "dependency_error": asr_error,
                "engine": type(self.asr).__name__,
            },
            "scorers": [scorer.capability() for scorer in self.scorers.values()],
            "default_scorer": next(iter(self.scorers), None),
            "contract": "automatic transcript agreement is separate from pronunciation/prosody scoring",
        }

    @staticmethod
    def _answer_binding(run) -> dict[str, Any] | None:
        preferred = ("answer", "source_answer")
        for channel in preferred:
            for binding in run.resolved_bindings:
                if binding.get("channel") == channel and binding.get("available") and binding.get("view"):
                    return binding
        return None

    async def assess_pcm(
        self,
        run_id: str,
        pcm_s16le: bytes,
        *,
        sample_rate: int = 16000,
        channels: int = 1,
        scorer_id: str | None = None,
    ) -> dict[str, Any]:
        run = await self.runner.get_run(run_id)
        if run is None:
            raise KeyError("Practice run not found")
        if run.state != "active":
            raise ValueError("Practice run is not active")
        if sample_rate != 16000 or channels != 1:
            raise ValueError("alpha24 learner ASR accepts mono 16 kHz PCM s16le only")
        if not pcm_s16le or len(pcm_s16le) % 2:
            raise ValueError("PCM payload must contain complete signed 16-bit samples")
        sample_count = len(pcm_s16le) // 2
        duration_seconds = sample_count / 16000.0
        if duration_seconds > self.max_audio_seconds:
            raise ValueError(f"learner audio exceeds max duration {self.max_audio_seconds:g}s")

        binding = self._answer_binding(run)
        if binding is None:
            raise ValueError("Practice run has no available answer LanguageView to assess against")
        view = dict(binding["view"])
        reference_text = str(view.get("text") or "").strip()
        language = str(binding.get("language") or view.get("language") or "und").strip() or "und"
        if not reference_text:
            raise ValueError("Answer LanguageView has no text")

        utterance = SpeechUtterance(pcm_s16le=pcm_s16le, start_sample=0, end_sample=sample_count)
        forced_language = None if language in {"und", "auto", "auto_lock"} else language
        result = await self.asr.transcribe(
            utterance,
            partial=False,
            rolling_language=None,
            forced_language=forced_language,
            initial_prompt=None,
            hotwords=None,
            client_id="practice-learner",
            session_id=run.practice_id,
            cue_id=run.run_id,
            revision=0,
        )
        if result is None or not str(result.text or "").strip():
            raise RuntimeError("ASR returned no learner-answer transcript")

        chosen_id = str(scorer_id or next(iter(self.scorers), "") or "")
        scorer = self.scorers.get(chosen_id)
        if scorer is None:
            raise KeyError(f"Unknown scoring provider: {chosen_id}")
        asr_payload = {
            "text": result.text,
            "source_language": result.source_language,
            "language_probability": result.language_probability,
            "language_mode": result.language_mode,
            "avg_logprob": result.avg_logprob,
            "no_speech_probability": result.no_speech_probability,
            "compression_ratio": result.compression_ratio,
            "candidates": [
                {"code": candidate.code, "probability": candidate.probability}
                for candidate in result.candidates
            ],
        }
        context = AnswerScoringContext(
            practice_id=run.practice_id,
            run_id=run.run_id,
            recipe_id=run.recipe_id,
            language=language,
            reference_text=reference_text,
            transcript=str(result.text).strip(),
            asr=asr_payload,
        )
        score = await scorer.score(context)
        if not math.isfinite(float(score.score)) or not 0.0 <= float(score.score) <= 1.0:
            raise ValueError("scoring provider returned invalid score")

        assessment_id = uuid.uuid4().hex
        created_at = utc_now_iso()
        audio = await self.store.save_learner_audio(
            practice_id=run.practice_id,
            assessment_id=assessment_id,
            pcm_s16le=pcm_s16le,
            sample_rate=sample_rate,
            channels=channels,
        )
        assessment = {
            "assessment_id": assessment_id,
            "practice_id": run.practice_id,
            "run_id": run.run_id,
            "recipe_id": run.recipe_id,
            "created_at": created_at,
            "answer_channel": binding.get("channel"),
            "language": language,
            "reference_view_id": view.get("view_id"),
            "reference_text": reference_text,
            "transcript": str(result.text).strip(),
            "asr": asr_payload,
            "audio": audio,
            "score": score.to_dict(),
            "status": "assessed",
        }
        await self.store.save_assessment(assessment)
        run.metadata["latest_assessment_id"] = assessment_id
        run.metadata["latest_assessment"] = {
            "assessment_id": assessment_id,
            "transcript": assessment["transcript"],
            "score": assessment["score"],
        }
        run.touch()
        return assessment
