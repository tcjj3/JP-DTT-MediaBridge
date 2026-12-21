# Phrase Semantic Graph · v0.2.0-alpha15

alpha15 connects persistent `PhraseNode` objects to the existing pluggable Semantic Embedding Provider.
It is a learning/navigation layer only: Corpus facts, PhraseNode evidence, Association/Fusion, translations, and Practice history remain unchanged.

## Pipeline

```text
PhraseNode
  -> phrase embedding cache
  -> semantic neighbor edges
  -> complete-link conservative clusters
  -> PhraseNode detail
  -> real Corpus occurrences / media scenes
```

## Important invariants

- Phrase mining must exist and be current before graph rebuild.
- Phrase embeddings have their own SQLite cache (`corpus_phrase_embeddings`).
- A~B and B~C do not imply A/B/C become one cluster: a new member must clear the cluster threshold against every member.
- Cluster labels use a representative real phrase. There is no automatic concept naming.
- Phrase graph staleness follows both Corpus/Phrase staleness and the Phrase run timestamp.
- Different phrases remain distinct PhraseNodes even when they share a semantic cluster.

## API

- `GET /api/v1/corpus/phrases/graph/capabilities`
- `GET /api/v1/corpus/phrases/graph/status`
- `POST /api/v1/corpus/phrases/graph/rebuild`
- `GET /api/v1/corpus/phrases/graph/clusters`
- `GET /api/v1/corpus/phrases/graph/clusters/{cluster_id}`
- `GET /api/v1/corpus/phrases/graph/nodes/{phrase_id}`

## Deliberate non-goals

alpha15 does not add dictionary-grade parsing, automatic concept names, ANN/HNSW, or TTS/SpeechRenderer.
The next independent roadmap branch can implement SpeechRenderer/TTS without changing Phrase Graph contracts.
