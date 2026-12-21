# Phrase-level Realtime Interpretation · v0.2.0-alpha18

alpha18 adds a conservative low-latency speech-commit policy without treating unstable ASR text as irreversible speech.

## Commit policies

- `final_translation`: alpha17 sentence-level behavior. Speak only finalized translations.
- `stable_phrase`: use stable ASR partials, but only after an explicit clause boundary and repeated target-translation agreement.

## Stable phrase pipeline

```text
ASR partial revisions
  -> stable source prefix (existing ASR gate)
  -> explicit clause-boundary prefix only
  -> partial translation
  -> successive target translations must agree
  -> irreversible phrase SpeechCommit
  -> final translation supplies only the unsaid remainder
```

The phrase path deliberately does **not** infer arbitrary semantic completeness from an unfinished clause. If the stable source prefix has no comma / punctuation-like clause boundary, alpha18 waits for more context or final translation.

## Divergence

Speech is irreversible. If a later source/final translation contradicts an already spoken target prefix, MediaBridge emits:

- `media.speech.divergence`

Default `divergence_policy=restate_final` then speaks the complete final translation as a correction. `skip_final` is also available for callers that prefer not to repeat the sentence.

## Commit kinds

- `phrase`: low-latency stable phrase
- `final`: sentence-level final commit when no phrase was spoken
- `final_remainder`: only the unsaid suffix after phrase commits
- `final_restate`: full final translation after divergence

## Safety / fidelity boundary

alpha18 is **conservative phrase-level simultaneous interpretation**, not unconstrained semantic prediction. It requires:

1. an ASR stable prefix already confirmed by successive ASR revisions;
2. an explicit clause boundary in that stable source prefix;
3. target translation agreement across successive partial-translation observations.

This reduces latency when speech naturally exposes stable clauses, while sentence-final negation/modality and punctuation-free unfinished clauses continue to fall back to final translation.

## Client behavior

Web UI and Chromium extension expose:

- `整句稳定 / final_translation`
- `短语稳定 / stable_phrase`
- `语义稳定（实验） / semantic_phrase` (alpha19; see `SEMANTIC-SPEECH-COMMIT.md`)

Speech language remains independent from subtitle language. Original audio routing remains `mix / duck / mute` and continues to occur after the ASR tap, so ducking does not alter recognition input.
