# Practice Library · current through alpha22

## Purpose

Practice Library turns transient media-language observations into durable training material without changing the evidence model.

A saved item is **not** "one sentence + one translation". It may originate from:

- ASR (`audio/asr`)
- native / sidecar subtitle tracks (`subtitle/subtitle_track`)
- browser DOM subtitles (`subtitle/dom_subtitle`)
- OCR (`visual/ocr`)
- VLM visual text (`visual/vlm`)
- an AssociationGroup containing several observations of the same semantic event

Fusion remains presentation-only. When an AssociationGroup is saved, every surviving evidence unit is snapshotted.

## Layer separation

```text
Media evidence
  MediaTextUnit / AssociationGroup
        |
        v
PracticeItem
  evidence snapshots
  source + time + space locator
  context before / after
        |
        v
Language Views
  source expression(s)
  translation expression(s)
        |
        v
Output Binding / Practice Recipe
  original audio
  text
  speech/TTS
  export
  future overlay
        |
        v
Practice Progress
  attempts / mode-specific scores / history
```

The four layers are intentionally independent:

1. **Media evidence** records what was observed.
2. **Language Views** record how that content can be expressed in different languages.
3. **Renderers** decide how a selected view is presented.
4. **Practice Progress** records what the learner did.

No layer owns a single global target language.

## Language Views and non-language-locked speech

Each PracticeItem can contain several source and translation views. Examples:

```text
English source
  -> Japanese view
  -> Simplified Chinese view
```

Renderer bindings can independently request:

```text
original_audio : $source : off
speech         : ja      : always
text           : zh-Hans : peek
text           : $source : peek
```

or:

```text
original_audio : $source : off
speech         : zh-Hans : always
text           : ja      : peek
text           : zh-Hans : off
```

Speech/TTS consumes the selected LanguageView and does **not** reuse a session-wide `target_language` as the TTS language. The same independence now also applies to the export renderer.

The current contract is exposed at:

```text
GET /api/v1/practice/render-contract
```

Implemented renderers are `text`, saved `original_audio`, `speech`, and `export`. `overlay` remains reserved.

## PracticeItem persistence

Default library:

```text
jp-dtt-webbridge/data/practice-library.json
```

Override with:

```text
JP_DTT_PRACTICE_LIBRARY_PATH
```

The JSON write is atomic. Practice data survives MediaSession cleanup and application restart.

A PracticeItem stores:

- source descriptor
- original unit IDs
- optional association ID and preferred unit ID
- complete evidence unit snapshots
- context-before and context-after snapshots
- Language Views
- temporal locator
- mapped media-time locator when timeline calibration is stable
- spatial locator for visual text
- durable assets
- tags / notes / metadata

## Audio materialization

Final ASR utterance PCM is retained temporarily in a bounded in-memory cache.

Default maximum:

```text
64 MiB
```

Configure with:

```text
JP_DTT_PRACTICE_AUDIO_CACHE_BYTES
```

When an ASR-derived PracticeItem is saved while its PCM is still cached, alpha8 materializes a 16 kHz mono PCM WAV under:

```text
practice-assets/
```

The cache is staging only. The WAV is the durable asset.

Subtitle/OCR/VLM items do not invent audio. They retain source/time/space references. Future media clipping can materialize source audio/video from those locators.

## Context and media rewind

PracticeItem keeps nearby MediaTextUnits as context. It also keeps the target temporal anchor.

For ASR, the original anchor is usually `capture`. If a stable `capture -> media` calibration exists when saving, alpha8 also stores `media_temporal`. The web Practice Workspace uses media time to pause and jump back to the original context.

This preserves the distinction:

```text
Practice target = semantic/media unit
not
Practice target = arbitrary "rewind ten seconds"
```

## API

```text
GET    /api/v1/practice/items
POST   /api/v1/practice/items
GET    /api/v1/practice/items/{practice_id}
PATCH  /api/v1/practice/items/{practice_id}
DELETE /api/v1/practice/items/{practice_id}
POST   /api/v1/practice/items/{practice_id}/attempts
GET    /api/v1/practice/items/{practice_id}/assets/{asset_id}
GET    /api/v1/practice/render-contract
```

Create from one unit:

```json
{
  "session_id": "...",
  "unit_id": "ocr-42",
  "context_before": 1,
  "context_after": 1
}
```

Create from an association:

```json
{
  "session_id": "...",
  "association_id": "assoc-..."
}
```

Saving an associated unit automatically expands to the whole group, preserving evidence.

## Practice Progress

Progress is stored separately from evidence. alpha8 records attempts by arbitrary mode names, for example:

- listening
- reverse_reconstruction
- dictation
- translation
- shadowing
- semantic_rephrase

The mode vocabulary remains intentionally open. Since alpha23, adaptive scheduling uses the same data without changing PracticeItem evidence.

## Current web experience

The built-in WebBridge player now provides:

- **保存当前练习**
- persistent Practice Workspace
- revealable Language Views
- saved ASR audio replay when available
- jump to original media context
- return to the pre-practice playback position
- delete / refresh

The Chromium extension also exposes **保存当前练习**. It saves the current AssociationGroup when one exists; otherwise it saves the current active MediaTextUnit.

## Current remaining Practice gaps

The following remain unimplemented after alpha24:

- pronunciation/phoneme/prosody scoring implementation beyond the alpha24 provider contract
- semantic-equivalence answer scoring beyond literal transcript agreement
- automatic persistent video clipping / visual image crop materialization
- OCR/VLM extractor itself (visual ingest contract already exists)
- bitmap subtitle OCR (PGS/DVD)

Speech/TTS, translated-speech realtime interpretation, voice routing/ducking, and the export renderer are already implemented and are no longer listed as future work.

## alpha10 · Practice is no longer the full media archive

Media-wide automatic capture now belongs to **Media Corpus** (`MEDIA-CORPUS.md`). Practice Library remains the intentionally smaller set of items the user chose to train. A historical CorpusRecord can be promoted into a PracticeItem at any time, carrying its media locator and adjacent context without moving learning progress back into the corpus fact layer.


## alpha23 · Adaptive review

PracticeProgress now persists SRS state (`due_at`, repetitions, interval, ease, lapses, streak). Missing translation LanguageViews may be regenerated lazily after the original MediaSession is gone. The review queue and per-item recommendation APIs select weak compatible Recipes without mutating PracticeItem evidence. See `PRACTICE-ADAPTIVE-REVIEW.md`.
