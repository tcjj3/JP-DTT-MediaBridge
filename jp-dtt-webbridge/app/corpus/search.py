from __future__ import annotations

from dataclasses import asdict, dataclass
import re
import unicodedata
from typing import Iterable, Protocol


_JA_RE = re.compile(r"[\u3040-\u30ff\u3400-\u9fff々〆ヵヶ]")
_KANA_ONLY_RE = re.compile(r"^[\u3040-\u30ffー・\s]+$")


def normalize_search_text(value: str) -> str:
    return "".join(unicodedata.normalize("NFKC", str(value or "")).casefold().split())


def kana_fold(value: str) -> str:
    """NFKC + Katakana→Hiragana. Kanji is intentionally left untouched."""
    text = unicodedata.normalize("NFKC", str(value or ""))
    out: list[str] = []
    for ch in text:
        code = ord(ch)
        if 0x30A1 <= code <= 0x30F6:
            out.append(chr(code - 0x60))
        else:
            out.append(ch)
    return "".join(out).casefold()


def looks_japanese(value: str) -> bool:
    return bool(_JA_RE.search(str(value or "")))


def kana_only(value: str) -> bool:
    return bool(value and _KANA_ONLY_RE.fullmatch(unicodedata.normalize("NFKC", value)))


@dataclass(frozen=True)
class SearchTerm:
    text: str
    normalized: str
    kind: str  # literal | morphology | reading
    weight: int
    note: str | None = None

    def to_dict(self) -> dict:
        return asdict(self)


@dataclass(frozen=True)
class QueryPlan:
    query: str
    mode: str
    analyzer: str
    terms: tuple[SearchTerm, ...]
    limitations: tuple[str, ...] = ()

    def to_dict(self) -> dict:
        payload = asdict(self)
        payload["terms"] = [term.to_dict() for term in self.terms]
        payload["limitations"] = list(self.limitations)
        return payload


# Japanese light morphology -------------------------------------------------
# This is deliberately conservative. It is a dependency-free fallback, not a
# dictionary-backed morphological parser. A future Sudachi/MeCab analyzer can
# replace this module through the same query-plan contract.

_I_ROW_PREV = set("きぎしじちぢにひびぴみりい")
_E_ROW_PREV = set("けげせぜてでねへべぺめれえ")


def _dedupe(items: Iterable[tuple[str, str]]) -> list[tuple[str, str]]:
    seen: set[str] = set()
    out: list[tuple[str, str]] = []
    for text, note in items:
        normalized = normalize_search_text(text)
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        out.append((text, note))
    return out


def _i_adjective_forms(word: str) -> list[tuple[str, str]]:
    if len(word) < 2 or not word.endswith("い"):
        return []
    stem = word[:-1]
    suffixes = [
        ("い", "dictionary"), ("く", "adverbial"), ("くて", "te-form"),
        ("かった", "past"), ("くない", "negative"), ("くなかった", "negative-past"),
        ("ければ", "conditional"), ("そう", "appearance"), ("さ", "nominalized"),
        ("すぎる", "too-much"),
    ]
    return [(stem + suffix, note) for suffix, note in suffixes]


def _looks_ichidan(word: str) -> bool:
    if len(word) < 2 or not word.endswith("る"):
        return False
    prev = word[-2]
    return prev in _I_ROW_PREV or prev in _E_ROW_PREV


def _ichidan_forms(word: str) -> list[tuple[str, str]]:
    if not _looks_ichidan(word):
        return []
    stem = word[:-1]
    suffixes = [
        ("る", "dictionary"), ("て", "te-form"), ("た", "past"),
        ("ない", "negative"), ("なかった", "negative-past"),
        ("ます", "polite"), ("ました", "polite-past"), ("ません", "polite-negative"),
        ("たい", "desiderative"), ("たかった", "desiderative-past"),
        ("れば", "conditional"), ("よう", "volitional"),
        ("られる", "potential/passive"), ("させる", "causative"),
    ]
    return [(stem + suffix, note) for suffix, note in suffixes]


_GODAN = {
    "う": {"a": "わ", "i": "い", "te": "って", "past": "った"},
    "く": {"a": "か", "i": "き", "te": "いて", "past": "いた"},
    "ぐ": {"a": "が", "i": "ぎ", "te": "いで", "past": "いだ"},
    "す": {"a": "さ", "i": "し", "te": "して", "past": "した"},
    "つ": {"a": "た", "i": "ち", "te": "って", "past": "った"},
    "ぬ": {"a": "な", "i": "に", "te": "んで", "past": "んだ"},
    "ぶ": {"a": "ば", "i": "び", "te": "んで", "past": "んだ"},
    "む": {"a": "ま", "i": "み", "te": "んで", "past": "んだ"},
    "る": {"a": "ら", "i": "り", "te": "って", "past": "った"},
}


def _godan_forms(word: str) -> list[tuple[str, str]]:
    if len(word) < 2:
        return []
    ending = word[-1]
    row = _GODAN.get(ending)
    if not row:
        return []
    # Avoid generating godan forms for the common ichidan shape. Ambiguous
    # verbs can be handled later by a dictionary-backed analyzer.
    if ending == "る" and _looks_ichidan(word):
        return []
    stem = word[:-1]
    return [
        (word, "dictionary"),
        (stem + row["te"], "te-form"),
        (stem + row["past"], "past"),
        (stem + row["a"] + "ない", "negative"),
        (stem + row["a"] + "なかった", "negative-past"),
        (stem + row["i"] + "ます", "polite"),
        (stem + row["i"] + "ました", "polite-past"),
        (stem + row["i"] + "ません", "polite-negative"),
        (stem + row["i"] + "たい", "desiderative"),
    ]


def japanese_morphology_expansions(query: str) -> list[tuple[str, str]]:
    q = unicodedata.normalize("NFKC", str(query or "")).strip()
    if not q or any(ch.isspace() for ch in q):
        return []
    # Treat longer strings containing punctuation/particles as expressions; the
    # literal trigram search is better than pretending to parse a sentence.
    if len(q) > 18 or re.search(r"[。、！？!?，,：:；;（）()\[\]{}]", q):
        return []
    forms: list[tuple[str, str]] = []
    forms.extend(_i_adjective_forms(q))
    forms.extend(_ichidan_forms(q))
    forms.extend(_godan_forms(q))

    # Reverse a few high-confidence surfaces back to a likely dictionary form,
    # then expand again. This lets searches such as 寒かった find 寒い as well.
    adjective_reverse = ("くなかった", "くない", "かった", "くて", "ければ", "そう")
    for suffix in adjective_reverse:
        if q.endswith(suffix) and len(q) > len(suffix):
            lemma = q[:-len(suffix)] + "い"
            forms.append((lemma, "inferred adjective lemma"))
            forms.extend(_i_adjective_forms(lemma))
            break

    ichidan_reverse = ("なかった", "ません", "ました", "られる", "させる", "たかった", "ない", "ます", "たい", "れば", "よう", "て", "た")
    for suffix in ichidan_reverse:
        if q.endswith(suffix) and len(q) > len(suffix):
            stem = q[:-len(suffix)]
            # Only accept a kana ending consistent with a common ichidan stem;
            # dictionary-backed analyzers can cover ambiguous kanji-only stems.
            if stem and (stem[-1] in _I_ROW_PREV or stem[-1] in _E_ROW_PREV):
                lemma = stem + "る"
                forms.append((lemma, "inferred ichidan lemma"))
                forms.extend(_ichidan_forms(lemma))
                break
    return _dedupe(forms)


def _build_builtin_query_plan(query: str, *, mode: str = "auto", language: str | None = None) -> QueryPlan:
    mode = (mode or "auto").strip().lower()
    if mode not in {"auto", "literal", "morphology", "reading"}:
        mode = "auto"
    q = unicodedata.normalize("NFKC", str(query or "")).strip()
    terms: list[SearchTerm] = []
    seen: set[tuple[str, str]] = set()

    def add(text: str, kind: str, weight: int, note: str | None = None) -> None:
        normalized = normalize_search_text(text) if kind != "reading" else normalize_search_text(kana_fold(text))
        key = (kind, normalized)
        if not normalized or key in seen:
            return
        seen.add(key)
        terms.append(SearchTerm(text=text, normalized=normalized, kind=kind, weight=weight, note=note))

    if mode in {"auto", "literal"}:
        add(q, "literal", 100, "exact/substring")

    ja = looks_japanese(q) or (language or "").startswith("ja")
    if mode in {"auto", "morphology"} and ja:
        # Always keep the user surface form in morphology mode too.
        if mode == "morphology":
            add(q, "literal", 100, "query surface")
        for surface, note in japanese_morphology_expansions(q):
            if normalize_search_text(surface) != normalize_search_text(q):
                add(surface, "morphology", 72, note)

    if mode in {"auto", "reading"} and ja:
        # Kana folding is useful even without a dictionary. Kanji→reading is
        # supported only when the upstream view provides reading aliases.
        add(q, "reading", 62, "hiragana/katakana fold")

    limitations = (
        "builtin-ja-lite is heuristic and dictionary-free; ambiguous conjugations are intentionally conservative",
        "kanji readings require upstream reading/readings metadata or a future dictionary-backed analyzer",
    )
    return QueryPlan(query=q, mode=mode, analyzer="builtin-ja-lite", terms=tuple(terms), limitations=limitations)


class CorpusSearchAnalyzer(Protocol):
    name: str

    def build_query_plan(self, query: str, *, mode: str = "auto", language: str | None = None) -> QueryPlan:
        ...

    def capabilities(self) -> dict:
        ...


class BuiltinJapaneseLiteAnalyzer:
    name = "builtin-ja-lite"

    def build_query_plan(self, query: str, *, mode: str = "auto", language: str | None = None) -> QueryPlan:
        return _build_builtin_query_plan(query, mode=mode, language=language)

    def capabilities(self) -> dict:
        return {
            "name": self.name,
            "languages": ["ja", "und"],
            "dictionary_backed": False,
            "kana_fold": True,
            "i_adjective_inflections": True,
            "ichidan_inflections": True,
            "godan_inflections": True,
            "automatic_kanji_reading": False,
            "upstream_reading_aliases": True,
        }


_ANALYZERS: dict[str, CorpusSearchAnalyzer] = {}


def register_analyzer(analyzer: CorpusSearchAnalyzer) -> None:
    name = str(getattr(analyzer, "name", "") or "").strip()
    if not name:
        raise ValueError("corpus search analyzer must expose a non-empty name")
    _ANALYZERS[name] = analyzer


def get_analyzer(name: str | None = None) -> CorpusSearchAnalyzer:
    key = str(name or "builtin-ja-lite")
    analyzer = _ANALYZERS.get(key)
    if analyzer is None:
        raise ValueError(f"Unknown corpus search analyzer: {key}")
    return analyzer


def build_query_plan(
    query: str,
    *,
    mode: str = "auto",
    language: str | None = None,
    analyzer_name: str | None = None,
) -> QueryPlan:
    return get_analyzer(analyzer_name).build_query_plan(query, mode=mode, language=language)


register_analyzer(BuiltinJapaneseLiteAnalyzer())


def reading_aliases_from_metadata(text: str, metadata: dict | None) -> list[str]:
    aliases: list[str] = []
    metadata = metadata or {}
    value = metadata.get("reading")
    if isinstance(value, str) and value.strip():
        aliases.append(value.strip())
    values = metadata.get("readings")
    if isinstance(values, (list, tuple)):
        aliases.extend(str(item).strip() for item in values if str(item).strip())
    # Pure-kana views can index themselves as a reading form.
    if kana_only(text):
        aliases.append(text)
    result: list[str] = []
    seen: set[str] = set()
    for alias in aliases:
        folded = normalize_search_text(kana_fold(alias))
        if folded and folded not in seen:
            seen.add(folded)
            result.append(alias)
    return result


def search_capabilities() -> dict:
    default = get_analyzer("builtin-ja-lite")
    return {
        "modes": ["auto", "literal", "morphology", "reading"],
        "default_mode": "auto",
        "default_analyzer": default.name,
        "analyzers": [analyzer.capabilities() for analyzer in _ANALYZERS.values()],
        "semantic_search": False,
    }
