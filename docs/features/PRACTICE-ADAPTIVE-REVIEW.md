# Practice Adaptive Review — alpha23

Alpha23 turns durable PracticeProgress into a review scheduler without mutating media evidence.

## Lazy LanguageView enrichment
When a Recipe requests a target language missing from an old PracticeItem, PracticeRunner asks the existing Translator for that view, persists it in Practice Library, then resolves the run. The source Corpus remains unchanged. `POST /api/v1/practice/items/{id}/language-views` also supports explicit enrichment.

## SRS
Each completed attempt updates a compact SM-2-like schedule: repetitions, interval_days, ease_factor, lapses, streak, last_quality and due_at. Scores may use 0..1 or 0..100. Outcome labels are used when no score is supplied.

## Adaptive recipe recommendation
`GET /api/v1/practice/items/{id}/recommendation` chooses the weakest or unseen compatible Recipe. Audio recipes are excluded when a PracticeItem has no original audio asset.

## Review queue
`GET /api/v1/practice/review/queue?limit=20` prioritizes due reviews, then unseen items, then not-yet-due items. It returns a recommended Recipe per item.

This is deterministic scheduling, not an ML learner model. Microphone answer capture and automatic pronunciation/semantic grading remain later work.
