# Subtitle Text Pipeline · alpha3

## Design boundary

Subtitle text is not an ASR special case. It is an independent producer of `MediaTextUnit`.

```text
Sidecar SRT/VTT/ASS/SSA ----┐
                            ├-> /ingest/text -> MediaTextUnit -> Translation
HTML5 TextTrack/VTTCue ------┘
```

The same ingest contract is intended to accept later OCR/VLM text units with spatial anchors.

## Local sidecar flow

```text
User opens media file
User loads subtitle file
  -> browser parser
  -> timed cue list
  -> prefetch next ~15 s as active=false
  -> translate/cache
  -> cue reaches currentTime
  -> re-upsert same unit as active=true
  -> overlay sees original + already available translation
  -> cue leaves time range
  -> media.text.remove
```

Supported sidecar formats in alpha3:

- SRT
- WebVTT
- ASS
- SSA

ASS override tags are stripped for translation/display; `\\N` is normalized to a line break.

## Browser native TextTrack flow

The extension scans standard HTML5 `video` and `audio` elements. It reads tracks that the page already exposes in `hidden` or `showing` mode. It does not force disabled tracks on because doing so can change page behavior.

```text
HTMLMediaElement.textTracks
  -> TextTrack.cues (prefetch)
  -> TextTrack.activeCues (activation)
  -> extension message bus
  -> Offscreen Document
  -> /ingest/text
```

This deliberately does not claim support for custom DOM captions used by some streaming sites. Those require site/generic DOM adapters later.

## Generic text ingest contract

Representative payload:

```json
{
  "unit_id": "subtitle:track-1:42",
  "revision": 1,
  "stability": "final",
  "text": "明日は雨です。",
  "source_language": "ja",
  "language_mode": "single",
  "modality": "subtitle",
  "origin_kind": "subtitle_track",
  "temporal": {
    "domain": "media",
    "start_ms": 12500,
    "end_ms": 14800
  },
  "track_id": "track-1",
  "translate": true,
  "active": true
}
```

A future OCR unit can use the same endpoint with `modality=visual`, `origin_kind=ocr`, and `spatial={...}` once the visual pipeline is enabled.

## alpha4 DOM subtitle producer

alpha4 adds DOM-rendered caption extraction without changing the subtitle ingest contract:

```text
DOM -> Adapter Registry -> observation -> dom-subtitle-capture.js
    -> MediaTextUnit(modality=subtitle, origin_kind=dom_subtitle)
    -> /ingest/text
```

The built-in generic adapter is conservative and opt-in. Site-specific adapters can be registered later without changing MediaSession or TranslationWorker.

Native TextTrack and DOM captions intentionally remain separate sources until the future Fusion layer decides when they represent the same semantic event.
