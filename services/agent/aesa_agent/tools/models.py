from __future__ import annotations

import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from aesa_core.search import SearchIndex
from sqlalchemy.ext.asyncio import AsyncSession

from .client import SandboxClient

Emit = Callable[[str, dict[str, Any]], Awaitable[None]]


@dataclass
class ToolContext:
    tenant_id: str
    user_id: str
    role: str
    email: str
    run_id: str
    session_id: str
    db: AsyncSession
    sandbox: SandboxClient
    search_index: SearchIndex
    emit: Emit | None = None
    trace_id: str | None = None
    # Service identity used for platform-owned writes (escalating an incident that
    # the agent itself opened). Never used to perform user-requested mutations.
    system_sandbox: SandboxClient | None = None

    async def notify(self, event_type: str, data: dict[str, Any]) -> None:
        if self.emit is not None:
            await self.emit(event_type, data)


@dataclass
class ToolResult:
    ok: bool
    data: dict[str, Any] = field(default_factory=dict)
    summary: str = ""
    error: str | None = None
    error_code: str | None = None
    evidence: list[dict[str, Any]] = field(default_factory=list)
    mutated: bool = False
    before: dict[str, Any] | None = None
    after: dict[str, Any] | None = None
    latency_ms: int = 0
    started_at: float = field(default_factory=time.time)

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "summary": self.summary,
            "error": self.error,
            "error_code": self.error_code,
            "data": self.data,
            "evidence": self.evidence,
            "mutated": self.mutated,
            "latency_ms": self.latency_ms,
        }
