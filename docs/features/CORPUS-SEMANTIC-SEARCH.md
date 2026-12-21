# Corpus Semantic / Expression Search — v0.2.0-alpha12

## Goal

alpha12 adds a **separate semantic retrieval layer** to Media Corpus. It does not replace or weaken alpha11's literal / morphology / reading evidence search.

The target use case is expression discovery across natural media scenes, for example:

- query concept: `比想象中`
- possible Japanese source scenes: `思ったより…`, `予想以上に…`, `想像していたより…`
- each result still points back to its original video/time/bbox and can be promoted to Practice Library.

## Search modes

- `literal`: normalized substring / FTS5 trigram only.
- `morphology`: alpha11 Japanese inflection expansion.
- `reading`: kana-fold and upstream reading aliases.
- `auto`: alpha11 precision stack (literal + morphology + reading).
- `semantic`: embedding cosine retrieval only.
- `hybrid`: alpha11 precision retrieval + semantic retrieval, merged without deleting either evidence path.

`auto` intentionally keeps its alpha11 meaning. Semantic search is opt-in through `semantic` or `hybrid`, so upgrading does not silently change previous result sets.

## Embedding provider boundary

Semantic retrieval is real embedding retrieval. The project **does not** relabel character similarity as semantic understanding.

Supported provider adapters:

1. **OpenAI-compatible `/embeddings`**
   - configure `JP_DTT_CORPUS_SEMANTIC_REMOTE_BASE_URL`
   - configure `JP_DTT_CORPUS_SEMANTIC_REMOTE_MODEL`
   - API key is optional for local servers

2. **Local Transformers mean-pooling adapter**
   - configure `JP_DTT_CORPUS_SEMANTIC_LOCAL_MODEL`
   - can point to a local model directory
   - uses `AutoTokenizer + AutoModel`, attention-mask mean pooling, L2 normalization
   - uses CPU/CUDA through `JP_DTT_CORPUS_SEMANTIC_DEVICE`

The embedding model itself is deliberately **not fixed** by MediaBridge. A multilingual embedding model is recommended when searching one language and recalling expressions from another.

If no provider is configured:

- exact / morphology / reading search remains fully available;
- `semantic` returns an explicit unavailable error;
- `hybrid` degrades to precision search and marks `semantic_degraded=true`.

## Persistent embedding cache

SQLite schema v4 adds `corpus_embeddings`.

Embeddings are keyed by:

- `record_id`
- `view_id`
- `provider_id`
- `model_id`
- source text SHA-256

Vectors are stored as normalized float32 blobs. Existing embeddings survive harmless CorpusRecord refreshes. If a view text changes, its text hash invalidates the old vector and the next semantic operation regenerates it. Removed views are pruned.

This means the first semantic query may build missing vectors, while later queries normally embed only the query itself.

## API

### Capabilities

`GET /api/v1/corpus/search/capabilities`

Reports semantic provider/model availability separately from the alpha11 analyzer.

### Search

`GET /api/v1/corpus/search?q=<text>&mode=semantic`

Optional:

- `language`
- `media_id`
- `modality`
- `origin_kind`
- `min_score`
- `limit`

Semantic matched views report:

- `match_kind=semantic`
- `semantic_score`
- provider/model in `search_plan`

### Hybrid

`GET /api/v1/corpus/search?q=<text>&mode=hybrid`

Keeps both precision and semantic provenance in `match_sources`.

### Pre-index

`POST /api/v1/corpus/semantic/reindex`

Example:

```json
{
  "media_id": null,
  "language": null,
  "force": false
}
```

This lets a large Corpus build vectors before interactive search.

## Expression groups

Search responses now include `expressions[]`, aggregated from source-provenance LanguageViews of matched records.

This is the first step toward the personal expression graph:

`concept -> multiple natural source expressions -> N real media scenes`

Expression grouping is intentionally presentation/index metadata. It does not merge or rewrite the underlying MediaTextUnit evidence.

## Not claimed in alpha12

- No fixed bundled embedding model is shipped.
- No dictionary/LLM-generated synonym expansion is falsely labeled semantic search.
- No ANN/HNSW vector database yet; current cosine scan is appropriate for the current personal-corpus scale and keeps the storage format simple.
- No automatic semantic clustering graph yet.
- No automatic concept naming/ontology generation yet.

Those can be added behind the same semantic provider and CorpusRecord contracts later.
