# JP-DTT MediaBridge Chromium Extension (alpha6)

The Manifest V3 extension can feed three independent producers from the active tab into MediaBridge:

1. tab audio -> AudioWorklet -> 16 kHz PCM -> Audio/ASR pipeline
2. standard HTML5 TextTrack/VTTCue -> Subtitle Text pipeline
3. DOM-rendered captions -> Adapter Registry -> Subtitle Text pipeline

The popup controls these independently. DOM caption capture is opt-in because generic DOM heuristics are less deterministic than native TextTrack data.

alpha6 also injects `timeline-probe.js`. When audio/ASR is enabled, it periodically correlates the primary HTML media clock with the PCM capture clock so cross-clock Association can use timing evidence.

## Install

1. Start MediaBridge (default `http://127.0.0.1:5220`).
2. Open `chrome://extensions/`, enable Developer mode.
3. Load this `browser-extension/` directory as an unpacked extension.
4. Open a media tab.
5. Choose source/target languages and enable one or more producers.
6. Press `捕获当前标签页`.

When Audio speech is disabled, the extension does not request a tab audio MediaStream.

## Native subtitle behavior

`subtitle-capture.js` reads standard `video`/`audio` `textTracks`.

- active cues become visible MediaTextUnits
- future cues can be pre-ingested about 15 seconds ahead
- track mode is not modified
- the extractor stays transport-agnostic

## DOM subtitle behavior

`dom-subtitle-adapters.js` contains an open registry. The built-in `generic_dom_caption` adapter uses conservative semantic and geometric scoring rather than named-site CSS selectors.

`dom-subtitle-capture.js` watches the page with `MutationObserver` plus a fallback timer, converts active observations into `origin_kind=dom_subtitle`, and emits them through the same generic extractor text bus.

See `../DOM-SUBTITLE-ADAPTERS.md` for the adapter contract.

## Overlay

The Shadow DOM overlay consumes generic media events. Dialogue/subtitle units use the bottom panel. External visual units with `viewport_normalized` spatial anchors are rendered near their source region.

Original and translation layers independently support always / peek / off.

## Privacy / permissions

Capture begins only after an explicit extension action. Backend host permission is requested at runtime for the configured MediaBridge origin rather than being granted globally at install time.


## Timeline calibration

The content probe reports `HTMLMediaElement.currentTime`; the offscreen document derives capture time from PCM samples actually sent to the current MediaSession. Seek/source/playback-rate discontinuities start a new calibration segment. See `../TIMELINE-CALIBRATION.md`.

## alpha8 Practice Library

The popup now includes **保存当前练习**. While capture is running, the offscreen
session tracks the latest active MediaTextUnit and AssociationGroup. Saving sends
that evidence to `/api/v1/practice/items`; if a Fusion group exists, all member
evidence is preserved instead of only the displayed preferred unit.

## alpha17 realtime interpretation

The popup adds independent translated-speech controls. The offscreen document requests the speech
language as an additional MediaSession target, configures `/api/v1/interpretation`, consumes
`media.speech.commit` events, and plays translated speech sequentially. Programme audio is routed
through `originalGain`, allowing mix / duck / mute while the ASR worklet remains connected directly
to the captured source.


## alpha18 phrase-level interpretation

The realtime interpretation selector now supports two commit policies:

- `final_translation`: wait for finalized sentence translation.
- `stable_phrase`: lower latency, but only after stable ASR text reaches an explicit clause boundary and target translation agrees across successive observations.

The extension forwards `media.speech.divergence` so clients can surface when a later final translation revises an already spoken phrase. Original-audio `mix / duck / mute` routing is unchanged.


## alpha19 semantic interpretation

The interpretation-policy selector now also exposes `semantic_phrase` (experimental). It allows punctuation-free low-latency speech only after source look-ahead and multi-revision target-prefix agreement. `stable_phrase` remains the default.


## alpha20 semantic advisor selection

The popup now carries a `Semantic Advisor` id. The default is `builtin-heuristic-v1`.
When `semantic_phrase` is selected, the id is forwarded as `semantic_advisor_id` to MediaBridge.
Server-side capability discovery remains authoritative; unknown advisor ids are rejected rather than silently falling back.
The advisor only judges whether an already observed translated prefix is safe to commit; it cannot bypass scheduler queue/reset/divergence rules or invent replacement translation text.

### alpha21 Shadow Advisor

The popup now includes a `Shadow Advisor` id. When non-empty and different from the active Advisor, it is forwarded as `semantic_shadow_advisor_ids`. Shadow decisions remain backend telemetry and never create a second audible speech path. The default experimental shadow id is `builtin-trajectory-v1`; clear the field to disable it.


## alpha22 selected Corpus completion

The popup now exposes `selected` Corpus indexing. In this mode no final cue is automatically archived. `永久保存当前语料` promotes only the current MediaTextUnit / AssociationGroup through `/api/v1/corpus/promote`, while the running session remains in `selected` mode. The popup also persists Shadow Advisor edits immediately; the missing change-listener edge case from alpha21 is fixed.
