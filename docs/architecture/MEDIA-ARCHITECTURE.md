# Media Translation Architecture

## Design rule

Do not define the product by the first implemented modality.

Audio speech is the first pipeline, not the system identity.

## Core data flow

```text
                         MediaSource
                             |
          +------------------+------------------+
          |                  |                  |
        Audio            Subtitle             Video
          |                  |                  |
     Speech/ASR           Parser           OCR / VLM
          |                  |                  |
          +------------------+------------------+
                             |
                        MediaTextUnit
                             |
                    Association / Fusion
                             |
                      Language Routing
                             |
                         Translation
                             |
                         MediaTextBus
                 +-----------+-----------+
                 |           |           |
              Overlay       Study       Export
```

## MediaTextUnit

A `MediaTextUnit` represents translatable linguistic content extracted from any media modality.

Important dimensions:

- `modality`: audio / subtitle / visual / text
- `origin_kind`: asr / subtitle_track / ocr / vlm / manual
- `temporal`: media/capture/wall clock anchor
- `spatial`: optional bounding box for visual text
- `track_id`: optional subtitle/audio/text track identity
- `translations`: zero or more target-language variants
- `revision`: supports partial/final and replacement semantics

## Why translations are a map

A single text unit may eventually expose several targets simultaneously:

```text
Japanese source
  -> Simplified Chinese
  -> English
  -> Korean
```

The legacy `translated_text` field remains only as the primary-target compatibility representation.

## Source capability model

Media sources advertise capability rather than imply pipeline behavior:

```json
{
  "audio": true,
  "video": true,
  "subtitle_tracks": true,
  "timeline": true
}
```

A capability means the source can potentially provide that modality. It does not mean the corresponding pipeline is implemented or enabled.

## Current alpha boundary

Implemented:

```text
MediaSource -> Audio -> ASR -> MediaTextUnit -> Translation -> Caption Overlay
```

Reserved:

```text
MediaSource -> Subtitle Tracks -> Parser -> MediaTextUnit
MediaSource -> Video Frames -> OCR/VLM -> MediaTextUnit
MediaTextUnit[] -> Association/Fusion
```

## alpha2 source adapter boundary

Source adapters are now registered separately from recognition pipelines:

```text
LocalMediaSource ----\
BrowserTabSource -----+--> audio ingest --> AudioSpeechPipeline
ProviderAdapter ------/
SystemAudioSource ---- reserved
```

`GET /api/v1/media/source-types` exposes the built-in registry. Source capability
keys remain open-ended; a future capability does not require changing
`MediaSourceDescriptor`.

The Chromium adapter is intentionally split into capture and presentation pieces.
It feeds the same backend audio-ingest protocol as local media. Browser-specific
capture logic is therefore not allowed to leak into ASR or translation code.

## alpha3: second producer family (Subtitle Text)

alpha3 moves translation scheduling from `CaptionCue` to generic `MediaTextUnit` jobs. `CaptionCue` is retained for legacy audio-caption compatibility only.

```text
AudioSpeechPipeline ----------------------┐
                                         v
SidecarSubtitleExtractor -----------> MediaTextUnit -> TranslationWorker -> MediaTextBus
                                         ^
HTML5TextTrackExtractor -----------------┘

Future:
VisualTextExtractor(OCR/VLM) ------------┘
```

A MediaSession may run with `audio_speech=false` and `subtitle_tracks=true`; Whisper is not a prerequisite for such a session.

`active_units` is plural in the media snapshot because future visual text can have multiple simultaneous regions. Removal changes active state without discarding cached translations, allowing seek/replay to reuse work.

## alpha4: DOM adapters and a real Visual Text boundary

alpha4 adds a fourth producer family without teaching the backend about websites:

```text
HTML5 TextTrack ---------------------┐
Sidecar subtitles -------------------┤
DOM Adapter Registry -> observation -┼-> MediaTextUnit
ASR ---------------------------------┤
External OCR/VLM text + bbox --------┘
```

The DOM Adapter Registry lives entirely in the Chromium extractor layer. Adapters emit observations; the backend only receives generic `MediaTextUnit` data.

The `visual_text` MediaSession pipeline is now a real ingest path. It can accept visual units and route them through translation even when ASR and subtitle pipelines are disabled. The actual OCR/VLM extractor remains intentionally separate.

Spatial visual units with `coordinate_space=viewport_normalized` can be rendered by the browser overlay near their source region. This keeps spatial presentation separate from extraction and translation.

Cross-source fusion is still deferred. Native captions, DOM captions, ASR, and OCR retain distinct origin identities so later association policy can use source authority, timing, geometry and text similarity explicitly.

## alpha5: conservative Association / Fusion

alpha5 activates the previously reserved Association / Fusion boundary.

```text
ASR -------------------------\
Native/sidecar subtitle ------+--> MediaTextUnit[] --> Association Engine
DOM subtitle ----------------/                            |
                                                         +--> raw evidence retained
                                                         +--> preferred_unit_id
                                                               |
                                                               v
                                                           Presenter

Visual OCR/VLM ------------------------------> MediaTextUnit (not auto-fused with dialogue)
```

The first policy is intentionally evidence-preserving. Association groups describe likely equivalence but do not replace, rewrite or delete source units.

Source preference affects presentation only. Current dialogue preference is native/sidecar subtitle > DOM subtitle > ASR, with active units ranked ahead of prefetched/inactive observations.

Exact duplicates may reuse an existing translation. Near-equivalent text never copies another unit's translation.

Association groups are emitted through `media.association.upsert` and serialized in `media.snapshot`. Both current presenters use the preference hint to suppress duplicate dialogue while keeping the raw units available in memory.

Visual OCR/VLM text remains independent by default. Cross-modal equality requires stronger future evidence than matching strings.

## alpha6: clock-domain calibration

alpha6 inserts an explicit timeline-calibration layer between media producers and Association/Fusion.

```text
PCM accepted by MediaSession ----> capture clock ----\
                                                   +--> TimelineCalibration --> temporal mapping
HTML media currentTime -----------> media clock -----/                         |
                                                                               v
ASR MediaTextUnit (capture) --------------------------------------------> Association
Subtitle MediaTextUnit (media) ------------------------------------------> Association
```

Clock domains are no longer a closed enum. The current implementation calibrates `capture <-> media`, while the model permits future external/player/frame clocks.

Calibration is segmented rather than global. Seek/source/rate discontinuities create a new segment so historical offsets cannot contaminate a new playback position.

Association remains evidence-preserving: calibrated time improves the score but never rewrites the original temporal anchor or deletes source units.

See `TIMELINE-CALIBRATION.md` for the API and clock semantics.


## alpha7: external player adapter boundary (mpv)

alpha7 proves that the MediaSource boundary is not tied to a browser or the built-in web player.

```text
mpv JSON IPC ----------------------------\
  | playback-time / pause / speed         \
  | text subtitle properties               +--> mpv adapter --> MediaSession
  | selected track metadata               /
FFmpeg companion PCM --------------------/
                                              |
                                              v
                                      MediaTextUnit / ASR
                                              |
                                      Association/Fusion
                                              |
                                        Translation
                                              |
                                              v
                                        mpv OSD overlay
```

The adapter is intentionally outside the core. mpv-specific concepts never enter ASR or Translation. It emits only existing generic contracts:

- audio: 16 kHz mono PCM16
- subtitle text: `MediaTextUnit(modality=subtitle, origin_kind=subtitle_track)`
- timing: `capture <-> media` samples
- presentation: consumes MediaBus events and Association preference

`mpv` is now registered as a source type with open capabilities including `remote_control`. Future VLC or other player adapters can implement the same boundary without adding player-specific fields to `MediaTextUnit`.

Text subtitles are extracted through mpv's subtitle properties. Bitmap subtitles remain outside this path and belong to the VisualText/OCR family.

For audio analysis, alpha7 uses a silent FFmpeg companion decoder rather than claiming access to mpv's internal decoded-audio buffers. This keeps the current adapter implementable with public stable interfaces while preserving the option to replace the tap later.

See `MPV-ADAPTER.md`.

---

## alpha8 · Practice Library and Output Decoupling

alpha8 adds a durable learning branch beside realtime presentation:

```text
MediaTextUnit / AssociationGroup
          |
          +---- realtime Presentation
          |
          `---- Practice Library
                   |
                   +-- Evidence snapshots
                   +-- Context
                   +-- Media/spatial locator
                   +-- Language Views
                   +-- Durable assets
                   `-- separate Practice Progress
```

Practice is intentionally downstream of evidence and Fusion. It can preserve audio ASR, subtitle-track, DOM-subtitle, OCR and VLM observations. Association saving keeps all member evidence even when realtime presentation suppresses non-preferred members.

Language Views are also decoupled from renderers. A future SpeechRenderer requests a language view exactly like TextRenderer does; speech output therefore does not inherit a single session-wide target language.

See `PRACTICE-LIBRARY.md` for the alpha8 contract and implementation boundary.

## v0.2.0-alpha10 · Media Corpus Layer

```text
Media Sources
     │
     ▼
MediaTextUnit / AssociationGroup
     │
     ├──────────────► Media Corpus (facts, per-media, searchable)
     │                      │
     │                      ├─ browse by video
     │                      ├─ cross-video search
     │                      ├─ jump to media context
     │                      └─ promote to PracticeItem
     │
     └──────────────► realtime Presentation

Media Corpus ──► Practice Library ──► Practice Runner
```

Corpus is not learning progress. Practice is not the authoritative history of what appeared in media. This separation allows complete per-video indexing without flooding the practice queue.

## alpha13: Expression / Concept Graph

The persistent learning/retrieval path now continues beyond semantic search:

```text
Media Corpus
    |
    +--> precision / morphology / reading search
    +--> semantic embedding search
    |
    v
Source LanguageViews
    |
    v
ExpressionNode
    |
    +--> semantic-neighbor Edge
    |
    v
Conservative ConceptCluster
    |
    +--> exact CorpusRecord evidence
    +--> real-media context navigation
    +--> Practice Library / Runner
```

This graph is deliberately downstream of Corpus evidence. It never mutates MediaTextUnit or
Association/Fusion identity. Cluster membership uses complete-link thresholding to prevent
transitive semantic drift.

## alpha14: Phrase / Construction Mining

alpha14 adds a learning/index layer between durable Corpus source LanguageViews and higher-level
practice/graph navigation:

```text
source LanguageView
   ├─ repeated-fragment extractor
   └─ language construction extractor(s)
             ↓
          PhraseNode
             ↓
  occurrence evidence / real scene
             ↓
     Practice / Corpus navigation
```

PhraseNode never replaces or edits the source LanguageView. Multiple extractors may support the
same physical occurrence; their provenance is merged while the occurrence is counted once.
The default repeated miner is bounded and explicitly reports truncation. Extractors are pluggable
so dictionary-grade tokenizers can be added later without changing Media Corpus contracts.


## alpha15: Phrase Semantic Graph

alpha15 adds a graph above alpha14 PhraseNode objects. PhraseNode identity/evidence is preserved; semantic edges and conservative complete-link clusters are navigation/learning metadata only. Phrase embeddings use a dedicated persistent cache and graph staleness follows both Corpus changes and Phrase Index rebuilds.

## alpha16: SpeechRenderer / TTS Provider

alpha16 adds a new output path without changing evidence or learning identity:

```text
Media / Corpus / Practice evidence
            ↓
       LanguageView
            ↓
       OutputBinding
            ↓
   Text | OriginalAudio | Speech
                         ↓
                 SpeechRenderer
                 ├─ server TTS provider
                 └─ browser speechSynthesis fallback
```

Speech language is selected per binding. It is not inherited from a global translation target. Realtime simultaneous interpretation remains a later scheduling layer above the same SpeechRenderer.

## alpha17: Realtime Interpretation / Speech Commit

alpha17 adds a scheduling layer above TranslationVariant and SpeechRenderer:

```text
final TranslationVariant
        ↓
SpeechCommitScheduler
        ↓
irreversible media.speech.commit
        ↓
client TTS playback queue
        ↓
original audio mix / duck / mute
```

The scheduler rechecks epoch, MediaTextUnit revision, active state and Fusion preferred-unit identity
immediately before commit. Timeline reset invalidates queued speech. Speech target language remains
an independent output choice. Later releases extend the same scheduler with stable-phrase and
semantic-phrase commit policies without weakening the final-translation fallback.


## alpha18–alpha21: Low-latency commit, Advisors, and Shadow Evaluation

```text
stable ASR observations
      ↓
partial translation revisions
      ↓
final_translation | stable_phrase | semantic_phrase
      ↓
SemanticCommitAdvisor (semantic mode)
      ↓
Scheduler policy firewall
      ↓
irreversible SpeechCommit
```

- alpha18 adds explicit-clause `stable_phrase` commits with target-prefix agreement and final remainder/divergence handling.
- alpha19 adds experimental punctuation-free `semantic_phrase` using source look-ahead and revision stability.
- alpha20 makes the semantic decision layer pluggable; Advisors can judge observed evidence but cannot invent translation text or bypass Scheduler validation.
- alpha21 adds non-audible Shadow Advisors. Their first acceptable prefix is scored retrospectively against final translation for `validated` / `would_diverge` and latency lead.

## alpha22: Completion / Debt Sweep

alpha22 does not introduce a new semantic layer. It closes previously reserved contracts:

- `corpus_index_mode=selected` now has explicit manual promotion into durable Corpus storage.
- Practice `export` is a real renderer over arbitrary LanguageViews (TXT/JSON).
- `GET /api/v1/system/capabilities` and `CURRENT-STATUS.md` become the authoritative current-version capability ledger.
- implementation status and real-environment validation status are tracked separately.

This makes it possible to continue filling internal implementation gaps while stopping explicitly at the point where real browser/device/model validation is required.
