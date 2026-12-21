# Corpus Expression / Concept Graph · alpha13

## Purpose

alpha13 adds a persistent browsing graph above the Media Corpus semantic index.
It does **not** merge or rewrite media facts. Every MediaTextUnit, AssociationGroup,
CorpusRecord and PracticeItem keeps its existing identity.

The graph answers a different question:

> Which source-language expressions in my personal corpus occupy nearby semantic regions, and where did I encounter each of them?

## Layers

```text
Corpus source LanguageViews
        |
        | exact text grouping (language + normalized surface)
        v
ExpressionNode
        |
        | embedding cosine similarity
        v
Semantic edges (top-k neighbors)
        |
        | conservative complete-link threshold
        v
ConceptCluster
        |
        +--> member expressions
        +--> evidence counts / media counts
        +--> CorpusRecord IDs
        +--> jump back to real media contexts
```

## Evidence preservation

A graph relation is a retrieval/learning relation only.

- Similar expressions are not fused into the same MediaTextUnit.
- CorpusRecords are never deleted because a graph cluster exists.
- Association/Fusion still governs observations of the *same media event*.
- ConceptGraph only groups expressions that are semantically nearby across the corpus.

## ExpressionNode

alpha13 groups exact normalized `provenance=source` LanguageViews into nodes.
A node stores:

- language
- representative surface text
- exact CorpusRecord IDs
- exact media IDs
- evidence count
- media count
- semantic vector averaged from the underlying source-view embeddings

The graph deliberately excludes generated translation views from node creation, so a
machine-generated translation does not artificially become a new "natural expression"
in the source corpus.

## Edges

Edges are semantic-neighborhood links. The default policy keeps at most the top 8
neighbors per expression above `0.68` cosine similarity.

Edges are allowed to be looser than clusters: they are useful for browsing nearby
meaning without asserting that every neighbor belongs to one concept group.

## Conservative clusters

alpha13 uses greedy **complete-link** membership.

A new expression may enter a cluster only when it exceeds the cluster threshold
(default `0.82`) against **every existing member**.

Therefore:

```text
A ~= B
B ~= C
A !~= C
```

does not silently become `{A,B,C}`.

This intentionally mirrors the evidence-preservation rule used by MediaBridge's
Association/Fusion layer.

## Cluster labels

alpha13 does not use an LLM to invent concept names.

Each cluster is labeled by a representative source expression chosen from its members.
The payload explicitly reports:

```text
label_strategy = representative_expression
```

Automatic abstract concept naming is a future optional layer, not an alpha13 fact.

## Scale boundary

The current graph builder is an exact, bounded pairwise implementation.
Default maximum expression nodes per rebuild: `2000`.

This is intentional for the current personal-corpus scale. A future implementation can
replace pairwise edge discovery with ANN/HNSW/FAISS without changing the graph API.

## API

```text
GET  /api/v1/corpus/graph/capabilities
GET  /api/v1/corpus/graph/status
POST /api/v1/corpus/graph/rebuild
GET  /api/v1/corpus/graph/clusters
GET  /api/v1/corpus/graph/clusters/{cluster_id}
GET  /api/v1/corpus/graph/expressions/{expression_id}
```

`graph/status` marks an existing graph as `stale=true` when source CorpusRecords have
changed after the last graph build. Stale graphs remain browseable; they are never
silently presented as current.

## Configuration

```text
JP_DTT_CORPUS_GRAPH_EDGE_MIN_SCORE=0.68
JP_DTT_CORPUS_GRAPH_CLUSTER_MIN_SCORE=0.82
JP_DTT_CORPUS_GRAPH_MAX_NEIGHBORS=8
JP_DTT_CORPUS_GRAPH_MAX_EXPRESSIONS=2000
```

The graph requires the same configured semantic embedding provider used by alpha12.
Exact/morphology/reading Corpus search remains independent from the graph.

## Current non-goals

alpha13 does not claim to implement:

- automatic phrase extraction from long sentences;
- dictionary-grade lemma/concept graph construction;
- automatic concept naming;
- graph neural networks;
- ANN/HNSW vector indexing;
- ontology inference;
- automatic merging of semantically similar evidence.

Those can be layered later without changing the evidence model.

## Relationship to alpha14 Phrase Mining

alpha13 graph nodes remain complete source LanguageViews. alpha14 introduces a separate PhraseNode
index with exact substring/construction evidence. PhraseNodes are not automatically inserted into
the semantic concept graph yet. This keeps two questions distinct:

1. **Phrase mining:** what reusable fragment/construction occurs inside real sentences?
2. **Concept graph:** which complete expressions occupy nearby semantic regions?

A later phase may embed PhraseNodes and connect them semantically, but doing so will not rewrite the
underlying sentence evidence or promote construction hints into grammar truth.
