from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any

from aesa_core.search import SearchHit, SearchIndex
from sqlalchemy.ext.asyncio import AsyncSession

MIN_EVIDENCE_SCORE = 0.25


@dataclass
class RetrievalOutcome:
    hits: list[SearchHit] = field(default_factory=list)
    sufficient: bool = False
    reason: str = ""
    query: str = ""

    @property
    def evidence(self) -> list[dict[str, Any]]:
        return [hit.to_evidence() for hit in self.hits]

    def to_dict(self) -> dict[str, Any]:
        return {
            "query": self.query,
            "sufficient": self.sufficient,
            "reason": self.reason,
            "evidence": self.evidence,
        }


async def retrieve(
    session: AsyncSession,
    index: SearchIndex,
    *,
    tenant_id: str,
    roles: list[str],
    query: str,
    k: int = 4,
) -> RetrievalOutcome:
    hits = await index.search(session, tenant_id=tenant_id, roles=roles, query=query, k=k)
    if not hits:
        return RetrievalOutcome(
            hits=[],
            sufficient=False,
            query=query,
            reason="no document matched the query within the caller's ACL",
        )
    if hits[0].score < MIN_EVIDENCE_SCORE:
        return RetrievalOutcome(
            hits=hits,
            sufficient=False,
            query=query,
            reason=f"best match score {hits[0].score:.3f} is below the evidence threshold "
            f"{MIN_EVIDENCE_SCORE}",
        )
    return RetrievalOutcome(
        hits=hits,
        sufficient=True,
        query=query,
        reason=f"top match {hits[0].doc_key} scored {hits[0].score:.3f}",
    )
