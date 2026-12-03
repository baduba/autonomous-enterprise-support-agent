# ADR 0006 — Deterministic hashed embeddings by default

- Status: accepted
- Date: 2025-01-10

## Context
Retrieval must work offline, in CI, and without spending money. A hosted embedding model would
couple tests to a vendor and to the network.

## Decision
Default embeddings are a signed hashed bag-of-words (384 dims) combined with BM25 in a hybrid
score. `PgVectorHybridIndex` provides the same interface backed by pgvector for larger corpora,
and `EmbeddingProvider` is the seam for a hosted model.

## Consequences
- Reproducible tests, zero cost, no network dependency.
- Retrieval quality on open-domain text is lower than a real embedding model; the synthetic
  corpus is small enough that hybrid BM25 dominates.
- Swapping in a hosted model requires re-ingesting the corpus.
