from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import math
import re
import unicodedata
from typing import Any, Iterable, Protocol

from app.corpus.search import normalize_search_text


@dataclass(frozen=True)
class PhraseOccurrence:
    record_id: str
    view_id: str
    media_id: str
    language: str
    surface_text: str
    normalized_text: str
    start_char: int
    end_char: int
    extractor_id: str
    kind: str
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)

    def key(self) -> tuple[str, str, int, int, str]:
        return (self.record_id, self.view_id, self.start_char, self.end_char, self.extractor_id)


@dataclass(frozen=True)
class PhraseNode:
    phrase_id: str
    language: str
    text: str
    normalized_text: str
    occurrence_count: int
    evidence_count: int
    media_count: int
    record_ids: tuple[str, ...]
    media_ids: tuple[str, ...]
    extractor_ids: tuple[str, ...]
    kinds: tuple[str, ...]
    score: float
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "phrase_id": self.phrase_id,
            "language": self.language,
            "text": self.text,
            "normalized_text": self.normalized_text,
            "occurrence_count": self.occurrence_count,
            "evidence_count": self.evidence_count,
            "media_count": self.media_count,
            "record_ids": list(self.record_ids),
            "media_ids": list(self.media_ids),
            "extractor_ids": list(self.extractor_ids),
            "kinds": list(self.kinds),
            "score": round(float(self.score), 6),
            "metadata": dict(self.metadata),
        }


class PhraseExtractor(Protocol):
    extractor_id: str
    languages: tuple[str, ...] | None

    def describe(self) -> dict[str, Any]: ...
    def extract(self, row: dict[str, Any], *, options: dict[str, Any]) -> Iterable[PhraseOccurrence]: ...


_EXTRACTORS: dict[str, PhraseExtractor] = {}


def register_phrase_extractor(extractor: PhraseExtractor) -> None:
    _EXTRACTORS[extractor.extractor_id] = extractor


def get_phrase_extractor(extractor_id: str) -> PhraseExtractor | None:
    return _EXTRACTORS.get(extractor_id)


def list_phrase_extractors() -> list[dict[str, Any]]:
    return [extractor.describe() for _, extractor in sorted(_EXTRACTORS.items())]


def phrase_id(language: str, normalized_text: str) -> str:
    payload = f"{language}\n{normalized_text}".encode("utf-8", errors="replace")
    return "phrase-" + hashlib.sha256(payload).hexdigest()[:24]


def phrase_scope_id(*, language: str | None = None, media_id: str | None = None) -> str:
    payload = f"language={language or '*'}\nmedia={media_id or '*'}".encode("utf-8", errors="replace")
    return "phrase-scope-" + hashlib.sha256(payload).hexdigest()[:16]


def _is_phrase_boundary_char(char: str) -> bool:
    if not char:
        return False
    category = unicodedata.category(char)
    return not (category.startswith("P") or category.startswith("Z") or category.startswith("C"))


def _clean_surface(text: str) -> str:
    return text.strip(" \t\r\n、。！？!?；;：:（）()［］[]{}「」『』〈〉《》\"'…・")


class RepeatedSubstringExtractor:
    """Language-agnostic repeated-fragment miner.

    This is deliberately evidence-driven rather than linguistic: it only emits
    fragments that recur across distinct Corpus records. A later aggregation
    stage prunes shorter fragments that carry exactly the same evidence set as
    a longer repeated fragment, preventing the common `ったより` vs `思ったより`
    explosion without pretending to perform morphological parsing.
    """

    extractor_id = "generic-repeat-v1"
    languages = None

    def describe(self) -> dict[str, Any]:
        return {
            "extractor_id": self.extractor_id,
            "kind": "repeated_fragment",
            "languages": "*",
            "dictionary_driven": False,
            "requires_multiple_records": True,
        }

    def extract(self, row: dict[str, Any], *, options: dict[str, Any]) -> Iterable[PhraseOccurrence]:
        text = str(row.get("text") or "")
        language = str(row.get("language") or "und")
        min_chars = max(2, int(options.get("repeat_min_chars", 3)))
        max_chars = max(min_chars, int(options.get("repeat_max_chars", 18)))
        max_text_chars = max(max_chars, int(options.get("max_source_chars", 240)))
        if len(text) > max_text_chars:
            text = text[:max_text_chars]
        seen: set[tuple[int, int, str]] = set()
        n = len(text)
        for start in range(n):
            if not _is_phrase_boundary_char(text[start]):
                continue
            max_end = min(n, start + max_chars)
            for end in range(start + min_chars, max_end + 1):
                if not _is_phrase_boundary_char(text[end - 1]):
                    continue
                surface = _clean_surface(text[start:end])
                if len(surface) < min_chars:
                    continue
                normalized = normalize_search_text(surface)
                if len(normalized) < min_chars:
                    continue
                if language == "ja" or language.startswith("ja-"):
                    # A maximal repeated substring often starts one character too
                    # early on a case/topic particle (e.g. は思ったより). Keep the
                    # generic miner conservative; dedicated construction extractors
                    # can still emit phrases that legitimately begin with particles.
                    if surface[0] in "はがをにでとへも":
                        continue
                # Avoid fragments made entirely of digits/symbols.
                if not any(ch.isalpha() or ord(ch) > 127 for ch in normalized):
                    continue
                key = (start, end, normalized)
                if key in seen:
                    continue
                seen.add(key)
                yield PhraseOccurrence(
                    record_id=str(row.get("record_id") or ""),
                    view_id=str(row.get("view_id") or ""),
                    media_id=str(row.get("media_id") or ""),
                    language=language,
                    surface_text=surface,
                    normalized_text=normalized,
                    start_char=start,
                    end_char=end,
                    extractor_id=self.extractor_id,
                    kind="repeated_fragment",
                    score=1.0 + min(len(normalized), 18) / 18.0,
                    metadata={},
                )


class JapaneseConstructionLiteExtractor:
    """Conservative construction recognizer for high-value Japanese patterns.

    It is intentionally a plugin and intentionally incomplete. These matches are
    learning/navigation hints, never parser truth. A dictionary/morphology based
    extractor can replace or complement this implementation later.
    """

    extractor_id = "builtin-ja-construction-lite"
    languages = ("ja", "ja-JP")

    _PATTERNS: tuple[tuple[str, str, str], ...] = (
        (r"とは限らない", "～とは限らない", "grammar"),
        (r"(?:という)?わけではない", "～わけではない", "grammar"),
        (r"わけがない", "～わけがない", "grammar"),
        (r"わけにはいかない", "～わけにはいかない", "grammar"),
        (r"ことになっている", "～ことになっている", "grammar"),
        (r"ことになる", "～ことになる", "grammar"),
        (r"ことがある", "～ことがある", "grammar"),
        (r"ことはない", "～ことはない", "grammar"),
        (r"かもしれない", "～かもしれない", "grammar"),
        (r"に違いない", "～に違いない", "grammar"),
        (r"にすぎない", "～にすぎない", "grammar"),
        (r"ざるを得ない", "～ざるを得ない", "grammar"),
        (r"ようにする", "～ようにする", "grammar"),
        (r"ようになる", "～ようになる", "grammar"),
        (r"(?:て|で)しまう", "～てしまう", "grammar"),
        (r"(?:て|で)みる", "～てみる", "grammar"),
        (r"(?:て|で)もら(?:う|える)", "～てもらう", "grammar"),
        (r"(?:て|で)くれる", "～てくれる", "grammar"),
        (r"思ったより", "思ったより", "expression"),
        (r"予想以上に", "予想以上に", "expression"),
        (r"想像していたより", "想像していたより", "expression"),
        (r"意外と", "意外と", "expression"),
    )

    def describe(self) -> dict[str, Any]:
        return {
            "extractor_id": self.extractor_id,
            "kind": "construction",
            "languages": list(self.languages or ()),
            "dictionary_driven": False,
            "patterns": len(self._PATTERNS),
            "confidence": "conservative-pattern-hint",
        }

    def extract(self, row: dict[str, Any], *, options: dict[str, Any]) -> Iterable[PhraseOccurrence]:
        language = str(row.get("language") or "und")
        if not (language == "ja" or language.startswith("ja-")):
            return
        text = str(row.get("text") or "")
        for pattern, label, kind in self._PATTERNS:
            for match in re.finditer(pattern, text):
                surface = match.group(0)
                normalized = normalize_search_text(surface)
                if not normalized:
                    continue
                yield PhraseOccurrence(
                    record_id=str(row.get("record_id") or ""),
                    view_id=str(row.get("view_id") or ""),
                    media_id=str(row.get("media_id") or ""),
                    language=language,
                    surface_text=surface,
                    normalized_text=normalized,
                    start_char=match.start(),
                    end_char=match.end(),
                    extractor_id=self.extractor_id,
                    kind=kind,
                    score=5.0 + min(len(normalized), 20) / 10.0,
                    metadata={"construction_label": label, "pattern": pattern},
                )


def _prune_repeated_fragments(nodes: list[tuple[PhraseNode, list[PhraseOccurrence]]]) -> list[tuple[PhraseNode, list[PhraseOccurrence]]]:
    """Suppress shorter generic fragments when a longer node explains the same evidence.

    The longer node may itself be a construction candidate. This is important
    for cases like `思ったより`: without this cross-kind check a character-ngram
    miner would also surface `ったより` and `思ったよ` from exactly the same two
    records.
    """
    all_nodes = list(nodes)
    result: list[tuple[PhraseNode, list[PhraseOccurrence]]] = []
    for node, occ in all_nodes:
        if node.kinds != ("repeated_fragment",):
            result.append((node, occ))
            continue
        evidence = set(node.record_ids)
        redundant = False
        for longer, _ in all_nodes:
            if longer.phrase_id == node.phrase_id or longer.language != node.language:
                continue
            if len(longer.normalized_text) <= len(node.normalized_text):
                continue
            if node.normalized_text not in longer.normalized_text:
                continue
            if set(longer.record_ids) == evidence and longer.occurrence_count >= node.occurrence_count:
                redundant = True
                break
        if not redundant:
            result.append((node, occ))
    return result


def build_phrase_nodes(
    rows: list[dict[str, Any]],
    *,
    extractor_ids: list[str] | None = None,
    repeat_min_occurrences: int = 2,
    repeat_min_chars: int = 3,
    repeat_max_chars: int = 18,
    max_source_chars: int = 240,
    max_phrases: int = 2000,
) -> tuple[list[PhraseNode], dict[str, list[PhraseOccurrence]], dict[str, Any]]:
    selected_ids = extractor_ids or list(_EXTRACTORS)
    extractors = [ext for ext_id in selected_ids if (ext := _EXTRACTORS.get(ext_id)) is not None]
    options = {
        "repeat_min_chars": repeat_min_chars,
        "repeat_max_chars": repeat_max_chars,
        "max_source_chars": max_source_chars,
    }
    grouped: dict[tuple[str, str], list[PhraseOccurrence]] = {}
    for row in rows:
        if str(row.get("provenance") or "") != "source":
            continue
        for extractor in extractors:
            languages = extractor.languages
            language = str(row.get("language") or "und")
            if languages and not (language in languages or any(language.startswith(item + "-") for item in languages)):
                continue
            for occurrence in extractor.extract(row, options=options) or ():
                grouped.setdefault((occurrence.language, occurrence.normalized_text), []).append(occurrence)

    built: list[tuple[PhraseNode, list[PhraseOccurrence]]] = []
    for (language, normalized), occurrences in grouped.items():
        # Remove duplicate observations from the same extractor/range.
        unique = {occ.key(): occ for occ in occurrences}
        occurrences = list(unique.values())
        # `generic-repeat-v1` only becomes evidence when the fragment actually
        # repeats across records. If the same surface is also emitted by a
        # construction extractor, do not let a one-off generic observation label
        # the node as repeated.
        repeat_occurrences = [occ for occ in occurrences if occ.extractor_id == "generic-repeat-v1"]
        repeat_records = {occ.record_id for occ in repeat_occurrences if occ.record_id}
        if len(repeat_records) < max(2, int(repeat_min_occurrences)):
            occurrences = [occ for occ in occurrences if occ.extractor_id != "generic-repeat-v1"]
        if not occurrences:
            continue
        extractor_ids_present = tuple(sorted({occ.extractor_id for occ in occurrences}))
        kinds = tuple(sorted({occ.kind for occ in occurrences}))
        record_ids = tuple(sorted({occ.record_id for occ in occurrences if occ.record_id}))
        media_ids = tuple(sorted({occ.media_id for occ in occurrences if occ.media_id}))
        is_repeat_only = kinds == ("repeated_fragment",)
        if is_repeat_only and len(record_ids) < max(2, int(repeat_min_occurrences)):
            continue
        surface_counts: dict[str, int] = {}
        physical_occurrences = {(occ.record_id, occ.view_id, occ.start_char, occ.end_char) for occ in occurrences}
        for occ in occurrences:
            surface_counts[occ.surface_text] = surface_counts.get(occ.surface_text, 0) + 1
        display = sorted(surface_counts, key=lambda text: (-surface_counts[text], -len(text), text))[0]
        score = (
            max((occ.score for occ in occurrences), default=0.0)
            + math.log1p(len(physical_occurrences))
            + math.log1p(len(record_ids)) * 1.5
            + math.log1p(len(media_ids))
        )
        labels = sorted({str(occ.metadata.get("construction_label")) for occ in occurrences if occ.metadata.get("construction_label")})
        node = PhraseNode(
            phrase_id=phrase_id(language, normalized),
            language=language,
            text=display,
            normalized_text=normalized,
            occurrence_count=len(physical_occurrences),
            evidence_count=len(record_ids),
            media_count=len(media_ids),
            record_ids=record_ids,
            media_ids=media_ids,
            extractor_ids=extractor_ids_present,
            kinds=kinds,
            score=score,
            metadata={"construction_labels": labels} if labels else {},
        )
        built.append((node, occurrences))

    built = _prune_repeated_fragments(built)
    built.sort(key=lambda item: (-item[0].score, -item[0].evidence_count, -len(item[0].normalized_text), item[0].language, item[0].text))
    total = len(built)
    truncated = total > max(1, int(max_phrases))
    if truncated:
        built = built[: max(1, int(max_phrases))]
    nodes = [node for node, _ in built]
    occurrences = {node.phrase_id: occ for node, occ in built}
    stats = {
        "total_candidates": total,
        "phrase_count": len(nodes),
        "truncated": truncated,
        "extractors": [ext.describe() for ext in extractors],
    }
    return nodes, occurrences, stats


register_phrase_extractor(RepeatedSubstringExtractor())
register_phrase_extractor(JapaneseConstructionLiteExtractor())
