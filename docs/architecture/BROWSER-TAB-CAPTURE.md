# Browser Tab Capture + Native Subtitle Text design

## Source boundary

The extension treats the browser tab as a media source boundary. It does not need to know whether the site uses HLS, DASH, MSE, WebRTC or another playback implementation.

alpha3 exposes two independent extractor paths from that source:

```text
Browser tab
  |-- audio -> tabCapture -> AudioWorklet -> PCM -> AudioSpeechPipeline
  `-- HTML5 TextTrack -> VTTCue -> SubtitleTextPipeline
```

## Components

```text
popup.html / popup.js
  - backend URL
  - source / target language
  - independent Audio speech / Native subtitle switches
  - original / translation visibility
  - start / stop / peek controls

service-worker.js
  - user-gesture orchestration
  - optional tabCapture stream ID (audio path only)
  - offscreen lifecycle
  - overlay + native subtitle extractor injection/reinjection
  - shortcut and subtitle message routing

offscreen.html / offscreen.js
  - optionally consumes the tab MediaStream
  - preserves audible playback when audio capture is enabled
  - owns backend MediaSession and event WebSocket
  - forwards native subtitle MediaTextUnits to /ingest/text

pcm-worklet.js
  - continuous resampling to 16 kHz mono PCM16
  - 512-sample output frames

subtitle-capture.js
  - scans standard HTMLMediaElement.textTracks
  - reads activeCues without changing track.mode
  - pre-ingests upcoming cues where track.cues is available
  - emits subtitle MediaTextUnits through the extension message bus

content-overlay.js
  - Shadow DOM page overlay
  - consumes generic MediaTextUnit events
  - ignores inactive prefetched units
  - handles media.text.remove
  - paired translation presentation
  - independent visibility states
```

## What native subtitle capture does not claim

Some streaming sites render subtitles through private JavaScript/DOM/canvas implementations and expose no usable standard TextTrack. alpha3 does not guess site-specific CSS selectors.

Those can be added later as separate DOM subtitle adapters:

```text
Site/private DOM subtitle adapter
  -> MediaTextUnit(modality=subtitle)
```

## Future visual expansion

Captured video frames/page regions remain a separate path:

```text
Video frames / page regions
  -> VisualTextPipeline
  -> OCR/VLM
  -> MediaTextUnit(modality=visual, spatial=bbox)
```

The audio, subtitle and visual paths converge at MediaTextUnit / Association / Translation rather than being implemented as special cases inside ASR.

## alpha4: DOM-rendered captions

The extension now has two text extractors in addition to audio capture:

```text
Native HTML5 TextTrack -> subtitle-capture.js
Private/custom DOM UI -> DOM Subtitle Adapter Registry -> dom-subtitle-capture.js
```

Both produce generic extractor text messages. Neither extractor calls the backend directly.

DOM capture is an independent opt-in setting. The built-in generic adapter uses media-overlap geometry and subtitle semantics rather than named-site selectors. Precision site adapters can be registered later when needed.

## alpha10 · Media Corpus index mode

The popup now exposes a corpus policy for the captured tab:

- `session`: searchable only while the capture session exists; transient rows are purged on stop/startup.
- `library`: keep the tab's final ASR/subtitle/DOM observations in the durable Media Corpus.
- `off`: do not index.

When durable indexing is enabled, the page URL is used as the browser-tab source identity and stored in source metadata, so repeated captures of the same URL can contribute to the same per-media corpus.

## alpha17 realtime translated speech

The Chromium offscreen capture now routes captured programme audio through an `originalGain` node
before the destination while the ASR worklet stays connected directly to the source. When realtime
interpretation is enabled, `media.speech.commit` events are played sequentially using configured
server TTS when available, falling back to offscreen `speechSynthesis`. During translated speech the
original tab audio can be mixed, ducked, or muted without changing ASR input level.
