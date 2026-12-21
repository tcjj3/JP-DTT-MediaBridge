# DOM Subtitle Adapter Framework · alpha4

## Why this exists

Many sites render captions as ordinary DOM instead of exposing a standard HTML5 `TextTrack`. MediaBridge must support that without turning the core into a list of website-specific hacks.

alpha4 therefore splits DOM subtitle support into two layers:

```text
Page DOM
  -> Adapter Registry
  -> subtitle observations
  -> DOM Subtitle Capture
  -> MediaTextUnit(modality=subtitle, origin_kind=dom_subtitle)
  -> generic extension message bus
  -> /ingest/text
```

The backend never sees CSS selectors or website details.

## Generic adapter

`browser-extension/dom-subtitle-adapters.js` registers `generic_dom_caption`.

It is deliberately conservative. Candidates are scored using signals such as:

- caption/subtitle/timed-text semantics in id/class/data/ARIA attributes
- visible geometry
- overlap with a visible video/audio region
- position in the lower part of the media region
- overlay-like CSS positioning
- reasonable text length

Generic `aria-live` regions are not accepted merely because they are live regions; without media overlap they need a much stronger subtitle semantic score. This reduces accidental capture of chat messages, notifications and unrelated page text.

The generic adapter is intentionally host-agnostic. No `youtube.com`, `netflix.com`, or other site names/selectors are embedded in it.

## Adapter API

A future site adapter can register itself in the isolated extension world:

```javascript
MediaBridgeDomSubtitleAdapters.register({
  id: "example_site",
  matches(location) {
    return location.hostname === "video.example";
  },
  collect(documentRoot) {
    return [
      {
        key: "player-main-caption",
        text: "...",
        language: "ja",
        mediaTimeMs: 123400,
        rect: {
          x: 100,
          y: 700,
          width: 900,
          height: 80,
          viewportWidth: innerWidth,
          viewportHeight: innerHeight
        },
        metadata: { /* adapter-private diagnostics */ }
      }
    ];
  }
});
```

Adapters produce observations only. They must not call MediaBridge HTTP APIs directly.

## Capture lifecycle

`dom-subtitle-capture.js` converts observations into `MediaTextUnit` objects.

- `MutationObserver` schedules low-latency rescans when caption DOM changes.
- A 750 ms periodic scan is retained as a fallback for sites that mutate state without useful DOM mutation signals.
- Active observations are keyed independently of their text.
- Text changes remove the previous active unit and activate a new unit.
- Disappearing observations emit `media.text.remove` through the extension transport.
- Spatial information is normalized to viewport coordinates and retained even though the unit is a subtitle modality.

DOM capture is opt-in in alpha4 because generic DOM heuristics can never be as deterministic as a native TextTrack or an explicit site adapter.

## Native vs DOM captions

Native TextTrack and DOM subtitle extraction remain independent sources. alpha4 does not silently fuse them.

This is intentional: identical-looking captions can have different authority or transformations. Cross-source association/fusion is a later layer where policy can be explicit instead of being hidden in an extractor.
