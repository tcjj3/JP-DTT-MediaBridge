# Practice Learner Audio / Answer Assessment · alpha24

Alpha24 adds a learner-answer capture and assessment path without changing the original media evidence model.

## Data flow

```text
PracticeRun
  -> browser microphone (real-environment path)
  -> mono 16 kHz PCM s16le
  -> POST /api/v1/practice/runs/{run_id}/learner-audio
  -> configured ASR engine
  -> learner transcript
  -> selected answer LanguageView
  -> AnswerScoringProvider
  -> durable Practice assessment + learner WAV
  -> optional PracticeRun completion / SRS update
```

Learner recordings are **attempt data**, not source-media evidence. They are stored separately under `practice-learner-assets/` and are deleted when the owning PracticeItem is deleted. The durable assessment journal is bounded to the newest 100 assessments per PracticeItem.

## Default scoring provider

`builtin-transcript-similarity-v1` compares the ASR transcript against the answer LanguageView after conservative normalization. It reports `transcript_accuracy` and deliberately leaves `pronunciation`, `prosody` and `semantic_equivalence` unset.

This score must not be described as pronunciation quality. ASR transcript agreement cannot establish accent, phoneme realization, stress, pitch or prosody quality, and paraphrases can score poorly even when semantically acceptable.

## Provider contract

`app/practice/assessment.py` defines:

- `AnswerScoringContext`
- `AnswerScoreResult`
- `AnswerScoringProvider`
- `PracticeAssessmentService.register_scorer(...)`

A future pronunciation, phoneme or semantic-answer model can register another scorer without changing microphone capture, ASR, PracticeRunner or SRS.

## APIs

```text
GET  /api/v1/practice/assessment/capabilities
POST /api/v1/practice/runs/{run_id}/learner-audio
GET  /api/v1/practice/items/{practice_id}/assessments
GET  /api/v1/practice/assessments/{assessment_id}/audio
POST /api/v1/practice/runs/{run_id}/complete
```

The learner-audio upload contract in alpha24 is intentionally narrow:

```text
format      pcm_s16le
sample_rate 16000
channels    1
```

This avoids introducing a browser-codec/transcoding dependency into the Practice contract. The Web UI captures microphone samples with Web Audio, downsamples them to 16 kHz PCM, and uploads the raw samples.

## Completion behavior

A completed assessment can supply `score`, `outcome` and `response_text` to the existing Practice completion path. This means automatic transcript-agreement scoring can update the alpha23 SRS schedule. Manual score/outcome values still override the automatic values and the assessment metadata remains attached for audit.

An assessment is bound to one `run_id`; it cannot be reused to complete a different PracticeRun.

## Validation boundary

Automated tests cover PCM validation, ASR service integration using deterministic Fake ASR, scorer replacement, durable WAV/assessment persistence, automatic SRS completion, manual override, cross-run rejection, and UI/API contracts.

The following still requires real-environment validation:

- Chromium microphone permission flow
- actual microphone device capture
- Web Audio sample-rate/downsampling behavior on the user's browser/device
- real configured ASR model output on learner speech
- audible replay of the persisted learner WAV

Do not mark `practice.learner_audio` fully validated until that test is performed.
