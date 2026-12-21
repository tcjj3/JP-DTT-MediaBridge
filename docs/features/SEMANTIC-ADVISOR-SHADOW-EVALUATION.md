# Semantic Advisor Shadow Evaluation — alpha21

alpha21 adds a **shadow evaluation plane** beside the active Semantic Commit Advisor.

A shadow Advisor receives the same `SemanticCommitContext` as the active Advisor, but its decision is observational only. It cannot publish `media.speech.commit`, mutate the spoken prefix, bypass reset/queue rules, or replace final translation authority.

## Why shadow mode exists

A lower-latency Advisor is useful only if its earlier decisions survive the final translation often enough. Comparing raw scores is insufficient. alpha21 therefore records the first scheduler-valid `allow` from each shadow Advisor and retrospectively checks it when the final translation arrives.

For each first shadow allow, the system records:

- Advisor id and score
- revision
- stable source prefix
- stable target prefix
- decision time
- whether the final source still begins with the selected source prefix
- whether the final translation still begins with the selected target prefix
- `validated` or `would_diverge`
- lead time to final
- lead time relative to the active Advisor, when the active Advisor also commits semantically

## Built-in second Advisor

alpha21 ships `builtin-trajectory-v1` in addition to `builtin-heuristic-v1`.

`builtin-trajectory-v1` is intentionally experimental and is recommended for shadow use. It uses a shorter observation window only when source growth and target-prefix survival are strong. It still applies source/target risk-tail guards and can only select prefixes already present in observed partial translations.

It does **not** use a parser, LLM, remote model, or hidden translation path.

## Session configuration

```json
{
  "enabled": true,
  "target_language": "ja",
  "commit_policy": "semantic_phrase",
  "semantic_advisor_id": "builtin-heuristic-v1",
  "semantic_shadow_advisor_ids": ["builtin-trajectory-v1"],
  "semantic_shadow_min_score": 0.72
}
```

The active Advisor remains the only Advisor that can cross the irreversible speech boundary.

## Report API

```text
GET /api/v1/interpretation/sessions/{session_id}/shadow?limit=50
```

The response groups metrics by Advisor:

```json
{
  "summary": {
    "builtin-trajectory-v1": {
      "decisions": 18,
      "accepted": 6,
      "validated": 5,
      "would_diverge": 1,
      "validated_rate": 0.8333,
      "avg_lead_ms_to_final": 640.2,
      "avg_lead_ms_vs_active": 185.4
    }
  }
}
```

`avg_lead_ms_vs_active > 0` means the shadow Advisor first reached a scheduler-valid allow before the active Advisor. A negative value means it was later.

## Safety / authority boundary

Shadow decisions pass the same scheduler provenance validation used for active decisions before they count as accepted observations:

- advisor identity must match the configured shadow id
- score must be finite and within `[0, 1]`
- score must meet the shadow threshold
- stable source/target prefixes must be non-empty
- stable source must be an observed source prefix
- stable target must be an observed partial-translation prefix

Even a valid shadow allow is telemetry only.

## Deliberate limits

alpha21 telemetry is **session-local and bounded**, not a permanent research database. The report keeps a bounded recent record buffer so a long-running session cannot grow memory without limit. Future work may export/replay these traces across a persistent evaluation corpus.

The new `builtin-trajectory-v1` is a second deterministic Advisor, not yet a parser/model ensemble. The important alpha21 milestone is that an alternative Advisor can be evaluated safely against the same live evidence before it receives permission to speak.
