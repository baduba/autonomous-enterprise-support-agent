from __future__ import annotations

import hashlib
from collections.abc import Iterable
from dataclasses import dataclass, field
from typing import Any

from aesa_core.models import KBChunk, KBDocument
from aesa_core.search import SearchIndex, chunk_text, embed
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession


@dataclass
class IngestReport:
    documents_seen: int = 0
    documents_created: int = 0
    documents_updated: int = 0
    documents_skipped: int = 0
    chunks_written: int = 0
    errors: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "documents_seen": self.documents_seen,
            "documents_created": self.documents_created,
            "documents_updated": self.documents_updated,
            "documents_skipped": self.documents_skipped,
            "chunks_written": self.chunks_written,
            "errors": self.errors,
        }


async def ingest_documents(
    session: AsyncSession,
    *,
    tenant_id: str,
    documents: Iterable[dict[str, Any]],
    search_index: SearchIndex | None = None,
    chunk_size: int = 700,
    overlap: int = 120,
    dim: int = 384,
) -> IngestReport:
    report = IngestReport()
    vector_backend = search_index if hasattr(search_index, "ensure_schema") else None

    for document in documents:
        report.documents_seen += 1
        doc_key = str(document["doc_key"])
        content = str(document.get("body") or document.get("content") or "")
        checksum = hashlib.sha256(content.encode()).hexdigest()
        existing = (
            await session.execute(
                select(KBDocument).where(
                    KBDocument.tenant_id == tenant_id, KBDocument.doc_key == doc_key
                )
            )
        ).scalar_one_or_none()

        if existing and existing.checksum == checksum:
            report.documents_skipped += 1
            continue

        if existing:
            await session.execute(delete(KBChunk).where(KBChunk.document_id == existing.id))
            record = existing
            record.title = str(document.get("title", doc_key))
            record.content = content
            record.acl_roles = list(document.get("acl_roles") or [])
            record.source = str(document.get("source", "synthetic"))
            record.checksum = checksum
            report.documents_updated += 1
        else:
            record = KBDocument(
                tenant_id=tenant_id,
                doc_key=doc_key,
                title=str(document.get("title", doc_key)),
                content=content,
                acl_roles=list(document.get("acl_roles") or []),
                source=str(document.get("source", "synthetic")),
                checksum=checksum,
            )
            session.add(record)
            report.documents_created += 1

        await session.flush()
        pieces = chunk_text(content, chunk_size=chunk_size, overlap=overlap)
        chunks: list[KBChunk] = []
        for ordinal, piece in enumerate(pieces):
            chunk = KBChunk(
                tenant_id=tenant_id,
                document_id=record.id,
                ordinal=ordinal,
                content=piece,
                embedding=embed(piece, dim),
                token_count=max(1, len(piece) // 4),
            )
            session.add(chunk)
            chunks.append(chunk)
        record.chunk_count = len(pieces)
        report.chunks_written += len(pieces)
        await session.flush()

        if vector_backend is not None:
            await vector_backend.ensure_schema(session)  # type: ignore[attr-defined]
            for chunk in chunks:
                await session.execute(
                    _vector_upsert_sql(),
                    {
                        "chunk_id": chunk.id,
                        "tenant_id": tenant_id,
                        "embedding": "[" + ",".join(f"{v:.6f}" for v in chunk.embedding) + "]",
                    },
                )

    await session.commit()
    return report


def _vector_upsert_sql():
    from sqlalchemy import text

    return text(
        """
        INSERT INTO kb_chunk_vectors (chunk_id, tenant_id, embedding)
        VALUES (:chunk_id, :tenant_id, CAST(:embedding AS vector))
        ON CONFLICT (chunk_id) DO UPDATE SET embedding = EXCLUDED.embedding
        """
    )


async def ingest_from_sandbox(
    *,
    session: AsyncSession,
    sandbox_client: Any,
    tenant_id: str,
    admin_role: str = "admin",
    search_index: SearchIndex | None = None,
    chunk_size: int = 700,
    overlap: int = 120,
    dim: int = 384,
) -> IngestReport:
    payload = await sandbox_client.get("/v1/kb/articles", limit=100)
    documents = [
        {
            "doc_key": article["doc_key"],
            "title": article["title"],
            "body": article["body"],
            "acl_roles": article.get("acl_roles") or [],
            "source": "sandbox-kb",
        }
        for article in payload.get("articles", [])
    ]
    return await ingest_documents(
        session,
        tenant_id=tenant_id,
        documents=documents,
        search_index=search_index,
        chunk_size=chunk_size,
        overlap=overlap,
        dim=dim,
    )
