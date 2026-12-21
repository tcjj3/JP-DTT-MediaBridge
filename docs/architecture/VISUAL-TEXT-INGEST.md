# Visual Text Ingest Boundary · alpha4

alpha4 opens the visual-text pipeline as a real ingest/render boundary without pretending that an OCR/VLM extractor already exists.

## What is implemented

A MediaSession may now be created with:

```json
{
  "pipelines": {
    "audio_speech": false,
    "subtitle_tracks": false,
    "visual_text": true
  }
}
```

The generic text endpoint accepts visual units:

```json
{
  "unit_id": "ocr-42",
  "revision": 1,
  "stability": "final",
  "text": "東京駅",
  "source_language": "ja",
  "modality": "visual",
  "origin_kind": "ocr",
  "spatial": {
    "coordinate_space": "viewport_normalized",
    "x": 0.72,
    "y": 0.08,
    "width": 0.18,
    "height": 0.07
  },
  "translate": true,
  "active": true
}
```

The unit enters the same `MediaTextUnit -> Translation` path as ASR and subtitle text.

The browser overlay now recognizes `modality=visual` with `viewport_normalized` spatial anchors and renders those units near their source region instead of forcing them into the dialogue-caption panel.

## What is NOT implemented

alpha4 does not yet contain:

- frame capture scheduling
- OCR model execution
- VLM model execution
- temporal stabilization across consecutive frames
- region tracking
- duplicate suppression across OCR/DOM/native subtitle sources
- semantic association/fusion

Those belong in a future VisualTextExtractor/Fusion layer. The important alpha4 change is that such extractors now have a real, tested destination contract.
