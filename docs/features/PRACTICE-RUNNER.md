# Practice Runner / Exercise Recipe · current through alpha22

alpha9 adds an execution layer on top of the durable Practice Library.

The important boundary is:

```text
Media evidence (immutable snapshot)
        ↓
PracticeItem
        ↓
Exercise Recipe
        ↓
Practice Run
        ↓
Language slots + Renderer bindings
        ↓
Reveal / replay / learner response
        ↓
PracticeProgress
```

A recipe never rewrites the underlying MediaTextUnit or AssociationGroup evidence.

## 1. Language slots

Recipes do not hard-code Japanese, Chinese, English, or one global target language.

Bindings may use:

- `$source`
- `$slot:prompt`
- `$slot:answer`
- `$slot:calibration`
- an explicit language code such as `ja`, `en`, `zh-Hans`

The slots are resolved at run time from the PracticeItem's existing Language Views.

Example:

```text
source = en
prompt = ja
answer = en
calibration = zh-Hans
```

This is a normal `multilingual_triangle` run, not a special English→Japanese mode.

## 2. Renderer independence

Each output channel selects its renderer independently.

Current renderers:

- `text`
- `original_audio`
- `speech` (alpha16; server TTS or browser speechSynthesis fallback)
- `export` (alpha22; UTF-8 TXT or structured JSON for the selected LanguageView)

Reserved:

- `overlay`

Renderer choice remains independent from language choice. Switching a channel from `text` to `speech` or `export` does not change the selected LanguageView or recipe semantics.

## 3. Built-in recipes

### listening_comprehension

```text
original audio      always
source text         peek
calibration text    peek
```

Requires a saved original-audio asset.

### dictation

```text
original audio      always
source text         peek
calibration         off
```

### reverse_reconstruction

```text
prompt slot         always
source answer       peek
calibration slot    peek
source audio        off
```

The prompt renderer is replaceable. The same recipe can already use translated speech → source-language reconstruction, or export the selected prompt LanguageView without changing the recipe.

### translation_recall

```text
source text         always
answer slot         peek
calibration         off
```

### multilingual_triangle

```text
prompt slot         always
answer slot         peek
calibration slot    peek
source audio        off
```

All three language slots are independent.

## Export renderer (alpha22)

A resolved `export` binding includes:

```json
{
  "renderer": "export",
  "view": {"language": "ja", "text": "…"},
  "export": {
    "endpoint": "/api/v1/practice/items/<id>/export",
    "formats": ["txt", "json"],
    "default_format": "txt"
  }
}
```

`GET /api/v1/practice/items/{practice_id}/export?language=ja&format=txt|json` is a real download path. JSON preserves the selected LanguageView plus media locator/context metadata; it does not mutate Practice progress or Corpus evidence.

## 4. Custom recipes

`POST /api/v1/practice/items/{practice_id}/runs` accepts `custom_bindings`.

A custom binding is:

```json
{
  "renderer": "text",
  "language": "en",
  "visibility": "always",
  "channel": "prompt"
}
```

This keeps the exercise engine open-ended instead of forcing every future practice style into a fixed enum.

## 5. Reveal state

`peek` channels are not returned as visible answers by the UI until the user explicitly reveals them.

The run records revealed channels. When the run is completed, the attempt metadata stores:

- recipe id
- language slots
- revealed channels
- resolved renderer/language channels
- learner response
- score/outcome

This is separate from immutable PracticeItem evidence.

## 6. Realtime-media → practice transition

The WebBridge UI now supports:

```text
playing media
   ↓
Save & Practice Current
   ↓
freeze current playback position
   ↓
save current MediaTextUnit / whole AssociationGroup
   ↓
open Practice Runner
   ↓
practice / reveal / replay / record attempt
   ↓
Continue Original Video
```

The existing context rewind logic remains available for saved PracticeItems.

## 7. Subtitle / DOM / OCR / VLM practice

Practice Runner consumes PracticeItems, not ASR-only data.

Therefore an item created from:

- subtitle track
- DOM subtitle
- OCR
- VLM external text
- ASR
- a fused AssociationGroup

can use the same recipe engine, as long as the requested Language Views/assets exist.

Visual PracticeItems preserve bbox/spatial evidence and media locator. alpha9 does not yet materialize an image crop automatically.

## 8. Current remaining Runner / learning gaps

Already implemented since alpha9: SpeechRenderer/TTS, realtime interpretation scheduling, and export rendering.

Still pending after alpha24:

- pronunciation/phoneme/prosody scoring implementation beyond transcript agreement
- semantic-equivalence answer scoring
- image/video clip materialization for visual PracticeItems

These remain downstream capabilities over the PracticeItem + Recipe model rather than changes to media evidence.


## 9. alpha23 adaptive scheduling

Before resolving a run, the Runner may lazily enrich missing requested translation LanguageViews through the existing Translator. Completion updates durable SRS state. `/api/v1/practice/review/queue` prioritizes due reviews/new items, while `/recommendation` selects the weakest or unseen compatible Recipe; audio-only recipes are excluded when no durable audio asset exists.


## Alpha24 learner answer assessment

The Practice Runner may now attach a learner recording to an active run. The browser captures mono PCM, the backend reuses the configured ASR engine, and an `AnswerScoringProvider` compares the learner result against the run's resolved answer LanguageView.

The default scorer is deliberately limited to ASR transcript agreement. It is not a pronunciation/prosody score. See `PRACTICE-LEARNER-ASSESSMENT.md`.
