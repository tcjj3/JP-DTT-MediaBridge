# JP-DTT MediaBridge · Current Status · v0.2.0-alpha24

This file is the human-readable current capability ledger. Historical `README-v0.2.0-alphaN.md` files remain immutable historical snapshots; they are not the source of truth for the current release.

Machine-readable current state:

```text
GET /api/v1/system/capabilities
```

The ledger deliberately separates two axes:

- **implementation**: `implemented` / `experimental` / `reserved`
- **validation**: whether the path has automated/smoke coverage, depends on an external provider, or still requires real device/browser/model testing

A feature can therefore be implemented while still honestly marked `needs_real_environment`.

## Implemented and internally validated

- Local media source and generic MediaSession
- Audio ASR contract and translation routing
- Native/sidecar subtitle text ingest
- MediaTextUnit evidence model
- Association/Fusion with anti-drift rules
- Timeline Calibration
- SQLite Media Corpus, FTS/search analyzer, semantic provider interface
- Expression graph, Phrase Mining, Phrase Semantic Graph
- Corpus `selected` manual promotion (alpha22)
- Practice Library / Runner
- Lazy Practice LanguageView enrichment
- Durable SRS / adaptive Recipe recommendation / review queue
- Learner-audio Practice assessment pipeline: microphone PCM contract, answer ASR, durable learner WAV/assessment journal, pluggable scoring provider
- Text, original-audio, speech and export renderers
- TTS server-provider contract and cache
- final / stable-phrase / semantic-phrase realtime interpretation policies
- Pluggable Semantic Commit Advisors
- Shadow Advisor evaluation and current-session report

## Implemented but requiring real-environment validation

These are **not** considered fully validated until the user runs the corresponding real environment later:

1. **Practice learner microphone capture (alpha24)**
   - Web Audio `getUserMedia` capture and raw PCM upload are implemented
   - backend ASR/scoring/persistence are automated
   - real Chromium permission/device/downsampling and audible learner-WAV replay must now be tested by the user

2. **Chromium tab capture / overlay / browser speechSynthesis**
   - implementation exists
   - static and backend tests pass
   - real browser audio device, tab capture, page behavior and audible TTS must be tested on the user's Chromium installation

3. **Chromium DOM subtitle adapters**
   - adapter framework exists
   - real target websites may have unusual DOM/Shadow DOM/canvas subtitle behavior

4. **mpv external-player adapter**
   - JSON IPC protocol exercised with compatible fake IPC plus real FFmpeg
   - Windows named-pipe and real mpv integration remain real-environment validation work

5. **Configured semantic embedding / TTS providers**
   - provider adapters are implemented
   - quality, latency, GPU/CPU memory and concrete model compatibility depend on the actual selected model/server

6. **Windows shared-VRAM llama-server transport (alpha24-r4)**
   - routed bind/connect/auth behavior is implemented and regression-tested
   - r4 removes the legacy forced full-GPU offload and enables llama.cpp auto-fit/headroom policy
   - the target RTX/Whisper/Qwen3 machine must still verify that the managed server reaches `/health`, survives warmup, and handles repeated translation requests before microphone validation resumes

When the project reaches one of these validation gates, development should stop there and provide a reproducible test procedure instead of pretending the external path has been verified.

## Reserved / not yet filled

The current completion roadmap still contains:

- Pronunciation/phoneme/prosody scorer implementation (the alpha24 scorer contract exists; default automatic score is transcript agreement only)
- Visual frame capture -> OCR/VLM extraction -> temporal region tracking
- PGS/DVD bitmap subtitle OCR
- persistent visual crops / video clips for Practice
- mpv scene auto-reopen / visual extraction / remaining clock integration
- system audio adapters (WASAPI / CoreAudio / PipeWire)
- generic VLC/FFmpeg external-player adapters
- persistent Shadow trace + replay benchmark corpus
- parser / learned Semantic Commit Advisors
- ANN/HNSW scale-up for very large semantic indexes
- dictionary-grade Japanese morphology/readings

## alpha22 completion items (retained)

### Corpus selected mode

```text
index_mode=selected
      ↓
no automatic Corpus persistence
      ↓
user chooses current final unit / AssociationGroup
      ↓
POST /api/v1/corpus/promote
      ↓
retention=library
```

Promotion does not change the running MediaSession's indexing mode.

### Practice export renderer

```text
LanguageView
    ↓
OutputBinding(renderer=export)
    ↓
TXT or JSON download
```

Endpoint:

```text
GET /api/v1/practice/items/{practice_id}/export?language=<code>&format=txt|json
```

## Next completion phases

Recommended order after alpha24 real-microphone validation:

1. Visual input completion: frame capture, OCR/VLM providers, temporal tracking, bitmap subtitles.
2. External-source completion: mpv reopen and system-audio adapters; stop at real-machine validation gates and request user testing.
3. Advisor research persistence/replay.
4. Broadcast/provider backlog.
5. Large-scale/production indexes and analyzers.


## alpha23 practice completion

Implemented and automated:
- lazy missing Practice LanguageView enrichment through the existing Translator
- durable SRS schedule state on PracticeProgress
- adaptive Recipe recommendation from per-mode performance
- review queue prioritizing due reviews and new items

Still later:
- pronunciation/phoneme/prosody scorer implementation beyond transcript agreement
- visual crop assets
- model-based adaptive learner policy


## alpha24 Practice learner assessment

Implemented in code and automated backend tests:
- raw mono 16 kHz learner PCM upload
- durable learner WAV assets and bounded assessment journal
- configured ASR reuse for learner answers
- pluggable AnswerScoringProvider contract
- deterministic transcript-agreement scorer
- automatic SRS completion with manual override

Validation gate reached:
- real browser microphone permission/capture/downsampling is now the next required user test before this capability can move from `needs_real_environment`.
