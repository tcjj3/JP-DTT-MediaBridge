# Association / Fusion Layer

## Principle

MediaBridge preserves observations first and fuses presentation second.

An association group does not replace its members.

```text
MediaTextUnit A  ----\
MediaTextUnit B  -----+--> MediaAssociationGroup --> presentation preference
MediaTextUnit C  ----/              |
                                  raw units remain available
```

## Current eligible origins

Automatic dialogue association:

- ASR (`asr`)
- native / sidecar subtitle track (`subtitle_track`)
- DOM-rendered subtitle (`dom_subtitle`)

Excluded by default:

- OCR
- VLM
- arbitrary visual text
- manual text

The exclusion is intentional. Equal strings do not prove equal semantic events across modalities.

## Signals

### Text

Text is Unicode NFKC normalized, case-folded, whitespace/punctuation-insensitive for comparison.

### Time

When both units share the same temporal domain, overlap/proximity contributes evidence.

When the temporal domains differ, only very strong exact textual agreement is accepted, and short ambiguous strings are rejected.

### Language

Known incompatible source-language codes do not auto-associate.

## Relations

`equivalent`
: Very high textual agreement with sufficient temporal evidence, or sufficiently long exact text when clocks cannot be directly compared.

`near_equivalent`
: High but not exact textual agreement plus strong temporal support.

## Anti-transitive policy

A new member must independently pass the association gate against all current group members. This prevents chain drift.

## Presentation preference

Current default source ordering is:

1. active unit over inactive/prefetched unit
2. native/sidecar subtitle track
3. DOM subtitle
4. ASR
5. other dialogue text

Preference is a hint for rendering only.

## Translation reuse

Only exact normalized-text duplicates may reuse an already completed translation. Near-equivalent text is translated independently.

## Event contract

```json
{
  "type": "media.association.upsert",
  "association": {
    "association_id": "assoc-...",
    "relation": "equivalent",
    "confidence": 0.97,
    "member_unit_ids": ["unit-a", "unit-b"],
    "preferred_unit_id": "unit-b",
    "policy": "preserve_evidence_prefer_best"
  }
}
```

`media.snapshot` includes the current association list so a reconnecting presenter can rebuild the same view.

## Future evolution

Possible later layers:

- calibrated media-time <-> capture-time mapping
- semantic similarity from multilingual embeddings/VLM
- spatial overlap for OCR / subtitle regions
- source-authority profiles
- user override / pin preferred source
- association graph history for study/debugging
- confidence-aware translation sharing
