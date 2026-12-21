# Realtime Interpretation · v0.2.0-alpha17 → alpha20

alpha17 added the realtime speech-commit scheduler above the alpha16 SpeechRenderer/TTS layer. alpha18 added conservative explicit-boundary phrase commits. alpha19 added an optional punctuation-free semantic gate. alpha20 makes that semantic gate pluggable through `SemanticCommitAdvisor`; see `SEMANTIC-COMMIT-ADVISORS.md`.
It does **not** change MediaTextUnit identity, TranslationVariant identity, Corpus evidence, or
Practice data.

## Pipeline

```text
final MediaTextUnit
      ↓
TranslationVariant(target language chosen for speech)
      ↓
SpeechCommitScheduler
      ├─ short commit delay
      ├─ epoch / revision recheck
      ├─ active-unit recheck
      ├─ Fusion preferred-unit recheck
      ├─ bounded backlog / lag policy
      └─ irreversible SpeechCommitUnit
      ↓
media.speech.commit
      ↓
Web player / Chromium offscreen consumer
      ↓
server TTS or browser speechSynthesis
      ↓
sequential playback + original-audio routing
```

## Why sentence-level first

The current translation pipeline produces translations only for `final` MediaTextUnit objects.
Partial ASR exists for low-latency subtitles, but partial translation does not yet have a stable
revision contract. alpha17 therefore committed only finalized translations. alpha18 added `stable_phrase`: stable ASR clause prefixes are partially translated and must show target-language agreement across revisions before irreversible speech. alpha19 adds `semantic_phrase`, which additionally permits punctuation-free commits only after source look-ahead and stronger target-prefix survival. `final_translation` remains the conservative sentence-level policy.

No partial text is sent to TTS and later silently revised after the user has heard it.

## Irreversible commit gate

A queued speech candidate is checked again immediately before commit. It is discarded when:

- the MediaSession epoch changed (seek/reset/source discontinuity),
- the MediaTextUnit revision changed,
- the unit is no longer active,
- Fusion selected another member as the preferred evidence,
- the translated text changed,
- backlog age exceeds `max_lag_ms`.

This allows an early ASR observation to be superseded by a better subtitle observation during the
short commit-delay window without speaking both.

## Backlog policy

Configuration is session-scoped:

- `queue_max`: bounded pending commit queue,
- `overflow_policy`: `drop_oldest` or `drop_newest`,
- `max_lag_ms`: do not speak translations that have become too old,
- dropped items emit `media.speech.dropped`.

The client also keeps a small bounded playback queue. Playback acknowledgement is returned to the
backend as `started`, `ended`, `failed`, or `dropped` for diagnostics.

## Language freedom

Speech language is independent of subtitle language. The MediaSession must simply request all
LanguageViews needed by its outputs.

Examples:

```text
source: English
subtitle target: zh-Hans
speech target: ja
```

or:

```text
source: Japanese
subtitle target: ja / hidden-peek
speech target: zh-Hans
```

No Japanese-learning special branch exists.

## Original audio routing

The commit carries a presentation hint:

- `mix`: original audio stays at 100%,
- `duck`: original audio is attenuated while translated speech is playing,
- `mute`: original audio is muted only while translated speech is playing.

The built-in Web player routes programme audio through a dedicated `playbackGain`; the Chromium
offscreen capture routes programme audio through `originalGain`. The ASR capture tap remains before
that gain node, so ducking never reduces recognition input.

## Events

- `media.speech.commit`: irreversible translated-speech unit,
- `media.speech.dropped`: scheduler discarded a candidate,
- `media.speech.reset`: seek/reset/reconfiguration invalidated pending speech.

## API

```text
GET    /api/v1/interpretation/capabilities
GET    /api/v1/interpretation/sessions/{session_id}
PUT    /api/v1/interpretation/sessions/{session_id}
DELETE /api/v1/interpretation/sessions/{session_id}
POST   /api/v1/interpretation/sessions/{session_id}/ack
```

## Current implementation boundary

Already implemented: finalized sentence commit, reversible partial translation observations, explicit-clause stable phrase commit, experimental semantic phrase commit, final remainder/divergence handling, pluggable Semantic Commit Advisors, and non-audible Shadow Advisor evaluation.

Still not implemented after alpha22:

- token/chunk-level streaming TTS scheduling inside one committed phrase,
- speaker-preserving voice cloning,
- learned/parser Advisor shipped as an active production model,
- automatic latency policy adaptation learned from persistent replay data,
- persistent cross-session Shadow trajectory / replay benchmark corpus.

alpha18 is documented in `PHRASE-LEVEL-INTERPRETATION.md`; alpha19 in `SEMANTIC-SPEECH-COMMIT.md`; alpha20 in `SEMANTIC-COMMIT-ADVISORS.md`; alpha21 in `SEMANTIC-ADVISOR-SHADOW-EVALUATION.md`.

## alpha21: Advisor shadow plane

`semantic_phrase` sessions may now configure one or more shadow Advisors. Shadow Advisors cannot emit speech; they only generate bounded evaluation telemetry. The final translation validates or invalidates each shadow Advisor's first accepted prefix, enabling latency-vs-divergence comparison before promoting a new Advisor to active use.
