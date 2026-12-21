# Phrase / Construction Mining · v0.2.0-alpha14

## 1. Position in the architecture

alpha14 adds a persistent **Phrase / Construction Mining** layer above Media Corpus.
It does **not** modify `MediaTextUnit`, Association/Fusion, or the original Corpus text.

```text
Media Corpus source LanguageViews
        │
        ├─ generic-repeat-v1
        │    └─ repeated fragments backed by multiple real Corpus records
        │
        └─ builtin-ja-construction-lite
             └─ conservative Japanese construction/expression hints
        │
        ▼
     PhraseNode
        │
        ├─ occurrences[] (record/view/character range)
        └─ real CorpusRecord evidence
             │
             └─ original media scene / Practice Runner
```

A PhraseNode is an indexing/learning object. It is not parser truth.

## 2. Why a separate Phrase layer

alpha13 expression nodes are complete source `LanguageView`s. They are useful for semantic
neighborhoods, but a complete sentence such as:

```text
今日は思ったより寒かったですね
```

is not the same learning object as the construction:

```text
思ったより
```

alpha14 introduces the second granularity without rewriting the sentence evidence.

## 3. Extractor plugin contract

`app/corpus/phrases.py` provides a registry:

```python
register_phrase_extractor(extractor)
get_phrase_extractor(extractor_id)
list_phrase_extractors()
```

An extractor receives one source LanguageView row and emits `PhraseOccurrence` objects.
Every occurrence keeps:

- `record_id`
- `view_id`
- `media_id`
- language
- exact surface text
- original `start_char / end_char`
- extractor identity
- candidate kind
- extractor metadata

Future Sudachi/MeCab/LLM construction extractors can be added without changing Corpus or HTTP APIs.

## 4. Built-in extractors

### 4.1 `generic-repeat-v1`

Language-agnostic and evidence-driven.

It mines character fragments and only accepts them as repeat evidence when they occur in at
least two distinct Corpus records (default). Shorter fragments carrying the exact same evidence
as a longer phrase are pruned.

Example:

```text
今日は思ったより寒い
試験は思ったより簡単
```

produces the useful node:

```text
思ったより
```

while fragments such as:

```text
ったより
思ったよ
```

are suppressed when the longer node explains the same evidence.

This is still not morphological parsing. It is repeated-corpus evidence.

### 4.2 `builtin-ja-construction-lite`

A conservative, dependency-free Japanese learning-hint extractor. Current examples include:

- `～とは限らない`
- `～わけではない`
- `～わけがない`
- `～わけにはいかない`
- `～ことになる`
- `～かもしれない`
- `～に違いない`
- `～ざるを得ない`
- `～ようになる`
- `～てしまう`
- `思ったより`
- `予想以上に`
- `想像していたより`
- `意外と`

A singleton match can become a PhraseNode because the extractor is explicitly a construction
hint. The API exposes `automatic_grammar_truth=false` so clients must not present these matches
as a verified grammatical parse.

## 5. Persistence

Corpus schema v6 adds:

- `corpus_phrase_runs`
- `corpus_phrases`
- `corpus_phrase_occurrences`

A PhraseNode stores aggregate evidence counts and extractor identities. The occurrence table
keeps the auditable per-record character ranges.

If the same physical range is found by multiple extractors, the physical occurrence count remains
one while extractor provenance is preserved.

## 6. Bounded mining

The generic repeated-fragment pass is deliberately bounded. Defaults:

```text
repeat_min_occurrences = 2
repeat_min_chars       = 3
repeat_max_chars       = 18
max_phrases            = 2000
max_source_views       = 1000
```

Environment variables:

```text
JP_DTT_CORPUS_PHRASE_REPEAT_MIN_OCCURRENCES
JP_DTT_CORPUS_PHRASE_REPEAT_MIN_CHARS
JP_DTT_CORPUS_PHRASE_REPEAT_MAX_CHARS
JP_DTT_CORPUS_PHRASE_MAX_PHRASES
JP_DTT_CORPUS_PHRASE_MAX_SOURCE_VIEWS
```

When the source-view bound is hit, rebuild metadata contains `source_views_truncated=true`.
This is intentionally explicit instead of pretending a bounded exact scan covered the entire
future corpus. A later incremental/suffix/ANN miner can replace the repeated-fragment discovery
algorithm without changing PhraseNode or APIs.

## 7. HTTP API

```text
GET  /api/v1/corpus/phrases/capabilities
GET  /api/v1/corpus/phrases/status
POST /api/v1/corpus/phrases/rebuild
GET  /api/v1/corpus/phrases
GET  /api/v1/corpus/phrases/{phrase_id}
```

`GET /phrases/{phrase_id}` returns both occurrence metadata and the underlying real
`CorpusRecord`s. Therefore a phrase can always lead back to the original media scene and then to
Practice Library / Practice Runner.

## 8. UI

The WebBridge Corpus workspace adds:

- **挖掘/刷新短语构式**
- phrase text filter
- kind filter (`grammar / expression / repeated_fragment`)
- PhraseNode evidence/media counts
- **查看真实用例 / 现场**

Selecting a phrase reuses the existing Corpus record renderer, so each example still supports
scene navigation and practice actions.

## 9. Deliberate non-goals of alpha14

alpha14 does not claim to implement:

- dictionary-grade Japanese parsing
- automatic syntactic constituency
- automatic lemma-aware phrase boundaries
- verified grammar labels
- semantic clustering of PhraseNodes
- automatic concept naming
- large-corpus incremental suffix mining

Those are future extractor/index layers. The evidence contract is already stable enough to add
them without mutating original Corpus facts.
