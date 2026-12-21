# Timeline Calibration · alpha6

## Why this layer exists

MediaBridge now has multiple clock domains:

- `capture`: PCM/ASR time measured from samples actually accepted by the current MediaSession
- `media`: player time such as `HTMLMediaElement.currentTime` or subtitle cue time
- `wall`: observation time / external clock reference
- future domains may use open clock-domain names rather than requiring a schema rewrite

Before alpha6, near-equivalent ASR and subtitle observations could only use timing when both happened to share the same domain. Exact text could still associate across domains, but weaker textual matches had no temporal evidence.

## Generic calibration model

`POST /api/v1/media/sessions/{session_id}/timeline/samples`

Example:

```json
{
  "source_domain": "capture",
  "source_ms": 2312.0,
  "target_domain": "media",
  "target_ms": 372541.0,
  "observed_wall_ms": 1794436800123,
  "playback_rate": 1.0,
  "discontinuity_hint": false,
  "metadata": {
    "extractor": "browser_timeline_probe"
  }
}
```

The backend maintains a segmented affine calibration:

```text
target_ms ~= scale * source_ms + offset_ms
```

A calibration becomes stable only after enough span and sufficiently low median residual error. A seek, media-source switch, playback-rate boundary, backward clock jump, or large unexplained residual starts a fresh segment rather than warping the old mapping.

## Evidence-preserving Association/Fusion

The Association engine may map one unit's temporal anchor into the other unit's clock domain before calculating overlap. This means:

```text
ASR capture  2.0s..3.5s
calibration  capture + 10.0s = media
subtitle     12.0s..13.5s
```

can contribute strong temporal evidence even though the raw domains differ.

Calibration does not merge units. It only improves Association evidence; alpha5's preserve-evidence policy is unchanged.

## Browser extension clock probe

`timeline-probe.js` samples the primary playing HTML media element about twice per second. It reports media time, wall time, playback rate, and discontinuity hints.

The offscreen capture process derives the capture clock from PCM samples actually sent into the current backend MediaSession. If the backend explicitly rejects audio because of backpressure, `dropped_bytes` are subtracted from that clock.

The extension never treats `performance.now()` as the ASR clock.

## Built-in web player

The local/N24 web player performs the same calibration directly:

- PCM samples sent to the backend define capture time
- `video.currentTime` defines media time
- seeking resets the language timeline and calibration
- playback-rate changes force a fresh calibration segment

## Current boundary

Implemented:

- generic clock-domain sample API
- capture <-> media affine calibration
- segment/discontinuity handling
- forward and inverse temporal-anchor mapping
- automatic reassociation of recent unassociated units when calibration becomes stable
- browser-tab timeline probe
- local web-player timeline probe
- calibration snapshots/status/events

Not yet implemented:

- external player IPC clocks (mpv/VLC/etc.)
- OCR frame PTS calibration
- multi-source clock graph/path finding beyond a direct/inverse pair
- persisted calibration across MediaSession replacement
