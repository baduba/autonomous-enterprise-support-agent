from __future__ import annotations

import pytest
from aesa_agent.rag.ingest import ingest_documents
from aesa_agent.rag.retriever import retrieve
from aesa_core.db import Database
from aesa_core.models import Base
from aesa_core.search import MemoryHybridIndex, chunk_text, embed, tokenize

DOCS = [
    {
        "doc_key": "vpn-1",
        "title": "VPN troubleshooting",
        "body": "Certificate expired: open Profile, run Repair and restart the VPN client.",
        "acl_roles": ["employee", "sre"],
    },
    {
        "doc_key": "payments-1",
        "title": "Payments runbook",
        "body": "Pool exhaustion causes HTTP 500. Restart payments-api only with human approval.",
        "acl_roles": ["sre", "support_agent"],
    },
    {
        "doc_key": "secret-1",
        "title": "Restricted forensics",
        "body": "Memory capture procedure for compromised hosts, VPN certificate forensics.",
        "acl_roles": ["sre"],
    },
]


@pytest.fixture
async def db(tmp_path):
    database = Database(f"sqlite+aiosqlite:///{tmp_path}/kb.db", metadata=Base.metadata)
    await database.create_all()
    async with database.session() as session:
        await ingest_documents(session, tenant_id="t1", documents=DOCS)
    yield database
    await database.dispose()


def test_chunking_terminates_on_long_single_paragraph():
    # Regression: overlap close to chunk_size used to loop forever on a paragraph
    # longer than chunk_size, allocating chunks until the process was OOM-killed.
    chunks = chunk_text("word " * 200, chunk_size=500, overlap=100)
    assert chunks
    assert all(len(chunk) <= 500 for chunk in chunks)
    assert len(chunks) < 10


def test_chunking_respects_size_and_overlap():
    text = "\n\n".join(["word " * 200] * 3)
    chunks = chunk_text(text, chunk_size=500, overlap=100)
    assert len(chunks) >= 3
    assert all(len(chunk) <= 500 for chunk in chunks)


def test_chunking_rejects_invalid_overlap():
    with pytest.raises(ValueError):
        chunk_text("hello", chunk_size=100, overlap=100)


def test_embedding_is_deterministic_and_normalised():
    first = embed("vpn certificate expired")
    second = embed("vpn certificate expired")
    assert first == second
    assert abs(sum(value * value for value in first) - 1.0) < 1e-5
    assert len(first) == 384


def test_tokenize_handles_accents():
    assert tokenize("Configuração não funciona") == ["configuração", "não", "funciona"]


async def test_retrieval_respects_acl(db):
    async with db.session() as session:
        as_sre = await retrieve(
            session,
            MemoryHybridIndex(),
            tenant_id="t1",
            roles=["sre"],
            query="vpn certificate forensics",
        )
        as_employee = await retrieve(
            session,
            MemoryHybridIndex(),
            tenant_id="t1",
            roles=["employee"],
            query="vpn certificate forensics",
        )
    assert "secret-1" in [hit.doc_key for hit in as_sre.hits]
    assert "secret-1" not in [hit.doc_key for hit in as_employee.hits]


async def test_retrieval_dedupes_documents(db):
    async with db.session() as session:
        outcome = await retrieve(
            session,
            MemoryHybridIndex(),
            tenant_id="t1",
            roles=["sre"],
            query="vpn certificate restart",
            k=5,
        )
    keys = [hit.doc_key for hit in outcome.hits]
    assert len(keys) == len(set(keys))


async def test_insufficient_evidence_is_reported(db):
    async with db.session() as session:
        outcome = await retrieve(
            session,
            MemoryHybridIndex(),
            tenant_id="t1",
            roles=["employee"],
            query="quantum teleport calibration",
        )
    assert outcome.sufficient is False
    assert "threshold" in outcome.reason or "no document" in outcome.reason
