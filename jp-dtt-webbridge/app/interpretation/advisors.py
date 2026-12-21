from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Protocol, runtime_checkable

SOURCE_CLAUSE_DELIMITERS = "、，,；;：:。！？!?"
TARGET_CLAUSE_DELIMITERS = "、，,；;：:。！？!?"


@dataclass(frozen=True)
class SemanticCommitObservation:
    revision: int
    source_text: str
    translation: str


@dataclass(frozen=True)
class SemanticCommitContext:
    source_language: str
    target_language: str
    observations: tuple[SemanticCommitObservation, ...]
    committed_source_prefix: str = ""
    committed_target_prefix: str = ""
    agreement_rounds: int = 3
    source_lookahead_chars: int = 6
    min_agreement_ratio: float = 0.72
    min_source_chars: int = 10
    min_target_chars: int = 4


@dataclass(frozen=True)
class SemanticCommitDecision:
    allow: bool
    score: float
    advisor_id: str
    stable_source: str = ""
    stable_target: str = ""
    reason: str = ""
    evidence: tuple[str, ...] = ()
    risk_flags: tuple[str, ...] = ()
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


@runtime_checkable
class SemanticCommitAdvisor(Protocol):
    advisor_id: str
    display_name: str

    def capabilities(self) -> dict[str, Any]: ...

    async def evaluate(self, context: SemanticCommitContext) -> SemanticCommitDecision: ...


def compact_len(text: str) -> int:
    return len("".join(str(text or "").split()))


def common_prefix(left: str, right: str) -> str:
    index = 0
    limit = min(len(left), len(right))
    while index < limit and left[index] == right[index]:
        index += 1
    return left[:index].rstrip()


def common_prefix_many(values: list[str]) -> str:
    if not values:
        return ""
    common = values[0]
    for value in values[1:]:
        common = common_prefix(common, value)
        if not common:
            break
    return common.rstrip()


def agreement_ratio(common: str, reference: str) -> float:
    return compact_len(common) / max(1, compact_len(reference))


def safe_target_prefix(text: str) -> str:
    value = str(text or "").strip()
    last = -1
    for index, ch in enumerate(value):
        if ch in TARGET_CLAUSE_DELIMITERS:
            last = index
    return value[: last + 1].strip() if last >= 0 else ""


def language_base(language: str | None) -> str:
    return str(language or "").strip().lower().replace("_", "-").split("-", 1)[0]


def tail_is_risky(text: str, language: str | None) -> bool:
    value = str(text or "").strip().lower()
    if not value:
        return True
    base = language_base(language)
    if base == "ja":
        return value.endswith((
            "は", "が", "を", "に", "へ", "で", "と", "の", "も", "や", "か",
            "から", "まで", "より", "って", "ので", "のに", "けど", "けれど",
            "しかし", "でも", "そして", "もし", "なら", "では", "じゃ", "わけ",
            "こと", "ため", "よう", "そう", "という", "て",
        ))
    if base == "en":
        token = value.replace("’", "'").split()[-1].strip(".,;:!?\"'()[]{}")
        return token in {
            "a", "an", "the", "to", "of", "in", "on", "at", "for", "with", "from",
            "and", "or", "but", "because", "if", "when", "while", "that", "not", "no",
            "can", "could", "would", "should", "will", "may", "might", "must",
            "is", "are", "was", "were", "be", "been", "being", "have", "has", "had",
            "do", "does", "did",
        }
    if base in {"zh", "yue"}:
        return value.endswith(("的", "地", "得", "和", "与", "或", "但是", "因为", "如果", "虽然", "在", "对", "给", "从", "把", "被", "而", "并且", "以及"))
    return False


class BuiltinHeuristicSemanticCommitAdvisor:
    advisor_id = "builtin-heuristic-v1"
    display_name = "Built-in conservative heuristic"

    def capabilities(self) -> dict[str, Any]:
        return {
            "advisor_id": self.advisor_id,
            "display_name": self.display_name,
            "kind": "heuristic",
            "requires_network": False,
            "requires_model": False,
            "evidence": [
                "monotonic_source_growth",
                "source_lookahead",
                "multi_revision_target_prefix",
                "source_risk_tail",
                "target_risk_tail",
            ],
        }

    def _reject(self, reason: str, *, score: float = 0.0, evidence=(), risk_flags=(), **metadata) -> SemanticCommitDecision:
        return SemanticCommitDecision(
            allow=False,
            score=max(0.0, min(1.0, float(score))),
            advisor_id=self.advisor_id,
            reason=reason,
            evidence=tuple(evidence),
            risk_flags=tuple(risk_flags),
            metadata=metadata,
        )

    async def evaluate(self, context: SemanticCommitContext) -> SemanticCommitDecision:
        observations = list(context.observations)
        rounds = max(2, int(context.agreement_rounds))
        if len(observations) < rounds:
            return self._reject("insufficient_observations", evidence=(f"observations={len(observations)}", f"required={rounds}"))

        window = observations[-rounds:]
        earliest, latest = window[0], window[-1]
        if not all(right.source_text.startswith(left.source_text) for left, right in zip(window, window[1:])):
            return self._reject("non_monotonic_source", risk_flags=("source_revision",))
        if context.committed_source_prefix and not earliest.source_text.startswith(context.committed_source_prefix):
            return self._reject("committed_source_prefix_revised", risk_flags=("spoken_source_revision",))

        growth = compact_len(latest.source_text) - compact_len(earliest.source_text)
        if growth < context.source_lookahead_chars:
            return self._reject(
                "insufficient_source_lookahead",
                score=min(1.0, growth / max(1, context.source_lookahead_chars)),
                evidence=(f"lookahead={growth}", f"required={context.source_lookahead_chars}"),
            )
        if tail_is_risky(earliest.source_text, context.source_language):
            return self._reject("risky_source_tail", risk_flags=("dangling_source_tail",), evidence=(earliest.source_text[-24:],))

        translations = [item.translation.strip() for item in window]
        if not translations[0]:
            return self._reject("empty_translation")

        if all(item.startswith(translations[0]) for item in translations[1:]):
            stable_target = translations[0]
            ratio = 1.0
            agreement = "earliest_translation_survived_source_lookahead"
        else:
            common = common_prefix_many(translations)
            ratio = agreement_ratio(common, translations[0])
            if ratio < context.min_agreement_ratio:
                return self._reject(
                    "target_prefix_agreement_too_low",
                    score=ratio,
                    evidence=(f"agreement_ratio={ratio:.4f}", f"required={context.min_agreement_ratio:.4f}"),
                )
            stable_target = safe_target_prefix(common)
            if not stable_target:
                return self._reject(
                    "common_target_prefix_has_no_safe_boundary",
                    score=ratio,
                    evidence=(f"common_prefix={common}",),
                )
            agreement = "multi_revision_common_prefix_with_target_boundary"

        if compact_len(stable_target) < context.min_target_chars:
            return self._reject("stable_target_too_short", score=ratio)
        if tail_is_risky(stable_target, context.target_language):
            return self._reject("risky_target_tail", score=ratio, risk_flags=("dangling_target_tail",), evidence=(stable_target[-24:],))

        lookahead_score = min(1.0, growth / max(1, context.source_lookahead_chars))
        score = max(0.0, min(1.0, 0.8 * ratio + 0.2 * lookahead_score))
        return SemanticCommitDecision(
            allow=True,
            score=score,
            advisor_id=self.advisor_id,
            stable_source=earliest.source_text,
            stable_target=stable_target,
            reason="stable_semantic_prefix",
            evidence=(
                f"agreement={agreement}",
                f"agreement_rounds={rounds}",
                f"source_lookahead_chars={growth}",
                f"target_agreement_ratio={ratio:.4f}",
            ),
            metadata={
                "agreement": agreement,
                "source_boundary": "semantic_lookahead",
                "agreement_rounds": rounds,
                "source_lookahead_chars": growth,
                "target_agreement_ratio": round(ratio, 4),
                "experimental": True,
            },
        )


class BuiltinTrajectorySemanticCommitAdvisor:
    """Experimental faster advisor intended primarily for shadow evaluation.

    It accepts a shorter observation window than builtin-heuristic-v1 only when
    source growth and target-prefix survival are both strong. It never translates;
    it only selects prefixes already present in observations.
    """

    advisor_id = "builtin-trajectory-v1"
    display_name = "Built-in trajectory consensus (experimental)"

    def capabilities(self) -> dict[str, Any]:
        return {
            "advisor_id": self.advisor_id,
            "display_name": self.display_name,
            "kind": "trajectory_consensus",
            "requires_network": False,
            "requires_model": False,
            "recommended_mode": "shadow",
            "evidence": [
                "monotonic_source_growth",
                "short_window_target_prefix_survival",
                "source_lookahead",
                "source_risk_tail",
                "target_risk_tail",
            ],
        }

    def _reject(self, reason: str, *, score: float = 0.0, evidence=(), risk_flags=(), **metadata) -> SemanticCommitDecision:
        return SemanticCommitDecision(
            allow=False, score=max(0.0, min(1.0, float(score))), advisor_id=self.advisor_id,
            reason=reason, evidence=tuple(evidence), risk_flags=tuple(risk_flags), metadata=metadata,
        )

    async def evaluate(self, context: SemanticCommitContext) -> SemanticCommitDecision:
        observations = list(context.observations)
        rounds = max(2, int(context.agreement_rounds) - 1)
        if len(observations) < rounds:
            return self._reject("insufficient_observations", evidence=(f"observations={len(observations)}", f"required={rounds}"))
        window = observations[-rounds:]
        earliest, latest = window[0], window[-1]
        if not all(right.source_text.startswith(left.source_text) for left, right in zip(window, window[1:])):
            return self._reject("non_monotonic_source", risk_flags=("source_revision",))
        if context.committed_source_prefix and not earliest.source_text.startswith(context.committed_source_prefix):
            return self._reject("committed_source_prefix_revised", risk_flags=("spoken_source_revision",))
        if compact_len(earliest.source_text) < context.min_source_chars:
            return self._reject("source_too_short")
        growth = compact_len(latest.source_text) - compact_len(earliest.source_text)
        required_growth = max(2, int(round(context.source_lookahead_chars * 0.75)))
        if growth < required_growth:
            return self._reject("insufficient_source_lookahead", score=growth/max(1, required_growth), evidence=(f"lookahead={growth}", f"required={required_growth}"))
        if tail_is_risky(earliest.source_text, context.source_language):
            return self._reject("risky_source_tail", risk_flags=("dangling_source_tail",))
        translations=[item.translation.strip() for item in window]
        if not translations[0]:
            return self._reject("empty_translation")
        common=common_prefix_many(translations)
        ratio=agreement_ratio(common, translations[0])
        strict_ratio=max(0.82, context.min_agreement_ratio)
        if ratio < strict_ratio:
            return self._reject("target_prefix_agreement_too_low", score=ratio, evidence=(f"agreement_ratio={ratio:.4f}", f"required={strict_ratio:.4f}"))
        if all(item.startswith(translations[0]) for item in translations[1:]):
            stable_target=translations[0]
            agreement="earliest_translation_survived_short_window"
        else:
            stable_target=safe_target_prefix(common)
            agreement="short_window_common_prefix_with_boundary"
        if compact_len(stable_target) < context.min_target_chars:
            return self._reject("stable_target_too_short", score=ratio)
        if tail_is_risky(stable_target, context.target_language):
            return self._reject("risky_target_tail", score=ratio, risk_flags=("dangling_target_tail",))
        growth_score=min(1.0, growth/max(1, context.source_lookahead_chars))
        score=max(0.0, min(1.0, 0.75*ratio + 0.25*growth_score))
        return SemanticCommitDecision(
            allow=True, score=score, advisor_id=self.advisor_id, stable_source=earliest.source_text,
            stable_target=stable_target, reason="trajectory_prefix_survived",
            evidence=(f"agreement={agreement}", f"rounds={rounds}", f"source_lookahead_chars={growth}", f"target_agreement_ratio={ratio:.4f}"),
            metadata={"agreement": agreement, "source_boundary": "semantic_trajectory", "agreement_rounds": rounds, "source_lookahead_chars": growth, "target_agreement_ratio": round(ratio,4), "experimental": True},
        )
