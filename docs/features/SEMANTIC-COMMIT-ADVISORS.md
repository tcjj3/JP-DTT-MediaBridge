# Semantic Commit Advisors · v0.2.0-alpha20

## Purpose

alpha20 separates **semantic irreversibility judgment** from the realtime speech scheduler.
The scheduler no longer contains language-tail heuristics or target-prefix agreement logic for punctuation-free commits. Instead it asks a selected `SemanticCommitAdvisor` for a structured decision.

This is deliberately not a translation-provider interface. The Translator still produces partial target text; the Advisor only selects an already observed prefix that it considers safe enough to become irreversible speech.

## Contract

An Advisor receives a `SemanticCommitContext` containing:

- source and target languages;
- a bounded sequence of stable-source / partial-translation observations;
- already spoken source/target prefixes;
- agreement/look-ahead thresholds used by the current session.

It returns `SemanticCommitDecision`:

```text
allow
score             0..1
advisor_id
stable_source
stable_target
reason
evidence[]
risk_flags[]
metadata{}
```

The decision is advisory. `InterpretationService` still owns the irreversible boundary.

## Scheduler enforcement

Even an Advisor that returns `allow=true` cannot bypass these checks:

1. `decision.advisor_id` must equal the configured Advisor id.
2. `score` must be finite and within `[0,1]`.
3. `score >= semantic_advisor_min_score`.
4. `stable_source` and `stable_target` must both be present.
5. `stable_source` must be a prefix of the current observed stable source.
6. `stable_target` must be a prefix of the current actual partial translation.
7. The existing committed-prefix/divergence checks still run before publishing speech.

Therefore an Advisor cannot silently become a second Translator or invent replacement text.

## Built-in Advisor

`builtin-heuristic-v1` preserves alpha19 behavior:

- monotonic stable-source growth;
- source look-ahead;
- multi-revision target-prefix survival;
- source/target dangling-tail guards;
- explicit target-boundary fallback for partial common prefixes.

It requires no model or network service.

## Registration

Python integrations may inject Advisors when constructing `InterpretationService` or call:

```python
service.register_semantic_advisor(my_advisor)
```

A custom Advisor must expose `advisor_id`, `display_name`, `capabilities()` and async `evaluate(context)`.

`GET /api/v1/interpretation/capabilities` lists registered Advisors.
A session selects one through:

```json
{
  "commit_policy": "semantic_phrase",
  "semantic_advisor_id": "builtin-heuristic-v1",
  "semantic_advisor_min_score": 0.72
}
```

Unknown ids are rejected at configuration time; MediaBridge does not silently fall back to another Advisor.

## Auditing

Each semantic phrase commit includes:

```text
phrase.advisor.advisor_id
phrase.advisor.score
phrase.advisor.reason
phrase.advisor.evidence[]
phrase.advisor.risk_flags[]
```

Session status also exposes the latest Advisor decision and counters for decisions, accepts and rejections.

## Future Advisors

The contract is intended to support, without changing `SpeechCommitScheduler` behavior:

- language-specific syntax/completeness parsers;
- a small learned simultaneous-translation commit model;
- an ensemble Advisor combining parser + learned risk score;
- an externally hosted inference Adapter.

Those are **not** bundled in alpha20. The release ships the interface and the conservative built-in Advisor only.

## alpha21: Shadow evaluation

alpha21 adds `semantic_shadow_advisor_ids`. Shadow Advisors receive the same context and pass scheduler provenance validation, but their decisions are never permitted to publish speech. Their first scheduler-valid allow is retrospectively compared with final source/target text and reported as `validated` or `would_diverge`, with latency lead metrics. See `SEMANTIC-ADVISOR-SHADOW-EVALUATION.md`.
