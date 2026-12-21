# Semantic Speech Commit · v0.2.0-alpha19 → alpha20

## Purpose

alpha19 lowers realtime translated-speech latency when stable ASR text has no explicit punctuation, without treating raw partial text as irreversible speech.

## Three policies

```text
final_translation
  final MediaTextUnit -> final TranslationVariant -> speech

stable_phrase
  stable ASR prefix -> explicit clause boundary -> repeated translation agreement -> speech

semantic_phrase
  stable ASR prefix -> source look-ahead -> multi-revision target-prefix survival
  -> risk-tail guard -> speech
```

`semantic_phrase` also keeps alpha18's explicit-delimiter path as a fast safe boundary.

## Why source look-ahead matters

Repeated text alone is not enough. A fragment such as Japanese `東京に行く` can later become `東京に行くわけではない`. The semantic policy therefore validates an **earlier** stable fragment only after later ASR-stable text has grown beyond it by a configurable amount.

Default controls:

- `semantic_agreement_rounds = 3`
- `semantic_source_lookahead_chars = 6`
- `semantic_min_agreement_ratio = 0.72`
- `semantic_min_source_chars = 10`
- `semantic_min_target_chars = 4`

## Target agreement

The strongest path requires the translation of the earliest source fragment to survive as the complete prefix of all later target translations in the agreement window.

A weaker common-prefix path is accepted only when the common target prefix reaches an explicit target-language delimiter. This prevents a character-level common prefix from being spoken mid-word or mid-construction.

## Risk-tail guard

The built-in guard blocks obviously dangling source/target endings before irreversible speech, for example common English conjunctions/prepositions and common Japanese/Chinese function-word endings.

This guard is intentionally conservative and heuristic. It is not advertised as grammatical parsing.

## Final authority

Final translation remains authoritative:

- if final text starts with the already spoken semantic prefix, only the unsaid suffix is committed as `final_remainder`;
- if final text contradicts what was spoken, `media.speech.divergence` is emitted;
- default `divergence_policy=restate_final` then emits `final_restate`.

## Reset

Seek, source reset, epoch change, or interpretation reconfiguration clears:

- pending final commits;
- partial translation queue;
- semantic observation windows;
- committed partial trackers.

## Status metrics

alpha19 adds:

- `semantic_candidates`
- `semantic_commits`
- `semantic_guard_rejections`

alongside alpha18 phrase/translation/divergence metrics.

## Explicit non-claims

alpha19 does not implement:

- learned syntax/semantic completeness prediction;
- token-level simultaneous translation;
- streaming TTS audio chunks;
- automatic language-specific parser integration;
- guaranteed zero divergence.

Those can be added behind the same `SpeechCommit` contract later.


## alpha20: advisor boundary

alpha20 moves the punctuation-free semantic decision out of `InterpretationService` and into `SemanticCommitAdvisor`.
The original alpha19 logic survives as `builtin-heuristic-v1`; behavior remains the default.

The scheduler still enforces a common contract after an Advisor returns:

- configured Advisor id must match the returned decision;
- score must be finite and within `[0,1]`;
- score must meet `semantic_advisor_min_score`;
- `stable_source` must be an observed prefix of the current stable source;
- `stable_target` must be an observed prefix of the current partial translation;
- final remainder/divergence, queue overflow, reset and playback ACK remain scheduler-owned.

See `SEMANTIC-COMMIT-ADVISORS.md`.
