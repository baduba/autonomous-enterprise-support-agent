from __future__ import annotations

import hashlib
import math
import re
from collections import Counter
from dataclasses import dataclass
from typing import Protocol

import numpy as np
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from .models import KBChunk, KBDocument

TOKEN_RE = re.compile(r"[0-9a-zà-ÿ]+", re.IGNORECASE)


def tokenize(value: str) -> list[str]:
    return [token.lower() for token in TOKEN_RE.findall(value)]


def embed(text_value: str, dim: int = 384) -> list[float]:
    """Deterministic hashed bag-of-words embedding.

    This keeps the demo hermetic: no external embedding API, no cost and stable
    results for tests. Documents and queries share the same space, so retrieval
    quality behaves like a hashed TF representation. Swap ``EmbeddingProvider``
    for a hosted model when running with real credentials.
    """
    vector = np.zeros(dim, dtype=np.float32)
    tokens = tokenize(text_value)
    if not tokens:
        return vector.tolist()
    counts = Counter(tokens)
    for token, count in counts.items():
        digest = hashlib.blake2b(token.encode(), digest_size=8).digest()
        index = int.from_bytes(digest[:4], "big") % dim
        sign = 1.0 if digest[4] % 2 == 0 else -1.0
        vector[index] += sign * (1.0 + math.log(count))
    norm = float(np.linalg.norm(vector))
    if norm > 0:
        vector /= norm
    return vector.tolist()


def cosine(a: list[float] | np.ndarray, b: list[float] | np.ndarray) -> float:
    av = np.asarray(a, dtype=np.float32)
    bv = np.asarray(b, dtype=np.float32)
    denom = float(np.linalg.norm(av) * np.linalg.norm(bv))
    if denom == 0:
        return 0.0
    return float(np.dot(av, bv) / denom)


def chunk_text(content: str, chunk_size: int = 700, overlap: int = 120) -> list[str]:
    """Sentence-aware chunking with a hard character ceiling."""
    if chunk_size <= 0:
        raise ValueError("chunk_size must be positive")
    if overlap >= chunk_size:
        raise ValueError("overlap must be smaller than chunk_size")
    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", content) if p.strip()]
    chunks: list[str] = []
    current = ""
    for paragraph in paragraphs:
        if len(current) + len(paragraph) + 2 <= chunk_size:
            current = f"{current}\n\n{paragraph}".strip()
            continue
        if current:
            chunks.append(current)
        if len(paragraph) <= chunk_size:
            current = paragraph
            continue
        start = 0
        length = len(paragraph)
        while start < length:
            end = min(start + chunk_size, length)
            chunks.append(paragraph[start:end])
            if end >= length:
                break
            # Always advance by at least one character so the loop terminates
            # even when overlap is close to chunk_size.
            start = max(end - overlap, start + 1)
        current = ""
    if current:
        chunks.append(current)
    return chunks


@dataclass
class SearchHit:
    chunk_id: str
    document_id: str
    doc_key: str
    title: str
    content: str
    score: float
    lexical_score: float
    vector_score: float
    acl_roles: list[str]
    source: str

    def to_evidence(self) -> dict:
        return {
            "doc_key": self.doc_key,
            "title": self.title,
            "source": self.source,
            "excerpt": self.content[:420],
            "score": round(self.score, 4),
        }


class SearchIndex(Protocol):
    async def search(
        self, session: AsyncSession, *, tenant_id: str, roles: list[str], query: str, k: int = 5
    ) -> list[SearchHit]: ...


def _bm25(query_terms: list[str], docs: list[list[str]], k1: float = 1.5, b: float = 0.75):
    n_docs = len(docs)
    avg_len = sum(len(d) for d in docs) / max(n_docs, 1)
    df = Counter()
    for doc in docs:
        for term in set(doc):
            df[term] += 1
    scores: list[float] = []
    for doc in docs:
        counts = Counter(doc)
        length = len(doc) or 1
        score = 0.0
        for term in query_terms:
            if term not in counts:
                continue
            idf = math.log(1 + (n_docs - df[term] + 0.5) / (df[term] + 0.5))
            tf = counts[term]
            score += idf * (tf * (k1 + 1)) / (tf + k1 * (1 - b + b * length / avg_len))
        scores.append(score)
    return scores


class MemoryHybridIndex:
    """Hybrid lexical + vector retrieval evaluated in-process (default backend)."""

    async def search(
        self, session: AsyncSession, *, tenant_id: str, roles: list[str], query: str, k: int = 5
    ) -> list[SearchHit]:
        rows = (
            await session.execute(
                select(KBChunk, KBDocument)
                .join(KBDocument, KBChunk.document_id == KBDocument.id)
                .where(KBChunk.tenant_id == tenant_id, KBDocument.tenant_id == tenant_id)
            )
        ).all()
        if not rows:
            return []
        role_set = set(roles)
        candidates = [
            (chunk, doc)
            for chunk, doc in rows
            if not doc.acl_roles or role_set.intersection(doc.acl_roles)
        ]
        if not candidates:
            return []
        query_terms = tokenize(query)
        query_vec = embed(query)
        docs_tokens = [tokenize(chunk.content) for chunk, _ in candidates]
        lexical = _bm25(query_terms, docs_tokens)
        max_lexical = max(lexical) or 1.0
        hits: list[SearchHit] = []
        for (chunk, doc), lex in zip(candidates, lexical, strict=True):
            vec = cosine(query_vec, chunk.embedding)
            score = 0.55 * (lex / max_lexical) + 0.45 * max(vec, 0.0)
            hits.append(
                SearchHit(
                    chunk_id=chunk.id,
                    document_id=doc.id,
                    doc_key=doc.doc_key,
                    title=doc.title,
                    content=chunk.content,
                    score=score,
                    lexical_score=lex / max_lexical,
                    vector_score=vec,
                    acl_roles=doc.acl_roles,
                    source=doc.source,
                )
            )
        hits.sort(key=lambda hit: hit.score, reverse=True)
        return _dedupe_by_document(hits, k)


class PgVectorHybridIndex:
    """Hybrid retrieval using pgvector cosine distance plus Postgres full-text."""

    def __init__(self, dim: int = 384):
        self.dim = dim

    async def ensure_schema(self, session: AsyncSession) -> None:
        await session.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await session.execute(
            text(
                f"""
                CREATE TABLE IF NOT EXISTS kb_chunk_vectors (
                    chunk_id VARCHAR(36) PRIMARY KEY REFERENCES kb_chunks(id) ON DELETE CASCADE,
                    tenant_id VARCHAR(36) NOT NULL,
                    embedding vector({self.dim}) NOT NULL
                )
                """
            )
        )
        await session.execute(
            text(
                "CREATE INDEX IF NOT EXISTS ix_kb_chunk_vectors_hnsw "
                "ON kb_chunk_vectors USING hnsw (embedding vector_cosine_ops)"
            )
        )
        await session.commit()

    async def search(
        self, session: AsyncSession, *, tenant_id: str, roles: list[str], query: str, k: int = 5
    ) -> list[SearchHit]:
        query_vec = "[" + ",".join(f"{v:.6f}" for v in embed(query, self.dim)) + "]"
        rows = (
            await session.execute(
                text(
                    """
                    WITH vectors AS (
                        SELECT chunk_id, 1 - (embedding <=> CAST(:qvec AS vector)) AS vec_score
                        FROM kb_chunk_vectors WHERE tenant_id = :tenant
                    ), lexical AS (
                        SELECT c.id AS chunk_id,
                               ts_rank(to_tsvector('simple', c.content),
                                       websearch_to_tsquery('simple', :q)) AS lex_score
                        FROM kb_chunks c WHERE c.tenant_id = :tenant
                    )
                    SELECT c.id, c.document_id, c.content, d.doc_key, d.title,
                           d.acl_roles, d.source,
                           COALESCE(v.vec_score, 0) AS vec_score,
                           COALESCE(l.lex_score, 0) AS lex_score
                    FROM kb_chunks c
                    JOIN kb_documents d ON d.id = c.document_id
                    LEFT JOIN vectors v ON v.chunk_id = c.id
                    LEFT JOIN lexical l ON l.chunk_id = c.id
                    WHERE c.tenant_id = :tenant
                    ORDER BY (0.45 * COALESCE(v.vec_score, 0)
                              + 0.55 * COALESCE(l.lex_score, 0)) DESC
                    LIMIT :limit
                    """
                ),
                {"qvec": query_vec, "q": query, "tenant": tenant_id, "limit": k * 4},
            )
        ).all()
        role_set = set(roles)
        hits: list[SearchHit] = []
        for row in rows:
            acl = list(row.acl_roles or [])
            if acl and not role_set.intersection(acl):
                continue
            vec_score = float(row.vec_score)
            lex_score = float(row.lex_score)
            hits.append(
                SearchHit(
                    chunk_id=row.id,
                    document_id=row.document_id,
                    doc_key=row.doc_key,
                    title=row.title,
                    content=row.content,
                    score=0.45 * max(vec_score, 0.0) + 0.55 * min(lex_score, 1.0),
                    lexical_score=lex_score,
                    vector_score=vec_score,
                    acl_roles=acl,
                    source=row.source,
                )
            )
        hits.sort(key=lambda hit: hit.score, reverse=True)
        return _dedupe_by_document(hits, k)


def _dedupe_by_document(hits: list[SearchHit], k: int) -> list[SearchHit]:
    """Keep at most one chunk per document so a single file cannot fill the context."""
    seen: set[str] = set()
    unique: list[SearchHit] = []
    for hit in hits:
        if hit.doc_key in seen:
            continue
        seen.add(hit.doc_key)
        unique.append(hit)
        if len(unique) >= k:
            break
    return unique


def build_search_index(backend: str, dim: int = 384) -> SearchIndex:
    if backend == "pgvector":
        return PgVectorHybridIndex(dim)
    return MemoryHybridIndex()
